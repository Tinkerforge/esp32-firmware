#!/usr/bin/env -S uv run --group tests --script
"""Integration test for automation with SG Ready outputs and cross-module triggers.

Tests SG Ready actions, EMRelaySwitch triggers (relay state change triggers
another action), and EMSGReadySwitch triggers (SG Ready state change
triggers another action).

Prerequisites on the device:
    - Energy Manager v2 with relays and SG Ready outputs
    - If the heating module is controlling SG Ready outputs, it will be
      temporarily disabled during the test and restored afterward
"""

from contextlib import ExitStack
import time
import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')

from software.src.modules.automation.tests._common import (
    make_relay_action,
    make_relay_trigger,
    make_temp_trigger,
    push_temperatures,
    set_automation_config,
    set_relay_direct,
    wait_for_relay,
    prepare_automation,
    reset_outputs,
)
from software.test_runner.test_context import (
    TestContext,
    make_automation_task as make_task,
    run_testsuite,
)
from software.src.modules.automation.generated.automation_action_id_enum import AutomationActionID
from software.src.modules.automation.generated.automation_trigger_id_enum import AutomationTriggerID


# ---------------------------------------------------------------------------

def get_em_state(tc: TestContext):
    return tc.api("energy_manager/state", timeout=5)


def get_sg_ready_state(tc: TestContext, index=0):
    return get_em_state(tc)["sg_ready_outputs"][index]


def set_sg_ready_direct(tc: TestContext, index, closed):
    payload = [255, 255, 255, 255]
    payload[index] = 1 if closed else 0
    tc.api("energy_manager/outputs_update", payload, timeout=10)


def wait_for_sg_ready(tc: TestContext, index, expected, timeout=15, poll_interval=0.5) -> None:
    tc.wait_for(
        lambda: tc.assert_eq(expected, get_sg_ready_state(tc, index)),
        timeout=timeout,
        poll_delay=poll_interval,
    )


def reset_all_outputs(tc: TestContext):
    reset_outputs(tc, sg_ready=True)


# ---------------------------------------------------------------------------

def make_sg_ready_trigger(index, closed):
    """Trigger that fires when an SG Ready output changes to the given state."""
    return [AutomationTriggerID.EM_SG_READY_SWITCH, {
        "index": index,
        "closed": closed,
    }]


def make_sg_ready_action(index, closed):
    return [AutomationActionID.EM_SG_READY_SWITCH, {
        "index": index,
        "closed": closed,
    }]


# ---------------------------------------------------------------------------


# Unique temperature per test to avoid change-detection suppression.
temp_counter = [200]


def next_temp():
    """Return a unique temperature value for each call."""
    temp_counter[0] += 10
    return temp_counter[0]


# ---------------------------------------------------------------------------
# Test cases
# ---------------------------------------------------------------------------

def test_01_temp_closes_sg_ready(tc: TestContext):
    """Temperature trigger -> close SG Ready 0."""

    reset_all_outputs(tc)

    task = make_task(
        trigger=make_temp_trigger(comparison=0, value_c10=-100),  # > -10.0 C
        action=make_sg_ready_action(index=0, closed=True),
    )
    set_automation_config(tc, [task])
    time.sleep(1)

    push_temperatures(tc, next_temp())
    time.sleep(1)

    wait_for_sg_ready(tc, 0, True)


def test_02_temp_closes_sg_ready_1(tc: TestContext):
    """Temperature trigger -> close SG Ready 1."""

    set_sg_ready_direct(tc, 1, False)
    wait_for_sg_ready(tc, 1, False)

    task = make_task(
        trigger=make_temp_trigger(comparison=0, value_c10=-100),
        action=make_sg_ready_action(index=1, closed=True),
    )
    set_automation_config(tc, [task])
    time.sleep(1)

    push_temperatures(tc, next_temp())
    time.sleep(1)

    wait_for_sg_ready(tc, 1, True)


def test_03_relay_trigger_sg_ready_action(tc: TestContext):
    """Relay state change triggers SG Ready action.

    Rule: when relay 0 closes -> close SG Ready 0.
    Activate by directly closing relay 0 via outputs_update.
    """

    reset_all_outputs(tc)

    task = make_task(
        trigger=make_relay_trigger(index=0, closed=True),
        action=make_sg_ready_action(index=0, closed=True),
    )
    set_automation_config(tc, [task])
    time.sleep(1)

    # Close relay 0 directly to fire the trigger
    set_relay_direct(tc, 0, True)

    wait_for_sg_ready(tc, 0, True)


