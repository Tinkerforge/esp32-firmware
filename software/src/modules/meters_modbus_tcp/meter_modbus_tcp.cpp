/* esp32-firmware
 * Copyright (C) 2023 Mattias Schäffersmann <mattias@tinkerforge.com>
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

#define EVENT_LOG_PREFIX "meters_mbtcp"
#define TRACE_LOG_PREFIX nullptr

#include "meter_modbus_tcp.h"

#include <float.h>

#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "generated/meter_modbus_tcp_specs.h"
#include "tools/float.h"
#include "tools/sun_spec.h"
#include "tools/hexdump.h"

#include "options.h"
#include "gcc_warnings.h"

// Pro V1 and Pro V2 read the same registers, just with different scale factors
namespace FoxESSH3ProHybridInverterBattery1Address = FoxESSH3ProV1HybridInverterBattery1Address;
namespace FoxESSH3ProHybridInverterBattery2Address = FoxESSH3ProV1HybridInverterBattery2Address;
namespace FoxESSH3ProHybridInverterBattery1Plus2Address = FoxESSH3ProV1HybridInverterBattery1Plus2Address;

struct FoxESSH3ProVersionTables {
    const MeterModbusTCP::TableSpec *detect;
    const MeterModbusTCP::TableSpec *v1;
    const MeterModbusTCP::TableSpec *v2;
};

static const FoxESSH3ProVersionTables fox_ess_h3_pro_version_tables[] = {
    {
        &fox_ess_h3_pro_hybrid_inverter_version_detect_table,
        &fox_ess_h3_pro_v1_hybrid_inverter_table,
        &fox_ess_h3_pro_v2_hybrid_inverter_table,
    },
    {
        &fox_ess_h3_pro_hybrid_inverter_grid_version_detect_table,
        &fox_ess_h3_pro_v1_hybrid_inverter_grid_table,
        &fox_ess_h3_pro_v2_hybrid_inverter_grid_table,
    },
    {
        &fox_ess_h3_pro_hybrid_inverter_battery_1_version_detect_table,
        &fox_ess_h3_pro_v1_hybrid_inverter_battery_1_table,
        &fox_ess_h3_pro_v2_hybrid_inverter_battery_1_table,
    },
    {
        &fox_ess_h3_pro_hybrid_inverter_battery_2_version_detect_table,
        &fox_ess_h3_pro_v1_hybrid_inverter_battery_2_table,
        &fox_ess_h3_pro_v2_hybrid_inverter_battery_2_table,
    },
    {
        &fox_ess_h3_pro_hybrid_inverter_battery_1_plus_2_version_detect_table,
        &fox_ess_h3_pro_v1_hybrid_inverter_battery_1_plus_2_table,
        &fox_ess_h3_pro_v2_hybrid_inverter_battery_1_plus_2_table,
    },
    {
        &fox_ess_h3_pro_hybrid_inverter_load_version_detect_table,
        &fox_ess_h3_pro_v1_hybrid_inverter_load_table,
        &fox_ess_h3_pro_v2_hybrid_inverter_load_table,
    },
    {
        &fox_ess_h3_pro_hybrid_inverter_pv_version_detect_table,
        &fox_ess_h3_pro_v1_hybrid_inverter_pv_table,
        &fox_ess_h3_pro_v2_hybrid_inverter_pv_table,
    },
};

#define NUMBER_TO_ADDRESS(number) ((number) - 1u)

#define MODBUS_VALUE_TYPE_TO_REGISTER_COUNT(x) (static_cast<uint8_t>(x) & 0x07)
#define MODBUS_VALUE_TYPE_TO_REGISTER_ORDER_LE(x) ((static_cast<uint8_t>(x) >> 5) & 1)

#if defined(BOARD_HAS_PSRAM)
#define trace(fmt, ...) \
    do { \
        meters_modbus_tcp.trace_timestamp(); \
        logger.tracefln_plain(meters_modbus_tcp.trace_buffer_index, fmt __VA_OPT__(,) __VA_ARGS__); \
    } while (0)
#else
#define trace(fmt, ...) do {} while (0)
#endif

// ReadBlock stores its register and spec counts as uint8_t, ValueSpec stores its transform index as uint8_t
static_assert(METER_MODBUS_TCP_REGISTER_BUFFER_SIZE <= UINT8_MAX);
static_assert(OPTIONS_METERS_MODBUS_TCP_MAX_CUSTOM_REGISTERS() <= UINT8_MAX);

MeterClassID MeterModbusTCP::get_class() const
{
    return MeterClassID::ModbusTCP;
}

void MeterModbusTCP::setup(Config *ephemeral_config)
{
    host      = ephemeral_config->get("host")->asString();
    port      = ephemeral_config->get("port")->asUint16();
    table_id  = ephemeral_config->get("table")->getTag<MeterModbusTCPTableID>();

    auto ephemeral_table_config = ephemeral_config->get("table")->get();

    switch (table_id) {
    case MeterModbusTCPTableID::None:
        logger.printfln_meter("No table selected");
        break;

    case MeterModbusTCPTableID::Custom: {
            device_address = ephemeral_table_config->get("device_address")->asUint8();

            const Config *registers = static_cast<const Config *>(ephemeral_table_config->get("registers"));
            uint16_t registers_count = static_cast<uint16_t>(registers->count());

            // FIXME: leaking this, because as of right now meter instances don't get destroyed
            TableSpec *custom_table = new TableSpec;
            ValueSpec *custom_specs = new ValueSpec[registers_count];
            ValueTransform transforms[OPTIONS_METERS_MODBUS_TCP_MAX_CUSTOM_REGISTERS() + 1]; // worst case is one transform per register plus the identity transform
            size_t transforms_length = 1;
            ReadBlock blocks[OPTIONS_METERS_MODBUS_TCP_MAX_CUSTOM_REGISTERS()]; // worst case is one block per register
            uint16_t blocks_length = 0;
            size_t block_start_address = 0;
            MeterValueID *custom_ids = new MeterValueID[registers_count];

            transforms[VALUE_TRANSFORM_INDEX_IDENTITY].offset = 0.0f;
            transforms[VALUE_TRANSFORM_INDEX_IDENTITY].scale_factor = 1.0f;

            for (size_t i = 0; i < registers_count; ++i) {
                const Config *register_ = static_cast<const Config *>(registers->get(i));

                custom_specs[i].start_address = register_->get("addr")->asUint();
                custom_specs[i].register_type = register_->get("rtype")->asEnum<ModbusRegisterType>();
                custom_specs[i].value_type = register_->get("vtype")->asEnum<ModbusValueType>();
                custom_specs[i].drop_sign = false; // FIXME: expose in API?

                float offset = register_->get("off")->asFloat();
                float scale_factor = register_->get("scale")->asFloat();
                size_t transform_index = 0;

                while (transform_index < transforms_length
                    && (!is_exactly_equal(transforms[transform_index].offset, offset)
                     || !is_exactly_equal(transforms[transform_index].scale_factor, scale_factor))) {
                    ++transform_index;
                }

                if (transform_index == transforms_length) {
                    transforms[transform_index].offset = offset;
                    transforms[transform_index].scale_factor = scale_factor;
                    ++transforms_length;
                }

                custom_specs[i].transform_index = static_cast<uint8_t>(transform_index);

                custom_ids[i] = register_->get("id")->asEnum<MeterValueID>();

                size_t start_address = custom_specs[i].start_address;
                size_t register_count = MODBUS_VALUE_TYPE_TO_REGISTER_COUNT(custom_specs[i].value_type);

                if (blocks_length > 0 && custom_specs[i].register_type == custom_specs[i - 1].register_type) {
                    ReadBlock *block = &blocks[blocks_length - 1];
                    size_t block_register_count = block->register_count;

                    if (start_address >= block_start_address
                     && start_address <= block_start_address + block_register_count
                     && start_address + register_count - block_start_address <= METER_MODBUS_TCP_REGISTER_BUFFER_SIZE) {
                        block->register_count = static_cast<uint8_t>(std::max(block_register_count, start_address + register_count - block_start_address));
                        ++block->specs_length;
                        continue;
                    }
                }

                block_start_address = start_address;
                blocks[blocks_length].register_count = static_cast<uint8_t>(register_count);
                blocks[blocks_length].specs_length = 1;
                ++blocks_length;
            }

            ReadBlock *custom_blocks = new ReadBlock[blocks_length];
            memcpy(custom_blocks, blocks, sizeof(ReadBlock) * blocks_length);

            ValueTransform *custom_transforms = new ValueTransform[transforms_length];
            memcpy(custom_transforms, transforms, sizeof(ValueTransform) * transforms_length);

            custom_table->fixed_location = MeterLocation::Unknown;
            custom_table->specs = custom_specs;
            custom_table->transforms = custom_transforms;
            custom_table->blocks = custom_blocks;
            custom_table->blocks_length = blocks_length;
            custom_table->ids = custom_ids;
            custom_table->ids_length = registers_count;
            custom_table->index = nullptr; // identity mapping
            custom_table->f32_negative_max_as_nan = false;

            primary_table = custom_table;
        }

        break;

#include "generated/meter_modbus_tcp_table_lookup_cases.inc"

    default:
        logger.printfln_meter("Unknown table: %u", static_cast<uint8_t>(table_id));
        break;
    }

    if (primary_table == nullptr) {
        return;
    }

    set_table(primary_table);

    if (table->fixed_location != MeterLocation::Unknown) {
        ephemeral_config->get("location")->updateEnum(table->fixed_location);
    }

    if (table->ids_length > 0) {
        meters.declare_value_ids(slot, table->ids, table->ids_length);
    }

    if (table->blocks_length > 0) {
        task_scheduler.scheduleUncancelable([this]() {
            if (read_allowed) {
                read_allowed = false;
                read_next();
            }
        }, 2_s, 1_s);
    }
}

void MeterModbusTCP::register_events()
{
    if (table == nullptr || table->blocks_length == 0) {
        return;
    }

    network.on_network_connected([this](const Config *connected) {
        if (connected->asBool()) {
            start_connection();
        }
        else {
            stop_connection();
        }

        return EventResult::OK;
    });
}

void MeterModbusTCP::pre_reboot()
{
    stop_connection();
}

void MeterModbusTCP::connect_callback(TFGenericTCPClientConnectResult result, TFGenericTCPClientPoolShareLevel share_level)
{
    GenericModbusTCPClient::connect_callback(result, share_level);

    trace("m%lu c%d sl%d", slot, static_cast<int>(result), static_cast<int>(share_level));

    if (result != TFGenericTCPClientConnectResult::Connected) {
        return;
    }

    generic_read_request.data = register_buffer;
    generic_read_request.done_callback = [this]{ read_done(); };

    if (reset_table_on_connect) {
        set_table(primary_table);
    }

    spec_index = 0;
    block_index = 0;

    read_next();
}

void MeterModbusTCP::disconnect_callback(TFGenericTCPClientDisconnectReason reason, TFGenericTCPClientPoolShareLevel share_level)
{
    trace("m%lu d%d sl%d", slot, static_cast<int>(reason), static_cast<int>(share_level));

    read_allowed = false;
}

void MeterModbusTCP::set_table(const TableSpec *new_table)
{
    static const struct {
        const TableSpec *table;
        ParseFunction parse_function;
    } parse_functions[] = {
        {&sungrow_hybrid_inverter_output_type_table,                            &MeterModbusTCP::parse_sungrow_hybrid_inverter_output_type},
        {&sungrow_string_inverter_output_type_table,                            &MeterModbusTCP::parse_sungrow_string_inverter_output_type},
        {&deye_hybrid_inverter_battery_device_type_table,                       &MeterModbusTCP::parse_deye_hybrid_inverter_battery_device_type},
        {&deye_hybrid_inverter_pv_device_type_table,                            &MeterModbusTCP::parse_deye_hybrid_inverter_pv_device_type},
        {&goodwe_inverter_grid_detect_table,                                    &MeterModbusTCP::parse_goodwe_inverter_grid_detect},
        {&goodwe_inverter_battery_modes_table,                                  &MeterModbusTCP::parse_goodwe_inverter_battery_modes},
        {&fronius_gen24_plus_battery_type_table,                                &MeterModbusTCP::parse_fronius_gen24_plus_battery_type},
        {&huawei_sun2000_battery_product_model_table,                           &MeterModbusTCP::parse_huawei_sun2000_battery_product_model},
        {&huawei_sun2000_pv_string_count_table,                                 &MeterModbusTCP::parse_huawei_sun2000_pv_string_count},
        {&huawei_sun2000_smart_dongle_battery_product_model_table,              &MeterModbusTCP::parse_huawei_sun2000_smart_dongle_battery_product_model},
        {&fronius_verto_plus_battery_type_table,                                &MeterModbusTCP::parse_fronius_verto_plus_battery_type},
        {&fox_ess_h3_pro_hybrid_inverter_version_detect_table,                  &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_version_detect},
        {&fox_ess_h3_pro_hybrid_inverter_grid_version_detect_table,             &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_version_detect},
        {&fox_ess_h3_pro_hybrid_inverter_battery_1_version_detect_table,        &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_version_detect},
        {&fox_ess_h3_pro_hybrid_inverter_battery_2_version_detect_table,        &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_version_detect},
        {&fox_ess_h3_pro_hybrid_inverter_battery_1_plus_2_version_detect_table, &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_version_detect},
        {&fox_ess_h3_pro_hybrid_inverter_load_version_detect_table,             &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_version_detect},
        {&fox_ess_h3_pro_hybrid_inverter_pv_version_detect_table,               &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_version_detect},
        {&phoenix_contact_empro_detect_table,                                   &MeterModbusTCP::parse_phoenix_contact_empro_detect},
        {&sungrow_hybrid_inverter_grid_table,                                   &MeterModbusTCP::parse_sungrow_hybrid_inverter_grid},
        {&sungrow_string_inverter_grid_table,                                   &MeterModbusTCP::parse_sungrow_string_inverter_grid},
        {&sungrow_hybrid_inverter_battery_table,                                &MeterModbusTCP::parse_sungrow_hybrid_inverter_battery},
        {&victron_energy_gx_load_table,                                         &MeterModbusTCP::parse_victron_energy_gx_load},
        {&victron_energy_gx_pv_table,                                           &MeterModbusTCP::parse_victron_energy_gx_pv},
        {&goodwe_inverter_battery_1_plus_2_table,                               &MeterModbusTCP::parse_goodwe_inverter_battery_1_plus_2},
        {&goodwe_inverter_pv_table,                                             &MeterModbusTCP::parse_goodwe_inverter_pv},
        {&fronius_gen24_plus_battery_integer_table,                             &MeterModbusTCP::parse_fronius_gen24_plus_battery},
        {&fronius_gen24_plus_battery_float_table,                               &MeterModbusTCP::parse_fronius_gen24_plus_battery},
        {&solaredge_hybrid_inverter_battery_1_plus_2_table,                     &MeterModbusTCP::parse_solaredge_hybrid_inverter_battery_1_plus_2},
        {&solaredge_hybrid_inverter_pv_table,                                   &MeterModbusTCP::parse_solaredge_hybrid_inverter_pv},
        {&fox_ess_h3_smart_hybrid_inverter_battery_1_table,                     &MeterModbusTCP::parse_fox_ess_h3_smart_hybrid_inverter_battery_1},
        {&fox_ess_h3_smart_hybrid_inverter_battery_2_table,                     &MeterModbusTCP::parse_fox_ess_h3_smart_hybrid_inverter_battery_2},
        {&fox_ess_h3_smart_hybrid_inverter_battery_1_plus_2_table,              &MeterModbusTCP::parse_fox_ess_h3_smart_hybrid_inverter_battery_1_plus_2},
        {&fox_ess_h3_pro_v1_hybrid_inverter_battery_1_table,                    &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_battery_1},
        {&fox_ess_h3_pro_v2_hybrid_inverter_battery_1_table,                    &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_battery_1},
        {&fox_ess_h3_pro_v1_hybrid_inverter_battery_2_table,                    &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_battery_2},
        {&fox_ess_h3_pro_v2_hybrid_inverter_battery_2_table,                    &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_battery_2},
        {&fox_ess_h3_pro_v1_hybrid_inverter_battery_1_plus_2_table,             &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_battery_1_plus_2},
        {&fox_ess_h3_pro_v2_hybrid_inverter_battery_1_plus_2_table,             &MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_battery_1_plus_2},
        {&sma_hybrid_inverter_battery_table,                                    &MeterModbusTCP::parse_sma_hybrid_inverter_battery},
        {&varta_flex_grid_table,                                                &MeterModbusTCP::parse_varta_flex_grid},
        {&varta_flex_battery_table,                                             &MeterModbusTCP::parse_varta_flex_battery},
        {&solis_hybrid_inverter_battery_table,                                  &MeterModbusTCP::parse_solis_hybrid_inverter_battery},
        {&solis_hybrid_inverter_load_table,                                     &MeterModbusTCP::parse_solis_hybrid_inverter_load},
        {&solis_hybrid_inverter_pv_table,                                       &MeterModbusTCP::parse_solis_hybrid_inverter_pv},
        {&growatt_hybrid_inverter_table,                                        &MeterModbusTCP::parse_growatt_hybrid_inverter},
        {&growatt_hybrid_inverter_grid_table,                                   &MeterModbusTCP::parse_growatt_hybrid_inverter_grid},
        {&growatt_hybrid_inverter_battery_table,                                &MeterModbusTCP::parse_growatt_hybrid_inverter_battery},
        {&growatt_hybrid_inverter_load_table,                                   &MeterModbusTCP::parse_growatt_hybrid_inverter_load},
        {&fronius_verto_plus_battery_integer_table,                             &MeterModbusTCP::parse_fronius_verto_plus_battery},
        {&fronius_verto_plus_battery_float_table,                               &MeterModbusTCP::parse_fronius_verto_plus_battery},

#include "generated/meter_modbus_tcp_parse_lookup.inc"
    };

    table = new_table;
    parse_function = nullptr;

    for (size_t i = 0; i < ARRAY_SIZE(parse_functions); ++i) {
        if (parse_functions[i].table == new_table) {
            parse_function = parse_functions[i].parse_function;
            break;
        }
    }
}

void MeterModbusTCP::read_next()
{
    const ValueSpec *spec = &table->specs[spec_index];
    const ReadBlock *block = &table->blocks[block_index];

    generic_read_request.register_type = spec->register_type;
    generic_read_request.start_address = spec->start_address;
    generic_read_request.register_count = block->register_count;

    start_generic_read();
}

void MeterModbusTCP::read_done()
{
    read_allowed = true;

    if (generic_read_request.result != TFModbusTCPClientTransactionResult::Success) {
        trace("m%lu a%zu c%zu e%lu",
              slot,
              generic_read_request.start_address,
              generic_read_request.register_count,
              static_cast<uint32_t>(generic_read_request.result));

        if (generic_read_request.result == TFModbusTCPClientTransactionResult::Aborted) {
            // an abort is triggered before a connection close or before a forced reconnect,
            // stop reading. in both cases the reading will be restarted by the automatic reconnect
            read_allowed = false;
        }
        else if (generic_read_request.result == TFModbusTCPClientTransactionResult::Timeout) {
            auto timeout = errors->get("timeout");
            timeout->updateUint(timeout->asUint() + 1);
        }
        else if (generic_read_request.result == TFModbusTCPClientTransactionResult::ModbusIllegalDataAddress
              && table == &goodwe_inverter_grid_detect_table
              && generic_read_request.start_address == GoodweInverterGridDetectAddress::ActiveEnergyTotalBuyTotal) {
            logger.printfln_meter("Goodwe inverter with 32-bit grid energy registers detected (reading 64-bit grid energy register returns error)");

            set_table(&goodwe_inverter_grid_32bit_energy_table);
            spec_index = 0;
            block_index = 0;

            meters.declare_value_ids(slot, table->ids, table->ids_length);
        }

        return; // make a little pause after each error or restart
    }

    trace("m%lu a%zu c%zu",
          slot,
          generic_read_request.start_address,
          generic_read_request.register_count);

#if defined(BOARD_HAS_PSRAM)
    char data_buf[METER_MODBUS_TCP_REGISTER_BUFFER_SIZE * 4 + 1]; // 4 nibble per register plus \n
    size_t data_buf_used = hexdump(generic_read_request.data, generic_read_request.register_count, data_buf, ARRAY_SIZE(data_buf), HexdumpCase::Lower);
    data_buf[data_buf_used] = '\n';
    ++data_buf_used;

    logger.trace_plain(meters_modbus_tcp.trace_buffer_index, data_buf, data_buf_used);
#endif

    size_t specs_length = table->blocks[block_index].specs_length;

    for (size_t i = 0; i < specs_length; ++i) {
        if (!parse()) {
            spec_index = 0;
            block_index = 0;
            return; // make a little pause after each restart
        }

        ++spec_index;
    }

    ++block_index;

    if (block_index >= table->blocks_length) {
        spec_index = 0;
        block_index = 0;
        meters.finish_update(slot);
        return; // make a little pause after each round trip
    }

    read_allowed = false;
    read_next();
}

bool MeterModbusTCP::parse_sungrow_hybrid_inverter_output_type(ParseContext *ctx)
{
    if (ctx->start_address == SungrowHybridInverterOutputTypeAddress::OutputType) {
        switch (ctx->c16.u) {
        case 0:
            logger.printfln_meter("Sungrow 1P2L hybrid inverter detected");
            set_table(&sungrow_hybrid_inverter_1p2l_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        case 1:
            logger.printfln_meter("Sungrow 3P4L hybrid inverter detected");
            set_table(&sungrow_hybrid_inverter_3p4l_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        case 2:
            logger.printfln_meter("Sungrow 3P3L hybrid inverter detected");
            set_table(&sungrow_hybrid_inverter_3p3l_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        default:
            logger.printfln_meter("Sungrow hybrid inverter has unknown output type: %u", ctx->c16.u);
            break;
        }
    }

    return false;
}

bool MeterModbusTCP::parse_sungrow_string_inverter_output_type(ParseContext *ctx)
{
    if (ctx->start_address == SungrowStringInverterOutputTypeAddress::OutputType) {
        switch (ctx->c16.u) {
        case 0:
            logger.printfln_meter("Sungrow 1P2L string inverter detected");
            set_table(&sungrow_string_inverter_1p2l_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        case 1:
            logger.printfln_meter("Sungrow 3P4L string inverter detected");
            set_table(&sungrow_string_inverter_3p4l_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        case 2:
            logger.printfln_meter("Sungrow 3P3L string inverter detected");
            set_table(&sungrow_string_inverter_3p3l_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        default:
            logger.printfln_meter("Sungrow string inverter has unknown output type: %u", ctx->c16.u);
            break;
        }
    }

    return false;
}

bool MeterModbusTCP::parse_deye_hybrid_inverter_battery_device_type(ParseContext *ctx)
{
    if (ctx->start_address == DeyeHybridInverterBatteryDeviceTypeAddress::DeviceType) {
        switch (ctx->c16.u) {
        case 0x0002:
        case 0x0003:
        case 0x0004:
            logger.printfln_meter("Deye hybrid inverter has unsupported device type: 0x%04x", ctx->c16.u);
            break;

        case 0x0005:
            logger.printfln_meter("Deye hybrid inverter with low-voltage battery detected");
            set_table(&deye_hybrid_inverter_battery_low_voltage_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        case 0x0006:
        case 0x0106:
            logger.printfln_meter("Deye hybrid inverter with high-voltage battery detected: 0x%04x", ctx->c16.u);
            set_table(&deye_hybrid_inverter_battery_high_voltage_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        default:
            logger.printfln_meter("Deye hybrid inverter has unknown device type: 0x%04x", ctx->c16.u);
            break;
        }
    }

    return false;
}

bool MeterModbusTCP::parse_deye_hybrid_inverter_pv_device_type(ParseContext *ctx)
{
    if (ctx->start_address == DeyeHybridInverterPVDeviceTypeAddress::DeviceType) {
        switch (ctx->c16.u) {
        case 0x0002:
        case 0x0003:
        case 0x0004:
            logger.printfln_meter("Deye hybrid inverter has unsupported device type: 0x%04x", ctx->c16.u);
            return false;

        case 0x0005:
            logger.printfln_meter("Deye hybrid inverter with low-voltage battery detected");
            set_table(&deye_hybrid_inverter_pv_low_voltage_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        case 0x0006:
        case 0x0106:
            logger.printfln_meter("Deye hybrid inverter with high-voltage battery detected: 0x%04x", ctx->c16.u);
            set_table(&deye_hybrid_inverter_pv_high_voltage_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        default:
            logger.printfln_meter("Deye hybrid inverter has unknown device type: 0x%04x", ctx->c16.u);
            return false;
        }
    }

    return false;
}

bool MeterModbusTCP::parse_goodwe_inverter_grid_detect(ParseContext *ctx)
{
    if (ctx->start_address == GoodweInverterGridDetectAddress::ActiveEnergyTotalBuyTotal) {
        if (ctx->c64.u == UINT64_MAX) {
            logger.printfln_meter("Goodwe inverter with 32-bit grid energy registers detected (reading 64-bit grid energy register returns invalid value)");
            set_table(&goodwe_inverter_grid_32bit_energy_table);
        }
        else {
            logger.printfln_meter("Goodwe inverter with 64-bit grid energy registers detected");
            set_table(&goodwe_inverter_grid_64bit_energy_table);
        }

        meters.declare_value_ids(slot, table->ids, table->ids_length);
    }

    return false;
}

bool MeterModbusTCP::parse_goodwe_inverter_battery_modes(ParseContext *ctx)
{
    if (ctx->start_address == GoodweInverterBatteryModesAddress::Battery1Mode) {
        goodwe_inverter.battery_1_mode = ctx->c16.u;

        if (goodwe_inverter.battery_1_mode == UINT16_MAX) {
            // The undocumented value 65535 has been observed in the wild. Treat it as "no battery"
            goodwe_inverter.battery_1_mode = 0;
        }

        return true;
    }

    if (ctx->start_address == GoodweInverterBatteryModesAddress::Battery2Mode) {
        goodwe_inverter.battery_2_mode = ctx->c16.u;

        if (goodwe_inverter.battery_2_mode == UINT16_MAX) {
            // The undocumented value 65535 has been observed in the wild. Treat it as "no battery"
            goodwe_inverter.battery_2_mode = 0;
        }

        if (goodwe_inverter.battery_1_mode != 0 && goodwe_inverter.battery_2_mode != 0) {
            logger.printfln_meter("Goodwe inverter with battery 1 and 2 detected");
            set_table(&goodwe_inverter_battery_1_plus_2_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
        }
        else if (goodwe_inverter.battery_1_mode != 0 && goodwe_inverter.battery_2_mode == 0) {
            logger.printfln_meter("Goodwe inverter with battery 1 detected");
            set_table(&goodwe_inverter_battery_1_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
        }
        else if (goodwe_inverter.battery_1_mode == 0 && goodwe_inverter.battery_2_mode != 0) {
            logger.printfln_meter("Goodwe inverter with battery 2 detected");
            set_table(&goodwe_inverter_battery_2_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
        }
        else {
            logger.printfln_meter("Goodwe inverter without battery detected");
        }
    }

    return false;
}

bool MeterModbusTCP::parse_fronius_gen24_plus_battery_type(ParseContext *ctx)
{
    if (ctx->start_address == FroniusGEN24PlusBatteryTypeAddress::DeviceModel) {
        if (ctx->c16.u == ((static_cast<uint16_t>('P') << 8) | static_cast<uint16_t>('r'))
         || ctx->c16.u == ((static_cast<uint16_t>('S') << 8) | static_cast<uint16_t>('y'))) {
            return true;
        }

        logger.printfln_meter("Could not detect Fronius GEN24 [Plus] inverter: %u", ctx->c16.u);
        return false;
    }

    if (ctx->start_address == FroniusGEN24PlusBatteryTypeAddress::IntegerModelIDOrFloatVArMaxPct) {
        fronius_gen24_plus.integer_model_id_or_float_varmaxpct = ctx->c16.u;
        return true;
    }

    if (ctx->start_address == FroniusGEN24PlusBatteryTypeAddress::IntegerModelLengthOrFloatVArAvalPct) {
        fronius_gen24_plus.integer_model_length_or_float_varavalpct = ctx->c16.u;
        return true;
    }

    if (ctx->start_address == FroniusGEN24PlusBatteryTypeAddress::IntegerInput1IDOrFloatModelID) {
        fronius_gen24_plus.integer_input1_id_or_float_model_id = ctx->c16.u;
        return true;
    }

    if (ctx->start_address == FroniusGEN24PlusBatteryTypeAddress::IntegerInput1IDStringOrFloatModelLength) {
        fronius_gen24_plus.integer_input1_id_string_or_float_model_length = ctx->c16.u;

        if (fronius_gen24_plus.integer_model_id_or_float_varmaxpct == 160
         && fronius_gen24_plus.integer_model_length_or_float_varavalpct == 88
         && fronius_gen24_plus.integer_input1_id_or_float_model_id == 1
         && fronius_gen24_plus.integer_input1_id_string_or_float_model_length == ((static_cast<uint16_t>('M') << 8) | static_cast<uint16_t>('P'))) {
            logger.printfln_meter("Fronius GEN24 Plus inverter in SunSpec int+sf mode detected");
            fronius_gen24_plus.integer_start_address_shift = 0;
            set_table(&fronius_gen24_plus_battery_integer_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
        }
        else if (fronius_gen24_plus.integer_model_id_or_float_varmaxpct == 160
              && fronius_gen24_plus.integer_model_length_or_float_varavalpct == 48
              && fronius_gen24_plus.integer_input1_id_or_float_model_id == 1
              && fronius_gen24_plus.integer_input1_id_string_or_float_model_length == ((static_cast<uint16_t>('M') << 8) | static_cast<uint16_t>('P'))) {
            logger.printfln_meter("Fronius GEN24 inverter without battery in SunSpec int+sf mode detected");
        }
        else if (fronius_gen24_plus.integer_input1_id_or_float_model_id == 160
              && fronius_gen24_plus.integer_input1_id_string_or_float_model_length == 88) {
            logger.printfln_meter("Fronius GEN24 Plus inverter in SunSpec float mode detected");
            fronius_gen24_plus.integer_start_address_shift = 10;
            set_table(&fronius_gen24_plus_battery_float_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
        }
        else if (fronius_gen24_plus.integer_input1_id_or_float_model_id == 160
              && fronius_gen24_plus.integer_input1_id_string_or_float_model_length == 48) {
            logger.printfln_meter("Fronius GEN24 inverter without battery in SunSpec float mode detected");
        }
        else {
            logger.printfln_meter("Could not detect Fronius GEN24 [Plus] inverter: %u, %u, %u, %u",
                                  fronius_gen24_plus.integer_model_id_or_float_varmaxpct,
                                  fronius_gen24_plus.integer_model_length_or_float_varavalpct,
                                  fronius_gen24_plus.integer_input1_id_or_float_model_id,
                                  fronius_gen24_plus.integer_input1_id_string_or_float_model_length);
        }
    }

    return false;
}

bool MeterModbusTCP::parse_huawei_sun2000_battery_product_model(ParseContext *ctx)
{
    if (ctx->start_address == HuaweiSUN2000BatteryProductModelAddress::EnergyStorageProductModel) {
        switch (ctx->c16.u) {
        case 0: // None
            logger.printfln_meter("Huawei SUN2000 inverter has no battery connected");
            break;

        case 1: // LG RESU
            logger.printfln_meter("Huawei SUN2000 inverter with LG RESU battery detected");
            set_table(&huawei_sun2000_battery_lg_resu_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        case 2: // Huawei LUNA2000
            logger.printfln_meter("Huawei SUN2000 inverter with Huawei LUNA2000 battery detected");
            set_table(&huawei_sun2000_battery_huawei_luna2000_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        default:
            logger.printfln_meter("Huawei SUN2000 inverter has unknown battery model: %u", ctx->c16.u);
            break;
        }
    }

    return false;
}

bool MeterModbusTCP::parse_huawei_sun2000_pv_string_count(ParseContext *ctx)
{
    if (ctx->start_address == HuaweiSUN2000PVStringCountAddress::NumberOfPVStrings) {
        switch (ctx->c16.u) {
        case 0:
            set_table(&huawei_sun2000_pv_no_strings_table);
            break;

        case 1:
            set_table(&huawei_sun2000_pv_1_string_table);
            break;

        case 2:
            set_table(&huawei_sun2000_pv_2_strings_table);
            break;

        case 3:
            set_table(&huawei_sun2000_pv_3_strings_table);
            break;

        case 4:
            set_table(&huawei_sun2000_pv_4_strings_table);
            break;

        case 5:
            set_table(&huawei_sun2000_pv_5_strings_table);
            break;

        case 6:
            set_table(&huawei_sun2000_pv_6_strings_table);
            break;

        case 7:
            set_table(&huawei_sun2000_pv_7_strings_table);
            break;

        case 8:
            set_table(&huawei_sun2000_pv_8_strings_table);
            break;

        case 9:
        default:
            set_table(&huawei_sun2000_pv_9_strings_table);
            break;
        }

        logger.printfln_meter("Huawei SUN2000 inverter has %u PV string%s", ctx->c16.u, ctx->c16.u != 1 ? "s" : "");
        meters.declare_value_ids(slot, table->ids, table->ids_length);
    }

    return false;
}

bool MeterModbusTCP::parse_huawei_sun2000_smart_dongle_battery_product_model(ParseContext *ctx)
{
    if (ctx->start_address == HuaweiSUN2000SmartDongleBatteryProductModelAddress::EnergyStorageProductModel) {
        switch (ctx->c16.u) {
        case 0: // None
            logger.printfln_meter("Huawei SUN2000 inverter has no battery connected");
            break;

        case 1: // LG RESU
            logger.printfln_meter("Huawei SUN2000 inverter with LG RESU battery detected");
            set_table(&huawei_sun2000_smart_dongle_battery_lg_resu_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        case 2: // Huawei LUNA2000
            logger.printfln_meter("Huawei SUN2000 inverter with Huawei LUNA2000 battery detected");
            set_table(&huawei_sun2000_smart_dongle_battery_huawei_luna2000_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
            break;

        default:
            logger.printfln_meter("Huawei SUN2000 inverter has unknown battery model: %u", ctx->c16.u);
            break;
        }
    }

    return false;
}

bool MeterModbusTCP::parse_fronius_verto_plus_battery_type(ParseContext *ctx)
{
    if (ctx->start_address == FroniusVertoPlusBatteryTypeAddress::DeviceModel) {
        if (ctx->c16.u == ((static_cast<uint16_t>('V') << 8) | static_cast<uint16_t>('e'))) {
            return true;
        }

        logger.printfln_meter("Could not detect Fronius Verto [Plus] inverter: %u", ctx->c16.u);
        return false;
    }

    if (ctx->start_address == FroniusVertoPlusBatteryTypeAddress::IntegerModelIDOrFloatVArMaxPct) {
        fronius_verto_plus.integer_model_id_or_float_varmaxpct = ctx->c16.u;
        return true;
    }

    if (ctx->start_address == FroniusVertoPlusBatteryTypeAddress::IntegerModelLengthOrFloatVArAvalPct) {
        fronius_verto_plus.integer_model_length_or_float_varavalpct = ctx->c16.u;
        return true;
    }

    if (ctx->start_address == FroniusVertoPlusBatteryTypeAddress::IntegerInput1IDOrFloatModelID) {
        fronius_verto_plus.integer_input1_id_or_float_model_id = ctx->c16.u;
        return true;
    }

    if (ctx->start_address == FroniusVertoPlusBatteryTypeAddress::IntegerInput1IDStringOrFloatModelLength) {
        fronius_verto_plus.integer_input1_id_string_or_float_model_length = ctx->c16.u;

        if (fronius_verto_plus.integer_model_id_or_float_varmaxpct == 160
         && fronius_verto_plus.integer_model_length_or_float_varavalpct == 108
         && fronius_verto_plus.integer_input1_id_or_float_model_id == 1
         && fronius_verto_plus.integer_input1_id_string_or_float_model_length == ((static_cast<uint16_t>('M') << 8) | static_cast<uint16_t>('P'))) {
            logger.printfln_meter("Fronius Verto Plus inverter in SunSpec int+sf mode detected");
            fronius_verto_plus.integer_start_address_shift = 0;
            set_table(&fronius_verto_plus_battery_integer_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
        }
        else if (fronius_verto_plus.integer_model_id_or_float_varmaxpct == 160
              && fronius_verto_plus.integer_model_length_or_float_varavalpct == 68
              && fronius_verto_plus.integer_input1_id_or_float_model_id == 1
              && fronius_verto_plus.integer_input1_id_string_or_float_model_length == ((static_cast<uint16_t>('M') << 8) | static_cast<uint16_t>('P'))) {
            logger.printfln_meter("Fronius Verto inverter without battery in SunSpec int+sf mode detected");
        }
        else if (fronius_verto_plus.integer_input1_id_or_float_model_id == 160
              && fronius_verto_plus.integer_input1_id_string_or_float_model_length == 108) {
            logger.printfln_meter("Fronius Verto Plus inverter in SunSpec float mode detected");
            fronius_verto_plus.integer_start_address_shift = 10;
            set_table(&fronius_verto_plus_battery_float_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
        }
        else if (fronius_verto_plus.integer_input1_id_or_float_model_id == 160
              && fronius_verto_plus.integer_input1_id_string_or_float_model_length == 68) {
            logger.printfln_meter("Fronius Verto inverter without battery in SunSpec float mode detected");
        }
        else {
            logger.printfln_meter("Could not detect Fronius Verto [Plus] inverter: %u, %u, %u, %u",
                                  fronius_verto_plus.integer_model_id_or_float_varmaxpct,
                                  fronius_verto_plus.integer_model_length_or_float_varavalpct,
                                  fronius_verto_plus.integer_input1_id_or_float_model_id,
                                  fronius_verto_plus.integer_input1_id_string_or_float_model_length);
        }
    }

    return false;
}

bool MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_version_detect(ParseContext *ctx)
{
    for (size_t i = 0; i < ARRAY_SIZE(fox_ess_h3_pro_version_tables); ++i) {
        const FoxESSH3ProVersionTables *version_tables = &fox_ess_h3_pro_version_tables[i];

        if (table != version_tables->detect) {
            continue;
        }

        // all version detect tables are generated from the same template, the manager version address is the same for all of them
        if (ctx->start_address == FoxESSH3ProHybridInverterVersionDetectAddress::ManagerVersion) {
            logger.printfln_meter("Fox ESS H3 Pro hybrid inverter with manager version %X.%02X detected", ctx->c16.u >> 8, ctx->c16.u & 0xFF);

            if (ctx->c16.u <= 0x0122) {
                set_table(version_tables->v1);
            }
            else {
                set_table(version_tables->v2);
            }

            meters.declare_value_ids(slot, table->ids, table->ids_length);
        }

        break;
    }

    return false;
}

bool MeterModbusTCP::parse_phoenix_contact_empro_detect(ParseContext *ctx)
{
    if (ctx->start_address == PhoenixContactEMproDetectAddress::DayOrYear) {
        if (ctx->c16.u >= 1 && ctx->c16.u <= 31) {
            logger.printfln_meter("Phoenix Contact EMpro meter with register table 1.6.0 detected");
            set_table(&phoenix_contact_empro_v160_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
        }
        else if (ctx->c16.u >= 2000 && ctx->c16.u <= 2099) {
            logger.printfln_meter("Phoenix Contact EMpro meter with register table 2.0.1 detected");
            set_table(&phoenix_contact_empro_v201_table);
            meters.declare_value_ids(slot, table->ids, table->ids_length);
        }
        else {
            logger.printfln_meter("Phoenix Contact EMpro meter day/year register has unexpected value: %u", ctx->c16.u);
        }
    }

    return false;
}

bool MeterModbusTCP::parse_sungrow_hybrid_inverter_grid(ParseContext *ctx)
{
    if (ctx->start_address == SungrowHybridInverterGridAddress::GridFrequency) {
        if (ctx->value > 100) {
            // according to the spec the grid frequency is given
            // as 0.1 Hz, but some sungrow inverters report it as 0.01 Hz
            ctx->value /= 10;
        }
    }

    return true;
}

bool MeterModbusTCP::parse_sungrow_string_inverter_grid(ParseContext *ctx)
{
    if (ctx->start_address == SungrowStringInverterGridAddress::GridFrequency) {
        if (ctx->value > 100) {
            // according to the spec the grid frequency is given
            // as 0.1 Hz, but some sungrow inverters report it as 0.01 Hz
            ctx->value /= 10;
        }
    }

    return true;
}

bool MeterModbusTCP::parse_sungrow_hybrid_inverter_battery(ParseContext *ctx)
{
    // older sungrow inverter firmwares report the battery current and battery power as unsigned
    // values, along with two status flags that indicate charging/discharging mode. newer sungrow
    // inverter firmwares report the battery current as signed value (negative while charging),
    // but the battery power is still reported as an unsigned value. the two status flags are still
    // reported in general but sometimes the status register is all zero. in case the status flags
    // are available use them to derive the charging/discharging mode. in case the status flags are
    // not available derive the charging/discharging mode from the sign of the battery current
    //
    // https://github.com/evcc-io/evcc/issues/18270
    // https://github.com/evcc-io/evcc/pull/18473
    // https://github.com/mkaiser/Sungrow-SHx-Inverter-Modbus-Home-Assistant/blob/a3b82db9a3b33bdda5c35108578d4c7685f82f7d/modbus_sungrow.yaml#L1281
    if (ctx->start_address == SungrowHybridInverterBatteryAddress::RunningState) {
        sungrow_hybrid_inverter.running_state = ctx->c16.u;
    }
    else if (ctx->start_address == SungrowHybridInverterBatteryAddress::BatteryCurrent) {
        // raw battery current might be negative while charging
        sungrow_hybrid_inverter.battery_current = static_cast<int16_t>(ctx->c16.u);

        if ((sungrow_hybrid_inverter.running_state & (1 << 1)) != 0) {
            // charging flag is set, force positive battery current
            ctx->value = fabs(ctx->value);
        }
        else if ((sungrow_hybrid_inverter.running_state & (1 << 2)) != 0) {
            // discharging flag is set, force negative battery current
            ctx->value = zero_safe_negation(fabs(ctx->value));
        }
        else {
            // neither charging nor discharging flag is set, assume raw battery current is negative
            // while charging. invert it to get positive battery current for charging and negative
            // battery current for discharging
            ctx->value = zero_safe_negation(ctx->value);
        }
    }
    else if (ctx->start_address == SungrowHybridInverterBatteryAddress::BatteryPower) {
        if ((sungrow_hybrid_inverter.running_state & (1 << 1)) != 0) {
            // charging flag is set, force positive battery power
            ctx->value = fabs(ctx->value);
        }
        else if ((sungrow_hybrid_inverter.running_state & (1 << 2)) != 0) {
            // discharging flag is set, force negative battery power
            ctx->value = zero_safe_negation(fabs(ctx->value));
        }
        else {
            // neither charging nor discharging flag is set, assume raw battery current is negative while charging
            if (sungrow_hybrid_inverter.battery_current < 0) {
                // raw battery current is negative (charging), force positive battery power
                ctx->value = fabs(ctx->value);
            }
            else {
                // raw battery current is positive (discharging), force negative battery power
                ctx->value = zero_safe_negation(fabs(ctx->value));
            }
        }
    }

    return true;
}

bool MeterModbusTCP::parse_victron_energy_gx_load(ParseContext *ctx)
{
    if (ctx->start_address == VictronEnergyGXLoadAddress::ACConsumptionL1) {
        victron_energy_gx.ac_consumption_l1 = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXLoadAddress::ACConsumptionL2) {
        victron_energy_gx.ac_consumption_l2 = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXLoadAddress::ACConsumptionL3) {
        victron_energy_gx.ac_consumption_l3 = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXLoadAddress::ACConsumptionL1PlusL2PlusL3_Virtual
          || ctx->start_address == VictronEnergyGXLoadAddress::ACConsumptionL1PlusL2PlusL3Signed_Virtual) {
        ctx->value = victron_energy_gx.ac_consumption_l1
                   + victron_energy_gx.ac_consumption_l2
                   + victron_energy_gx.ac_consumption_l3;
    }

    return true;
}

bool MeterModbusTCP::parse_victron_energy_gx_pv(ParseContext *ctx)
{
    if (ctx->start_address == VictronEnergyGXPVAddress::ACCoupledPVPowerOnOutputL1) {
        victron_energy_gx.ac_coupled_pv_power_on_output_l1 = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXPVAddress::ACCoupledPVPowerOnOutputL2) {
        victron_energy_gx.ac_coupled_pv_power_on_output_l2 = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXPVAddress::ACCoupledPVPowerOnOutputL3) {
        victron_energy_gx.ac_coupled_pv_power_on_output_l3 = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXPVAddress::ACCoupledPVPowerOnInputL1) {
        victron_energy_gx.ac_coupled_pv_power_on_input_l1 = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXPVAddress::ACCoupledPVPowerOnInputL2) {
        victron_energy_gx.ac_coupled_pv_power_on_input_l2 = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXPVAddress::ACCoupledPVPowerOnInputL3) {
        victron_energy_gx.ac_coupled_pv_power_on_input_l3 = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXPVAddress::ACCoupledPVPowerOnGeneratorL1) {
        victron_energy_gx.ac_coupled_pv_power_on_generator_l1 = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXPVAddress::ACCoupledPVPowerOnGeneratorL2) {
        victron_energy_gx.ac_coupled_pv_power_on_generator_l2 = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXPVAddress::ACCoupledPVPowerOnGeneratorL3) {
        victron_energy_gx.ac_coupled_pv_power_on_generator_l3 = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXPVAddress::DCCoupledPVPower) {
        victron_energy_gx.dc_coupled_pv_power = ctx->value;
    }
    else if (ctx->start_address == VictronEnergyGXPVAddress::TotalPVPower_Virtual) {
        ctx->value = victron_energy_gx.ac_coupled_pv_power_on_output_l1
                   + victron_energy_gx.ac_coupled_pv_power_on_output_l2
                   + victron_energy_gx.ac_coupled_pv_power_on_output_l3
                   + victron_energy_gx.ac_coupled_pv_power_on_input_l1
                   + victron_energy_gx.ac_coupled_pv_power_on_input_l2
                   + victron_energy_gx.ac_coupled_pv_power_on_input_l3
                   + victron_energy_gx.ac_coupled_pv_power_on_generator_l1
                   + victron_energy_gx.ac_coupled_pv_power_on_generator_l2
                   + victron_energy_gx.ac_coupled_pv_power_on_generator_l3
                   + victron_energy_gx.dc_coupled_pv_power;
    }

    return true;
}

bool MeterModbusTCP::parse_goodwe_inverter_battery_1_plus_2(ParseContext *ctx)
{
    if (ctx->start_address == GoodweInverterBattery1Plus2Address::Battery1Voltage) {
        goodwe_inverter.battery_1_voltage = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::Battery1Current) {
        goodwe_inverter.battery_1_current = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::Battery1Power) {
        goodwe_inverter.battery_1_power = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::BMS1PackTemperature) {
        goodwe_inverter.bms_1_pack_temperature = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::Battery1Capacity) {
        goodwe_inverter.battery_1_capacity = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::Battery2Voltage) {
        goodwe_inverter.battery_2_voltage = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::Battery2Current) {
        goodwe_inverter.battery_2_current = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::Battery2Power) {
        goodwe_inverter.battery_2_power = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::BMS2PackTemperature) {
        goodwe_inverter.bms_2_pack_temperature = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::Battery2Capacity) {
        goodwe_inverter.battery_2_capacity = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::BatteryVoltageAvg_Virtual) {
        ctx->value = (goodwe_inverter.battery_1_voltage
                   +  goodwe_inverter.battery_2_voltage) / 2.0f;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::BatteryCurrentSum_Virtual) {
        ctx->value = goodwe_inverter.battery_1_current
                   + goodwe_inverter.battery_2_current;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::BatteryPowerSum_Virtual) {
        ctx->value = goodwe_inverter.battery_1_power
                   + goodwe_inverter.battery_2_power;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::BMSPackTemperatureAvg_Virtual) {
        ctx->value = (goodwe_inverter.bms_1_pack_temperature
                   +  goodwe_inverter.bms_2_pack_temperature) / 2.0f;
    }
    else if (ctx->start_address == GoodweInverterBattery1Plus2Address::BatteryCapacityAvg_Virtual) {
        ctx->value = (goodwe_inverter.battery_1_capacity
                   +  goodwe_inverter.battery_2_capacity) / 2.0f;
    }

    return true;
}

bool MeterModbusTCP::parse_goodwe_inverter_pv(ParseContext *ctx)
{
    if (ctx->start_address == GoodweInverterPVAddress::PVMode) {
        goodwe_inverter.pv_mode = ctx->c32.u;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::PV1Voltage) {
        if (((goodwe_inverter.pv_mode >> 0) & 0xFF) == 0) {
            ctx->value = 0.0f; // ignore non-null values for disconnected PV inputs
        }

        goodwe_inverter.pv1_voltage = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::PV1Current) {
        if (((goodwe_inverter.pv_mode >> 0) & 0xFF) == 0) {
            ctx->value = 0.0f; // ignore non-null values for disconnected PV inputs
        }

        goodwe_inverter.pv1_current = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::PV1Power) {
        if (((goodwe_inverter.pv_mode >> 0) & 0xFF) == 0) {
            ctx->value = 0.0f; // ignore non-null values for disconnected PV inputs
        }

        goodwe_inverter.pv1_power = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::PV2Voltage) {
        if (((goodwe_inverter.pv_mode >> 8) & 0xFF) == 0) {
            ctx->value = 0.0f; // ignore non-null values for disconnected PV inputs
        }

        goodwe_inverter.pv2_voltage = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::PV2Current) {
        if (((goodwe_inverter.pv_mode >> 8) & 0xFF) == 0) {
            ctx->value = 0.0f; // ignore non-null values for disconnected PV inputs
        }

        goodwe_inverter.pv2_current = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::PV2Power) {
        if (((goodwe_inverter.pv_mode >> 8) & 0xFF) == 0) {
            ctx->value = 0.0f; // ignore non-null values for disconnected PV inputs
        }

        goodwe_inverter.pv2_power = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::PV3Voltage) {
        if (((goodwe_inverter.pv_mode >> 16) & 0xFF) == 0) {
            ctx->value = 0.0f; // ignore non-null values for disconnected PV inputs
        }

        goodwe_inverter.pv3_voltage = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::PV3Current) {
        if (((goodwe_inverter.pv_mode >> 16) & 0xFF) == 0) {
            ctx->value = 0.0f; // ignore non-null values for disconnected PV inputs
        }

        goodwe_inverter.pv3_current = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::PV3Power) {
        if (((goodwe_inverter.pv_mode >> 16) & 0xFF) == 0) {
            ctx->value = 0.0f; // ignore non-null values for disconnected PV inputs
        }

        goodwe_inverter.pv3_power = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::PV4Voltage) {
        if (((goodwe_inverter.pv_mode >> 24) & 0xFF) == 0) {
            ctx->value = 0.0f; // ignore non-null values for disconnected PV inputs
        }

        goodwe_inverter.pv4_voltage = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::PV4Current) {
        if (((goodwe_inverter.pv_mode >> 24) & 0xFF) == 0) {
            ctx->value = 0.0f; // ignore non-null values for disconnected PV inputs
        }

        goodwe_inverter.pv4_current = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::PV4Power) {
        if (((goodwe_inverter.pv_mode >> 24) & 0xFF) == 0) {
            ctx->value = 0.0f; // ignore non-null values for disconnected PV inputs
        }

        goodwe_inverter.pv4_power = ctx->value;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::AveragePVVoltage_Virtual) {
        float voltage_sum = 0.0f;
        float voltage_count = 0.0f;

        if (!is_exactly_zero(goodwe_inverter.pv1_voltage)) {
            voltage_sum += goodwe_inverter.pv1_voltage;
            ++voltage_count;
        }

        if (!is_exactly_zero(goodwe_inverter.pv2_voltage)) {
            voltage_sum += goodwe_inverter.pv2_voltage;
            ++voltage_count;
        }

        if (!is_exactly_zero(goodwe_inverter.pv3_voltage)) {
            voltage_sum += goodwe_inverter.pv3_voltage;
            ++voltage_count;
        }

        if (!is_exactly_zero(goodwe_inverter.pv4_voltage)) {
            voltage_sum += goodwe_inverter.pv4_voltage;
            ++voltage_count;
        }

        ctx->value = voltage_count > 0.0f ? voltage_sum / voltage_count : 0.0f;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::TotalPVCurrent_Virtual) {
        ctx->value = goodwe_inverter.pv1_current
                   + goodwe_inverter.pv2_current
                   + goodwe_inverter.pv3_current
                   + goodwe_inverter.pv4_current;
    }
    else if (ctx->start_address == GoodweInverterPVAddress::TotalPVPower_Virtual) {
        ctx->value = goodwe_inverter.pv1_power
                   + goodwe_inverter.pv2_power
                   + goodwe_inverter.pv3_power
                   + goodwe_inverter.pv4_power;
    }

    return true;
}

bool MeterModbusTCP::parse_fronius_gen24_plus_battery(ParseContext *ctx)
{
    size_t integer_start_address = ctx->start_address - fronius_gen24_plus.integer_start_address_shift;

    if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::DCA_SF) {
        fronius_gen24_plus.dca_sf = static_cast<int16_t>(ctx->c16.u); // SunSpec: sunssf
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::DCV_SF) {
        fronius_gen24_plus.dcv_sf = static_cast<int16_t>(ctx->c16.u); // SunSpec: sunssf
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::DCW_SF) {
        fronius_gen24_plus.dcw_sf = static_cast<int16_t>(ctx->c16.u); // SunSpec: sunssf
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::DCWH_SF) {
        fronius_gen24_plus.dcwh_sf = static_cast<int16_t>(ctx->c16.u); // SunSpec: sunssf
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::ChargeDCA) {
        fronius_gen24_plus.charge_dca = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::ChargeDCV) {
        fronius_gen24_plus.charge_dcv = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::ChargeDCW) {
        fronius_gen24_plus.charge_dcw = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::ChargeDCWH) {
        // Is 0 in firmware versions <= 1.30 while discharging. As this is an acc32 map 0 to NaN. This will make the
        // meters framework ignore this value during discharging and keep the pervious value
        fronius_gen24_plus.charge_dcwh = ctx->c32.u == 0 ? NAN : ctx->value; // SunSpec: acc32
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::DischargeDCA) {
        fronius_gen24_plus.discharge_dca = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::DischargeDCV) {
        fronius_gen24_plus.discharge_dcv = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::DischargeDCW) {
        fronius_gen24_plus.discharge_dcw = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::DischargeDCWH) {
        // Is 0 in firmware versions <= 1.30 while charging. As this is an acc32 map 0 to NaN. This will make the
        // meters framework ignore this value during charging and keep the pervious value
        fronius_gen24_plus.discharge_dcwh = ctx->c32.u == 0 ? NAN : ctx->value; // SunSpec: acc32
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::ChaState) {
        fronius_gen24_plus.chastate = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusGEN24PlusBatteryIntegerAddress::ChaState_SF) {
        fronius_gen24_plus.chastate_sf = static_cast<int16_t>(ctx->c16.u); // SunSpec: sunssf
    }
    else if (ctx->start_address == FroniusGEN24PlusBatteryIntegerAddress::BatteryCurrent_Virtual
          || ctx->start_address == FroniusGEN24PlusBatteryFloatAddress::BatteryCurrent_Virtual) {
        float dca_scale_factor = get_sun_spec_scale_factor(fronius_gen24_plus.dca_sf);
        float charge_dca       = fronius_gen24_plus.charge_dca    * dca_scale_factor;
        float discharge_dca    = fronius_gen24_plus.discharge_dca * dca_scale_factor;

        ctx->value = charge_dca - discharge_dca; // One of the two value is always 0A
    }
    else if (ctx->start_address == FroniusGEN24PlusBatteryIntegerAddress::BatteryVoltage_Virtual
          || ctx->start_address == FroniusGEN24PlusBatteryFloatAddress::BatteryVoltage_Virtual) {
        float dcv_scale_factor = get_sun_spec_scale_factor(fronius_gen24_plus.dcv_sf);
        float charge_dcv       = fronius_gen24_plus.charge_dcv    * dcv_scale_factor;
        float discharge_dcv    = fronius_gen24_plus.discharge_dcv * dcv_scale_factor;

        ctx->value = std::max(charge_dcv, discharge_dcv); // In firmware versions <= 1.30 one of the two values is always 0V. In firmware versions >= 1.31 they are the same
    }
    else if (ctx->start_address == FroniusGEN24PlusBatteryIntegerAddress::BatteryPower_Virtual
          || ctx->start_address == FroniusGEN24PlusBatteryFloatAddress::BatteryPower_Virtual) {
        float dcw_scale_factor = get_sun_spec_scale_factor(fronius_gen24_plus.dcw_sf);
        float charge_dcw       = fronius_gen24_plus.charge_dcw    * dcw_scale_factor;
        float discharge_dcw    = fronius_gen24_plus.discharge_dcw * dcw_scale_factor;

        ctx->value = charge_dcw - discharge_dcw; // One of the two value is always 0W
    }
    else if (ctx->start_address == FroniusGEN24PlusBatteryIntegerAddress::BatteryStateOfCharge_Virtual
          || ctx->start_address == FroniusGEN24PlusBatteryFloatAddress::BatteryStateOfCharge_Virtual) {
        ctx->value = fronius_gen24_plus.chastate * get_sun_spec_scale_factor(fronius_gen24_plus.chastate_sf);
    }
    else if (ctx->start_address == FroniusGEN24PlusBatteryIntegerAddress::BatteryChargeEnergy_Virtual
          || ctx->start_address == FroniusGEN24PlusBatteryFloatAddress::BatteryChargeEnergy_Virtual) {
        ctx->value = fronius_gen24_plus.charge_dcwh * get_sun_spec_scale_factor(fronius_gen24_plus.dcwh_sf);
    }
    else if (ctx->start_address == FroniusGEN24PlusBatteryIntegerAddress::BatteryDischargeEnergy_Virtual
          || ctx->start_address == FroniusGEN24PlusBatteryFloatAddress::BatteryDischargeEnergy_Virtual) {
        ctx->value = fronius_gen24_plus.discharge_dcwh * get_sun_spec_scale_factor(fronius_gen24_plus.dcwh_sf);
    }

    return true;
}

bool MeterModbusTCP::parse_solaredge_hybrid_inverter_battery_1_plus_2(ParseContext *ctx)
{
    if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1RatedEnergy) {
        solaredge_hybrid_inverter.battery_1_rated_energy = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1AverageTemperature) {
        solaredge_hybrid_inverter.battery_1_temperature = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1InstantaneousVoltage) {
        solaredge_hybrid_inverter.battery_1_voltage = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1InstantaneousCurrent) {
        solaredge_hybrid_inverter.battery_1_current = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1InstantaneousPower) {
        solaredge_hybrid_inverter.battery_1_power = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1LifetimeExportEnergyCounter) {
        solaredge_hybrid_inverter.battery_1_export_energy = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1LifetimeImportEnergyCounter) {
        solaredge_hybrid_inverter.battery_1_import_energy = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1StateOfEnergy) {
        solaredge_hybrid_inverter.battery_1_state_of_charge = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1Status) {
        solaredge_hybrid_inverter.battery_1_status = ctx->c32.u;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery2RatedEnergy) {
        solaredge_hybrid_inverter.battery_2_rated_energy = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery2AverageTemperature) {
        solaredge_hybrid_inverter.battery_2_temperature = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery2InstantaneousVoltage) {
        solaredge_hybrid_inverter.battery_2_voltage = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery2InstantaneousCurrent) {
        solaredge_hybrid_inverter.battery_2_current = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery2InstantaneousPower) {
        solaredge_hybrid_inverter.battery_2_power = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery2LifetimeExportEnergyCounter) {
        solaredge_hybrid_inverter.battery_2_export_energy = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery2LifetimeImportEnergyCounter) {
        solaredge_hybrid_inverter.battery_2_import_energy = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery2StateOfEnergy) {
        solaredge_hybrid_inverter.battery_2_state_of_charge = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery2Status) {
        solaredge_hybrid_inverter.battery_2_status = ctx->c32.u;
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1Plus2RatedEnergy_Virtual) {
        ctx->value = nan_safe_sum(solaredge_hybrid_inverter.battery_1_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_1_rated_energy,
                                  solaredge_hybrid_inverter.battery_2_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_2_rated_energy);
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1Plus2AverageTemperature_Virtual) {
        ctx->value = nan_safe_avg(solaredge_hybrid_inverter.battery_1_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_1_temperature,
                                  solaredge_hybrid_inverter.battery_2_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_2_temperature);
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1Plus2InstantaneousVoltage_Virtual) {
        ctx->value = nan_safe_avg(solaredge_hybrid_inverter.battery_1_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_1_voltage,
                                  solaredge_hybrid_inverter.battery_2_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_2_voltage);
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1Plus2InstantaneousCurrent_Virtual) {
        ctx->value = nan_safe_sum(solaredge_hybrid_inverter.battery_1_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_1_current,
                                  solaredge_hybrid_inverter.battery_2_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_2_current);
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1Plus2InstantaneousPower_Virtual) {
        ctx->value = nan_safe_sum(solaredge_hybrid_inverter.battery_1_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_1_power,
                                  solaredge_hybrid_inverter.battery_2_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_2_power);
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1Plus2LifetimeExportEnergyCounter_Virtual) {
        ctx->value = nan_safe_sum(solaredge_hybrid_inverter.battery_1_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_1_export_energy,
                                  solaredge_hybrid_inverter.battery_2_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_2_export_energy);
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1Plus2LifetimeImportEnergyCounter_Virtual) {
        ctx->value = nan_safe_sum(solaredge_hybrid_inverter.battery_1_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_1_import_energy,
                                  solaredge_hybrid_inverter.battery_2_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_2_import_energy);
    }
    else if (ctx->start_address == SolaredgeHybridInverterBattery1Plus2Address::Battery1Plus2StateOfEnergy_Virtual) {
        ctx->value = nan_safe_avg(solaredge_hybrid_inverter.battery_1_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_1_state_of_charge,
                                  solaredge_hybrid_inverter.battery_2_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_2_state_of_charge);
    }

    return true;
}

bool MeterModbusTCP::parse_solaredge_hybrid_inverter_pv(ParseContext *ctx)
{
    if (ctx->start_address == SolaredgeHybridInverterPVAddress::Battery1InstantaneousPower) {
        solaredge_hybrid_inverter.battery_1_power = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterPVAddress::Battery1Status) {
        solaredge_hybrid_inverter.battery_1_status = ctx->c32.u;
    }
    else if (ctx->start_address == SolaredgeHybridInverterPVAddress::Battery2InstantaneousPower) {
        solaredge_hybrid_inverter.battery_2_power = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterPVAddress::Battery2Status) {
        solaredge_hybrid_inverter.battery_2_status = ctx->c32.u;
    }
    else if (ctx->start_address == SolaredgeHybridInverterPVAddress::DCPower) {
        solaredge_hybrid_inverter.dc_power = ctx->value;
    }
    else if (ctx->start_address == SolaredgeHybridInverterPVAddress::DCPower_SF) {
        solaredge_hybrid_inverter.dc_power_sf = static_cast<int16_t>(ctx->c16.u); // SunSpec: sunssf
    }
    else if (ctx->start_address == SolaredgeHybridInverterPVAddress::PVPower_Virtual) {
        float battery_power = nan_safe_sum(solaredge_hybrid_inverter.battery_1_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_1_power,
                                           solaredge_hybrid_inverter.battery_2_status == 0 /* off */ ? NAN : solaredge_hybrid_inverter.battery_2_power);

        if (isnan(battery_power)) {
            battery_power = 0.0f;
        }

        float dc_power_scale_factor = get_sun_spec_scale_factor(solaredge_hybrid_inverter.dc_power_sf);
        float dc_power = solaredge_hybrid_inverter.dc_power * dc_power_scale_factor;

        if (!is_exactly_zero(dc_power)) {
            // Don't convert 0.0f into -0.0f
            dc_power *= -1.0f;
        }

        // inverter import (+), battery charge (+):    P_PV = P_bat - P_inv
        // inverter import (+), battery discharge (-): P_PV = 0 [should be impossible]
        // inverter export (-), battery charge (+):    P_PV = abs(P_inv) + P_bat
        // inverter export (-), battery discharge (-): P_PV = abs(P_inv) - abs(P_bat)
        //
        // this formula covers all cases:              P_PV = max(P_bat - P_inv, 0)
        //
        // the maximum with 0 is there to avoid negative PV power in case of
        // inaccurate measurements or the import/discharge actually happending

        ctx->value = std::max(battery_power - dc_power, 0.0f);
    }

    return true;
}

