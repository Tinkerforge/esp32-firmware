#!/usr/bin/env -S uv run --group tests --script

from contextlib import ExitStack

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.firmware_update.generated.check_state_enum import CheckState


CONFIG_PATH = 'firmware_update/config'
STATE_PATH = 'firmware_update/state'
MAX_URL_LENGTH = 128
NO_CERT_ID = -1
MAX_CERT_ID = 7
NEWER_VERSION = '99.0.0+1'


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('firmware_update', 'certs')
    if not tc.api(f'{CONFIG_PATH}/update_url'):
        tc.skip('Firmware update tests require a configured update URL')


def setup(tc: TestContext) -> None:
    tc.restore_before_teardown(CONFIG_PATH)


def suite_teardown(tc: TestContext) -> None:
    # The restored config is only used after a reboot.
    tc.reboot()


def is_signed(tc: TestContext) -> bool:
    return tc.api(f'{STATE_PATH}/publisher') != ''


def check_for_update(tc: TestContext, expected: CheckState) -> None:
    tc.api('firmware_update/check_for_update', None)
    tc.wait_for(lambda: tc.assert_ne(CheckState.IN_PROGRESS, tc.api(f'{STATE_PATH}/check_state')), timeout=30)
    tc.assert_eq(expected, tc.api(f'{STATE_PATH}/check_state'))


def test_update_url_requires_https(tc: TestContext) -> None:
    original = tc.api(CONFIG_PATH)
    for url in ('http://example.com/', 'example.com', ' https://example.com/'):
        tc.assert_config_update_rejected(CONFIG_PATH, original | {'update_url': url}, 'HTTPS required for update URL')


def test_update_url_length_is_limited(tc: TestContext) -> None:
    config = tc.api(CONFIG_PATH) | {'update_url': 'https://example.com/'.ljust(MAX_URL_LENGTH, 'a')}

    tc.api(CONFIG_PATH, config)
    tc.assert_eq(config, tc.api(CONFIG_PATH))
    tc.assert_config_update_rejected(
        CONFIG_PATH, config | {'update_url': config['update_url'] + 'a'}, '"update_url"', f'maximum length {MAX_URL_LENGTH}',
    )


def test_cert_id_is_limited(tc: TestContext) -> None:
    original = tc.api(CONFIG_PATH)
    for cert_id in (NO_CERT_ID, MAX_CERT_ID):
        tc.api(CONFIG_PATH, original | {'cert_id': cert_id})
        tc.assert_eq(cert_id, tc.api(f'{CONFIG_PATH}/cert_id'))
    for cert_id, error_text in ((NO_CERT_ID - 1, 'allowed minimum'), (MAX_CERT_ID + 1, 'allowed maximum')):
        tc.assert_config_update_rejected(CONFIG_PATH, original | {'cert_id': cert_id}, '"cert_id"', error_text)


def test_config_persists_after_rejected_update(tc: TestContext) -> None:
    config = {'update_url': 'https://example.com/firmwares', 'cert_id': MAX_CERT_ID}
    tc.api(CONFIG_PATH, config)
    tc.assert_config_update_rejected(
        CONFIG_PATH, {'update_url': 'http://example.com/', 'cert_id': NO_CERT_ID}, 'HTTPS required for update URL',
    )

    tc.reboot()
    tc.assert_eq(config, tc.api(CONFIG_PATH))


def test_empty_update_url_disables_updates_after_reboot(tc: TestContext) -> None:
    config = {'update_url': '', 'cert_id': NO_CERT_ID}
    tc.api(CONFIG_PATH, config)

    tc.reboot()
    tc.assert_eq(config, tc.api(CONFIG_PATH))
    tc.assert_false('firmware_update' in tc.api('info/features'))
    check_for_update(tc, CheckState.NO_UPDATE_URL if is_signed(tc) else CheckState.NOT_SUPPORTED)


def test_update_url_and_cert_apply_after_reboot(tc: TestContext) -> None:
    if not is_signed(tc):
        tc.skip('Checking for updates requires a signed firmware')
    used_cert_ids = {cert['id'] for cert in tc.api('certs/state/certs')}
    cert_id = next((i for i in range(MAX_CERT_ID + 1) if i not in used_cert_ids), None)
    if cert_id is None:
        tc.skip('One free certificate slot required')

    with ExitStack() as cleanup:
        server = tc.create_test_https_server(cert_id, 'firmware-update-test', cleanup=cleanup)
        requested_paths = []

        def respond(_method: str, path: str, _body: bytes) -> tuple[int, str]:
            requested_paths.append(path)
            return 200, f'{NEWER_VERSION}\n'

        server.set_response_fn(respond)
        tc.api(CONFIG_PATH, {'update_url': f'{server.url}firmwares', 'cert_id': cert_id})

        tc.reboot()
        tc.wait_for_clock_synced()
        tc.assert_in(tc.api('info/features'), 'firmware_update')
        check_for_update(tc, CheckState.IDLE)
        tc.assert_eq(NEWER_VERSION, tc.api(f'{STATE_PATH}/update_version'))
        tc.assert_eq(1, len(requested_paths))
        tc.assert_search(r'^/firmwares/[^/]+_firmware_v\d+\.txt$', requested_paths[0])


if __name__ == '__main__':
    run_testsuite(locals())
