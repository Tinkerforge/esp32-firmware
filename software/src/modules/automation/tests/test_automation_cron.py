#!/usr/bin/env -S uv run --group tests --script
"""Integration tests for cron triggers using the device's local time."""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')

from software.src.modules.automation.tests._common import (
    assert_print_count,
    clear_automation as teardown,
    log_marker,
    prepare_automation,
    set_automation_config,
    wait_for_print,
)
from software.test_runner.test_context import (
    TestContext,
    make_automation_print_action,
    make_automation_task,
    run_testsuite,
)
from software.src.modules.automation.generated.automation_trigger_id_enum import AutomationTriggerID


def next_cron_time(tc: TestContext):
    tz = ZoneInfo(tc.api('ntp/config', timeout=5)['timezone'])
    rtc = tc.api('rtc/time', timeout=5)
    now = datetime(rtc['year'], rtc['month'], rtc['day'], rtc['hour'], rtc['minute'], rtc['second'], tzinfo=timezone.utc)
    # Give the scheduler time to see the current minute before it changes.
    minutes = 1 if now.second < 55 else 2
    return (now.replace(second=0) + timedelta(minutes=minutes)).astimezone(tz)


def cron_print_task(when, marker):
    trigger = [AutomationTriggerID.CRON, {'mday': -1, 'wday': -1, 'hour': when.hour, 'minute': when.minute}]
    return make_automation_task(trigger, make_automation_print_action(marker))


def test_01_cron_fires_at_next_minute(tc: TestContext):
    target = next_cron_time(tc)
    marker = log_marker()
    set_automation_config(tc, [cron_print_task(target, marker)])

    wait_for_print(tc, marker, timeout=75)
    tc.assert_eq(int(target.timestamp()) // 60, tc.api('ntp/state/time', timeout=5))


def test_02_cron_wrong_minute_no_fire(tc: TestContext):
    target = next_cron_time(tc)
    matching = log_marker()
    wrong_minute = log_marker()
    wrong_hour = log_marker()
    set_automation_config(tc, [
        cron_print_task(target.replace(minute=(target.minute + 15) % 60), wrong_minute),
        cron_print_task(target.replace(hour=(target.hour + 1) % 24), wrong_hour),
        cron_print_task(target, matching),
    ])

    # The matching rule follows both negative controls in the same scheduler pass.
    wait_for_print(tc, matching, timeout=75)
    assert_print_count(tc, wrong_minute, count=0)
    assert_print_count(tc, wrong_hour, count=0)


cleanup = ExitStack()


def suite_setup(tc: TestContext):
    prepare_automation(tc, cleanup, 'ntp')


def suite_teardown(tc: TestContext):
    cleanup.close()


if __name__ == '__main__':
    run_testsuite(locals())
