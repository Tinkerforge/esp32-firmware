#!/usr/bin/env -S uv run --group tests --script

import time
import urllib.error

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext

setup_skipped = False

def check_default_assumptions(tc: TestContext):
    # CM should be disabled
    tc.assert_false(tc.api("charge_manager/config")["enable_charge_manager"])
    tc.assert_eq(0, tc.api("charge_manager/state")["state"])

    # PM should be disabled
    tc.assert_false(tc.api("power_manager/config")["enabled"])

    # EVSE should not be managed
    tc.assert_false(tc.api("evse/management_enabled")["enabled"])

    # Phase-switching should be available
    tc.assert_in(tc.api("info/features"), "phase_switch")

    # External control should be available
    tc.assert_eq(0, tc.api("power_manager/state")["external_control"])

def suite_setup(tc: TestContext):
    global setup_skipped

    modules = tc.api("info/modules")

    if "evse_common" not in modules:
        setup_skipped = True
        tc.skip("Target not a WARP Charger")

    tc.assert_true(modules["evse_common"])

    if (int(tc.api("evse/hardware_configuration")["evse_version"]) < 30):
        setup_skipped = True
        tc.skip("Targeted WARP Charger not capable of phase-switching")

    check_default_assumptions(tc)

def suite_teardown(tc: TestContext):
    # Suite teardown runs even if setup was skipped
    if setup_skipped:
        return

    check_default_assumptions(tc)

def teardown(tc: TestContext):
    # Switch CP back to default. Ignore if no testbox connected.
    try:
        tc.get_testbox().set_cp("A")
    except TestContext.SkipTestError:
        pass

    # If phase-switching busy, wait until it's done
    if tc.api("power_manager/state")["external_control"] == 3:
        tc.wait_for(lambda: tc.assert_ne(3, tc.api("power_manager/state")["external_control"]), timeout=20)

    # Return to three-phase if possible
    if not tc.api("power_manager/low_level_state")["is_3phase"] and tc.api("power_manager/state")["external_control"] == 0:
        try:
            tc.api("power_manager/external_control", {"phases_wanted": 3})
        except urllib.error.HTTPError as e:
            if (e.code == 400):
                tc.skip("Can't return to three-phase, probably connected single-phase")
            else:
                raise e
        time.sleep(1)
        tc.wait_for(lambda: tc.assert_ne(3, tc.api("power_manager/state")["external_control"]), timeout=20)

def phase_switching_with_or_without_car(tc: TestContext, with_car: bool):
    # Test connected phases, expect all three phases for phase-switching test
    phases: list[bool] = tc.api("meter/phases")["phases_connected"]
    tc.assert_true(phases[0])

    if not phases[1] and not phases[2]:
        tc.skip("Single-phase connection, can't test phase switching")

    tc.assert_true(phases[1] and phases[2])

    # Prepare state path for checking the L1/N contactor state
    testbox = tc.get_testbox()
    contactor_gpio = testbox.get_gpio_index(testbox.GPIO.CONTACTOR_CHECK_L1_N)
    contactor_gpio_path = f"evse/low_level_state/gpio/{contactor_gpio}"

    # CM should be configured to be disabled
    tc.assert_false(tc.api("charge_manager/config")["enable_charge_manager"])

    # EVSE should not be managed
    tc.assert_false(tc.api("evse/management_enabled")["enabled"])

    # DLM should be configured to be disabled
    tc.assert_false(tc.api("power_manager/dynamic_load_config")["enabled"])

    # Expect three phases connected
    tc.assert_eq(3, tc.api("evse/phases_connected")["phases"])

    # EVSE should not be managed
    tc.assert_false(tc.api("evse/management_enabled")["enabled"])

    # External control should be available
    tc.assert_eq(0, tc.api("power_manager/state")["external_control"])

    # External control should default to three phases
    tc.assert_eq(3, tc.api("power_manager/external_control")["phases_wanted"])

    if with_car:
        # Set phase switch time to minimum (15 seconds)
        tc.restore_before_teardown("evse/phase_switch_wait_time")
        tc.api("evse/phase_switch_wait_time", {"time": 1})

        # Request charge
        tc.get_testbox().set_cp("C")

        # Wait for contactor closed (charging).
        # If this test is the first of this suite to run, the charger may still be setting up.
        # Use a generous timeout because this test is not for testing B->C state transitions.
        tc.wait_for(lambda: tc.assert_false(tc.api(contactor_gpio_path)), timeout=20)

    for _ in range(2):
        # Switch to single-phase
        tc.api("power_manager/external_control", {"phases_wanted": 1})

        # Wait until phase-switching is busy
        tc.wait_for(lambda: tc.assert_eq(3, tc.api("power_manager/state")["external_control"]), timeout=3)

        if with_car:
            # Wait until charger wants to stop charging
            tc.wait_for(lambda: tc.assert_eq(1000, tc.api("evse/low_level_state/cp_pwm_duty_cycle")), timeout=3)
            # Charger stopped, request B
            tc.get_testbox().set_cp("B")
            # Wait for charge release
            tc.wait_for(lambda: tc.assert_ne(1000, tc.api("evse/low_level_state/cp_pwm_duty_cycle")), timeout=20, poll_delay=0.5)
            # Released, request C
            tc.get_testbox().set_cp("C")

        # Wait until phase-switching finished
        tc.wait_for(lambda: tc.assert_eq(0, tc.api("power_manager/state")["external_control"]), timeout=5)

        if with_car:
            # Wait for contactor closed (charging), which happens after phase-switching is finished
            tc.wait_for(lambda: tc.assert_false(tc.api(contactor_gpio_path)), timeout=3)

        tc.assert_eq(1, tc.api("power_manager/external_control")["phases_wanted"])

        # Wait for phases to be reflected in state, which might take a second
        tc.wait_for(lambda: tc.assert_false(tc.api("power_manager/low_level_state")["is_3phase"]), timeout=1)

        # Switch to three-phase
        tc.api("power_manager/external_control", {"phases_wanted": 3})

        # Wait until phase-switching is busy
        tc.wait_for(lambda: tc.assert_eq(3, tc.api("power_manager/state")["external_control"]), timeout=3)

        if with_car:
            # Wait until charger wants to stop charging
            tc.wait_for(lambda: tc.assert_eq(1000, tc.api("evse/low_level_state/cp_pwm_duty_cycle")), timeout=3)
            # Charger stopped, request B
            tc.get_testbox().set_cp("B")
            # Wait for charge release
            tc.wait_for(lambda: tc.assert_ne(1000, tc.api("evse/low_level_state/cp_pwm_duty_cycle")), timeout=20, poll_delay=0.5)
            # Released, request C
            tc.get_testbox().set_cp("C")

        # Wait until phase-switching finished
        tc.wait_for(lambda: tc.assert_eq(0, tc.api("power_manager/state")["external_control"]), timeout=20)

        if with_car:
            # Wait for contactor closed (charging), which happens after phase-switching is finished
            tc.wait_for(lambda: tc.assert_false(tc.api(contactor_gpio_path)), timeout=3)

        tc.assert_eq(3, tc.api("power_manager/external_control")["phases_wanted"])

        # Wait for phases to be reflected in state, which might take a second
        tc.wait_for(lambda: tc.assert_true(tc.api("power_manager/low_level_state")["is_3phase"]), timeout=1)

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
