/* esp32-firmware
 * Copyright (C) 2023 Mattias Schäffersmann <mattias@tinkerforge.com>
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2 of the License, or (at your option) any later version.
 *
 * This library is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
 * Lesser General Public License for more details.
 *
 * You should have received a copy of the GNU Lesser General Public
 * License along with this library; if not, write to the
 * Free Software Foundation, Inc., 59 Temple Place - Suite 330,
 * Boston, MA 02111-1307, USA.
 */

#include "model_parser.h"

#include <stdlib.h>
#include <string.h>

#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "model_parser_160.h"
#include "model_parser_714.h"
#include "modules/sun_spec/sun_spec_resolver.h"

#include "gcc_warnings.h"

IMetersSunSpecParser *MetersSunSpecParser::new_parser(uint32_t slot, const char *manufacturer_name, const char *model_name, uint16_t model_id, DCPortType dc_port_type)
{
    if (model_id == 160) {
        MetersSunSpecParser160::Mode mode = MetersSunSpecParser160::Mode::Normal;

        if (strcmp(manufacturer_name, "Fronius") == 0) {
            if (strstr(model_name, " GEN24 ") != nullptr) {
                // Fronius GEN24 Plus maps its battery charging/discharging at MPPT 3 and 4 that need to be
                // ignored. Check for " GEN24 " to catch "Primo GEN24 5.0" as well as "Symo GEN24 10.0"
                logger.printfln_meter("Using Fronius GEN24 Plus mode");

                mode = MetersSunSpecParser160::Mode::FroniusGEN24Plus;
            }
            else if (strncmp(model_name, "Verto ", 6) == 0) {
                // Fronius Verto Plus maps its battery charging/discharging at MPPT 4 and 5 that need to be
                // ignored. Check for "Verto " to catch "Verto 10.0" as well as "Verto 20.0"
                logger.printfln_meter("Using Fronius Verto Plus mode");

                mode = MetersSunSpecParser160::Mode::FroniusVertoPlus;
            }
        }

        return new MetersSunSpecParser160(mode);
    }

    if (model_id == 714) {
        if (dc_port_type == DCPortType::NotImplemented) {
            logger.printfln_meter("No DC Port Type selected");
            return nullptr;
        }

        return new MetersSunSpecParser714(dc_port_type);
    }

    for (size_t i = 0; i < meters_sun_spec_all_model_data.model_count; i++) {
        const ModelData *model_data = meters_sun_spec_all_model_data.model_data[i];

        if (model_data->model_id == model_id) {
            const ModelData *actual_model_data = model_data;

            // WattNode meter reports phase currents as ImExDiff
            if (strcmp(manufacturer_name, "WattNode") == 0 && model_id >= 200 && model_id < 300) {
                logger.printfln_meter("Mapping phase currents as ImExDiff for WattNode meter");

                size_t model_data_length = sizeof(ModelData) + sizeof(ValueData) * model_data->value_count;

                // FIXME: leaking this, as meter instances are not destroyed
                ModelData *patched_model_data = static_cast<ModelData *>(malloc(model_data_length));
                memcpy(patched_model_data, model_data, model_data_length);

                for (size_t k = 0; k < patched_model_data->value_count; ++k) {
                    MeterValueID value_id = patched_model_data->value_data[k].value_id;

                    if      (value_id == MeterValueID::CurrentL1ImExSum)   value_id = MeterValueID::CurrentL1ImExDiff;
                    else if (value_id == MeterValueID::CurrentL2ImExSum)   value_id = MeterValueID::CurrentL2ImExDiff;
                    else if (value_id == MeterValueID::CurrentL3ImExSum)   value_id = MeterValueID::CurrentL3ImExDiff;
                    else if (value_id == MeterValueID::CurrentLSumImExSum) value_id = MeterValueID::CurrentLSumImExDiff;

                    patched_model_data->value_data[k].value_id = value_id;
                }

                actual_model_data = patched_model_data;
            }

            // KOSTAL Smart Energy Meter reports its power factors as non-directional, despite the documentation listing them as directional
            if (sun_spec_is_kostal(manufacturer_name) && sun_spec_is_kostal_smart_energy_meter(model_name) && model_id == 203) {
                logger.printfln_meter("Mapping power factors as non-directional for KOSTAL Smart Energy Meter");

                size_t model_data_length = sizeof(ModelData) + sizeof(ValueData) * model_data->value_count;

                // FIXME: leaking this, as meter instances are not destroyed
                ModelData *patched_model_data = static_cast<ModelData *>(malloc(model_data_length));
                memcpy(patched_model_data, model_data, model_data_length);

                for (size_t k = 0; k < patched_model_data->value_count; ++k) {
                    MeterValueID value_id = patched_model_data->value_data[k].value_id;

                    if      (value_id == MeterValueID::PowerFactorL1Directional)   value_id = MeterValueID::PowerFactorL1;
                    else if (value_id == MeterValueID::PowerFactorL2Directional)   value_id = MeterValueID::PowerFactorL2;
                    else if (value_id == MeterValueID::PowerFactorL3Directional)   value_id = MeterValueID::PowerFactorL3;
                    else if (value_id == MeterValueID::PowerFactorLSumDirectional) value_id = MeterValueID::PowerFactorLSum;

                    patched_model_data->value_data[k].value_id = value_id;
                }

                actual_model_data = patched_model_data;
            }

            return new MetersSunSpecParser(actual_model_data);
        }
    }

    return nullptr;
}

