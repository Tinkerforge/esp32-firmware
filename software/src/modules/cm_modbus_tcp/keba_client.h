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

#pragma once

#include <functional>
#include <stdint.h>
#include <TFModbusTCPClient.h>
#include <TFModbusTCPClientPool.h>

#include "keba_protocol.h"
#include "modules/network_lib/generic_tcp_client_pool_connector.h"
#include "TFTools/Micros.h"

#if defined(__GNUC__)
    #pragma GCC diagnostic push
    #pragma GCC diagnostic ignored "-Weffc++"
#endif

// Indices into KebaClient::values. Keep in sync with the register table in keba_client.cpp.
enum class KebaValue : uint8_t {
    ChargingState,
    CableState,
    CurrentL1,
    CurrentL2,
    CurrentL3,
    ActivePower,
    MaxChargingCurrent,
    MaxSupportedCurrent,

    ErrorCode,
    TotalEnergy,
    VoltageL1,
    VoltageL2,
    VoltageL3,
    PowerFactor,
    RFIDCard,
    SessionEnergy,
    PhaseSwitchState,
    FastChargingState,

    SerialNumber,
    Product,
    Firmware,
    PhaseSwitchSource,
    FailsafeCurrent,
    FailsafeTimeout,

    _count,
};

constexpr size_t KEBA_VALUE_COUNT = static_cast<size_t>(KebaValue::_count);

// Talks to one KEBA KeContact P30/P40 via Modbus TCP: Polls the readable registers one at a time
// and, only if control is enabled, writes the current limit, the phase switch and the failsafe settings.
class KebaClient final : protected GenericTCPClientPoolConnector
{
public:
    KebaClient(uint8_t index, const char *event_log_message_prefix, TFModbusTCPClientPool *pool);
    ~KebaClient() override;

    void setup(const char *host, uint16_t port, uint8_t device_address, keba::Model model);
    void start();
    void stop();

    // Called after every completed poll cycle, i.e. about once per second while connected.
    void set_update_callback(std::function<void()> &&callback) {update_callback = std::move(callback);}

    keba::Model get_model() const {return model;}
    bool is_connected() const {return connected;}

    // True once every supported register was read at least once since the last (re)connect.
    bool has_complete_data() const {return complete_data;}

    // True if the last complete poll cycle is recent enough to trust the values.
    bool is_fresh() const;

    bool has_value(KebaValue value) const {return (valid_mask & (1u << static_cast<uint32_t>(value))) != 0;}
    uint32_t get_value(KebaValue value) const {return values[static_cast<size_t>(value)];}

    micros_t get_last_complete_cycle() const {return last_complete_cycle;}
    uint32_t get_cycle_count() const {return cycle_count;}
    uint32_t get_read_error_count() const {return read_error_count;}
    uint32_t get_write_error_count() const {return write_error_count;}

    // Nothing is ever written to the charger while control is disabled.
    void set_control_enabled(bool enabled);
    bool get_control_enabled() const {return control_enabled;}

    // Current limit in mA. 0 suspends charging. Only effective with control enabled.
    void set_current(uint16_t current_ma);
    uint16_t get_requested_current() const {return requested_current;}
    bool has_requested_current() const {return current_requested;}
    // Last current limit the charger acknowledged, UINT16_MAX if nothing was written yet.
    uint16_t get_written_current() const {return written_current;}

    // Requests 1 or 3 phases. Only effective with control enabled and if the charger allows phase switching via Modbus.
    void set_phases(uint8_t phases);
    bool phase_switch_supported() const;
    // Phases the charger currently uses (1 or 3). 3 if the charger can't report it.
    uint8_t get_phases() const;
    // True from requesting a phase switch until the charger reports the requested state (or the request timed out).
    bool is_switching_phases() const {return phase_switch_pending;}
    // True if the charger would currently accept a phase switch request (cool-down elapsed).
    bool can_switch_phases_now() const;