bool MeterModbusTCP::parse_fox_ess_h3_smart_hybrid_inverter_battery_1(ParseContext *ctx)
{
    if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Address::BMS1ConnectionStatus) {
        fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status = ctx->c16.u;
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Address::BMS1Voltage) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Address::BMS1Current) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Address::BMS1Temperature) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Address::BMS1SoC) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Address::BMS1DesignEnergy) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Address::BMS2ConnectionStatus) {
        fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status = ctx->c16.u;
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Address::TotalDischargeEnergy) {
        // this is the combined discharge energy of both batteries, only show if battery 2 is offline
        if (fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status != 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Address::TotalChargeEnergy) {
        // this is the combined charge energy of both batteries, only show if battery 2 is offline
        if (fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status != 0) {
            ctx->value = NAN;
        }
    }

    return true;
}

bool MeterModbusTCP::parse_fox_ess_h3_smart_hybrid_inverter_battery_2(ParseContext *ctx)
{
    if (ctx->start_address == FoxESSH3SmartHybridInverterBattery2Address::BMS2ConnectionStatus) {
        fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status = ctx->c16.u;
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery2Address::BMS2Voltage) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery2Address::BMS2Current) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery2Address::BMS2Temperature) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery2Address::BMS2SoC) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery2Address::BMS2DesignEnergy) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery2Address::BMS1ConnectionStatus) {
        fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status = ctx->c16.u;
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery2Address::TotalDischargeEnergy) {
        // this is the combined discharge energy of both batteries, only show if battery 1 is offline
        if (fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status != 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery2Address::TotalChargeEnergy) {
        // this is the combined charge energy of both batteries, only show if battery 1 is offline
        if (fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status != 0) {
            ctx->value = NAN;
        }
    }

    return true;
}

