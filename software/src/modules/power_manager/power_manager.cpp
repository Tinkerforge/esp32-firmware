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

#define TRACE_LOG_PREFIX "charge_manager"

#include "power_manager.h"

#include <type_traits>

#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "tools/printf.h"
#include "tools/string_builder.h"

#include "options.h"
#include "gcc_warnings.h"

#define ENABLE_PM_TRACE 1

#define METER_SLOT_BATTERY_NO_BATTERY (255)

static constexpr micros_t PHASE_SWITCH_TIMEOUT = 2_min;
static constexpr micros_t MAX_PV_METER_AGE           = 125_s; // Reject stale meter data older than 2 minutes
static constexpr micros_t MAX_DYNAMIC_LOAD_METER_AGE =  65_s; // Reject stale meter data older than 1 minute, which is the Modbus TCP reconnect time.

void PowerManager::pre_setup()
{
    // States
    state = Config::Object({
        {"config_error_flags", Config::Uint32(0)},
        {"external_control", Config::Uint32(EXTERNAL_CONTROL_STATE_DISABLED)},
    });

    low_level_state = Config::Object({
        {"power_at_meter", Config::Float(NAN)},
        {"power_at_battery", Config::Float(NAN)},
        {"battery_soc", Config::Float(NAN)},
        {"power_available", Config::Int32(0)},
        {"i_meter", Config::Tuple(3, Config::Int32(0))},
        {"i_pp_max", Config::Tuple(3, Config::Int32(0))},
        {"i_pp_mavg", Config::Tuple(3, Config::Int32(0))},
        {"i_pp", Config::Tuple(3, Config::Int32(0))},
        {"max_current_limited", Config::Int32(0)},
        {"is_3phase", Config::Bool(false)}, // obsolete / phase switcher?
        {"charging_blocked", Config::Uint32(0)},
    });

    config = ConfigRoot{Config::Object({
        {"enabled", Config::Bool(false)},
        {"phase_switching_mode",     Config::Uint8(PHASE_SWITCHING_AUTOMATIC, PHASE_SWITCHING_MAX)},
        {"excess_charging_enable",   Config::Bool(false)},
        {"default_mode",             Config::Enum(ConfigChargeMode::Default)},
        {"meter_slot_grid_power",    Config::Uint8(OPTIONS_POWER_MANAGER_DEFAULT_METER_SLOT(), OPTIONS_METERS_MAX_SLOTS() - 1)},
        {"meter_slot_battery_power", Config::Uint8(METER_SLOT_BATTERY_NO_BATTERY, METER_SLOT_BATTERY_NO_BATTERY)},
        {"battery_mode",             Config::Enum(BatteryPriority::PreferChargers)}, // FIXME: for API stability reasons this member cannot be renamed to battery_priority
        {"battery_target_soc",       Config::Uint8(0)},
        {"battery_inverted",         Config::Bool(false)},
        {"battery_deadzone",         Config::Uint16( 100)}, // in watt
        {"target_power_from_grid",   Config::Int32(    0)}, // in watt, maximum is 1 MW to prevent 32 bit overflows, checked in validator
        {"guaranteed_power",         Config::Uint16(1380)}, // in watt
        {"cloud_filter_mode",        Config::Uint8(CLOUD_FILTER_MEDIUM, CLOUD_FILTER_STRONG)},
    }), [](Config &cfg, ConfigSource /*source*/) -> String {
        const bool excess_charging_enable = cfg.get("excess_charging_enable")->asBool();

        Config *config_psm = static_cast<Config *>(cfg.get("phase_switching_mode"));
        const uint8_t psm = config_psm->asUint8();

        if (psm == PHASE_SWITCHING_AUTOMATIC || psm == PHASE_SWITCHING_EXTERNAL_CONTROL) {
            if (psm == PHASE_SWITCHING_EXTERNAL_CONTROL && excess_charging_enable) {
                return "Can't enable excess charging when external control is enabled for phase switching.";
            }
        } else {
            logger.printfln("Phase switching mode %hhu is no longer supported. Using automatic instead.", psm);
            config_psm->updateUint(PHASE_SWITCHING_AUTOMATIC);
        }

        if (excess_charging_enable) {
            const uint8_t slot_grid    = cfg.get("meter_slot_grid_power"   )->asUint8();
            const uint8_t slot_battery = cfg.get("meter_slot_battery_power")->asUint8();

            if (slot_grid == slot_battery) {
                return "Grid and battery storage cannot use the same power meter";
            }
        }

        const int32_t target_power_from_grid = cfg.get("target_power_from_grid")->asInt32();
        if (target_power_from_grid < -1048576 || 1048576 < target_power_from_grid) {
            return "Target power from grid must be within ±1 MW";
        }

        return {};
    }};

    dynamic_load_config = ConfigRoot{Config::Object({
        {"enabled",                  Config::Bool(false)},
        {"meter_slot_grid_currents", Config::Uint8(OPTIONS_POWER_MANAGER_DEFAULT_METER_SLOT(), OPTIONS_METERS_MAX_SLOTS() - 1)},
        {"current_limit",            Config::Uint32(    0)}, // mA, maximum is 524 A to prevent 32 bit overflows, checked in validator
        {"largest_consumer_current", Config::Uint32(32000)}, // mA, maximum is 524 A to prevent 32 bit overflows, checked in validator
        {"safety_margin_pct",        Config::Uint8( 0, 50)}, // percent
    }), [](const Config &cfg, ConfigSource source) -> String {
        if (cfg.get("enabled")->asBool()) {
            // Check here so that the config can be saved with invalid currents when dynamic load management is disabled.

            const uint32_t current_limit_ma            = cfg.get("current_limit"           )->asUint32();
            const uint32_t largest_consumer_current_ma = cfg.get("largest_consumer_current")->asUint32();

            if (current_limit_ma < 16000) {
                return "Invalid grid current limit. Must be at least 16A.";
            }

            if (current_limit_ma > 524287) {
                return "Invalid grid current limit. Must be at most 524A.";
            }

            if (largest_consumer_current_ma > current_limit_ma) {
                return "Largest consumer current cannot be above grid current limit.";
            }
        }

        return {};
    }};

    // Runtime config
    external_control = Config::Object({
        {"phases_wanted", Config::Uint8(0, 3)},
    });
    external_control_update = ConfigRoot{
        external_control,
        [](Config &conf, ConfigSource source) -> String {
            const uint8_t phases = conf.get("phases_wanted")->asUint8();
            if (phases != 1 && phases != 3)
                return "Invalid value for phases_wanted! Only 1 or 3 are allowed.";
            return {};
        }
    };

#if MODULE_AUTOMATION_AVAILABLE()
    automation.register_action(
        AutomationActionID::PMPhaseSwitch,
        Config::Object({
            {"phases_wanted", Config::Uint8(1)}
        }),
        [this](const Config *cfg) {
            const String err = api.callCommand("power_manager/external_control_update", Config::ConfUpdateObject{{
                {"phases_wanted", cfg->get("phases_wanted")->asUint8()}
            }});
            if (!err.isEmpty()) {
                logger.printfln("Automation couldn't set external_control_update: %s", err.c_str());
            }
        }, nullptr, false);

    automation.register_action(
        AutomationActionID::PMLimitMaxCurrent,
        Config::Object({
            {"current", Config::Int(0, -1, 524287)}, // mA, maximum is 524 A
        }),
        [this](const Config *cfg) {
            int32_t current = cfg->get("current")->asInt();
            if (current == -1) {
                this->reset_max_current_limit();
            } else {
                this->set_max_current_limit(current);
            }
        });

#if MODULE_EM_V1_AVAILABLE()
    automation.register_action(
        AutomationActionID::PMBlockCharge,
        Config::Object({
            {"slot", Config::Uint8(0, 3)},
            {"block", Config::Bool(false)}
        }),
        [this](const Config *cfg) {
            if (this->runtime_data != nullptr) {
                this->runtime_data->charging_blocked.pin[cfg->get("slot")->asUint8()] = static_cast<uint8_t>(cfg->get("block")->asBool());
            } else {
                logger.printfln("PM not enabled for PMBlockCharge");
            }
        });
#endif

    // Trigger is non-functional. Never enable, but register as disabled anyway so that the front-end works correctly.
    automation.register_trigger(
        AutomationTriggerID::PMPowerAvailable,
        Config::Object({
            {"power_available", Config::Bool(false)}
        }),
        nullptr,
        false
    );

    automation.register_trigger(
        AutomationTriggerID::PMGridPowerDraw,
        Config::Object({
            {"drawing_power", Config::Bool(false)}
        }),
        nullptr,
        false
    );
#endif
}

