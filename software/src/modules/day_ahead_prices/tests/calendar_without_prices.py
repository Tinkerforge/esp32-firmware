#!/usr/bin/env -S uv run --group tests --script

# Tests for calendar prices

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext, midnight_today_minutes
from software.src.modules.day_ahead_prices.generated.price_source_enum import PriceSource
from software.src.modules.day_ahead_prices.generated.resolution_enum import Resolution

old_calendar = None

def suite_setup(tc: TestContext):
    global old_calendar
    tc.require_modules('day_ahead_prices')
    old_calendar = tc.api('day_ahead_prices/calendar')

# Firmwares pre c13bf1a3 did crash when enabling calendar in config
# but not writing to dap/calendar api.
def test_calendar_enabled_without_prices(tc: TestContext):
    tc.api('config/reset', "day_ahead_prices/calendar")

    config = tc.api('day_ahead_prices/config')
    config['enable'] = True
    config['source'] = PriceSource.PUSH
    config['enable_calendar'] = True
    tc.api('day_ahead_prices/config_update', config)

    # Clear any leftover spot prices
    tc.api('day_ahead_prices/prices_update', {
        'first_date': midnight_today_minutes(),
        'resolution': Resolution.MIN15,
        'prices': [123] * 192,
    })

    # Read back to be sure old calendar was not applied (and ESP did not crash)
    tc.assert_eq([123] * 192, tc.api('day_ahead_prices/prices/prices'))

    tc.reboot()

    tc.assert_eq([], tc.api('day_ahead_prices/prices/prices'))

    tc.api('day_ahead_prices/prices_update', {
        'first_date': midnight_today_minutes(),
        'resolution': Resolution.MIN15,
        'prices': [123] * 192,
    })

    tc.assert_eq([123] * 192, tc.api('day_ahead_prices/prices/prices'))


def suite_teardown(tc: TestContext):
    if old_calendar and len(old_calendar['prices']) > 0:
        tc.api('day_ahead_prices/calendar', old_calendar)

if __name__ == '__main__':
    run_testsuite(locals())
