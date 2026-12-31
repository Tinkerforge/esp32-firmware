#!/usr/bin/env -S uv run --group tests --script

import time
from urllib.error import HTTPError

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.wifi.generated.wifi_state_enum import WifiState


AP_CONFIG_PATH = 'wifi/ap_config'
STA_CONFIG_PATH = 'wifi/sta_config'
STATE_PATH = 'wifi/state'
AP_DISABLED = 0
AP_ENABLED = 1
AP_FALLBACK_INACTIVE = 2
AP_FALLBACK_ACTIVE = 3
FALLBACK_STOP_DELAY = 5 * 60
# In the first 30 seconds after boot, the fallback AP is stopped immediately once a network is connected.
FALLBACK_IMMEDIATE_STOP_PERIOD = 30
REVERT_COUNTDOWN = 4 * 60
STA_CHANGES = {'enable_sta': True, 'ssid': 'tf-wifi-config-test', 'passphrase': 'wifi-config-test'}
TLS_EAP = {'ca_cert_id': -1, 'identity': '', 'client_cert_id': -1, 'client_key_id': -1}
PEAP_TTLS_EAP = TLS_EAP | {'username': '', 'password': ''}


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('wifi', 'ethernet')
    from software.src.modules.ethernet.generated.ethernet_state_enum import EthernetState
    if tc.api('ethernet/state/connection_state') != EthernetState.CONNECTED:
        tc.skip('WiFi tests require a device that is reachable via Ethernet')
    ap_config = tc.api(AP_CONFIG_PATH)
    if not ap_config['enable_ap'] or ap_config['ap_fallback_only'] or tc.api(f'{STA_CONFIG_PATH}/enable_sta'):
        tc.skip('WiFi tests require an always-on AP and a disabled STA')


def teardown(tc: TestContext) -> None:
    state = tc.api(STATE_PATH)
    if state['connection_state'] != WifiState.NOT_CONFIGURED or state['ap_disable_countdown'] != 0:
        tc.reboot()
    tc.wait_for(lambda: assert_ap_running(tc), timeout=15)
    tc.assert_eq(WifiState.NOT_CONFIGURED, tc.api(f'{STATE_PATH}/connection_state'))


def assert_ap_running(tc: TestContext) -> None:
    state = tc.api(STATE_PATH)
    tc.assert_eq(AP_ENABLED, state['ap_state'])
    tc.assert_ne('', state['ap_bssid'])


def assert_sta_active(tc: TestContext) -> None:
    tc.assert_in((WifiState.NOT_CONNECTED, WifiState.CONNECTING), tc.api(f'{STATE_PATH}/connection_state'))


def assert_ap_state(tc: TestContext, expected: int) -> None:
    try:
        tc.assert_eq(expected, tc.api(f'{STATE_PATH}/ap_state', timeout=2))
    except HTTPError:
        raise
    except OSError as error:
        raise AssertionError(f'{STATE_PATH} is unreachable: {error}') from error


def restart_ethernet(tc: TestContext) -> None:
    try:
        tc.http_request('GET', '/ethernet/restart', timeout=2)
    except HTTPError as error:
        if error.code == 404:
            tc.skip('Firmware was built without ethernet_enable_restart_api')
        raise
    except OSError:
        pass  # The restart can reset the connection before the response is sent.


def count_ap_stops(tc: TestContext) -> int:
    return tc.http_request('GET', '/event_log').count(b'Stopping soft AP')


def countdown_started(tc: TestContext, interface: str) -> dict:
    state = tc.api(STATE_PATH)
    tc.assert_ge(REVERT_COUNTDOWN - 5, state[f'{interface}_disable_countdown'])
    return state


def enable_sta(tc: TestContext, original: dict) -> dict:
    config = original | STA_CHANGES
    tc.api(STA_CONFIG_PATH, config)
    tc.assert_eq(config | {'passphrase': None}, tc.api(STA_CONFIG_PATH))
    tc.wait_for(lambda: assert_sta_active(tc))
    return config


