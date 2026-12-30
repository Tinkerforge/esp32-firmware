/* esp32-firmware
 * Copyright (C) 2025 Matthias Bolte <matthias@tinkerforge.com>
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

#include "modbus_tcp_debug.h"

#include <stdio.h>
#include <stdarg.h>
#include <TFJson.h>

#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "tools/hexdump.h"
#include "modules/network_lib/generic_tcp_client_pool_connector.h"
#include "modules/modbus_tcp_client/generated/modbus_function_code.enum.h"
#include "modules/modbus_tcp_client/modbus_tcp_tools.h"

#include "gcc_warnings.h"

void ModbusTCPDebug::pre_setup()
{
    transact_config = Config::Object({
        {"host", Config::Str("", 0, 64)},
        {"port", Config::Uint16(502)},
        {"device_address", Config::Uint8(0)},
        {"function_code", Config::Enum(ModbusFunctionCode::ReadHoldingRegisters)},
        {"start_address", Config::Uint16(0)},
        {"data_count", Config::Uint16(0)},
        {"write_data", Config::Str("", 0, TF_MODBUS_TCP_MAX_WRITE_REGISTER_COUNT * 4 * 2)},
        {"timeout", Config::Uint32(2000)},
        {"cookie", Config::Uint32(0)},
    });
}

[[gnu::format(__printf__, 2, 3)]] static void report_errorf(uint32_t cookie, const char *fmt, ...);
static void report_errorf(uint32_t cookie, const char *fmt, ...)
{
    va_list args;
    char buf[256];
    TFJsonSerializer json{buf, sizeof(buf)};

    json.addObject();
    json.addMemberNumber("cookie", cookie);
    va_start(args, fmt);
    json.addMemberStringVF("error", fmt, args);
    json.addMemberNull("read_data");
    va_end(args);
    json.endObject();
    json.end();

    ws.pushRawStateUpdate(buf, "modbus_tcp_debug/transact_result");
}

static void report_result(uint32_t cookie, uint16_t data_count, const void *transact_buffer, bool hexdump_coils, bool hexdump_registers)
{
    char data_hexdump[TF_MODBUS_TCP_MAX_DATA_BYTE_COUNT * 2 + 1];
    char buf[64 + sizeof(data_hexdump)];
    TFJsonSerializer json{buf, sizeof(buf)};

    json.addObject();
    json.addMemberNumber("cookie", cookie);
    json.addMemberNull("error");

    if (hexdump_coils) {
        hexdump<uint8_t>(static_cast<const uint8_t *>(transact_buffer), (data_count + 7u) / 8u, data_hexdump, ARRAY_SIZE(data_hexdump), HexdumpCase::Lower);
        json.addMemberString("read_data", data_hexdump);
    }
    else if (hexdump_registers) {
        hexdump<uint16_t>(static_cast<const uint16_t *>(transact_buffer), data_count, data_hexdump, ARRAY_SIZE(data_hexdump), HexdumpCase::Lower);
        json.addMemberString("read_data", data_hexdump);
    }
    else {
        json.addMemberNull("read_data");
    }

    json.endObject();
    json.end();

    ws.pushRawStateUpdate(buf, "modbus_tcp_debug/transact_result");
}

static void report_transfer(uint32_t cookie, TFGenericTCPClientTransferDirection direction, const uint8_t *buffer, size_t length)
{
    char buffer_hexdump[sizeof(TFModbusTCPResponse) * 2 + 1];
    char buf[64 + ARRAY_SIZE(buffer_hexdump)];
    TFJsonSerializer json{buf, sizeof(buf)};

    hexdump<uint8_t>(buffer, length, buffer_hexdump, ARRAY_SIZE(buffer_hexdump), HexdumpCase::Lower);

    json.addObject();
    json.addMemberNumber("cookie", cookie);
    json.addMemberString("direction", direction == TFGenericTCPClientTransferDirection::Send ? "Send" : "Recv");
    json.addMemberString("buffer", buffer_hexdump);
    json.endObject();
    json.end();

    ws.pushRawStateUpdate(buf, "modbus_tcp_debug/transact_transfer");
}

void ModbusTCPDebug::register_urls()
{
    api.addCommand("modbus_tcp_debug/transact", &transact_config, {}, [this](Language language, String &errmsg) {
        uint32_t cookie = transact_config.get("cookie")->asUint();

        if (shared_client != nullptr) {
            report_errorf(cookie, "Another transaction is already in progress");
            return;
        }

        const String &host = transact_config.get("host")->asString();
        uint16_t port = transact_config.get("port")->asUint16();
        uint8_t device_address = transact_config.get("device_address")->asUint8();
        ModbusFunctionCode config_function_code = transact_config.get("function_code")->asEnum<ModbusFunctionCode>();
        TFModbusTCPFunctionCode protocol_function_code;
        uint16_t start_address = transact_config.get("start_address")->asUint16();
        uint16_t data_count = transact_config.get("data_count")->asUint16();
        const String &write_data = transact_config.get("write_data")->asString();
        millis_t timeout = millis_t{transact_config.get("timeout")->asUint()};
        bool hexload_coils = false;
        bool hexload_registers = false;
        bool hexdump_coils = false;
        bool hexdump_registers = false;

        defer {
            // When done parsing the transaction, drop Strings from config to free memory.
            // This invalidates the "host" and "write_data" references above, which will
            // be copied by the lambda before being cleared.
            transact_config.get("host"      )->clearString();
            transact_config.get("write_data")->clearString();
        };

        if (!modbus_is_known_function_code(config_function_code)) {
            errmsg = language == Language::English ? "Unknown function code" : "Funktionscode unbekannt";
            return;
        }

        switch (config_function_code) {
        case ModbusFunctionCode::ReadCoils:
            protocol_function_code = TFModbusTCPFunctionCode::ReadCoils;
            hexdump_coils = true;
            break;

        case ModbusFunctionCode::ReadDiscreteInputs:
            protocol_function_code = TFModbusTCPFunctionCode::ReadDiscreteInputs;
            hexdump_coils = true;
            break;

        case ModbusFunctionCode::ReadHoldingRegisters:
            protocol_function_code = TFModbusTCPFunctionCode::ReadHoldingRegisters;
            hexdump_registers = true;
            break;

        case ModbusFunctionCode::ReadInputRegisters:
            protocol_function_code = TFModbusTCPFunctionCode::ReadInputRegisters;
            hexdump_registers = true;
            break;

        case ModbusFunctionCode::WriteSingleCoil:
            protocol_function_code = TFModbusTCPFunctionCode::WriteSingleCoil;
            hexload_coils = true;
            break;

        case ModbusFunctionCode::WriteSingleRegister:
            protocol_function_code = TFModbusTCPFunctionCode::WriteSingleRegister;
            hexload_registers = true;
            break;

        case ModbusFunctionCode::WriteMultipleCoils:
            protocol_function_code = TFModbusTCPFunctionCode::WriteMultipleCoils;
            hexload_coils = true;
            break;

        case ModbusFunctionCode::WriteMultipleRegisters:
            protocol_function_code = TFModbusTCPFunctionCode::WriteMultipleRegisters;
            hexload_registers = true;
            break;

        case ModbusFunctionCode::MaskWriteRegister:
            protocol_function_code = TFModbusTCPFunctionCode::MaskWriteRegister;
            hexload_registers = true;
            break;

        case ModbusFunctionCode::ReadMaskWriteSingleRegister:
            protocol_function_code = TFModbusTCPFunctionCode::ReadHoldingRegisters;

            if (write_data.length() != 4 * 2) {
                report_errorf(cookie, "Write data has invalid length");
                return;
            }

            if (data_count != 1) {
                report_errorf(cookie, "Data count is out-of-range");
                return;
            }

            break;

        case ModbusFunctionCode::ReadMaskWriteMultipleRegisters:
            protocol_function_code = TFModbusTCPFunctionCode::ReadHoldingRegisters;

            if (write_data.length() > TF_MODBUS_TCP_MAX_WRITE_REGISTER_COUNT * 4 * 2) {
                report_errorf(cookie, "Write data has invalid length");
                return;
            }

            if ((write_data.length() % 4) != 0) {
                report_errorf(cookie, "Write data length must be multiple of 4");
                release_client();
                return;
            }

            if (write_data.length() != data_count * 4 * 2) {
                report_errorf(cookie, "Write data nibble count mismatch");
                release_client();
                return;
            }

            break;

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
        default:
            report_errorf(cookie, "Unsupported function code: %u", static_cast<uint8_t>(config_function_code));
            return;
        }

        modbus_tcp_client.get_pool()->acquire(host.c_str(), port, &shared_client,
        [this, cookie, host, port, device_address, config_function_code, protocol_function_code,
         start_address, data_count, write_data, timeout, hexload_coils, hexload_registers, hexdump_coils, hexdump_registers]
        (TFGenericTCPClientConnectResult connect_result, int error_number, TFGenericTCPSharedClient *shared_client_, TFGenericTCPClientPoolShareLevel share_level) {
            shared_client = shared_client_;

            if (connect_result != TFGenericTCPClientConnectResult::Connected) {
                char connect_error[256] = "";

                GenericTCPClientPoolConnector::format_connect_error(connect_result, error_number, share_level, host.c_str(), port, connect_error, sizeof(connect_error));
                report_errorf(cookie, "%s", connect_error);
                return;
            }

            transfer_hook = shared_client->add_transfer_hook([cookie](TFGenericTCPClientTransferDirection direction, const uint8_t *buffer_, size_t length) {
                report_transfer(cookie, direction, buffer_, length);
            });

            buffer = malloc(TF_MODBUS_TCP_MAX_DATA_BYTE_COUNT);

            if (buffer == nullptr) {
                report_errorf(cookie, "Could not allocate transaction buffer");
                release_client();
                return;
            }

            if (hexload_coils) {
                size_t nibble_count = write_data.length();

                if (nibble_count * 2 > TF_MODBUS_TCP_MAX_WRITE_COIL_COUNT) {
                    report_errorf(cookie, "Write data is too long");
                    release_client();
                    return;
                }

                if ((nibble_count % 2) != 0) {
                    report_errorf(cookie, "Write data length must be multiple of 2");
                    release_client();
                    return;
                }

                if (nibble_count != (data_count + 7u) / 8u * 2u) {
                    report_errorf(cookie, "Write data nibble count mismatch");
                    release_client();
                    return;
                }

                ssize_t data_hexload_len = hexload<uint8_t>(write_data.c_str(), nibble_count, static_cast<uint8_t *>(buffer), TF_MODBUS_TCP_MAX_WRITE_COIL_COUNT / 8);

                if (data_hexload_len < 0) {
                    report_errorf(cookie, "Write data is malformed");
                    release_client();
                    return;
                }

                if (data_hexload_len != (data_count + 7) / 8) {
                    report_errorf(cookie, "Write data coil count mismatch");
                    release_client();
                    return;
                }
            }
            else if (hexload_registers) {
                size_t nibble_count = write_data.length();

                if (nibble_count > TF_MODBUS_TCP_MAX_WRITE_REGISTER_COUNT * 4) {
                    report_errorf(cookie, "Write data is too long");
                    release_client();
                    return;
                }

                if ((nibble_count % 4) != 0) {
                    report_errorf(cookie, "Write data length must be multiple of 4");
                    release_client();
                    return;
                }

                if (nibble_count != data_count * 4) {
                    report_errorf(cookie, "Write data nibble count mismatch");
                    release_client();
                    return;
                }

                ssize_t data_hexload_len = hexload<uint16_t>(write_data.c_str(), nibble_count, static_cast<uint16_t *>(buffer), TF_MODBUS_TCP_MAX_WRITE_REGISTER_COUNT);

                if (data_hexload_len < 0) {
                    report_errorf(cookie, "Write data is malformed");
                    release_client();
                    return;
                }

                if (data_hexload_len != data_count) {
                    report_errorf(cookie, "Write data register count mismatch");
                    release_client();
                    return;
                }
            }

            static_cast<TFModbusTCPSharedClient *>(shared_client)->transact(device_address, protocol_function_code, start_address, data_count, buffer, timeout,
            [this, cookie, device_address, config_function_code, start_address, data_count, write_data, timeout, hexdump_coils, hexdump_registers]
            (TFModbusTCPClientTransactionResult result, const char *error_message) {
                if (result != TFModbusTCPClientTransactionResult::Success) {
                    report_errorf(cookie, "Transaction failed: %s (%d)%s%s",
                                  get_tf_modbus_tcp_client_transaction_result_name(result),
                                  static_cast<int>(result),
                                  error_message != nullptr ? " / " : "",
                                  error_message != nullptr ? error_message : "");

                    release_client();
                    return;
                }

                if (config_function_code == ModbusFunctionCode::ReadMaskWriteSingleRegister
                 || config_function_code == ModbusFunctionCode::ReadMaskWriteMultipleRegisters) {
                    uint16_t *values = static_cast<uint16_t *>(buffer);

                    for (uint16_t i = 0; i < data_count; ++i) {
                        uint16_t masks[2];
                        ssize_t data_hexload_len = hexload<uint16_t>(write_data.c_str() + i * 4 * 2, 4 * 2, masks, 2);

                        if (data_hexload_len < 0) {
                            report_errorf(cookie, "Write data is malformed");
                            release_client();
                            return;
                        }

                        if (data_hexload_len != 2) {
                            report_errorf(cookie, "Write data register count mismatch");
                            release_client();
                            return;
                        }

                        values[i] = (values[i] & masks[0]) | (masks[1] & ~masks[0]);
                    }

                    TFModbusTCPFunctionCode step2_function_code;

                    if (config_function_code == ModbusFunctionCode::ReadMaskWriteSingleRegister) {
                        step2_function_code = TFModbusTCPFunctionCode::WriteSingleRegister;
                    }
                    else {
                        step2_function_code = TFModbusTCPFunctionCode::WriteMultipleRegisters;
                    }

                    static_cast<TFModbusTCPSharedClient *>(this->shared_client)->transact(device_address, step2_function_code, start_address, data_count, buffer, timeout,
                    [this, cookie](TFModbusTCPClientTransactionResult step2_result, const char *step2_error_message) {
                        if (step2_result != TFModbusTCPClientTransactionResult::Success) {
                            report_errorf(cookie, "Transaction (step 2) failed: %s (%d)%s%s",
                                          get_tf_modbus_tcp_client_transaction_result_name(step2_result),
                                          static_cast<int>(step2_result),
                                          step2_error_message != nullptr ? " / " : "",
                                          step2_error_message != nullptr ? step2_error_message : "");

                            release_client();
                            return;
                        }

                        report_result(cookie, 0, nullptr, false, false);
                        release_client();
                    });
                }
                else {
                    report_result(cookie, data_count, buffer, hexdump_coils, hexdump_registers);
                    release_client();
                }
            });
        },
        [this](TFGenericTCPClientDisconnectReason reason, int error_number, TFGenericTCPSharedClient *shared_client_, TFGenericTCPClientPoolShareLevel share_level) {
            shared_client->remove_transfer_hook(transfer_hook);
            transfer_hook = nullptr;

            shared_client = nullptr;

            free(buffer);
            buffer = nullptr;
        });
    }, true);
}

void ModbusTCPDebug::release_client()
{
    task_scheduler.scheduleOnce([this]() {
        if (shared_client != nullptr) {
            modbus_tcp_client.get_pool()->release(shared_client);
        }
    });
}