static std::pair<char *, size_t> build_trace_header(bool with_pv, bool with_phases) {
    StringBuilder sb{};
    sb.setCapacity(173 + 196);
    sb.puts("PM");

    if (with_pv) {
        sb.putcn(' ', 22);
        sb.puts("PV");
        sb.putcn(' ', 22);
    }

    if (with_phases) {
        if (with_pv) {
            sb.putc('|');
            sb.putcn(' ', 23);
        } else {
            sb.putcn(' ', 21);
        }
        sb.puts("L1                       |                       L2                       |                       L3");
    }
    sb.putc('\n');

    if (with_pv) {
        sb.puts("mtr(W) bat(W) avl(W)    raw    max    min spread");
    }

    if (with_phases) {
        if (with_pv) {
            sb.putc('|');
        }
        sb.puts(" meter preprc  error adjust    raw    min spread| meter preprc  error adjust    raw    min spread| meter preprc  error adjust    raw    min spread");
    }
    sb.putc('\n');

    sb.shrink();
    size_t length = sb.getLength();
    return {sb.take(), length};
}

void PowerManager::setup()
{
    initialized = true;

    api.restorePersistentConfig("power_manager/config", &config);
    api.restorePersistentConfig("power_manager/dynamic_load_config", &dynamic_load_config);

    debug_protocol.register_backend(this);

    if (phase_switcher_backend != nullptr && phase_switcher_backend->phase_switching_capable_hardware()) {
        api.addFeature("phase_switch");
    }

    bool automation_has_action = false;
#if MODULE_AUTOMATION_AVAILABLE()
    automation_has_action = automation.has_task_with_action(AutomationActionID::PMBlockCharge)
                         || automation.has_task_with_action(AutomationActionID::PMLimitMaxCurrent);
#endif

    phase_switching_mode    = config.get("phase_switching_mode")->asUint8();
    excess_charging_enabled = config.get("excess_charging_enable")->asBool();
    dynamic_load_enabled    = dynamic_load_config.get("enabled")->asBool();

    // Force-enable PM if either PV excess charging or dynamic load management are enabled.
    // Force-disable otherwise.
    if (excess_charging_enabled || dynamic_load_enabled || automation_has_action) {
        config.get("enabled")->updateBool(true);
    } else {
        config.get("enabled")->updateBool(false);
        return;
    }

#if MODULE_AUTOMATION_AVAILABLE()
    automation.set_enabled(AutomationTriggerID::PMGridPowerDraw, true);
#endif

    // Disable static CM when power manager is enabled
    charge_manager.enable_static_cm(false);

    // If the PM is enabled, make sure to override the CM's default current.
    // Do it before allocating runtime_data so that dynamic load management can't be sidestepped.
    zero_limits();

    runtime_data = new(std::nothrow) runtime_data_t{};

    if (runtime_data == nullptr) {
        logger.printfln("No memory for runtime data");
        return;
    }

    runtime_data->cm_limits             = charge_manager.get_limits();
    runtime_data->cm_allocated_currents = charge_manager.get_allocated_currents();

    // Cache config for energy update
    runtime_data->meter_slot_power            = config.get("meter_slot_grid_power" )->asUint8();
    runtime_data->target_power_from_grid_w    = config.get("target_power_from_grid")->asInt32(); // watt
    runtime_data->meter_slot_battery_power    = config.get("meter_slot_battery_power")->asUint8();
    runtime_data->battery_priority            = config.get("battery_mode")->asEnum<BatteryPriority>(); // FIXME: for API stability reasons this member cannot be renamed to battery_priority
    runtime_data->battery_target_soc          = config.get("battery_target_soc")->asUint8();
    runtime_data->battery_inverted            = config.get("battery_inverted")->asBool();
    runtime_data->battery_deadzone_w          = config.get("battery_deadzone")->asUint16(); // watt
    runtime_data->meter_slot_currents         = dynamic_load_config.get("meter_slot_grid_currents")->asUint8();
    runtime_data->supply_cable_max_current_ma = static_cast<int32_t>(charge_manager.get_maximum_available_current()); // milliampere

    if (phase_switching_mode == PHASE_SWITCHING_EXTERNAL_CONTROL) {
        state.get("external_control")->updateUint(EXTERNAL_CONTROL_STATE_UNAVAILABLE);
#if MODULE_AUTOMATION_AVAILABLE()
        automation.set_enabled(AutomationActionID::PMPhaseSwitch, true);
#endif
    }

    // Prepare value count for mavg filters
    size_t power_mavg_span_s;
    switch (config.get("cloud_filter_mode")->asUint8()) {
        default:
        case CLOUD_FILTER_OFF:    power_mavg_span_s =   0; break;
        case CLOUD_FILTER_LIGHT:  power_mavg_span_s = 120; break;
        case CLOUD_FILTER_MEDIUM: power_mavg_span_s = 240; break;
        case CLOUD_FILTER_STRONG: power_mavg_span_s = 480; break;
    }

    size_t values_count;
    if (power_mavg_span_s <= 0) {
        values_count = 1;
    } else {
        values_count = power_mavg_span_s * 1000 / PM_TASK_DELAY_MS;
    }

    const size_t values_count_long_min = 60; // 1 hour @ 1 sample per minute

    // Set up meter power filters if excess charging is enabled
    if (excess_charging_enabled) {
        if (!runtime_data->current_pv_minmax_ma.init(values_count, FilterType::MinMax) || !runtime_data->current_pv_long_min_ma.init(values_count_long_min, FilterType::MinOnly)) {
            logger.printfln("Initialization of excess charging filters failed");
            excess_charging_enabled = false;
        }
    }

    // Calculate constants and set up meter current filters if dynamic load management is enabled
    if (dynamic_load_enabled) {
              int32_t current_limit_ma            = static_cast<int32_t>(dynamic_load_config.get("current_limit"           )->asUint32());
        const int32_t largest_consumer_current_ma = static_cast<int32_t>(dynamic_load_config.get("largest_consumer_current")->asUint32());
        const int32_t safety_margin_pct           = static_cast<int32_t>(dynamic_load_config.get("safety_margin_pct"       )->asUint8());

        constexpr size_t min_filter_length = 4 * 60 * 1000 / PM_TASK_DELAY_MS; // 4min
        constexpr size_t preproc_filter_length = 10 * 1000 / PM_TASK_DELAY_MS; // 10s

        for (size_t i = 0; i < ARRAY_SIZE(runtime_data->currents_phase_min_ma); i++) {
            bool success;
            success  = runtime_data->currents_phase_min_ma[i].init(min_filter_length, FilterType::MinOnly);
            success &= runtime_data->currents_phase_long_min_ma[i].init(values_count_long_min, FilterType::MinOnly);

            success &= runtime_data->currents_phase_preproc_max_ma[i].init(preproc_filter_length, FilterType::MaxOnly);
            success &= runtime_data->currents_phase_preproc_mavg_ma[i].init(preproc_filter_length);

            if (!success) {
                logger.printfln("Initialization of dynamic load filters failed");
                current_limit_ma = 0;
                break;
            }
        }

        const int32_t circuit_breaker_trip_point_ma = current_limit_ma * 7 / 5; // limit + 40%
        const int32_t max_possible_ma = circuit_breaker_trip_point_ma - largest_consumer_current_ma;
        runtime_data->target_phase_current_ma = std::min(max_possible_ma, current_limit_ma) * (100 - safety_margin_pct) / 100;

        runtime_data->phase_current_max_increase_ma = runtime_data->target_phase_current_ma / 2; // Cap maximum ramp-up for safety. Might not be necessary.

        runtime_data->currents_phase_preproc_mavg_limit        = runtime_data->target_phase_current_ma * 11 / 10; // target + 10%
        runtime_data->currents_phase_preproc_interpolate_limit = runtime_data->target_phase_current_ma *  6 /  5; // target + 20%
        runtime_data->currents_phase_preproc_interpolate_interval_quantized = (runtime_data->currents_phase_preproc_interpolate_limit - runtime_data->currents_phase_preproc_mavg_limit) / runtime_data->currents_phase_preproc_interpolate_quantization_factor;

        //logger.printfln("cb trip %i  max %i  target phase current %i  max inc %i  pp mavg limit %i  pp int limit %i", circuit_breaker_trip_point_ma, max_possible_ma, target_phase_current_ma, phase_current_max_increase_ma, currents_phase_preproc_mavg_limit, currents_phase_preproc_interpolate_limit);
    }

    // Check for incomplete configuration after as much as possible has been set up.
    bool power_meter_available = false;
    bool current_meter_available = false;
#if MODULE_METERS_AVAILABLE()
    float unused_power;
    if (meters.get_power(runtime_data->meter_slot_power, &unused_power) == MeterValueAvailability::Unavailable) {
        runtime_data->meter_slot_power = std::numeric_limits<decltype(runtime_data->meter_slot_power)>::max();
    } else {
        power_meter_available = true;
    }

    if (runtime_data->meter_slot_battery_power < METER_SLOT_BATTERY_NO_BATTERY) {
        if (meters.get_power(runtime_data->meter_slot_battery_power, &unused_power) == MeterValueAvailability::Unavailable) {
            runtime_data->meter_slot_battery_power = std::numeric_limits<decltype(runtime_data->meter_slot_battery_power)>::max();
            logger.printfln("Battery storage configured but meter can't provide power values.");
        } else {
            runtime_data->have_battery = true;
        }
    }

    if (!runtime_data->have_battery) {
        runtime_data->power_at_battery_raw_w = 0;
    }

    float unused_meter_currents[INDEX_CACHE_CURRENT_COUNT];
    if (meters.get_currents(runtime_data->meter_slot_currents, unused_meter_currents) == MeterValueAvailability::Unavailable) {
        runtime_data->meter_slot_currents = std::numeric_limits<decltype(runtime_data->meter_slot_currents)>::max();
    } else {
        current_meter_available = true;
    }

#endif
    if (excess_charging_enabled && !power_meter_available) {
        set_config_error(PM_CONFIG_ERROR_FLAGS_EXCESS_NO_METER_MASK);
        logger.printfln("Excess charging enabled but configured meter can't provide power values.");
    }

    if (dynamic_load_enabled && !current_meter_available) {
        set_config_error(PM_CONFIG_ERROR_FLAGS_DLM_NO_METER_MASK);
        logger.printfln("Dynamic load management enabled but configured meter can't provide current values.");
    }

    task_scheduler.scheduleOnce([this]() {
        // Can't check for chargers in setup() because CM's setup() hasn't run yet to load the charger configuration.
        if (api.getState("charge_manager/config")->get("enable_charge_manager")->asBool()) {
            if (charge_manager.get_charger_count() <= 0) {
                logger.printfln("No chargers configured. Won't try to distribute energy.");
                set_config_error(PM_CONFIG_ERROR_FLAGS_NO_CHARGERS_MASK);
            }
        } else {
            logger.printfln("Charge manager not enabled. Won't try to distribute energy.");
        }
    });

    if (runtime_data->supply_cable_max_current_ma == 0) {
        logger.printfln("No maximum current configured for chargers. Disabling energy distribution.");
        set_config_error(PM_CONFIG_ERROR_FLAGS_NO_MAX_CURRENT_MASK);
        return;
    }

    // supply_cable_max_current_ma must be set before reset
    reset_max_current_limit();

    auto th = build_trace_header(excess_charging_enabled, dynamic_load_enabled);
    runtime_data->trace_header = th.first;
    runtime_data->trace_header_length = th.second;

    task_scheduler.scheduleUncancelable([this]() {
        this->update_data();
        this->update_energy();
    }, millis_t{PM_TASK_DELAY_MS}, millis_t{PM_TASK_DELAY_MS});
}

