import argparse
import base64
import hashlib
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
import zlib

CONFIG_FILENAME = 'key_server.json'


class KeyProvisioningError(Exception):
    pass


def check_warp4_ota(data, *, provisioning):
    # The charger verifies the signature on upload.
    signature = data[0xb000:0xc000]
    header = data[0xc000:0xd000]
    app = data[0xf000:]
    if (not app or signature[:8] != bytes.fromhex('e6210f21ec121701') or
            signature[8:72].rstrip(b'\0') != b'Tinkerforge GmbH' or
            header[:8] != bytes.fromhex('7121ce12f0126e05') or header[77:83] != b'warp4\0' or header[170] != 1):
        raise KeyProvisioningError('Expected a signed WARP4 OTA with key protection v1')
    if (zlib.crc32(header[:-4]) != int.from_bytes(header[-4:], 'little') or
            hashlib.sha256(app + b'\xff' * (-len(app) % 4096)).digest() != header[138:170]):
        raise KeyProvisioningError('WARP4 OTA header or application checksum mismatch')
    profile = b'warp4_provisioning\0' if provisioning else b'warp4_signed\0'
    forbidden = (b'/field_enrollment/generate\0', b'/field_enrollment/return\0', b'field_lab/state\0', b'dev certs\0')
    if (profile not in app or any(marker in app for marker in forbidden) or
            provisioning != (b'/key_store/generate\0' in app) or b'/key_store/details\0' not in app or
            (not provisioning and (header[76] != 255 or b'/remote_access/provision\0' not in app or b'PE key store\0' not in app))):
        raise KeyProvisioningError('Unexpected WARP4 firmware role')
    return [*header[69:72], int.from_bytes(header[72:76], 'little')]


def is_warp4_release(host):
    # An uninitialized private module still identifies a non-release build.
    modules = _charger(host, 'info/modules')
    return (all(modules.get(name) is True for name in ('key_store', 'iso15118', 'remote_access')) and
            'field_enrollment' not in modules and 'field_lab' not in modules and
            _charger(host, 'firmware_update/state')['publisher'] == 'Tinkerforge GmbH')


def verify_device_identity(host, result):
    if not is_warp4_release(host):
        raise KeyProvisioningError('Expected normal signed WARP4 release after provisioning')
    device = _charger(host, 'key_store/details')['device']
    if (not device['key'] or not device['certificate'] or
            any(device[k] != result['device'][k] for k in ('fingerprint_sha256', 'public_key_sha256'))):
        raise KeyProvisioningError('Device identity missing or changed after firmware update')


def load_config(path=None):
    if path is None:
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), CONFIG_FILENAME)

    try:
        with open(path) as f:
            config = json.load(f)
    except (OSError, ValueError) as e:
        raise KeyProvisioningError(f'Could not read {path}: {e}') from e

    for key in ('url', 'token', 'environment'):
        if not isinstance(config.get(key), str) or len(config[key]) == 0:
            raise KeyProvisioningError(f'{key} is missing in {path}')

    config['url'] = config['url'].rstrip('/')
    config['provision_pe_certificate'] = config.get('provision_pe_certificate', False) is True
    return config


def _request(url, payload=None, method=None, headers=None, timeout=30, context=None):
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, method=method, headers=dict(headers or {}))

    if data is not None:
        request.add_header('Content-Type', 'application/json')

    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors='replace')


def _charger_request(host, path, payload=None):
    method = 'GET' if payload is None else 'PUT'

    # The charger may still be booting.
    for attempt in range(45):
        try:
            return _request(f'http://{host}/{path}', payload, method, timeout=60)
        except (urllib.error.URLError, OSError) as e:
            if attempt == 44:
                raise KeyProvisioningError(f'Charger is not reachable: {e}') from e
            time.sleep(1)


def _charger(host, path, payload=None):
    status, body = _charger_request(host, path, payload)

    # Earlier pilot firmware included both fingerprints in the live state.
    if status == 404 and path == 'key_store/details' and payload is None:
        old = _charger(host, 'key_store/state')
        if all('public_key_sha256' in old[s] and 'fingerprint_sha256' in old[s] for s in ('device', 'pe')):
            return old

    if status != 200:
        raise KeyProvisioningError(f'Charger answered {path} with {status}: {body}')

    return json.loads(body) if len(body) > 0 else None


def _server(config, path, payload, token=None):
    context = None
    if config.get('ca_file'):
        context = ssl.create_default_context(cafile=config['ca_file'])

    headers = {} if token is None else {'Authorization': f'Bearer {token}'}

    try:
        status, body = _request(config['url'] + path, payload, 'POST', headers, timeout=120, context=context)
    except (urllib.error.URLError, OSError) as e:
        raise KeyProvisioningError(f'Key server is not reachable: {e}') from e

    try:
        response = json.loads(body)
    except ValueError:
        response = None

    if not isinstance(response, dict):
        raise KeyProvisioningError(f'Key server answered {path} with {status}: {body[:500]}')

    return status, response


