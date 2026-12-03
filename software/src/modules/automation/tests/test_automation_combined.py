#!/usr/bin/env -S uv run --group tests --script
"""Integration tests for mixed triggers, rule replacement, and relay chains."""

from contextlib import ExitStack

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')

from software.src.modules.automation.tests._common import (
    assert_print_count,
    assert_trigger_status,
    clear_automation,
    get_automation_config,
    get_relay_state,
    log_marker,
    make_dap_trigger_absolute,
    make_relay_action,
    make_relay_trigger,
    make_temp_trigger,
    prepare_automation,
    push_prices,
    push_temperatures,
    reset_outputs,
    set_automation_config,
    set_relay_direct,
    wait_for_print,
    wait_for_relay,
)
from software.test_runner.test_context import (
    TestContext,
    make_automation_http_trigger as make_http_trigger,
    make_automation_print_action as make_print_action,
    make_automation_task as make_task,
    run_testsuite,
)


def test_01_http_and_temp_coexist(tc: TestContext):
    with ExitStack() as temperature_cleanup:
        prepare_automation(tc, temperature_cleanup, 'temperatures')
        http_marker = log_marker()
        temp_marker = log_marker()
        set_automation_config(tc, [
            make_task(make_http_trigger('coexist'), make_print_action(http_marker)),
            make_task(make_temp_trigger(comparison=0, value_c10=-100), make_print_action(temp_marker)),
        ])

        assert_trigger_status(tc, 'coexist')
        wait_for_print(tc, http_marker)
        assert_print_count(tc, temp_marker, count=0)

        push_temperatures(tc, 510)
        wait_for_print(tc, temp_marker)


def test_02_one_trigger_two_actions(tc: TestContext):
    first_marker = log_marker()
    second_marker = log_marker()
    trigger = make_http_trigger('both_actions')
    set_automation_config(tc, [
        make_task(trigger, make_print_action(first_marker)),
        make_task(trigger, make_print_action(second_marker)),
    ])

    assert_trigger_status(tc, 'both_actions')
    wait_for_print(tc, first_marker)
    wait_for_print(tc, second_marker)


def test_03_chain_reaction(tc: TestContext):
    """Closing relay 0 via HTTP triggers an action that closes relay 1."""
    with ExitStack() as relay_cleanup:
        prepare_automation(tc, relay_cleanup, 'em_v2')
        reset_outputs(tc)
        set_automation_config(tc, [
            make_task(make_http_trigger('chain_start'), make_relay_action(0, True)),
            make_task(make_relay_trigger(0, True), make_relay_action(1, True)),
        ])

        assert_trigger_status(tc, 'chain_start')
        wait_for_relay(tc, 0, True)
        wait_for_relay(tc, 1, True)


def test_04_dap_and_http_mixed(tc: TestContext):
    with ExitStack() as dap_cleanup:
        prepare_automation(tc, dap_cleanup, 'day_ahead_prices', 'ntp')
        push_prices(tc, 1000)
        http_marker = log_marker()
        dap_marker = log_marker()
        set_automation_config(tc, [
            make_task(make_http_trigger('dap_mix'), make_print_action(http_marker)),
            make_task(make_dap_trigger_absolute(comparison=0, value_ct=5), make_print_action(dap_marker)),
        ])

        assert_trigger_status(tc, 'dap_mix')
        wait_for_print(tc, http_marker)
        assert_print_count(tc, dap_marker, count=0)

        push_prices(tc, 10000)
        wait_for_print(tc, dap_marker)


def test_05_max_rules_print(tc: TestContext):
    # The firmware's automation_max_rules option defaults to 14.
    markers = [log_marker() for _ in range(14)]
    set_automation_config(tc, [
        make_task(make_http_trigger(f'max_{i}'), make_print_action(marker))
        for i, marker in enumerate(markers)
    ])

    for i, marker in enumerate(markers):
        assert_trigger_status(tc, f'max_{i}')
        wait_for_print(tc, marker)


def test_06_empty_config_no_handlers(tc: TestContext):
    clear_automation(tc)

    assert_trigger_status(tc, 'nonexistent', status=404)
    tc.assert_eq({'tasks': []}, get_automation_config(tc))


def test_07_replace_config_old_stops(tc: TestContext):
    old_marker = log_marker()
    new_marker = log_marker()
    set_automation_config(tc, [make_task(make_http_trigger('old_trigger'), make_print_action(old_marker))])
    assert_trigger_status(tc, 'old_trigger')
    wait_for_print(tc, old_marker)

    set_automation_config(tc, [make_task(make_http_trigger('new_trigger'), make_print_action(new_marker))])
    assert_trigger_status(tc, 'old_trigger', status=404)
    assert_trigger_status(tc, 'new_trigger')
    wait_for_print(tc, new_marker)
    assert_print_count(tc, old_marker)


def test_08_same_action_different_triggers(tc: TestContext):
    with ExitStack() as temperature_cleanup:
        prepare_automation(tc, temperature_cleanup, 'temperatures')
        marker = log_marker()
        action = make_print_action(marker)
        set_automation_config(tc, [
            make_task(make_http_trigger('same_action'), action),
            make_task(make_temp_trigger(comparison=0, value_c10=-100), action),
        ])

        assert_trigger_status(tc, 'same_action')
        wait_for_print(tc, marker)

        push_temperatures(tc, 520)
        wait_for_print(tc, marker, count=2)


def test_09_rapid_config_replacement(tc: TestContext):
    marker = log_marker()
    for i in range(5):
        set_automation_config(tc, [
            make_task(make_http_trigger(f'rapid_{i}'), make_print_action(marker)),
        ], wait=False)

    for i in range(4):
        assert_trigger_status(tc, f'rapid_{i}', status=404)
    assert_trigger_status(tc, 'rapid_4')
    wait_for_print(tc, marker)


def test_10_reverse_chain(tc: TestContext):
    """Opening relay 0 after HTTP closed it triggers a relay 1 action."""
    with ExitStack() as relay_cleanup:
        prepare_automation(tc, relay_cleanup, 'em_v2')
        reset_outputs(tc)
        set_automation_config(tc, [
            make_task(make_http_trigger('rev_chain'), make_relay_action(0, True)),
            make_task(make_relay_trigger(0, False), make_relay_action(1, True)),
        ])

        assert_trigger_status(tc, 'rev_chain')
        wait_for_relay(tc, 0, True)
        tc.assert_false(get_relay_state(tc, 1))

        set_relay_direct(tc, 0, False)
        wait_for_relay(tc, 1, True)


cleanup = ExitStack()


def suite_setup(tc: TestContext):
    prepare_automation(tc, cleanup, 'http')


def teardown(tc: TestContext):
    clear_automation(tc)


def suite_teardown(tc: TestContext):
    cleanup.close()


if __name__ == '__main__':
    run_testsuite(locals())
