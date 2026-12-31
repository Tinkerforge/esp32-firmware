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

#include "keba_client.h"

#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "tools.h"

#include "gcc_warnings.h"

#define printfln_client(fmt, ...) printfln_prefixed(event_log_prefix_override, event_log_prefix_override_len, "%s" fmt, event_log_message_prefix __VA_OPT__(,) __VA_ARGS__)

// The charger wants registers to be read one at a time and not more often than every 0.5 s per register.
// One read every 100 ms with eight registers per cycle keeps each register above that.
static constexpr millis_t TICK_INTERVAL = 100_ms;
static constexpr micros_t TRANSACTION_TIMEOUT = 2_s;

// Slowly changing registers that are read per poll cycle, round-robin.
static constexpr size_t SLOW_REGISTERS_PER_CYCLE = 2;

static constexpr micros_t STATIC_READ_INTERVAL = 5_min;
static constexpr micros_t FRESH_TIMEOUT = 10_s;

// The charger wants at least 5 s between writes. Reductions of the current limit are written immediately anyway.
static constexpr micros_t CURRENT_WRITE_MIN_INTERVAL = 5_s;
static constexpr micros_t CURRENT_KEEPALIVE_MIN = 5_s;
static constexpr micros_t CURRENT_KEEPALIVE_MAX = 30_s;

// P30: A phase switch request within 5 minutes after the last one is silently ignored by the charger.
static constexpr micros_t PHASE_SWITCH_COOLDOWN_P30 = 5_min + 10_s;
static constexpr micros_t PHASE_SWITCH_COOLDOWN_P40 = 1_min;
// Has to be shorter than the time after which the charge manager considers a charger
// that did not switch to the allocated phases as not reacting.
static constexpr micros_t PHASE_SWITCH_TIMEOUT = 25_s;

static constexpr uint32_t MAX_CONSECUTIVE_ERRORS = 5;
static constexpr uint32_t MAX_INCOMPLETE_CYCLES = 3;

enum class Group : uint8_t {
    Fast,   // Every poll cycle
    Slow,   // Round-robin, SLOW_REGISTERS_PER_CYCLE per poll cycle
    Static, // After connecting and every STATIC_READ_INTERVAL
};

static constexpr uint8_t MODEL_P30 = 1u << 0;
static constexpr uint8_t MODEL_P40 = 1u << 1;
static constexpr uint8_t MODEL_ALL = MODEL_P30 | MODEL_P40;

struct RegisterSpec {
    uint16_t address;
    Group group;
    uint8_t models;
};

// Has to be in the same order as KebaValue.
static constexpr RegisterSpec register_table[KEBA_VALUE_COUNT] = {
    {keba::reg::ChargingState,       Group::Fast,   MODEL_ALL},
    {keba::reg::CableState,          Group::Fast,   MODEL_ALL},
    {keba::reg::CurrentL1,           Group::Fast,   MODEL_ALL},
    {keba::reg::CurrentL2,           Group::Fast,   MODEL_ALL},
    {keba::reg::CurrentL3,           Group::Fast,   MODEL_ALL},
    {keba::reg::ActivePower,         Group::Fast,   MODEL_ALL},
    {keba::reg::MaxChargingCurrent,  Group::Fast,   MODEL_ALL},
    {keba::reg::MaxSupportedCurrent, Group::Fast,   MODEL_ALL},

    {keba::reg::ErrorCode,           Group::Slow,   MODEL_ALL},
    {keba::reg::TotalEnergy,         Group::Slow,   MODEL_ALL},
    {keba::reg::VoltageL1,           Group::Slow,   MODEL_ALL},
    {keba::reg::VoltageL2,           Group::Slow,   MODEL_ALL},
    {keba::reg::VoltageL3,           Group::Slow,   MODEL_ALL},
    {keba::reg::PowerFactor,         Group::Slow,   MODEL_ALL},
    {keba::reg::RFIDCard,            Group::Slow,   MODEL_ALL},
    {keba::reg::SessionEnergy,       Group::Slow,   MODEL_ALL},
    {keba::reg::PhaseSwitchState,    Group::Slow,   MODEL_ALL},
    {keba::reg::FastChargingState,   Group::Slow,   MODEL_P40},

    {keba::reg::SerialNumber,        Group::Static, MODEL_ALL},
    {keba::reg::Product,             Group::Static, MODEL_ALL},
    {keba::reg::Firmware,            Group::Static, MODEL_ALL},
    {keba::reg::PhaseSwitchSource,   Group::Static, MODEL_ALL},
    {keba::reg::FailsafeCurrent,     Group::Static, MODEL_ALL},
    {keba::reg::FailsafeTimeout,     Group::Static, MODEL_ALL},
};

