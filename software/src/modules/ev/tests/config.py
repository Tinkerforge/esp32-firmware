#!/usr/bin/env -S uv run --group tests --script

from contextlib import ExitStack
from uuid import uuid4

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext


CONFIG_PATH = 'ev/config'
STATE_PATH = 'ev/state'
MAX_EVS = 16
MAC = '02:00:00:00:00:0A'
OTHER_MAC = '02:00:00:00:00:0B'


def ev(mac: str, *, name: str = 'Config test', capacity: float = 50, efficiency: float = 0.75, user_id: int = 0) -> dict:
    return {'name': name, 'mac': mac, 'capacity': capacity, 'charging_efficiency': efficiency, 'user_id': user_id}


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('ev')


def setup(tc: TestContext) -> None:
    tc.restore_before_teardown(CONFIG_PATH)


def add_test_user(tc: TestContext, cleanup: ExitStack) -> int:
    user_id = tc.create_test_user(username=f'ev-test-{uuid4().hex[:12]}', display_name='EV test user')
    cleanup.callback(tc.api, 'users/remove', {'id': user_id})
    return user_id


def inject_ev(tc: TestContext, mac: str) -> dict:
    tc.api('ev/inject_ev', {'mac': mac})
    tc.wait_for(lambda: tc.assert_eq(mac, tc.api(f'{STATE_PATH}/mac')))
    return tc.api(STATE_PATH)


def test_rejects_out_of_range_values(tc: TestContext) -> None:
    for field, value, error_text in (
        ('name', 'a' * 17, 'String of maximum length 16'),
        ('mac', f'{MAC}0', 'String of maximum length 17'),
        ('user_id', 256, 'too big'),
    ):
        tc.assert_config_update_rejected(
            CONFIG_PATH, {'evs': [ev(OTHER_MAC), ev(MAC) | {field: value}]}, f'[1] ["{field}"]', error_text,
        )


def test_accepts_maximum_number_of_evs(tc: TestContext) -> None:
    evs = [ev(f'02:00:00:00:00:{i:02X}', name=f'Config test {i}') for i in range(MAX_EVS + 1)]

    tc.api(CONFIG_PATH, {'evs': evs[:MAX_EVS]})
    tc.assert_eq(evs[:MAX_EVS], tc.api(CONFIG_PATH)['evs'])
    tc.assert_config_update_rejected(CONFIG_PATH, {'evs': evs})


def test_rejects_malformed_macs(tc: TestContext) -> None:
    tc.assert_config_update_rejected(CONFIG_PATH, {'evs': [ev('')]}, 'Empty MAC address')
    for mac in ('02:00:00:00:00', '02-00-00-00-00-0A', '02:00:00:00:00:0G', '02:00:00:00:00:0x'):
        tc.assert_config_update_rejected(
            CONFIG_PATH, {'evs': [ev(OTHER_MAC), ev(mac)]}, 'Invalid MAC address format at index 1',
        )


def test_macs_are_normalized(tc: TestContext) -> None:
    tc.api(CONFIG_PATH, {'evs': [ev(MAC.lower()), ev('02:00:0b:xx:xx:xx')]})
    tc.assert_eq([ev(MAC), ev('02:00:0B:XX:XX:XX')], tc.api(CONFIG_PATH)['evs'])


def test_rejects_duplicate_macs(tc: TestContext) -> None:
    # Accepted duplicates fail the validation on the next boot, which drops all configured EVs.
    for first, second in ((MAC, MAC), (MAC.lower(), MAC), (MAC, MAC.lower()), (MAC.lower(), MAC.lower())):
        tc.assert_config_update_rejected(
            CONFIG_PATH, {'evs': [ev(first), ev(OTHER_MAC), ev(second)]}, 'Duplicate MAC address at index 0 and 2',
        )


def test_rejects_unknown_user(tc: TestContext) -> None:
    tc.require_modules('users')
    user_ids = {user['id'] for user in tc.api('users/config/users')}
    unknown_user_id = next(user_id for user_id in range(1, 256) if user_id not in user_ids)

    tc.assert_config_update_rejected(
        CONFIG_PATH, {'evs': [ev(MAC), ev(OTHER_MAC, user_id=unknown_user_id)]}, 'Unknown user_id at index 1',
    )


def test_removing_user_keeps_their_evs_without_user(tc: TestContext) -> None:
    with ExitStack() as cleanup:
        other_user_id = add_test_user(tc, cleanup)
        with ExitStack() as user_cleanup:
            user_id = add_test_user(tc, user_cleanup)
            tc.api(CONFIG_PATH, {'evs': [ev(MAC, user_id=user_id), ev(OTHER_MAC, user_id=other_user_id)]})
        tc.assert_eq([ev(MAC), ev(OTHER_MAC, user_id=other_user_id)], tc.api(CONFIG_PATH)['evs'])


def test_config_persists_after_rejected_update(tc: TestContext) -> None:
    with ExitStack() as cleanup:
        config = {'evs': [
            ev(MAC, name='Config test 1', user_id=add_test_user(tc, cleanup)),
            ev('02:00:0B:XX:XX:XX', name='Config test 2', capacity=77.5, efficiency=0.875),
        ]}
        tc.api(CONFIG_PATH, config)
        tc.assert_config_update_rejected(CONFIG_PATH, {'evs': [ev(MAC), ev(MAC)]}, 'Duplicate MAC address')

        tc.reboot()
        tc.assert_eq(config, tc.api(CONFIG_PATH))


def test_first_matching_ev_applies_without_reboot(tc: TestContext) -> None:
    tc.require_modules('evse_common')
    tc.api(CONFIG_PATH, {'evs': [
        ev(MAC, name='Exact', capacity=77.5, efficiency=0.875),
        ev('02:00:00:XX:XX:XX', name='Wildcard'),
        ev(OTHER_MAC, name='Hidden'),
    ]})

    for mac, expected in (
        (MAC, {'active_ev_index': 0, 'name': 'Exact', 'capacity': 77.5, 'charging_efficiency': 0.875}),
        (OTHER_MAC, {'active_ev_index': 1, 'name': 'Wildcard', 'capacity': 50, 'charging_efficiency': 0.75}),
        ('02:00:01:00:00:0A', {'active_ev_index': -1, 'name': ''}),
    ):
        state = inject_ev(tc, mac)
        tc.assert_eq(expected, {field: state[field] for field in expected})


if __name__ == '__main__':
    run_testsuite(locals())
