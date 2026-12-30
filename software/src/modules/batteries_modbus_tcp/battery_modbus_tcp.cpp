/* esp32-firmware
 * Copyright (C) 2024-2025 Matthias Bolte <matthias@tinkerforge.com>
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

#define EVENT_LOG_PREFIX "batteries_mbtcp"

#include "battery_modbus_tcp.h"

#include <stdio.h>
#include <TFModbusTCPClient.h>

#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "generated/battery_modbus_tcp_specs.h"
#include "tools.h"
#include "tools/memory.h"
#include "tools/hexdump.h"
#include "tools/printf.h"
#include "modules/modbus_tcp_client/modbus_tcp_tools.h"

#include "gcc_warnings.h"

#define writer_logfln(event_log, fmt_en, fmt_de, ...) writer_logfln_(ctx, event_log, ctx->language == Language::English ? "%s" fmt_en : "%s" fmt_de, ctx->log_prefix __VA_OPT__(,) __VA_ARGS__)

#define trace(fmt, ...) \
    do { \
        batteries_modbus_tcp.trace_timestamp(); \
        logger.tracefln_plain(batteries_modbus_tcp.trace_buffer_index, fmt __VA_OPT__(,) __VA_ARGS__); \
    } while (0)

static char get_battery_mode_as_char(BatteryMode mode)
{
    if (mode == BatteryMode::None) {
        return 'n';
    }

    return '0' + static_cast<char>(mode);
}

static const char *get_battery_mode_description(BatteryMode mode, BatteryMode effective_mode, Language language, char *buf, size_t buf_len)
{
    if (mode == effective_mode) {
        snprintf(buf, buf_len, "\"%s\"", Batteries::get_battery_mode_display_name(mode, language));
    }
    else {
        snprintf(buf, buf_len,
                 language == Language::English
                 ? "\"%s\", effective \"%s\""
                 : "\"%s\", effektiv \"%s\"",
                 Batteries::get_battery_mode_display_name(mode, language),
                 Batteries::get_battery_mode_display_name(effective_mode, language));
    }

    return buf;
}

void BatteryModbusTCP::load_custom_table(BatteryModbusTCP::TableSpec **table_ptr, const Config *config)
{
    const Config *register_blocks_config = static_cast<const Config *>(config->get("register_blocks"));
    size_t register_blocks_count         = register_blocks_config->count();
    BatteryModbusTCP::TableSpec *table   = static_cast<BatteryModbusTCP::TableSpec *>(malloc_psram_or_dram(sizeof(BatteryModbusTCP::TableSpec)));

    table->effective_mode        = config->get("effective_mode")->asEnum<BatteryMode>();
    table->register_blocks       = static_cast<BatteryModbusTCP::RegisterBlockSpec *>(malloc_psram_or_dram(sizeof(BatteryModbusTCP::RegisterBlockSpec) * register_blocks_count));
    table->register_blocks_count = register_blocks_count;

    size_t total_buffer_length = 0; // bytes

    for (size_t i = 0; i < register_blocks_count; ++i) {
        auto register_block_config = register_blocks_config->get(i);
        ModbusFunctionCode function_code = register_block_config->get("func")->asEnum<ModbusFunctionCode>();
        uint16_t values_count = static_cast<uint16_t>(register_block_config->get("vals")->count());

        total_buffer_length += modbus_get_buffer_length(function_code, values_count);
    }

    uint8_t *total_buffer = nullptr;
    size_t total_buffer_offset = 0; // bytes

    if (register_blocks_count > 0) {
        total_buffer = static_cast<uint8_t *>(malloc_psram_or_dram(total_buffer_length));
    }

    for (size_t i = 0; i < register_blocks_count; ++i) {
        auto register_block_config = register_blocks_config->get(i);
        BatteryModbusTCP::RegisterBlockSpec *register_block = &table->register_blocks[i];

        register_block->function_code = register_block_config->get("func")->asEnum<ModbusFunctionCode>();
        register_block->start_address = static_cast<uint16_t>(register_block_config->get("addr")->asUint());

        auto values_config    = register_block_config->get("vals");
        uint16_t values_count = static_cast<uint16_t>(values_config->count());
        size_t buffer_length; // bytes

        register_block->buffer       = total_buffer + total_buffer_offset;
        register_block->values_count = values_count;

        buffer_length = modbus_get_buffer_length(register_block->function_code, values_count);

        if (modbus_get_data_type(register_block->function_code) == ModbusDataType::Coil) {
            uint8_t *coils_buffer = const_cast<uint8_t *>(static_cast<const uint8_t *>(register_block->buffer));

            coils_buffer[buffer_length - 1] = 0;

            for (uint16_t k = 0; k < values_count; ++k) {
                uint8_t mask = static_cast<uint8_t>(1u << (k % 8));

                if (values_config->get(k)->asUint() != 0) {
                    coils_buffer[k / 8] |= mask;
                }
                else {
                    coils_buffer[k / 8] &= ~mask;
                }
            }
        }
        else {
            uint16_t *registers_buffer = const_cast<uint16_t *>(static_cast<const uint16_t *>(register_block->buffer));

            for (uint16_t k = 0; k < values_count; ++k) {
                registers_buffer[k] = values_config->get(k)->asUint16();
            }
        }

        total_buffer_offset += buffer_length;
    }

    *table_ptr = table;
}

void BatteryModbusTCP::free_table(BatteryModbusTCP::TableSpec *table)
{
    if (table == nullptr || address_is_in_rodata(table)) {
        return;
    }

    if (table->register_blocks_count > 0) {
        free_any(table->register_blocks[0].buffer);
    }

    free_any(table->register_blocks);
    free_any(table);
}

[[gnu::format(__printf__, 3, 4)]]
static void writer_logfln_(BatteryModbusTCP::WriterContext *ctx, bool event_log, const char *fmt, ...)
{
    va_list args;

    va_start(args, fmt);
    ctx->vlogfln(event_log, fmt, args);
    va_end(args);
}

static void next_writer_step(BatteryModbusTCP::WriterContext *ctx);

static void last_writer_step(BatteryModbusTCP::WriterContext *ctx, bool success)
{
    if (success && ctx->battery != nullptr) {
        ctx->battery->set_state_mode(ctx->mode, ctx->table->effective_mode);
    }

    if (ctx->destroy_requested) {
        delete ctx;
        return;
    }

    if (success && (ctx->mode == BatteryMode::ForceCharge || ctx->mode == BatteryMode::ForceDischarge)) {
        *ctx->last_force_mode = now_us().to<millis_t>();
    }

    millis_t delay = success ? ctx->repeat_interval : 5_s;

    if (delay == 0_s) {
        return;
    }

    ctx->task_id = task_scheduler.scheduleOnce([ctx]() {
        if (ctx->destroy_requested) {
            delete ctx;
            return;
        }

        ctx->task_id = 0;

        char description[128];

        if (ctx->first_non_precondition_index != 0 and !ctx->precondition_met) {
            ctx->index = 0;

            trace("b%lu t%d ww m%c em%c pcc",
                  ctx->slot,
                  ctx->test ? 1 : 0,
                  get_battery_mode_as_char(ctx->mode),
                  get_battery_mode_as_char(ctx->table->effective_mode));
        }
        else {
            ++ctx->repeat_count;
            ctx->index = ctx->first_non_precondition_index;

            trace("b%lu t%d ww m%c em%c r%zu",
                  ctx->slot,
                  ctx->test ? 1 : 0,
                  get_battery_mode_as_char(ctx->mode),
                  get_battery_mode_as_char(ctx->table->effective_mode),
                  ctx->repeat_count);

            writer_logfln(false,
                          "Setting mode %s (repeat %zu)",
                          "Setze Modus %s (Wiederholung %zu)",
                          get_battery_mode_description(ctx->mode, ctx->table->effective_mode, ctx->language, description, std::size(description)),
                          ctx->repeat_count);
        }

        next_writer_step(ctx);
    }, delay);
}

#if defined(BOARD_HAS_PSRAM)
static size_t hexdump_data(TFModbusTCPFunctionCode function_code, const void *data, size_t data_len, char *buf, size_t buf_len)
{
    switch (function_code) {
    case TFModbusTCPFunctionCode::ReadCoils:
    case TFModbusTCPFunctionCode::ReadDiscreteInputs:
    case TFModbusTCPFunctionCode::WriteSingleCoil:
    case TFModbusTCPFunctionCode::WriteMultipleCoils:
        return hexdump(static_cast<const uint8_t *>(data), data_len, buf, buf_len, HexdumpCase::Lower);

    case TFModbusTCPFunctionCode::ReadHoldingRegisters:
    case TFModbusTCPFunctionCode::ReadInputRegisters:
    case TFModbusTCPFunctionCode::WriteSingleRegister:
    case TFModbusTCPFunctionCode::WriteMultipleRegisters:
    case TFModbusTCPFunctionCode::MaskWriteRegister:
    default:
        return hexdump(static_cast<const uint16_t *>(data), data_len / sizeof(uint16_t), buf, buf_len, HexdumpCase::Lower);
    }
}
#endif

static void next_writer_step(BatteryModbusTCP::WriterContext *ctx)
{
    if (ctx->destroy_requested) {
        delete ctx;
        return;
    }

    if (ctx->index >= ctx->table->register_blocks_count) {
        last_writer_step(ctx, true);
        return;
    }

    const BatteryModbusTCP::RegisterBlockSpec *register_block = &ctx->table->register_blocks[ctx->index];
    TFModbusTCPFunctionCode function_code;
    uint16_t start_address;
    uint16_t data_count;
    size_t buffer_len;
    const void *buffer;
    void *buffer_to_check = nullptr;
    void *buffer_to_compare = nullptr;
    void *buffer_to_free = nullptr;
    bool has_step2 = false;
    TFModbusTCPFunctionCode step2_function_code = TFModbusTCPFunctionCode::WriteSingleCoil; // initialize to silence the compiler about capturing an uninitialized value. will only be used if has_step2 is true
    uint16_t step2_start_address = 0; // initialize to silence the compiler about capturing an uninitialized value. will only be used if has_step2 is true

    switch (register_block->function_code) {
    case ModbusFunctionCode::ReadCoils:
        function_code = TFModbusTCPFunctionCode::ReadCoils;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = (data_count + 7u) / 8u;
        buffer_to_check = register_block->buffer;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        break;

    case ModbusFunctionCode::ReadDiscreteInputs:
        function_code = TFModbusTCPFunctionCode::ReadDiscreteInputs;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = (data_count + 7u) / 8u;
        buffer_to_check = register_block->buffer;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        break;

    case ModbusFunctionCode::ReadHoldingRegisters:
        function_code = TFModbusTCPFunctionCode::ReadHoldingRegisters;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = sizeof(uint16_t) * data_count;
        buffer_to_check = register_block->buffer;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        break;

    case ModbusFunctionCode::ReadInputRegisters:
        function_code = TFModbusTCPFunctionCode::ReadInputRegisters;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = sizeof(uint16_t) * data_count;
        buffer_to_check = register_block->buffer;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        break;

    case ModbusFunctionCode::WriteSingleCoil:
        function_code = TFModbusTCPFunctionCode::WriteSingleCoil;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = (data_count + 7u) / 8u;
        buffer = register_block->buffer;
        break;

    case ModbusFunctionCode::WriteSingleRegister:
        function_code = TFModbusTCPFunctionCode::WriteSingleRegister;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = sizeof(uint16_t) * data_count;
        buffer = register_block->buffer;
        break;

    case ModbusFunctionCode::WriteMultipleCoils:
        function_code = TFModbusTCPFunctionCode::WriteMultipleCoils;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = (data_count + 7u) / 8u;
        buffer = register_block->buffer;
        break;

    case ModbusFunctionCode::WriteMultipleRegisters:
        function_code = TFModbusTCPFunctionCode::WriteMultipleRegisters;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = sizeof(uint16_t) * data_count;
        buffer = register_block->buffer;
        break;

    case ModbusFunctionCode::MaskWriteRegister:
        function_code = TFModbusTCPFunctionCode::MaskWriteRegister;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = sizeof(uint16_t) * data_count;
        buffer = register_block->buffer;
        break;

    case ModbusFunctionCode::ReadMaskWriteSingleRegister:
    case ModbusFunctionCode::ReadMaskWriteMultipleRegisters:
        function_code = TFModbusTCPFunctionCode::ReadHoldingRegisters;
        start_address = register_block->start_address;
        data_count = register_block->values_count / 2;
        buffer_len = sizeof(uint16_t) * data_count;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;

        if (register_block->function_code == ModbusFunctionCode::ReadMaskWriteSingleRegister) {
            step2_function_code = TFModbusTCPFunctionCode::WriteSingleRegister;
        }
        else {
            step2_function_code = TFModbusTCPFunctionCode::WriteMultipleRegisters;
        }

        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::IfDifferentWriteSingleCoil:
        function_code = TFModbusTCPFunctionCode::ReadCoils;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = (data_count + 7u) / 8u;
        buffer_to_compare = register_block->buffer;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::WriteSingleCoil;
        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::IfDifferentWriteSingleRegister:
        function_code = TFModbusTCPFunctionCode::ReadHoldingRegisters;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = sizeof(uint16_t) * data_count;
        buffer_to_compare = register_block->buffer;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::WriteSingleRegister;
        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::IfDifferentWriteMultipleCoils:
        function_code = TFModbusTCPFunctionCode::ReadCoils;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = (data_count + 7u) / 8u;
        buffer_to_compare = register_block->buffer;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::WriteMultipleCoils;
        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::IfDifferentWriteMultipleRegisters:
        function_code = TFModbusTCPFunctionCode::ReadHoldingRegisters;
        start_address = register_block->start_address;
        data_count = register_block->values_count;
        buffer_len = sizeof(uint16_t) * data_count;
        buffer_to_compare = register_block->buffer;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::WriteMultipleRegisters;
        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::IfDifferentMaskWriteRegister:
        function_code = TFModbusTCPFunctionCode::ReadHoldingRegisters;
        start_address = register_block->start_address;
        data_count = register_block->values_count / 2;
        buffer_len = sizeof(uint16_t) * data_count;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::MaskWriteRegister;
        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::IfDifferentReadMaskWriteSingleRegister:
    case ModbusFunctionCode::IfDifferentReadMaskWriteMultipleRegisters:
        function_code = TFModbusTCPFunctionCode::ReadHoldingRegisters;
        start_address = register_block->start_address;
        data_count = register_block->values_count / 2;
        buffer_len = sizeof(uint16_t) * data_count;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;

        if (register_block->function_code == ModbusFunctionCode::IfDifferentReadMaskWriteSingleRegister) {
            step2_function_code = TFModbusTCPFunctionCode::WriteSingleRegister;
        }
        else {
            step2_function_code = TFModbusTCPFunctionCode::WriteMultipleRegisters;
        }

        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::CopySingleCoil:
        function_code = TFModbusTCPFunctionCode::ReadCoils;
        start_address = static_cast<uint16_t *>(register_block->buffer)[0];
        data_count = static_cast<uint16_t *>(register_block->buffer)[1];
        buffer_len = (data_count + 7u) / 8u;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::WriteSingleCoil;
        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::CopySingleDiscreteInput:
        function_code = TFModbusTCPFunctionCode::ReadDiscreteInputs;
        start_address = static_cast<uint16_t *>(register_block->buffer)[0];
        data_count = static_cast<uint16_t *>(register_block->buffer)[1];
        buffer_len = (data_count + 7u) / 8u;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::WriteSingleCoil;
        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::CopySingleHoldingRegister:
        function_code = TFModbusTCPFunctionCode::ReadHoldingRegisters;
        start_address = static_cast<uint16_t *>(register_block->buffer)[0];
        data_count = static_cast<uint16_t *>(register_block->buffer)[1];
        buffer_len = sizeof(uint16_t) * data_count;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::WriteSingleRegister;
        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::CopySingleInputRegister:
        function_code = TFModbusTCPFunctionCode::ReadInputRegisters;
        start_address = static_cast<uint16_t *>(register_block->buffer)[0];
        data_count = static_cast<uint16_t *>(register_block->buffer)[1];
        buffer_len = sizeof(uint16_t) * data_count;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::WriteSingleRegister;
        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::CopyMultipleCoils:
        function_code = TFModbusTCPFunctionCode::ReadCoils;
        start_address = static_cast<uint16_t *>(register_block->buffer)[0];
        data_count = static_cast<uint16_t *>(register_block->buffer)[1];
        buffer_len = (data_count + 7u) / 8u;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::WriteMultipleCoils;
        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::CopyMultipleDiscreteInputs:
        function_code = TFModbusTCPFunctionCode::ReadDiscreteInputs;
        start_address = static_cast<uint16_t *>(register_block->buffer)[0];
        data_count = static_cast<uint16_t *>(register_block->buffer)[1];
        buffer_len = (data_count + 7u) / 8u;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::WriteMultipleCoils;
        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::CopyMultipleHoldingRegisters:
        function_code = TFModbusTCPFunctionCode::ReadHoldingRegisters;
        start_address = static_cast<uint16_t *>(register_block->buffer)[0];
        data_count = static_cast<uint16_t *>(register_block->buffer)[1];
        buffer_len = sizeof(uint16_t) * data_count;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::WriteMultipleRegisters;
        step2_start_address = register_block->start_address;
        break;

    case ModbusFunctionCode::CopyMultipleInputRegisters:
        function_code = TFModbusTCPFunctionCode::ReadInputRegisters;
        start_address = static_cast<uint16_t *>(register_block->buffer)[0];
        data_count = static_cast<uint16_t *>(register_block->buffer)[1];
        buffer_len = sizeof(uint16_t) * data_count;
        buffer_to_free = malloc(buffer_len);
        buffer = buffer_to_free;

        if (buffer == nullptr) {
            writer_logfln(true,
                          "Could not allocate read buffer",
                          "Konnte Lesepuffer nicht allokieren");
            last_writer_step(ctx, false);
            return;
        }

        has_step2 = true;
        step2_function_code = TFModbusTCPFunctionCode::WriteMultipleRegisters;
        step2_start_address = register_block->start_address;
        break;

    default:
        writer_logfln(true,
                      "Unknown function code: %u",
                      "Unbekannter Funktionscode: %u",
                      static_cast<uint8_t>(register_block->function_code));
        last_writer_step(ctx, false);
        return;
    }

    ctx->transact_pending = true;

    ctx->shared_client->transact(ctx->device_address,
                                 function_code,
                                 start_address,
                                 data_count,
                                 const_cast<void *>(buffer),
                                 2_s,
    [ctx, register_block, function_code, start_address, data_count, buffer_len, buffer, buffer_to_check,
     has_step2, step2_function_code, step2_start_address, buffer_to_compare, buffer_to_free]
    (TFModbusTCPClientTransactionResult result, const char *error_message) {
        if (ctx->destroy_requested) {
            free(buffer_to_free);
            delete ctx;
            return;
        }

        char description[128];

        if (result != TFModbusTCPClientTransactionResult::Success) {
            trace("b%lu t%d ww m%c em%c i%zu/%zu%s f%u a%u c%u e%d%s%s",
                  ctx->slot,
                  ctx->test ? 1 : 0,
                  get_battery_mode_as_char(ctx->mode),
                  get_battery_mode_as_char(ctx->table->effective_mode),
                  ctx->index + 1,
                  ctx->table->register_blocks_count,
                  has_step2 ? " s1/2" : "",
                  static_cast<uint8_t>(function_code),
                  start_address,
                  data_count,
                  static_cast<int>(result),
                  error_message != nullptr ? " / " : "",
                  error_message != nullptr ? error_message : "");

            writer_logfln(true,
                          "%s mode %s failed at register block %zu of %zu: %s (%d)%s%s",
                          "%s des Modus %s schlug fehl bei Registerblock %zu von %zu: %s (%d)%s%s",
                          buffer_to_check != nullptr
                          ? (ctx->language == Language::English ? "Check of precondition for" : "Prüfen der Vorbedingung")
                          : (ctx->language == Language::English ? "Setting" : "Setzen"),
                          get_battery_mode_description(ctx->mode, ctx->table->effective_mode, ctx->language, description, std::size(description)),
                          ctx->index + 1, ctx->table->register_blocks_count,
                          get_tf_modbus_tcp_client_transaction_result_name(result),
                          static_cast<int>(result),
                          error_message != nullptr ? " / " : "",
                          error_message != nullptr ? error_message : "");

            ctx->transact_pending = false;

            free(buffer_to_free);
            last_writer_step(ctx, false);
            return;
        }

#if defined(BOARD_HAS_PSRAM)
        char trace_buf[96 + 125 * 4 + 1]; // header plus 4 nibble per register for 125 registers plus \n
        size_t trace_buf_used = snprintf_u(trace_buf, ARRAY_SIZE(trace_buf), "b%lu t%d ww m%c em%c i%zu/%zu%s f%u a%u c%u x",
                                           ctx->slot,
                                           ctx->test ? 1 : 0,
                                           get_battery_mode_as_char(ctx->mode),
                                           get_battery_mode_as_char(ctx->table->effective_mode),
                                           ctx->index + 1,
                                           ctx->table->register_blocks_count,
                                           has_step2 ? " s1/2" : "",
                                           static_cast<uint8_t>(function_code),
                                           start_address,
                                           data_count);

        trace_buf_used += hexdump_data(function_code, buffer, buffer_len, &trace_buf[trace_buf_used], ARRAY_SIZE(trace_buf) - trace_buf_used);
        trace_buf[trace_buf_used] = '\n';
        ++trace_buf_used;

        batteries_modbus_tcp.trace_timestamp();
        logger.trace_plain(batteries_modbus_tcp.trace_buffer_index, trace_buf, trace_buf_used);
#endif

        if (buffer_to_check != nullptr) {
            ctx->precondition_met = memcmp(buffer, buffer_to_check, buffer_len) == 0;

            if (ctx->precondition_met) {
                ctx->last_precondition_not_met_index_plus_one = 0;

                if (ctx->index + 1 >= ctx->first_non_precondition_index) {
                    trace("b%lu t%d ww m%c em%c i%zu/%zu pcm",
                          ctx->slot,
                          ctx->test ? 1 : 0,
                          get_battery_mode_as_char(ctx->mode),
                          get_battery_mode_as_char(ctx->table->effective_mode),
                          ctx->index + 1,
                          ctx->table->register_blocks_count);

                    if (ctx->battery != nullptr) {
                        ctx->battery->set_state_checking(false);
                    }

                    if (ctx->repeat_interval > 0_s) {
                        writer_logfln(false,
                                      "Setting mode %s (will repeat in %lu second%s)",
                                      "Setze Modus %s (Wiederholung in %lu Sekunde%s)",
                                      get_battery_mode_description(ctx->mode, ctx->table->effective_mode, ctx->language, description, std::size(description)),
                                      ctx->repeat_interval.as<uint32_t>(),
                                      ctx->repeat_interval > 1_s ? (ctx->language == Language::English ? "s" : "n") : "");
                    }
                    else {
                        writer_logfln(false,
                                      "Setting mode %s (once)",
                                      "Setze Modus %s (einmalig)",
                                      get_battery_mode_description(ctx->mode, ctx->table->effective_mode, ctx->language, description, std::size(description)));
                    }
                }
            }
            else {
                trace("b%lu t%d ww m%c em%c i%zu/%zu pcnm",
                      ctx->slot,
                      ctx->test ? 1 : 0,
                      get_battery_mode_as_char(ctx->mode),
                      get_battery_mode_as_char(ctx->table->effective_mode),
                      ctx->index + 1,
                      ctx->table->register_blocks_count);

                if (ctx->last_precondition_not_met_index_plus_one != ctx->index + 1) {
                    ctx->last_precondition_not_met_index_plus_one = ctx->index + 1;

                    writer_logfln(false,
                                  "Precondition for mode %s not met at register block %zu of %zu",
                                  "Vorbedingung des Modus %s nicht erfüllt bei Registerblock %zu von %zu",
                                  get_battery_mode_description(ctx->mode, ctx->table->effective_mode, ctx->language, description, std::size(description)),
                                  ctx->index + 1, ctx->table->register_blocks_count);
                }

                ctx->transact_pending = false;

                free(buffer_to_free);
                last_writer_step(ctx, false);
                return;
            }
        }

        if (has_step2) {
            bool skip_step2;
            uint16_t step2_data_count;
            size_t step2_buffer_len;
            void *step2_buffer;

            if (buffer_to_compare != nullptr) {
                skip_step2 = memcmp(buffer, buffer_to_compare, buffer_len) == 0;
                step2_data_count = register_block->values_count;
                step2_buffer_len = buffer_len;
                step2_buffer = register_block->buffer;
            }
            else if (register_block->function_code == ModbusFunctionCode::ReadMaskWriteSingleRegister
                  || register_block->function_code == ModbusFunctionCode::ReadMaskWriteMultipleRegisters) {
                const uint16_t *masks = static_cast<const uint16_t *>(register_block->buffer);
                uint16_t *values = static_cast<uint16_t *>(buffer_to_free);

                for (uint16_t i = 0; i < data_count; ++i) {
                    values[i] = (values[i] & masks[i * 2]) | (masks[i * 2 + 1] & ~masks[i * 2]);
                }

                skip_step2 = false;
                step2_data_count = data_count;
                step2_buffer_len = buffer_len;
                step2_buffer = buffer_to_free;
            }
            else if (register_block->function_code == ModbusFunctionCode::IfDifferentMaskWriteRegister
                  || register_block->function_code == ModbusFunctionCode::IfDifferentReadMaskWriteSingleRegister
                  || register_block->function_code == ModbusFunctionCode::IfDifferentReadMaskWriteMultipleRegisters) {
                const uint16_t *masks = static_cast<const uint16_t *>(register_block->buffer);
                uint16_t *values = static_cast<uint16_t *>(buffer_to_free);

                skip_step2 = true;

                for (uint16_t i = 0; i < data_count; ++i) {
                    uint16_t previous_value = values[i];

                    values[i] = (values[i] & masks[i * 2]) | (masks[i * 2 + 1] & ~masks[i * 2]);

                    if (values[i] != previous_value) {
                        skip_step2 = false;
                    }
                }

                if (register_block->function_code == ModbusFunctionCode::IfDifferentMaskWriteRegister) {
                    step2_data_count = register_block->values_count;
                    step2_buffer_len = sizeof(uint16_t) * step2_data_count;
                    step2_buffer = register_block->buffer;
                }
                else {
                    step2_data_count = data_count;
                    step2_buffer_len = buffer_len;
                    step2_buffer = buffer_to_free;
                }
            }
            else if (register_block->function_code == ModbusFunctionCode::CopySingleCoil
                  || register_block->function_code == ModbusFunctionCode::CopySingleDiscreteInput
                  || register_block->function_code == ModbusFunctionCode::CopySingleHoldingRegister
                  || register_block->function_code == ModbusFunctionCode::CopySingleInputRegister
                  || register_block->function_code == ModbusFunctionCode::CopyMultipleCoils
                  || register_block->function_code == ModbusFunctionCode::CopyMultipleDiscreteInputs
                  || register_block->function_code == ModbusFunctionCode::CopyMultipleHoldingRegisters
                  || register_block->function_code == ModbusFunctionCode::CopyMultipleInputRegisters) {
                skip_step2 = false;
                step2_data_count = data_count;
                step2_buffer_len = buffer_len;
                step2_buffer = buffer_to_free;
            }
            else {
                esp_system_abortf<64>("Step 2 handling missing for Modbus function code %d", static_cast<int>(register_block->function_code));
            }

            if (!skip_step2) {
                ctx->shared_client->transact(ctx->device_address,
                                             step2_function_code,
                                             step2_start_address,
                                             step2_data_count,
                                             step2_buffer,
                                             2_s,
                [ctx, register_block, buffer_to_free, step2_function_code, step2_start_address, step2_data_count, step2_buffer_len, step2_buffer]
                (TFModbusTCPClientTransactionResult step2_result, const char *step2_error_message) {
                    if (ctx->destroy_requested) {
                        free(buffer_to_free);
                        delete ctx;
                        return;
                    }

                    if (step2_result != TFModbusTCPClientTransactionResult::Success) {
                        trace("b%lu t%d ww m%c em%c i%zu/%zu s2/2 f%u a%u c%u e%d%s%s",
                              ctx->slot,
                              ctx->test ? 1 : 0,
                              get_battery_mode_as_char(ctx->mode),
                              get_battery_mode_as_char(ctx->table->effective_mode),
                              ctx->index + 1,
                              ctx->table->register_blocks_count,
                              static_cast<uint8_t>(step2_function_code),
                              step2_start_address,
                              step2_data_count,
                              static_cast<int>(step2_result),
                              step2_error_message != nullptr ? " / " : "",
                              step2_error_message != nullptr ? step2_error_message : "");

                        char step2_description[128];

                        writer_logfln(true,
                                      "Setting mode %s failed at register block %zu of %zu: %s (%d)%s%s",
                                      "Setzen des Modus %s (Schritt 2) schlug fehl bei Registerblock %zu von %zu: %s (%d)%s%s",
                                      get_battery_mode_description(ctx->mode, ctx->table->effective_mode, ctx->language, step2_description, std::size(step2_description)),
                                      ctx->index + 1, ctx->table->register_blocks_count,
                                      get_tf_modbus_tcp_client_transaction_result_name(step2_result),
                                      static_cast<int>(step2_result),
                                      step2_error_message != nullptr ? " / " : "",
                                      step2_error_message != nullptr ? step2_error_message : "");

                        ctx->transact_pending = false;

                        free(buffer_to_free);
                        last_writer_step(ctx, false);
                        return;
                    }

#if defined(BOARD_HAS_PSRAM)
                    char step2_trace_buf[96 + 125 * 4 + 1]; // header plus 4 nibble per register for 125 registers plus \n
                    size_t step2_trace_buf_used = snprintf_u(step2_trace_buf, ARRAY_SIZE(step2_trace_buf), "b%lu t%d ww m%c em%c i%zu/%zu s2/2 f%u a%u c%u x",
                                                             ctx->slot,
                                                             ctx->test ? 1 : 0,
                                                             get_battery_mode_as_char(ctx->mode),
                                                             get_battery_mode_as_char(ctx->table->effective_mode),
                                                             ctx->index + 1,
                                                             ctx->table->register_blocks_count,
                                                             static_cast<uint8_t>(step2_function_code),
                                                             step2_start_address,
                                                             step2_data_count);

                    step2_trace_buf_used += hexdump_data(step2_function_code, step2_buffer, step2_buffer_len, &step2_trace_buf[step2_trace_buf_used], ARRAY_SIZE(step2_trace_buf) - step2_trace_buf_used);
                    step2_trace_buf[step2_trace_buf_used] = '\n';
                    ++step2_trace_buf_used;

                    batteries_modbus_tcp.trace_timestamp();
                    logger.trace_plain(batteries_modbus_tcp.trace_buffer_index, step2_trace_buf, step2_trace_buf_used);
#endif

                    ++ctx->index;
                    ctx->transact_pending = false;

                    free(buffer_to_free);
                    next_writer_step(ctx); // FIXME: maybe add a little delay between writes to avoid bursts?
                },
                ctx->transaction_id_mask);

                return;
            }
        }

        ++ctx->index;
        ctx->transact_pending = false;

        free(buffer_to_free);
        next_writer_step(ctx); // FIXME: maybe add a little delay between writes to avoid bursts?
    },
    ctx->transaction_id_mask);
}

BatteryModbusTCP::WriterContext *BatteryModbusTCP::create_writer(BatteryModbusTCP *battery,
                                                                 uint32_t slot,
                                                                 bool test,
                                                                 millis_t *last_force_mode,
                                                                 TFModbusTCPSharedClient *shared_client,
                                                                 uint8_t device_address,
                                                                 uint16_t transaction_id_mask,
                                                                 seconds_t repeat_interval,
                                                                 BatteryMode mode,
                                                                 TableSpec *table,
                                                                 seconds_t kostal_plenticore_g3_watchdog_timeout,
                                                                 const char *log_prefix,
                                                                 VLogFLnFunction &&vlogfln,
                                                                 WriterFailureFunction &&failure,
                                                                 Language language /*= Language::English*/)
{
    WriterContext *ctx = new WriterContext;

    ctx->language = language;
    ctx->battery = battery;
    ctx->slot = slot;
    ctx->last_force_mode = last_force_mode;
    ctx->shared_client = shared_client;
    ctx->device_address = device_address;
    ctx->transaction_id_mask = transaction_id_mask;
    ctx->repeat_interval = repeat_interval;
    ctx->mode = mode;
    ctx->table = table;
    ctx->kostal_plenticore_g3_watchdog_timeout = kostal_plenticore_g3_watchdog_timeout;
    ctx->log_prefix = log_prefix;
    ctx->vlogfln = std::move(vlogfln);
    ctx->failure = std::move(failure);
    ctx->test = test;

    millis_t remaining_kostal_plenticore_g3_watchdog_timeout = *ctx->last_force_mode + ctx->kostal_plenticore_g3_watchdog_timeout - now_us().to<millis_t>();
    bool wait_for_kostal_plenticore_g3_watchdog = remaining_kostal_plenticore_g3_watchdog_timeout > 0_us &&
                                                  (ctx->mode == BatteryMode::Normal ||
                                                   ctx->mode == BatteryMode::BlockCharge ||
                                                   ctx->mode == BatteryMode::BlockDischarge);

    trace("b%lu t%d wc m%c em%c%s",
          ctx->slot,
          ctx->test ? 1 : 0,
          get_battery_mode_as_char(ctx->mode),
          get_battery_mode_as_char(ctx->table->effective_mode),
          wait_for_kostal_plenticore_g3_watchdog ? " kww" : "");

    if (wait_for_kostal_plenticore_g3_watchdog) {
        char description[128];

        if (ctx->battery != nullptr) {
            ctx->battery->set_state_waiting(true);
        }

        writer_logfln(false,
                      "Waiting for precondition for mode %s",
                      "Warte auf Vorbedingung für Modus %s",
                      get_battery_mode_description(ctx->mode, ctx->table->effective_mode, ctx->language, description, std::size(description)));
    }

    ctx->task_id = task_scheduler.scheduleOnce([ctx]() {
        if (ctx->destroy_requested) {
            delete ctx;
            return;
        }

        ctx->task_id = 0;

        trace("b%lu t%d ww m%c em%c %c",
              ctx->slot,
              ctx->test ? 1 : 0,
              get_battery_mode_as_char(ctx->mode),
              get_battery_mode_as_char(ctx->table->effective_mode),
              ctx->repeat_interval > 0_s ? 'f' : 'o');

        for (size_t i = 0; i < ctx->table->register_blocks_count; ++i) {
            const BatteryModbusTCP::RegisterBlockSpec *register_block = &ctx->table->register_blocks[i];

            switch (register_block->function_code) {
            case ModbusFunctionCode::ReadCoils:
            case ModbusFunctionCode::ReadDiscreteInputs:
            case ModbusFunctionCode::ReadHoldingRegisters:
            case ModbusFunctionCode::ReadInputRegisters:
                ctx->first_non_precondition_index = i + 1;
                break;

            case ModbusFunctionCode::WriteSingleCoil:
            case ModbusFunctionCode::WriteSingleRegister:
            case ModbusFunctionCode::WriteMultipleCoils:
            case ModbusFunctionCode::WriteMultipleRegisters:
            case ModbusFunctionCode::MaskWriteRegister:
            case ModbusFunctionCode::ReadMaskWriteSingleRegister:
            case ModbusFunctionCode::ReadMaskWriteMultipleRegisters:
            case ModbusFunctionCode::IfDifferentWriteSingleCoil:
            case ModbusFunctionCode::IfDifferentWriteSingleRegister:
            case ModbusFunctionCode::IfDifferentWriteMultipleCoils:
            case ModbusFunctionCode::IfDifferentWriteMultipleRegisters:
            case ModbusFunctionCode::IfDifferentMaskWriteRegister:
            case ModbusFunctionCode::IfDifferentReadMaskWriteSingleRegister:
            case ModbusFunctionCode::IfDifferentReadMaskWriteMultipleRegisters:
            case ModbusFunctionCode::CopySingleCoil:
            case ModbusFunctionCode::CopySingleDiscreteInput:
            case ModbusFunctionCode::CopySingleHoldingRegister:
            case ModbusFunctionCode::CopySingleInputRegister:
            case ModbusFunctionCode::CopyMultipleCoils:
            case ModbusFunctionCode::CopyMultipleDiscreteInputs:
            case ModbusFunctionCode::CopyMultipleHoldingRegisters:
            case ModbusFunctionCode::CopyMultipleInputRegisters:
                break;

            default:
                writer_logfln(true,
                              "Unknown function code: %u",
                              "Unbekannter Funktionscode: %u",
                              static_cast<uint8_t>(register_block->function_code));

                ctx->failure();
                return;
            }
        }

        if (ctx->battery != nullptr) {
            if (ctx->first_non_precondition_index != 0) {
                ctx->battery->set_state_checking(true);
            }

            ctx->battery->set_state_waiting(false);
        }

        char description[128];

        if (ctx->first_non_precondition_index != 0) {
            writer_logfln(false,
                          "Checking precondition for mode %s",
                          "Prüfe Vorbedingung für Modus %s",
                          get_battery_mode_description(ctx->mode, ctx->table->effective_mode, ctx->language, description, std::size(description)));
        }
        else if (ctx->repeat_interval > 0_s) {
            writer_logfln(false,
                          "Setting mode %s (will repeat in %lu second%s)",
                          "Setze Modus %s (Wiederholung in %lu Sekunde%s)",
                          get_battery_mode_description(ctx->mode, ctx->table->effective_mode, ctx->language, description, std::size(description)),
                          ctx->repeat_interval.as<uint32_t>(),
                          ctx->repeat_interval > 1_s ? (ctx->language == Language::English ? "s" : "n") : "");
        }
        else {
            writer_logfln(false,
                          "Setting mode %s (once)",
                          "Setze Modus %s (einmalig)",
                          get_battery_mode_description(ctx->mode, ctx->table->effective_mode, ctx->language, description, std::size(description)));
        }

        next_writer_step(ctx);
    }, wait_for_kostal_plenticore_g3_watchdog ? remaining_kostal_plenticore_g3_watchdog_timeout : 0_ms);

    return ctx;
}