# Factory provisioning requires an empty rollback slot before creating the first key.
def _erase_other_firmware(host):
    print('Erasing other firmware partition')
    status, body = _charger_request(host, 'firmware_update/erase_other')

    if status != 200:
        raise KeyProvisioningError(f'Charger answered firmware_update/erase_other with {status}: {body}')


def _fingerprint(pem):
    body = ''.join(line for line in pem.splitlines() if not line.startswith('-----'))
    return hashlib.sha256(base64.b64decode(body)).hexdigest()


def _csr(host, state, slot, subject=None):
    if state[slot]['key']:
        return _charger(host, 'key_store/csr', {'slot': slot})['csr']

    request = {'slot': slot}
    if subject is not None:
        request['subject'] = subject

    print(f'Generating {slot} key')
    return _charger(host, 'key_store/generate', request)['csr']


def _install(host, slot, response):
    fingerprint = _fingerprint(response['certificate'])
    state = _charger(host, 'key_store/details')[slot]

    if state['fingerprint_sha256'] != fingerprint:
        print(f'Installing {slot} certificate')
        _charger(host, 'key_store/install', {
            'slot': slot,
            'certificate': response['certificate'],
            'chain': response['chain'],
            'root': response['root'],
        })
        state = _charger(host, 'key_store/details')[slot]

    if not state['key'] or not state['certificate'] or state['fingerprint_sha256'] != fingerprint:
        raise KeyProvisioningError(f'Charger does not report the installed {slot} certificate')

    return {key: state[key] for key in ('public_key_sha256', 'common_name', 'serial', 'fingerprint_sha256')}


def _check_environment(config, response):
    if response.get('environment') != config['environment']:
        raise KeyProvisioningError('Key server environment is "{}", expected is "{}"'.format(response.get('environment'), config['environment']))


def needs_provisioning_firmware(host, config):
    status, body = _charger_request(host, 'key_store/state')

    if status == 404:
        return True

    if status != 200:
        raise KeyProvisioningError(f'Charger answered key_store/state with {status}: {body}')

    state = json.loads(body)
    slots = ['device', 'pe'] if config['provision_pe_certificate'] else ['device']

    return not all(state[slot]['key'] and state[slot]['certificate'] for slot in slots)


def provision_keys(host, config, esp_uid, sku=None, serial=None):
    # Use the controller station MAC, never the EV MAC from the PLC test.
    if _charger(host, 'info/name').get('uid') != esp_uid:
        raise KeyProvisioningError('ESP UID does not match scanned label')
    evse_uid = _charger(host, 'evse/identity').get('uid')
    mac = _charger(host, 'wifi/state').get('sta_mac')
    if not evse_uid or not mac or mac == '00:00:00:00:00:00':
        raise KeyProvisioningError('Missing EVSE UID or Wi-Fi station MAC')
    state = _charger(host, 'key_store/details')
    result = {'environment': config['environment'], 'esp_uid': esp_uid, 'evse_uid': evse_uid, 'mac': mac}

    if not state['device']['key'] and not state['pe']['key']:
        _erase_other_firmware(host)

    request = {'esp_uid': esp_uid, 'evse_uid': evse_uid, 'mac': mac, 'csr': _csr(host, state, 'device')}
    if sku is not None:
        request['sku'] = sku
    if serial is not None:
        request['serial'] = serial

    status, device = _server(config, '/v1/factory/device-certificate', request, config['token'])
    if status != 200:
        raise KeyProvisioningError(f'Key server refused the device certificate with {status}: {device}')

    _check_environment(config, device)
    result['device'] = _install(host, 'device', device)

    if not config['provision_pe_certificate']:
        return result

    # Only the provisioning firmware hands out the signed PE request.
    if state['pe']['key'] and state['pe']['certificate']:
        result['pe'] = {key: state['pe'][key] for key in ('public_key_sha256', 'common_name', 'serial', 'fingerprint_sha256')}
        result['pe']['state'] = 'issued'
        result['pe']['pe_id'] = state['pe']['common_name']
        return result

    _csr(host, state, 'pe', device['pe_subject'])
    status, pe = _server(config, '/v1/pe-certificate', _charger(host, 'key_store/pe_request', {'nonce': device['pe_nonce']}))
    if status != 200:
        raise KeyProvisioningError(f'Key server refused the PE certificate with {status}: {pe}')

    _check_environment(config, pe)

    if pe['state'] == 'issued':
        result['pe'] = _install(host, 'pe', pe)
    else:
        print('PE certificate is pending')
        result['pe'] = {'public_key_sha256': _charger(host, 'key_store/details')['pe']['public_key_sha256']}

    result['pe']['state'] = pe['state']
    result['pe']['pe_id'] = pe['pe_id']

    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('host')
    parser.add_argument('--config')
    parser.add_argument('--sku')
    parser.add_argument('--serial')
    parser.add_argument('--pe-certificate', action='store_true')
    args = parser.parse_args()

    try:
        config = load_config(args.config)
        config['provision_pe_certificate'] |= args.pe_certificate
        esp_uid = _charger(args.host, 'info/name')['uid']
        result = provision_keys(args.host, config, esp_uid, args.sku, args.serial)
    except KeyProvisioningError as e:
        sys.exit(f'Error: {e}')

    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