static constexpr size_t FAST_BEGIN   = static_cast<size_t>(KebaValue::ChargingState);
static constexpr size_t SLOW_BEGIN   = static_cast<size_t>(KebaValue::ErrorCode);
static constexpr size_t STATIC_BEGIN = static_cast<size_t>(KebaValue::SerialNumber);
static constexpr size_t SLOW_COUNT   = STATIC_BEGIN - SLOW_BEGIN;

static_assert(register_table[SLOW_BEGIN - 1].group == Group::Fast);
static_assert(register_table[SLOW_BEGIN].group == Group::Slow);
static_assert(register_table[STATIC_BEGIN - 1].group == Group::Slow);
static_assert(register_table[STATIC_BEGIN].group == Group::Static);
static_assert(KEBA_VALUE_COUNT <= 32, "valid_mask and unsupported_mask are 32 bit wide");

KebaClient::KebaClient(uint8_t index_, const char *event_log_message_prefix_, TFModbusTCPClientPool *pool_) :
    GenericTCPClientPoolConnector(EVENT_LOG_PREFIX, event_log_message_prefix_, pool_),
    index(index_),
    update_callback()
{
}

KebaClient::~KebaClient()
{
    stop();
}

void KebaClient::setup(const char *host_, uint16_t port_, uint8_t device_address_, keba::Model model_)
{
    host = host_;
    port = port_;
    device_address = device_address_;
    model = model_;
}

void KebaClient::start()
{
    if (tick_task_id == 0) {
        tick_task_id = task_scheduler.scheduleWithFixedDelay([this]() {
            this->tick();
        }, TICK_INTERVAL, TICK_INTERVAL);
    }

    start_connection();
}

void KebaClient::stop()
{
    if (tick_task_id != 0) {
        task_scheduler.cancel(tick_task_id);
        tick_task_id = 0;
    }

    stop_connection();
}

bool KebaClient::is_fresh() const
{
    return connected && complete_data && !deadline_elapsed(last_complete_cycle + FRESH_TIMEOUT);
}

void KebaClient::connect_callback(TFGenericTCPClientConnectResult result, TFGenericTCPClientPoolShareLevel /*share_level*/)
{
    if (result != TFGenericTCPClientConnectResult::Connected) {
        return;
    }

    connected = true;
    transaction_pending = false;
    complete_data = false;
    first_cycle = true;

    static_pos = STATIC_BEGIN;
    cycle_pos = FAST_BEGIN;
    slow_pos = 0;
    slow_done_this_cycle = 0;
    static_due = true;
    cycle_had_error = false;

    valid_mask = 0;
    unsupported_mask = 0;
    consecutive_errors = 0;
    incomplete_cycles = 0;
    last_successful_transaction = now_us();

    // The charger might have been rebooted: Write everything again.
    written_current = UINT16_MAX;
    written_enable = UINT8_MAX;
    enable_unsupported = false;
    phase_switch_pending = false;
    failsafe_timeout_due = failsafe_timeout != 0;
    failsafe_current_due = failsafe_timeout != 0;
}

void KebaClient::disconnect_callback(TFGenericTCPClientDisconnectReason /*reason*/, TFGenericTCPClientPoolShareLevel /*share_level*/)
{
    connected = false;
    transaction_pending = false;
    complete_data = false;
    phase_switch_pending = false;
}

bool KebaClient::pollable(size_t i) const
{
    const uint8_t model_bit = model == keba::Model::P40 ? MODEL_P40 : MODEL_P30;

    return (register_table[i].models & model_bit) != 0 && (unsupported_mask & (1u << i)) == 0;
}

