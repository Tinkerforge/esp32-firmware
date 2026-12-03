#!/usr/bin/env -S uv run --group tests --script
"""Integration tests for automation action delays and retrigger suppression."""

from contextlib import ExitStack
import time

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')

from software.src.modules.automation.tests._common import (
    assert_print_count,
    assert_trigger_status,
    clear_automation as teardown,
    log_marker,
    make_temp_trigger,
    prepare_automation,
    push_temperatures,
    set_automation_config,
    wait_for_print,
)
from software.test_runner.test_context import (
    TestContext,
    make_automation_http_trigger as make_http_trigger,
    make_automation_print_action as make_print_action,
    make_automation_task as make_task,
    run_testsuite,
)


def wait_for_delayed_print(tc: TestContext, marker, started, delay, *, count=1):
    # Allow for HTTP and event log polling latency in the observed time.
    latest = delay + 2
    wait_for_print(tc, marker, count=count, timeout=max(0, latest - (time.monotonic() - started)))
    elapsed = time.monotonic() - started
    tc.assert_ge(delay - 0.25, elapsed)
    tc.assert_le(latest, elapsed)


def test_01_delay_defers_action(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [make_task(make_http_trigger('delay_3s'), make_print_action(marker), delay=3)])

    started = time.monotonic()
    assert_trigger_status(tc, 'delay_3s')
    wait_for_delayed_print(tc, marker, started, delay=3)


def test_02_zero_delay_immediate(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [make_task(make_http_trigger('delay_0'), make_print_action(marker))])

    assert_trigger_status(tc, 'delay_0')
    wait_for_print(tc, marker, timeout=2)


def test_03_cooldown_suppresses_retrigger(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [make_task(make_http_trigger('cooldown'), make_print_action(marker), delay=4)])

    started = time.monotonic()
    assert_trigger_status(tc, 'cooldown')
    time.sleep(1)
    # While the action is pending the rule is skipped before HTTP matching.
    assert_trigger_status(tc, 'cooldown', status=404)
    wait_for_delayed_print(tc, marker, started, delay=4)
    time.sleep(1.5)
    assert_print_count(tc, marker)

    started = time.monotonic()
    assert_trigger_status(tc, 'cooldown')
    wait_for_delayed_print(tc, marker, started, delay=4, count=2)


def test_04_two_rules_different_delays(tc: TestContext):
    fast = log_marker()
    slow = log_marker()
    set_automation_config(tc, [
        make_task(make_http_trigger('fast'), make_print_action(fast)),
        make_task(make_http_trigger('slow'), make_print_action(slow), delay=3),
    ])

    started = time.monotonic()
    assert_trigger_status(tc, 'slow')
    assert_trigger_status(tc, 'fast')
    wait_for_print(tc, fast, timeout=2)
    assert_print_count(tc, slow, count=0)
    wait_for_delayed_print(tc, slow, started, delay=3)


def test_05_delay_with_temperature_trigger(tc: TestContext):
    with ExitStack() as temperature_cleanup:
        prepare_automation(tc, temperature_cleanup, 'temperatures')
        marker = log_marker()
        set_automation_config(tc, [
            make_task(make_temp_trigger(comparison=0, value_c10=-100), make_print_action(marker), delay=3),
        ])

        started = time.monotonic()
        push_temperatures(tc, 310)
        wait_for_delayed_print(tc, marker, started, delay=3)


def test_06_config_change_resets_cooldown(tc: TestContext):
    old_marker = log_marker()
    new_marker = log_marker()
    trigger = make_http_trigger('reset_cd')

    set_automation_config(tc, [make_task(trigger, make_print_action(old_marker), delay=5)])
    assert_trigger_status(tc, 'reset_cd')
    assert_trigger_status(tc, 'reset_cd', status=404)

    set_automation_config(tc, [make_task(trigger, make_print_action(new_marker), delay=5)])
    started = time.monotonic()
    assert_trigger_status(tc, 'reset_cd')
    wait_for_delayed_print(tc, new_marker, started, delay=5)
    assert_print_count(tc, old_marker, count=0)


def test_07_delay_no_early_fire(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [make_task(make_http_trigger('delay_6s'), make_print_action(marker), delay=6)])

    started = time.monotonic()
    assert_trigger_status(tc, 'delay_6s')
    wait_for_delayed_print(tc, marker, started, delay=6)


def test_08_modify_delay_at_runtime(tc: TestContext):
    marker = log_marker()
    task = make_task(make_http_trigger('mod_delay'), make_print_action(marker), delay=5)
    set_automation_config(tc, [task])
    started = time.monotonic()
    assert_trigger_status(tc, 'mod_delay')
    wait_for_delayed_print(tc, marker, started, delay=5)

    task['delay'] = 0
    set_automation_config(tc, [task])
    assert_trigger_status(tc, 'mod_delay')
    wait_for_print(tc, marker, count=2, timeout=2)


cleanup = ExitStack()


def suite_setup(tc: TestContext):
    prepare_automation(tc, cleanup, 'http')


def suite_teardown(tc: TestContext):
    cleanup.close()


if __name__ == '__main__':
    run_testsuite(locals())