bool MeterModbusTCP::parse_fox_ess_h3_smart_hybrid_inverter_battery_1_plus_2(ParseContext *ctx)
{
    if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Plus2Address::BMS1ConnectionStatus) {
        fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status = ctx->c16.u;
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Plus2Address::BMS1Voltage) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }

        fox_ess_h3_smart_hybrid_inverter.bms_1_voltage = ctx->value;
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Plus2Address::BMS1Current) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }

        fox_ess_h3_smart_hybrid_inverter.bms_1_current = ctx->value;
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Plus2Address::BMS1Temperature) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }

        fox_ess_h3_smart_hybrid_inverter.bms_1_temperature = ctx->value;
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Plus2Address::BMS1SoC) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }

        fox_ess_h3_smart_hybrid_inverter.bms_1_soc = ctx->value;
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Plus2Address::BMS1DesignEnergy) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }

        fox_ess_h3_smart_hybrid_inverter.bms_1_design_energy = ctx->value;
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Plus2Address::BMS2ConnectionStatus) {
        fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status = ctx->c16.u;
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Plus2Address::BMS2Voltage) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }

        ctx->value = nan_safe_avg(fox_ess_h3_smart_hybrid_inverter.bms_1_voltage, ctx->value);
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Plus2Address::BMS2Current) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }

        ctx->value = nan_safe_sum(fox_ess_h3_smart_hybrid_inverter.bms_1_current, ctx->value);
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Plus2Address::BMS2Temperature) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }

        ctx->value = nan_safe_avg(fox_ess_h3_smart_hybrid_inverter.bms_1_temperature, ctx->value);
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Plus2Address::BMS2SoC) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }

        ctx->value = nan_safe_avg(fox_ess_h3_smart_hybrid_inverter.bms_1_soc, ctx->value);
    }
    else if (ctx->start_address == FoxESSH3SmartHybridInverterBattery1Plus2Address::BMS2DesignEnergy) {
        if (fox_ess_h3_smart_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }

        ctx->value = nan_safe_sum(fox_ess_h3_smart_hybrid_inverter.bms_1_design_energy, ctx->value);
    }

    return true;
}