def test_rejects_invalid_ap_config(tc: TestContext) -> None:
    original = tc.restore_before_teardown(AP_CONFIG_PATH)
    base = original | {'ip': '10.0.0.1', 'gateway': '0.0.0.0', 'subnet': '255.255.255.0'}
    for field in ('ip', 'gateway', 'subnet'):
        tc.assert_config_update_rejected(AP_CONFIG_PATH, base | {field: 'invalid-ip'}, f'Failed to parse "{field}"')

    for changes, *error_parts in (
        ({'subnet': '255.0.255.0'}, 'Expected format is 255.255.255.0'),
        ({'subnet': '255.255.0.0'}, 'at least /30 and not bigger than /24'),
        ({'subnet': '255.255.255.254'}, 'at least /30 and not bigger than /24'),
        ({'ip': '127.0.0.1'}, 'route localhost'),
        ({'gateway': '10.0.1.1'}, 'not in the same network'),
        ({'ssid': 'a' * 33}, '"ssid"', 'String of maximum length 32'),
        ({'passphrase': 'short'}, '"passphrase"', 'String of minimum length 8'),
        ({'channel': 14}, '"channel"', 'allowed maximum'),
    ):
        tc.assert_config_update_rejected(AP_CONFIG_PATH, base | changes, *error_parts)


def test_rejects_invalid_sta_config(tc: TestContext) -> None:
    original = tc.restore_before_teardown(STA_CONFIG_PATH)
    for field in ('ip', 'gateway', 'subnet', 'dns', 'dns2'):
        tc.assert_config_update_rejected(STA_CONFIG_PATH, original | {field: 'invalid-ip'}, f'Failed to parse "{field}"')

    static_ip = {'ip': '192.0.2.10', 'gateway': '192.0.2.1', 'subnet': '255.255.255.0'}
    for changes, error_text in (
        ({'passphrase': 'short'}, 'Passphrase too short'),
        (static_ip | {'subnet': '255.0.255.0'}, 'Expected format is 255.255.255.0'),
        (static_ip | {'ip': '127.0.0.2', 'subnet': '255.0.0.0', 'gateway': '0.0.0.0'}, 'route localhost'),
        (static_ip | {'gateway': '198.51.100.1'}, 'not in the same network'),
        ({'ip6': [{'addr': 'fd00::1', 'flags': 0}, {'addr': 'invalid', 'flags': 0}]}, 'Failed to parse "ip6"'),
        ({'wpa_eap_config': [1, TLS_EAP]}, 'Must provide a client certificate'),
        ({'wpa_eap_config': [1, TLS_EAP | {'client_cert_id': 0}]}, 'Must provide a client key'),
        ({'wpa_eap_config': [2, PEAP_TTLS_EAP | {'client_cert_id': 0}]}, 'Must provide both'),
        ({'wpa_eap_config': [2, PEAP_TTLS_EAP | {'client_key_id': 0}]}, 'Must provide both'),
    ):
        tc.assert_config_update_rejected(STA_CONFIG_PATH, original | changes, error_text)


def test_ap_disable_waits_for_reboot_until_reenabled(tc: TestContext) -> None:
    original = tc.restore_before_teardown(AP_CONFIG_PATH)
    tc.wait_for(lambda: assert_ap_running(tc), timeout=15)
    bssid = tc.api(f'{STATE_PATH}/ap_bssid')

    tc.api(AP_CONFIG_PATH, original | {'enable_ap': False})
    tc.assert_false(tc.api(f'{AP_CONFIG_PATH}/enable_ap'))
    state = tc.wait_for(lambda: countdown_started(tc, 'ap'))
    tc.assert_eq((AP_ENABLED, bssid), (state['ap_state'], state['ap_bssid']))
    tc.wait_for(lambda: tc.assert_lt(state['ap_disable_countdown'], tc.api(f'{STATE_PATH}/ap_disable_countdown')))

    tc.api(AP_CONFIG_PATH, original)
    tc.assert_eq(original, tc.api(AP_CONFIG_PATH))
    tc.wait_for(lambda: tc.assert_eq(0, tc.api(f'{STATE_PATH}/ap_disable_countdown')))
    tc.assert_eq((AP_ENABLED, bssid), (tc.api(f'{STATE_PATH}/ap_state'), tc.api(f'{STATE_PATH}/ap_bssid')))


