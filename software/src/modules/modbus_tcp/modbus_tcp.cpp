/* esp32-firmware
 * Copyright (C) 2022 Frederic Henrichs <frederic@tinkerforge.com>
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

#define EVENT_LOG_PREFIX "modbus_tcp_srvr"

#include "modbus_tcp.h"

#include <algorithm>
#include <esp_netif.h>
#include <math.h>

#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "build.h"
#include "tools/string_builder.h"
#include "tools/net.h"
#include "tools/hexdump.h"
#include "tools/printf.h"
#include "options.h"

#if !MODULE_NFC_AVAILABLE()
// Keep the register layout independent of the NFC module.
#define NFC_TAG_ID_LENGTH 10
#endif

// MODBUS TABLE CHANGELOG
// 1 - Initial release
// 2 - Add coils 1000, 1001
// 3 - Add phase switch, EVSE LED color, EVSE GPIOs, NFC tag injection
// 4 - Add button state
// 5 - Add beta version number
// 6 - Add all energy meters
#define MODBUS_TABLE_VERSION 6

struct WarpInputRegisterCtx {
        Option<float> energy_abs = {};
#if MODULE_NFC_AVAILABLE()
        Option<NFC::tag_info_t> tag = {};
        char tag_id_str[NFC_TAG_ID_STRING_WITHOUT_SEPARATOR_LENGTH + 1];
#endif
};

static uint8_t hextouint(const char c)
{
    uint8_t i = 0;
    if (c > 96)
        i = c - 'a' + 10;
    else if (c > 64)
        i = c - 'A' + 10;
    else
        i = c - '0';
    return i;
}

static uint32_t export_tag_id_as_uint32(const String &str)
{
    int str_idx = 0;
    char c[4];

    for (int i = 3; i >= 0; i--) {
        c[i] = hextouint(str[str_idx++]) << 4;
        c[i] |= hextouint(str[str_idx++]);
        str_idx++;
    }
    uint32_t *ret = reinterpret_cast<uint32_t *>(c);
    return *ret;
}

uint32_t keba_get_features()
{
    /*
        ABCDEF
        |||||0 - No RFID
        |||||1 - RFID
        ||||1 - Standard Energy Meter, not calibrated
        ||||2 - MID
        ||||3 - Eichrecht
        |||0 - x-series
        |||1 - c-series
        ||1 - 13 A
        ||2 - 16 A
        ||3 - 20 A
        ||4 - 32 A
        |0 - Socket
        |1 - Cable
        3 - KC-P30
    */
    static bool warned;
    uint32_t features = 310000; // Report KC-P30 with cable

    // Map current
    if (api.hasFeature("evse"))
    {
        switch (api.getState("evse/hardware_configuration")->get("jumper_configuration")->asUint())
        {
            case 2: // 13 A
                features += 1000;
                break;

            case 3: // 16 A
                features += 2000;
                break;

            case 4: // 20 A
                features += 3000;
                break;

            case 6: // 32 A
                features += 4000;
                break;

            case 0: // 6 A
            case 1: // 10 A
            case 5: // 25 A
            case 7: // Unused
            case 8: // not configured
            default:
                logger.printfln("No matching keba cable configuration! It will be set to 0!");
                break;
        }
    }
    // Report c-series:
    // x-series has a 4G modem and ISO15118 hardware support
    features += 100;
    if (api.hasFeature("meter")) {
        features += 20;
    } else {
        // All keba chargers have some kind of energy meter.
        // TODO: should we still report 10 (not calibrared meter) here for better compatibility?
        if (!warned) {
            logger.printfln("Charger has no meter. Errors are expected!");
            warned = true;
        }
    }

    if (api.hasFeature("nfc"))
        features += 1;
    return features;
}

ModbusTCP::ModbusTCP() : server(TFModbusTCPByteOrder::Network)
{
}

void ModbusTCP::pre_setup()
{
    this->trace_buffer_index = logger.alloc_trace_buffer("modbus_tcp_srvr");

    config = Config::Object({
        {"enable", Config::Bool(false)},
        {"port", Config::Uint16(502)},
        {"table", Config::Enum(RegisterTable::WARP)},
        {"send_illegal_data_address", Config::Bool(true)},
        {"ignore_writes", Config::Bool(false)}
    });

    error_counters = Config::Object({
        {"illegal_data_address", Config::Uint32(0)},
        {"illegal_function", Config::Uint32(0)},
        {"ignored_write", Config::Uint32(0)},
    });
}

#if MODULE_NFC_AVAILABLE()
static inline void fillTagCache(Option<NFC::tag_info_t> &tag, char tag_id_str[NFC_TAG_ID_STRING_WITHOUT_SEPARATOR_LENGTH + 1] ) {
    if (!tag.is_none())
        return;

    NFC::tag_info_t info;
    memset(&info, 0, sizeof(info));
    memset(tag_id_str, 0, NFC_TAG_ID_STRING_WITHOUT_SEPARATOR_LENGTH + 1);

    nfc.get_last_tag_seen(&info, nullptr, tag_id_str);
    tag.insert(info);
}
#endif

static inline uint32_t swapBytes(uint32_t x) {
    return ((x & 0x000000FF) << 24)
         | ((x & 0x0000FF00) << 8)
         | ((x & 0x00FF0000) >> 8)
         | ((x & 0xFF000000) >> 24);
}

static inline uint16_t swapBytes(uint16_t x) {
    return (x >> 8) | (x << 8);
}

