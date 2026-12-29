#!/usr/bin/env -S uv run --group tests --script

from collections.abc import Iterator
from contextlib import contextmanager
from ipaddress import ip_address, IPv4Interface
import json
import time
from typing import Any
from urllib.error import HTTPError

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.ethernet.generated.ethernet_state_enum import EthernetState


CONFIG_PATH = 'ethernet/config'
STATE_PATH = 'ethernet/state'
WIFI_AP_CONFIG_PATH = 'wifi/ap_config'
REVERT_COUNTDOWN = 4 * 60
IPV6_UNKNOWN_STATIC = 0x2000
IPV6_UNIQUE_LOCAL_STATIC = 0x2008
STATIC_IPV6 = ('fd54:6665:7468::1', 'fd54:6665:7468::2')

dhcp_address: tuple[str, str] = ('', '')
static_address: tuple[str, str] = ('', '')
static_changes: dict[str, str] = {}


def suite_setup(tc: TestContext) -> None:
    global dhcp_address, static_address, static_changes
    tc.require_modules('ethernet', 'wifi')
    config = tc.api(CONFIG_PATH)
    state = tc.api(STATE_PATH)
    if not config['enable_ethernet'] or config['ip'] != '0.0.0.0' or config['enable_ipv6']:
        tc.skip('Ethernet tests require an enabled interface with DHCP and without IPv6')
    if state['connection_state'] != EthernetState.CONNECTED:
        tc.skip('Ethernet tests require a device that is connected via Ethernet')
    if not tc.api(f'{WIFI_AP_CONFIG_PATH}/enable_ap') or tc.api('wifi/sta_config/enable_sta'):
        tc.skip('Ethernet tests require an enabled WiFi AP and a disabled STA')

    local_ip = tc.get_local_ip()
    network = IPv4Interface(f"{state['ip']}/{state['subnet']}").network
    if ip_address(local_ip) not in network:
        tc.skip('Ethernet tests require a test host in the same subnet as the device')

    # Keep the leased address so that the device stays reachable. The wider subnet makes the change visible in the state.
    wider_subnet = str(network.supernet().netmask)
    dhcp_address = (state['ip'], state['subnet'])
    static_address = (state['ip'], wider_subnet)
    static_changes = {
        'ip': state['ip'], 'gateway': local_ip, 'subnet': wider_subnet, 'dns': '192.0.2.53', 'dns2': '192.0.2.54',
    }


def read(tc: TestContext, path: str) -> Any:
    try:
        return tc.api(path, timeout=2)
    except HTTPError:
        raise
    except OSError as error:
        raise AssertionError(f'{path} is unreachable: {error}') from error


def update_config(tc: TestContext, config: dict) -> None:
    try:
        tc.api(CONFIG_PATH, config, timeout=10)
    except HTTPError:
        raise
    except OSError:
        pass  # Applying the config can reset the connection before the response is sent.
    tc.wait_for(lambda: tc.assert_eq(config, read(tc, CONFIG_PATH)), timeout=30)


def wait_for_address(tc: TestContext, address: tuple[str, str], *, previous_start: int | None = None) -> None:
    def check() -> None:
        state = read(tc, STATE_PATH)
        tc.assert_eq((EthernetState.CONNECTED, *address), (state['connection_state'], state['ip'], state['subnet']))
        tc.assert_ne(previous_start, state['connection_start'])

    tc.wait_for(check, timeout=30)


@contextmanager
def restored_config(tc: TestContext) -> Iterator[dict]:
    original = tc.api(CONFIG_PATH)
    try:
        yield original
    finally:
        current = tc.wait_for(lambda: read(tc, CONFIG_PATH), timeout=30)
        reapplied = current | {'enable_ethernet': True} != original
        previous_start = tc.wait_for(lambda: read(tc, STATE_PATH), timeout=30)['connection_start'] if reapplied else None
        update_config(tc, original)
        wait_for_address(tc, dhcp_address, previous_start=previous_start)


def countdown_started(tc: TestContext) -> int:
    return tc.assert_ge(REVERT_COUNTDOWN - 5, tc.api(f'{STATE_PATH}/disable_countdown'))


def assert_static_ipv6(tc: TestContext, *addresses: str) -> None:
    entries = read(tc, f'{STATE_PATH}/ip6')
    static = {ip_address(entry['addr']) for entry in entries if entry['flags'] == IPV6_UNIQUE_LOCAL_STATIC}
    tc.assert_eq({ip_address(address) for address in addresses}, static)


