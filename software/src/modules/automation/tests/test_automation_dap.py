#!/usr/bin/env -S uv run --group tests --script
"""Integration tests for absolute and relative day-ahead price triggers."""

from contextlib import ExitStack

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')

from software.src.modules.automation.tests._common import (
    assert_print_count,
    clear_automation,
    get_automation_config,
    log_marker,
    make_dap_trigger_absolute,
    prepare_automation,
    push_prices,
    set_automation_config,
    wait_for_print,
)
from software.test_runner.test_context import (
    TestContext,
    make_automation_print_action as make_print_action,
    make_automation_task as make_task,
    run_testsuite,
)
from software.src.modules.automation.generated.automation_trigger_id_enum import AutomationTriggerID


def make_dap_trigger_average(comparison, value_pct):
    return [AutomationTriggerID.DAY_AHEAD_PRICE_NOW, {'type': 0, 'comparison': comparison, 'value': value_pct}]


def test_01_price_gt_absolute(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [
        make_task(make_dap_trigger_absolute(comparison=0, value_ct=5), make_print_action(marker)),
    ])

    push_prices(tc, 8000, other_hours=3000)
    wait_for_print(tc, marker)


def test_02_price_lt_absolute(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [
        make_task(make_dap_trigger_absolute(comparison=1, value_ct=10), make_print_action(marker)),
    ])

    push_prices(tc, 3000, other_hours=5000)
    wait_for_print(tc, marker)


def test_03_price_condition_not_met(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [
        make_task(make_dap_trigger_absolute(comparison=0, value_ct=15), make_print_action(marker)),
    ])

    push_prices(tc, 5000)
    assert_print_count(tc, marker, count=0)


def test_04_modify_dap_rule(tc: TestContext):
    old_marker = log_marker()
    new_marker = log_marker()
    trigger = make_dap_trigger_absolute(comparison=0, value_ct=5)

    set_automation_config(tc, [make_task(trigger, make_print_action(old_marker))])
    push_prices(tc, 8000)
    wait_for_print(tc, old_marker)

    set_automation_config(tc, [make_task(trigger, make_print_action(new_marker))])
    push_prices(tc, 9000)
    wait_for_print(tc, new_marker)
    assert_print_count(tc, old_marker)


def test_05_price_avg_trigger(tc: TestContext):
    # Load a known daily average before publishing the new current price.
    push_prices(tc, 5000)
    marker = log_marker()
    set_automation_config(tc, [
        make_task(make_dap_trigger_average(comparison=0, value_pct=120), make_print_action(marker)),
    ])

    push_prices(tc, 8000, other_hours=5000)
    wait_for_print(tc, marker)


def test_06_price_at_avg_no_fire(tc: TestContext):
    push_prices(tc, 5000)
    marker = log_marker()
    set_automation_config(tc, [
        make_task(make_dap_trigger_average(comparison=0, value_pct=120), make_print_action(marker)),
    ])

    push_prices(tc, 5002)
    assert_print_count(tc, marker, count=0)


def test_07_multiple_dap_rules(tc: TestContext):
    first_marker = log_marker()
    second_marker = log_marker()
    trigger = make_dap_trigger_absolute(comparison=0, value_ct=3)
    set_automation_config(tc, [
        make_task(trigger, make_print_action(first_marker)),
        make_task(trigger, make_print_action(second_marker)),
    ])

    push_prices(tc, 7000)
    wait_for_print(tc, first_marker)
    wait_for_print(tc, second_marker)


def test_08_delete_dap_rules(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [
        make_task(make_dap_trigger_absolute(comparison=0, value_ct=3), make_print_action(marker)),
    ])

    clear_automation(tc)
    tc.assert_eq({'tasks': []}, get_automation_config(tc))
    push_prices(tc, 7000)
    assert_print_count(tc, marker, count=0)


cleanup = ExitStack()


def suite_setup(tc: TestContext):
    prepare_automation(tc, cleanup, 'day_ahead_prices', 'ntp')


def teardown(tc: TestContext):
    clear_automation(tc)


def suite_teardown(tc: TestContext):
    cleanup.close()


if __name__ == '__main__':
    run_testsuite(locals())
