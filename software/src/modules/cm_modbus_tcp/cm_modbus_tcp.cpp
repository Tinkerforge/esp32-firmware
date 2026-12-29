/* esp32-firmware
 * Copyright (C) 2026 Jan Knieling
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

#define EVENT_LOG_PREFIX "cm_mbtcp"

#include "cm_modbus_tcp.h"

#include <math.h>

#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "options.h"
#include "tools.h"

#include "gcc_warnings.h"

static keba::Model model_from_type(CMModbusTCPChargerType type)
{
    switch (type) {
        case CMModbusTCPChargerType::KEBAP40:
            return keba::Model::P40;

        case CMModbusTCPChargerType::KEBAP30:
        default:
            return keba::Model::P30;
    }
}

void CMModbusTCP::pre_setup()
{
    config_chargers_prototype = Config::Object({
        {"name", Config::Str("", 0, 32)},
        {"host", Config::Str("", 0, 64)},
        {"port", Config::Uint16(502)},
        {"device_address", Config::Uint8(255)},
        {"type", Config::Enum(CMModbusTCPChargerType::KEBAP30)},
        // 0: Don't touch the failsafe settings of the charger.
        {"failsafe_timeout", Config::Uint(0, 0, keba::FAILSAFE_TIMEOUT_MAX_S)},
        {"failsafe_current", Config::Uint(0, 0, keba::CURRENT_MAX_MA_P40)},
    });

    config = ConfigRoot{Config::Object({
        {"chargers", Config::Array({},
            &config_chargers_prototype,
            0, OPTIONS_CM_MODBUS_TCP_MAX_CHARGERS(), Config::type_id<Config::ConfObject>()
        )}
    }), [](Config &conf, ConfigSource /*source*/) -> String {
        const Config *chargers_conf = static_cast<const Config *>(conf.get("chargers"));
        const size_t count = chargers_conf->count();

        for (size_t i = 0; i < count; ++i) {
            const Config *charger = static_cast<const Config *>(chargers_conf->get(i));

            if (charger->get("host")->asString().isEmpty()) {
                return "Host of a charger must not be empty";
            }

            const uint32_t failsafe_timeout = charger->get("failsafe_timeout")->asUint();

            if (failsafe_timeout != 0 && failsafe_timeout < keba::FAILSAFE_TIMEOUT_MIN_S) {
                return "Failsafe timeout has to be 0 or at least 5 seconds";
            }

            const uint32_t failsafe_current = charger->get("failsafe_current")->asUint();

            if (failsafe_current != 0 && failsafe_current < keba::CURRENT_MIN_MA) {
                return "Failsafe current has to be 0 or at least 6000 mA";
            }

            for (size_t k = i + 1; k < count; ++k) {
                const Config *other = static_cast<const Config *>(chargers_conf->get(k));

                if (charger->get("host")->asString() == other->get("host")->asString()
                 && charger->get("port")->asUint() == other->get("port")->asUint()) {
                    return "There must not be two chargers with the same host and port";
                }
            }
        }

        return "";
    }};

    state_chargers_prototype = Config::Object({
        {"connected", Config::Bool(false)},
        // True if the values below are complete and up to date.
        {"valid", Config::Bool(false)},
        {"last_update", Config::Uptime()},

        // Raw values as reported by the charger.
        {"charging_state", Config::Uint8(0)},
        {"cable_state", Config::Uint8(0)},
        {"error_code", Config::Uint32(0)},

        // 0: not connected, 1: waiting for charge release, 2: ready to charge, 3: charging, 4: error
        {"charger_state", Config::Uint8(0)},

        {"power", Config::Float(NAN)},                      // W
        {"currents", Config::Tuple(3, Config::Float(NAN))}, // A
        {"voltages", Config::Tuple(3, Config::Float(NAN))}, // V
        {"power_factor", Config::Float(NAN)},               // 0..1
        {"energy_total", Config::Float(NAN)},               // kWh
        {"energy_session", Config::Float(NAN)},             // kWh
        {"rfid", Config::Str("", 0, 8)},

        {"max_current", Config::Uint32(0)},           // mA
        {"max_supported_current", Config::Uint32(0)}, // mA
        {"phases", Config::Uint8(3)},
        {"phase_switch_supported", Config::Bool(false)},
        {"phase_switch_source", Config::Uint8(0)},
        {"failsafe_current", Config::Uint32(0)}, // mA
        {"failsafe_timeout", Config::Uint32(0)}, // s
        {"fast_charging", Config::Bool(false)},

        {"serial", Config::Uint32(0)},
        {"product", Config::Uint32(0)},
        {"firmware", Config::Str("", 0, 15)},

        // True if this charger is controlled by the charge manager.
        {"controlled", Config::Bool(false)},
        {"requested_current", Config::Uint16(0)}, // mA
        {"read_errors", Config::Uint32(0)},
        {"write_errors", Config::Uint32(0)},
    });

    state = ConfigRoot{Config::Object({
        {"chargers", Config::Array({},
            &state_chargers_prototype,
            0, OPTIONS_CM_MODBUS_TCP_MAX_CHARGERS(), Config::type_id<Config::ConfObject>()
        )}
    })};
}