def test_ap_disable_applies_after_reboot_and_enable_applies_live(tc: TestContext) -> None:
    original = tc.restore_before_teardown(AP_CONFIG_PATH)
    tc.api(AP_CONFIG_PATH, original | {'enable_ap': False})

    tc.reboot()
    tc.assert_eq(original | {'enable_ap': False}, tc.api(AP_CONFIG_PATH))
    state = tc.api(STATE_PATH)
    tc.assert_eq((AP_DISABLED, '', 0), (state['ap_state'], state['ap_bssid'], state['ap_disable_countdown']))

    tc.api(AP_CONFIG_PATH, original)
    tc.wait_for(lambda: assert_ap_running(tc), timeout=15)


def test_ap_fallback_only_applies_live_and_persists(tc: TestContext) -> None:
    original = tc.restore_before_teardown(AP_CONFIG_PATH)
    fallback = original | {'ap_fallback_only': True}

    tc.api(AP_CONFIG_PATH, fallback)
    tc.wait_for(lambda: tc.assert_eq(AP_FALLBACK_INACTIVE, tc.api(f'{STATE_PATH}/ap_state')))
    tc.api(AP_CONFIG_PATH, original)
    tc.wait_for(lambda: tc.assert_eq(AP_ENABLED, tc.api(f'{STATE_PATH}/ap_state')))

    tc.api(AP_CONFIG_PATH, fallback)
    tc.reboot()
    tc.assert_eq(fallback, tc.api(AP_CONFIG_PATH))
    tc.wait_for(lambda: tc.assert_eq(AP_FALLBACK_INACTIVE, tc.api(f'{STATE_PATH}/ap_state')), timeout=45)


def test_switch_to_fallback_cancels_pending_ap_start(tc: TestContext) -> None:
    original = tc.restore_before_teardown(AP_CONFIG_PATH)
    if original['channel'] != 0:
        tc.skip('Only automatic channel selection delays the AP start')

    # An immediate stop would hide that the pending AP start was not cancelled.
    time.sleep(FALLBACK_IMMEDIATE_STOP_PERIOD)
    tc.api(AP_CONFIG_PATH, original | {'hide_ssid': not original['hide_ssid']})
    tc.api(AP_CONFIG_PATH, original | {'ap_fallback_only': True})
    time.sleep(12)
    assert_ap_state(tc, AP_FALLBACK_INACTIVE)


def test_switch_to_always_on_keeps_ap_running(tc: TestContext) -> None:
    tc.set_test_timeout(FALLBACK_STOP_DELAY + 120)
    original = tc.restore_before_teardown(AP_CONFIG_PATH)
    tc.api(AP_CONFIG_PATH, original | {'ap_fallback_only': True})
    tc.reboot()

    tc.api(AP_CONFIG_PATH, original)
    tc.wait_for(lambda: assert_ap_running(tc), timeout=15)
    stops = count_ap_stops(tc)
    time.sleep(FALLBACK_STOP_DELAY + 45)
    tc.assert_eq(stops, count_ap_stops(tc))


