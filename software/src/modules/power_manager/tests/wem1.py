#!/usr/bin/env -S uv run --group tests --script

from copy import deepcopy
import threading
import time

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext

from software.src.modules.charge_manager.box_emu import Charger

MAX_CURRENT = 19753

cm_config_default = {}
cm_ll_config_default = {}
pm_config_default = {}
phase_switcher_default = {}
em_config_default = {}
cm_config_on = {}

emulator_running = False
emulator_thread: threading.Thread | None = None
emulated_charger: Charger | None = None

setup_skipped = False

def suite_setup(tc: TestContext):
    modules = tc.api("info/modules")

    if "em_v1" not in modules:
        global setup_skipped
        setup_skipped = True
        tc.skip("Target not a WEM1")

    tc.assert_true(modules["em_v1"])
    tc.assert_true(modules["em_common"])
    tc.assert_true(modules["em_phase_switcher"])

    # CM should be disabled
    tc.assert_eq(0, tc.api("charge_manager/state")["state"])

    # PM should be disabled
    tc.assert_false(tc.api("power_manager/config")["enabled"])

    # External control should be disabled
    tc.assert_eq(1, tc.api("power_manager/state")["external_control"])

    global cm_config_default
    global cm_ll_config_default
    global pm_config_default
    global phase_switcher_default
    global em_config_default
    global cm_config_on

    # Check and restore
    cm_config_default      = tc.api("charge_manager/config")
    cm_ll_config_default   = tc.api("charge_manager/low_level_config")
    pm_config_default      = tc.api("power_manager/config")
    phase_switcher_default = tc.api("em_phase_switcher/charger_config")
    em_config_default      = tc.api("energy_manager/config")

    # Check only
    dlm_config_default     = tc.api("power_manager/dynamic_load_config")

    tc.assert_in(pm_config_default, "phase_switching_mode")
    tc.assert_in(pm_config_default, "excess_charging_enable")
    tc.assert_in(pm_config_default, "meter_slot_grid_power")
    tc.assert_in(pm_config_default, "meter_slot_battery_power")
    tc.assert_in(pm_config_default, "battery_mode")
    tc.assert_in(pm_config_default, "battery_target_soc")
    tc.assert_in(pm_config_default, "battery_deadzone")
    tc.assert_in(pm_config_default, "target_power_from_grid")
    tc.assert_in(pm_config_default, "guaranteed_power")
    tc.assert_in(pm_config_default, "cloud_filter_mode")

    tc.assert_false(pm_config_default["excess_charging_enable"])

    tc.assert_in(dlm_config_default, "enabled")
    tc.assert_in(dlm_config_default, "meter_slot_grid_currents")
    tc.assert_in(dlm_config_default, "current_limit")
    tc.assert_in(dlm_config_default, "largest_consumer_current")
    tc.assert_in(dlm_config_default, "safety_margin_pct")

    tc.assert_false(dlm_config_default["enabled"])

    tc.assert_in(phase_switcher_default, "idx")
    tc.assert_in(phase_switcher_default, "host")
    tc.assert_in(phase_switcher_default, "proxy_mode")

    tc.assert_in(em_config_default, "contactor_installed")

    tc.assert_false(em_config_default["contactor_installed"])

    tc.assert_in(tc.api("info/features"), "phase_switch")

    tc.restore_before_suite_teardown("charge_manager/config")
    tc.restore_before_suite_teardown("charge_manager/low_level_config")
    tc.restore_before_suite_teardown("power_manager/config")
    tc.restore_before_suite_teardown("em_phase_switcher/charger_config")
    tc.restore_before_suite_teardown("energy_manager/config")

    # Create config with enabled charge manager
    cm_config_on = deepcopy(cm_config_default)
    cm_config_on["enable_charge_manager"] = True
    cm_config_on["default_available_current"] = MAX_CURRENT
    cm_config_on["maximum_available_current"] = MAX_CURRENT
    cm_config_on["chargers"] = [{"host": tc.get_local_ip(), "name": "ControlledChg", "rot": 0, "uid": 44920}]

    # Remove charge manager allocation delay
    cm_ll_config = deepcopy(cm_ll_config_default)
    cm_ll_config["allocation_interval"] = 1
    tc.api("charge_manager/low_level_config", cm_ll_config)

    global emulated_charger
    global emulator_running
    global emulator_thread

    # Start emulated charger
    emulated_charger = Charger(44920, "0.0.0.0", True)
    emulated_charger.supported_current = 32000
    emulated_charger.has_phase_switch = False

    emulator_thread = threading.Thread(target=emulator_thread_fn)
    emulator_running = True
    emulator_thread.start()

def suite_teardown(tc: TestContext):
    # Suite teardown runs even if setup was skipped
    if setup_skipped:
        return

    global emulated_charger
    global emulator_running
    global emulator_thread

    emulator_running = False
    if emulator_thread:
        emulator_thread.join(1)
        emulator_thread = None
        emulated_charger = None

    # Reset WEM bricklet to release contactor
    tc.http_request("GET", "/energy_manager/reset")

    # Reboot to activate all restored configs
    tc.reboot()

    # CM should be disabled
    tc.assert_false(tc.api("charge_manager/config")["enable_charge_manager"])
    tc.assert_eq(0, tc.api("charge_manager/state")["state"])

    # PM should be disabled
    tc.assert_false(tc.api("power_manager/config")["enabled"])

    # External control should be disabled
    tc.assert_eq(1, tc.api("power_manager/state")["external_control"])