#define FILL_FEATURE_CACHE(x) \
    if (!cache->has_feature_##x)\
        cache->has_feature_##x = api.hasFeature(#x);

#define REQUIRE(x) if(!cache->has_feature_##x) break

#if MODULE_NFC_AVAILABLE()
static uint8_t hex_digit_to_byte(char digit)
{
    if (digit >= '0' && digit <= '9')
        return digit - '0';

    digit |= 0x60;
    if (digit >= 'a' && digit <= 'f')
        return digit - 'a' + 10;

    return 0xFF;
}
#endif

Option<ModbusTCP::TwoRegs> ModbusTCP::getWarpInputRegister(uint16_t reg, WarpInputRegisterCtx *ctx) {
    ModbusTCP::TwoRegs val{0};

    bool report_illegal_data_address = false;

    switch (reg) {
        case 0: val.u = MODBUS_TABLE_VERSION; break;
        case 2: val.u = BUILD_VERSION_MAJOR; break;
        case 4: val.u = BUILD_VERSION_MINOR; break;
        case 6: val.u = BUILD_VERSION_PATCH; break;
        case 8: val.u = build_timestamp(); break;
        case 10: val.u = esp32_common.get_uid_num(); break;
        case 12: val.u = now_us().to<seconds_t>().as<uint32_t>(); break;
        case 14: val.u = BUILD_VERSION_BETA == 255 /* no beta */ ? 0 : BUILD_VERSION_BETA; break;

        case 1000: REQUIRE(evse); val.u = cache->evse_state->get("iec61851_state")->asUint(); break;
        case 1002: REQUIRE(evse); val.u = cache->evse_state->get("charger_state")->asUint(); break;
        case 1004:
#if MODULE_CHARGE_TRACKER_AVAILABLE()
            // We want to return UINT32_MAX if nobody is charging right now.
            // If nobody is charging, the user_id is -1 which is UINT32_MAX when casted to uint32_t.
            val.u = (uint32_t)cache->current_charge->get("user_id")->asInt();
#endif
            break;
        case 1006:
#if MODULE_CHARGE_TRACKER_AVAILABLE()
            // timestamp_minutes is 0 if nobody is charging or if there was no time sync when the charge started.
            val.u = cache->current_charge->get("timestamp_minutes")->asUint();
#endif
            break;
        case 1008: REQUIRE(evse); {
#if MODULE_CHARGE_TRACKER_AVAILABLE()
                uint32_t now = cache->evse_ll_state->get("uptime")->asUint();
                uint32_t start = cache->current_charge->get("evse_uptime_start")->asUint();
                if (start == 0)
                    val.u = 0;
                else if (now >= start)
                    val.u = now - start;
                else
                    val.u = UINT32_MAX - start + now + 1;
#endif
            }
            break;
        case 1010: REQUIRE(evse); val.u = cache->evse_state->get("allowed_charging_current")->asUint(); break;
        // 1012... handled below

        case 1100: REQUIRE(evse); val.u = cache->evse_button_state->get("button_press_time")->asUint(); break;
        case 1102: REQUIRE(evse); val.u = cache->evse_button_state->get("button_release_time")->asUint(); break;

        case 2000: REQUIRE(meter); val.u = cache->meter_state->get("type")->asUint(); break;
        case 2002: REQUIRE(meter); val.f = cache->meter_values->get("power")->asFloat(); break;
        case 2004: REQUIRE(meter); val.f = ctx->energy_abs.is_some() ? ctx->energy_abs.unwrap() : ctx->energy_abs.insert(cache->meter_values->get("energy_abs")->asFloat()); break;
        case 2006: REQUIRE(meter); val.f = cache->meter_values->get("energy_rel")->asFloat(); break;
        case 2008: REQUIRE(meter); {
#if MODULE_CHARGE_TRACKER_AVAILABLE()
                if (cache->current_charge->get("user_id")->asInt() == -1) {
                    val.f = 0;
                    break;
                }
                auto en_abs = ctx->energy_abs.is_some() ? ctx->energy_abs.unwrap() : ctx->energy_abs.insert(cache->meter_values->get("energy_abs")->asFloat());
                val.f = en_abs - cache->current_charge->get("meter_start")->asFloat();
#endif
            }
            break;
        // 2100... handled below

        case 3100:
#if MODULE_POWER_MANAGER_AVAILABLE()
            val.u = power_manager.get_phases();
#endif
            break;
        case 3102:
#if MODULE_POWER_MANAGER_AVAILABLE()
            REQUIRE(phase_switch); val.u = cache->power_manager_state->get("external_control")->asUint();
#endif
            break;

        // 4000... handled below
        case 4010: REQUIRE(nfc); {
#if MODULE_NFC_AVAILABLE()
                fillTagCache(ctx->tag, ctx->tag_id_str);
                val.u = ctx->tag.unwrap().last_seen;
                // We want to support both 1 and 2 and '1' and '2' as injection types inject_tag_start/_stop.
                // Other values are interpreted as 0, i.e. inject_tag
                // "Reserve" by lying about a tags age if it is younger than 0x70 (112) ms.
                // This allows a user of the modbus API to read input registers 4000 - 4013 after presenting a physical tag
                // and then inject the same tag by writing the same data to holding registers 4000 - 4013.
                if (val.u != 0 && val.u < 0x70)
                    val.u += 0x70;
#endif
            } break;
        case 4012: REQUIRE(nfc);
#if MODULE_NFC_AVAILABLE()
            fillTagCache(ctx->tag, ctx->tag_id_str);
            val.u = 0x30303000 + ('0' + ctx->tag.unwrap().tag.type);
#endif
            break;

        default: report_illegal_data_address = true; break;
    }

    // RANGES
    if (reg >= 1012 && reg < 1012 + 2 * CHARGING_SLOT_COUNT_SUPPORTED_BY_EVSE) {
        report_illegal_data_address = false;

#if MODULE_EVSE_COMMON_AVAILABLE()
        if (cache->has_feature_evse) {
            size_t slot_idx = (reg - 1012) / 2;
            if (slot_idx < cache->evse_slots->count()) {
                auto slot = cache->evse_slots->get(slot_idx);
                val.u = slot->get("active")->asBool() ? slot->get("max_current")->asUint() : 0xFFFFFFFF;
            } else {
                val.u = 0xFFFFFFFF;
            }
        }
#endif
    }
    else if (reg >= 2100 && reg < 2100 + 2 * 85) {
        report_illegal_data_address = false;

#if MODULE_EVSE_COMMON_AVAILABLE()
        if (cache->has_feature_meter_all_values) {
            auto value_idx = (reg - 2100) / 2;
            val.f = cache->meter_all_values->get(value_idx)->asFloat();
        }
#endif
    }
    else if (reg >= 4000 && reg < 4000 + NFC_TAG_ID_LENGTH) {
        report_illegal_data_address = false;

#if MODULE_NFC_AVAILABLE()
        if (cache->has_feature_nfc) {
            fillTagCache(ctx->tag, ctx->tag_id_str);
            auto value_idx = (reg - 4000) * 2;
            memcpy(&val, ctx->tag_id_str + value_idx, 4);
            // the ID is already in network order, but this function should return values in host order.
            val.u = swapBytes(val.u);
        }
#endif
    }
    else if (reg >= 4020 && reg < 4026) {
        report_illegal_data_address = false;

#if MODULE_NFC_AVAILABLE()
        if (cache->has_feature_nfc) {
            fillTagCache(ctx->tag, ctx->tag_id_str);
            char buf[NFC_TAG_ID_LENGTH * 2]; // * 2: this is in hex without separator.
            val.u = 0;
            if (ctx->tag.unwrap().last_seen < 60000) { // Only show tag if it was seen in the last minute.
                memcpy(buf, ctx->tag_id_str, NFC_TAG_ID_LENGTH * 2);
                auto offset = (reg - 4020) * 4; // 4 hex digits per 16 bit register
                for (int i = 0; i < 8; ++i) { // 8 hex digits per 32 bit tworegs value
                    // buf is only null-terminated if a tag id has less than 10 bytes.
                    if (i + offset >= NFC_TAG_ID_LENGTH * 2 || buf[i + offset] == '\0')
                        break;
                    val.u |= hex_digit_to_byte(buf[i + offset]) << (28 - i * 4);
                }
            }
        }
#endif
    }
#if MODULE_METERS_AVAILABLE()
    else if (reg >= 30000 && reg < 30000 + OPTIONS_MODBUS_TCP_HIGHEST_METERS_MAX_SLOTS_OVER_ALL_FIRMWARES() * 1000) {
        static_assert(OPTIONS_METERS_MAX_SLOTS() <= OPTIONS_MODBUS_TCP_HIGHEST_METERS_MAX_SLOTS_OVER_ALL_FIRMWARES());
        report_illegal_data_address = false;

        reg -= 30000;
        uint32_t slot = reg / 1000;
        uint32_t index = (reg % 1000) / 2;
        const Config *value_ids = nullptr;
        meters.get_value_ids(slot, &value_ids);
        if (value_ids != nullptr && index < value_ids->count())
            val.u = value_ids->get(index)->asUint16();
    }
#endif

    if (this->send_illegal_data_address && report_illegal_data_address)
        return {};

    return {val};
}

TFModbusTCPExceptionCode ModbusTCP::getWarpInputRegisters(uint16_t start_address, uint16_t data_count, uint16_t *data_values) {
    WarpInputRegisterCtx ctx;

    FILL_FEATURE_CACHE(evse)
    FILL_FEATURE_CACHE(meter)
    FILL_FEATURE_CACHE(meter_all_values)
    FILL_FEATURE_CACHE(nfc)
    FILL_FEATURE_CACHE(phase_switch)

    int i = 0;
    while (i < data_count) {
        uint16_t reg = (i + start_address) & (~1);

        Option<TwoRegs> opt = this->getWarpInputRegister(reg, &ctx);
        if (opt.is_none()) {
            return TFModbusTCPExceptionCode::IllegalDataAddress;
        }

        TwoRegs val = opt.unwrap();

        val.u = swapBytes(val.u);

        // TODO: comment
        if (i == 0 && (start_address % 2) == 1) {
            data_values[i] = val.regs.lower;
            ++i;
        } else if (i == data_count - 1) {
            data_values[i] = val.regs.upper;
            ++i;
        } else {
            data_values[i] = val.regs.upper;
            data_values[i + 1] = val.regs.lower;
            i += 2;
        }
    }

    return TFModbusTCPExceptionCode::Success;
}

Option<ModbusTCP::TwoRegs> ModbusTCP::getWarpHoldingRegister(uint16_t reg) {
    TwoRegs val{0};

    bool report_illegal_data_address = false;

    switch (reg) {
        case 0: val.u = 0; break;

        case 1000: REQUIRE(evse); {
#if MODULE_EVSE_COMMON_AVAILABLE()
                auto slot = cache->evse_slots->get(CHARGING_SLOT_MODBUS_TCP_ENABLE);
                val.u = slot->get("active")->asBool() ? slot->get("max_current")->asUint() : 0xFFFFFFFF;
#endif
            } break;
        case 1002: REQUIRE(evse); {
#if MODULE_EVSE_COMMON_AVAILABLE()
                auto slot = cache->evse_slots->get(CHARGING_SLOT_MODBUS_TCP);
                val.u = slot->get("active")->asBool() ? slot->get("max_current")->asUint() : 0xFFFFFFFF;
#endif
            } break;

        case 1004: REQUIRE(evse);
#if MODULE_EVSE_LED_AVAILABLE()
            // We want to return UINT32_MAX if the EVSE controls the LED. (uint32_t)(-1) is UINT32_MAX.
            val.u = (uint32_t)cache->evse_indicator_led->get("indication")->asInt();
#endif
            break;
        case 1006: REQUIRE(evse);
#if MODULE_EVSE_LED_AVAILABLE()
            val.u = cache->evse_indicator_led->get("duration")->asUint();
#endif
            break;

        case 2000: REQUIRE(meter); val.u = 0; break;

        case 3100: REQUIRE(phase_switch); val.u = cache->power_manager_external_control->get("phases_wanted")->asUint(); break;

        default: report_illegal_data_address = true;
    }

    if (reg >= 4000 && reg < 4014) {
        report_illegal_data_address = false;

#if MODULE_NFC_INJECTION_AVAILABLE()
        // The NFC ID is already in network order but will be swapped.
        for(size_t i = 0; i < 4; ++i) {
            val.chars[i] = cache->nfc_tag_injection_buffer[(reg - 4000) * 2 + i];
        }
        val.u = swapBytes(val.u);
#endif
    }
#if MODULE_METERS_AVAILABLE()
    else if (reg >= 30000 && reg < 30000 + OPTIONS_MODBUS_TCP_HIGHEST_METERS_MAX_SLOTS_OVER_ALL_FIRMWARES() * 1000) {
        static_assert(OPTIONS_METERS_MAX_SLOTS() <= OPTIONS_MODBUS_TCP_HIGHEST_METERS_MAX_SLOTS_OVER_ALL_FIRMWARES());
        report_illegal_data_address = false;

        reg -= 30000;
        uint32_t slot = reg / 1000;
        uint32_t index = (reg % 1000) / 2;
        const Config *values = nullptr;
        meters.get_values(slot, &values);
        if (values == nullptr || values->count() <= index)
            val.f = NAN;
        else
            val.f = values->get(index)->asFloat();
    }
#endif

    if (this->send_illegal_data_address && report_illegal_data_address)
        return {};

    return {val};
}

TFModbusTCPExceptionCode ModbusTCP::getWarpHoldingRegisters(uint16_t start_address, uint16_t data_count, uint16_t *data_values) {
    FILL_FEATURE_CACHE(evse)
    FILL_FEATURE_CACHE(meter)
    FILL_FEATURE_CACHE(nfc)

    int i = 0;
    while (i < data_count) {
        uint16_t reg = (i + start_address) & (~1);

        Option<ModbusTCP::TwoRegs> opt = this->getWarpHoldingRegister(reg);
        if (opt.is_none()) {
            return TFModbusTCPExceptionCode::IllegalDataAddress;
        }

        auto val = opt.unwrap();

        val.u = swapBytes(val.u);

        // TODO: comment
        if (i == 0 && (start_address % 2) == 1) {
            data_values[i] = val.regs.lower;
            ++i;
        } else if (i == data_count - 1) {
            data_values[i] = val.regs.upper;
            ++i;
        } else {
            data_values[i] = val.regs.upper;
            data_values[i + 1] = val.regs.lower;
            i += 2;
        }
    }

    return TFModbusTCPExceptionCode::Success;
}

TFModbusTCPExceptionCode ModbusTCP::getWarpDiscreteInputs(uint16_t start_address, uint16_t data_count, uint8_t *data_values) {
    FILL_FEATURE_CACHE(evse)
    FILL_FEATURE_CACHE(meter)
    FILL_FEATURE_CACHE(meter_phases)
    FILL_FEATURE_CACHE(meter_all_values)
    FILL_FEATURE_CACHE(nfc)

    int i = 0;
    while (i < data_count) {
        size_t byte_idx = i / 8;
        size_t bit_idx = i % 8;

        bool result = false;

        switch (i + start_address) {
            case 0: result = cache->has_feature_evse; break;
            case 1: result = cache->has_feature_meter; break;
            case 2: result = cache->has_feature_meter_phases; break;
            case 3: result = cache->has_feature_meter_all_values; break;
            case 4: result = cache->has_feature_phase_switch; break;
            case 5: result = cache->has_feature_nfc; break;
            case 6: REQUIRE(evse); result = cache->evse_hardware_configuration->get("evse_version")->asUint() >= 20; break;
            case 7: REQUIRE(evse); {
                auto version = cache->evse_hardware_configuration->get("evse_version")->asUint();
                result = version >= 20 && version < 30;
            } break;
            case 8: REQUIRE(evse); {
                auto version = cache->evse_hardware_configuration->get("evse_version")->asUint();
                result = version >= 20 && version < 30;
            } break;

            case 1100: REQUIRE(evse); {
                auto version = cache->evse_hardware_configuration->get("evse_version")->asUint();
                if (version >= 20 && version < 30)
                    result = cache->evse_ll_state->get("gpio")->get(5)->asBool();
                else if (version >= 30)
                    result = cache->evse_ll_state->get("gpio")->get(18)->asBool();
            } break;
            case 1101: REQUIRE(evse); {
                auto version = cache->evse_hardware_configuration->get("evse_version")->asUint();
                if (version >= 20 && version < 30)
                    result = cache->evse_ll_state->get("gpio")->get(16)->asBool();
            } break;
            case 1102: REQUIRE(evse); result = cache->evse_button_state->get("button_pressed")->asBool(); break;

            case 2100: REQUIRE(meter_phases); result = cache->meter_phases->get("phases_connected")->get(0)->asBool(); break;
            case 2101: REQUIRE(meter_phases); result = cache->meter_phases->get("phases_connected")->get(1)->asBool(); break;
            case 2102: REQUIRE(meter_phases); result = cache->meter_phases->get("phases_connected")->get(2)->asBool(); break;
            case 2103: REQUIRE(meter_phases); result = cache->meter_phases->get("phases_active")->get(0)->asBool(); break;
            case 2104: REQUIRE(meter_phases); result = cache->meter_phases->get("phases_active")->get(1)->asBool(); break;
            case 2105: REQUIRE(meter_phases); result = cache->meter_phases->get("phases_active")->get(2)->asBool(); break;

            default: if (this->send_illegal_data_address) {
                return TFModbusTCPExceptionCode::IllegalDataAddress;
            }
        }

        if (result)
            data_values[byte_idx] |= (1 << bit_idx);
        else
            data_values[byte_idx] &= ~(1 << bit_idx);
        ++i;
    }

    return TFModbusTCPExceptionCode::Success;
}

TFModbusTCPExceptionCode ModbusTCP::getWarpCoils(uint16_t start_address, uint16_t data_count, uint8_t *data_values) {
    FILL_FEATURE_CACHE(evse)

    int i = 0;
    while (i < data_count) {
        size_t byte_idx = i / 8;
        size_t bit_idx = i % 8;

        bool result = false;

        switch (i + start_address) {
            case 1000: REQUIRE(evse); {
#if MODULE_EVSE_COMMON_AVAILABLE()
                    auto slot = cache->evse_slots->get(CHARGING_SLOT_MODBUS_TCP_ENABLE);
                    result = !slot->get("active")->asBool() || slot->get("max_current")->asUint() > 0;
#endif
                } break;
            case 1001: REQUIRE(evse); {
#if MODULE_EVSE_COMMON_AVAILABLE()
                    auto slot = cache->evse_slots->get(CHARGING_SLOT_AUTOSTART_BUTTON);
                    result = !slot->get("active")->asBool() || slot->get("max_current")->asUint() > 0;
#endif
                } break;
            case 1100: REQUIRE(evse); {
#if MODULE_EVSE_COMMON_AVAILABLE()
                    if (cache->evse_gp_output != nullptr)
                        result = cache->evse_gp_output->get("gp_output")->asUint() > 0;
#endif
                } break;

            default: if (this->send_illegal_data_address) {
                return TFModbusTCPExceptionCode::IllegalDataAddress;
            }
        }

        if (result)
            data_values[byte_idx] |= (1 << bit_idx);
        else
            data_values[byte_idx] &= ~(1 << bit_idx);
        ++i;
    }

    return TFModbusTCPExceptionCode::Success;
}

TFModbusTCPExceptionCode ModbusTCP::setWarpCoils(uint16_t start_address, uint16_t data_count, uint8_t *data_values) {
    FILL_FEATURE_CACHE(evse)

    TFModbusTCPExceptionCode result;

    if (check_read_only(&result)) {
        return result;
    }

    int i = 0;
    while (i < data_count) {
#if MODULE_EVSE_COMMON_AVAILABLE()
        size_t byte_idx = i / 8;
        size_t bit_idx = i % 8;
        bool coil = data_values[byte_idx] & (1 << bit_idx);
#endif

        switch (i + start_address) {
            case 1000: REQUIRE(evse);
#if MODULE_EVSE_COMMON_AVAILABLE()
                evse_common.set_modbus_enabled(coil);
#endif
                break;
            case 1001: REQUIRE(evse); {
#if MODULE_EVSE_COMMON_AVAILABLE()
                    String err = api.callCommand(coil ? "evse/start_charging" : "evse/stop_charging");
                    if (!err.isEmpty()) {
                        logger.printfln("Failed to %s charging: %s", coil ? "start" : "stop", err.c_str());
                    }
#endif
                } break;

            case 1100: REQUIRE(evse); {
#if MODULE_EVSE_COMMON_AVAILABLE()
                    String err = api.callCommand("evse/gp_output_update", Config::ConfUpdateObject{{
                        {"gp_output", coil ? 1 : 0}
                    }});
                    if (!err.isEmpty()) {
                        logger.printfln("Failed to update GP output: %s", err.c_str());
                    }
#endif
                } break;

            default: if (this->send_illegal_data_address) {
                return TFModbusTCPExceptionCode::IllegalDataAddress;
            }
        }

        ++i;
    }

    return TFModbusTCPExceptionCode::Success;
}

TFModbusTCPExceptionCode ModbusTCP::setWarpHoldingRegisters(uint16_t start_address, uint16_t data_count, uint16_t *data_values) {
    FILL_FEATURE_CACHE(evse)
    FILL_FEATURE_CACHE(meter)
    FILL_FEATURE_CACHE(phase_switch)
    FILL_FEATURE_CACHE(nfc)

    TFModbusTCPExceptionCode result;

    if (check_read_only(&result)) {
        return result;
    }

    bool report_illegal_data_address = false;

    int i = 0;
    while (i < data_count) {
        uint16_t reg = (i + start_address) & (~1);

        TwoRegs val;

        if (i == 0 && (start_address % 2) == 1) {
            val.regs.lower = data_values[i];
            Option<TwoRegs> opt = this->getWarpHoldingRegister(reg);
            if (opt.is_none()) {
                return TFModbusTCPExceptionCode::IllegalDataAddress;
            }

            auto old_val = opt.unwrap();
            old_val.u = swapBytes(old_val.u);
            val.regs.upper = old_val.regs.upper;
            ++i;
        } else if (i == data_count - 1) {
            val.regs.upper = data_values[i];
            Option<TwoRegs> opt = this->getWarpHoldingRegister(reg);
            if (opt.is_none()) {
                return TFModbusTCPExceptionCode::IllegalDataAddress;
            }

            auto old_val = opt.unwrap();
            old_val.u = swapBytes(old_val.u);
            val.regs.lower = old_val.regs.lower;
            ++i;
        } else {
            val.regs.upper = data_values[i];
            val.regs.lower = data_values[i + 1];
            i += 2;
        }

        val.u = swapBytes(val.u);

        switch (reg) {
            case 0: if (val.u == 0x012EB007) trigger_reboot("Modbus TCP"); break;

            case 1000: REQUIRE(evse);
#if MODULE_EVSE_COMMON_AVAILABLE()
                evse_common.set_modbus_enabled(val.u > 0);
#endif
                break;
            case 1002: REQUIRE(evse);
#if MODULE_EVSE_COMMON_AVAILABLE()
                evse_common.set_modbus_current(val.u);
#endif
                break;

            case 1004: REQUIRE(evse); {
                    // Only accept evse led write if both indication and duration are written in one request.
                    // i was already incremented above, so we only need 2 more bytes.
                    if (data_count - i < 2) {
                        logger.printfln("Received write to EVSE LED indication but without duration! Please write all 4 registers starting at 1004 in one request.");
                        break;
                    }
#if MODULE_EVSE_LED_AVAILABLE()
                    uint16_t duration = swapBytes(data_values[i + 1]);
                    i += 2;

                    uint16_t h = 0;
                    uint8_t s = 0;
                    uint8_t v = 0;

                    if (data_count - i >= 6) {
                        h = swapBytes(data_values[i + 1]);
                        i += 2;
                        s = data_values[i + 1] >> 8;
                        i += 2;
                        v = data_values[i + 1] >> 8;
                        i += 2;
                    }

                    evse_led.set_api(EvseLed::Blink(val.u), duration, h, s, v);
#endif
                } break;
            case 1006: REQUIRE(evse); logger.printfln("Received write to EVSE LED duration but without indication! Please write all 4 registers starting at 1004 in one request."); break;
            case 1008: REQUIRE(evse); logger.printfln("Received write to EVSE LED hue but without indication! Please write all 10 registers starting at 1004 in one request."); break;
            case 1010: REQUIRE(evse); logger.printfln("Received write to EVSE LED saturation but without indication! Please write all 10 registers starting at 1004 in one request."); break;
            case 1012: REQUIRE(evse); logger.printfln("Received write to EVSE LED value but without indication! Please write all 10 registers starting at 1004 in one request."); break;

            case 2000: REQUIRE(meter); {
                    if (val.u == 0x3E12E5E7) {
                        String err = api.callCommand("meter/reset");
                        if (!err.isEmpty()) {
                            logger.printfln("Failed to reset energy meter: %s", err.c_str());
                        }
                    }
                } break;
            case 3100: REQUIRE(phase_switch); {
#if MODULE_POWER_MANAGER_AVAILABLE()
                    String errmsg;
                    power_manager.switch_phases(val.u, errmsg, false);
                    if (!errmsg.isEmpty())
                        logger.printfln("Failed to switch phases: %s", errmsg.c_str());
#endif
                } break;

            default: report_illegal_data_address = true;
        }

        if (reg >= 4000 && reg < 4014) {
            report_illegal_data_address = false;

#if MODULE_NFC_INJECTION_AVAILABLE()
            // The NFC ID was already in network order but was swapped above.
            val.u = swapBytes(val.u);

            for(size_t j = 0; j < 4; ++j) {
                cache->nfc_tag_injection_buffer[(reg - 4000) * 2 + j] = val.chars[j];
            }

            // Inject tag if the tag type register(s) were written, but only if either the lower or both registers were written.
            if (reg == 4012 && ((i + start_address == 4013) || data_count > 1)) {
                char buf[NFC_TAG_ID_STRING_LENGTH + 1];

                add_separator(cache->nfc_tag_injection_buffer,
                                strnlen(cache->nfc_tag_injection_buffer, NFC_TAG_ID_STRING_WITHOUT_SEPARATOR_LENGTH),
                                buf);

                // Accepts both 0 - 5 and '0' to '5'
                uint32_t tag_type = cache->nfc_tag_injection_buffer[ARRAY_SIZE(cache->nfc_tag_injection_buffer) - 1] & 0x0F;
                // Accepts both 0 - 2 and '0' to '2'
                uint8_t injection_type = cache->nfc_tag_injection_buffer[ARRAY_SIZE(cache->nfc_tag_injection_buffer) - 5] & 0x0F;

                const char *command = "nfc/inject_tag";
                if (injection_type == 1)
                    command = "nfc/inject_tag_start";
                else if (injection_type == 2)
                    command = "nfc/inject_tag_stop";

                String err = api.callCommand(command, Config::ConfUpdateObject{{
                        {"tag_type", tag_type},
                        {"tag_id", CoolString{buf}}
                    }});
                if (!err.isEmpty()) {
                    logger.printfln("Failed to inject tag: %s", err.c_str());
                }
                memset(cache->nfc_tag_injection_buffer, 0, sizeof(cache->nfc_tag_injection_buffer));
            }
#endif
        }
#if MODULE_METERS_AVAILABLE()
        else if (reg >= 30000 && reg < 30000 + OPTIONS_MODBUS_TCP_HIGHEST_METERS_MAX_SLOTS_OVER_ALL_FIRMWARES() * 1000) {
            static_assert(OPTIONS_METERS_MAX_SLOTS() <= OPTIONS_MODBUS_TCP_HIGHEST_METERS_MAX_SLOTS_OVER_ALL_FIRMWARES());

            if (reg == start_address) {
                // Only support writing complete floats
                if (reg % 2 != 0 || data_count % 2 != 0) {
                    return TFModbusTCPExceptionCode::IllegalDataAddress;
                }

                reg -= 30000;

                uint32_t slot = reg / 1000;
                uint32_t end_slot = (reg + data_count - 1) / 1000;

                // Don't support writing across two meter slots
                if (slot != end_slot) {
                    return TFModbusTCPExceptionCode::IllegalDataAddress;
                }

                reg = reg % 1000;

                uint32_t start_idx = reg / 2;
                uint32_t end_idx = start_idx + data_count / 2 - 1;

                if (meters.get_meter_class(slot) != MeterClassID::API) {
                    return TFModbusTCPExceptionCode::IllegalDataAddress;
                }

                const Config *value_ids = nullptr;
                meters.get_value_ids(slot, &value_ids);
                if (value_ids == nullptr || end_idx >= value_ids->count()) {
                    return TFModbusTCPExceptionCode::IllegalDataAddress;
                }

                reg = start_address;
            }

            report_illegal_data_address = false;

            uint32_t slot = (reg - 30000) / 1000;
            uint32_t idx = (reg % 1000) / 2;
            meters.update_value(slot, idx, val.f, true);
        }
#endif
    }

    if (this->send_illegal_data_address && report_illegal_data_address) {
        return TFModbusTCPExceptionCode::IllegalDataAddress;
    }

    return TFModbusTCPExceptionCode::Success;
}

TFModbusTCPExceptionCode ModbusTCP::setKebaHoldingRegisters(uint16_t start_address, uint16_t data_count, uint16_t *data_values) {
    FILL_FEATURE_CACHE(evse)
    FILL_FEATURE_CACHE(phase_switch)

    TFModbusTCPExceptionCode result;

    if (check_read_only(&result)) {
        return result;
    }

    int i = 0;
    while (i < data_count) {
        uint16_t reg = i + start_address;
        uint16_t val = swapBytes(data_values[i]);

        switch (reg) {
            case 5004: REQUIRE(evse);
#if MODULE_EVSE_COMMON_AVAILABLE()
                evse_common.set_modbus_current(val);
#endif
                break;

            case 5010: REQUIRE(evse); {
                    String err = api.callCommand("charge_limits/override_energy", Config::ConfUpdateObject{{
                        {"energy_wh", (uint32_t)(val * 10)}
                    }});
                    if (!err.isEmpty())  {
                        logger.printfln("Failed to set energy limit: %s", err.c_str());
                    }
                }
                break;

            case 5012: break; // We can't unlock the connector.

            case 5014: REQUIRE(evse);
#if MODULE_EVSE_COMMON_AVAILABLE()
                evse_common.set_modbus_enabled(val > 0);
#endif
                break;

            case 5016: break; // We don't support the failsafe.
            case 5018: break; // We don't support the failsafe.
            case 5020: break; // We don't support the failsafe.

            case 5050: break; // We don't support setting the phase switch communication channel.
            case 5052: REQUIRE(phase_switch); {
#if MODULE_POWER_MANAGER_AVAILABLE()
                    String errmsg;
                    power_manager.switch_phases(val == 1 ? 3 : 1, errmsg, false);
                    if (!errmsg.isEmpty())
                        logger.printfln("Failed to switch phases: %s", errmsg.c_str());
#endif
                } break;

            default: if(this->send_illegal_data_address) {
                return TFModbusTCPExceptionCode::IllegalDataAddress;
            }
        }
        ++i;
    }

    return TFModbusTCPExceptionCode::Success;
}

TFModbusTCPExceptionCode ModbusTCP::setBenderHoldingRegisters(uint16_t start_address, uint16_t data_count, uint16_t *data_values) {
    FILL_FEATURE_CACHE(evse)
    FILL_FEATURE_CACHE(phase_switch)

    TFModbusTCPExceptionCode result;

    if (check_read_only(&result)) {
        return result;
    }

    int i = 0;
    while (i < data_count) {
        uint16_t reg = i + start_address;
#if MODULE_EVSE_COMMON_AVAILABLE()
        uint16_t val = swapBytes(data_values[i]);
#endif

        switch (reg) {
            case 124: REQUIRE(evse);
#if MODULE_EVSE_COMMON_AVAILABLE()
                evse_common.set_modbus_enabled(val == 0);
#endif
                break;

            case 1000: REQUIRE(evse);
#if MODULE_EVSE_COMMON_AVAILABLE()
                evse_common.set_modbus_current(val * 1000);
#endif
                break;

            default: if (this->send_illegal_data_address) {
                return TFModbusTCPExceptionCode::IllegalDataAddress;
            }
        }
        ++i;
    }

    return TFModbusTCPExceptionCode::Success;
}

TFModbusTCPExceptionCode ModbusTCP::getKebaHoldingRegisters(uint16_t start_address, uint16_t data_count, uint16_t *data_values) {
    FILL_FEATURE_CACHE(evse)
    FILL_FEATURE_CACHE(meter)
    FILL_FEATURE_CACHE(meter_all_values)
    FILL_FEATURE_CACHE(nfc)

    int i = 0;
    while (i < data_count) {
        uint16_t reg = (i + start_address) & (~1);

        Option<ModbusTCP::TwoRegs> opt = this->getKebaHoldingRegister(reg);
        if (opt.is_none()) {
            return TFModbusTCPExceptionCode::IllegalDataAddress;
        }

        auto val = opt.unwrap();

        val.u = swapBytes(val.u);

        // TODO: comment
        if (i == 0 && (start_address % 2) == 1) {
            data_values[i] = val.regs.lower;
            ++i;
        } else if (i == data_count - 1) {
            data_values[i] = val.regs.upper;
            ++i;
        } else {
            data_values[i] = val.regs.upper;
            data_values[i + 1] = val.regs.lower;
            i += 2;
        }
    }

    return TFModbusTCPExceptionCode::Success;
}

Option<ModbusTCP::TwoRegs> ModbusTCP::getKebaHoldingRegister(uint16_t reg) {
    TwoRegs val{0};

    switch (reg) {
        case 1000: REQUIRE(evse); {
#if MODULE_EVSE_COMMON_AVAILABLE()
                auto slot = cache->evse_slots->get(CHARGING_SLOT_MODBUS_TCP_ENABLE);
                auto iec_state = cache->evse_state->get("iec61851_state")->asUint();

                if (iec_state != 0 && slot->get("active")->asBool() && slot->get("max_current")->asUint() == 0)
                    // The charging process is temporarily interrupted because the temperature is too high or the charger is in suspended mode.
                    val.u = 5;
                else if (iec_state == 4)
                    // An error has occurred.
                    val.u = 4;
                else
                    // 0 is start-up, 1 to 3 are IEC states A to C
                    val.u = iec_state + 1;
#endif
            } break;
        case 1004: REQUIRE(evse); {
#if MODULE_EVSE_COMMON_AVAILABLE()
                auto iec_state = cache->evse_state->get("iec61851_state")->asUint();

                if (iec_state == 1)
                    // Cable is connected to the charging station and the electric vehicle (not locked)
                    val.u = 5;
                else if (iec_state == 2 || iec_state == 3)
                    // Cable is connected to the charging station and the electric vehicle and locked (charging)
                    val.u = 7;
                else
                    // Cable is connected to the charging station and locked (not to the electric vehicle).
                    val.u = 3;
#endif
            } break;
        case 1006: break; // error code
        case 1008: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_CURRENT_L1_A)->asFloat() * 1000); break;
        case 1010: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_CURRENT_L2_A)->asFloat() * 1000); break;
        case 1012: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_CURRENT_L3_A)->asFloat() * 1000); break;
        case 1014: val.u = esp32_common.get_uid_num(); break;
        case 1016: val.u = keba_get_features(); break;
        case 1018: val.u = 0x30A1B00; break;  //3.10.27 is the last firmware version without support for the failsafe registers. We don't implement those, so report .27.
        case 1020: REQUIRE(meter); val.u = (uint32_t)(cache->meter_values->get("power")->asFloat() * 1000); break;
        case 1036: REQUIRE(meter); val.u = (uint32_t)(cache->meter_values->get("energy_abs")->asFloat() * 1000 * 10); break; // 0.1 Wh
        case 1040: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_LINE_TO_NEUTRAL_VOLTS_L1)->asFloat()); break;
        case 1042: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_LINE_TO_NEUTRAL_VOLTS_L2)->asFloat()); break;
        case 1044: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_LINE_TO_NEUTRAL_VOLTS_L3)->asFloat()); break;
        case 1046: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_TOTAL_SYSTEM_POWER_FACTOR)->asFloat() * 10); break; // in 0.1 %.

        case 1100: REQUIRE(evse); val.u = cache->evse_state->get("allowed_charging_current")->asUint(); break;
        case 1110: REQUIRE(evse); {
#if MODULE_EVSE_COMMON_AVAILABLE()
                auto incoming = cache->evse_slots->get(CHARGING_SLOT_INCOMING_CABLE)->get("max_current")->asUint();
                auto outgoing = cache->evse_slots->get(CHARGING_SLOT_OUTGOING_CABLE)->get("max_current")->asUint();
                val.u = min(incoming, outgoing);
#endif
            } break;

        case 1500: REQUIRE(nfc); {
                auto auth_method = cache->current_charge->get("authorization_type")->asUint();

                if (auth_method == 2 || auth_method == 3) {
                    const auto &tag_id = cache->current_charge->get("authorization_info")->get("tag_id")->asString();
                    val.u = export_tag_id_as_uint32(tag_id);
                }
            } break;
        case 1502: REQUIRE(meter); {
#if MODULE_CHARGE_TRACKER_AVAILABLE()
                if (cache->current_charge->get("user_id")->asInt() == -1) {
                    val.f = 0;
                    break;
                }
                auto en_abs = cache->meter_values->get("energy_abs")->asFloat(); // No need to cache: 1036 and 1502 can't be read in the same request.
                val.u = (uint32_t)((en_abs - cache->current_charge->get("meter_start")->asFloat()) * 1000 * 10); // 0.1 Wh
#endif
            } break;
        case 1550: val.u = cache->has_feature_phase_switch ? 3 : 0; break;
        case 1552:
#if MODULE_POWER_MANAGER_AVAILABLE()
            val.u = power_manager.get_phases();
#endif
            break;
        case 1600: break; // failsafe
        case 1602: break; // failsafe

        default: if (this->send_illegal_data_address) {return {};}
    }

    return {val};
}

TFModbusTCPExceptionCode ModbusTCP::getBenderHoldingRegisters(uint16_t start_address, uint16_t data_count, uint16_t *data_values) {
    FILL_FEATURE_CACHE(evse)
    FILL_FEATURE_CACHE(meter_all_values)

    int i = 0;
    while (i < data_count) {
        uint16_t reg = (i + start_address) & (~1);

        ModbusTCP::TwoRegs val = this->getBenderHoldingRegister(reg);

        val.u = swapBytes(val.u);

        // TODO: comment
        if (i == 0 && (start_address % 2) == 1) {
            data_values[i] = val.regs.lower;
            ++i;
        } else if (i == data_count - 1) {
            data_values[i] = val.regs.upper;
            ++i;
        } else {
            data_values[i] = val.regs.upper;
            data_values[i + 1] = val.regs.lower;
            i += 2;
        }
    }

    return TFModbusTCPExceptionCode::Success;
}

/* Bender docs:
   If there are gaps with undefined register numbers in this range, value '0' will be returned.
*/
ModbusTCP::TwoRegs ModbusTCP::getBenderHoldingRegister(uint16_t reg) {
    ModbusTCP::TwoRegs val{0};

    switch (reg) {
        case 100: val.u = 0x342E3430; break; // firmware version 4.40
        case 104: REQUIRE(evse); {
                switch (cache->evse_state->get("charger_state")->asUint()) {
                    case 0:
                        val.regs.lower = 0;
                        break;

                    case 4:
                        val.regs.lower = 4;
                        break;

                    default:
                        val.regs.lower = 1;
                        break;
                }
            } break;
        case 120: val.u = 0x302E3134; break; // protocol version 0.14
        case 122: REQUIRE(evse); val.regs.lower = cache->evse_state->get("iec61851_state")->asUint() + 1; val.regs.upper = cache->evse_state->get("iec61851_state")->asUint() + 10; break;//vehicle state hex
        case 124: REQUIRE(evse); {
#if MODULE_EVSE_COMMON_AVAILABLE()
                auto slot = cache->evse_slots->get(CHARGING_SLOT_MODBUS_TCP_ENABLE);
                if (!slot->get("active")->asBool()) {
                    val.regs.lower = 0;
                    break;
                }

                val.regs.lower =  slot->get("max_current")->asUint() >= 6000 ? 0 : 1; // 0 operative, 1 inoperative.
#endif
            } break;
        case 132: REQUIRE(evse); {
#if MODULE_EVSE_COMMON_AVAILABLE()
                auto incoming = cache->evse_slots->get(CHARGING_SLOT_INCOMING_CABLE)->get("max_current")->asUint();
                auto outgoing = cache->evse_slots->get(CHARGING_SLOT_OUTGOING_CABLE)->get("max_current")->asUint();
                val.regs.upper = min(incoming, outgoing) / 1000;
#endif
            } break;
        case 140: val.regs.upper = 0xEBEE; break;

        case 200: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_IMPORT_KWH_L1)->asFloat() * 1000); break;
        case 202: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_IMPORT_KWH_L2)->asFloat() * 1000); break;
        case 204: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_IMPORT_KWH_L3)->asFloat() * 1000); break;
        case 206: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_POWER_L1_W)->asFloat()); break;
        case 208: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_POWER_L2_W)->asFloat()); break;
        case 210: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_POWER_L3_W)->asFloat()); break;
        case 212: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_CURRENT_L1_A)->asFloat() * 1000); break;
        case 214: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_CURRENT_L2_A)->asFloat() * 1000); break;
        case 216: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_CURRENT_L3_A)->asFloat() * 1000); break;
        case 218: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_TOTAL_IMPORT_KWH)->asFloat() * 1000); break;
        case 220: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_TOTAL_SYSTEM_POWER_W)->asFloat()); break;
        case 222: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_LINE_TO_NEUTRAL_VOLTS_L1)->asFloat()); break;
        case 224: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_LINE_TO_NEUTRAL_VOLTS_L2)->asFloat()); break;
        case 226: REQUIRE(meter_all_values); val.u = (uint32_t)(cache->meter_all_values->get(METER_ALL_VALUES_LINE_TO_NEUTRAL_VOLTS_L3)->asFloat()); break;

        case 706: REQUIRE(evse); val.regs.lower = cache->evse_state->get("allowed_charging_current")->asUint() / 1000; break;
        case 709:
        case 718: REQUIRE(evse); {
#if MODULE_CHARGE_TRACKER_AVAILABLE()
                uint32_t now = cache->evse_ll_state->get("uptime")->asUint();
                uint32_t start = cache->current_charge->get("evse_uptime_start")->asUint();
                if (start == 0)
                    val.u = 0;
                else if (now >= start)
                    val.u = now - start;
                else
                    val.u = UINT32_MAX - start + now + 1;
#endif
            } break;
        case 705:
        case 716: REQUIRE(meter); {
#if MODULE_CHARGE_TRACKER_AVAILABLE()
                if (cache->current_charge->get("user_id")->asInt() == -1) {
                    val.u = 0;
                    break;
                }
                auto en_abs = cache->meter_values->get("energy_abs")->asFloat();
                val.u = (en_abs - cache->current_charge->get("meter_start")->asFloat()) * 1000;
#endif
            } break;
        case 1000: REQUIRE(evse); {
                auto slot = cache->evse_slots->get(CHARGING_SLOT_MODBUS_TCP);
                val.regs.lower = slot->get("active")->asBool() ? slot->get("max_current")->asUint() / 1000 : 0;
            } break;

        default: break;
    }

    return val;
}