void PowerManager::register_urls()
{
    api.addState("power_manager/state", &state);

    api.addPersistentConfig("power_manager/config", &config);
    api.addPersistentConfig("power_manager/dynamic_load_config", &dynamic_load_config);

    api.addState("power_manager/low_level_state", &low_level_state);

    api.addState("power_manager/external_control", &external_control);

    if (phase_switcher_backend != nullptr
        && ((MODULE_EM_V1_AVAILABLE() && runtime_data != nullptr && !excess_charging_enabled && phase_switching_mode == PHASE_SWITCHING_EXTERNAL_CONTROL)
            || !config.get("enabled")->asBool())
        && phase_switcher_backend->is_external_control_allowed() && phase_switcher_backend->phase_switching_capable_configuration()) {

        // If external phase switching is enabled, assume that the last requested amount of phases
        // is whatever the contactor is switched to at the moment, in order to preserve
        // that across a reboot. This will still fail on a power cycle or bricklet update,
        // which set the contactor back to single phase.
        const uint32_t phases = phase_switcher_backend->get_phases();
        external_control.get("phases_wanted")->updateUint(phases);

        logger.printfln("External phase switching API enabled, starting with %lup", phases);

        if (MODULE_EM_V1_AVAILABLE() && !dynamic_load_enabled) {
            // Try to enable faster allocator runs because the EM Phase Switcher needs it.
            charge_manager.enable_fast_single_charger_mode(true); // TODO Needs fixing
        }

#if MODULE_AUTOMATION_AVAILABLE()
        automation.set_enabled(AutomationActionID::PMPhaseSwitch, true);
#endif

        task_scheduler.scheduleUncancelable([this](){
            uint32_t ext_state = EXTERNAL_CONTROL_STATE_AVAILABLE;
            switch(phase_switcher_backend->get_phase_switching_state()) {
                case PhaseSwitcherBackend::SwitchingState::Error:
                    ext_state = EXTERNAL_CONTROL_STATE_UNAVAILABLE;
                    break;
                case PhaseSwitcherBackend::SwitchingState::Busy:
                    ext_state = EXTERNAL_CONTROL_STATE_SWITCHING;
                    break;
                case PhaseSwitcherBackend::SwitchingState::Ready:
                    // ext_state is already EXTERNAL_CONTROL_STATE_AVAILABLE, nothing to do
                    break;
                default:
                    esp_system_abort("Unexpected value of phase_switcher_backend->get_phase_switching_state()");
            }

            state.get("external_control")->updateUint(ext_state);
        }, 1_s, 1_s);
    }

    if (phase_switcher_backend != nullptr) {
        // Always register API so that external control can be switched on at runtime.
        api.addCommand("power_manager/external_control_update", &external_control_update, {}, [this](Language /*language*/, String &errmsg) {
            this->switch_phases(external_control_update.get("phases_wanted")->asUint8(), errmsg, true);
        }, true);

        // Update phase information even when PM is disabled because the back-end might change state by itself.
        task_scheduler.scheduleUncancelable([this]() {
            low_level_state.get("is_3phase")->updateBool(phase_switcher_backend->get_phases() == 3);
        }, 500_ms);
    }

#if MODULE_AUTOMATION_AVAILABLE()
    automation.register_on_config_applied([this]() {
        if (!config.get("enabled")->asBool() || runtime_data == nullptr) { // TODO Change when applying config without reboot.
            return;
        }

        if (!automation.has_task_with_action(AutomationActionID::PMLimitMaxCurrent)) {
            reset_max_current_limit();
        }

        if (!automation.has_task_with_action(AutomationActionID::PMBlockCharge)) {
            runtime_data->charging_blocked.combined = 0;
        }
    });
#endif
}