bool KebaClient::next_read_index(size_t *next)
{
    if (static_due) {
        while (static_pos < KEBA_VALUE_COUNT) {
            const size_t i = static_pos++;

            if (pollable(i)) {
                *next = i;
                return true;
            }
        }

        static_due = false;
        last_static_read = now_us();
    }

    while (cycle_pos < SLOW_BEGIN) {
        const size_t i = cycle_pos++;

        if (pollable(i)) {
            *next = i;
            return true;
        }
    }

    const size_t slow_limit = first_cycle ? SLOW_COUNT : SLOW_REGISTERS_PER_CYCLE;

    while (slow_done_this_cycle < slow_limit) {
        const size_t i = SLOW_BEGIN + slow_pos;

        slow_pos = (slow_pos + 1) % SLOW_COUNT;
        ++slow_done_this_cycle;

        if (pollable(i)) {
            *next = i;
            return true;
        }
    }

    return false;
}

void KebaClient::tick()
{
    if (!connected || transaction_pending) {
        return;
    }

    if (shared_client == nullptr || shared_client->get_connection_status() != TFGenericTCPClientConnectionStatus::Connected) {
        return;
    }

    const WriteKind write_kind = control_enabled ? next_write() : WriteKind::None;

    if (write_kind != WriteKind::None) {
        start_write(write_kind);
        return;
    }

    size_t next;

    if (next_read_index(&next)) {
        start_read(next);
    }
    else {
        cycle_done();
    }
}

void KebaClient::start_read(size_t i)
{
    transaction_pending = true;

    static_cast<TFModbusTCPSharedClient *>(shared_client)->transact(device_address,
                                                                    TFModbusTCPFunctionCode::ReadHoldingRegisters,
                                                                    register_table[i].address,
                                                                    2,
                                                                    read_buffer,
                                                                    TRANSACTION_TIMEOUT,
    [this, i](TFModbusTCPClientTransactionResult result, const char *error_message) {
        this->read_done(i, result, error_message);
    });
}

void KebaClient::read_done(size_t i, TFModbusTCPClientTransactionResult result, const char *error_message)
{
    transaction_pending = false;

    if (result == TFModbusTCPClientTransactionResult::ModbusIllegalDataAddress
     || result == TFModbusTCPClientTransactionResult::ModbusIllegalFunction) {
        // Not every firmware version knows every register, and some have to be enabled in the charger first (RFID).
        logger.printfln_client("Register %u is not available, will not read it again until reconnecting", register_table[i].address);

        unsupported_mask |= 1u << i;
        valid_mask &= ~(1u << i);
        last_successful_transaction = now_us();
        consecutive_errors = 0;
        return;
    }

    if (result != TFModbusTCPClientTransactionResult::Success) {
        ++read_error_count;
        cycle_had_error = true;

        if (consecutive_errors == 0) {
            logger.printfln_client("Reading register %u failed: %s (%d)%s%s",
                                   register_table[i].address,
                                   get_tf_modbus_tcp_client_transaction_result_name(result),
                                   static_cast<int>(result),
                                   error_message != nullptr ? " / " : "",
                                   error_message != nullptr ? error_message : "");
        }

        handle_transaction_error(result);
        return;
    }

    consecutive_errors = 0;
    last_successful_transaction = now_us();

    values[i] = keba::u32_from_registers(read_buffer);
    valid_mask |= 1u << i;

    if (static_cast<KebaValue>(i) == KebaValue::PhaseSwitchState && phase_switch_pending) {
        if (keba::phases_from_phase_switch_state(model, values[i]) == pending_phases) {
            phase_switch_pending = false;

            // The P30 x-series is known to forget the external enable shortly after switching phases.
            written_enable = UINT8_MAX;
            written_current = UINT16_MAX;
        }
    }
}

