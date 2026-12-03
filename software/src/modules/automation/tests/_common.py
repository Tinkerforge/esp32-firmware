from contextlib import ExitStack
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from software.test_runner.test_context import (
    TestContext,
    midnight_today_minutes,
)


HEATING_SGR_FIELDS = ('pv_excess_control', 'yield_forecast', 'p14enwg', 'blocking', 'extended', 'enable_heating_curve')
PUSH_INPUTS = {'temperatures': 'temperatures', 'day_ahead_prices': 'prices'}


def restore_push_input(tc: TestContext, module, field, config, data):
    if tc.api(f'{module}/{field}', timeout=5) == data:
        return
    if data[field]:
        tc.api(f'{module}/{field}_update', data, timeout=10)
    else:
        # Neither push endpoint accepts an empty series. Disabling the input clears it.
        path = f'{module}/config_update'
        try:
            tc.api(path, {**config, 'enable': False}, timeout=10)
        finally:
            tc.api(path, config, timeout=10)


def prepare_automation(tc: TestContext, cleanup: ExitStack, *modules: str, sg_ready=False):
    available = tc.require_modules('automation', *modules)
    if any(module in modules for module in ('temperatures', 'day_ahead_prices', 'ntp')):
        tc.wait_for_clock_synced()
    original = get_automation_config(tc)

    changes = []
    push_inputs = []
    for module in modules:
        if module not in PUSH_INPUTS:
            continue
        path = f'{module}/config'
        config = tc.api(path, timeout=5)
        updated = {**config, 'enable': True, 'source': 1}
        if module == 'day_ahead_prices' and 'enable_calendar' in config:
            updated['enable_calendar'] = False
        if config != updated:
            changes.append((path, config, updated))
        if config['enable'] and config['source'] == 1:
            push_inputs.append((module, PUSH_INPUTS[module], updated))

    if sg_ready and available.get('heating'):
        path = 'heating/config'
        config = tc.api(path, timeout=5)
        if any(config.get(field, False) for field in HEATING_SGR_FIELDS):
            changes.append((path, config, {**config, **dict.fromkeys(HEATING_SGR_FIELDS, False)}))

    cleanup.callback(set_automation_config, tc, original['tasks'], wait=False)
    for path, config, _ in changes:
        cleanup.callback(tc.api, f'{path}_update', config, timeout=10)

    clear_automation(tc)
    for path, _, updated in changes:
        tc.api(f'{path}_update', updated, timeout=10)
    if changes:
        time.sleep(1)

    # Disabling the price calendar exposes the raw pushed prices for the snapshot.
    for module, field, config in push_inputs:
        data = tc.api(f'{module}/{field}', timeout=5)
        cleanup.callback(restore_push_input, tc, module, field, config, data)

    if 'em_v2' in modules:
        cleanup.callback(reset_outputs, tc, sg_ready=sg_ready)
    else:
        cleanup.callback(clear_automation, tc)


def reset_outputs(tc: TestContext, *, sg_ready=False):
    try:
        clear_automation(tc)
    finally:
        sg = 0 if sg_ready else 255
        tc.api('energy_manager/outputs_update', [sg, sg, 0, 0], timeout=10)
        tc.wait_for(lambda: tc.assert_eq([False, False], tc.api('energy_manager/state/relays', timeout=5)))
        if sg_ready:
            tc.wait_for(lambda: tc.assert_eq([False, False], tc.api('energy_manager/state/sg_ready_outputs', timeout=5)))


def clear_automation(tc: TestContext):
    set_automation_config(tc, [])


def get_text(tc: TestContext, path):
    return tc.http_request('GET', f'/{path}', timeout=5).decode('utf-8', errors='replace')


def log_marker():
    return f'AUTOTEST_{uuid4().hex}'


def assert_print_count(tc: TestContext, marker, count=1):
    actual = get_text(tc, 'event_log').count(marker)
    if actual != count:
        tc.fail(f'Expected {count} occurrences of {marker} in event log, found {actual}')