bool MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_battery_1(ParseContext *ctx)
{
    if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Address::BMS1ConnectionStatus) {
        fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status = ctx->c16.u;
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Address::BMS1Voltage) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Address::BMS1Current) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Address::BMS1Temperature) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Address::BMS1SoC) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Address::BMS1DesignEnergy) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Address::BMS2ConnectionStatus) {
        fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status = ctx->c16.u;
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Address::TotalDischargeEnergy) {
        // this is the combined discharge energy of both batteries, only show if battery 2 is offline
        if (fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status != 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Address::TotalChargeEnergy) {
        // this is the combined charge energy of both batteries, only show if battery 2 is offline
        if (fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status != 0) {
            ctx->value = NAN;
        }
    }

    return true;
}

bool MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_battery_2(ParseContext *ctx)
{
    if (ctx->start_address == FoxESSH3ProHybridInverterBattery2Address::BMS2ConnectionStatus) {
        fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status = ctx->c16.u;
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery2Address::BMS2Voltage) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery2Address::BMS2Current) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery2Address::BMS2Temperature) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery2Address::BMS2SoC) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery2Address::BMS2DesignEnergy) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery2Address::BMS1ConnectionStatus) {
        fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status = ctx->c16.u;
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery2Address::TotalDischargeEnergy) {
        // this is the combined discharge energy of both batteries, only show if battery 1 is offline
        if (fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status != 0) {
            ctx->value = NAN;
        }
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery2Address::TotalChargeEnergy) {
        // this is the combined charge energy of both batteries, only show if battery 1 is offline
        if (fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status != 0) {
            ctx->value = NAN;
        }
    }

    return true;
}

