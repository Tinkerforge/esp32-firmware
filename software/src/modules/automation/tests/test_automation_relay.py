#!/usr/bin/env -S uv run --group tests --script
"""Integration test for automation save-without-restart.

Tests that automation rules can be created, modified, and deleted at runtime
without requiring a device reboot. Uses temperature triggers to switch EM
relays, verifying end-to-end automation behavior on a real Energy Manager.

Prerequisites on the device:
    - Energy Manager v2 with at least one relay
    - temperatures module available
"""

from contextlib import ExitStack
import json
import time
import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')

from software.src.modules.automation.tests._common import (
    get_automation_config,
    get_relay_state,
    make_relay_action,
    make_temp_trigger,
    push_temperatures,
    set_automation_config,
    set_relay_direct,
    wait_for_relay,
    prepare_automation,
    reset_outputs as teardown,
)
from software.test_runner.test_context import (
    TestContext,
    make_automation_task as make_task,
    run_testsuite,
)


# ---------------------------------------------------------------------------
# Test cases
# ---------------------------------------------------------------------------

def test_01_temp_gt_closes_relay(tc: TestContext):
    """Rule: temperature > -10 degC => close relay 0.

    Push 25 degC, so relay 0 should close.
    """

    # Ensure relay starts open
    set_relay_direct(tc, 0, False)
    wait_for_relay(tc, 0, False)

    # Create rule: temp > -10.0 degC => close relay 0
    task = make_task(
        trigger=make_temp_trigger(comparison=0, value_c10=-100),  # > -10.0 C
        action=make_relay_action(index=0, closed=True),
    )
    set_automation_config(tc, [task])
    time.sleep(1)


    # Push temperature 25.0 degC (definitely > -10.0)
    push_temperatures(tc, 250)
    time.sleep(1)

    wait_for_relay(tc, 0, True)


def test_02_modify_rule_opens_relay(tc: TestContext):
    """Modify a rule to open relay 0 when the temperature exceeds -10 degC.

    Same trigger, but action changes to open. Push new temperature data
    to re-trigger the automation.
    """

    set_relay_direct(tc, 0, False)
    wait_for_relay(tc, 0, False)
    task = make_task(
        trigger=make_temp_trigger(comparison=0, value_c10=-100),
        action=make_relay_action(index=0, closed=True),
    )
    set_automation_config(tc, [task])
    push_temperatures(tc, 250)
    wait_for_relay(tc, 0, True)

    task['action'] = make_relay_action(index=0, closed=False)
    set_automation_config(tc, [task])
    push_temperatures(tc, 260)

    wait_for_relay(tc, 0, False)


def test_03_temp_lt_closes_relay(tc: TestContext):
    """Rule: temperature < 50 degC => close relay 0.

    Push 27 degC, so relay 0 should close.
    """

    # Ensure relay starts open
    set_relay_direct(tc, 0, False)
    wait_for_relay(tc, 0, False)

    # Create rule: temp < 50.0 degC => close relay 0
    task = make_task(
        trigger=make_temp_trigger(comparison=1, value_c10=500),  # < 50.0 C
        action=make_relay_action(index=0, closed=True),
    )
    set_automation_config(tc, [task])
    time.sleep(1)

    # Push 27.0 degC (< 50.0).
    push_temperatures(tc, 270)
    time.sleep(1)

    wait_for_relay(tc, 0, True)


def test_04_condition_not_met(tc: TestContext):
    """Rule: temperature > 30 degC => close relay 0.

    Push 28 degC, so relay 0 should stay open.
    """

    # Reset relay to open
    set_relay_direct(tc, 0, False)
    wait_for_relay(tc, 0, False)

    # Create rule: temp > 30.0 degC => close relay 0
    task = make_task(
        trigger=make_temp_trigger(comparison=0, value_c10=300),  # > 30.0 C
        action=make_relay_action(index=0, closed=True),
    )
    set_automation_config(tc, [task])
    time.sleep(1)

    # Push 28.0 degC (< 30.0).
    push_temperatures(tc, 280)
    time.sleep(3)

    # Relay should still be open
    if get_relay_state(tc, 0):
        raise AssertionError("Relay 0 closed but condition should not have been met")