void KebaClient::cycle_done()
{
    const bool had_error = cycle_had_error;

    cycle_pos = FAST_BEGIN;
    slow_done_this_cycle = 0;
    cycle_had_error = false;
    first_cycle = false;

    if (deadline_elapsed(last_static_read + STATIC_READ_INTERVAL)) {
        static_pos = STATIC_BEGIN;
        static_due = true;
    }

    if (phase_switch_pending && deadline_elapsed(last_phase_switch_request + PHASE_SWITCH_TIMEOUT)) {
        // Seen with a P30: The charger had been switched shortly before this device was rebooted.
        // The cool-down of the charger was still running, but not known here anymore.
        // The request is repeated after the cool-down, counted from this request.
        logger.printfln_client("Charger did not switch to %u phase(s) within %lu s. It ignores requests during the cool-down after a phase switch. Trying again later.",
                               pending_phases, PHASE_SWITCH_TIMEOUT.to<seconds_t>().as<uint32_t>());
        phase_switch_pending = false;
    }

    if (had_error) {
        // Don't report values of a cycle with holes as fresh. The next cycle starts with the next tick.
        return;
    }

    if (!complete_data) {
        // Every register has to be read once before the values are handed out: A lost response
        // in the first cycle must not leave, for example, the serial number at 0 for minutes.
        for (size_t i = 0; i < KEBA_VALUE_COUNT; ++i) {
            if (!pollable(i) || has_value(static_cast<KebaValue>(i))) {
                continue;
            }

            if (incomplete_cycles < MAX_INCOMPLETE_CYCLES) {
                ++incomplete_cycles;
                static_pos = STATIC_BEGIN;
                static_due = true;
                first_cycle = true;
                return;
            }

            // Don't wait forever for a register that never answers.
            logger.printfln_client("Register %u could not be read, continuing without it", register_table[i].address);
            unsupported_mask |= 1u << i;
        }

        char firmware[16];
        keba::format_firmware(model, get_value(KebaValue::Firmware), firmware, sizeof(firmware));

        logger.printfln_client("Connected to charger with serial %lu, product %lu, firmware %s",
                               get_value(KebaValue::SerialNumber), get_value(KebaValue::Product), firmware);

        if (has_value(KebaValue::Product) && !keba::product_matches_model(model, get_value(KebaValue::Product))) {
            logger.printfln_client("Product code %lu does not look like the configured charger model. Continuing anyway.", get_value(KebaValue::Product));
        }
    }

    complete_data = true;
    last_complete_cycle = now_us();
    ++cycle_count;

    if (update_callback) {
        update_callback();
    }
}

void KebaClient::handle_transaction_error(TFModbusTCPClientTransactionResult /*result*/)
{
    ++consecutive_errors;

    if (consecutive_errors < MAX_CONSECUTIVE_ERRORS) {
        return;
    }

    logger.printfln_client("%lu transactions failed in a row, reconnecting to %s:%u", consecutive_errors, host.c_str(), port);

    consecutive_errors = 0;
    connected = false;
    complete_data = false;

    // We are inside a callback of the Modbus client here: Reconnecting has to be done from the main task.
    task_scheduler.scheduleOnce([this]() {
        // If the connection is already gone the connector reconnects on its own.
        // Forcing a reconnect then would cancel that and never connect again.
        if (shared_client != nullptr) {
            this->force_reconnect();
        }
    });
}

void KebaClient::set_control_enabled(bool enabled)
{
    if (enabled && !control_enabled) {
        written_current = UINT16_MAX;
        written_enable = UINT8_MAX;
        failsafe_timeout_due = failsafe_timeout != 0;
        failsafe_current_due = failsafe_timeout != 0;
    }

    control_enabled = enabled;
}

void KebaClient::set_current(uint16_t current_ma)
{
    requested_current = keba::sanitize_current(model, current_ma);
    current_requested = true;
}

void KebaClient::set_failsafe(uint16_t timeout_s, uint16_t current_ma)
{
    if (timeout_s != 0) {
        timeout_s = std::clamp(timeout_s, keba::FAILSAFE_TIMEOUT_MIN_S, keba::FAILSAFE_TIMEOUT_MAX_S);
    }

    failsafe_timeout = timeout_s;
    failsafe_current = keba::sanitize_current(keba::Model::P40, current_ma); // Failsafe current is limited to 32 A on both models.
    failsafe_timeout_due = failsafe_timeout != 0;
    failsafe_current_due = failsafe_timeout != 0;
}

bool KebaClient::phase_switch_supported() const
{
    return has_value(KebaValue::PhaseSwitchSource)
        && has_value(KebaValue::PhaseSwitchState)
        && keba::phase_switch_available(get_value(KebaValue::PhaseSwitchSource))
        && keba::phases_from_phase_switch_state(model, get_value(KebaValue::PhaseSwitchState)) != 0;
}

uint8_t KebaClient::get_phases() const
{
    if (!phase_switch_supported()) {
        return 3;
    }

    return keba::phases_from_phase_switch_state(model, get_value(KebaValue::PhaseSwitchState));
}