// SunSpec register layout (holding registers), offsets relative to SUN_SPEC_BASE_ADDRESS:
//   0 -   1: SunSpec ID "SunS"
//   2 -  68: Common model (1)
//  69 - 194: Wye-Connect Three Phase Meter model (213), values of the charger's meter
// 195 - 196: End model
static constexpr uint16_t SUN_SPEC_BASE_ADDRESS          = 40000;
static constexpr uint32_t SUN_SPEC_ID                    = 0x53756E53; // "SunS"
static constexpr uint16_t SUN_SPEC_COMMON_MODEL_ID       = 1;
static constexpr uint16_t SUN_SPEC_COMMON_MODEL_OFFSET   = 2;
static constexpr uint16_t SUN_SPEC_COMMON_MODEL_LENGTH   = 65;
static constexpr uint16_t SUN_SPEC_METER_MODEL_ID        = 213;
static constexpr uint16_t SUN_SPEC_METER_MODEL_OFFSET    = SUN_SPEC_COMMON_MODEL_OFFSET + 2 + SUN_SPEC_COMMON_MODEL_LENGTH;
static constexpr uint16_t SUN_SPEC_METER_MODEL_LENGTH    = 124;
static constexpr uint16_t SUN_SPEC_END_MODEL_ID          = 0xFFFF;
static constexpr uint16_t SUN_SPEC_END_MODEL_OFFSET      = SUN_SPEC_METER_MODEL_OFFSET + 2 + SUN_SPEC_METER_MODEL_LENGTH;
static constexpr uint16_t SUN_SPEC_REGISTER_COUNT        = SUN_SPEC_END_MODEL_OFFSET + 2;
static constexpr uint32_t SUN_SPEC_FLOAT_NOT_IMPLEMENTED = 0x7FC00000;