void PowerManager::register_phase_switcher_backend(PhaseSwitcherBackend *backend)
{
    if (boot_stage > BootStage::SETUP) {
        esp_system_abort("Must register phase switcher backend in (pre)setup");
    }

    if (phase_switcher_backend == nullptr || backend->get_phase_switcher_priority() > phase_switcher_backend->get_phase_switcher_priority()) {
        phase_switcher_backend = backend;
    }
}

void PowerManager::zero_limits()
{
    CurrentLimits *limits = runtime_data == nullptr ? charge_manager.get_limits() : runtime_data->cm_limits;

    // Zero all limits and timestamps, includes PV "phase"
    memset(limits, 0, sizeof(*limits));
}

[[gnu::noinline]]
[[gnu::noreturn]]
static void abort_on_invalid_history_length(int32_t history_length)
{
    esp_system_abortf<52>("Invalid minmax filter history length %li", history_length);
}

void PowerManager::update_data()
{
#if MODULE_METERS_AVAILABLE()
    if (meters.get_power(runtime_data->meter_slot_power, &runtime_data->power_at_meter_raw_w, MAX_PV_METER_AGE) != MeterValueAvailability::Fresh) {
        runtime_data->power_at_meter_raw_w = NAN;
    }

    low_level_state.get("power_at_meter")->updateFloat(runtime_data->power_at_meter_raw_w);

    if (runtime_data->have_battery) {
        if (meters.get_power(runtime_data->meter_slot_battery_power, &runtime_data->power_at_battery_raw_w, MAX_PV_METER_AGE) != MeterValueAvailability::Fresh) {
            runtime_data->power_at_battery_raw_w = NAN;
        }

        if (meters.get_soc(runtime_data->meter_slot_battery_power, &runtime_data->battery_soc_raw, MAX_PV_METER_AGE) != MeterValueAvailability::Fresh) {
            runtime_data->battery_soc_raw = NAN;
        }

        if (!isnan(runtime_data->power_at_battery_raw_w)) {
            if (runtime_data->battery_inverted) {
                runtime_data->power_at_battery_raw_w *= -1;
            }
        }

        low_level_state.get("power_at_battery")->updateFloat(runtime_data->power_at_battery_raw_w);
        low_level_state.get("battery_soc"     )->updateFloat(runtime_data->battery_soc_raw);
    }
#endif

#if MODULE_AUTOMATION_AVAILABLE()
    if (!isnan(runtime_data->power_at_meter_raw_w)) {
        TristateBool drawing_power = static_cast<TristateBool>(runtime_data->power_at_meter_raw_w > 0);
        if (drawing_power != runtime_data->automation_drawing_power_last && boot_stage > BootStage::SETUP) {
            automation.trigger(AutomationTriggerID::PMGridPowerDraw, nullptr, this);
            runtime_data->automation_drawing_power_last = drawing_power;
        }
    }
#endif


    if (dynamic_load_enabled) {
        const size_t index_cache_current_count = 3;
        float meter_currents[index_cache_current_count];

#if MODULE_METERS_AVAILABLE()
        static_assert(INDEX_CACHE_CURRENT_COUNT == 3); // Constant only available when Meters module is available.
        MeterValueAvailability ret = meters.get_currents(runtime_data->meter_slot_currents, meter_currents, MAX_DYNAMIC_LOAD_METER_AGE);
        if (ret != MeterValueAvailability::Fresh)
#else
        // Unconditionally execute block
#endif
        { // Don't place bracket in sections removed by precompiler to make VSCode happy
            for (size_t i = 0; i < index_cache_current_count; i++) {
                meter_currents[i] = NAN;
            }
        }

        for (size_t i = 0; i < index_cache_current_count; i++) {
            float meter_current_a = meter_currents[i];
            if (!isnan(meter_current_a)) {
                // TODO Store in low_level_state

                int32_t raw_current_ma = static_cast<int32_t>(meter_current_a * 1000);
                runtime_data->currents_at_meter_raw_ma[i] = raw_current_ma;
            } else {
                runtime_data->currents_at_meter_raw_ma[i] = INT32_MAX;
            }
        }
    }
}

static int32_t clamp_float_to_2MW_int(float in_w)
{
    if (in_w < -2097152.0f) {
        return -2097152;
    }
    if (in_w > 2097152.0f) {
        return 2097152;
    }
    return static_cast<int32_t>(in_w);
}