def wait_for_print(tc: TestContext, marker, count=1, *, timeout=5):
    tc.wait_for(lambda: assert_print_count(tc, marker, count), timeout=timeout)


def send_trigger(tc: TestContext, suffix, method='GET', payload=None):
    # These cases assert exact HTTP status codes, including on success.
    data = payload.encode('utf-8') if payload else None
    headers = {'Content-Type': 'text/plain'} if data else {}
    request = Request(f'http://{tc._esp_host}/automation_trigger/{suffix}', data=data, method=method, headers=headers)
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, response.read().decode('utf-8', errors='replace')
    except HTTPError as error:
        return error.code, error.read().decode('utf-8', errors='replace')


def assert_trigger_status(tc: TestContext, suffix, *, status=200, method='GET', payload=None):
    actual, body = send_trigger(tc, suffix, method, payload)
    if actual != status:
        tc.fail(f'{method} /automation_trigger/{suffix} returned HTTP {actual}, expected {status}: {body}')


def get_relay_state(tc: TestContext, index=0):
    return tc.api('energy_manager/state', timeout=5)['relays'][index]


def set_relay_direct(tc: TestContext, index, closed):
    payload = [255, 255, 255, 255]
    payload[2 + index] = 1 if closed else 0
    tc.api('energy_manager/outputs_update', payload, timeout=10)


def wait_for_relay(tc: TestContext, index, expected, timeout=15, poll_interval=0.5) -> None:
    tc.wait_for(
        lambda: tc.assert_eq(expected, get_relay_state(tc, index)),
        timeout=timeout,
        poll_delay=poll_interval,
    )


def get_automation_config(tc: TestContext):
    return tc.api('automation/config', timeout=5)


def set_automation_config(tc: TestContext, tasks, *, wait=True):
    tc.api('automation/config_update', {'tasks': tasks}, timeout=10)
    if wait:
        tc.wait_for(lambda: tc.assert_eq([0] * len(tasks), tc.api('automation/state/last_run', timeout=5)))


def push_temperatures(tc: TestContext, value_c10):
    # Force a change even when a test is run in isolation twice in succession.
    if tc.api('temperatures/state/current', timeout=5) == value_c10:
        value_c10 += 1
    tc.api('temperatures/temperatures_update', {
        'first_date': midnight_today_minutes(),
        'temperatures': [value_c10] * 48,
    }, timeout=10)


def push_prices(tc: TestContext, current_price, *, other_hours=None):
    """Push hourly prices in thousandths of a cent per kWh."""
    now = tc.api('ntp/state/time', timeout=5)
    first_date = midnight_today_minutes(now * 60)
    current_hour = (now - first_date) // 60

    # Price triggers run only when the current price changes.
    if tc.api('day_ahead_prices/state/current_price', timeout=5) == current_price:
        current_price += 1

    baseline = current_price if other_hours is None else other_hours
    prices = [baseline] * 48
    # Also set the following slot in case the update crosses an hour boundary.
    prices[current_hour:current_hour + 2] = [current_price, current_price]
    tc.api('day_ahead_prices/prices_update', {
        'first_date': first_date,
        'resolution': 1,  # 60 minutes
        'prices': prices,
    }, timeout=10)
    tc.wait_for(lambda: tc.assert_eq(current_price, tc.api('day_ahead_prices/state/current_price', timeout=5)))


def make_temp_trigger(comparison, value_c10, temp_type=0):
    return [23, {'type': temp_type, 'comparison': comparison, 'value': value_c10}]


def make_dap_trigger_absolute(comparison, value_ct):
    return [20, {'type': 1, 'comparison': comparison, 'value': value_ct}]


def make_relay_trigger(index, closed):
    return [21, {'index': index, 'closed': closed}]


def make_relay_action(index, closed):
    return [13, {'index': index, 'closed': closed}]