static_assert(SUN_SPEC_METER_MODEL_OFFSET == 69);
static_assert(SUN_SPEC_END_MODEL_OFFSET == 195);

// Model 213 values in register order, starting with A. Evt follows as last point.
// Mapping and scaling must stay in sync with the model 213 parser of the meters_sun_spec module.
#if MODULE_METERS_AVAILABLE()
static constexpr MeterValueID sun_spec_meter_value_ids[] = {
    MeterValueID::CurrentLSumImExSum,          // A
    MeterValueID::CurrentL1ImExSum,            // AphA
    MeterValueID::CurrentL2ImExSum,            // AphB
    MeterValueID::CurrentL3ImExSum,            // AphC
    MeterValueID::VoltageLNAvg,                // PhV
    MeterValueID::VoltageL1N,                  // PhVphA
    MeterValueID::VoltageL2N,                  // PhVphB
    MeterValueID::VoltageL3N,                  // PhVphC
    MeterValueID::VoltageLLAvg,                // PPV
    MeterValueID::VoltageL1L2,                 // PPVphAB
    MeterValueID::VoltageL2L3,                 // PPVphBC
    MeterValueID::VoltageL3L1,                 // PPVphCA
    MeterValueID::FrequencyLAvg,               // Hz
    MeterValueID::PowerActiveLSumImExDiff,     // W
    MeterValueID::PowerActiveL1ImExDiff,       // WphA
    MeterValueID::PowerActiveL2ImExDiff,       // WphB
    MeterValueID::PowerActiveL3ImExDiff,       // WphC
    MeterValueID::PowerApparentLSumImExDiff,   // VA
    MeterValueID::PowerApparentL1ImExDiff,     // VAphA
    MeterValueID::PowerApparentL2ImExDiff,     // VAphB
    MeterValueID::PowerApparentL3ImExDiff,     // VAphC
    MeterValueID::PowerReactiveLSumIndCapDiff, // VAR
    MeterValueID::PowerReactiveL1IndCapDiff,   // VARphA
    MeterValueID::PowerReactiveL2IndCapDiff,   // VARphB
    MeterValueID::PowerReactiveL3IndCapDiff,   // VARphC
    MeterValueID::PowerFactorLSumDirectional,  // PF
    MeterValueID::PowerFactorL1Directional,    // PFphA
    MeterValueID::PowerFactorL2Directional,    // PFphB
    MeterValueID::PowerFactorL3Directional,    // PFphC
    // All following values are energies in kWh that have to be converted to Wh, VAh or varh.
    MeterValueID::EnergyActiveLSumExport,      // TotWhExp
    MeterValueID::EnergyActiveL1Export,        // TotWhExpPhA
    MeterValueID::EnergyActiveL2Export,        // TotWhExpPhB
    MeterValueID::EnergyActiveL3Export,        // TotWhExpPhC
    MeterValueID::EnergyActiveLSumImport,      // TotWhImp
    MeterValueID::EnergyActiveL1Import,        // TotWhImpPhA
    MeterValueID::EnergyActiveL2Import,        // TotWhImpPhB
    MeterValueID::EnergyActiveL3Import,        // TotWhImpPhC
    MeterValueID::EnergyApparentLSumExport,    // TotVAhExp
    MeterValueID::EnergyApparentL1Export,      // TotVAhExpPhA
    MeterValueID::EnergyApparentL2Export,      // TotVAhExpPhB
    MeterValueID::EnergyApparentL3Export,      // TotVAhExpPhC
    MeterValueID::EnergyApparentLSumImport,    // TotVAhImp
    MeterValueID::EnergyApparentL1Import,      // TotVAhImpPhA
    MeterValueID::EnergyApparentL2Import,      // TotVAhImpPhB
    MeterValueID::EnergyApparentL3Import,      // TotVAhImpPhC
    MeterValueID::EnergyReactiveLSumQ1,        // TotVArhImpQ1
    MeterValueID::EnergyReactiveL1Q1,          // TotVArhImpQ1phA
    MeterValueID::EnergyReactiveL2Q1,          // TotVArhImpQ1phB
    MeterValueID::EnergyReactiveL3Q1,          // TotVArhImpQ1phC
    MeterValueID::EnergyReactiveLSumQ2,        // TotVArhImpQ2
    MeterValueID::EnergyReactiveL1Q2,          // TotVArhImpQ2phA
    MeterValueID::EnergyReactiveL2Q2,          // TotVArhImpQ2phB
    MeterValueID::EnergyReactiveL3Q2,          // TotVArhImpQ2phC
    MeterValueID::EnergyReactiveLSumQ3,        // TotVArhExpQ3
    MeterValueID::EnergyReactiveL1Q3,          // TotVArhExpQ3phA
    MeterValueID::EnergyReactiveL2Q3,          // TotVArhExpQ3phB
    MeterValueID::EnergyReactiveL3Q3,          // TotVArhExpQ3phC
    MeterValueID::EnergyReactiveLSumQ4,        // TotVArhExpQ4
    MeterValueID::EnergyReactiveL1Q4,          // TotVArhExpQ4phA
    MeterValueID::EnergyReactiveL2Q4,          // TotVArhExpQ4phB
    MeterValueID::EnergyReactiveL3Q4,          // TotVArhExpQ4phC
};
#endif