void PowerManager::update_energy()
{
#if ENABLE_PM_TRACE
    char trace_log[384];
    size_t trace_log_len = 0;
#endif

    if (!excess_charging_enabled) {
        runtime_data->power_available_w = INT32_MAX;
    } else {
        int32_t p_error_w;

        if (isnan(runtime_data->power_at_meter_raw_w) || (runtime_data->have_battery && isnan(runtime_data->power_at_battery_raw_w))) {
            if (!runtime_data->printed_skipping_energy_update) {
                logger.printfln("PV excess charging unavailable because power values are not available (yet).");
                runtime_data->printed_skipping_energy_update = true;
            }

            runtime_data->power_available_w = INT32_MAX;
        } else {
            if (runtime_data->printed_skipping_energy_update) {
                logger.printfln("PV excess charging available because power values are now available.");
                runtime_data->printed_skipping_energy_update = false;
            }

            // Grid: +import -export
            int32_t power_grid_raw_w = clamp_float_to_2MW_int(runtime_data->power_at_meter_raw_w);
            int32_t power_combined_raw_w;

            if (runtime_data->have_battery) {
                // Battery: +charging -discharging
                int32_t power_battery_w = clamp_float_to_2MW_int(runtime_data->power_at_battery_raw_w);

                // Always avoid discharging the battery (negative values), but when the battery is charging (positive values),
                // taking its power means prioritizing chargers, ignoring its power means prioritizing the battery.
                if (power_battery_w > 0) {
                    if (runtime_data->battery_priority == BatteryPriority::PreferBattery) {
                        power_battery_w = 0;
                    } else if (runtime_data->battery_priority == BatteryPriority::TargetSOC) {
                        if (isnan(runtime_data->battery_soc_raw)) {
                            // SOC unknown; let the battery do its thing.
                            power_battery_w = 0;
                        } else {
                            const uint8_t soc = static_cast<uint8_t>(runtime_data->battery_soc_raw);
                            if (soc < runtime_data->battery_target_soc) {
                                // Battery below target SOC; let it charge.
                                power_battery_w = 0;
                            }
                        }
                    } else {
                        // Nothing to do if chargers are preferred.
                        // Take charging power from battery and give it to chargers.
                    }
                }

                int32_t power_grid_adjusted_w = power_grid_raw_w;

                if (power_grid_adjusted_w > 0) {
                    if (power_grid_adjusted_w > runtime_data->battery_deadzone_w) {
                        power_grid_adjusted_w -= runtime_data->battery_deadzone_w;
                    } else {
                        power_grid_adjusted_w = 0;
                    }
                } else if (power_grid_adjusted_w < 0) {
                    if (power_grid_adjusted_w < -runtime_data->battery_deadzone_w) {
                        power_grid_adjusted_w += runtime_data->battery_deadzone_w;
                    } else {
                        power_grid_adjusted_w = 0;
                    }
                } // Nothing to do if power_grid_adjusted_w == 0.

                // Combined: +deficit from +grid import and -discharging
                //           -surplus from -grid export and +charging
                // Therefore, battery power must be subtracted.
                power_combined_raw_w = power_grid_adjusted_w - power_battery_w;
            } else {
                // No battery, use grid power as-is.
                power_combined_raw_w = power_grid_raw_w;
            }

            p_error_w = runtime_data->target_power_from_grid_w - power_combined_raw_w;

#if MODULE_EM_V1_AVAILABLE()
            if (p_error_w > 200) {
                em_v1.update_grid_balance_led(EmRgbLed::GridBalance::Export);
            } else if (p_error_w < -200) {
                em_v1.update_grid_balance_led(EmRgbLed::GridBalance::Import);
            } else {
                em_v1.update_grid_balance_led(EmRgbLed::GridBalance::Balanced);
            }
#endif

            // Excess charging uses an adaptive P controller to adjust available power.
            int32_t p_adjust_w;
            int32_t cm_allocated_power_w = runtime_data->cm_allocated_currents->pv * 23 / 100; // * 230 / 1000; ma -> watt

            if (cm_allocated_power_w <= 0) {
                // When no power was allocated to any charger, use p=1 so that the threshold for switching on can be reached properly.
                p_adjust_w = p_error_w;

                // Sanity check
                if (cm_allocated_power_w < 0) {
                    logger.printfln("Negative cm_allocated_power_w: %li  cm_allocated_currents(%i %i %i %i)",
                        cm_allocated_power_w,
                        runtime_data->cm_allocated_currents->pv,
                        runtime_data->cm_allocated_currents->l1,
                        runtime_data->cm_allocated_currents->l2,
                        runtime_data->cm_allocated_currents->l3);
                    cm_allocated_power_w = 0;
                }
            } else {
                // Some EVs may only be able to adjust their charge power in steps of 1500W,
                // so smaller factors are required for smaller errors.
                int32_t p_error_abs_w = abs(p_error_w);
                if (p_error_abs_w < 1000) {
                    // Use p=0.5 for small differences so that the controller can converge without oscillating too much.
                    p_adjust_w = p_error_w / 2;
                } else if (p_error_abs_w < 1500) {
                    // Use p=0.75 for medium differences so that the controller can converge reasonably fast while still avoiding too many oscillations.
                    p_adjust_w = p_error_w * 3 / 4;
                } else {
                    // Use p=0.875 for large differences so that the controller can converge faster.
                    p_adjust_w = p_error_w * 7 / 8;
                }
            }

            runtime_data->power_available_w = cm_allocated_power_w + p_adjust_w;
        }
    }

    low_level_state.get("power_available")->updateInt(runtime_data->power_available_w);

    if (runtime_data->power_available_w == INT32_MAX) {
        runtime_data->cm_limits->raw.pv = 0;
        runtime_data->cm_limits->min.pv = 0;
        runtime_data->cm_limits->spread.pv = 0;
        runtime_data->cm_limits->max_pv = 0;

        runtime_data->cm_limits->min_expiration_ts[0] = 0_us;
        runtime_data->cm_limits->max_pv_expiration_ts = 0_us;

        // No need to force an immediate allocator run because excess charging is not safety-critical.
    } else {
        int32_t pv_raw_ma = runtime_data->power_available_w * 100 / 23; // * 1000 / 230
        runtime_data->current_pv_minmax_ma.update(pv_raw_ma);

        if (runtime_data->current_long_min_iterations == 0) {
            runtime_data->current_pv_long_min_ma.update(runtime_data->current_pv_floating_min_ma);

            runtime_data->current_pv_floating_min_ma = pv_raw_ma;
        } else {
            if (pv_raw_ma < runtime_data->current_pv_floating_min_ma) {
                runtime_data->current_pv_floating_min_ma = pv_raw_ma;
            }
        }

        int32_t pv_long_min_ma = std::min(runtime_data->current_pv_floating_min_ma, runtime_data->current_pv_long_min_ma.get_min());

        runtime_data->cm_limits->raw.pv = pv_raw_ma;
        runtime_data->cm_limits->min.pv = runtime_data->current_pv_minmax_ma.get_min();
        runtime_data->cm_limits->max_pv = runtime_data->current_pv_minmax_ma.get_max();
        runtime_data->cm_limits->spread.pv = pv_long_min_ma;

        runtime_data->cm_limits->min_expiration_ts[0] = runtime_data->current_pv_minmax_ma.get_min_expiration_ts();
        runtime_data->cm_limits->max_pv_expiration_ts = runtime_data->current_pv_minmax_ma.get_max_expiration_ts();

#if ENABLE_PM_TRACE
        // Raw power values are guaranteed not to be NaN here.
        trace_log_len += snprintf_u(trace_log + trace_log_len, sizeof(trace_log) - trace_log_len, "%6li %6li %6li %6li %6li %6li %6li",
            static_cast<int32_t>(runtime_data->power_at_meter_raw_w), static_cast<int32_t>(runtime_data->power_at_battery_raw_w), runtime_data->power_available_w,
            pv_raw_ma, runtime_data->current_pv_minmax_ma.get_max(), runtime_data->current_pv_minmax_ma.get_min(), pv_long_min_ma);
#endif
    }

    // Cache low-level state configs
    Config *state_i_meter   = static_cast<Config *>(low_level_state.get("i_meter"));
    Config *state_i_pp_max  = static_cast<Config *>(low_level_state.get("i_pp_max"));
    Config *state_i_pp_mavg = static_cast<Config *>(low_level_state.get("i_pp_mavg"));
    Config *state_i_pp      = static_cast<Config *>(low_level_state.get("i_pp"));

    for (size_t cm_phase = 1; cm_phase <= 3; cm_phase++) {
        if (!dynamic_load_enabled) {
            runtime_data->cm_limits->raw[cm_phase]    = runtime_data->max_current_limited_ma;
            runtime_data->cm_limits->min[cm_phase]    = runtime_data->max_current_limited_ma;
            runtime_data->cm_limits->spread[cm_phase] = runtime_data->max_current_limited_ma;

            runtime_data->cm_limits->min_expiration_ts[cm_phase] = 0_us;
        } else {
            size_t pm_phase = cm_phase - 1; // PM is 0-based but CM is 1-based because of PV@0

            int32_t phase_current_meter_ma = runtime_data->currents_at_meter_raw_ma[pm_phase];

            if (phase_current_meter_ma == INT32_MAX) {
                if (!runtime_data->printed_skipping_currents_update && cm_phase == 1) {
                    logger.printfln("Dynamic load management unavailable because current values are not available (yet).");
                    runtime_data->printed_skipping_currents_update = true;
                }

                runtime_data->cm_limits->raw[cm_phase] = 0;
                runtime_data->cm_limits->min[cm_phase] = 0;
                runtime_data->cm_limits->spread[cm_phase] = 0;

                runtime_data->cm_limits->min_expiration_ts[cm_phase] = 0_us;

                // If there are currently currents allocated to any charger, trigger an allocator run to force it off.
                if ((*runtime_data->cm_allocated_currents)[cm_phase] > 0) {
                    if (deadline_elapsed(runtime_data->cm_allocator_trigger_hysteresis)) {
                        charge_manager.trigger_allocator_run(true);
                        runtime_data->cm_allocator_trigger_hysteresis = now_us() + 5_s;
                    }
                }
            } else if (runtime_data->target_phase_current_ma <= 0) {
                // Invalid target phase current, prevent allocations.
                runtime_data->cm_limits->raw[cm_phase] = 0;
                runtime_data->cm_limits->min[cm_phase] = 0;
                runtime_data->cm_limits->spread[cm_phase] = 0;

                runtime_data->cm_limits->min_expiration_ts[cm_phase] = 0_us;
            } else {
                if (runtime_data->printed_skipping_currents_update && cm_phase == 1) {
                    logger.printfln("Dynamic load management available because current values are now available.");
                    runtime_data->printed_skipping_currents_update = false;
                }

                // Preprocess meter value for CM. Estimates a sensible current value for the past 10s interval.
                MinMaxFilter *phase_preproc_max_ma = runtime_data->currents_phase_preproc_max_ma + pm_phase;
                phase_preproc_max_ma->update(phase_current_meter_ma);
                MavgFilter *phase_preproc_mavg_ma = runtime_data->currents_phase_preproc_mavg_ma + pm_phase;
                int32_t phase_preproc_mavg_val_ma = phase_preproc_mavg_ma->update(phase_current_meter_ma);

                int32_t phase_max_mavg_ma = (phase_preproc_max_ma->get_max() + phase_preproc_mavg_val_ma) / 2;

                int32_t phase_preproc_ma;
                if (phase_current_meter_ma < runtime_data->currents_phase_preproc_mavg_limit) {
                    // raw < target + 10% -> mavg
                    phase_preproc_ma = phase_preproc_mavg_val_ma;
                } else if (phase_current_meter_ma > runtime_data->currents_phase_preproc_interpolate_limit) {
                    // raw > target + 20% -> (max+mavg)/2
                    phase_preproc_ma = phase_max_mavg_ma;

                    // Limit exceeded too much, trigger CM allocator run
                    if (deadline_elapsed(runtime_data->cm_allocator_trigger_hysteresis)) {
                        charge_manager.trigger_allocator_run(true);
                        runtime_data->cm_allocator_trigger_hysteresis = now_us() + 5_s;
                    }
                } else {
                    // else -> interpolate between mavg and (max+mavg)/2
                    int32_t interval_max_quantized = (phase_current_meter_ma - runtime_data->currents_phase_preproc_mavg_limit) / runtime_data->currents_phase_preproc_interpolate_quantization_factor;
                    int32_t interval_mavg_quantized = runtime_data->currents_phase_preproc_interpolate_interval_quantized - interval_max_quantized;
                    int32_t part_max  = phase_max_mavg_ma         * interval_max_quantized  / runtime_data->currents_phase_preproc_interpolate_interval_quantized;
                    int32_t part_mavg = phase_preproc_mavg_val_ma * interval_mavg_quantized / runtime_data->currents_phase_preproc_interpolate_interval_quantized;
                    phase_preproc_ma = part_mavg + part_max;
                }

                // Update low-level state
                state_i_meter  ->get(pm_phase)->updateInt(phase_current_meter_ma);
                state_i_pp_max ->get(pm_phase)->updateInt(phase_preproc_max_ma->get_max());
                state_i_pp_mavg->get(pm_phase)->updateInt(phase_preproc_mavg_val_ma);
                state_i_pp     ->get(pm_phase)->updateInt(phase_preproc_ma);

                // Current controller
                int32_t current_error_ma = runtime_data->target_phase_current_ma - phase_preproc_ma;

                int32_t cm_allocated_phase_current_ma = (*runtime_data->cm_allocated_currents)[cm_phase];
                int32_t current_adjust_ma;

                if (cm_allocated_phase_current_ma <= 0) {
                    // When no current was allocated to any charger on this phase, use p=1 so that the threshold for switching on can be reached properly.
                    current_adjust_ma = current_error_ma;

                    // Sanity check
                    if (cm_allocated_phase_current_ma < 0) {
                        logger.printfln("Negative cm_allocated_phase_current_ma: cm_allocated_currents(%i %i %i %i)",
                            runtime_data->cm_allocated_currents->pv,
                            runtime_data->cm_allocated_currents->l1,
                            runtime_data->cm_allocated_currents->l2,
                            runtime_data->cm_allocated_currents->l3);
                        cm_allocated_phase_current_ma = 0;
                    }
                } else {
                    if (current_error_ma < 0) {
                        // Negative error = over limit, reduce by 93.75% of error
                        current_adjust_ma = current_error_ma - current_error_ma / 16;
                    } else {
                        // Positive error = below limit, increase by 50% of error
                        current_adjust_ma = current_error_ma / 2;

                        // Cap to maximum allowed increase
                        current_adjust_ma = std::min(current_adjust_ma, runtime_data->phase_current_max_increase_ma);
                    }
                }

                int32_t phase_limit_raw_ma = cm_allocated_phase_current_ma + current_adjust_ma;

                phase_limit_raw_ma = min(phase_limit_raw_ma, runtime_data->max_current_limited_ma);

                // Calculate min
                MinMaxFilter *phase_min_ma_filter = runtime_data->currents_phase_min_ma + pm_phase;
                phase_min_ma_filter->update(phase_limit_raw_ma);

                // Calculate long min
                MinMaxFilter *phase_long_min_ma_filter = runtime_data->currents_phase_long_min_ma + pm_phase;

                if (runtime_data->current_long_min_iterations == 0) {
                    phase_long_min_ma_filter->update(runtime_data->currents_phase_floating_min_ma[pm_phase]);

                    runtime_data->currents_phase_floating_min_ma[pm_phase] = phase_limit_raw_ma;
                } else {
                    if (phase_limit_raw_ma < runtime_data->currents_phase_floating_min_ma[pm_phase]) {
                        runtime_data->currents_phase_floating_min_ma[pm_phase] = phase_limit_raw_ma;
                    }
                }

                const int32_t phase_long_min_ma = std::min(runtime_data->currents_phase_floating_min_ma[pm_phase], phase_long_min_ma_filter->get_min());

                // Store limits
                runtime_data->cm_limits->raw[cm_phase] = phase_limit_raw_ma;
                runtime_data->cm_limits->min[cm_phase] = phase_min_ma_filter->get_min();
                runtime_data->cm_limits->spread[cm_phase] = phase_long_min_ma;

                runtime_data->cm_limits->min_expiration_ts[cm_phase] = phase_min_ma_filter->get_min_expiration_ts();

#if ENABLE_PM_TRACE
                // Only add rule before first phase if PV is active.
                if (cm_phase != 1 || runtime_data->power_available_w != INT32_MAX) {
                    trace_log[trace_log_len] = '|';
                    trace_log_len += 1;
                }
                trace_log_len += snprintf_u(trace_log + trace_log_len, sizeof(trace_log) - trace_log_len, "%6li %6li %6li %6li %6li %6li %6li",
                    phase_current_meter_ma, phase_preproc_ma, current_error_ma, current_adjust_ma,
                    phase_limit_raw_ma, phase_min_ma_filter->get_min(), phase_long_min_ma);
#endif
            }
        }
    }

#if ENABLE_PM_TRACE
    trace_log_len += snprintf_u(trace_log + trace_log_len, sizeof(trace_log) - trace_log_len, "\n");
    logger.trace_plain(charge_manager.trace_buffer_index, trace_log, trace_log_len);
#endif

    // Calculate long-term minimum over one-minute blocks
    if (++runtime_data->current_long_min_iterations > 60 * (1000 / PM_TASK_DELAY_MS)) {
        runtime_data->current_long_min_iterations = 0;
    }

    low_level_state.get("charging_blocked")->updateUint(runtime_data->charging_blocked.combined);

    if (runtime_data->charging_blocked.combined) {
        zero_limits();

        if (phase_switching_mode == PHASE_SWITCHING_EXTERNAL_CONTROL)
            state.get("external_control")->updateUint(EXTERNAL_CONTROL_STATE_UNAVAILABLE);

        return;
    }
}

