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

// Register set and value interpretation of the KEBA KeContact P30 (c-series, x-series)
// and P40 Modbus TCP interface, following
// - KeContact P30 Modbus TCP Programmers Guide V1.10
// - KeContact P40, P40 Pro Modbus TCP Programmers Guide V1.04
//
// This header must stay free of firmware dependencies: It is also compiled on the host by tests/test_keba_protocol.cpp.

#include <math.h>
#include <stddef.h>
#include <stdint.h>

namespace keba {

enum class Model : uint8_t {
    P30 = 0,
    P40 = 1,
};

// All readable registers are UINT32 (two words, high word first) and have to be read one at a time.
namespace reg {
    constexpr uint16_t ChargingState        = 1000;
    constexpr uint16_t CableState           = 1004;
    constexpr uint16_t ErrorCode            = 1006;
    constexpr uint16_t CurrentL1            = 1008; // mA
    constexpr uint16_t CurrentL2            = 1010; // mA
    constexpr uint16_t CurrentL3            = 1012; // mA
    constexpr uint16_t SerialNumber         = 1014;
    constexpr uint16_t Product              = 1016;
    constexpr uint16_t Firmware             = 1018;
    constexpr uint16_t ActivePower          = 1020; // mW
    constexpr uint16_t TotalEnergy          = 1036; // 0.1 Wh
    constexpr uint16_t VoltageL1            = 1040; // V
    constexpr uint16_t VoltageL2            = 1042; // V
    constexpr uint16_t VoltageL3            = 1044; // V
    constexpr uint16_t PowerFactor          = 1046; // 0.1 %
    constexpr uint16_t MaxChargingCurrent   = 1100; // mA
    constexpr uint16_t MaxSupportedCurrent  = 1110; // mA
    constexpr uint16_t FastChargingState    = 1200; // P40 only
    constexpr uint16_t RFIDCard             = 1500;
    constexpr uint16_t SessionEnergy        = 1502; // 0.1 Wh
    constexpr uint16_t PhaseSwitchSource    = 1550;
    constexpr uint16_t PhaseSwitchState     = 1552;
    constexpr uint16_t FailsafeCurrent      = 1600; // mA
    constexpr uint16_t FailsafeTimeout      = 1602; // s