def test_rejects_malformed_addresses(tc: TestContext) -> None:
    config = tc.api(CONFIG_PATH) | static_changes
    for field in ('ip', 'gateway', 'subnet', 'dns', 'dns2'):
        tc.assert_config_update_rejected(CONFIG_PATH, config | {field: 'invalid-ip'}, f'Failed to parse "{field}"')


def test_rejects_inconsistent_config(tc: TestContext) -> None:
    config = tc.api(CONFIG_PATH) | static_changes
    for changes, error_text in (
        ({'subnet': '255.0.255.0'}, 'Expected format is 255.255.255.0'),
        ({'subnet': '0.0.0.0'}, 'route localhost'),
        ({'gateway': '192.0.2.1'}, 'not in the same network'),
        ({'ip6': [{'addr': STATIC_IPV6[0], 'flags': 0}, {'addr': 'invalid', 'flags': 0}]}, 'Failed to parse "ip6"'),
        ({'ip6': [{'addr': f'fd54:6665:7468::{i}', 'flags': 0} for i in range(1, 6)]}, 'JSON payload was longer than expected'),
    ):
        tc.assert_config_update_rejected(CONFIG_PATH, config | changes, error_text)


def test_disable_requires_other_interface(tc: TestContext) -> None:
    ap_config = tc.restore_before_teardown(WIFI_AP_CONFIG_PATH)
    tc.api(WIFI_AP_CONFIG_PATH, ap_config | {'enable_ap': False})
    tc.assert_config_update_rejected(
        CONFIG_PATH, tc.api(CONFIG_PATH) | {'enable_ethernet': False}, 'Cannot disable Ethernet',
    )


def test_static_config_applies_live_and_persists(tc: TestContext) -> None:
    with restored_config(tc) as original:
        static = original | static_changes
        update_config(tc, static)
        wait_for_address(tc, static_address)

        tc.assert_config_update_rejected(CONFIG_PATH, static | {'dns': 'invalid-ip'}, 'Failed to parse "dns"')
        tc.reboot()
        wait_for_address(tc, static_address)
        tc.assert_eq(static, tc.api(CONFIG_PATH))


def test_static_config_without_gateway(tc: TestContext) -> None:
    with restored_config(tc) as original:
        update_config(tc, original | static_changes | {'gateway': '0.0.0.0'})
        wait_for_address(tc, static_address)
        tc.reboot()
        wait_for_address(tc, static_address)


def test_back_to_back_updates_apply_last_config(tc: TestContext) -> None:
    with restored_config(tc) as original:
        static = original | static_changes
        for config in (static, original, static | {'dns': '192.0.2.55'}, original, static):
            update_config(tc, config)
        wait_for_address(tc, static_address)


def test_static_ipv6_applies_live(tc: TestContext) -> None:
    first, second = STATIC_IPV6
    with restored_config(tc) as original:
        for addresses in ((first,), (first, second), (second,)):
            ip6 = [{'addr': address, 'flags': 0} for address in addresses]
            update_config(tc, original | {'enable_ipv6': True, 'ip6': ip6})
            tc.wait_for(lambda: assert_static_ipv6(tc, *addresses), timeout=30)
    tc.assert_eq([], tc.api(f'{STATE_PATH}/ip6'))


def test_disable_waits_for_reboot_until_reenabled(tc: TestContext) -> None:
    start = tc.api(f'{STATE_PATH}/connection_start')
    with restored_config(tc) as original:
        update_config(tc, original | {'enable_ethernet': False})
        countdown = tc.wait_for(lambda: countdown_started(tc))
        tc.wait_for(lambda: tc.assert_lt(countdown, tc.api(f'{STATE_PATH}/disable_countdown')))
        wait_for_address(tc, dhcp_address)

        update_config(tc, original)
        tc.wait_for(lambda: tc.assert_eq(0, tc.api(f'{STATE_PATH}/disable_countdown')))
        tc.assert_eq(start, tc.api(f'{STATE_PATH}/connection_start'))


def test_disable_reverts_without_reboot(tc: TestContext) -> None:
    tc.set_test_timeout(REVERT_COUNTDOWN + 120)
    with restored_config(tc) as original:
        update_config(tc, original | {'enable_ethernet': False})
        time.sleep(REVERT_COUNTDOWN - 10)
        tc.assert_false(tc.api(f'{CONFIG_PATH}/enable_ethernet'))

        tc.wait_for(lambda: tc.assert_eq(original, tc.api(CONFIG_PATH)), timeout=30)
        tc.assert_eq(0, tc.api(f'{STATE_PATH}/disable_countdown'))
        wait_for_address(tc, dhcp_address)


if __name__ == '__main__':
    run_testsuite(locals())