void BatteryModbusTCP::destroy_writer(BatteryModbusTCP::WriterContext *ctx)
{
    if (ctx == nullptr) {
        return;
    }

    trace("b%lu t%d wd m%c em%c",
          ctx->slot,
          ctx->test ? 1 : 0,
          get_battery_mode_as_char(ctx->mode),
          get_battery_mode_as_char(ctx->table->effective_mode));

    if (ctx->battery != nullptr) {
        ctx->battery->set_state_checking(false);
        ctx->battery->set_state_waiting(false);
    }

    if (ctx->transact_pending) {
        ctx->destroy_requested = true;
        return;
    }

    task_scheduler.cancel(ctx->task_id);
    delete ctx;
}

[[gnu::format(__printf__, 3, 4)]]
static void discover_logfln(BatteryModbusTCP::DiscoverContext *ctx, bool event_log, const char *fmt, ...)
{
    va_list args;

    va_start(args, fmt);
    ctx->vlogfln(event_log, fmt, args);
    va_end(args);
}

static void free_discover(BatteryModbusTCP::DiscoverContext *ctx)
{
    free(ctx->buffer);
    delete ctx;
}

static void read_kostal_plenticore_byte_order(BatteryModbusTCP::DiscoverContext *ctx)
{
    if (ctx->destroy_requested) {
        free_discover(ctx);
        return;
    }

    trace("b%lu t%d dr k",
          ctx->slot,
          ctx->test ? 1 : 0);

    ctx->transact_pending = true;

    ctx->shared_client->transact(ctx->device_address, TFModbusTCPFunctionCode::ReadHoldingRegisters, 5, 1, ctx->buffer, 2_s,
    [ctx](TFModbusTCPClientTransactionResult result, const char *error_message) {
        if (ctx->destroy_requested) {
            free_discover(ctx);
            return;
        }

        ctx->transact_pending = false;

        bool error;

        if (result == TFModbusTCPClientTransactionResult::Success) {
            error = ctx->complete();
        }
        else {
            trace("b%lu t%d dr k e%d%s%s",
                  ctx->slot,
                  ctx->test ? 1 : 0,
                  static_cast<int>(result),
                  error_message != nullptr ? " / " : "",
                  error_message != nullptr ? error_message : "");

            discover_logfln(ctx, true,
                            ctx->language == Language::English
                            ? "Could not discover Modbus/TCP byte order: %s (%d)%s%s"
                            : "Konnte Modbus/TCP-Byte-Reihenfolge nicht ermitteln: %s (%d)%s%s",
                            get_tf_modbus_tcp_client_transaction_result_name(result),
                            static_cast<int>(result),
                            error_message != nullptr ? " / " : "",
                            error_message != nullptr ? error_message : "");

            error = true;
        }

        if (error) {
            ctx->task_id = task_scheduler.scheduleOnce([ctx]() {
                ctx->task_id = 0;

                read_kostal_plenticore_byte_order(ctx);
            }, 5_s);
        }
    },
    ctx->transaction_id_mask);
}

