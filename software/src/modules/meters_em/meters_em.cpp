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

#include "meters_em.h"

#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "modules/meters/generated/meter_location.enum.h"

#include "options.h"
#include "gcc_warnings.h"

void MetersEM::pre_setup()
{
    config_prototype = Config::Object({
        {"display_name", Config::Str(OPTIONS_METERS_EM_DEFAULT_DISPLAY_NAME(), 0, 32)},
        {"location", Config::Enum(MeterLocation::Grid)},
        {"excluded", Config::Bool(false)},
    });
}

[[gnu::const]]
MeterClassID MetersEM::get_class() const
{
    return MeterClassID::EnergyManager;
}

IMeter *MetersEM::new_meter(uint32_t slot, Config *state, Config *errors)
{
    if (meter_instance) {
        logger.printfln_meter("Cannot create more than one meter of class Energy Manager");
        return nullptr;
    }
    meter_instance = new MeterEM(slot, state, errors);
    return meter_instance;
}

[[gnu::const]]
const Config *MetersEM::get_config_prototype()
{
    return &config_prototype;
}

const Config *MetersEM::get_state_prototype()
{
    if (state_prototype.is_null()) {
        state_prototype = Config::Object({
            {"type", Config::Uint8(0)}, // 0 - not available, 1 - sdm72, 2 - sdm630, 3 - sdm72v2, ... see meter_defs.h
        });
    }

    return &state_prototype;
}

const Config *MetersEM::get_errors_prototype()
{
    if (errors_prototype.is_null()) {
        errors_prototype = Config::Object({
            {"local_timeout",        Config::Uint32(0)},
            {"global_timeout",       Config::Uint32(0)},
            {"illegal_function",     Config::Uint32(0)},
            {"illegal_data_access",  Config::Uint32(0)},
            {"illegal_data_value",   Config::Uint32(0)},
            {"slave_device_failure", Config::Uint32(0)},
        });
    }

    return &errors_prototype;
}

void MetersEM::update_from_em_all_data(const EMAllDataCommon &all_data)
{
    if (!meter_instance)
        return;

    meter_instance->update_from_em_all_data(all_data);
}

void MetersEM::energy_meter_all_values_callback(const float *all_values)
{
    if (!meter_instance)
        return;

    meter_instance->energy_meter_all_values_callback(all_values);
}
