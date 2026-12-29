#!/usr/bin/env -S uv run --group tests --script

from contextlib import ExitStack, contextmanager
import struct

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.charge_manager.generated.cm_phase_rotation_enum import CMPhaseRotation


CONFIG_PATH = 'charge_manager/config'
LOW_LEVEL_CONFIG_PATH = 'charge_manager/low_level_config'
STATE_PATH = 'charge_manager/state'
AVAILABLE_CURRENT_PATH = 'charge_manager/available_current'
CHARGER_NAME_ENTRY = struct.Struct('<I32s')
MAX_CHARGERS = 64
NOT_CONFIGURED = 0
ACTIVE = 1


def charger(host: str, *, name: str = 'Config test', rot: int = CMPhaseRotation.UNKNOWN, uid: int = 0) -> dict:
    return {'host': host, 'name': name, 'rot': rot, 'uid': uid}


CHARGERS = [
    charger('192.0.2.1', name='Config test 1', rot=CMPhaseRotation.L231, uid=0xFFFFFF01),
    charger('192.0.2.2', name='Config test 2', rot=CMPhaseRotation.L312, uid=0xFFFFFF02),
]


def suite_setup(tc: TestContext) -> None:
    modules = tc.require_modules('charge_manager')
    config = tc.api(CONFIG_PATH)
    if config['enable_charge_manager'] or config['chargers']:
        tc.skip('Charge manager tests require a disabled charge manager without chargers')
    if modules.get('power_manager') and tc.api('power_manager/config')['enabled']:
        tc.skip('Charge manager tests require a disabled power manager')


def charger_names(tc: TestContext) -> dict[int, str]:
    entries = CHARGER_NAME_ENTRY.iter_unpack(tc.http_request('GET', '/charge_manager/all_charger_names'))
    return {uid: name.rstrip(b'\0').decode('utf-8') for uid, name in entries if uid != 0}


@contextmanager
def enabled_charge_manager(tc: TestContext, **changes):
    with ExitStack() as cleanup:
        cleanup.callback(tc.reboot)
        tc.override_config(cleanup, CONFIG_PATH, {
            'enable_charge_manager': True,
            'default_available_current': 6000,
            'maximum_available_current': 16000,
            'chargers': CHARGERS,
        } | changes)
        tc.assert_eq(NOT_CONFIGURED, tc.api(f'{STATE_PATH}/state'))
        tc.reboot()
        yield