void CMModbusTCP::setup()
{
    api.restorePersistentConfig("cm_modbus_tcp/config", &config);

    initialized = true;

    const Config *chargers_conf = static_cast<const Config *>(config.get("chargers"));
    charger_count = chargers_conf->count();

    if (charger_count == 0) {
        return;
    }

    chargers = std::make_unique<Charger[]>(charger_count);
    state.get("chargers")->setCount(charger_count);

    for (size_t i = 0; i < charger_count; ++i) {
        const Config *charger_conf = static_cast<const Config *>(chargers_conf->get(i));
        Charger &charger = chargers[i];

        snprintf(charger.log_prefix, sizeof(charger.log_prefix), "Charger %u: ", static_cast<uint8_t>(i));

        charger.client = std::make_unique<KebaClient>(static_cast<uint8_t>(i), charger.log_prefix, modbus_tcp_client.get_pool());

        charger.client->setup(charger_conf->get("host")->asEphemeralCStr(),
                              static_cast<uint16_t>(charger_conf->get("port")->asUint()),
                              static_cast<uint8_t>(charger_conf->get("device_address")->asUint()),
                              model_from_type(charger_conf->get("type")->asEnum<CMModbusTCPChargerType>()));

        charger.client->set_failsafe(static_cast<uint16_t>(charger_conf->get("failsafe_timeout")->asUint()),
                                     static_cast<uint16_t>(charger_conf->get("failsafe_current")->asUint()));

        charger.client->set_update_callback([this, i]() {
            this->update_state(i);
        });
    }

    task_scheduler.scheduleOnce([this]() {
        for (size_t i = 0; i < charger_count; ++i) {
            chargers[i].client->start();
        }
    });

    // The update callback is only called after complete poll cycles: Also notice lost connections.
    task_scheduler.scheduleUncancelable([this]() {
        for (size_t i = 0; i < charger_count; ++i) {
            if (!chargers[i].client->is_fresh()) {
                this->update_state(i);
            }
        }
    }, 1_s, 1_s);
}

void CMModbusTCP::register_urls()
{
    api.addPersistentConfig("cm_modbus_tcp/config", &config);
    api.addState("cm_modbus_tcp/state", &state);
}

void CMModbusTCP::pre_reboot()
{
    for (size_t i = 0; i < charger_count; ++i) {
        chargers[i].client->stop();
    }
}

KebaClient *CMModbusTCP::get_client(size_t charger_index)
{
    if (charger_index >= charger_count) {
        return nullptr;
    }

    return chargers[charger_index].client.get();
}

static float value_or_nan(const KebaClient *client, KebaValue value, float scale)
{
    return client->has_value(value) ? static_cast<float>(client->get_value(value)) * scale : NAN;
}