static constexpr size_t SUN_SPEC_METER_FIRST_ENERGY_INDEX = 29; // TotWhExp

#if MODULE_METERS_AVAILABLE()
static_assert(sun_spec_meter_value_ids[SUN_SPEC_METER_FIRST_ENERGY_INDEX - 1] == MeterValueID::PowerFactorL3Directional);
static_assert(sun_spec_meter_value_ids[SUN_SPEC_METER_FIRST_ENERGY_INDEX] == MeterValueID::EnergyActiveLSumExport);
#endif

// Returns register idx (0 = upper, 1 = lower) of a 32 bit value.
static uint16_t sun_spec_get_uint32_reg(uint32_t val, size_t idx)
{
    return idx == 0 ? static_cast<uint16_t>(val >> 16) : static_cast<uint16_t>(val & 0xFFFF);
}

// Copies the string field registers starting at field_idx into data_values, until the end of the field or data_values.
// data_values is in network byte order, so the string can be copied as is. Returns the number of registers written.
static size_t sun_spec_copy_string_regs(uint16_t *data_values, size_t data_count, const char *str, size_t field_reg_count, size_t field_idx)
{
    const size_t reg_count  = std::min(data_count, field_reg_count - field_idx);
    const size_t str_offset = field_idx * 2;
    const size_t str_len    = strnlen(str, field_reg_count * 2);
    const size_t copy_len   = str_len > str_offset ? std::min(str_len - str_offset, reg_count * 2) : 0;

    uint8_t *data_bytes = reinterpret_cast<uint8_t *>(data_values);

    if (copy_len > 0) {
        memcpy(data_bytes, str + str_offset, copy_len);
    }

    memset(data_bytes + copy_len, 0, reg_count * 2 - copy_len);

    return reg_count;
}