def teardown(tc: TestContext):
    # If phase-switching busy, wait until it's done
    if tc.api("power_manager/state")["external_control"] == 3:
        tc.wait_for(lambda: tc.assert_ne(3, tc.api("power_manager/state")["external_control"]), timeout=20)

    # Return to single-phase if possible
    if tc.api("power_manager/low_level_state")["is_3phase"] and tc.api("power_manager/state")["external_control"] == 0:
        tc.api("power_manager/external_control", {"phases_wanted": 1})
        time.sleep(1)
        tc.wait_for(lambda: tc.assert_ne(3, tc.api("power_manager/state")["external_control"]), timeout=20)

def emulator_thread_fn():
    global emulator_running
    global emulated_charger

    if emulated_charger == None:
        raise Exception("Emulator broken")

    while emulator_running:
        if emulated_charger.recv():
            emulated_charger.tick()
            emulated_charger.send()

        time.sleep(0.1)

def phase_switching_with_or_without_car(tc: TestContext, with_car: bool):
    # CM should be configured to be disabled
    tc.assert_false(tc.api("charge_manager/config")["enable_charge_manager"])

    # Enable CM
    tc.restore_before_teardown("charge_manager/config")
    tc.api("charge_manager/config", cm_config_on)

    # Install EM contactor
    em_config = {"contactor_installed": True}
    tc.restore_before_teardown("energy_manager/config")
    tc.api("energy_manager/config", em_config)

    # Enable EM phase switcher
    phase_switcher = {"idx": 0, "host": tc.get_local_ip(), "proxy_mode": False}
    tc.restore_before_teardown("em_phase_switcher/charger_config")
    tc.api("em_phase_switcher/charger_config", phase_switcher)

    # Enable PM for external control
    pm_config = deepcopy(pm_config_default)
    pm_config["phase_switching_mode"] = 3 # External control
    tc.restore_before_teardown("power_manager/config")
    tc.api("power_manager/config", pm_config)

    # Reboot to enable CM, PM and phase switcher
    tc.reboot()

    # External control should be available
    tc.assert_eq(0, tc.api("power_manager/state")["external_control"])

    # External control should default to single-phase
    tc.assert_eq(1, tc.api("power_manager/external_control")["phases_wanted"])

    if with_car:
        # Connect emulated car
        emulated_charger.charger_state = 1

        # Wait for ready state change
        tc.wait_for(lambda: tc.assert_eq(2, emulated_charger.charger_state), timeout=10)

        # Start charging
        emulated_charger.charger_state = 3

    for _ in range(2):
        # Switch to three-phase
        tc.api("power_manager/external_control", {"phases_wanted": 3})

        # Wait until phase-switching is busy
        tc.wait_for(lambda: tc.assert_eq(3, tc.api("power_manager/state")["external_control"]), timeout=1)

        if with_car:
            # Wait until charge stopped
            tc.wait_for(lambda: tc.assert_eq(1, emulated_charger.charger_state), timeout=8)

        # Wait until phase-switching finished
        tc.wait_for(lambda: tc.assert_eq(0, tc.api("power_manager/state")["external_control"]), timeout=1)

        if with_car:
            # Wait for ready state, which happens after phase-switching is finished
            tc.wait_for(lambda: tc.assert_eq(2, emulated_charger.charger_state), timeout=10)

            # Start charging
            emulated_charger.charger_state = 3

        # Check if phase count matches request
        tc.assert_eq(3, tc.api("power_manager/external_control")["phases_wanted"])

        # Wait for phases to be reflected in state, which might take a second
        # Without connected car, this will stay false.
        tc.wait_for(lambda: tc.assert_eq(with_car, tc.api("power_manager/low_level_state")["is_3phase"]), timeout=1)

        # Switch to single-phase
        tc.api("power_manager/external_control", {"phases_wanted": 1})

        # Wait until phase-switching is busy
        tc.wait_for(lambda: tc.assert_eq(3, tc.api("power_manager/state")["external_control"]), timeout=1)

        if with_car:
            # Wait until charge stopped
            tc.wait_for(lambda: tc.assert_eq(1, emulated_charger.charger_state), timeout=8)

        # Wait until phase-switching finished
        tc.wait_for(lambda: tc.assert_eq(0, tc.api("power_manager/state")["external_control"]), timeout=1)

        if with_car:
            # Wait for ready state, which happens after phase-switching is finished
            tc.wait_for(lambda: tc.assert_eq(2, emulated_charger.charger_state), timeout=10)

            # Start charging
            emulated_charger.charger_state = 3

        # Check if phase count matches request
        tc.assert_eq(1, tc.api("power_manager/external_control")["phases_wanted"])

        # Wait for phases to be reflected in state, which might take a second
        tc.wait_for(lambda: tc.assert_false(tc.api("power_manager/low_level_state")["is_3phase"]), timeout=1)

    if with_car:
        # Return to default, stop charging
        emulated_charger.charger_state = 0

def test_phase_switching_without_car(tc: TestContext):
    phase_switching_with_or_without_car(tc, False)

def test_phase_switching_with_car(tc: TestContext):
    phase_switching_with_or_without_car(tc, True)

if __name__ == "__main__":
    run_testsuite(locals())