void CMModbusTCP::update_state(size_t charger_index)
{
    const KebaClient *client = chargers[charger_index].client.get();
    Config *s = static_cast<Config *>(state.get("chargers")->get(charger_index));
    const keba::Model model = client->get_model();
    const bool valid = client->is_fresh();

    s->get("connected")->updateBool(client->is_connected());
    s->get("valid")->updateBool(valid);
    s->get("controlled")->updateBool(client->get_control_enabled());
    s->get("requested_current")->updateUint(client->get_requested_current());
    s->get("read_errors")->updateUint(client->get_read_error_count());
    s->get("write_errors")->updateUint(client->get_write_error_count());

    if (!valid) {
        // Keep the last values, "valid" tells whether they can be trusted.
        return;
    }

    s->get("last_update")->updateUptime(client->get_last_complete_cycle());

    const uint32_t charging_state = client->get_value(KebaValue::ChargingState);
    const uint32_t cable_state = client->get_value(KebaValue::CableState);

    s->get("charging_state")->updateUint(charging_state);
    s->get("cable_state")->updateUint(cable_state);
    s->get("error_code")->updateUint(client->get_value(KebaValue::ErrorCode));
    s->get("charger_state")->updateUint(static_cast<uint8_t>(keba::charger_state(charging_state, cable_state)));

    s->get("power")->updateFloat(value_or_nan(client, KebaValue::ActivePower, 0.001f));

    Config *currents = static_cast<Config *>(s->get("currents"));
    currents->get(0)->updateFloat(value_or_nan(client, KebaValue::CurrentL1, 0.001f));
    currents->get(1)->updateFloat(value_or_nan(client, KebaValue::CurrentL2, 0.001f));
    currents->get(2)->updateFloat(value_or_nan(client, KebaValue::CurrentL3, 0.001f));

    Config *voltages = static_cast<Config *>(s->get("voltages"));
    voltages->get(0)->updateFloat(value_or_nan(client, KebaValue::VoltageL1, 1.0f));
    voltages->get(1)->updateFloat(value_or_nan(client, KebaValue::VoltageL2, 1.0f));
    voltages->get(2)->updateFloat(value_or_nan(client, KebaValue::VoltageL3, 1.0f));

    s->get("power_factor")->updateFloat(value_or_nan(client, KebaValue::PowerFactor, 0.001f));

    const uint32_t firmware = client->get_value(KebaValue::Firmware);

    s->get("energy_total")->updateFloat(client->has_value(KebaValue::TotalEnergy)
                                        ? keba::energy_kwh(model, firmware, client->get_value(KebaValue::TotalEnergy))
                                        : NAN);
    s->get("energy_session")->updateFloat(client->has_value(KebaValue::SessionEnergy)
                                          ? keba::energy_kwh(model, firmware, client->get_value(KebaValue::SessionEnergy))
                                          : NAN);

    char rfid[9] = "";

    if (client->has_value(KebaValue::RFIDCard) && client->get_value(KebaValue::RFIDCard) != 0) {
        snprintf(rfid, sizeof(rfid), "%08lX", client->get_value(KebaValue::RFIDCard));
    }

    s->get("rfid")->updateString(rfid);

    s->get("max_current")->updateUint(client->get_value(KebaValue::MaxChargingCurrent));
    s->get("max_supported_current")->updateUint(client->get_value(KebaValue::MaxSupportedCurrent));
    s->get("phases")->updateUint(client->get_phases());
    s->get("phase_switch_supported")->updateBool(client->phase_switch_supported());
    s->get("phase_switch_source")->updateUint(client->get_value(KebaValue::PhaseSwitchSource));
    s->get("failsafe_current")->updateUint(client->get_value(KebaValue::FailsafeCurrent));
    s->get("failsafe_timeout")->updateUint(client->get_value(KebaValue::FailsafeTimeout));
    s->get("fast_charging")->updateBool(client->has_value(KebaValue::FastChargingState) && client->get_value(KebaValue::FastChargingState) != 0);

    s->get("serial")->updateUint(client->get_value(KebaValue::SerialNumber));
    s->get("product")->updateUint(client->get_value(KebaValue::Product));

    char firmware_str[16];
    keba::format_firmware(model, firmware, firmware_str, sizeof(firmware_str));
    s->get("firmware")->updateString(firmware_str);
}