def test_switch_to_fallback_handles_network_loss(tc: TestContext) -> None:
    tc.set_test_timeout(FALLBACK_STOP_DELAY + 360)
    original = tc.restore_before_teardown(AP_CONFIG_PATH)
    restart_ethernet(tc)
    tc.wait_for(lambda: assert_ap_state(tc, AP_ENABLED), timeout=30)
    tc.reboot()
    time.sleep(FALLBACK_IMMEDIATE_STOP_PERIOD)
    tc.wait_for(lambda: assert_ap_running(tc), timeout=15)
    tc.api(AP_CONFIG_PATH, original | {'ap_fallback_only': True})
    assert_ap_state(tc, AP_FALLBACK_INACTIVE)

    # The network state is only checked every 10 seconds, so a single short interruption can be missed.
    # Restarting every 7 seconds makes sure that the interruptions don't stay in step with the checks.
    for _ in range(15):
        restart_ethernet(tc)
        try:
            tc.wait_for(lambda: assert_ap_state(tc, AP_FALLBACK_ACTIVE), timeout=7)
            break
        except AssertionError:
            continue
    else:
        raise AssertionError('The fallback AP did not start after losing the network connection')

    tc.wait_for(lambda: assert_ap_state(tc, AP_FALLBACK_INACTIVE), timeout=FALLBACK_STOP_DELAY + 45, poll_delay=1)


def test_sta_enable_applies_live_and_disable_waits_for_reboot(tc: TestContext) -> None:
    original = tc.restore_before_teardown(STA_CONFIG_PATH)
    enabled = enable_sta(tc, original)
    disabled = enabled | {'enable_sta': False}

    tc.api(STA_CONFIG_PATH, disabled)
    tc.wait_for(lambda: countdown_started(tc, 'sta'))
    assert_sta_active(tc)

    tc.api(STA_CONFIG_PATH, enabled | {'passphrase': None})
    tc.wait_for(lambda: tc.assert_eq(0, tc.api(f'{STATE_PATH}/sta_disable_countdown')))
    assert_sta_active(tc)

    tc.api(STA_CONFIG_PATH, disabled)
    tc.reboot()
    tc.assert_eq(disabled | {'passphrase': None}, tc.api(STA_CONFIG_PATH))
    state = tc.api(STATE_PATH)
    tc.assert_eq((WifiState.NOT_CONFIGURED, 0), (state['connection_state'], state['sta_disable_countdown']))


def test_disabled_interfaces_revert_without_reboot(tc: TestContext) -> None:
    tc.set_test_timeout(REVERT_COUNTDOWN + 120)
    original_ap = tc.restore_before_teardown(AP_CONFIG_PATH)
    original_sta = tc.restore_before_teardown(STA_CONFIG_PATH)
    enabled_sta = enable_sta(tc, original_sta)

    tc.api(AP_CONFIG_PATH, original_ap | {'enable_ap': False})
    tc.api(STA_CONFIG_PATH, enabled_sta | {'enable_sta': False})
    time.sleep(REVERT_COUNTDOWN - 10)
    tc.assert_false(tc.api(f'{AP_CONFIG_PATH}/enable_ap'))
    tc.assert_false(tc.api(f'{STA_CONFIG_PATH}/enable_sta'))

    tc.wait_for(lambda: tc.assert_true(tc.api(f'{AP_CONFIG_PATH}/enable_ap')), timeout=30)
    tc.wait_for(lambda: tc.assert_true(tc.api(f'{STA_CONFIG_PATH}/enable_sta')), timeout=10)
    state = tc.api(STATE_PATH)
    tc.assert_eq((0, 0, AP_ENABLED), (state['ap_disable_countdown'], state['sta_disable_countdown'], state['ap_state']))
    assert_sta_active(tc)

    tc.reboot()
    tc.assert_eq(original_ap, tc.api(AP_CONFIG_PATH))
    tc.assert_eq(enabled_sta | {'passphrase': None}, tc.api(STA_CONFIG_PATH))
    tc.wait_for(lambda: assert_ap_running(tc), timeout=15)
    tc.wait_for(lambda: assert_sta_active(tc))


if __name__ == '__main__':
    run_testsuite(locals())
