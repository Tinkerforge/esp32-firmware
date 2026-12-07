Build instructions
------------------

- Install uv: https://docs.astral.sh/uv/
- On Windows additionally install Node.js >= 20 and NPM >= 9
- Run "uv sync" to create the venv
- Either source the generated venv in .venv or always prefix "uv run" before "pio run"
- If using Visual Studio Code select the venv by pressing ctrl+shift+p, typing "python select interpreter"
  and selecting .venv/bin/python (or .venv/Scripts/python.exe on Windows)
- To improve auto-sourcing the venv in Visual Studio Code configure its terminal by pressing ctrl+,
  - "python-envs.terminal.autoActivationType": "shellStartup"
- If using Visual Studio Code with PlatformIO IDE integration configure it to use the venv by pressing ctrl+,
  - "platformio-ide.customPATH": "<absolute path to this directory>/.venv/bin"
                             (or "<absolute path to this directory>/.venv/Scripts" on Windows)
  - "platformio-ide.useBuiltinPIOCore": false
  - "platformio-ide.useBuiltinPython": false
- If you have problems getting Visual Studio Code with PlatformIO IDE to work properly, then delete
  the .platformio directory in your home directory and restart Visual Studio Code
- The firmwares are organized as PlatformIO environments:
  - "pio run -e warp" builds the WARP Charger firmware
  - "pio run -e warp2" builds the WARP2 Charger firmware
  - "pio run -e warp3" builds the WARP3 Charger firmware
  - "pio run -e energy_manager" builds the WARP Energy Manager firmware
  - "pio run -e energy_manager_v2" builds the WARP Energy Manager 2.0 firmware
  - "pio run -e esp32" builds the ESP32 Brick firmware
  - "pio run -e esp32_ethernet" builds the ESP32 Ethernet Brick firmware
  - ...
- The built firmwares can be found in build/ folder
- You can also run "pio run -e warp3 -t upload -t monitor" to build and
  upload the firmware to a connected ESP32 and start the serial monitor

Rust modules
------------

- Install the ESP Rust toolchain with espup: https://github.com/esp-rs/espup
- "uv run pio run -e esp32_rust_example" builds the ESP32 Brick firmware
  with the Rust example module.
- All Rust modules are linked into one static library built from
  Cargo.toml in this folder. It is only built if an enabled backend module
  contains a Cargo.toml.
- Rust modules can use std. It runs on the FreeRTOS, newlib and lwip of
  the firmware's ESP-IDF. Crates that bundle their own ESP-IDF, like
  esp-idf-sys, esp-idf-hal or esp-idf-svc, can not be used. The build
  fails if the Rust library defines symbols of the ESP-IDF libraries.
- To add a Rust module foo:
  - Create src/modules/foo/ with Cargo.toml, lib.rs, foo.h, foo.cpp and
    module.ini. See src/modules/rust_example/.
  - Add foo as an optional dependency and as a feature to Cargo.toml.
  - Add "#[cfg(feature = "foo")] use foo as _;" to src/lib.rs.
  - Add "Foo" to custom_backend_modules of the environment.
