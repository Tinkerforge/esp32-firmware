#!/usr/bin/env -S uv run --group tests --script

from copy import deepcopy
import time
from typing import List
import urllib.error

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext

CM_STATE_PATH = "charge_manager/state"
EVSE_STATE_PATH = "evse/state"
EVSE_LL_STATE_PATH = "evse/low_level_state"
PM_STATE_PATH = "power_manager/state"
PM_LL_STATE_PATH = "power_manager/low_level_state"

CM_CONFIG_PATH = "charge_manager/config"
CM_LL_CONFIG_PATH = "charge_manager/low_level_config"
EVSE_MGMT_CONFIG_PATH = "evse/management_enabled"
EVSE_PHASE_SWITCH_CONFIG_PATH = "evse/phase_switch_wait_time"
PM_CONFIG_PATH = "power_manager/config"
DLM_CONFIG_PATH = "power_manager/dynamic_load_config"

EXTERNAL_CONTROL_PATH = "power_manager/external_control"

MAX_CURRENT = 19753
MAX_GRID = 54321
LARGEST_CONSUMER = 23456
SAFETY_MARGIN_PCT = 5
TARGET_GRID = min(((MAX_GRID * 7 // 5) - LARGEST_CONSUMER), MAX_GRID) * (100 - SAFETY_MARGIN_PCT) // 100

cm_config_default = {}
cm_ll_config_default = {}
pm_config_default = {}
dlm_config_default = {}
cm_config_on = {}
meter_count = 0
meter_config_default = []

setup_skipped = False

def suite_setup(tc: TestContext):
    modules = tc.api("info/modules")

    if "evse_common" not in modules:
        global setup_skipped
        setup_skipped = True
        tc.skip("Target not a WARP Charger")

    tc.assert_true(modules["evse_common"])

    # CM should be disabled
    tc.assert_eq(0, tc.api(CM_STATE_PATH)["state"])

    # PM should be disabled
    tc.assert_false(tc.api(PM_CONFIG_PATH)["enabled"])

    # External control should be available
    tc.assert_eq(0, tc.api(PM_STATE_PATH)["external_control"])

    global cm_config_default
    global cm_ll_config_default
    global pm_config_default
    global dlm_config_default
    global cm_config_on
    global meter_count
    global meter_config_default

    cm_config_default    = tc.api(CM_CONFIG_PATH)
    cm_ll_config_default = tc.api(CM_LL_CONFIG_PATH)
    pm_config_default    = tc.api(PM_CONFIG_PATH)
    dlm_config_default   = tc.api(DLM_CONFIG_PATH)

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

    tc.assert_eq(False, pm_config_default["excess_charging_enable"])

    tc.assert_in(dlm_config_default, "enabled")
    tc.assert_in(dlm_config_default, "meter_slot_grid_currents")
    tc.assert_in(dlm_config_default, "current_limit")
    tc.assert_in(dlm_config_default, "largest_consumer_current")
    tc.assert_in(dlm_config_default, "safety_margin_pct")

    tc.assert_eq(False, dlm_config_default["enabled"])

    meter_count = 4
    for i in range(meter_count):
        try:
            meter_path = f"meters/{i}/config"
            meter_config_default.insert(i, tc.api(meter_path))
            tc.restore_before_suite_teardown(meter_path)
        except urllib.error.HTTPError as e:
            if (e.code == 404):
                meter_count = i
                break
            else:
                raise e

    tc.restore_before_suite_teardown(CM_CONFIG_PATH)
    tc.restore_before_suite_teardown(CM_LL_CONFIG_PATH)
    tc.restore_before_suite_teardown(EVSE_MGMT_CONFIG_PATH)
    tc.restore_before_suite_teardown(EVSE_PHASE_SWITCH_CONFIG_PATH)
    tc.restore_before_suite_teardown(PM_CONFIG_PATH)
    tc.restore_before_suite_teardown(DLM_CONFIG_PATH)

    for i in range(meter_count):
        tc.restore_before_suite_teardown('meters/' + str(i) + '/config')

    # Create config with enabled charge manager
    cm_config_on = deepcopy(cm_config_default)
    cm_config_on["enable_charge_manager"] = True
    cm_config_on["default_available_current"] = MAX_CURRENT
    cm_config_on["maximum_available_current"] = MAX_CURRENT
    cm_config_on["chargers"] = [{"host": "127.0.0.1", "name": "SomeName", "rot": 0, "uid": 12345}]

    # Remove charge manager allocation delay
    cm_ll_config = deepcopy(cm_ll_config_default)
    cm_ll_config["allocation_interval"] = 1
    tc.api(CM_LL_CONFIG_PATH, cm_ll_config)

def suite_teardown(tc: TestContext):
    # Suite teardown runs even if setup was skipped
    if setup_skipped:
        return

    # Reboot to activate all restored configs
    tc.reboot()

    # CM should be disabled
    tc.assert_false(tc.api(CM_CONFIG_PATH)["enable_charge_manager"])
    tc.assert_eq(0, tc.api(CM_STATE_PATH)["state"])

    # PM should be disabled
    tc.assert_false(tc.api(PM_CONFIG_PATH)["enabled"])

    # EVSE should not be managed
    tc.assert_false(tc.api(EVSE_MGMT_CONFIG_PATH)["enabled"])

    # Phase-switching should be available
    tc.assert_in(tc.api("info/features"), "phase_switch")

    # External control should be available
    tc.assert_eq(0, tc.api(PM_STATE_PATH)["external_control"])

def teardown(tc: TestContext):
    # Switch CP back to default. Ignore if no testbox connected.
    try:
        tc.get_testbox().set_cp("A")
    except TestContext.SkipTestError:
        pass

    # If phase-switching busy, wait until it's done
    if tc.api(PM_STATE_PATH)["external_control"] == 3:
        tc.wait_for(lambda: tc.assert_ne(3, tc.api(PM_STATE_PATH)["external_control"]), timeout=20)

    # Return to three-phase if possible
    if not tc.api(PM_LL_STATE_PATH)["is_3phase"] and tc.api(PM_STATE_PATH)["external_control"] == 0:
        try:
            tc.api(EXTERNAL_CONTROL_PATH, {"phases_wanted": 3})
        except urllib.error.HTTPError as e:
            if (e.code == 400):
                tc.skip("Can't return to three-phase, probably connected single-phase")
            else:
                raise e
        time.sleep(1)
        tc.wait_for(lambda: tc.assert_ne(3, tc.api(PM_STATE_PATH)["external_control"]), timeout=20)

def test_pm_off(tc: TestContext):
    # CM should be disabled
    tc.assert_false(tc.api(CM_CONFIG_PATH)["enable_charge_manager"])

    # Enable CM
    tc.restore_before_teardown(CM_CONFIG_PATH)
    tc.api(CM_CONFIG_PATH, cm_config_on)

    # EVSE should not be managed
    tc.assert_false(tc.api(EVSE_MGMT_CONFIG_PATH)["enabled"])

    # Turn managed on
    tc.restore_before_teardown(EVSE_MGMT_CONFIG_PATH)
    tc.api(EVSE_MGMT_CONFIG_PATH, {"enabled": True})

    # Reboot to enable CM and disable PM
    tc.reboot()

    # External control should be disabled
    tc.assert_eq(1, tc.api(PM_STATE_PATH)["external_control"])

    tc.wait_for(lambda: tc.assert_ne(0, tc.api(CM_STATE_PATH + "/l_raw/1")), timeout=1)

    cm_state = tc.api(CM_STATE_PATH)

    for value_type in ["l_raw", "l_min", "l_spread"]:
        phases = cm_state[value_type]
        tc.assert_eq(0, phases[0])

        for phase in range(1, 4):
            tc.assert_eq(MAX_CURRENT, phases[phase])

    tc.assert_eq(0, cm_state["l_max_pv"])

def test_dlm_only(tc: TestContext):
    # CM should be disabled
    tc.assert_false(tc.api(CM_CONFIG_PATH)["enable_charge_manager"])

    # Enable CM
    tc.restore_before_teardown(CM_CONFIG_PATH)
    tc.api(CM_CONFIG_PATH, cm_config_on)

    # EVSE should not be managed
    tc.assert_false(tc.api(EVSE_MGMT_CONFIG_PATH)["enabled"])

    # Turn managed on
    tc.restore_before_teardown(EVSE_MGMT_CONFIG_PATH)
    tc.api(EVSE_MGMT_CONFIG_PATH, {"enabled": True})

    grid_meter_index = meter_count - 1
    grid_meter_config_path = f"meters/{grid_meter_index}/config"
    grid_meter_update_path = f"meters/{grid_meter_index}/update"

    # Meter should be unconfigured
    tc.assert_eq(0, tc.api(grid_meter_config_path)[0])

    tc.restore_before_teardown(grid_meter_config_path)
    grid_meter_config = [4, {"display_name": "API", "location": 4, "excluded": False, "value_ids": [14, 18, 22]}] # currents L1, L2, L3
    tc.api(grid_meter_config_path, grid_meter_config)

    # DLM should be disabled
    tc.assert_false(tc.api(DLM_CONFIG_PATH)["enabled"])

    tc.restore_before_teardown(DLM_CONFIG_PATH)
    dlm_config = {"enabled": True, "meter_slot_grid_currents": grid_meter_index, "current_limit": 54321,"largest_consumer_current":23456,"safety_margin_pct":5}
    tc.api(DLM_CONFIG_PATH, dlm_config)

    # Reboot to enable CM, meter and PM
    tc.reboot()

    # External control should be disabled
    tc.assert_eq(1, tc.api(PM_STATE_PATH)["external_control"])

    # All limits should be zero after reboot
    def local_test_zero():
        cm_state = tc.api(CM_STATE_PATH)

        for value_type in ["l_raw", "l_min", "l_spread"]:
            phases = cm_state[value_type]

            for phase in range(0, 4):
                tc.assert_eq(0, phases[phase])

        tc.assert_eq(0, cm_state["l_max_pv"])

    local_test_zero()

    # Test max allocation
    tc.api(grid_meter_update_path, [0, 0, 0])

    tc.wait_for(lambda: tc.assert_ne(0, tc.api(CM_STATE_PATH + "/l_raw/1")), timeout=5)

    cm_state = tc.api(CM_STATE_PATH)

    for value_type in ["l_raw", "l_min", "l_spread"]:
        phases = cm_state[value_type]
        tc.assert_eq(0, phases[0])

        for phase in range(1, 4):
            tc.assert_eq(MAX_CURRENT, phases[phase])

    tc.assert_eq(0, cm_state["l_max_pv"])

    # Test limits
    tc.api(grid_meter_update_path, [30.210, 30.211, 42])

    # Change takes 11-13 seconds
    tc.wait_for(lambda: tc.assert_eq(TARGET_GRID - 42000, tc.api(CM_STATE_PATH + "/l_raw/3")), timeout=16)

    def local_test_limited():
        #l12_offset = 1641

        cm_state = tc.api(CM_STATE_PATH)

        for value_type in ["l_raw", "l_min", "l_spread"]:
            phases = cm_state[value_type]
            tc.assert_eq(0, phases[0])
            tc.assert_eq(TARGET_GRID - 30210, phases[1])
            tc.assert_eq(TARGET_GRID - 30211, phases[2])
            tc.assert_eq(TARGET_GRID - 42000, phases[3])

        tc.assert_eq(0, cm_state["l_max_pv"])

    local_test_limited()

    # Test return to max
    tc.api(grid_meter_update_path, [0, 0, 0])

    # Change takes ~5 seconds
    tc.wait_for(lambda: tc.assert_eq(MAX_CURRENT, tc.api(CM_STATE_PATH + "/l_raw/3")), timeout=8)

    def local_test_after_limited():
        cm_state = tc.api(CM_STATE_PATH)

        for value_type in ["l_raw"]:
            phases = cm_state[value_type]
            tc.assert_eq(0, phases[0])
            tc.assert_eq(MAX_CURRENT, phases[1])
            tc.assert_eq(MAX_CURRENT, phases[2])
            tc.assert_eq(MAX_CURRENT, phases[3])

        for value_type in ["l_min", "l_spread"]:
            phases = cm_state[value_type]
            tc.assert_eq(0, phases[0])
            tc.assert_eq(TARGET_GRID - 30210, phases[1])
            tc.assert_eq(TARGET_GRID - 30211, phases[2])
            tc.assert_eq(TARGET_GRID - 42000, phases[3])

        tc.assert_eq(0, cm_state["l_max_pv"])

    local_test_after_limited()

    # Reset meter and test timeout -> all limits should be zero after about 68 seconds
    tc.api(grid_meter_update_path, [0, 0, 0])

    time.sleep(65)

    local_test_after_limited()

    tc.wait_for(lambda: tc.assert_eq(0, tc.api(CM_STATE_PATH + "/l_raw/1")), timeout=6)

    local_test_zero()

def phase_switching_with_or_without_car(tc: TestContext, with_car: bool):
    if (int(tc.api("evse/hardware_configuration")["evse_version"]) < 30):
        tc.skip("Targeted WARP Charger not capable of phase-switching")

    # Test connected phases, expect all three phases for phase-switching test
    phases: List[bool] = tc.api("meter/phases")["phases_connected"]
    tc.assert_true(phases[0])

    if not phases[1] and not phases[2]:
        tc.skip("Single-phase connection, can't test phase switching")

    tc.assert_true(phases[1] and phases[2])

    # CM should be configured to be disabled
    tc.assert_false(tc.api(CM_CONFIG_PATH)["enable_charge_manager"])

    # EVSE should not be managed
    tc.assert_false(tc.api("evse/management_enabled")["enabled"])

    # DLM should be configured to be disabled
    tc.assert_false(tc.api(DLM_CONFIG_PATH)["enabled"])

    # Reboot to disable CM and PM
    tc.reboot()

    tc.assert_in(tc.api("info/features"), "phase_switch")

    # Expect three phases connected
    tc.assert_eq(3, tc.api("evse/phases_connected")["phases"])

    # EVSE should not be managed
    tc.assert_false(tc.api("evse/management_enabled")["enabled"])

    # External control should be available
    tc.assert_eq(0, tc.api(PM_STATE_PATH)["external_control"])

    # External control should default to three phases
    tc.assert_eq(3, tc.api(EXTERNAL_CONTROL_PATH)["phases_wanted"])

    if with_car:
        # Set phase switch time to minimum (15 seconds)
        tc.restore_before_teardown(EVSE_PHASE_SWITCH_CONFIG_PATH)
        tc.api(EVSE_PHASE_SWITCH_CONFIG_PATH, {"time": 1})

        # Request charge
        tc.get_testbox().set_cp("C")

        # Wait for contactor closed (charging)
        tc.wait_for(lambda: tc.assert_false(tc.api(EVSE_LL_STATE_PATH + "/gpio/13")), timeout=3)

    for _ in range(2):
        # Switch to single-phase
        tc.api(EXTERNAL_CONTROL_PATH, {"phases_wanted": 1})

        # Wait until phase-switching is busy
        tc.wait_for(lambda: tc.assert_eq(3, tc.api(PM_STATE_PATH)["external_control"]), timeout=3)

        if with_car:
            # Wait until charger wants to stop charging
            tc.wait_for(lambda: tc.assert_eq(1000, tc.api(EVSE_LL_STATE_PATH + "/cp_pwm_duty_cycle")), timeout=3)
            # Charger stopped, request B
            tc.get_testbox().set_cp("B")
            # Wait for charge release
            tc.wait_for(lambda: tc.assert_ne(1000, tc.api(EVSE_LL_STATE_PATH + "/cp_pwm_duty_cycle")), timeout=20, poll_delay=0.5)
            # Released, request C
            tc.get_testbox().set_cp("C")

        # Wait until phase-switching finished
        tc.wait_for(lambda: tc.assert_eq(0, tc.api(PM_STATE_PATH)["external_control"]), timeout=5)

        if with_car:
            # Wait for contactor closed (charging), which happens after phase-switching is finished
            tc.wait_for(lambda: tc.assert_false(tc.api(EVSE_LL_STATE_PATH + "/gpio/13")), timeout=3)

        tc.assert_eq(1, tc.api(EXTERNAL_CONTROL_PATH)["phases_wanted"])

        # Wait for phases to be reflected in state, which might take a second
        tc.wait_for(lambda: tc.assert_false(tc.api(PM_LL_STATE_PATH)["is_3phase"]), timeout=1)

        # Switch to three-phase
        tc.api(EXTERNAL_CONTROL_PATH, {"phases_wanted": 3})

        # Wait until phase-switching is busy
        tc.wait_for(lambda: tc.assert_eq(3, tc.api(PM_STATE_PATH)["external_control"]), timeout=3)

        if with_car:
            # Wait until charger wants to stop charging
            tc.wait_for(lambda: tc.assert_eq(1000, tc.api(EVSE_LL_STATE_PATH + "/cp_pwm_duty_cycle")), timeout=3)
            # Charger stopped, request B
            tc.get_testbox().set_cp("B")
            # Wait for charge release
            tc.wait_for(lambda: tc.assert_ne(1000, tc.api(EVSE_LL_STATE_PATH + "/cp_pwm_duty_cycle")), timeout=20, poll_delay=0.5)
            # Released, request C
            tc.get_testbox().set_cp("C")

        # Wait until phase-switching finished
        tc.wait_for(lambda: tc.assert_eq(0, tc.api(PM_STATE_PATH)["external_control"]), timeout=20)

        if with_car:
            # Wait for contactor closed (charging), which happens after phase-switching is finished
            tc.wait_for(lambda: tc.assert_false(tc.api(EVSE_LL_STATE_PATH + "/gpio/13")), timeout=3)

        tc.assert_eq(3, tc.api(EXTERNAL_CONTROL_PATH)["phases_wanted"])

        # Wait for phases to be reflected in state, which might take a second
        tc.wait_for(lambda: tc.assert_true(tc.api(PM_LL_STATE_PATH)["is_3phase"]), timeout=1)

    if with_car:
        # Return to default, stop charging
        tc.get_testbox().set_cp("A")

def test_phase_switching_without_car(tc: TestContext):
    phase_switching_with_or_without_car(tc, False)

def test_phase_switching_with_car(tc: TestContext):
    tc.get_testbox() # Will skip without testbox
    phase_switching_with_or_without_car(tc, True)

if __name__ == "__main__":
    run_testsuite(locals())