BatteryModbusTCP::DiscoverContext *BatteryModbusTCP::create_discover(BatteryModbusTCP *battery,
                                                                     uint32_t slot,
                                                                     bool test,
                                                                     TFModbusTCPSharedClient *shared_client,
                                                                     uint8_t device_address,
                                                                     uint16_t transaction_id_mask,
                                                                     VLogFLnFunction &&vlogfln,
                                                                     Language language /*= Language::English*/)
{
    trace("b%lu t%d dc", slot, test ? 1 : 0);

    DiscoverContext *ctx = new DiscoverContext;

    ctx->language = language;
    ctx->battery = battery;
    ctx->slot = slot;
    ctx->shared_client = shared_client;
    ctx->device_address = device_address;
    ctx->transaction_id_mask = transaction_id_mask;
    ctx->vlogfln = std::move(vlogfln);
    ctx->test = test;

    if (ctx->battery != nullptr) {
        ctx->battery->set_state_discovering(true);
    }

    return ctx;
}

void BatteryModbusTCP::destroy_discover(DiscoverContext *ctx)
{
    if (ctx == nullptr) {
        return;
    }

    trace("b%lu t%d dd", ctx->slot, ctx->test ? 1 : 0);

    if (ctx->battery != nullptr) {
        ctx->battery->set_state_discovering(false);
    }

    if (ctx->transact_pending) {
        ctx->destroy_requested = true;
        return;
    }

    task_scheduler.cancel(ctx->task_id);
    free_discover(ctx);
}

