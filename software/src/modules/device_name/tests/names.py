#!/usr/bin/env -S uv run --group tests --script

from urllib.error import HTTPError

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext


DEVICE_NAME_ENDPOINT = 'info/name'
DISPLAY_NAME_ENDPOINT = 'info/display_name'
DISPLAY_NAME_UPDATE_ENDPOINT = 'info/display_name_update'
MAX_DISPLAY_NAME_LENGTH = 32


def suite_setup(tc: TestContext) -> None:
    tc.restore_before_suite_teardown(DISPLAY_NAME_ENDPOINT)


def get_display_name(tc: TestContext) -> str:
    return tc.api(DISPLAY_NAME_ENDPOINT)['display_name']


def assert_rejected_display_name(tc: TestContext, display_name: str) -> None:
    original = tc.api(DISPLAY_NAME_ENDPOINT)
    try:
        tc.api(DISPLAY_NAME_UPDATE_ENDPOINT, {'display_name': display_name})
    except HTTPError as error:
        tc.assert_eq(400, error.code)
    else:
        tc.fail('Expected the display name to be rejected')

    tc.assert_eq(original, tc.api(DISPLAY_NAME_ENDPOINT))


def test_read_device_identity(tc: TestContext) -> None:
    identity = tc.api(DEVICE_NAME_ENDPOINT)

    for field in ('name', 'type', 'uid', 'display_type'):
        tc.assert_true(isinstance(identity[field], str))

    tc.assert_true(identity['type'])
    tc.assert_true(identity['uid'])
    tc.assert_eq(f"{identity['type']}-{identity['uid']}", identity['name'])


def test_update_display_name_preserves_identity(tc: TestContext) -> None:
    identity = tc.api(DEVICE_NAME_ENDPOINT)
    current_display_name = get_display_name(tc)
    display_name = 'Renamed Device' if current_display_name == 'Test Device' else 'Test Device'

    tc.api(DISPLAY_NAME_UPDATE_ENDPOINT, {'display_name': display_name})

    tc.assert_eq(display_name, get_display_name(tc))
    updated_identity = tc.api(DEVICE_NAME_ENDPOINT)
    for field in ('name', 'type', 'uid', 'display_type'):
        tc.assert_eq(identity[field], updated_identity[field])


def test_accept_empty_display_name(tc: TestContext) -> None:
    # Empty display names are supported through the API, but not through the web interface.
    tc.api(DISPLAY_NAME_UPDATE_ENDPOINT, {'display_name': ''})

    tc.assert_eq('', get_display_name(tc))


def test_accept_maximum_length_display_name(tc: TestContext) -> None:
    display_name = 'A' * MAX_DISPLAY_NAME_LENGTH
    tc.api(DISPLAY_NAME_UPDATE_ENDPOINT, {'display_name': display_name})

    tc.assert_eq(display_name, get_display_name(tc))


def test_accept_maximum_byte_length_multibyte_display_name(tc: TestContext) -> None:
    display_name = '\u00e9' * (MAX_DISPLAY_NAME_LENGTH // 2)
    tc.api(DISPLAY_NAME_UPDATE_ENDPOINT, {'display_name': display_name})

    tc.assert_eq(display_name, get_display_name(tc))


def test_reject_overlength_multibyte_display_name(tc: TestContext) -> None:
    display_name = '\u00e9' * (MAX_DISPLAY_NAME_LENGTH // 2 + 1)

    assert_rejected_display_name(tc, display_name)


def test_reject_overlength_display_name(tc: TestContext) -> None:
    assert_rejected_display_name(tc, 'B' * (MAX_DISPLAY_NAME_LENGTH + 1))


def test_display_name_persists_across_reboot(tc: TestContext) -> None:
    display_name = 'Persisted \u00e9'
    tc.api(DISPLAY_NAME_UPDATE_ENDPOINT, {'display_name': display_name})

    tc.reboot()

    tc.assert_eq(display_name, get_display_name(tc))


if __name__ == '__main__':
    run_testsuite(locals())
