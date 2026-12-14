#!/usr/bin/env -S uv run --group tests --script

from contextlib import contextmanager
from ipaddress import IPv6Address
from socket import AF_INET, AF_INET6, SOCK_STREAM, gaierror, getaddrinfo, if_nameindex, socket

from tinkerforge.ip_connection import Error, IPConnection
import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext


CONFIG_PATH = 'proxy/config'


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('proxy')
    if tc.api(CONFIG_PATH)['authentication_secret'] != '':
        tc.skip('Proxy tests require a bench device without an existing authentication secret')


def listener_open(family: int, address: tuple) -> bool:
    with socket(family, SOCK_STREAM) as connection:
        connection.settimeout(1)
        try:
            connection.connect(address)
        except ConnectionRefusedError:
            return False
        return True


def ipv4_address(tc: TestContext) -> str:
    return getaddrinfo(tc._esp_host, None, AF_INET, SOCK_STREAM)[0][4][0]


def ipv6_addresses(tc: TestContext, port: int):
    try:
        addresses = getaddrinfo(tc._esp_host, port, AF_INET6, SOCK_STREAM)
    except gaierror:
        addresses = []
    for *_, address in addresses:
        if IPv6Address(address[0]).ipv4_mapped is None:
            yield address

    if tc.api('info/modules').get('ethernet'):
        for entry in tc.api('ethernet/state/ip6'):
            address = IPv6Address(entry['addr'])
            scopes = (index for index, _ in if_nameindex()) if address.is_link_local else (0,)
            for scope in scopes:
                yield (str(address), port, 0, scope)


def unused_proxy_port(family: int, address: tuple) -> int:
    for port in range(14223, 14233):
        if not listener_open(family, (address[0], port, *address[2:])):
            return port
    raise RuntimeError('No unused proxy test port in range 14223 to 14232')


@contextmanager
def proxy_client(host: str, port: int):
    client = IPConnection()
    client.set_auto_reconnect(False)
    client.set_timeout(2)
    client.connect(host, port)
    try:
        yield client
    finally:
        try:
            client.disconnect()
        except Error as error:
            if error.value != Error.NOT_CONNECTED:
                raise


def teardown(tc: TestContext) -> None:
    address = (ipv4_address(tc), tc.api(f'{CONFIG_PATH}/listen_port') or 4223)
    tc.wait_for(lambda: tc.assert_true(listener_open(AF_INET, address)))


def test_rejects_malformed_addresses(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    address = (ipv4_address(tc), original['listen_port'] or 4223)
    tc.assert_true(listener_open(AF_INET, address))

    for field in ('listen_address', 'listen_address_v6'):
        tc.assert_config_update_rejected(CONFIG_PATH, original | {field: 'invalid-ip'}, f'Failed to parse "{field}"')
        tc.assert_true(listener_open(AF_INET, address))


def test_listen_port_changes_live_and_persists(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    host = ipv4_address(tc)
    old_address = (host, original['listen_port'] or 4223)
    tc.assert_true(listener_open(AF_INET, old_address))
    port = unused_proxy_port(AF_INET, old_address)
    new_address = (host, port)

    tc.api(CONFIG_PATH, original | {'listen_port': port})
    tc.wait_for(lambda: tc.assert_true(listener_open(AF_INET, new_address)))
    tc.assert_false(listener_open(AF_INET, old_address))

    tc.reboot()
    tc.assert_eq(original | {'listen_port': port}, tc.api(CONFIG_PATH))
    tc.wait_for(lambda: tc.assert_true(listener_open(AF_INET, new_address)))
    tc.assert_false(listener_open(AF_INET, old_address))


def test_authentication_secret_is_applied(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    host = ipv4_address(tc)
    port = unused_proxy_port(AF_INET, (host, original['listen_port'] or 4223))
    address = (host, port)
    secret = 'proxy-config-test-secret'

    tc.api(CONFIG_PATH, original | {'listen_port': port, 'authentication_secret': secret})
    tc.wait_for(lambda: tc.assert_true(listener_open(AF_INET, address)))
    tc.assert_eq(None, tc.api(CONFIG_PATH)['authentication_secret'])

    with proxy_client(host, port) as client:
        client.authenticate(secret)

    with proxy_client(host, port) as client:
        try:
            client.authenticate('wrong-test-secret')
        except Error as error:
            tc.assert_in((Error.TIMEOUT, Error.NOT_CONNECTED), error.value)
            tc.wait_for(lambda: tc.assert_eq(IPConnection.CONNECTION_STATE_DISCONNECTED, client.get_connection_state()))
        else:
            tc.fail('The proxy accepted the wrong authentication secret')


def test_ipv6_listener_changes_port(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    old_port = original['listen_port'] or 4223
    for old_address in ipv6_addresses(tc, old_port):
        try:
            reachable = listener_open(AF_INET6, old_address)
        except OSError:
            continue
        if reachable:
            break
    else:
        tc.skip('The existing proxy listener is not reachable over IPv6')

    port = unused_proxy_port(AF_INET6, old_address)
    new_address = (old_address[0], port, *old_address[2:])
    tc.api(CONFIG_PATH, original | {'listen_port': port, 'listen_address_v6': '::'})
    tc.wait_for(lambda: tc.assert_true(listener_open(AF_INET6, new_address)))
    tc.assert_false(listener_open(AF_INET6, old_address))


if __name__ == '__main__':
    run_testsuite(locals())