void BatteryModbusTCP::discover_kostal_plenticore_plus_g2_variant(DiscoverContext *ctx, std::function<void(KostalPlenticorePlusG2Variant variant)> &&callback)
{
    ctx->buffer = malloc(sizeof(uint16_t));
    ctx->complete = [ctx, callback = std::move(callback)]() {
        uint16_t byte_order = *static_cast<uint16_t *>(ctx->buffer);

        if (byte_order == 0) {
            trace("b%lu t%d dr k le", ctx->slot, ctx->test ? 1 : 0);

            discover_logfln(ctx, false,
                            ctx->language == Language::English
                            ? "KOSTAL PLENTICORE plus G2 reports little endian byte order"
                            : "KOSTAL PLENTICORE plus G2 meldet Little-Endian Byte-Reihenfolge");

            callback(KostalPlenticorePlusG2Variant::LittleEndian);
            return false;
        }
        else if (byte_order == 1) {
            trace("b%lu t%d dr k be", ctx->slot, ctx->test ? 1 : 0);

            discover_logfln(ctx, false,
                            ctx->language == Language::English
                            ? "KOSTAL PLENTICORE plus G2 reports big endian byte order"
                            : "KOSTAL PLENTICORE plus G2 meldet Big-Endian Byte-Reihenfolge");

            callback(KostalPlenticorePlusG2Variant::BigEndian);
            return false;
        }
        else {
            trace("b%lu t%d dr k u%u", ctx->slot, ctx->test ? 1 : 0, byte_order);

            discover_logfln(ctx, true,
                            ctx->language == Language::English
                            ? "KOSTAL PLENTICORE plus G2 reports unknown byte order: %u"
                            : "KOSTAL PLENTICORE plus G2 meldet unbekannte Byte-Reihenfolge: %u",
                            byte_order);

            return true;
        }
    };

    read_kostal_plenticore_byte_order(ctx);
}