bool MeterModbusTCP::parse_fox_ess_h3_pro_hybrid_inverter_battery_1_plus_2(ParseContext *ctx)
{
    if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Plus2Address::BMS1ConnectionStatus) {
        fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status = ctx->c16.u;
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Plus2Address::BMS1Voltage) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }

        fox_ess_h3_pro_hybrid_inverter.bms_1_voltage = ctx->value;
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Plus2Address::BMS1Current) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }

        fox_ess_h3_pro_hybrid_inverter.bms_1_current = ctx->value;
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Plus2Address::BMS1Temperature) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }

        fox_ess_h3_pro_hybrid_inverter.bms_1_temperature = ctx->value;
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Plus2Address::BMS1SoC) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }

        fox_ess_h3_pro_hybrid_inverter.bms_1_soc = ctx->value;
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Plus2Address::BMS1DesignEnergy) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_1_connection_status == 0) {
            ctx->value = NAN;
        }

        fox_ess_h3_pro_hybrid_inverter.bms_1_design_energy = ctx->value;
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Plus2Address::BMS2ConnectionStatus) {
        fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status = ctx->c16.u;
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Plus2Address::BMS2Voltage) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }

        ctx->value = nan_safe_avg(fox_ess_h3_pro_hybrid_inverter.bms_1_voltage, ctx->value);
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Plus2Address::BMS2Current) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }

        ctx->value = nan_safe_sum(fox_ess_h3_pro_hybrid_inverter.bms_1_current, ctx->value);
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Plus2Address::BMS2Temperature) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }

        ctx->value = nan_safe_avg(fox_ess_h3_pro_hybrid_inverter.bms_1_temperature, ctx->value);
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Plus2Address::BMS2SoC) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }

        ctx->value = nan_safe_avg(fox_ess_h3_pro_hybrid_inverter.bms_1_soc, ctx->value);
    }
    else if (ctx->start_address == FoxESSH3ProHybridInverterBattery1Plus2Address::BMS2DesignEnergy) {
        if (fox_ess_h3_pro_hybrid_inverter.bms_2_connection_status == 0) {
            ctx->value = NAN;
        }

        ctx->value = nan_safe_sum(fox_ess_h3_pro_hybrid_inverter.bms_1_design_energy, ctx->value);
    }

    return true;
}