def test_04_sg_ready_trigger_relay_action(tc: TestContext):
    """SG Ready state change triggers relay action.

    Rule: when SG Ready 0 closes -> close relay 1.
    Activate by directly closing SG Ready 0 via outputs_update.
    """

    reset_all_outputs(tc)

    task = make_task(
        trigger=make_sg_ready_trigger(index=0, closed=True),
        action=make_relay_action(index=1, closed=True),
    )
    set_automation_config(tc, [task])
    time.sleep(1)

    # Close SG Ready 0 directly
    set_sg_ready_direct(tc, 0, True)

    wait_for_relay(tc, 1, True)


def test_05_relay_open_trigger(tc: TestContext):
    """Relay opening triggers an action.

    Rule: when relay 0 opens -> close SG Ready 1.
    """

    reset_all_outputs(tc)
    # First close relay 0
    set_relay_direct(tc, 0, True)
    wait_for_relay(tc, 0, True)

    task = make_task(
        trigger=make_relay_trigger(index=0, closed=False),
        action=make_sg_ready_action(index=1, closed=True),
    )
    set_automation_config(tc, [task])
    time.sleep(1)

    # Now open relay 0 to fire the trigger
    set_relay_direct(tc, 0, False)

    wait_for_sg_ready(tc, 1, True)


def test_06_sg_ready_open_trigger(tc: TestContext):
    """SG Ready opening triggers an action.

    Rule: when SG Ready 1 opens -> close relay 0.
    """

    reset_all_outputs(tc)
    # First close SG Ready 1
    set_sg_ready_direct(tc, 1, True)
    wait_for_sg_ready(tc, 1, True)

    task = make_task(
        trigger=make_sg_ready_trigger(index=1, closed=False),
        action=make_relay_action(index=0, closed=True),
    )
    set_automation_config(tc, [task])
    time.sleep(1)

    # Open SG Ready 1 to fire the trigger
    set_sg_ready_direct(tc, 1, False)

    wait_for_relay(tc, 0, True)


def test_07_both_relays_and_sg_ready(tc: TestContext):
    """Four rules controlling all outputs.

    Rule 1: temp > -10 -> close relay 0
    Rule 2: temp > -10 -> close relay 1
    Rule 3: temp > -10 -> close SG Ready 0
    Rule 4: temp > -10 -> close SG Ready 1
    """

    reset_all_outputs(tc)

    tasks = [
        make_task(
            trigger=make_temp_trigger(comparison=0, value_c10=-100),
            action=make_relay_action(index=0, closed=True),
        ),
        make_task(
            trigger=make_temp_trigger(comparison=0, value_c10=-100),
            action=make_relay_action(index=1, closed=True),
        ),
        make_task(
            trigger=make_temp_trigger(comparison=0, value_c10=-100),
            action=make_sg_ready_action(index=0, closed=True),
        ),
        make_task(
            trigger=make_temp_trigger(comparison=0, value_c10=-100),
            action=make_sg_ready_action(index=1, closed=True),
        ),
    ]
    set_automation_config(tc, tasks)
    time.sleep(1)

    push_temperatures(tc, next_temp())
    time.sleep(1)

    for idx in range(2):
        wait_for_relay(tc, idx, True)
    for idx in range(2):
        wait_for_sg_ready(tc, idx, True)


def test_08_modify_sg_ready_rule(tc: TestContext):
    """Modify SG Ready rule at runtime: change from close to open."""

    reset_all_outputs(tc)

    # First: close SG Ready 0 via temperature trigger
    task = make_task(
        trigger=make_temp_trigger(comparison=0, value_c10=-100),
        action=make_sg_ready_action(index=0, closed=True),
    )
    set_automation_config(tc, [task])
    time.sleep(1)

    push_temperatures(tc, next_temp())
    time.sleep(1)

    wait_for_sg_ready(tc, 0, True)

    # Now modify: open SG Ready 0
    task = make_task(
        trigger=make_temp_trigger(comparison=0, value_c10=-100),
        action=make_sg_ready_action(index=0, closed=False),
    )
    set_automation_config(tc, [task])
    time.sleep(1)

    push_temperatures(tc, next_temp())
    time.sleep(1)

    wait_for_sg_ready(tc, 0, False)


cleanup = ExitStack()


def suite_setup(tc: TestContext):
    prepare_automation(tc, cleanup, 'em_v2', 'temperatures', sg_ready=True)


def teardown(tc: TestContext):
    reset_outputs(tc, sg_ready=True)


def suite_teardown(tc: TestContext):
    cleanup.close()


if __name__ == "__main__":
    run_testsuite(locals())
