#!/usr/bin/env -S uv run --group tests --script

import os
from base64 import b64encode
from functools import partial

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext


CONFIG_PATH = 'wireguard/config'
STATE_PATH = 'wireguard/state'
KEY_FIELDS = ('private_key', 'remote_public_key', 'preshared_key')
NOT_CONFIGURED = 0
WAITING_FOR_TIME_SYNC = 1
NOT_CONNECTED = 2


def encode_key(key: bytes) -> str:
    return b64encode(key).decode('ascii')


_private_key = X25519PrivateKey.generate()
PRIVATE_KEY = encode_key(_private_key.private_bytes_raw())
PUBLIC_KEY = encode_key(_private_key.public_key().public_bytes_raw())
REMOTE_PUBLIC_KEY = encode_key(X25519PrivateKey.generate().public_key().public_bytes_raw())
PEER_KEYS = {'private_key': PRIVATE_KEY, 'remote_public_key': REMOTE_PUBLIC_KEY}
ENABLED_CHANGES = PEER_KEYS | {
    'enable': True,
    'make_default_interface': False,
    'internal_ip': '192.0.2.2',
    'internal_subnet': '255.255.255.0',
    'internal_gateway': '0.0.0.0',
    'allowed_ip': '192.0.2.1',
    'allowed_subnet': '255.255.255.255',
    'remote_host': '127.0.0.1',
    'remote_port': 9,
    'local_port': 41954,
}


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('wireguard')
    config = tc.api(CONFIG_PATH)
    if config['enable'] or any(config[field] != '' for field in KEY_FIELDS):
        tc.skip('WireGuard tests require a disabled tunnel with no existing keys')


def assert_enabled(tc: TestContext) -> None:
    state = tc.api(STATE_PATH)
    tc.assert_in((WAITING_FOR_TIME_SYNC, NOT_CONNECTED), state['state'])
    tc.assert_eq(PUBLIC_KEY, state['public_key'])


def teardown(tc: TestContext) -> None:
    tc.wait_for(lambda: tc.assert_eq('', tc.api(f'{STATE_PATH}/public_key')))
    tc.assert_eq(NOT_CONFIGURED, tc.api(f'{STATE_PATH}/state'))


def test_rejects_malformed_addresses(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    for field in ('internal_ip', 'internal_subnet', 'internal_gateway', 'allowed_ip', 'allowed_subnet'):
        tc.assert_config_update_rejected(CONFIG_PATH, original | {field: 'invalid-ip'}, f'"{field}"', 'Failed to parse')


def test_rejects_malformed_keys(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    invalid_keys = (
        ('short-key', 'unexpected length'),
        ('!' * 44, 'unexpected character'),
        (encode_key(bytes(31)), 'decodes to a key of unexpected length'),
    )
    for field in KEY_FIELDS:
        for value, error_text in invalid_keys:
            tc.assert_config_update_rejected(CONFIG_PATH, original | {field: value}, f'"{field}"', error_text)


def test_enable_requires_peer_keys_but_not_preshared_key(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    enabled = original | ENABLED_CHANGES | {'preshared_key': ''}

    for field in PEER_KEYS:
        tc.assert_config_update_rejected(CONFIG_PATH, enabled | {field: ''}, f'"{field}"', 'is empty')
    tc.api(CONFIG_PATH, enabled)
    tc.assert_eq(enabled | dict.fromkeys(PEER_KEYS), tc.api(CONFIG_PATH))
    tc.wait_for(partial(assert_enabled, tc))


def test_enable_with_preshared_key(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    enabled = original | ENABLED_CHANGES | {'preshared_key': encode_key(os.urandom(32))}

    tc.api(CONFIG_PATH, enabled)
    tc.assert_eq(enabled | dict.fromkeys(KEY_FIELDS), tc.api(CONFIG_PATH))
    tc.wait_for(partial(assert_enabled, tc))


def test_disabled_config_persists_after_rejected_update(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    changes = PEER_KEYS | {
        'preshared_key': encode_key(os.urandom(32)),
        'remote_host': '127.0.0.1',
        'remote_port': 51912,
        'mtu': 1380,
    }
    config = original | changes
    expected = config | dict.fromkeys(KEY_FIELDS)

    tc.api(CONFIG_PATH, config)
    tc.assert_eq(expected, tc.api(CONFIG_PATH))
    tc.wait_for(lambda: tc.assert_eq(PUBLIC_KEY, tc.api(f'{STATE_PATH}/public_key')))

    tc.assert_config_update_rejected(
        CONFIG_PATH, config | {'private_key': 'short-key', 'mtu': 1400}, '"private_key"', 'unexpected length',
    )
    tc.reboot()
    tc.assert_eq(expected, tc.api(CONFIG_PATH))
    tc.assert_eq(PUBLIC_KEY, tc.api(f'{STATE_PATH}/public_key'))
    tc.assert_eq(NOT_CONFIGURED, tc.api(f'{STATE_PATH}/state'))


if __name__ == '__main__':
    run_testsuite(locals())