    // Failsafe timeout in seconds and current in mA to configure on (re)connect. Timeout 0 leaves the charger's settings alone.
    void set_failsafe(uint16_t timeout_s, uint16_t current_ma);

private:
    enum class WriteKind : uint8_t {
        None,
        Current,
        Enable,
        Phases,
        FailsafeCurrent,
        FailsafeTimeout,
    };

    void connect_callback(TFGenericTCPClientConnectResult result, TFGenericTCPClientPoolShareLevel share_level) override;
    void disconnect_callback(TFGenericTCPClientDisconnectReason reason, TFGenericTCPClientPoolShareLevel share_level) override;

    void tick();
    bool pollable(size_t index) const;
    bool phase_write_due() const;
    bool phase_switch_cooldown_elapsed() const;
    uint16_t current_to_write() const;
    bool next_read_index(size_t *index);
    void start_read(size_t index);
    void read_done(size_t index, TFModbusTCPClientTransactionResult result, const char *error_message);
    void cycle_done();

    uint8_t enable_to_write() const;
    bool enable_write_due() const;
    WriteKind next_write();
    void start_write(WriteKind kind);
    void write_done(WriteKind kind, uint16_t value, TFModbusTCPClientTransactionResult result, const char *error_message);
    micros_t current_keepalive_interval() const;

    void handle_transaction_error(TFModbusTCPClientTransactionResult result);

    uint8_t index;
    uint8_t device_address = 255;
    keba::Model model = keba::Model::P30;

    std::function<void()> update_callback;
    uint64_t tick_task_id = 0;

    bool connected = false;
    bool transaction_pending = false;
    bool complete_data = false;
    bool first_cycle = true;

    // Cycle position: First all due registers of the "every cycle" group, then some of the "slow" group.
    size_t static_pos = 0;
    size_t cycle_pos = 0;
    size_t slow_pos = 0;
    size_t slow_done_this_cycle = 0;
    bool static_due = true;
    bool cycle_had_error = false;
    micros_t last_static_read = 0_us;

    uint16_t read_buffer[2] = {0, 0};
    uint16_t write_buffer = 0;

    uint32_t values[KEBA_VALUE_COUNT] = {};
    uint32_t valid_mask = 0;
    // Registers the charger rejected with "illegal data address". Not polled again until the next reconnect.
    uint32_t unsupported_mask = 0;

    micros_t last_complete_cycle = 0_us;
    micros_t last_successful_transaction = 0_us;
    uint32_t cycle_count = 0;
    uint32_t read_error_count = 0;
    uint32_t write_error_count = 0;
    uint32_t consecutive_errors = 0;
    uint32_t incomplete_cycles = 0;

    bool control_enabled = false;

    // False until set_current was called: Don't write a current limit that nobody asked for.
    bool current_requested = false;
    uint16_t requested_current = 0;
    uint16_t written_current = UINT16_MAX;
    micros_t last_current_write = 0_us;
    // After a failed write: Don't retry before this.
    micros_t current_write_blocked_until = 0_us;

    // What was written to the enable register of the P30 last. UINT8_MAX if nothing was written or it is not known anymore.
    uint8_t written_enable = UINT8_MAX;
    // The charger rejected the enable register: Don't try again until reconnecting.
    bool enable_unsupported = false;
    // After a failed write of anything but the current limit: Don't retry before this.
    micros_t setup_write_blocked_until = 0_us;
    // Phases that were requested from the charger with the last phase switch write.
    uint8_t pending_phases = 0;

    uint8_t requested_phases = 0; // 0: No request
    bool phase_switch_pending = false;
    bool phase_switch_requested_once = false;
    micros_t last_phase_switch_request = 0_us;

    uint16_t failsafe_timeout = 0;
    uint16_t failsafe_current = 0;
    bool failsafe_timeout_due = false;
    bool failsafe_current_due = false;
};

#if defined(__GNUC__)
    #pragma GCC diagnostic pop
#endif
