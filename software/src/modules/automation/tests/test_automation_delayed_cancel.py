#!/usr/bin/env -S uv run --group tests --script
"""Integration tests for cancellation of pending actions on config changes."""

from contextlib import ExitStack
import time

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')

from software.src.modules.automation.tests._common import (
    assert_print_count,
    assert_trigger_status,
    clear_automation,
    clear_automation as teardown,
    log_marker,
    prepare_automation,
    set_automation_config,
    wait_for_print,
)
from software.test_runner.test_context import (
    TestContext,
    make_automation_http_trigger,
    make_automation_print_action,
    make_automation_task,
    run_testsuite,
)


def delayed_task(suffix, marker, delay):
    return make_automation_task(make_automation_http_trigger(suffix), make_automation_print_action(marker), delay)


def test_01_config_change_cancels_pending_delayed_action(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [delayed_task('cancel_me', marker, 4)])
    assert_trigger_status(tc, 'cancel_me')

    clear_automation(tc)
    time.sleep(5)
    assert_print_count(tc, marker, count=0)


def test_02_new_rules_work_after_cancellation(tc: TestContext):
    old_marker = log_marker()
    new_marker = log_marker()
    set_automation_config(tc, [delayed_task('old_rule', old_marker, 4)])
    assert_trigger_status(tc, 'old_rule')

    set_automation_config(tc, [delayed_task('new_rule', new_marker, 0)])
    assert_trigger_status(tc, 'new_rule')
    wait_for_print(tc, new_marker, timeout=2)

    time.sleep(5)
    assert_print_count(tc, old_marker, count=0)


def test_03_multiple_pending_actions_all_cancelled(tc: TestContext):
    first_marker = log_marker()
    second_marker = log_marker()
    set_automation_config(tc, [
        delayed_task('multi_a', first_marker, 4),
        delayed_task('multi_b', second_marker, 5),
    ])
    assert_trigger_status(tc, 'multi_a')
    assert_trigger_status(tc, 'multi_b')

    clear_automation(tc)
    time.sleep(6)
    assert_print_count(tc, first_marker, count=0)
    assert_print_count(tc, second_marker, count=0)


def test_04_uninterrupted_delayed_action_still_fires(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [delayed_task('no_cancel', marker, 3)])
    assert_trigger_status(tc, 'no_cancel')

    time.sleep(1)
    assert_print_count(tc, marker, count=0)
    wait_for_print(tc, marker)


def test_05_rapid_config_changes_with_pending_actions(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [delayed_task('rapid', marker, 4)])
    assert_trigger_status(tc, 'rapid')

    for i in range(3):
        set_automation_config(tc, [delayed_task(f'rapid_v{i}', marker, 4)], wait=False)

    time.sleep(5)
    assert_print_count(tc, marker, count=0)


def test_06_cancel_then_retrigger_same_rule(tc: TestContext):
    marker = log_marker()
    task = delayed_task('refire', marker, 5)
    set_automation_config(tc, [task])
    assert_trigger_status(tc, 'refire')

    time.sleep(2)
    set_automation_config(tc, [task])
    assert_trigger_status(tc, 'refire')

    # The original deadline passes before the new action is due.
    time.sleep(3.5)
    assert_print_count(tc, marker, count=0)
    wait_for_print(tc, marker)


cleanup = ExitStack()


def suite_setup(tc: TestContext):
    prepare_automation(tc, cleanup, 'http')


def suite_teardown(tc: TestContext):
    cleanup.close()


if __name__ == '__main__':
    run_testsuite(locals())