TFModbusTCPExceptionCode ModbusTCP::getSunSpecHoldingRegisters(uint8_t unit_id, uint16_t start_address, uint16_t data_count, uint16_t *data_values) {
    static_assert(SUN_SPEC_METER_VALUE_COUNT * 2 + 2 == SUN_SPEC_METER_MODEL_LENGTH); // + 2 for Evt
#if MODULE_METERS_AVAILABLE()
    static_assert(ARRAY_SIZE(sun_spec_meter_value_ids) == SUN_SPEC_METER_VALUE_COUNT);
#endif
    static_assert(constexpr_strnlen(OPTIONS_MANUFACTURER(), 16 * 2 + 1) <= 16 * 2, "SunSpec: OPTIONS_MANUFACTURER() \"" OPTIONS_MANUFACTURER() "\" is too long for the Mn field of the common model!");
    static_assert(constexpr_strnlen(OPTIONS_PRODUCT_NAME(), 16 * 2 + 1) <= 16 * 2, "SunSpec: OPTIONS_PRODUCT_NAME() \"" OPTIONS_PRODUCT_NAME() "\" is too long for the Md field of the common model!");
    // The full version string (with build timestamp suffix) of beta builds is too long for Vr.
    static_assert(build_version_full_str_len <= 8 * 2 || build_version_str_len <= 8 * 2, "SunSpec: build_version_str() is too long for the Vr field of the common model!");

    const uint32_t request_start = start_address;
    const uint32_t request_end   = request_start + data_count; // exclusive

    static constexpr uint32_t sun_spec_start = SUN_SPEC_BASE_ADDRESS;
    static constexpr uint32_t sun_spec_end   = sun_spec_start + SUN_SPEC_REGISTER_COUNT; // exclusive

    if (this->send_illegal_data_address && (request_start < sun_spec_start || request_end > sun_spec_end)) {
        return TFModbusTCPExceptionCode::IllegalDataAddress;
    }

    // Only fetch the meter values that overlap with the requested registers.
    static constexpr uint32_t values_start = SUN_SPEC_BASE_ADDRESS + SUN_SPEC_METER_MODEL_OFFSET + 2;
    static constexpr uint32_t values_end   = values_start + SUN_SPEC_METER_VALUE_COUNT * 2; // exclusive

    size_t first_value_idx = 0;
    size_t value_count     = 0;

    const uint32_t overlap_start = std::max(request_start, values_start);
    const uint32_t overlap_end   = std::min(request_end, values_end); // exclusive

    if (overlap_start < overlap_end) {
        first_value_idx = (overlap_start - values_start) / 2;
        value_count     = (overlap_end - 1 - values_start) / 2 - first_value_idx + 1;
    }

    // Converted in place into the register representation in network byte order after fetching.
    union {
        float f[SUN_SPEC_METER_VALUE_COUNT];
        uint32_t u[SUN_SPEC_METER_VALUE_COUNT];
    } values;

    for (size_t idx = first_value_idx; idx < first_value_idx + value_count; ++idx) {
        values.f[idx] = NAN;
    }

#if MODULE_METERS_AVAILABLE() && MODULE_EVSE_COMMON_AVAILABLE()
    uint32_t meter_slot = evse_common.get_charger_meter();

    if (value_count > 0 && !sun_spec_cache->index_cache_filled) {
        size_t value_ids_length;

        // Also makes sure that the extra value IDs are generated, so that the index cache can reference them.
        if (meters.get_value_ids_extended(meter_slot, nullptr, &value_ids_length) == MeterValueAvailability::Fresh) {
            meters.fill_index_cache(meter_slot, SUN_SPEC_METER_VALUE_COUNT, sun_spec_meter_value_ids, sun_spec_cache->index_cache);
            sun_spec_cache->index_cache_filled = true;
        }
    }

    if (value_count > 0 && sun_spec_cache->index_cache_filled) {
        meters.get_values_with_cache(meter_slot, &values.f[first_value_idx], &sun_spec_cache->index_cache[first_value_idx], value_count);
    }
#endif

    for (size_t idx = first_value_idx; idx < first_value_idx + value_count; ++idx) {
        if (isnan(values.f[idx])) {
            values.u[idx] = SUN_SPEC_FLOAT_NOT_IMPLEMENTED;
        } else if (idx >= SUN_SPEC_METER_FIRST_ENERGY_INDEX) {
            values.f[idx] *= 1000.0f; // kWh -> Wh
        }

        values.u[idx] = swapBytes(values.u[idx]);
    }

    size_t i = 0;
    while (i < data_count) {
        const uint32_t address = start_address + i;

        if (address < sun_spec_start || address >= sun_spec_end) {
            data_values[i] = 0;
            ++i;
            continue;
        }

        const uint32_t reg = address - SUN_SPEC_BASE_ADDRESS;
        uint16_t val = 0;

        if (reg < SUN_SPEC_COMMON_MODEL_OFFSET) {
            val = sun_spec_get_uint32_reg(SUN_SPEC_ID, reg);
        }
        else if (reg < SUN_SPEC_METER_MODEL_OFFSET) {
            const uint32_t common_reg = reg - SUN_SPEC_COMMON_MODEL_OFFSET;
            const char *str = nullptr;
            size_t field_start = 0;
            size_t field_reg_count = 0;

            if (common_reg == 0) {
                val = SUN_SPEC_COMMON_MODEL_ID;
            } else if (common_reg == 1) {
                val = SUN_SPEC_COMMON_MODEL_LENGTH;
            } else if (common_reg < 18) { // Mn
                str = OPTIONS_MANUFACTURER();
                field_start = 2;
                field_reg_count = 16;
            } else if (common_reg < 34) { // Md
                str = OPTIONS_PRODUCT_NAME();
                field_start = 18;
                field_reg_count = 16;
            } else if (common_reg < 42) { // Opt: not implemented
                val = 0;
            } else if (common_reg < 50) { // Vr
                str = build_version_full_str_len <= 8 * 2 ? build_version_full_str() : build_version_str();
                field_start = 42;
                field_reg_count = 8;
            } else if (common_reg < 66) { // SN
                str = esp32_common.get_uid_cstr();
                field_start = 50;
                field_reg_count = 16;
            } else { // DA
                val = unit_id;
            }

            if (str != nullptr) {
                i += sun_spec_copy_string_regs(&data_values[i], data_count - i, str, field_reg_count, common_reg - field_start);
                continue;
            }
        }
        else if (reg < SUN_SPEC_END_MODEL_OFFSET) {
            const uint32_t meter_reg = reg - SUN_SPEC_METER_MODEL_OFFSET;

            if (meter_reg == 0) {
                val = SUN_SPEC_METER_MODEL_ID;
            } else if (meter_reg == 1) {
                val = SUN_SPEC_METER_MODEL_LENGTH;
            } else if (meter_reg < 2 + SUN_SPEC_METER_VALUE_COUNT * 2) {
                // The values are already in network byte order, so they can be copied as is.
                const size_t value_reg = meter_reg - 2;
                const size_t reg_count = std::min(data_count - i, SUN_SPEC_METER_VALUE_COUNT * 2 - value_reg);

                memcpy(&data_values[i], reinterpret_cast<const uint8_t *>(values.u) + value_reg * 2, reg_count * 2);

                i += reg_count;
                continue;
            } else { // Evt: no events
                val = 0;
            }
        }
        else { // End model
            val = reg == SUN_SPEC_END_MODEL_OFFSET ? SUN_SPEC_END_MODEL_ID : 0;
        }

        data_values[i] = swapBytes(val);
        ++i;
    }

    return TFModbusTCPExceptionCode::Success;
}

TFModbusTCPExceptionCode ModbusTCP::dispatch(RegisterTable table, uint8_t unit_id, TFModbusTCPFunctionCode function_code, uint16_t start_address, uint16_t data_count, void *data_values) {
    switch(function_code) {
        case TFModbusTCPFunctionCode::ReadCoils:
            switch (table) {
                case RegisterTable::WARP:
                    return this->getWarpCoils(start_address, data_count, (uint8_t *) data_values);
                case RegisterTable::Bender:
                case RegisterTable::KEBA:
                case RegisterTable::SunSpec:
                    break;
            }
            break;
        case TFModbusTCPFunctionCode::ReadDiscreteInputs:
            switch (table) {
                case RegisterTable::WARP:
                    return this->getWarpDiscreteInputs(start_address, data_count, (uint8_t *) data_values);
                case RegisterTable::Bender:
                case RegisterTable::KEBA:
                case RegisterTable::SunSpec:
                    break;
            }
            break;
        case TFModbusTCPFunctionCode::ReadHoldingRegisters:
            switch (table) {
                case RegisterTable::WARP:
                    return this->getWarpHoldingRegisters(start_address, data_count, (uint16_t *) data_values);
                case RegisterTable::Bender:
                    return this->getBenderHoldingRegisters(start_address, data_count, (uint16_t *) data_values);
                case RegisterTable::KEBA:
                    return this->getKebaHoldingRegisters(start_address, data_count, (uint16_t *) data_values);
                case RegisterTable::SunSpec:
                    return this->getSunSpecHoldingRegisters(unit_id, start_address, data_count, (uint16_t *) data_values);
            }
            break;
        case TFModbusTCPFunctionCode::ReadInputRegisters:
            switch (table) {
                case RegisterTable::WARP:
                    return this->getWarpInputRegisters(start_address, data_count, (uint16_t *) data_values);
                case RegisterTable::Bender:
                case RegisterTable::KEBA:
                case RegisterTable::SunSpec:
                    break;
            }
            break;
        case TFModbusTCPFunctionCode::WriteMultipleCoils:
            switch (table) {
                case RegisterTable::WARP:
                    return this->setWarpCoils(start_address, data_count, (uint8_t *) data_values);
                case RegisterTable::Bender:
                case RegisterTable::KEBA:
                case RegisterTable::SunSpec:
                    break;
            }
            break;
        case TFModbusTCPFunctionCode::WriteMultipleRegisters:
            switch (table) {
                case RegisterTable::WARP:
                    return this->setWarpHoldingRegisters(start_address, data_count, (uint16_t *) data_values);
                case RegisterTable::Bender:
                    return this->setBenderHoldingRegisters(start_address, data_count, (uint16_t *) data_values);
                case RegisterTable::KEBA:
                    return this->setKebaHoldingRegisters(start_address, data_count, (uint16_t *) data_values);
                case RegisterTable::SunSpec:
                    break;
            }
            break;
        case TFModbusTCPFunctionCode::WriteSingleCoil:
        case TFModbusTCPFunctionCode::WriteSingleRegister:
            esp_system_abort("WriteSingleCoils/Registers should not be passed to receive_cb!");
            break;
        case TFModbusTCPFunctionCode::MaskWriteRegister:
            break;
    }

    return TFModbusTCPExceptionCode::IllegalFunction;
}

