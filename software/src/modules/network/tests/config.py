#!/usr/bin/env -S uv run --group tests --script

from contextlib import ExitStack
from socket import AF_INET
import ssl

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import listener_open, run_testsuite, TestContext
from software.src.modules.web_server.generated.transport_mode_enum import TransportMode


CONFIG_PATH = 'network/config'
TEST_HTTP_PORT = 8080
TEST_HTTPS_PORT = 8443

cert_ids: dict[str, int] = {}
uploaded_certificate = None
default_certificate = None


def served_certificate(tc: TestContext, port: int) -> bytes:
    return ssl.PEM_cert_to_DER_cert(ssl.get_server_certificate((tc._esp_host, port), timeout=5))


def port_open(tc: TestContext, port: int) -> bool:
    return listener_open(AF_INET, (tc._esp_host, port))


def suite_setup(tc: TestContext) -> None:
    global uploaded_certificate, default_certificate
    tc.require_modules('network', 'certs')
    config = tc.api(CONFIG_PATH)
    if (config['transport_mode'], config['cert_id'], config['key_id']) != (TransportMode.INSECURE_AND_SECURE, -1, -1):
        tc.skip('Network tests require HTTP and HTTPS with the internal certificate')

    used = {entry['id'] for entry in tc.api('certs/state')['certs']}
    free = [cert_id for cert_id in range(8) if cert_id not in used]
    if len(free) < 3:
        tc.skip('Three free certificate slots required')

    cert, key = tc.generate_self_signed_cert()
    _, other_key = tc.generate_self_signed_cert()
    for (name, pem), cert_id in zip((('cert', cert), ('key', key), ('other_key', other_key)), free):
        tc.api('certs/add', {'id': cert_id, 'name': f'Network config test {name}', 'cert': pem})
        cert_ids[name] = cert_id

    uploaded_certificate = ssl.PEM_cert_to_DER_cert(cert)
    default_certificate = served_certificate(tc, config['web_server_port_secure'])


def suite_teardown(tc: TestContext) -> None:
    for cert_id in cert_ids.values():
        tc.api('certs/remove', {'id': cert_id})


def teardown(tc: TestContext) -> None:
    port = tc.api(f'{CONFIG_PATH}/web_server_port_secure')
    tc.assert_eq(default_certificate, served_certificate(tc, port))


def test_rejects_out_of_range_values(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    for changes, error_text in (
        ({'hostname': ''}, 'String of minimum length 1'),
        ({'hostname': 'a' * 33}, 'String of maximum length 32'),
        ({'transport_mode': len(TransportMode)}, 'allowed maximum'),
        ({'web_server_port': 65536}, 'too big'),
        ({'cert_id': -2}, 'allowed minimum'),
        ({'key_id': 256}, 'allowed maximum'),
    ):
        field = next(iter(changes))
        tc.assert_config_update_rejected(CONFIG_PATH, original | changes, f'"{field}"', error_text)


def test_rejects_unsafe_ports(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    for field, scheme in (('web_server_port', 'http'), ('web_server_port_secure', 'https')):
        for port in (22, 6000):
            tc.assert_config_update_rejected(
                CONFIG_PATH, original | {field: port}, f'Selected {scheme} web server port is regarded as unsafe',
            )


def test_rejects_invalid_certificate_selection(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    used = {entry['id'] for entry in tc.api('certs/state')['certs']}
    missing = next((cert_id for cert_id in range(8) if cert_id not in used), None)
    if missing is None:
        tc.skip('One free certificate slot required')

    for cert_id, key_id, error_text in (
        (cert_ids['cert'], cert_ids['other_key'], 'Certificate and key mismatch'),
        (cert_ids['cert'], cert_ids['cert'], "Selected key doesn't look like a private key"),
        (cert_ids['key'], cert_ids['key'], "Selected certificate doesn't look like a certificate"),
        (missing, cert_ids['key'], 'Invalid certificate or key'),
    ):
        tc.assert_config_update_rejected(CONFIG_PATH, original | {'cert_id': cert_id, 'key_id': key_id}, error_text)

    tc.assert_eq(default_certificate, served_certificate(tc, original['web_server_port_secure']))


def test_insecure_mode_defers_certificate_validation(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    insecure = original | {
        'transport_mode': TransportMode.INSECURE,
        'cert_id': cert_ids['cert'],
        'key_id': cert_ids['other_key'],
    }

    tc.api(CONFIG_PATH, insecure)
    tc.assert_eq(insecure, tc.api(CONFIG_PATH))
    tc.assert_config_update_rejected(
        CONFIG_PATH, insecure | {'transport_mode': TransportMode.INSECURE_AND_SECURE}, 'Certificate and key mismatch',
    )
    tc.assert_eq(default_certificate, served_certificate(tc, original['web_server_port_secure']))


def test_selected_certificate_is_served_and_persists(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    port = original['web_server_port_secure']
    config = original | {'cert_id': cert_ids['cert'], 'key_id': cert_ids['key']}

    tc.api(CONFIG_PATH, config)
    tc.assert_eq(uploaded_certificate, served_certificate(tc, port))

    tc.reboot()
    tc.assert_eq(config, tc.api(CONFIG_PATH))
    tc.wait_for(lambda: tc.assert_eq(uploaded_certificate, served_certificate(tc, port)))


def test_ports_apply_after_reboot(tc: TestContext) -> None:
    original = tc.api(CONFIG_PATH)
    old_ports = (original['web_server_port'], original['web_server_port_secure'])
    new_ports = (TEST_HTTP_PORT, TEST_HTTPS_PORT)
    for port in new_ports:
        tc.assert_false(port_open(tc, port))

    with ExitStack() as cleanup:
        cleanup.callback(setattr, tc, 'api_schema_port_list', tc.api_schema_port_list)
        tc.api_schema_port_list = [*tc.api_schema_port_list, ('http', TEST_HTTP_PORT), ('https', TEST_HTTPS_PORT)]

        changed = original | {'web_server_port': TEST_HTTP_PORT, 'web_server_port_secure': TEST_HTTPS_PORT}
        tc.api(CONFIG_PATH, changed)
        cleanup.callback(tc.reboot)
        cleanup.callback(tc.api, CONFIG_PATH, original)

        tc.assert_eq(changed, tc.api(CONFIG_PATH))
        for old_port, new_port in zip(old_ports, new_ports):
            tc.assert_true(port_open(tc, old_port))
            tc.assert_false(port_open(tc, new_port))

        tc.reboot()
        tc.assert_eq(changed, tc.api(CONFIG_PATH))
        tc.wait_for(lambda: tc.assert_eq(default_certificate, served_certificate(tc, TEST_HTTPS_PORT)))
        for old_port, new_port in zip(old_ports, new_ports):
            tc.assert_true(port_open(tc, new_port))
            tc.assert_false(port_open(tc, old_port))


if __name__ == '__main__':
    run_testsuite(locals())
