#!/usr/bin/env -S uv run --group tests --script

# Tests for push api

import time
import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext, midnight_today_minutes
from software.src.modules.day_ahead_prices.tests._common import make_prices, SLOTS_TOTAL
from software.src.modules.day_ahead_prices.generated.price_source_enum import PriceSource
from software.src.modules.day_ahead_prices.generated.resolution_enum import Resolution


def suite_setup(tc: TestContext):
    tc.require_modules('day_ahead_prices')
    config = tc.api('day_ahead_prices/config')
    config['enable'] = True
    config['source'] = PriceSource.PUSH
    tc.api('day_ahead_prices/config_update', config)

    # Zero out calendar price
    tc.api('day_ahead_prices/calendar', {'prices': [0] * SLOTS_TOTAL})


def test_push_60min(tc: TestContext):
    tc.set_test_timeout(30)

    resolution_minutes = 60
    resolution_enum = Resolution.MIN60
    hours = 48
    slots_per_hour = 60 // resolution_minutes
    count = hours * slots_per_hour

    first_date = midnight_today_minutes()
    prices = make_prices(count)

    payload = {
        'first_date': first_date,
        'resolution': resolution_enum,
        'prices': prices,
    }

    tc.api('day_ahead_prices/prices_update', payload, timeout=10)

    prices_state = tc.api('day_ahead_prices/prices')
    tc.assert_eq(first_date, prices_state.get('first_date'))
    tc.assert_eq(resolution_enum, prices_state.get('resolution'))
    tc.assert_eq(count, len(prices_state.get('prices', [])))
    tc.assert_eq(prices, prices_state.get('prices'))


def test_push_15min(tc: TestContext):
    tc.set_test_timeout(30)

    resolution_minutes = 15
    resolution_enum = Resolution.MIN15
    hours = 48
    slots_per_hour = 60 // resolution_minutes
    count = hours * slots_per_hour

    first_date = midnight_today_minutes()
    prices = make_prices(count)

    payload = {
        'first_date': first_date,
        'resolution': resolution_enum,
        'prices': prices,
    }

    tc.api('day_ahead_prices/prices_update', payload, timeout=10)

    prices_state = tc.api('day_ahead_prices/prices')
    tc.assert_eq(first_date, prices_state.get('first_date'))
    tc.assert_eq(resolution_enum, prices_state.get('resolution'))
    tc.assert_eq(count, len(prices_state.get('prices', [])))
    tc.assert_eq(prices, prices_state.get('prices'))

if __name__ == '__main__':
    run_testsuite(locals())