def test_05_multiple_rules(tc: TestContext):
    """Two rules: one for each relay.

    Both rules match temperatures above -10 degC.
    """

    # Reset both relays
    set_relay_direct(tc, 0, False)
    set_relay_direct(tc, 1, False)
    wait_for_relay(tc, 0, False)
    wait_for_relay(tc, 1, False)

    tasks = [
        make_task(
            trigger=make_temp_trigger(comparison=0, value_c10=-100),
            action=make_relay_action(index=0, closed=True),
        ),
        make_task(
            trigger=make_temp_trigger(comparison=0, value_c10=-100),
            action=make_relay_action(index=1, closed=True),
        ),
    ]
    set_automation_config(tc, tasks)
    time.sleep(1)

    push_temperatures(tc, 290)
    time.sleep(1)

    wait_for_relay(tc, 0, True)
    wait_for_relay(tc, 1, True)


def test_06_delete_rules(tc: TestContext):
    """Verify that a previously working rule can no longer close the relay."""

    set_relay_direct(tc, 0, False)
    wait_for_relay(tc, 0, False)
    task = make_task(
        trigger=make_temp_trigger(comparison=0, value_c10=-100),
        action=make_relay_action(index=0, closed=True),
    )
    set_automation_config(tc, [task])
    push_temperatures(tc, 290)
    wait_for_relay(tc, 0, True)

    set_automation_config(tc, [])
    config = get_automation_config(tc)
    if len(config.get("tasks", [None])) != 0:
        raise AssertionError(
            f"Expected empty tasks, got: {json.dumps(config)}")

    set_relay_direct(tc, 0, False)
    wait_for_relay(tc, 0, False)
    push_temperatures(tc, 300)
    time.sleep(1)
    tc.assert_false(get_relay_state(tc, 0))


def test_07_add_rule_after_clear(tc: TestContext):
    """Add a new rule after config was cleared (save-without-restart stress test).

    This specifically tests that apply_config() correctly rebuilds
    config_in_use and last_run after a clear+add cycle.
    """

    task = make_task(
        trigger=make_temp_trigger(comparison=0, value_c10=-100),
        action=make_relay_action(index=0, closed=True),
    )
    set_automation_config(tc, [task])
    set_automation_config(tc, [])
    set_relay_direct(tc, 0, False)
    wait_for_relay(tc, 0, False)
    set_automation_config(tc, [task])

    push_temperatures(tc, 300)
    time.sleep(1)

    wait_for_relay(tc, 0, True)


def test_08_rapid_config_changes(tc: TestContext):
    """Rapidly change automation config multiple times.

    Tests that apply_config() handles rapid successive calls without
    crashing or corrupting state.
    """

    for i in range(5):
        temp_value = -100 + i * 10
        closed = (i % 2 == 0)
        task = make_task(
            trigger=make_temp_trigger(comparison=0, value_c10=temp_value),
            action=make_relay_action(index=0, closed=closed),
        )
        set_automation_config(tc, [task])
        time.sleep(0.3)

    # Give the device time to settle
    time.sleep(2)

    # Verify device is still responsive
    config = get_automation_config(tc)
    if "tasks" not in config:
        raise AssertionError("Device not responding correctly after rapid changes")

    # Also verify state endpoint works
    state = tc.api("energy_manager/state", timeout=5)
    if "relays" not in state:
        raise AssertionError("energy_manager/state malformed after rapid changes")


cleanup = ExitStack()


def suite_setup(tc: TestContext):
    prepare_automation(tc, cleanup, 'em_v2', 'temperatures')


def suite_teardown(tc: TestContext):
    cleanup.close()


if __name__ == "__main__":
    run_testsuite(locals())