bool MeterModbusTCP::parse_sma_hybrid_inverter_battery(ParseContext *ctx)
{
    if (ctx->start_address == SMAHybridInverterBatteryAddress::BatChrgCurBatCha) {
        sma_hybrid_inverter.battery_charge_power = ctx->value;
    }
    else if (ctx->start_address == SMAHybridInverterBatteryAddress::BatDschCurBatDsch) {
        sma_hybrid_inverter.battery_discharge_power = ctx->value;
    }
    else if (ctx->start_address == SMAHybridInverterBatteryAddress::BatteryPower_Virtual) {
        ctx->value = sma_hybrid_inverter.battery_charge_power - sma_hybrid_inverter.battery_discharge_power;
    }

    return true;
}

bool MeterModbusTCP::parse_varta_flex_grid(ParseContext *ctx)
{
    if (ctx->start_address == VARTAFlexGridAddress::GridPower) {
        varta_flex.grid_power = ctx->value;
    }
    else if (ctx->start_address == VARTAFlexGridAddress::GridPowerSF) {
        varta_flex.grid_power_sf = static_cast<int16_t>(ctx->c16.u);
    }
    else if (ctx->start_address == VARTAFlexGridAddress::GridPowerScaled_Virtual) {
        ctx->value = varta_flex.grid_power * get_sun_spec_scale_factor(varta_flex.grid_power_sf);
    }

    return true;
}