void BatteryModbusTCP::discover_kostal_plenticore_g3_variant(DiscoverContext *ctx, std::function<void(KostalPlenticoreG3Variant variant)> &&callback)
{
    ctx->buffer = malloc(sizeof(uint16_t));
    ctx->complete = [ctx, callback = std::move(callback)]() {
        uint16_t byte_order = *static_cast<uint16_t *>(ctx->buffer);

        if (byte_order == 0) {
            trace("b%lu t%d dr k le", ctx->slot, ctx->test ? 1 : 0);

            discover_logfln(ctx, false,
                            ctx->language == Language::English
                            ? "KOSTAL PLENTICORE G3 reports little endian byte order"
                            : "KOSTAL PLENTICORE G3 meldet Little-Endian Byte-Reihenfolge");

            callback(KostalPlenticoreG3Variant::LittleEndian);
            return false;
        }
        else if (byte_order == 1) {
            trace("b%lu t%d dr k be", ctx->slot, ctx->test ? 1 : 0);

            discover_logfln(ctx, false,
                            ctx->language == Language::English
                            ? "KOSTAL PLENTICORE G3 reports big endian byte order"
                            : "KOSTAL PLENTICORE G3 meldet Big-Endian Byte-Reihenfolge");

            callback(KostalPlenticoreG3Variant::BigEndian);
            return false;
        }
        else {
            trace("b%lu t%d dr k u%u", ctx->slot, ctx->test ? 1 : 0, byte_order);

            discover_logfln(ctx, true,
                            ctx->language == Language::English
                            ? "KOSTAL PLENTICORE G3 reports unknown byte order: %u"
                            : "KOSTAL PLENTICORE G3 meldet unbekannte Byte-Reihenfolge: %u",
                            byte_order);

            return true;
        }
    };

    read_kostal_plenticore_byte_order(ctx);
}