def test_rejects_out_of_range_values(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    for field, value, error_text in (
        ('maximum_available_current', 32000 * MAX_CHARGERS + 1, 'allowed maximum'),
        ('minimum_current', 5999, 'allowed minimum'),
        ('minimum_current', 32001, 'allowed maximum'),
        ('minimum_current_1p', 5999, 'allowed minimum'),
        ('minimum_current_1p', 32001, 'allowed maximum'),
        ('requested_current_threshold', 65536, 'too big'),
        ('requested_current_margin', 65536, 'too big'),
    ):
        tc.assert_config_update_rejected(CONFIG_PATH, original | {field: value}, f'"{field}"', error_text)


def test_rejects_invalid_chargers(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    for field, value, error_text in (
        ('host', 'a' * 65, 'String of maximum length 64'),
        ('name', 'a' * 33, 'String of maximum length 32'),
        ('rot', len(CMPhaseRotation), 'allowed maximum'),
    ):
        chargers = [charger('192.0.2.1'), charger('192.0.2.2') | {field: value}]
        tc.assert_config_update_rejected(CONFIG_PATH, original | {'chargers': chargers}, f'[1] ["{field}"]', error_text)

    too_many = [charger(f'192.0.2.{i}') for i in range(MAX_CHARGERS + 1)]
    tc.assert_config_update_rejected(CONFIG_PATH, original | {'chargers': too_many})


def test_rejects_duplicate_hosts(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    chargers = [charger('192.0.2.1'), charger('192.0.2.2'), charger('192.0.2.1', name='Duplicate')]
    tc.assert_config_update_rejected(CONFIG_PATH, original | {'chargers': chargers}, 'same hostname or IP address')


def test_enable_requires_charger(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    tc.assert_config_update_rejected(
        CONFIG_PATH, original | {'enable_charge_manager': True}, 'at least one charger is required',
    )


def test_default_current_is_limited_by_maximum(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    config = original | {'default_available_current': 16000, 'maximum_available_current': 16000}

    tc.api(CONFIG_PATH, config)
    tc.assert_eq(config, tc.api(CONFIG_PATH))
    tc.assert_config_update_rejected(
        CONFIG_PATH, config | {'default_available_current': 16001}, 'can not be greater than maximum_available_current',
    )


def test_minimum_currents_follow_vehicle_type_only_in_auto_mode(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    manual = {'minimum_current': 7000, 'minimum_current_1p': 8000}
    for auto, vehicle_type, expected in (
        (True, 0, {'minimum_current': 6000, 'minimum_current_1p': 6000}),
        (True, 1, {'minimum_current': 9200, 'minimum_current_1p': 6000}),
        (False, 1, manual),
    ):
        config = original | manual | {'minimum_current_auto': auto, 'minimum_current_vehicle_type': vehicle_type}
        tc.api(CONFIG_PATH, config)
        tc.assert_eq(config | expected, tc.api(CONFIG_PATH))


def test_low_level_config_rejects_out_of_range_values(tc: TestContext) -> None:
    original = tc.restore_before_teardown(LOW_LEVEL_CONFIG_PATH)
    for field, value, error_text in (
        ('global_hysteresis', 3601, 'allowed maximum'),
        ('wakeup_time', 3601, 'allowed maximum'),
        ('plug_in_time', 3601, 'allowed maximum'),
        ('enable_current_factor_pct', 99, 'allowed minimum'),
        ('enable_current_factor_pct', 301, 'allowed maximum'),
        ('allocation_interval', 0, 'allowed minimum'),
        ('allocation_interval', 3601, 'allowed maximum'),
        ('rotation_interval', 86401, 'allowed maximum'),
    ):
        tc.assert_config_update_rejected(LOW_LEVEL_CONFIG_PATH, original | {field: value}, f'"{field}"', error_text)


def test_disabled_config_persists_after_rejected_update(tc: TestContext) -> None:
    config = tc.restore_before_teardown(CONFIG_PATH) | {
        'enable_watchdog': True,
        'default_available_current': 10000,
        'maximum_available_current': 20000,
        'minimum_current_auto': False,
        'minimum_current': 7000,
        'minimum_current_1p': 8000,
        'minimum_current_vehicle_type': 1,
        'verbose': True,
        'requested_current_threshold': 90,
        'requested_current_margin': 2000,
        'chargers': CHARGERS,
    }
    low_level_config = tc.restore_before_teardown(LOW_LEVEL_CONFIG_PATH) | {
        'global_hysteresis': 100,
        'wakeup_time': 110,
        'plug_in_time': 120,
        'enable_current_factor_pct': 200,
        'allocation_interval': 20,
        'rotation_interval': 1000,
    }

    tc.api(CONFIG_PATH, config)
    tc.api(LOW_LEVEL_CONFIG_PATH, low_level_config)
    tc.assert_config_update_rejected(CONFIG_PATH, config | {'chargers': CHARGERS[:1] * 2}, 'same hostname')

    tc.reboot()
    tc.assert_eq(config, tc.api(CONFIG_PATH))
    tc.assert_eq(low_level_config, tc.api(LOW_LEVEL_CONFIG_PATH))
    tc.assert_eq(NOT_CONFIGURED, tc.api(f'{STATE_PATH}/state'))
    tc.assert_eq([], tc.api(f'{STATE_PATH}/chargers'))


def test_charger_names_follow_config(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    tc.api(CONFIG_PATH, original | {'chargers': CHARGERS})
    tc.reboot()

    names = charger_names(tc)
    for entry in CHARGERS:
        tc.assert_eq(entry['name'], names.get(entry['uid']))

    removed, kept = CHARGERS
    tc.api(CONFIG_PATH, original | {'chargers': [kept]})
    tc.wait_for(lambda: tc.assert_eq(None, charger_names(tc).get(removed['uid'])))
    tc.assert_eq(kept['name'], charger_names(tc).get(kept['uid']))


def test_enabled_config_applies_after_reboot(tc: TestContext) -> None:
    with enabled_charge_manager(tc):
        state = tc.api(STATE_PATH)
        tc.assert_eq(ACTIVE, state['state'])
        tc.assert_eq([entry['name'] for entry in CHARGERS], [entry['n'] for entry in state['chargers']])
        tc.assert_eq(6000, tc.api(AVAILABLE_CURRENT_PATH)['current'])

        tc.api(AVAILABLE_CURRENT_PATH, {'current': 16000})
        tc.assert_eq(16000, tc.api(AVAILABLE_CURRENT_PATH)['current'])
        tc.assert_config_update_rejected(AVAILABLE_CURRENT_PATH, {'current': 16001}, 'Current too large', '16000')


def test_watchdog_restores_default_current(tc: TestContext) -> None:
    with enabled_charge_manager(tc, enable_watchdog=True):
        tc.api(AVAILABLE_CURRENT_PATH, {'current': 16000})
        tc.assert_eq(16000, tc.api(AVAILABLE_CURRENT_PATH)['current'])
        tc.wait_for(
            lambda: tc.assert_eq(6000, tc.api(AVAILABLE_CURRENT_PATH)['current']), timeout=40, poll_delay=1,
        )


if __name__ == '__main__':
    run_testsuite(locals())