bool KebaClient::can_switch_phases_now() const
{
    if (!phase_switch_supported()) {
        return false;
    }

    // Still report "can switch" while a switch is running: The charge manager would
    // otherwise assume that the charger is stuck on the phases it currently reports.
    return phase_switch_pending || phase_switch_cooldown_elapsed();
}

bool KebaClient::phase_switch_cooldown_elapsed() const
{
    if (!phase_switch_requested_once) {
        return true;
    }

    const micros_t cooldown = model == keba::Model::P40 ? PHASE_SWITCH_COOLDOWN_P40 : PHASE_SWITCH_COOLDOWN_P30;

    return deadline_elapsed(last_phase_switch_request + cooldown);
}

void KebaClient::set_phases(uint8_t phases)
{
    if (phases != 1 && phases != 3) {
        return;
    }

    requested_phases = phases;
}

bool KebaClient::phase_write_due() const
{
    return requested_phases != 0
        && requested_phases != get_phases()
        && phase_switch_supported()
        && !phase_switch_pending
        && phase_switch_cooldown_elapsed();
}

uint16_t KebaClient::current_to_write() const
{
    // The allocated current belongs to the allocated number of phases. Don't raise the limit
    // before the charger has switched: 18 A meant for one phase must not be drawn on three phases.
    const bool phases_differ = requested_phases != 0
                            && phase_switch_supported()
                            && requested_phases != get_phases();

    if (phases_differ && written_current != UINT16_MAX) {
        return std::min(requested_current, written_current);
    }

    return requested_current;
}

micros_t KebaClient::current_keepalive_interval() const
{
    // The failsafe timer of the P30 is only reset by writing the current limit. Use a third of
    // the timeout that is active in the charger, so that two lost writes in a row are tolerated.
    uint32_t timeout_s = failsafe_timeout;

    if (timeout_s == 0 && has_value(KebaValue::FailsafeTimeout)) {
        timeout_s = get_value(KebaValue::FailsafeTimeout);
    }

    if (timeout_s == 0) {
        // No failsafe: Still rewrite regularly, the charger forgets the limit when it reboots.
        return CURRENT_KEEPALIVE_MAX;
    }

    const micros_t interval = seconds_t{timeout_s / 3};

    return std::clamp(interval, CURRENT_KEEPALIVE_MIN, CURRENT_KEEPALIVE_MAX);
}

uint8_t KebaClient::enable_to_write() const
{
    // Known P30 firmwares (seen with 3.10.80) accept a current limit of 0, but keep charging with the
    // previous limit. Only disabling the charger suspends the charge. This is also what makes the
    // charger report a current limit of 0.
    return written_current == 0 ? 0 : 1;
}

bool KebaClient::enable_write_due() const
{
    return model == keba::Model::P30
        && !enable_unsupported
        && written_current != UINT16_MAX
        && written_enable != enable_to_write();
}

KebaClient::WriteKind KebaClient::next_write()
{
    if (!current_requested) {
        return WriteKind::None;
    }

    if (deadline_elapsed(current_write_blocked_until)) {
        const uint16_t current = current_to_write();

        if (written_current == UINT16_MAX || current < written_current) {
            // Never written or the limit was lowered: Don't wait.
            return WriteKind::Current;
        }

        if (current != written_current && deadline_elapsed(last_current_write + CURRENT_WRITE_MIN_INTERVAL)) {
            return WriteKind::Current;
        }

        if (deadline_elapsed(last_current_write + current_keepalive_interval())) {
            return WriteKind::Current;
        }
    }

    if (written_current == UINT16_MAX) {
        // Nothing else is written before the current limit is in place.
        return WriteKind::None;
    }

    if (!deadline_elapsed(setup_write_blocked_until)) {
        return WriteKind::None;
    }

    if (enable_write_due()) {
        return WriteKind::Enable;
    }

    if (failsafe_current_due) {
        return WriteKind::FailsafeCurrent;
    }

    if (failsafe_timeout_due) {
        return WriteKind::FailsafeTimeout;
    }

    if (phase_write_due()) {
        return WriteKind::Phases;
    }

    return WriteKind::None;
}