bool MeterModbusTCP::parse_varta_flex_battery(ParseContext *ctx)
{
    if (ctx->start_address == VARTAFlexBatteryAddress::ActivePower) {
        varta_flex.battery_active_power = ctx->value;
    }
    else if (ctx->start_address == VARTAFlexBatteryAddress::ApparentPower) {
        varta_flex.battery_apparent_power = ctx->value;
    }
    else if (ctx->start_address == VARTAFlexBatteryAddress::TotalChargeEnergy) {
        varta_flex.battery_total_charge_energy = ctx->value;
    }
    else if (ctx->start_address == VARTAFlexBatteryAddress::InstalledCapacity) {
        varta_flex.battery_installed_capacity = ctx->value;
    }
    else if (ctx->start_address == VARTAFlexBatteryAddress::ActivePowerSF) {
        varta_flex.battery_active_power_sf = static_cast<int16_t>(ctx->c16.u);
    }
    else if (ctx->start_address == VARTAFlexBatteryAddress::ApparentPowerSF) {
        varta_flex.battery_apparent_power_sf = static_cast<int16_t>(ctx->c16.u);
    }
    else if (ctx->start_address == VARTAFlexBatteryAddress::TotalChargeEnergySF) {
        varta_flex.battery_total_charge_energy_sf = static_cast<int16_t>(ctx->c16.u);
    }
    else if (ctx->start_address == VARTAFlexBatteryAddress::InstalledCapacitySF) {
        varta_flex.battery_installed_capacity_sf = static_cast<int16_t>(ctx->c16.u);
    }
    else if (ctx->start_address == VARTAFlexBatteryAddress::ActivePowerScaled_Virtual) {
        ctx->value = varta_flex.battery_active_power * get_sun_spec_scale_factor(varta_flex.battery_active_power_sf);
    }
    else if (ctx->start_address == VARTAFlexBatteryAddress::ApparentPowerScaled_Virtual) {
        ctx->value = varta_flex.battery_apparent_power * get_sun_spec_scale_factor(varta_flex.battery_apparent_power_sf);
    }
    else if (ctx->start_address == VARTAFlexBatteryAddress::TotalChargeEnergyScaled_Virtual) {
        ctx->value = varta_flex.battery_total_charge_energy * get_sun_spec_scale_factor(varta_flex.battery_total_charge_energy_sf);
    }
    else if (ctx->start_address == VARTAFlexBatteryAddress::InstalledCapacityScaled_Virtual) {
        ctx->value = varta_flex.battery_installed_capacity * get_sun_spec_scale_factor(varta_flex.battery_installed_capacity_sf);
    }

    return true;
}

bool MeterModbusTCP::parse_solis_hybrid_inverter_battery(ParseContext *ctx)
{
    if (ctx->start_address == SolisHybridInverterBatteryAddress::BatteryCurrent) {
        solis_hybrid_inverter.battery_current = ctx->value;
    }
    else if (ctx->start_address == SolisHybridInverterBatteryAddress::BatteryCurrentDirection) {
        solis_hybrid_inverter.battery_current_direction = ctx->c16.u;
    }
    else if (ctx->start_address == SolisHybridInverterBatteryAddress::BatteryCurrentSigned_Virtual) {
        ctx->value = solis_hybrid_inverter.battery_current;

        if (solis_hybrid_inverter.battery_current_direction != 0) { // 0 = charge, 1 = discharge
            ctx->value = zero_safe_negation(ctx->value);
        }
    }
    else if (ctx->start_address == SolisHybridInverterBatteryAddress::BatteryPower) {
        solis_hybrid_inverter.battery_power = ctx->value;
    }
    else if (ctx->start_address == SolisHybridInverterBatteryAddress::BatteryPowerSigned_Virtual) {
        ctx->value = solis_hybrid_inverter.battery_power;

        if (solis_hybrid_inverter.battery_current_direction != 0) { // 0 = charge, 1 = discharge
            ctx->value = zero_safe_negation(ctx->value);
        }
    }

    return true;
}

bool MeterModbusTCP::parse_solis_hybrid_inverter_load(ParseContext *ctx)
{
    if (ctx->start_address == SolisHybridInverterLoadAddress::HouseLoadPower) {
        solis_hybrid_inverter.house_load_power = ctx->value;
    }
    else if (ctx->start_address == SolisHybridInverterLoadAddress::BackupLoadPower) {
        solis_hybrid_inverter.backup_load_power = ctx->value;
    }
    else if (ctx->start_address == SolisHybridInverterLoadAddress::TotalLoadPower_Virtual
          || ctx->start_address == SolisHybridInverterLoadAddress::TotalLoadPowerSigned_Virtual) {
        ctx->value = solis_hybrid_inverter.house_load_power + solis_hybrid_inverter.backup_load_power;
    }

    return true;
}

bool MeterModbusTCP::parse_solis_hybrid_inverter_pv(ParseContext *ctx)
{
    if (ctx->start_address == SolisHybridInverterPVAddress::DCVoltage1) {
        solis_hybrid_inverter.dc_voltage_1 = ctx->value;
    }
    else if (ctx->start_address == SolisHybridInverterPVAddress::DCCurrent1) {
        solis_hybrid_inverter.dc_current_1 = ctx->value;
    }
    else if (ctx->start_address == SolisHybridInverterPVAddress::DCVoltage2) {
        solis_hybrid_inverter.dc_voltage_2 = ctx->value;
    }
    else if (ctx->start_address == SolisHybridInverterPVAddress::DCCurrent2) {
        solis_hybrid_inverter.dc_current_2 = ctx->value;
    }
    else if (ctx->start_address == SolisHybridInverterPVAddress::DCVoltage3) {
        solis_hybrid_inverter.dc_voltage_3 = ctx->value;
    }
    else if (ctx->start_address == SolisHybridInverterPVAddress::DCCurrent3) {
        solis_hybrid_inverter.dc_current_3 = ctx->value;
    }
    else if (ctx->start_address == SolisHybridInverterPVAddress::DCVoltage4) {
        solis_hybrid_inverter.dc_voltage_4 = ctx->value;
    }
    else if (ctx->start_address == SolisHybridInverterPVAddress::DCCurrent4) {
        solis_hybrid_inverter.dc_current_4 = ctx->value;
    }
    else if (ctx->start_address == SolisHybridInverterPVAddress::AverageDCVoltage_Virtual) {
        float voltage_sum = 0.0f;
        float voltage_count = 0.0f;

        // Use current != 0 as indicator to avoid phantom voltage
        if (!is_exactly_zero(solis_hybrid_inverter.dc_current_1)) {
            voltage_sum += solis_hybrid_inverter.dc_voltage_1;
            ++voltage_count;
        }

        // Use current != 0 as indicator to avoid phantom voltage
        if (!is_exactly_zero(solis_hybrid_inverter.dc_current_2)) {
            voltage_sum += solis_hybrid_inverter.dc_voltage_2;
            ++voltage_count;
        }

        // Use current != 0 as indicator to avoid phantom voltage
        if (!is_exactly_zero(solis_hybrid_inverter.dc_current_3)) {
            voltage_sum += solis_hybrid_inverter.dc_voltage_3;
            ++voltage_count;
        }

        // Use current != 0 as indicator to avoid phantom voltage
        if (!is_exactly_zero(solis_hybrid_inverter.dc_current_4)) {
            voltage_sum += solis_hybrid_inverter.dc_voltage_4;
            ++voltage_count;
        }

        ctx->value = voltage_count > 0.0f ? voltage_sum / voltage_count : 0.0f;
    }
    else if (ctx->start_address == SolisHybridInverterPVAddress::TotalDCCurrent_Virtual) {
        ctx->value = solis_hybrid_inverter.dc_current_1
                   + solis_hybrid_inverter.dc_current_2
                   + solis_hybrid_inverter.dc_current_3
                   + solis_hybrid_inverter.dc_current_4;
    }

    return true;
}

bool MeterModbusTCP::parse_growatt_hybrid_inverter(ParseContext *ctx)
{
    if (ctx->start_address == GrowattHybridInverterAddress::IPFRaw) {
        growatt_hybrid_inverter.ipf_raw = ctx->value;
    }
    else if (ctx->start_address == GrowattHybridInverterAddress::IPF_Virtual) {
        // ipf_raw has a range of [0..20000] and is offset by 10000. the sign of (ipf_raw - 10000)
        // indicates under- or overexcitation, the magnitude is the power factor. 0 and 20000 both
        // represent a power factor of 1
        ctx->value = fabs(growatt_hybrid_inverter.ipf_raw - 10000.0f) * 0.0001f;
    }

    return true;
}

bool MeterModbusTCP::parse_growatt_hybrid_inverter_grid(ParseContext *ctx)
{
    if (ctx->start_address == GrowattHybridInverterGridAddress::PtouserTotalTotalForwardPower) {
        growatt_hybrid_inverter.grid_forward_power = ctx->value;
    }
    else if (ctx->start_address == GrowattHybridInverterGridAddress::PtogridTotalTotalReversePower) {
        growatt_hybrid_inverter.grid_reverse_power = ctx->value;
    }
    else if (ctx->start_address == GrowattHybridInverterGridAddress::TotalPowerSigned_Virtual) {
        ctx->value = growatt_hybrid_inverter.grid_forward_power - growatt_hybrid_inverter.grid_reverse_power;
    }

    return true;
}

bool MeterModbusTCP::parse_growatt_hybrid_inverter_battery(ParseContext *ctx)
{
    if (ctx->start_address == GrowattHybridInverterBatteryAddress::IbatBatteryCurrent) {
        growatt_hybrid_inverter.battery_current = ctx->value;
    }
    else if (ctx->start_address == GrowattHybridInverterBatteryAddress::PdischrDischargePower) {
        growatt_hybrid_inverter.battery_discharge_power = ctx->value;
    }
    else if (ctx->start_address == GrowattHybridInverterBatteryAddress::PchrChargePower) {
        growatt_hybrid_inverter.battery_power_signed = ctx->value - growatt_hybrid_inverter.battery_discharge_power;
    }
    else if (ctx->start_address == GrowattHybridInverterBatteryAddress::BatteryCurrentSigned_Virtual) {
        ctx->value = growatt_hybrid_inverter.battery_current;

        if (growatt_hybrid_inverter.battery_power_signed < 0.0f) {
            ctx->value = zero_safe_negation(ctx->value);
        }
    }
    else if (ctx->start_address == GrowattHybridInverterBatteryAddress::BatteryPowerSigned_Virtual) {
        ctx->value = growatt_hybrid_inverter.battery_power_signed;
    }

    return true;
}

bool MeterModbusTCP::parse_growatt_hybrid_inverter_load(ParseContext *ctx)
{
    if (ctx->start_address == GrowattHybridInverterLoadAddress::PtoloadTotalTotalLoadPower) {
        growatt_hybrid_inverter.total_load_power = ctx->value;
    }
    else if (ctx->start_address == GrowattHybridInverterLoadAddress::TotalLoadPowerSigned_Virtual) {
        ctx->value = growatt_hybrid_inverter.total_load_power;
    }

    return true;
}