bool PowerManager::external_control_enabled()
{
    bool ret;

    if (phase_switcher_backend != nullptr
        && (runtime_data == nullptr // No runtime data -> PM off -> external control allowed
            || (MODULE_EM_V1_AVAILABLE() && !excess_charging_enabled && phase_switching_mode == PHASE_SWITCHING_EXTERNAL_CONTROL)) // PM on -> external control allowed on WEM1 when excess charging is off and phase switching is set to external control.
        && phase_switcher_backend->is_external_control_allowed() && phase_switcher_backend->phase_switching_capable_configuration())
    {
        ret = true;
        // TODO start task if not started
    }
    else
    {
        ret = false;
        // TODO cancel task if started
    }

    return ret;
}

void PowerManager::set_max_current_limit(int32_t limit_ma)
{
    if (runtime_data == nullptr) {
        logger.printfln("Ignoring set_max_current_limit because runtime_data is unavailable");
        return;
    }

    if (limit_ma > runtime_data->supply_cable_max_current_ma) {
        runtime_data->max_current_limited_ma = runtime_data->supply_cable_max_current_ma;
    } else {
        runtime_data->max_current_limited_ma = limit_ma;
    }
    low_level_state.get("max_current_limited")->updateInt(runtime_data->max_current_limited_ma);
}