void KebaClient::start_write(WriteKind kind)
{
    uint16_t address;
    uint16_t value;

    switch (kind) {
        case WriteKind::Current:
            address = keba::reg::SetChargingCurrent;
            value = current_to_write();
            break;

        case WriteKind::Enable:
            address = keba::reg::SetEnable;
            value = enable_to_write();
            break;

        case WriteKind::Phases:
            address = keba::reg::TriggerPhaseSwitch;
            value = keba::phase_switch_trigger_value(requested_phases);
            break;

        case WriteKind::FailsafeCurrent:
            address = keba::reg::SetFailsafeCurrent;
            value = failsafe_current;
            break;

        case WriteKind::FailsafeTimeout:
            address = keba::reg::SetFailsafeTimeout;
            value = failsafe_timeout;
            break;

        case WriteKind::None:
        default:
            return;
    }

    transaction_pending = true;
    write_buffer = value;

    if (kind == WriteKind::Phases) {
        pending_phases = requested_phases;
    }

    static_cast<TFModbusTCPSharedClient *>(shared_client)->transact(device_address,
                                                                    TFModbusTCPFunctionCode::WriteSingleRegister,
                                                                    address,
                                                                    1,
                                                                    &write_buffer,
                                                                    TRANSACTION_TIMEOUT,
    [this, kind, value](TFModbusTCPClientTransactionResult result, const char *error_message) {
        this->write_done(kind, value, result, error_message);
    });
}

void KebaClient::write_done(WriteKind kind, uint16_t value, TFModbusTCPClientTransactionResult result, const char *error_message)
{
    transaction_pending = false;

    const micros_t now = now_us();

    if (result != TFModbusTCPClientTransactionResult::Success) {
        ++write_error_count;

        logger.printfln_client("Writing %u (kind %u) failed: %s (%d)%s%s",
                               value,
                               static_cast<unsigned>(kind),
                               get_tf_modbus_tcp_client_transaction_result_name(result),
                               static_cast<int>(result),
                               error_message != nullptr ? " / " : "",
                               error_message != nullptr ? error_message : "");

        if (kind != WriteKind::Current) {
            // Don't retry with every tick: That would starve the reads.
            setup_write_blocked_until = now + CURRENT_WRITE_MIN_INTERVAL;
        }

        const bool rejected = result == TFModbusTCPClientTransactionResult::ModbusIllegalDataAddress
                           || result == TFModbusTCPClientTransactionResult::ModbusIllegalFunction
                           || result == TFModbusTCPClientTransactionResult::ModbusIllegalDataValue;

        switch (kind) {
            case WriteKind::Current:
                // Retry, but not with every tick.
                current_write_blocked_until = now + CURRENT_WRITE_MIN_INTERVAL;

                if (!rejected) {
                    // The charger might have applied the value even though we did not see the response.
                    // Forget what was written, so that a following reduction is not skipped.
                    written_current = UINT16_MAX;
                }
                break;

            case WriteKind::Enable:
                if (rejected) {
                    // Don't retry forever if the charger does not know the register.
                    enable_unsupported = true;
                }
                else {
                    // The charger might have applied the value even though we did not see the response.
                    written_enable = UINT8_MAX;
                }
                break;

            case WriteKind::FailsafeCurrent:
                failsafe_current_due = !rejected;
                break;

            case WriteKind::FailsafeTimeout:
                failsafe_timeout_due = !rejected;
                break;

            case WriteKind::Phases:
                // Don't hammer the charger: Treat as requested, the cool-down applies.
                phase_switch_requested_once = true;
                last_phase_switch_request = now;
                break;

            case WriteKind::None:
            default:
                break;
        }

        if (!rejected) {
            handle_transaction_error(result);
        }

        return;
    }

    consecutive_errors = 0;
    last_successful_transaction = now;

    switch (kind) {
        case WriteKind::Current:
            written_current = value;
            last_current_write = now;
            break;

        case WriteKind::Enable:
            written_enable = static_cast<uint8_t>(value);
            break;

        case WriteKind::FailsafeCurrent:
            failsafe_current_due = false;
            break;

        case WriteKind::FailsafeTimeout:
            failsafe_timeout_due = false;
            break;

        case WriteKind::Phases:
            phase_switch_requested_once = true;
            phase_switch_pending = true;
            last_phase_switch_request = now;
            logger.printfln_client("Requested switch to %u phase(s)", requested_phases);
            break;

        case WriteKind::None:
        default:
            break;
    }
}