bool MetersSunSpecParser::detect_values(uint32_t slot, const uint16_t *const register_data, uint32_t quirks, size_t *registers_to_read, uint32_t phase_voltage_indices[3])
{
    phase_voltage_indices[0] = UINT32_MAX;
    phase_voltage_indices[1] = UINT32_MAX;
    phase_voltage_indices[2] = UINT32_MAX;

    if (!model->validator(register_data)) {
        return false;
    }

    uint8_t max_register = 0;

    detected_values.reserve(model->value_count);

    for (uint32_t i = 0; i < model->value_count; i++) {
        const ValueData *value_data = &model->value_data[i];

        if (value_data->value_id == MeterValueID::VoltageL1N) {
            phase_voltage_indices[0] = i;
        }
        else if (value_data->value_id == MeterValueID::VoltageL2N) {
            phase_voltage_indices[1] = i;
        }
        else if (value_data->value_id == MeterValueID::VoltageL3N) {
            phase_voltage_indices[2] = i;
        }

        if (!model->is_meter || !isnan(value_data->get_value(register_data, quirks, true))) {
            detected_values.push_back(value_data);

            if (value_data->max_register > max_register) {
                max_register = value_data->max_register;
            }
        }
    }

    *registers_to_read = static_cast<uint32_t>(max_register) + 1;

    detected_values.shrink_to_fit();
    size_t detected_value_count = detected_values.size();

    MeterValueID *ids = static_cast<MeterValueID *>(malloc(detected_value_count * sizeof(MeterValueID)));
    for (uint16_t i = 0; i < detected_value_count; i++) {
        ids[i] = detected_values[i]->value_id;
    }
    meters.declare_value_ids(slot, ids, detected_value_count);
    free(ids);

    return true;
}

bool MetersSunSpecParser::parse_values(float *values, const uint16_t *const register_data, uint32_t quirks)
{
    if (!model->validator(register_data)) {
        return false;
    }

    size_t value_count = detected_values.size();

    for (size_t i = 0; i < value_count; i++) {
        values[i] = detected_values[i]->get_value(register_data, quirks, false);
    }

    return true;
}

bool MetersSunSpecParser::is_model_length_supported(uint32_t model_length)
{
    return model_length == model->model_length;
}

uint32_t MetersSunSpecParser::get_interesting_registers_count()
{
    return model->interesting_registers_count;
}