bool MeterModbusTCP::parse_fronius_verto_plus_battery(ParseContext *ctx)
{
    size_t integer_start_address = ctx->start_address - fronius_verto_plus.integer_start_address_shift;

    if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::DCA_SF) {
        fronius_verto_plus.dca_sf = static_cast<int16_t>(ctx->c16.u); // SunSpec: sunssf
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::DCV_SF) {
        fronius_verto_plus.dcv_sf = static_cast<int16_t>(ctx->c16.u); // SunSpec: sunssf
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::DCW_SF) {
        fronius_verto_plus.dcw_sf = static_cast<int16_t>(ctx->c16.u); // SunSpec: sunssf
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::DCWH_SF) {
        fronius_verto_plus.dcwh_sf = static_cast<int16_t>(ctx->c16.u); // SunSpec: sunssf
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::ChargeDCA) {
        fronius_verto_plus.charge_dca = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::ChargeDCV) {
        fronius_verto_plus.charge_dcv = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::ChargeDCW) {
        fronius_verto_plus.charge_dcw = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::ChargeDCWH) {
        // Is 0 in firmware versions <= 1.30 while discharging. As this is an acc32 map 0 to NaN. This will make the
        // meters framework ignore this value during discharging and keep the pervious value
        fronius_verto_plus.charge_dcwh = ctx->c32.u == 0 ? NAN : ctx->value; // SunSpec: acc32
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::DischargeDCA) {
        fronius_verto_plus.discharge_dca = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::DischargeDCV) {
        fronius_verto_plus.discharge_dcv = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::DischargeDCW) {
        fronius_verto_plus.discharge_dcw = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::DischargeDCWH) {
        // Is 0 in firmware versions <= 1.30 while charging. As this is an acc32 map 0 to NaN. This will make the
        // meters framework ignore this value during charging and keep the pervious value
        fronius_verto_plus.discharge_dcwh = ctx->c32.u == 0 ? NAN : ctx->value; // SunSpec: acc32
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::ChaState) {
        fronius_verto_plus.chastate = ctx->value; // SunSpec: uint16
    }
    else if (integer_start_address == FroniusVertoPlusBatteryIntegerAddress::ChaState_SF) {
        fronius_verto_plus.chastate_sf = static_cast<int16_t>(ctx->c16.u); // SunSpec: sunssf
    }
    else if (ctx->start_address == FroniusVertoPlusBatteryIntegerAddress::BatteryCurrent_Virtual
          || ctx->start_address == FroniusVertoPlusBatteryFloatAddress::BatteryCurrent_Virtual) {
        float dca_scale_factor = get_sun_spec_scale_factor(fronius_verto_plus.dca_sf);
        float charge_dca       = fronius_verto_plus.charge_dca    * dca_scale_factor;
        float discharge_dca    = fronius_verto_plus.discharge_dca * dca_scale_factor;

        ctx->value = charge_dca - discharge_dca; // One of the two value is always 0A
    }
    else if (ctx->start_address == FroniusVertoPlusBatteryIntegerAddress::BatteryVoltage_Virtual
          || ctx->start_address == FroniusVertoPlusBatteryFloatAddress::BatteryVoltage_Virtual) {
        float dcv_scale_factor = get_sun_spec_scale_factor(fronius_verto_plus.dcv_sf);
        float charge_dcv       = fronius_verto_plus.charge_dcv    * dcv_scale_factor;
        float discharge_dcv    = fronius_verto_plus.discharge_dcv * dcv_scale_factor;

        ctx->value = std::max(charge_dcv, discharge_dcv); // In firmware versions <= 1.30 one of the two values is always 0V. In firmware versions >= 1.31 they are the same
    }
    else if (ctx->start_address == FroniusVertoPlusBatteryIntegerAddress::BatteryPower_Virtual
          || ctx->start_address == FroniusVertoPlusBatteryFloatAddress::BatteryPower_Virtual) {
        float dcw_scale_factor = get_sun_spec_scale_factor(fronius_verto_plus.dcw_sf);
        float charge_dcw       = fronius_verto_plus.charge_dcw    * dcw_scale_factor;
        float discharge_dcw    = fronius_verto_plus.discharge_dcw * dcw_scale_factor;

        ctx->value = charge_dcw - discharge_dcw; // One of the two value is always 0W
    }
    else if (ctx->start_address == FroniusVertoPlusBatteryIntegerAddress::BatteryStateOfCharge_Virtual
          || ctx->start_address == FroniusVertoPlusBatteryFloatAddress::BatteryStateOfCharge_Virtual) {
        ctx->value = fronius_verto_plus.chastate * get_sun_spec_scale_factor(fronius_verto_plus.chastate_sf);
    }
    else if (ctx->start_address == FroniusVertoPlusBatteryIntegerAddress::BatteryChargeEnergy_Virtual
          || ctx->start_address == FroniusVertoPlusBatteryFloatAddress::BatteryChargeEnergy_Virtual) {
        ctx->value = fronius_verto_plus.charge_dcwh * get_sun_spec_scale_factor(fronius_verto_plus.dcwh_sf);
    }
    else if (ctx->start_address == FroniusVertoPlusBatteryIntegerAddress::BatteryDischargeEnergy_Virtual
          || ctx->start_address == FroniusVertoPlusBatteryFloatAddress::BatteryDischargeEnergy_Virtual) {
        ctx->value = fronius_verto_plus.discharge_dcwh * get_sun_spec_scale_factor(fronius_verto_plus.dcwh_sf);
    }

    return true;
}

// returns true for continue, returns false for restart
bool MeterModbusTCP::parse()
{
    ParseContext ctx;

    const ValueSpec *spec = &table->specs[spec_index];
    size_t start_address = spec->start_address;
    ModbusValueType value_type = spec->value_type;
    size_t register_count = MODBUS_VALUE_TYPE_TO_REGISTER_COUNT(value_type);
    [[maybe_unused]] const char *endian = "?";
    size_t register_buffer_index = 0;
    uint8_t value_index = table->index != nullptr ? table->index[spec_index] : static_cast<uint8_t>(spec_index);

    if (start_address < START_ADDRESS_VIRTUAL_BASE) {
        register_buffer_index = start_address - generic_read_request.start_address;
    }

    switch (register_count) {
    case 0:
        break;

    case 1:
        ctx.c16.r = register_buffer[register_buffer_index];
        break;

    case 2:
        if (MODBUS_VALUE_TYPE_TO_REGISTER_ORDER_LE(value_type)) {
            endian = "le";
            ctx.c32.r[0] = register_buffer[register_buffer_index + 0];
            ctx.c32.r[1] = register_buffer[register_buffer_index + 1];
        }
        else {
            endian = "be";
            ctx.c32.r[0] = register_buffer[register_buffer_index + 1];
            ctx.c32.r[1] = register_buffer[register_buffer_index + 0];
        }

        break;

    case 4:
        if (MODBUS_VALUE_TYPE_TO_REGISTER_ORDER_LE(value_type)) {
            endian = "le";
            ctx.c64.r[0] = register_buffer[register_buffer_index + 0];
            ctx.c64.r[1] = register_buffer[register_buffer_index + 1];
            ctx.c64.r[2] = register_buffer[register_buffer_index + 2];
            ctx.c64.r[3] = register_buffer[register_buffer_index + 3];
        }
        else {
            endian = "be";
            ctx.c64.r[0] = register_buffer[register_buffer_index + 3];
            ctx.c64.r[1] = register_buffer[register_buffer_index + 2];
            ctx.c64.r[2] = register_buffer[register_buffer_index + 1];
            ctx.c64.r[3] = register_buffer[register_buffer_index + 0];
        }

        break;

    default:
        esp_system_abort("Value has unsupported register count");
    }

    float value_f32 = NAN;
    double value_f64 = NAN;

    switch (value_type) {
    case ModbusValueType::None:
        break;

    case ModbusValueType::U16:
        trace("m%lu i%zu a%zu o%zu u16 %u",
              slot,
              spec_index,
              start_address,
              register_buffer_index,
              ctx.c16.u);

        value_f32 = static_cast<float>(ctx.c16.u);
        break;

    case ModbusValueType::S16:
        trace("m%lu i%zu a%zu o%zu s16 %d",
              slot,
              spec_index,
              start_address,
              register_buffer_index,
              static_cast<int16_t>(ctx.c16.u));

        value_f32 = static_cast<float>(static_cast<int16_t>(ctx.c16.u));
        break;

    case ModbusValueType::U32BE:
    case ModbusValueType::U32LE:
        trace("m%lu i%zu a%zu o%zu u32%s %lu",
              slot,
              spec_index,
              start_address,
              register_buffer_index,
              endian,
              ctx.c32.u);

        value_f32 = static_cast<float>(ctx.c32.u);
        break;

    case ModbusValueType::S32BE:
    case ModbusValueType::S32LE:
        trace("m%lu i%zu a%zu o%zu s32%s %ld",
              slot,
              spec_index,
              start_address,
              register_buffer_index,
              endian,
              static_cast<int32_t>(ctx.c32.u));

        value_f32 = static_cast<float>(static_cast<int32_t>(ctx.c32.u));
        break;

    case ModbusValueType::F32BE:
    case ModbusValueType::F32LE:
        trace("m%lu i%zu a%zu o%zu f32%s %f",
              slot,
              spec_index,
              start_address,
              register_buffer_index,
              endian,
              static_cast<double>(ctx.c32.f));

        if (!table->f32_negative_max_as_nan || !is_exactly_equal(ctx.c32.f, -FLT_MAX)) {
            value_f32 = ctx.c32.f;
        }

        break;

    case ModbusValueType::U64BE:
    case ModbusValueType::U64LE:
        trace("m%lu i%zu a%zu o%zu u64%s %llu",
              slot,
              spec_index,
              start_address,
              register_buffer_index,
              endian,
              ctx.c64.u);

        value_f64 = static_cast<double>(ctx.c64.u);
        break;

    case ModbusValueType::S64BE:
    case ModbusValueType::S64LE:
        trace("m%lu i%zu a%zu o%zu s64%s %lld",
              slot,
              spec_index,
              start_address,
              register_buffer_index,
              endian,
              static_cast<int64_t>(ctx.c64.u));

        value_f64 = static_cast<double>(static_cast<int64_t>(ctx.c64.u));
        break;

    case ModbusValueType::F64BE:
    case ModbusValueType::F64LE:
        trace("m%lu i%zu a%zu o%zu f64%s %f",
              slot,
              spec_index,
              start_address,
              register_buffer_index,
              endian,
              ctx.c64.f);

        value_f64 = ctx.c64.f;
        break;

    default:
        esp_system_abort("Value has unsupported type");
    }

    ctx.start_address = start_address;
    ctx.value = NAN;

    if (!isnan(value_f32)) {
        if (spec->drop_sign) {
            value_f32 = fabs(value_f32);
        }

        if (spec->transform_index != VALUE_TRANSFORM_INDEX_IDENTITY) {
            const ValueTransform *transform = &table->transforms[spec->transform_index];

            value_f32 += transform->offset;

            if (!is_exactly_zero(value_f32)) {
                // Don't convert 0.0f into -0.0f if the scale factor is negative
                value_f32 *= transform->scale_factor;
            }
        }

        ctx.value = value_f32;
    }
    else if (!isnan(value_f64)) {
        if (spec->drop_sign) {
            value_f64 = fabs(value_f64);
        }

        if (spec->transform_index != VALUE_TRANSFORM_INDEX_IDENTITY) {
            const ValueTransform *transform = &table->transforms[spec->transform_index];

            value_f64 = value_f64 + static_cast<double>(transform->offset);

            if (!is_exactly_zero(value_f64)) {
                // Don't convert 0.0 into -0.0 if the scale factor is negative
                value_f64 = value_f64 * static_cast<double>(transform->scale_factor);
            }
        }

        ctx.value = static_cast<float>(value_f64);
    }

    if (parse_function != nullptr && !(this->*parse_function)(&ctx)) {
        return false;
    }

    if (start_address >= START_ADDRESS_VIRTUAL_BASE) {
        trace("m%lu i%zu v %f",
              slot,
              spec_index,
              static_cast<double>(ctx.value));
    }

    if (value_index < VALUE_INDEX_CUT_OFF) {
        meters.update_value(slot, value_index, ctx.value);
    }

    return true;
}