BatteryClassID BatteryModbusTCP::get_class() const
{
    return BatteryClassID::ModbusTCP;
}

void BatteryModbusTCP::setup(const Config &ephemeral_config)
{
    host     = ephemeral_config.get("host")->asString();
    port     = static_cast<uint16_t>(ephemeral_config.get("port")->asUint());
    table_id = ephemeral_config.get("table")->getTag<BatteryModbusTCPTableID>();

    const Config *table_config = static_cast<const Config *>(ephemeral_config.get("table")->get());

    if (table_id == BatteryModbusTCPTableID::SAXPowerHomeBasicMode) {
        transaction_id_mask = UINT8_MAX; // SAX Power has a bug that the first byte of the Modbus/TCP transaction ID is always 0 in a write response
    }

    switch (table_id) {
    case BatteryModbusTCPTableID::None:
        logger.printfln_battery("No table selected");
        break;

    case BatteryModbusTCPTableID::Custom:
        device_address = table_config->get("device_address")->asUint8();
        transaction_id_mask = UINT16_MAX;
        repeat_interval = seconds_t{table_config->get("repeat_interval")->asUint16()};
        break;

#include "generated/battery_modbus_tcp_setup.inc"

    default:
        logger.printfln_battery("Unknown table: %u", static_cast<uint8_t>(table_id));
        break;
    }

    if (table_id == BatteryModbusTCPTableID::KostalPlenticorePlusG2) {
        discover_table_config = new Config(*table_config);
    }
    else if (table_id == BatteryModbusTCPTableID::KostalPlenticoreG3) {
        kostal_plenticore_g3_watchdog_timeout = seconds_t{table_config->get("watchdog_timeout")->asUint()} + 5_s; // +5s to compensate for clock drift
        discover_table_config = new Config(*table_config);
    }
    else {
        load_tables(table_config);
    }
}

