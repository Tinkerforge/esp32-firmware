# cm_modbus_tcp: Third-party chargers for the charge manager

This module lets the charge manager control chargers that are not WARP Chargers
via Modbus/TCP. It currently supports the KEBA KeContact P30 (c-series and
x-series) and, untested on hardware, the KeContact P40.

See https://github.com/Tinkerforge/esp32-firmware/issues/425


## How it works

- `KebaClient` (`keba_client.*`) polls the registers of one charger and writes
  the current limit, the enable state, the failsafe settings and the phase
  switch request. `keba_protocol.*` holds the register table and conversions.
- `CMModbusTCP` (`cm_modbus_tcp.*`) translates the values of a charger into the
  `cm_state_v1/v2/v3` packets that a WARP Charger would send, and translates the
  allocation of the charge manager into commands for the charger.
- The charge manager asks this module for every configured charger host. A
  charger whose host is configured here is controlled via Modbus/TCP instead of
  `cm_networking`. The current allocator itself is unchanged.

A charger that is configured here but not added to the charge manager is only
read. All values are available as `cm_modbus_tcp/state` (HTTP, WebSocket, MQTT).


## Registers used (KEBA)

| Register | Access | Use |
|---|---|---|
| 1000, 1004, 1006 | read | charging state, cable state, error code |
| 1008–1012, 1020, 1040–1046 | read | currents, power, voltages, power factor |
| 1036, 1502 | read | total energy, energy of the session |
| 1014, 1016, 1018 | read | serial number, product, firmware |
| 1100, 1110 | read | present current limit, maximum supported current |
| 1500 | read | RFID card of the session |
| 1550, 1552 | read | phase switch source and state |
| 1600, 1602 | read | failsafe current and timeout |
| 5004 | write | current limit, rewritten periodically as failsafe keep-alive |
| 5014 | write | enable/disable (P30) |
| 5016, 5018 | write | failsafe current and timeout |
| 5052 | write | phase switch request |

Register 5020 (persist failsafe settings) is never written.


## Behaviour found on real hardware

Tested with a KeContact P30 x-series (KC-P30ES2400G2-L0R-VF, firmware package
1.19.9, charge controller 3.10.80), charging a three-phase 11 kW vehicle.

- **Writing 0 to 5004 does not suspend the charge.** The write is acknowledged,
  but the charger keeps charging with the previous limit and 1100 is unchanged.
  The Modbus documentation (V1.10) describes 0 as "suspend"; this firmware does
  not behave that way. Only writing 0 to 5014 suspends: the charging state
  becomes 5 and 1100 reads 0. The client therefore writes 5014 whenever the
  limit changes between zero and non-zero.
- **Rewriting 5004 keeps the failsafe from triggering**, as documented.
- **The failsafe works**: without updates the charger suspends after the
  configured timeout and can be resumed afterwards without user interaction.
- **Charging states**: not authorized with a vehicle plugged in is state 1 with
  1100 = 0. Suspended by Modbus is state 5. A vehicle that stops by itself
  (charge limit reached) is state 2 with the current limit still offered.
- **A phase switch request is accepted without a contactor being installed.**
  1552 then reports one phase while all three phases carry current. The module
  detects this (one phase reported, more than one phase carrying current for
  20 s) and handles the charger as three-phase only until the next reboot.
- **A phase switch request within the cool-down of the charger (5 minutes on
  the P30) is acknowledged but ignored.** The client keeps track of the
  cool-down, but does not know it after a reboot of this device. A request that
  has no effect within 25 s is repeated after the cool-down.
- The RFID register stays empty for sessions that were authorized remotely.
- The charger accepts only one Modbus/TCP client at a time.


## Hardware test results

| Test | Result |
|---|---|
| Read all values (power, currents, voltages, energy, states, identity) | OK |
| Publish state via HTTP and MQTT | OK |
| Take over a suspended charger and start charging at 6 A | OK |
| Raise limit to the maximum (20 A, 11 kW) | OK |
| Lower limit to 6 A while charging | OK |
| Suspend a running charge | OK (after switching to 5014) |
| Start in suspended state, no charge manager error | OK |
| Failsafe keep-alive over several minutes | OK |
| Failsafe triggers when the Energy Manager is gone | OK |
| Reboot of the Energy Manager while charging | OK, see below |
| Vehicle full: reported as "car stopped charging" after 30 s | OK |
| Unreachable WARP Charger next to the KEBA in the same charge manager | OK, no interference |
| Phase switch request ignored during the cool-down after a reboot | OK, repeated after the cool-down |
| Phase switching with a contactor | not tested, no contactor installed |
| RFID authorization at the charger | not tested |
| KeContact P40 | not tested, no hardware |

Rebooting the Energy Manager left the charger without updates for 30 s. With
a failsafe timeout of 30 s the failsafe triggered and the charge was
interrupted for about 70 s before it resumed by itself. The default timeout is
therefore 60 s.


## Known limitations

- The KeContact P40 code paths are implemented from the programmer's guide and
  only tested against the simulator.
- Authorization is left to the charger. The central authorization of the
  charge manager is not supported.
- According to KEBA, disabling the charger via 5014 does not interrupt a
  session that was authorized locally via RFID. Not verified.
- Chargers are matched to charge manager entries by comparing the host
  strings. The port is not part of the comparison.
- The charger is not registered as a meter in the `meters` module.


## Tests

`tests/keba_simulator.py` simulates a P30 or P40, including the behaviour found
on real hardware. `tests/host/run.sh` builds the unmodified `KebaClient` for
the host and runs all scenarios against the simulator:

    software/src/modules/cm_modbus_tcp/tests/host/run.sh

PlatformIO has to have fetched the libraries of one environment before, because
the script uses its copy of TFTools.
