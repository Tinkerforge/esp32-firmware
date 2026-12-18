/* esp32-firmware
 * Copyright (C) 2024 Matthias Bolte <matthias@tinkerforge.com>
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

#pragma once

#include <stdint.h>

#include "config.h"
#include "module.h"
#include "language.h"
#include "battery_modbus_tcp.h"
#include "generated/battery_modbus_tcp_table_id.enum.h"
#include "generated/kostal_plenticore_plus_g2_variant.enum.h"
#include "generated/kostal_plenticore_g3_variant.enum.h"
#include "modules/batteries/ibattery_generator.h"

#include "options.h"

#if defined(__GNUC__)
#pragma GCC diagnostic push
#include "gcc_warnings.h"
#pragma GCC diagnostic ignored "-Weffc++"
#endif

class BatteriesModbusTCP final : public IModule, public IBatteryGenerator
{
public:
    // for IModule
    void pre_setup() override;
    void register_urls() override;
    void loop() override;

    // for IBatteryGenerator
    [[gnu::const]] BatteryClassID get_class() const override;
    virtual IBattery *new_battery(uint32_t slot, Config *state, Config *errors) override;
    [[gnu::const]] virtual const Config *get_config_prototype() override;
    [[gnu::const]] virtual const Config *get_state_prototype() override;
    [[gnu::const]] virtual const Config *get_errors_prototype() override;
    virtual String validate_config(Config &update, ConfigSource source) override;

    void trace_timestamp();

    size_t trace_buffer_index;

private:
    enum class TestState : uint8_t {
        Start,
        Connect,
        Connecting,
        Disconnect,
        Done,
        CreateDiscover,
        DestroyDiscover,
        Discovering,
        CreateWriter,
        DestroyWriter,
        Writing,
    };

    void test_flush_log();
    [[gnu::format(__printf__, 2, 0)]] void test_vprintfln(const char *fmt, va_list args);
    [[gnu::format(__printf__, 2, 3)]] void test_printfln(const char *fmt, ...);
    void test_load_table(const Config *table_config);

    Config config_prototype;
    Config table_custom_register_block_prototype;
    std::vector<ConfUnionPrototype<BatteryModbusTCPTableID>> table_prototypes;
    Config state_prototype;
    //Config errors_prototype;

    ConfigRoot test_start_config;
    std::vector<ConfUnionPrototype<BatteryModbusTCPTableID>> test_start_table_prototypes;
    ConfigRoot test_keep_alive_config;
    ConfigRoot test_stop_config;

    struct Test {
        micros_t last_keep_alive = 0_us;
        seconds_t repeat_interval;
        seconds_t kostal_plenticore_g3_watchdog_timeout = 0_s;
        micros_t printfln_last_flush = 0_us;
        TFGenericTCPSharedClient *shared_client = nullptr;
        uint32_t slot;
        String host;
        uint32_t cookie;
        Config *discover_table_config = nullptr;
        BatteryModbusTCP::DiscoverContext *discover_ctx = nullptr;
        BatteryModbusTCP::TableSpec *table = nullptr;
        BatteryModbusTCP::WriterContext *writer_ctx = nullptr;
        size_t printfln_buffer_used = 0;
        uint16_t port;
        uint16_t transaction_id_mask = UINT16_MAX;
        Language language;
        uint8_t device_address;
        BatteryMode mode;
        BatteryModbusTCPTableID table_id;
        TestState state;
        TestState state_after_destroy_discover;
        bool reconnect = false;
        bool stop = false;

        union {
            KostalPlenticorePlusG2Variant kostal_plenticore_plus_g2_variant;
            KostalPlenticoreG3Variant kostal_plenticore_g3_variant;
        };

        char printfln_buffer[512] = "";
    };

    Test *test = nullptr;

    BatteryModbusTCP *instances[OPTIONS_BATTERIES_MAX_SLOTS()];
    millis_t last_force_mode[OPTIONS_BATTERIES_MAX_SLOTS()];

    micros_t last_trace_timestamp = -1_us;
};

#if defined(__GNUC__)
#pragma GCC diagnostic pop
#endif

#include "options_end.h"