void BatteryModbusTCP::register_events()
{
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

void BatteryModbusTCP::pre_reboot()
{
    stop_connection();
}

void BatteryModbusTCP::set_mode(BatteryMode mode)
{
    // FIXME: why is setting mode none accepted here?

    if (requested_mode == mode) {
        return;
    }

    requested_mode = mode;

    update_pending_mode();
}

void BatteryModbusTCP::set_testing(bool testing_)
{
    state->get("testing")->updateBool(testing_);

    if (this->testing == testing_) {
        return;
    }

    if (!testing_) {
        // clear active/effective mode in case the test is ending. if the
        // global battery control is active it will control the battery
        // immediately after the test has ended and set the mode again
        set_state_mode(BatteryMode::None, BatteryMode::None);
    }

    this->testing = testing_;

    update_pending_mode();
}

void BatteryModbusTCP::set_state_mode(BatteryMode active_mode, BatteryMode effective_mode)
{
    state->get("active_mode")->updateEnum(active_mode);
    state->get("effective_mode")->updateEnum(effective_mode);
}

void BatteryModbusTCP::set_state_discovering(bool discovering)
{
    state->get("discovering")->updateBool(discovering);
}

void BatteryModbusTCP::set_state_checking(bool checking)
{
    state->get("checking")->updateBool(checking);
}

void BatteryModbusTCP::set_state_waiting(bool waiting)
{
    state->get("waiting")->updateBool(waiting);
}

void BatteryModbusTCP::connect_callback(TFGenericTCPClientConnectResult result, TFGenericTCPClientPoolShareLevel share_level)
{
    trace("b%lu t0 cc%d sl%d", slot, static_cast<int>(result), static_cast<int>(share_level));

    if (result != TFGenericTCPClientConnectResult::Connected) {
        return;
    }

    if (table_id == BatteryModbusTCPTableID::KostalPlenticorePlusG2
     || table_id == BatteryModbusTCPTableID::KostalPlenticoreG3) {
        discover_pending = true; // (re-)discover after (re-)connect
    }

    update_pending_mode();
}

void BatteryModbusTCP::disconnect_callback(TFGenericTCPClientDisconnectReason reason, TFGenericTCPClientPoolShareLevel share_level)
{
    trace("b%lu t0 cd%d sl%d", slot, static_cast<int>(reason), static_cast<int>(share_level));

    update_pending_mode();
}

void BatteryModbusTCP::load_tables(const Config *table_config)
{
    const Config *battery_modes_config;

    // free potential old tables first. tables might be reloaded if rediscover happens
    for (size_t i = 0; i < std::size(tables); ++i) {
        free_table(tables[i]);
        tables[i] = nullptr;
    }

    switch (table_id) {
    case BatteryModbusTCPTableID::None:
        logger.printfln_battery("No table selected");
        break;

    case BatteryModbusTCPTableID::Custom:
        battery_modes_config = static_cast<const Config *>(table_config->get("battery_modes"));

        for (size_t i = static_cast<size_t>(BatteryMode::Block); i <= static_cast<size_t>(BatteryMode::_max); ++i) {
            load_custom_table(&tables[i], static_cast<const Config *>(battery_modes_config->get(i)));
        }

        break;

#include "generated/battery_modbus_tcp_load_tables.inc"

    default:
        logger.printfln_battery("Unknown table: %u", static_cast<uint8_t>(table_id));
        break;
    }
}

void BatteryModbusTCP::update_pending_mode()
{
    TableSpec *table;
    bool start_discover;
    BatteryMode next_mode;

    if (requested_mode == BatteryMode::None || shared_client == nullptr || shared_client->get_connection_status() != TFGenericTCPClientConnectionStatus::Connected || testing) {
        table = nullptr;
        start_discover = false;
        next_mode = BatteryMode::None;
    }
    else if (discover_pending) {
        table = nullptr;
        start_discover = true;
        next_mode = BatteryMode::None;
    }
    else {
        table = tables[static_cast<size_t>(requested_mode)];
        start_discover = false;
        next_mode = requested_mode;
    }

    if (pending_mode == next_mode && (discover_ctx != nullptr) == start_discover) {
        return;
    }

    destroy_discover(discover_ctx);
    discover_ctx = nullptr;

    destroy_writer(writer_ctx);
    writer_ctx = nullptr;

    trace("b%lu t0 %s r%c%s m%c->%c%s",
          slot,
          shared_client != nullptr && shared_client->get_connection_status() == TFGenericTCPClientConnectionStatus::Connected ? "ce" : "nc",
          get_battery_mode_as_char(requested_mode),
          testing ? " tg" : "",
          get_battery_mode_as_char(pending_mode),
          get_battery_mode_as_char(next_mode),
          start_discover ? " sd" : "");

    pending_mode = next_mode;

    if (start_discover) {
#if defined(__GNUC__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wsuggest-attribute=format"
#endif
        discover_ctx = create_discover(this, slot, false,
                                       static_cast<TFModbusTCPSharedClient *>(shared_client),
                                       device_address, transaction_id_mask,
        [this](bool event_log, const char *fmt, va_list args) {
            if (!event_log) {
                return;
            }

            char message[256];

            vsnprintf(message, sizeof(message), fmt, args);
            logger.printfln_battery("%s", message);
        });
#if defined(__GNUC__)
#pragma GCC diagnostic pop
#endif

        if (table_id == BatteryModbusTCPTableID::KostalPlenticorePlusG2) {
            discover_kostal_plenticore_plus_g2_variant(discover_ctx,
            [this](KostalPlenticorePlusG2Variant variant) {
                kostal_plenticore_plus_g2_variant = variant;
                load_tables(discover_table_config);

                task_scheduler.scheduleOnce([this]() {
                    discover_pending = false;

                    // destroy the discover context on the main task.
                    // calling destroy_discover in the outer lambda
                    // would delete the std::function holding that lambda
                    destroy_discover(discover_ctx);
                    discover_ctx = nullptr;

                    update_pending_mode();
                });
            });
        }
        else if (table_id == BatteryModbusTCPTableID::KostalPlenticoreG3) {
            discover_kostal_plenticore_g3_variant(discover_ctx,
            [this](KostalPlenticoreG3Variant variant) {
                kostal_plenticore_g3_variant = variant;
                load_tables(discover_table_config);

                task_scheduler.scheduleOnce([this]() {
                    discover_pending = false;

                    // destroy the discover context on the main task.
                    // calling destroy_discover in the outer lambda
                    // would delete the std::function holding that lambda
                    destroy_discover(discover_ctx);
                    discover_ctx = nullptr;

                    update_pending_mode();
                });
            });
        }
        else {
            esp_system_abort("Entered battery discover mode without anything to discover");
        }
    }
    else if (table != nullptr) {
#if defined(__GNUC__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wsuggest-attribute=format"
#endif
        writer_ctx = create_writer(this, slot, false, &last_force_mode[slot],
                                   static_cast<TFModbusTCPSharedClient *>(shared_client),
                                   device_address, transaction_id_mask, repeat_interval, pending_mode,
                                   table, kostal_plenticore_g3_watchdog_timeout, event_log_message_prefix,
        [this](bool event_log, const char *fmt, va_list args) {
            if (!event_log) {
                return;
            }

            logger.vprintfln(fmt, args);
        },
        [this]() {
            update_pending_mode();
        });
#if defined(__GNUC__)
#pragma GCC diagnostic pop
#endif
    }
}
