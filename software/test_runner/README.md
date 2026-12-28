# Running tests

You can either use the test_runner:
`./test_runner.py 'api/*/*' --host warp2-abcd --brickd warp2-abcd-pi --tty /dev/USB0`
or run a single test file directly:
`cd ../src/modules/api/tests; ./api.py --host warp2-abcd`

Passing
`--brickd` (hostname of a brickd were testbox hardware is attached),
`--host` (hostname of the ESP that is running the firmware to be tested) amd
`--tty` (serial console of that ESP)
is optional. Tests that require testbox hardware, an ESP (to call APIs of) and/or the serial console are skipped automatically.

By default the ESP is factory-reset before each suite with matching tests, followed by a
60-second wait. If the reset or reboot check fails, the suite fails without
running its tests and the runner exits nonzero after reporting results.
Pass `--no-factory-reset` to skip both steps.

Setting a test filter such as `api/*/*` is mandatory for now when using the test runner.
This will be fixed once all tests are ported to be compatible to the runner.
To execute all tests run  `./test_runner.py '*/*/*'` for now

To run tests in an emulator instead of on an ESP, see [Running without hardware](#running-without-hardware).

# Writing tests

Use `run_testsuite(locals(), host_only=True)` for host tests that require no
device or device health checks. Use `factory_reset=False` for suites that need
an existing device configuration. The default reset runs before `suite_setup`.

## Directory layout

esp32-firmware/software
    - test_runner/
        - README.md (you are here)
    - src/modules/
        - api/tests
            api.py
        - evse/tests
            foo.py

api.py and foo.py are testsuites.

## Testsuite files

Each testsuite file contains a fixed prefix

```python
#!/usr/bin/env -S uv run --group tests --script

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext
```

and a fixed suffix:
```python
if __name__ == '__main__':
    run_testsuite(locals())
```

Each function with a name starting with `test_` is a test. Each test is passed the TestContext:

```python
def test_api(tc: TestContext):
    tc.assert_(True)
```

The test context contains assert functions and other helpers.
Keep helpers used by several firmware modules in `test_context.py`. Use
`tc.require_modules(...)` to skip when the device does not advertise a required
module, before setup changes any device state. Keep helpers used only by one
module in its `tests/_common.py`.

Each test suite file may contain

```python
def suite_setup(tc: TestContext):
    print("Called once before the first test (or setup) in this file")

def suite_teardown(tc: TestContext):
    print("Called once after the last test (or teardown) in this file")

def setup(tc: TestContext):
    print("Called before every test")

def teardown(tc: TestContext):
    print("Called after every test")
```

## Generating tests

`run_testsuite` collects tests to be executed by searching for keys starting with `test_` in the passed dictionary (typically `locals()`).
To collect generated tests, add them to the dictionary like this:

```python
def generate_tests():
    return {f"test_{k}": lambda tc: tc.assert_eq(i, k) for i, k in enumerate(range(3))}

if __name__ == '__main__':
    run_testsuite(dict(locals(), **generate_tests()))
```

# Running without hardware

`emulator.py` runs a firmware in [esp-emulator](https://github.com/espressif/esp-emulator).
The latest build is used if `--firmware` is not given.

Setup:
- Install `esp-emu` or pass its path with `--emulator`
- `sudo apt install slirp4netns` to run tests with Ethernet

Usage:
- `./emulator.py` shows the serial console. The web interface is at http://127.0.0.1:18080
- `./emulator.py --type wem2` emulates another product: `warp1`, `warp2`, `warp3`, `warp4` (default), `wem1` or `wem2`
- `./emulator.py --flash /tmp/warp4.bin` keeps the config between runs
- `./emulator.py 'api/*/*'` runs tests against the emulator
- `./emulator.py -- 'api/*/*' --no-factory-reset` passes options to `test_runner.py`

The normal firmwares are used. They detect the emulator by its MAC address and use the generic Ethernet PHY, because the emulator does not have the PHY of the real hardware.
Older firmwares that can't do this and WARP1, which has no Ethernet, use the soft AP of the ESP. They have no internet connection and can't connect to servers started by tests.
The emulator also provides a WiFi with SSID `myssid` and passphrase `mypassword`.
A new flash of a WARP4 contains factory data with the SKU of a WARP4 Charger Pro and three NFC tags.

## Bricklets

The Bricklets run their original firmware on simulated hardware:

| Product | Bricklets | Energy meter |
|---|---|---|
| `warp1` | `evse`, `rs485`, `nfc`, `rtc` | Eastron SDM630 at `rs485` |
| `warp2` | `evse`, `nfc`, `rtc` | Eastron SDM630 at `evse` |
| `warp3` | `evse`, `nfc` | Eastron SDM630 at `evse` |
| `warp4` | `evse`, `nfc`, `co` | Iskra WM3M4 at `evse` |
| `wem1` | `em`, `rtc` | Eastron SDM630 at `em` |
| `wem2` | `em`, `front_panel` | Eastron SDM630 at `em` |

Tests control them with `tc.get_testbox()` like a real testbox. A test is skipped if it needs something that the product does not have.
To control the Bricklets by hand, send commands to port 5556:

```bash
echo 'part evse input set:cp-resistance=880' | nc -N 127.0.0.1 5556
echo 'part nfc input tag=2:04112233445566' | nc -N 127.0.0.1 5556
echo 'part evse state' | nc -N 127.0.0.1 5556
```

`state` shows all inputs of a Bricklet and what it does. Except for the NFC tag, inputs are changed with `set:name=value`.

Inputs of `evse`:
- `cp-resistance`: 4294967295 = no car, 2700 = car connected, 880 = car wants to charge
- `button`, `dc-fault`, `diode-fault`, `shutdown-input`, `gp-input`: 0 or 1
- `contactor-aux-0`, `contactor-aux-1`: 0 = follows the contactor, 1 = always open, 2 = always closed
- `car-phases`: 1 to 3
- `car-current`: maximum current of the car in mA

Inputs of the Bricklet with the energy meter:
- `meter`: 0 = disconnected, 1 = Iskra WM3M4, 2 = Eastron SDM630. An EVSE only searches for a meter until it has found one, so use `evse/reset` after changing it
- `supply-phases`: 1 to 3
- `energy`: imported energy in kWh
- `current` (only `rs485` and `em`): current of each phase in mA, negative for export

Inputs of `em`:
- `input-1` to `input-4` (`wem1` only has 3 and 4): 0 = open, 1 = closed, 2 = connected to the contactor (only `wem1`)
- `sd-card`: 0 or 1

Inputs of `nfc`:
- `tag=<type>:<ID>`: Hold a tag in front of the reader until it is removed. Types: 0 = Mifare Classic, 1 to 5 = NFC Forum Type 1 to 5, 6 = phone app
- `tag=none`: Remove the tag

Inputs of the others:
- `co`: `temperature` in °C
- `front_panel`: `button`, 0 or 1

## Updating Bricklets

The virtual Bricklets are built by `make` in the repositories of the Bricklets, see the READMEs there.
When you update the `.zbin` of one of them in `src/modules`, copy its `.wasm` next to it with the same name.
To test a Bricklet firmware that is not released yet, use for example `./emulator.py --bricklet evse=$HOME/tf/evse-v2-bricklet/software/build/evse-v2-bricklet-firmware.wasm`.
The ESP then flashes its embedded version, so the Bricklet reports the old version number, but still runs the new code.
To add a product or a Bricklet, see `PRODUCTS` in `testbox/emulated_products.py`.

## Limitations

- The state of the Bricklets is lost when the emulator exits, even with `--flash`. This includes the settings of the EVSE, the energy of the meter, the SD card and the time of the real-time clock
- The car only supports IEC 61851, not ISO 15118
- Without Ethernet (`warp1`), the ESP only runs at about 60 % of real time. Some tests fail because of this
- `warp1`: The meter does not measure the current of the car. Set `current` of `rs485` instead
- `warp3`: The real-time clock and the temperature sensor are missing
- `wem2`: The content of the display is not simulated
- Tests that need Docker are skipped
- The ESP runs slower than real time under high load, for example with many HTTP requests in a row, or if the PC is too slow. Tests with tight timeouts can fail