void PowerManager::reset_max_current_limit()
{
    // Reset to maximum. Setter limits to allowed maximum.
    set_max_current_limit(INT32_MAX);
}

bool PowerManager::get_enabled() const
{
    return config.get("enabled")->asBool();
}

uint32_t PowerManager::get_guaranteed_power_w() const
{
    return config.get("guaranteed_power")->asUint16();
}

uint32_t PowerManager::get_phase_switching_mode() const
{
    return get_enabled() ? config.get("phase_switching_mode")->asUint8() : PHASE_SWITCHING_EXTERNAL_CONTROL;
}

uint32_t PowerManager::get_phases() const
{
    if (phase_switcher_backend == nullptr) {
        return 0;
    }

    return phase_switcher_backend->get_phases();
}

void PowerManager::switch_phases(uint32_t phases_wanted, String &errmsg, bool log) {
    if (!external_control_enabled()) {
        const char *msg = "Ignoring external control phase change request: External control is not enabled.";
        if (log) { logger.printfln("%s", msg); }
        errmsg = msg;
        return;
    }

    const uint32_t phases_last = this->external_control.get("phases_wanted")->asUint8();

    switch (phase_switcher_backend->get_phase_switching_state()) {
        case PhaseSwitcherBackend::SwitchingState::Error: {
            const char *msg = "Ignoring external control phase change request: Phase switching in error state.";
            if (log) { logger.printfln("%s", msg); }
            errmsg = msg;
            return;
        }
        case PhaseSwitcherBackend::SwitchingState::Busy: {
            if (phases_last != phases_wanted || deadline_elapsed(this->last_phase_switch_start + PHASE_SWITCH_TIMEOUT)) {
                const char *msg = "Ignoring external control phase change request: Phase switching in progress.";
                if (log) { logger.printfln("%s", msg); }
                errmsg = msg;
            }
            return;
        }
        case PhaseSwitcherBackend::SwitchingState::Ready:
            // All good, proceed.
            break;
        default:
            esp_system_abort("Unexpected value of phase_switcher_backend->get_phase_switching_state()");
    }

    uint32_t phases_current = this->get_phases();

    if (phases_wanted == phases_last && phases_wanted == phases_current) {
        return;
    }

    if (log) { logger.printfln("External control phase change request: switching to %lu", phases_wanted); }

    if (phase_switcher_backend->switch_phases(phases_wanted)) {
        this->last_phase_switch_start = now_us();
        external_control.get("phases_wanted")->updateUint(phases_wanted);
        state.get("external_control")->updateUint(EXTERNAL_CONTROL_STATE_SWITCHING);
    } else {
        errmsg = "Phase switching request rejected by back-end";
    }
}

void PowerManager::print_trace_header() const {
    if (!runtime_data) {
        return;
    }
    logger.trace_plain(charge_manager.trace_buffer_index, runtime_data->trace_header, runtime_data->trace_header_length);
}

