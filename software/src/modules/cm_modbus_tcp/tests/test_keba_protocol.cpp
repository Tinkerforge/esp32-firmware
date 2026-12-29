// Host test for keba_protocol.{h,cpp}. Build and run from this directory:
//   c++ -std=c++17 -Wall -Wextra -o /tmp/test_keba_protocol test_keba_protocol.cpp ../keba_protocol.cpp && /tmp/test_keba_protocol

#include "../keba_protocol.h"

#include <stdio.h>
#include <string.h>

static int failures = 0;

#define CHECK(cond) do { if (!(cond)) { printf("FAILED %s:%d: %s\n", __FILE__, __LINE__, #cond); ++failures; } } while (0)

using namespace keba;

int main()
{
    // Example from the P30 guide: register 1018 = 00 03 0B 54
    const uint16_t regs[2] = {0x0003, 0x0B54};
    CHECK(u32_from_registers(regs) == 0x00030B54);

    // Cable states: 5 and 7 mean that a vehicle is connected.
    CHECK(!vehicle_connected(0));
    CHECK(!vehicle_connected(1));
    CHECK(!vehicle_connected(3));
    CHECK(vehicle_connected(5));
    CHECK(vehicle_connected(7));

    CHECK(charger_state(CHARGING_STATE_NOT_READY, 0) == ChargerState::NotConnected);
    CHECK(charger_state(CHARGING_STATE_NOT_READY, 3) == ChargerState::NotConnected);
    CHECK(charger_state(CHARGING_STATE_STARTUP, 7) == ChargerState::WaitingForCharge);
    CHECK(charger_state(CHARGING_STATE_NOT_READY, 5) == ChargerState::WaitingForCharge);
    CHECK(charger_state(CHARGING_STATE_SUSPENDED, 7) == ChargerState::WaitingForCharge);
    CHECK(charger_state(CHARGING_STATE_READY, 5) == ChargerState::ReadyToCharge);
    CHECK(charger_state(CHARGING_STATE_CHARGING, 7) == ChargerState::Charging);
    CHECK(charger_state(CHARGING_STATE_ERROR, 7) == ChargerState::Error);
    CHECK(charger_state(CHARGING_STATE_ERROR, 0) == ChargerState::Error);

    CHECK(iec_state(CHARGING_STATE_NOT_READY, 0) == IECState::A);
    CHECK(iec_state(CHARGING_STATE_SUSPENDED, 7) == IECState::B);
    CHECK(iec_state(CHARGING_STATE_READY, 7) == IECState::B);
    CHECK(iec_state(CHARGING_STATE_CHARGING, 7) == IECState::C);
    CHECK(iec_state(CHARGING_STATE_ERROR, 7) == IECState::EF);

    // Phase switch state is encoded differently on P30 and P40.
    CHECK(phases_from_phase_switch_state(Model::P30, 0) == 1);
    CHECK(phases_from_phase_switch_state(Model::P30, 1) == 3);
    CHECK(phases_from_phase_switch_state(Model::P30, 3) == 0);
    CHECK(phases_from_phase_switch_state(Model::P40, 1) == 1);
    CHECK(phases_from_phase_switch_state(Model::P40, 3) == 3);
    CHECK(phases_from_phase_switch_state(Model::P40, 0) == 0);
    CHECK(phase_switch_trigger_value(1) == 0);
    CHECK(phase_switch_trigger_value(3) == 1);
    CHECK(phase_switch_available(3));
    CHECK(!phase_switch_available(0));
    CHECK(!phase_switch_available(1));

    // Guide example: 38101 = 3.8101 kWh
    CHECK(fabsf(energy_kwh(Model::P30, 0x30A2A00, 38101) - 3.8101f) < 0.0001f);
    CHECK(fabsf(energy_kwh(Model::P40, 10201, 38101) - 3.8101f) < 0.0001f);
    // P40 below 1.2.1 reports Wh
    CHECK(fabsf(energy_kwh(Model::P40, 10200, 3810) - 3.81f) < 0.0001f);
    // Unknown firmware: assume the documented unit
    CHECK(fabsf(energy_kwh(Model::P40, 0, 38101) - 3.8101f) < 0.0001f);

    CHECK(sanitize_current(Model::P30, 0) == 0);
    CHECK(sanitize_current(Model::P30, 5999) == 0);
    CHECK(sanitize_current(Model::P30, 6000) == 6000);
    CHECK(sanitize_current(Model::P30, 16000) == 16000);
    CHECK(sanitize_current(Model::P30, 64000) == 63000);
    CHECK(sanitize_current(Model::P40, 64000) == 32000);
    CHECK(sanitize_current(Model::P40, 100000) == 32000);

    char buf[16];

    // Guide example: 50990336 = 0x30A0D00
    format_firmware(Model::P30, 50990336, buf, sizeof(buf));
    CHECK(strcmp(buf, "3.10.13") == 0);
    format_firmware(Model::P40, 10201, buf, sizeof(buf));
    CHECK(strcmp(buf, "1.2.1") == 0);
    format_firmware(Model::P40, 10000, buf, sizeof(buf));
    CHECK(strcmp(buf, "1.0.0") == 0);

    char tiny[4];
    CHECK(format_firmware(Model::P30, 50990336, tiny, sizeof(tiny)) == 3);
    CHECK(tiny[3] == '\0');

    CHECK(product_matches_model(Model::P30, 304111));
    CHECK(!product_matches_model(Model::P30, 4212311));
    CHECK(!product_matches_model(Model::P30, 0));
    CHECK(product_matches_model(Model::P40, 4212311));
    CHECK(!product_matches_model(Model::P40, 304111));

    // P30: fifth digit is the energy meter. P40: fifth digit is metering as well.
    CHECK(product_has_energy_meter(Model::P30, 304111));
    CHECK(!product_has_energy_meter(Model::P30, 304001));
    CHECK(product_has_energy_meter(Model::P40, 4212311));
    CHECK(!product_has_energy_meter(Model::P40, 4212011));
    // Unknown product codes (some variants report 0): assume a meter.
    CHECK(product_has_energy_meter(Model::P30, 0));

    if (failures == 0) {
        printf("All tests passed\n");
    }

    return failures == 0 ? 0 : 1;
}
