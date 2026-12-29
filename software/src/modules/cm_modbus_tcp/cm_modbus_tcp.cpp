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
        // The charge manager reuses the current of a charger that is not reachable anymore,
        // assuming that the charger stops charging on its own. This is what the failsafe is for.
        // 0: Don't touch the failsafe settings of the charger.
        // Long enough to ride through a reboot of this device: A reboot was measured to leave the charger without updates for 30 s.
        {"failsafe_timeout", Config::Uint(60, 0, keba::FAILSAFE_TIMEOUT_MAX_S)},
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
                return "Failsafe timeout has to be 0 or at least 15 seconds";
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
        // Name as configured when the device was started.
        {"name", Config::Str("", 0, 32)},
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

        state.get("chargers")->get(i)->get("name")->updateString(charger_conf->get("name")->asString());

        charger.client = std::make_unique<KebaClient>(static_cast<uint8_t>(i), charger.log_prefix, modbus_tcp_client.get_pool());

        charger.client->setup(charger_conf->get("host")->asEphemeralCStr(),
                              static_cast<uint16_t>(charger_conf->get("port")->asUint()),
                              static_cast<uint8_t>(charger_conf->get("device_address")->asUint()),
                              model_from_type(charger_conf->get("type")->asEnum<CMModbusTCPChargerType>()));

        charger.client->set_failsafe(static_cast<uint16_t>(charger_conf->get("failsafe_timeout")->asUint()),
                                     static_cast<uint16_t>(charger_conf->get("failsafe_current")->asUint()));

        charger.client->set_update_callback([this, i]() {
            this->update_state(i);
            this->update_manager(i);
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

int CMModbusTCP::find_charger(const char *host)
{
    const Config *chargers_conf = static_cast<const Config *>(config.get("chargers"));

    for (size_t i = 0; i < charger_count; ++i) {
        if (chargers_conf->get(i)->get("host")->asString().equalsIgnoreCase(host)) {
            return static_cast<int>(i);
        }
    }

    return -1;
}

void CMModbusTCP::register_manager(size_t charger_index, ManagerUpdateCallback &&callback)
{
    if (charger_index >= charger_count) {
        return;
    }

    chargers[charger_index].manager_callback = std::move(callback);
    chargers[charger_index].client->set_control_enabled(true);
}

void CMModbusTCP::apply_allocation(size_t charger_index, bool ignore_allocation, uint16_t allocated_current, int8_t allocated_phases)
{
    if (charger_index >= charger_count) {
        return;
    }

    KebaClient *client = chargers[charger_index].client.get();

    if (ignore_allocation) {
        // "Ignore allocation" is sent while the charge manager does not know the state of all chargers yet,
        // for example directly after a reboot: Don't change what the charger does. But its failsafe timer
        // has to be reset, or a running charge is interrupted: Keep writing the limit that is active right now.
        if (!client->has_requested_current() && client->is_fresh() && client->has_value(KebaValue::MaxChargingCurrent)) {
            client->set_current(static_cast<uint16_t>(std::min<uint32_t>(client->get_value(KebaValue::MaxChargingCurrent), 32000)));
        }

        return;
    }

    client->set_current(allocated_current);

    if (!chargers[charger_index].phase_switch_ineffective && (allocated_phases == 1 || allocated_phases == 3)) {
        client->set_phases(static_cast<uint8_t>(allocated_phases));
    }
}

// How long the charger may stay "not ready" with a current limit set before
// we assume that something else blocks it, for example a missing authorization.
static constexpr micros_t NOT_READY_GRACE_TIME = 20_s;

// Without a current limit offered we can't see whether the charger is still blocked: Try again after this time.
static constexpr micros_t BLOCKED_RETRY_INTERVAL = 2_min;

// How long the vehicle has to ignore the offered current before it counts as "stopped charging on its own".
// Short pauses, for example while the vehicle reacts to a changed limit, must not count.
static constexpr micros_t CAR_STOPPED_CHARGING_TIME = 30_s;

// The charger may round the current limit that it reports back.
static constexpr uint32_t CURRENT_ROUNDING_TOLERANCE_MA = 100;

// Phase currents below this are not considered as "this phase is in use".
static constexpr uint32_t ACTIVE_PHASE_THRESHOLD_MA = 300;

// How long more than one phase may carry current while the charger reports to be switched to one phase,
// before phase switching is considered as not working.
static constexpr micros_t PHASE_MISMATCH_TIME = 20_s;

void CMModbusTCP::update_manager(size_t charger_index)
{
    Charger &charger = chargers[charger_index];

    if (!charger.manager_callback) {
        return;
    }

    const KebaClient *client = charger.client.get();

    if (!client->is_fresh()
     || !client->has_value(KebaValue::ChargingState)
     || !client->has_value(KebaValue::CableState)
     || !client->has_value(KebaValue::MaxSupportedCurrent)) {
        // Without updates the charge manager will consider this charger as unreachable.
        return;
    }

    const micros_t now = now_us();
    const keba::Model model = client->get_model();
    const uint32_t charging_state = client->get_value(KebaValue::ChargingState);
    const uint32_t cable_state = client->get_value(KebaValue::CableState);
    const uint8_t charger_state = static_cast<uint8_t>(keba::charger_state(charging_state, cable_state));
    const uint16_t written_current = client->get_written_current();
    const bool current_offered = written_current != UINT16_MAX && written_current >= keba::CURRENT_MIN_MA;

    if (charger_state != charger.last_charger_state || charger.last_state_change == 0_us) {
        if (charger_state == static_cast<uint8_t>(keba::ChargerState::NotConnected)
         || charger_state == static_cast<uint8_t>(keba::ChargerState::Charging)) {
            charger.car_stopped_charging = 0;
            charger.stopped_since = 0_us;
        }
        else if (charger.last_charger_state == static_cast<uint8_t>(keba::ChargerState::Charging)
              && charger_state == static_cast<uint8_t>(keba::ChargerState::ReadyToCharge)) {
            charger.stopped_since = now;
        }

        charger.last_charger_state = charger_state;
        charger.last_state_change = now;
    }

    if (charger.stopped_since != 0_us) {
        if (charger_state != static_cast<uint8_t>(keba::ChargerState::ReadyToCharge) || !current_offered || client->is_switching_phases()) {
            // Not the decision of the vehicle.
            charger.stopped_since = 0_us;
        }
        else if (charger.car_stopped_charging == 0 && deadline_elapsed(charger.stopped_since + CAR_STOPPED_CHARGING_TIME)) {
            // Current is still offered, but the vehicle does not take it anymore.
            charger.car_stopped_charging = std::max<uint32_t>(1, now.to<millis_t>().as<uint32_t>());
        }
    }

    // "Not ready" with a vehicle connected and a current limit set means that the charger itself refuses to charge.
    // The charger reports "suspended" instead if it only waits for us to set a current limit.
    if (keba::vehicle_connected(cable_state) && charging_state == keba::CHARGING_STATE_NOT_READY) {
        if (current_offered) {
            if (charger.not_ready_since == 0_us) {
                charger.not_ready_since = now;
            }
            else if (!charger.blocked && deadline_elapsed(charger.not_ready_since + NOT_READY_GRACE_TIME)) {
                charger.blocked = true;
                charger.blocked_since = now;
            }
        }
        else {
            charger.not_ready_since = 0_us;

            // Being blocked makes the charge manager withdraw the current. If the charger then still reports
            // "not ready" we would never notice that it was unblocked: Let the charge manager try again.
            if (charger.blocked && deadline_elapsed(charger.blocked_since + BLOCKED_RETRY_INTERVAL)) {
                charger.blocked = false;
            }
        }
    }
    else {
        charger.not_ready_since = 0_us;
        charger.blocked = false;
    }

    cm_state_v1 v1;
    memset(&v1, 0, sizeof(v1));

    const bool has_meter = client->has_value(KebaValue::Product) && keba::product_has_energy_meter(model, client->get_value(KebaValue::Product));

    v1.feature_flags = CM_FEATURE_FLAGS_EVSE_MASK;

    if (has_meter) {
        v1.feature_flags |= CM_FEATURE_FLAGS_METER_MASK | CM_FEATURE_FLAGS_METER_PHASES_MASK | CM_FEATURE_FLAGS_METER_ALL_VALUES_MASK;
    }

    if (client->phase_switch_supported()) {
        v1.feature_flags |= CM_FEATURE_FLAGS_PHASE_SWITCH_MASK;
    }

    // The charge manager identifies chargers by a 32 bit UID. Fall back to something stable if the serial number is not known.
    const uint32_t serial = client->get_value(KebaValue::SerialNumber);
    v1.esp32_uid = serial != 0 ? serial : 0x4B450000u + static_cast<uint32_t>(charger_index);

    // Has to change with every update, or the charge manager considers the update as stale.
    v1.evse_uptime = now.to<millis_t>().as<uint32_t>();
    v1.car_stopped_charging = charger.car_stopped_charging;

    const uint32_t max_supported = std::min<uint32_t>(client->get_value(KebaValue::MaxSupportedCurrent), 32000);
    const bool fast_charging = client->has_value(KebaValue::FastChargingState) && client->get_value(KebaValue::FastChargingState) != 0;

    // A supported current of 0 tells the charge manager that this charger is blocked by something else.
    v1.supported_current = charger.blocked ? 0 : static_cast<uint16_t>(max_supported);
    // The charge manager compares this against the allocated current to detect chargers that don't obey.
    // Report what the charger itself says, not what was written: This also reveals ignored writes.
    uint32_t allowed_current = std::min<uint32_t>(client->get_value(KebaValue::MaxChargingCurrent), 32000);

    if (written_current != UINT16_MAX) {
        if (written_current == 0 && charging_state != keba::CHARGING_STATE_CHARGING) {
            // Charging is suspended. Whatever limit is reported now is not in use.
            allowed_current = 0;
        }
        else if (allowed_current > written_current && allowed_current - written_current <= CURRENT_ROUNDING_TOLERANCE_MA) {
            allowed_current = written_current;
        }
    }

    v1.allowed_charging_current = static_cast<uint16_t>(allowed_current);

    v1.iec61851_state = static_cast<uint8_t>(keba::iec_state(charging_state, cable_state));
    v1.charger_state = charger_state;
    // P40 only: While fast charging is active the current limit is ignored by the charger. Report this as charger error.
    v1.error_state = 0;

    if (fast_charging) {
        v1.charger_state = static_cast<uint8_t>(keba::ChargerState::Error);
    }

    uint8_t phases = client->get_phases();
    const uint32_t currents_ma[3] = {
        client->get_value(KebaValue::CurrentL1),
        client->get_value(KebaValue::CurrentL2),
        client->get_value(KebaValue::CurrentL3),
    };

    // The charger only reports to which phase count it switched its contactor output, not what the contactor did.
    // Underestimating the phases would make the charge manager allocate more current than is available.
    size_t active_phases = 0;

    for (size_t i = 0; i < 3; ++i) {
        if (currents_ma[i] >= ACTIVE_PHASE_THRESHOLD_MA) {
            ++active_phases;
        }
    }

    if (!charger.phase_switch_ineffective) {
        if (has_meter && phases == 1 && active_phases > 1 && !client->is_switching_phases()) {
            if (charger.phase_mismatch_since == 0_us) {
                charger.phase_mismatch_since = now;
            }
            else if (deadline_elapsed(charger.phase_mismatch_since + PHASE_MISMATCH_TIME)) {
                charger.phase_switch_ineffective = true;

                logger.printfln("%sCharger reports to be switched to one phase, but %zu phases carry current. "
                                "Is the phase switching contactor missing or broken? "
                                "Handling this charger as three-phase only until the next reboot.",
                                charger.log_prefix, active_phases);
            }
        }
        else {
            charger.phase_mismatch_since = 0_us;
        }
    }

    if (charger.phase_switch_ineffective) {
        phases = 3;
    }

    v1.state_flags = CM_STATE_FLAGS_MANAGED_MASK | CM_STATE_FLAGS_L1_CONNECTED_MASK;

    if (phases == 3) {
        v1.state_flags |= CM_STATE_FLAGS_L2_CONNECTED_MASK | CM_STATE_FLAGS_L3_CONNECTED_MASK;
    }

    if (currents_ma[0] >= ACTIVE_PHASE_THRESHOLD_MA) v1.state_flags |= CM_STATE_FLAGS_L1_ACTIVE_MASK;
    if (currents_ma[1] >= ACTIVE_PHASE_THRESHOLD_MA) v1.state_flags |= CM_STATE_FLAGS_L2_ACTIVE_MASK;
    if (currents_ma[2] >= ACTIVE_PHASE_THRESHOLD_MA) v1.state_flags |= CM_STATE_FLAGS_L3_ACTIVE_MASK;

    static const KebaValue voltage_values[3] = {KebaValue::VoltageL1, KebaValue::VoltageL2, KebaValue::VoltageL3};
    static const KebaValue current_values[3] = {KebaValue::CurrentL1, KebaValue::CurrentL2, KebaValue::CurrentL3};
    const float power_factor = has_meter ? value_or_nan(client, KebaValue::PowerFactor, 0.001f) : NAN;

    for (size_t i = 0; i < 3; ++i) {
        v1.line_voltages[i] = has_meter ? value_or_nan(client, voltage_values[i], 1.0f) : NAN;
        v1.line_currents[i] = has_meter ? value_or_nan(client, current_values[i], 0.001f) : NAN;

        // The charge manager takes a current of exactly 0 as "no meter" and then reserves the full current.
        // WARP Chargers report -1 mA instead for the same reason.
        if (has_meter && client->has_value(current_values[i]) && client->get_value(current_values[i]) == 0) {
            v1.line_currents[i] = -0.001f;
        }
        v1.line_power_factors[i] = power_factor;
    }

    v1.power_total = has_meter ? value_or_nan(client, KebaValue::ActivePower, 0.001f) : NAN;
    v1.energy_rel = NAN;
    v1.energy_abs = (has_meter && client->has_value(KebaValue::TotalEnergy))
                    ? keba::energy_kwh(model, client->get_value(KebaValue::Firmware), client->get_value(KebaValue::TotalEnergy))
                    : NAN;

    cm_state_v2 v2;
    v2.time_since_state_change = (now - charger.last_state_change).to<millis_t>().as<uint32_t>();

    cm_state_v3 v3;
    memset(&v3, 0, sizeof(v3));
    v3.phases = phases & CM_STATE_V3_PHASES_CONNECTED_MASK;

    if (!charger.phase_switch_ineffective && client->can_switch_phases_now()) {
        v3.phases |= CM_STATE_V3_CAN_PHASE_SWITCH_MASK;
    }

    if (!charger.phase_switch_ineffective && client->is_switching_phases()) {
        v3.phases |= CM_STATE_V3_CURRENTLY_SWITCHING_MASK;
    }

    charger.manager_callback(&v1, &v2, &v3);
}