void PowerManager::set_config_error(uint32_t config_error_mask)
{
    runtime_data->config_error_flags |= config_error_mask;
    state.get("config_error_flags")->updateUint(runtime_data->config_error_flags);

#if MODULE_EM_COMMON_AVAILABLE()
    // TODO FIXME
    em_common.set_error(ERROR_FLAGS_BAD_CONFIG_MASK);
#endif
}

#if MODULE_AUTOMATION_AVAILABLE()
bool PowerManager::has_triggered(const Config *conf, void *data)
{
    const Config *cfg = static_cast<const Config *>(conf->get());

#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wswitch-enum"

    switch (conf->getTag<AutomationTriggerID>()) {
        case AutomationTriggerID::PMGridPowerDraw: {
            const float power = runtime_data->power_at_meter_raw_w;
            return ((power > 0) == cfg->get("drawing_power")->asBool());
        }
        default:
            break;
    }

#pragma GCC diagnostic pop

    return false;
}
#endif

PowerManager::MinMaxFilter::~MinMaxFilter()
{
    deinit();
}

bool PowerManager::MinMaxFilter::init(size_t values_count, PowerManager::FilterType filter_type)
{
    assert(history_values == nullptr);

    if (values_count <= 0) {
        logger.printfln("Cannot create minmax filter with %zu values.", values_count);
        values_count = 1;
    }

    history_length = static_cast<decltype(history_length)>(values_count);
    history_values = static_cast<decltype(history_values)>(malloc_prefer(values_count * sizeof(history_values[0]), IRAM, PSRAM));
    type = filter_type;

    return history_values != nullptr;
}

void PowerManager::MinMaxFilter::deinit()
{
    if (history_values != nullptr) {
        free(history_values);
    }

    new(this) MinMaxFilter{};
}

static micros_t calculate_minmax_filter_expiration_timestamp(int32_t value_pos, int32_t current_pos, int32_t history_length)
{
    int32_t expiration_in_samples = value_pos - current_pos;

    if (expiration_in_samples < 0) {
        expiration_in_samples += history_length;
    }

    const millis_t expiration_in_ms{expiration_in_samples * PM_TASK_DELAY_MS}; // Would overflow for durations of about 24 days, which is far beyond the capacity of this filter.

    return now_us() + micros_t{expiration_in_ms};
}

void PowerManager::MinMaxFilter::update(int32_t new_value)
{
    if (history_values == nullptr) {
        return;
    }

    // Check if filter history needs to be initialized
    if (min == INT32_MAX) {
        min = new_value;
        max = type == PowerManager::FilterType::MinOnly ? -1 : new_value; // Unused max uses -1 to avoid underflows from INT32_MIN

        if (history_length <= 0) {
            abort_on_invalid_history_length(history_length);
        } else if (history_length == 1) {
            history_pos = 0; // History contains only a single value, next value will overwrite.
        } else {
            history_pos = 1; // Position for next value
        }
        history_min_pos = 0;
        history_max_pos = 0;

        const micros_t expiration = now_us() + millis_t{history_length * PM_TASK_DELAY_MS};
        min_expiration_ts = expiration;
        max_expiration_ts = expiration;

        history_values[0] = new_value;
        // Other values don't need to be initialized because they won't be read before the first value is removed,
        // at which point all values must have been written.

        return;
    }

    history_values[history_pos] = new_value;

    if (type != PowerManager::FilterType::MaxOnly) {
        if (new_value <= min) {
            min = new_value;
            history_min_pos = history_pos;
            min_expiration_ts = now_us() + millis_t{history_length * PM_TASK_DELAY_MS};
        } else {
            if (history_min_pos == history_pos) {
                // Current minimum was just replaced, need to find new minimum.
                int32_t *values = history_values;
                int32_t min_value = INT32_MAX;
                int32_t min_pos = 0;

                // Search older data after current position in history
                for (int32_t i = history_pos + 1; i < history_length; i++) {
                    if (values[i] <= min_value) {
                        min_value = values[i];
                        min_pos = i;
                    }
                }
                // Search newer data before current position in history
                for (int32_t i = 0; i <= history_pos; i++) {
                    if (values[i] <= min_value) {
                        min_value = values[i];
                        min_pos = i;
                    }
                }

                min = min_value;
                history_min_pos = min_pos;
                min_expiration_ts = calculate_minmax_filter_expiration_timestamp(min_pos, history_pos, history_length);
            }
        }
    }

    if (type != PowerManager::FilterType::MinOnly) {
        if (new_value >= max) {
            max = new_value;
            history_max_pos = history_pos;
            max_expiration_ts = now_us() + millis_t{history_length * PM_TASK_DELAY_MS};
        } else {
            if (history_max_pos == history_pos) {
                // Current maximum was just replaced, need to find new maximum.
                int32_t *values = history_values;
                int32_t max_value = INT32_MIN;
                int32_t max_pos = 0;

                // Search older data after current position in history
                for (int32_t i = history_pos + 1; i < history_length; i++) {
                    if (values[i] >= max_value) {
                        max_value = values[i];
                        max_pos = i;
                    }
                }
                // Search newer data before current position in history
                for (int32_t i = 0; i <= history_pos; i++) {
                    if (values[i] >= max_value) {
                        max_value = values[i];
                        max_pos = i;
                    }
                }

                max = max_value;
                history_max_pos = max_pos;
                max_expiration_ts = calculate_minmax_filter_expiration_timestamp(max_pos, history_pos, history_length);
            }
        }
    }

    history_pos++;
    if (history_pos >= history_length) {
        history_pos = 0;
    }
    history_pos = history_pos;
}

PowerManager::MavgFilter::~MavgFilter()
{
    deinit();
}

bool PowerManager::MavgFilter::init(size_t values_count)
{
    if (values_count <= 0) {
        logger.printfln("Cannot create mavg filter with %zu values.", values_count);
        values_count = 1;
    }

    mavg_values_count = static_cast<decltype(mavg_values_count)>(values_count);
    mavg_values       = static_cast<decltype(mavg_values)>(malloc_prefer(values_count * sizeof(mavg_values[0]), PSRAM, IRAM));

    return mavg_values != nullptr;
}

void PowerManager::MavgFilter::deinit()
{
    if (mavg_values != nullptr) {
        free(mavg_values);
    }

    new(this) MavgFilter{};
}

int32_t PowerManager::MavgFilter::update(int32_t filter_input)
{
    if (mavg_values == nullptr) {
        return 0;
    }

    // Check if filter values need to be initialized
    if (filtered_val == INT32_MAX) {
        int32_t values_count = mavg_values_count;

        filtered_val = filter_input;
        mavg_total = filter_input * values_count;

        int32_t *values = mavg_values;
        int32_t *values_end = values + values_count;
        while (values < values_end) {
            *values = filter_input;
            values++;
        }

        return filter_input;
    }

    mavg_total = mavg_total - mavg_values[mavg_position] + filter_input;
    mavg_values[mavg_position] = filter_input;

    mavg_position++;
    if (mavg_position >= mavg_values_count) {
        mavg_position = 0;
    }
    mavg_position = mavg_position;

    // Signed division requires both numbers to be signed
    static_assert(std::is_same<int32_t, decltype(mavg_total       )>::value, "filter's mavg_total must be signed");
    static_assert(std::is_same<int32_t, decltype(mavg_values_count)>::value, "filter's mavg_values_count must be signed");

    filtered_val = mavg_total / mavg_values_count;

    return filtered_val;
}