    // Write-only, UINT16, function code 6.
    constexpr uint16_t SetChargingCurrent   = 5004; // mA
    constexpr uint16_t SetEnable            = 5014;
    constexpr uint16_t SetFailsafeCurrent   = 5016; // mA
    constexpr uint16_t SetFailsafeTimeout   = 5018; // s
    constexpr uint16_t SetFailsafePersist   = 5020; // P30 only
    constexpr uint16_t SetPhaseSwitchSource = 5050;
    constexpr uint16_t TriggerPhaseSwitch   = 5052;
}

constexpr uint32_t CHARGING_STATE_STARTUP     = 0;
constexpr uint32_t CHARGING_STATE_NOT_READY   = 1;
constexpr uint32_t CHARGING_STATE_READY       = 2;
constexpr uint32_t CHARGING_STATE_CHARGING    = 3;
constexpr uint32_t CHARGING_STATE_ERROR       = 4;
constexpr uint32_t CHARGING_STATE_SUSPENDED   = 5;

// Bit 2 of the cable state is set if the cable is plugged into a vehicle (values 5 and 7).
constexpr uint32_t CABLE_STATE_VEHICLE_BIT    = 1u << 2;

constexpr uint32_t PHASE_SWITCH_SOURCE_MODBUS = 3;

constexpr uint16_t CURRENT_MIN_MA             = 6000;
constexpr uint16_t CURRENT_MAX_MA_P30         = 63000;
constexpr uint16_t CURRENT_MAX_MA_P40         = 32000;

// The charger accepts 5 s, but the current limit must not be written more often than every 5 s.
// Require enough room for a lost keep-alive.
constexpr uint16_t FAILSAFE_TIMEOUT_MIN_S     = 15;
constexpr uint16_t FAILSAFE_TIMEOUT_MAX_S     = 600;

// Software releases of the P40 below 1.2.1 report the energy registers in Wh instead of 0.1 Wh.
constexpr uint32_t P40_FIRMWARE_ENERGY_FIXED  = 10201;

// Mirrors the charger states used by the charge manager (see cm_state_v1::charger_state).
enum class ChargerState : uint8_t {
    NotConnected     = 0,
    WaitingForCharge = 1,
    ReadyToCharge    = 2,
    Charging         = 3,
    Error            = 4,
};

// Mirrors the IEC 61851 states used by the charge manager (see cm_state_v1::iec61851_state).
enum class IECState : uint8_t {
    A  = 0,
    B  = 1,
    C  = 2,
    D  = 3,
    EF = 4,
};

inline uint32_t u32_from_registers(const uint16_t regs[2])
{
    return (static_cast<uint32_t>(regs[0]) << 16) | static_cast<uint32_t>(regs[1]);
}

inline bool vehicle_connected(uint32_t cable_state)
{
    return (cable_state & CABLE_STATE_VEHICLE_BIT) != 0;
}

inline ChargerState charger_state(uint32_t charging_state, uint32_t cable_state)
{
    // Report errors even without a vehicle: The charge manager must not allocate current to a broken charger.
    if (charging_state == CHARGING_STATE_ERROR) {
        return ChargerState::Error;
    }

    if (!vehicle_connected(cable_state)) {
        return ChargerState::NotConnected;
    }

    switch (charging_state) {
        case CHARGING_STATE_CHARGING:
            return ChargerState::Charging;

        case CHARGING_STATE_READY:
            return ChargerState::ReadyToCharge;

        // Start-up, not ready (for example not authorized) and suspended:
        // A vehicle is connected, but the charger does not offer current.
        default:
            return ChargerState::WaitingForCharge;
    }
}

inline IECState iec_state(uint32_t charging_state, uint32_t cable_state)
{
    switch (charger_state(charging_state, cable_state)) {
        case ChargerState::NotConnected:     return IECState::A;
        case ChargerState::WaitingForCharge: return IECState::B;
        case ChargerState::ReadyToCharge:    return IECState::B;
        case ChargerState::Charging:         return IECState::C;
        case ChargerState::Error:            return IECState::EF;
    }

    return IECState::A;
}

// Returns the number of phases the charger is currently wired to use (1 or 3),
// or 0 if the phase switch state is not one of the documented values.
inline uint8_t phases_from_phase_switch_state(Model model, uint32_t phase_switch_state)
{
    if (model == Model::P40) {
        // P40: 1 = single-phase, 3 = three-phase
        return (phase_switch_state == 1 || phase_switch_state == 3) ? static_cast<uint8_t>(phase_switch_state) : 0;
    }

    // P30: 0 = single-phase (output X2 open), 1 = three-phase (output X2 closed)
    switch (phase_switch_state) {
        case 0:  return 1;
        case 1:  return 3;
        default: return 0;
    }
}

// Value to write to the "trigger phase switch" register. Same for both models: 0 = single-phase, 1 = three-phase.
inline uint16_t phase_switch_trigger_value(uint8_t phases)
{
    return phases == 3 ? 1 : 0;
}

inline bool phase_switch_available(uint32_t phase_switch_source)
{
    return phase_switch_source == PHASE_SWITCH_SOURCE_MODBUS;
}

inline float energy_kwh(Model model, uint32_t firmware, uint32_t raw)
{
    if (model == Model::P40 && firmware != 0 && firmware < P40_FIRMWARE_ENERGY_FIXED) {
        return static_cast<float>(raw) / 1000.0f; // Wh
    }

    return static_cast<float>(raw) / 10000.0f; // 0.1 Wh
}

inline uint16_t max_settable_current(Model model)
{
    return model == Model::P40 ? CURRENT_MAX_MA_P40 : CURRENT_MAX_MA_P30;
}

// Clamps a current limit to a value the charger accepts: 0 suspends charging,
// everything else has to be in [6000, model maximum] mA. Values between 0 and 6000 mA suspend.
inline uint16_t sanitize_current(Model model, uint32_t current_ma)
{
    if (current_ma < CURRENT_MIN_MA) {
        return 0;
    }

    const uint16_t max_current = max_settable_current(model);

    return current_ma > max_current ? max_current : static_cast<uint16_t>(current_ma);
}

// Formats the firmware version register. buf should hold at least 12 bytes.
// P30: hexadecimal, one byte per part (0x30A0D00 -> 3.10.13). P40: decimal, two digits per part (10201 -> 1.2.1).
size_t format_firmware(Model model, uint32_t firmware, char *buf, size_t buf_len);

// True if the product code plausibly belongs to the given model.
// Some variants are known to report 0, so this is only good enough for a warning.
bool product_matches_model(Model model, uint32_t product);

// Metering digit of the product code: 0 = no energy meter. Returns true if unknown.
bool product_has_energy_meter(Model model, uint32_t product);

} // namespace keba