void ModbusTCP::start_server() {
    auto table = config.get("table")->asEnum<RegisterTable>();

    if (table == RegisterTable::SunSpec) {
        sun_spec_cache = std::unique_ptr<SunSpecCache>(new SunSpecCache());
    } else {
        cache = std::unique_ptr<Cache>(new Cache());
        fillCache();
    }

    this->send_illegal_data_address = config.get("send_illegal_data_address")->asBool();

    this->hook = server.add_transfer_hook([idx=this->trace_buffer_index](TFModbusTCPServerTransferDirection direction, uint64_t connection_id, const uint8_t *buffer, size_t length){
        // ('S' or 'R') + strlen(UINT64_MAX)=20 + (null terminator or \n)
        // Rest is maximum length of one modbus packet * 2 for bin->hex
        char hex[22 + (TF_MODBUS_TCP_HEADER_LENGTH + TF_MODBUS_TCP_MAX_PAYLOAD_LENGTH) * 2];

        size_t written = snprintf_u(hex, std::size(hex), "%llu%c", connection_id, direction == TFModbusTCPServerTransferDirection::Send ? 'S' : 'R');

        written += hexdump(buffer, length, hex + written, std::size(hex) - written, HexdumpCase::Lower);
        hex[written] = '\n';

        logger.trace_plain(idx, hex, written + 1);
    });

    // Bind to IPv6 any-address (::) with IPV6_V6ONLY=0 in the library, so the server
    // accepts both IPv4 and IPv6 connections on a single dual-stack socket.
    ip_addr_t bind_addr = IPADDR6_INIT(0, 0, 0, 0);
    server.start(
        &bind_addr, config.get("port")->asUint16(),
        [idx=this->trace_buffer_index](uint64_t connection_id, const ip_addr_t *peer_address, uint16_t port) {
            char peer_str[INET6_ADDRSTRLEN];
            tf_ipaddr_ntoa(peer_address, peer_str, sizeof(peer_str));
            logger.printfln("Client %llu %s:%u connected", connection_id, peer_str, port);

            // 'C' + strlen(UINT64_MAX)=20 (conn-id) + (null terminator or \n) + INET6_ADDRSTRLEN + ':' + strlen(UINT16_MAX)=5 (port)
            char buf[INET6_ADDRSTRLEN + 28];
            size_t written = snprintf_u(buf, std::size(buf), "%lluC%s:%hu", connection_id, peer_str, port);
            buf[written] = '\n';

            logger.trace_plain(idx, buf, written + 1);
        },
        [idx=this->trace_buffer_index](uint64_t connection_id, const ip_addr_t *peer_address, uint16_t port, TFModbusTCPServerDisconnectReason reason, int error_number) {
            char peer_str[INET6_ADDRSTRLEN];
            tf_ipaddr_ntoa(peer_address, peer_str, sizeof(peer_str));
            logger.printfln("Client %llu %s:%u disconnected: %s (error %d)", connection_id, peer_str, port, get_tf_modbus_tcp_server_client_disconnect_reason_name(reason), error_number);

            // 'D' + strlen(UINT64_MAX)=20 (conn-id) + (null terminator or \n) + INET6_ADDRSTRLEN + ':' + strlen(UINT16_MAX)=5 (port)
            char buf[INET6_ADDRSTRLEN + 28];
            size_t written = snprintf_u(buf, std::size(buf), "%lluD%s:%hu", connection_id, peer_str, port);
            buf[written] = '\n';

            logger.trace_plain(idx, buf, written + 1);
        },
        [this, table](uint64_t connection_id, uint8_t unit_id, TFModbusTCPFunctionCode function_code, uint16_t start_address, uint16_t data_count, void *data_values) {
            TFModbusTCPExceptionCode result = this->dispatch(table, unit_id, function_code, start_address, data_count, data_values);

            Config *error_counter = nullptr;

            switch (result) {
                case TFModbusTCPExceptionCode::IllegalFunction:
                    error_counter = (Config *)error_counters.get("illegal_function");
                    break;
                case TFModbusTCPExceptionCode::IllegalDataAddress:
                    error_counter = (Config *)error_counters.get("illegal_data_address");
                    break;
                default:
                    break;
            }

            if (error_counter != nullptr) {
                error_counter->updateUint(error_counter->asUint() + 1);
            }

            return result;
        }
    );

    this->tick_task = task_scheduler.scheduleWithFixedDelay([this](){
        server.tick();
    }, 10_ms);
}

void ModbusTCP::stop_server() {
    // We are running in the main task -> cancel can't return WillBeCancelled
    task_scheduler.cancel(this->tick_task);

    server.stop();
    server.remove_transfer_hook(this->hook);
    this->hook = nullptr;
    cache = nullptr;
    sun_spec_cache = nullptr;

    error_counters.get("illegal_function")->updateUint(0);
    error_counters.get("illegal_data_address")->updateUint(0);
    error_counters.get("ignored_write")->updateUint(0);
}

void ModbusTCP::fillCache() {
    if (cache == nullptr)
        return;

    if (boot_stage < BootStage::REGISTER_EVENTS)
        return;

    cache->evse_state = api.getState("evse/state");
    cache->evse_slots = api.getState("evse/slots");
    cache->evse_ll_state = api.getState("evse/low_level_state");
    cache->evse_indicator_led = api.getState("evse/indicator_led");
    cache->evse_gp_output = api.getState("evse/gp_output", false); // Don't log if missing: Only WARP2 has this API.
    cache->evse_hardware_configuration = api.getState("evse/hardware_configuration");
    cache->evse_button_state = api.getState("evse/button_state");
    cache->current_charge = api.getState("charge_tracker/current_charge");
    cache->meter_state = api.getState("meter/state");
    cache->meter_values = api.getState("meter/values");
    cache->meter_phases = api.getState("meter/phases");
    cache->meter_all_values = api.getState("meter/all_values");
    cache->power_manager_state = api.getState("power_manager/state");
    cache->power_manager_external_control = api.getState("power_manager/external_control");
}

// NOTE: assumes filled evse feature cache
bool ModbusTCP::check_read_only(TFModbusTCPExceptionCode *result)
{
    *result = TFModbusTCPExceptionCode::Success;

    bool read_only = !cache->has_feature_evse
#if MODULE_EVSE_COMMON_AVAILABLE()
                  || !cache->evse_slots->get(CHARGING_SLOT_MODBUS_TCP)->get("active")->asBool()
#endif
                     ;

    if (!read_only) {
        return false;
    }

    if (config.get("ignore_writes")->asBool()) {
        *result = TFModbusTCPExceptionCode::Success;

        auto ignored_write = error_counters.get("ignored_write");
        ignored_write->updateUint(ignored_write->asUint() + 1);
    }
    else {
        *result = TFModbusTCPExceptionCode::IllegalFunction;
    }

    return true;
}

void ModbusTCP::restart_server() {
    this->stop_server();
    if (this->config.get("enable")->asBool())
        this->start_server();
}

void ModbusTCP::register_events() {
    ++ignored_events;
    event.registerEvent("modbus_tcp/config", {}, [this](const Config *_config) {
        if (ignored_events > 0) {
            --ignored_events;
            return EventResult::OK;
        }
        this->restart_server();
        return EventResult::OK;
    });

    ++ignored_events;
    event.registerEvent("evse/modbus_tcp_enabled", {}, [this](const Config *_config) {
        if (ignored_events > 0) {
            --ignored_events;
            return EventResult::OK;
        }
        this->restart_server();
        return EventResult::OK;
    });
}

void ModbusTCP::setup()
{
    api.restorePersistentConfig("modbus_tcp/config", &config);

    if (!config.get("enable")->asBool()) {
        initialized = true;
        return;
    }

    task_scheduler.scheduleOnce([this](){
        start_server();
        started = true;
    });

    initialized = true;
}

void ModbusTCP::register_urls()
{
    api.addPersistentConfig("modbus_tcp/config", &config);
    api.addState("modbus_tcp/error_counters", &error_counters);
}

void ModbusTCP::pre_reboot()
{
    stop_server();
}
