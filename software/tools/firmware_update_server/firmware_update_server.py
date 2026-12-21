#!/usr/bin/env -S uv run --script

"""
Simulated update server for the firmware_update module.

Serves the firmware index files (<product_id>_firmware_v1.txt and
<product_id>_firmware_v3.txt) and the firmware file itself
(<product_id>_firmware_<version>_merged.bin or _ota.bin) via HTTPS.
The advertised version is read from the firmware info block embedded
in the given firmware file, or can be overridden using --version.

In setup mode (--setup <host>) the ESP32 reachable at <host> is configured
to use this server: a self-signed certificate for the local IP address is
uploaded via certs/add (or certs/modify) and firmware_update/config is
updated to point update_url and cert_id to this server. Afterwards the
ESP32 is rebooted to apply the new configuration. If no firmware file is
given, the script exits after setup without starting the server.

In teardown mode (--teardown <host>) the --setup step is undone: the
firmware_update/config from before the first setup is restored (or reset to
defaults if unknown), the uploaded certificate is removed and the ESP32 is
rebooted. No server is started in teardown mode.
"""

import argparse
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


FIRMWARE_INFO_OFFSET = 0xd000 - 0x1000
FIRMWARE_INFO_LENGTH = 0x1000
FIRMWARE_INFO_MAGIC = bytes.fromhex('7121CE12F0126E')

DEFAULT_PORT = 8443
DEFAULT_CERT_NAME = 'firmware_update_server'
DEFAULT_STATE_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), 'state')

INDEX_PATH_PATTERN = re.compile(r'^/(?P<product_id>[^/]+)_firmware_v(?P<index_version>[13])\.txt$')
FIRMWARE_PATH_PATTERN = re.compile(r'^/(?P<product_id>[^/]+)_firmware_(?P<major>\d+)_(?P<minor>\d+)_(?P<patch>\d+)(?:_beta_(?P<beta>\d+))?_(?P<timestamp>[0-9a-fA-F]+)_(?P<suffix>merged|ota)\.bin$')
VERSION_PATTERN = re.compile(r'^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?:-beta\.(?P<beta>\d+))?\+(?P<timestamp>[0-9a-fA-F]+)$')


class SemanticVersion:
    def __init__(self, major: int, minor: int, patch: int, beta: int, timestamp: int):
        self.major = major
        self.minor = minor
        self.patch = patch
        self.beta = beta  # 255 means no beta
        self.timestamp = timestamp

    @staticmethod
    def from_string(version_str: str) -> 'SemanticVersion':
        m = VERSION_PATTERN.match(version_str)

        if m == None:
            raise ValueError(f'Malformed version: {version_str} (expected <major>.<minor>.<patch>[-beta.<beta>]+<timestamp:hex>)')

        major = int(m.group('major'))
        minor = int(m.group('minor'))
        patch = int(m.group('patch'))
        beta = 255 if m.group('beta') == None else int(m.group('beta'))
        timestamp = int(m.group('timestamp'), 16)

        if major > 255 or minor > 255 or patch > 255 or (m.group('beta') != None and beta >= 255) or timestamp >= 0xffffffff:
            raise ValueError(f'Version out of range: {version_str}')

        return SemanticVersion(major, minor, patch, beta, timestamp)

    def __str__(self) -> str:
        result = f'{self.major}.{self.minor}.{self.patch}'

        if self.beta != 255:
            result += f'-beta.{self.beta}'

        return result + f'+{self.timestamp:x}'

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SemanticVersion):
            return NotImplemented

        return (self.major, self.minor, self.patch, self.beta, self.timestamp) == (other.major, other.minor, other.patch, other.beta, other.timestamp)

    def url_infix(self) -> str:
        result = f'{self.major}_{self.minor}_{self.patch}'

        if self.beta != 255:
            result += f'_beta_{self.beta}'

        return result + f'_{self.timestamp:x}'


class FirmwareInfo:
    def __init__(self, version: int, product_name: str, product_id: str | None, fw_version: SemanticVersion):
        self.version = version
        self.product_name = product_name
        self.product_id = product_id
        self.fw_version = fw_version


def read_c_string(buf: bytes) -> str:
    return buf.split(b'\0', 1)[0].decode('utf-8', errors='replace')


def parse_firmware_info(firmware: bytes) -> FirmwareInfo | None:
    block = firmware[FIRMWARE_INFO_OFFSET:FIRMWARE_INFO_OFFSET + FIRMWARE_INFO_LENGTH]

    if len(block) < FIRMWARE_INFO_LENGTH or block[0:7] != FIRMWARE_INFO_MAGIC:
        return None

    expected_checksum = int.from_bytes(block[4092:4096], byteorder='little')
    actual_checksum = zlib.crc32(block[0:4092])

    if expected_checksum != actual_checksum:
        raise ValueError(f'Firmware info checksum mismatch: expected {expected_checksum:08x}, actual {actual_checksum:08x}')

    version = block[7]
    product_name = read_c_string(block[8:68])
    major = block[69]
    minor = block[70]
    patch = block[71]
    timestamp = int.from_bytes(block[72:76], byteorder='little')
    beta = block[76] if version >= 2 else 255
    product_id = read_c_string(block[77:137]) if version >= 3 else None

    return FirmwareInfo(version, product_name, product_id, SemanticVersion(major, minor, patch, beta, timestamp))


class Firmware:
    def __init__(self, data: bytes, name: str, info: FirmwareInfo | None, version: SemanticVersion):
        self.data = data
        self.name = name
        self.info = info
        self.version = version


def load_firmware(path: str, version_override: str | None) -> Firmware:
    with open(path, 'rb') as f:
        data = f.read()

    name = os.path.basename(path)
    info = parse_firmware_info(data)

    if info != None:
        print(f'Firmware info: version {info.version}, product name {info.product_name}, '
              f'product ID {info.product_id}, firmware version {info.fw_version}')
    else:
        print(f'Warning: {name} contains no firmware info block')

    if version_override != None:
        version = SemanticVersion.from_string(version_override)
    elif info != None:
        version = info.fw_version
    else:
        raise ValueError('Firmware version is unknown, use --version to specify it')

    if not name.endswith('_merged.bin') and not name.endswith('_ota.bin'):
        print(f'Warning: {name} is neither a *_merged.bin nor a *_ota.bin file')

    return Firmware(data, name, info, version)


def get_local_ip(remote_host: str) -> str:
    # connecting a UDP socket (without sending data) lets the OS pick the source address that can reach the remote host
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    try:
        s.connect((remote_host, 80))
        return s.getsockname()[0]
    finally:
        s.close()


class StateStore:
    def __init__(self, state_dir: str):
        self.state_dir = state_dir
        self.cert_path = os.path.join(state_dir, 'cert.pem')
        self.key_path = os.path.join(state_dir, 'key.pem')
        self.info_path = os.path.join(state_dir, 'info.json')
        self.devices_path = os.path.join(state_dir, 'devices.json')

    def load_devices(self) -> dict:
        if not os.path.exists(self.devices_path):
            return {}

        with open(self.devices_path, 'r', encoding='utf-8') as f:
            return json.load(f)

    def store_devices(self, devices: dict) -> None:
        os.makedirs(self.state_dir, exist_ok=True)

        with open(self.devices_path, 'w', encoding='utf-8') as f:
            json.dump(devices, f, indent=4)
            f.write('\n')

    def load_info(self) -> dict | None:
        if not os.path.exists(self.cert_path) or not os.path.exists(self.key_path) or not os.path.exists(self.info_path):
            return None

        with open(self.info_path, 'r', encoding='utf-8') as f:
            return json.load(f)

    def store_info(self, info: dict) -> None:
        with open(self.info_path, 'w', encoding='utf-8') as f:
            json.dump(info, f, indent=4)
            f.write('\n')

    def ensure_cert(self, local_ip: str) -> None:
        info = self.load_info()

        if info != None and info.get('local_ip') == local_ip:
            return

        os.makedirs(self.state_dir, exist_ok=True)

        print(f'Generating self-signed certificate for {local_ip}')

        subprocess.check_call([
            'openssl', 'req', '-x509',
            '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1',
            '-days', '3650', '-nodes',
            '-subj', f'/CN={local_ip}',
            '-addext', f'subjectAltName=IP:{local_ip}',
            '-keyout', self.key_path,
            '-out', self.cert_path,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        self.store_info({'local_ip': local_ip})

    def read_cert(self) -> str:
        with open(self.cert_path, 'r', encoding='utf-8') as f:
            return f.read()


class DeviceAPI:
    def __init__(self, host: str, username: str | None, password: str | None, timeout: float):
        self.base_url = host if host.startswith('http://') or host.startswith('https://') else f'http://{host}'
        self.base_url = self.base_url.rstrip('/')
        self.timeout = timeout

        handlers: list[urllib.request.BaseHandler] = []

        if username != None:
            password_mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
            password_mgr.add_password(None, self.base_url, username, password if password != None else '')
            handlers.append(urllib.request.HTTPDigestAuthHandler(password_mgr))

        self.opener = urllib.request.build_opener(*handlers)

    def get(self, path: str):
        req = urllib.request.Request(f'{self.base_url}/{path}', method='GET')

        with self.opener.open(req, timeout=self.timeout) as response:
            return json.loads(response.read().decode('utf-8'))

    def put(self, path: str, payload) -> None:
        req = urllib.request.Request(f'{self.base_url}/{path}',
                                     data=json.dumps(payload).encode('utf-8'),
                                     headers={'Content-Type': 'application/json'},
                                     method='PUT')

        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                response.read()
        except urllib.error.HTTPError as e:
            body = e.read().decode('utf-8', errors='replace').strip()
            raise RuntimeError(f'PUT {path} failed: HTTP {e.code} {body}') from e


def reboot_device(api: DeviceAPI, no_reboot: bool) -> None:
    if no_reboot:
        print('Device not rebooted [--no-reboot], new configuration is applied after next reboot')
        return

    print('Rebooting device to apply new configuration')

    try:
        api.put('reboot', None)
    except (urllib.error.URLError, ConnectionError, TimeoutError):
        pass  # the device might close the connection while rebooting


def get_firmware_update_config(api: DeviceAPI) -> dict:
    try:
        return api.get('firmware_update/config')
    except urllib.error.HTTPError as e:
        raise RuntimeError(f'Device does not provide firmware_update/config (HTTP {e.code})') from e


def setup_device(args: argparse.Namespace, state_store: StateStore, local_ip: str) -> None:
    api = DeviceAPI(args.setup, args.username, args.password, args.timeout)
    cert_pem = state_store.read_cert()
    update_url = f'https://{local_ip}:{args.port}/'

    print(f'Configuring device at {api.base_url}')

    previous_config = get_firmware_update_config(api)
    devices = state_store.load_devices()

    # keep the config from before the first setup, so that repeated setups don't overwrite it
    if api.base_url not in devices and previous_config.get('update_url') != update_url:
        devices[api.base_url] = {'previous_config': previous_config}
        state_store.store_devices(devices)

    certs = api.get('certs/state')['certs']
    used_cert_ids = {cert['id'] for cert in certs}
    cert_id = args.cert_id

    if cert_id == None:
        for cert in certs:
            if cert['name'] == args.cert_name:
                cert_id = cert['id']
                break

    if cert_id == None:
        cert_id = 0

        while cert_id in used_cert_ids:
            cert_id += 1

    cert_payload = {'id': cert_id, 'name': args.cert_name, 'cert': cert_pem}

    if cert_id in used_cert_ids:
        print(f'Replacing certificate with ID {cert_id}')
        api.put('certs/modify', cert_payload)
    else:
        print(f'Adding certificate with ID {cert_id}')
        api.put('certs/add', cert_payload)

    print(f'Setting update URL to {update_url} with certificate ID {cert_id}')
    api.put('firmware_update/config', {'update_url': update_url, 'cert_id': cert_id})

    reboot_device(api, args.no_reboot)


def teardown_device(args: argparse.Namespace, state_store: StateStore) -> None:
    api = DeviceAPI(args.teardown, args.username, args.password, args.timeout)

    print(f'Restoring configuration of device at {api.base_url}')

    get_firmware_update_config(api)

    devices = state_store.load_devices()
    device = devices.get(api.base_url)

    if device != None:
        previous_config = device['previous_config']

        print(f'Restoring update URL {previous_config.get("update_url")} with certificate ID {previous_config.get("cert_id")}')
        api.put('firmware_update/config', previous_config)
        previous_cert_id = previous_config.get('cert_id', -1)
    else:
        print('No configuration from before setup stored, resetting firmware_update/config to defaults')
        api.put('firmware_update/config_reset', None)
        previous_cert_id = -1

    certs = api.get('certs/state')['certs']

    if args.cert_id != None:
        cert_ids = [cert['id'] for cert in certs if cert['id'] == args.cert_id]
    else:
        cert_ids = [cert['id'] for cert in certs if cert['name'] == args.cert_name]

    if len(cert_ids) == 0:
        print('No certificate to remove')

    for cert_id in cert_ids:
        if cert_id == previous_cert_id:
            print(f'Warning: Not removing certificate with ID {cert_id}, it is used by the restored configuration')
            continue

        print(f'Removing certificate with ID {cert_id}')
        api.put('certs/remove', {'id': cert_id})

    if device != None:
        del devices[api.base_url]
        state_store.store_devices(devices)

    reboot_device(api, args.no_reboot)


class UpdateServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, server_address, firmware: bytes, firmware_name: str, version: SemanticVersion, product_id: str | None):
        super().__init__(server_address, UpdateRequestHandler)
        self.firmware = firmware
        self.firmware_name = firmware_name
        self.version = version
        self.product_id = product_id
        self.log_lock = threading.Lock()


class UpdateRequestHandler(BaseHTTPRequestHandler):
    server: UpdateServer  # type: ignore[assignment]

    def log(self, message: str) -> None:
        with self.server.log_lock:
            print(f'[{self.log_date_time_string()}] {self.client_address[0]}: {message}')

    def check_product_id(self, product_id: str) -> None:
        if self.server.product_id != None and product_id != self.server.product_id:
            self.log(f'Warning: Requested product ID {product_id} differs from firmware product ID {self.server.product_id}')

    def send_body(self, status: int, content_type: str, body: bytes, send_body: bool) -> None:
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()

        if send_body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                self.log('Connection closed by client before response was complete')

    def handle_request(self, send_body: bool) -> None:
        path = self.path.split('?', 1)[0]
        m = INDEX_PATH_PATTERN.match(path)

        if m != None:
            self.check_product_id(m.group('product_id'))
            self.log(f'Serving firmware index {path} advertising version {self.server.version}')
            self.send_body(200, 'text/plain; charset=utf-8', f'{self.server.version}\n'.encode('utf-8'), send_body)
            return

        m = FIRMWARE_PATH_PATTERN.match(path)

        if m != None:
            self.check_product_id(m.group('product_id'))

            requested_version = SemanticVersion(int(m.group('major')),
                                                int(m.group('minor')),
                                                int(m.group('patch')),
                                                255 if m.group('beta') == None else int(m.group('beta')),
                                                int(m.group('timestamp'), 16))

            if requested_version != self.server.version:
                self.log(f'Requested firmware version {requested_version} is not available (serving {self.server.version})')
                self.send_body(404, 'text/plain; charset=utf-8', b'Not Found\n', send_body)
                return

            self.log(f'Serving firmware {path} from {self.server.firmware_name} ({len(self.server.firmware)} bytes)')
            self.send_body(200, 'application/octet-stream', self.server.firmware, send_body)

            if send_body:
                self.log('Firmware download completed')

            return

        self.log(f'Unknown path {path}')
        self.send_body(404, 'text/plain; charset=utf-8', b'Not Found\n', send_body)

    def do_GET(self) -> None:
        self.handle_request(True)

    def do_HEAD(self) -> None:
        self.handle_request(False)

    def log_message(self, format: str, *args) -> None:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description='Simulated update server for the firmware_update module')
    parser.add_argument('firmware', nargs='?', help='path to the firmware file to serve (*_merged.bin or *_ota.bin), '
                                                    'if omitted with --setup the ESP32 is configured without starting the server')
    parser.add_argument('--version', help='advertised firmware version as <major>.<minor>.<patch>[-beta.<beta>]+<timestamp:hex> '
                                          '(default: version from the firmware info block)')
    setup_group = parser.add_mutually_exclusive_group()
    setup_group.add_argument('--setup', metavar='HOST', help='configure the ESP32 reachable at HOST to use this server')
    setup_group.add_argument('--teardown', metavar='HOST', help='undo --setup for the ESP32 reachable at HOST and exit without serving')
    parser.add_argument('--local-ip', help='IP address of this server as reachable by the ESP32 (default: detected from --setup HOST, '
                                           'otherwise the IP address used during the last setup)')
    parser.add_argument('--bind', default='0.0.0.0', help='address to bind the server to (default: %(default)s)')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT, help='port to bind the server to (default: %(default)s)')
    parser.add_argument('--state-dir', default=DEFAULT_STATE_DIR, help='directory to store the generated certificate and the device '
                                                                       'configuration from before setup in (default: %(default)s)')
    parser.add_argument('--cert-id', type=int, help='certificate ID to use on the ESP32 (default: ID of an existing certificate '
                                                    'named --cert-name, otherwise the first free ID)')
    parser.add_argument('--cert-name', default=DEFAULT_CERT_NAME, help='certificate name to use on the ESP32 (default: %(default)s)')
    parser.add_argument('--username', help='username for the ESP32 web interface')
    parser.add_argument('--password', help='password for the ESP32 web interface')
    parser.add_argument('--timeout', type=float, default=10, help='timeout in seconds for ESP32 API requests (default: %(default)s)')
    parser.add_argument('--no-reboot', action='store_true', help='do not reboot the ESP32 after setup or teardown')
    args = parser.parse_args()

    sys.stdout.reconfigure(line_buffering=True)

    state_store = StateStore(args.state_dir)

    if args.teardown != None:
        try:
            teardown_device(args, state_store)
        except (RuntimeError, urllib.error.URLError, OSError, KeyError, ValueError) as e:
            print(f'Error: Teardown failed: {e}', file=sys.stderr)
            return 1

        return 0

    if args.firmware == None and args.setup == None:
        parser.error('the following arguments are required: firmware (unless --setup or --teardown is used)')

    if args.firmware == None and args.version != None:
        parser.error('argument --version: not allowed without firmware')

    firmware: Firmware | None = None

    if args.firmware != None:
        try:
            firmware = load_firmware(args.firmware, args.version)
        except (OSError, ValueError) as e:
            print(f'Error: {e}', file=sys.stderr)
            return 1

    local_ip = args.local_ip

    if local_ip == None:
        if args.setup != None:
            setup_host = re.sub(r'^https?://', '', args.setup).split('/', 1)[0].split(':', 1)[0]
            local_ip = get_local_ip(setup_host)
        else:
            info = state_store.load_info()

            if info == None:
                print('Error: No certificate available, use --setup or --local-ip', file=sys.stderr)
                return 1

            local_ip = info['local_ip']
    elif args.setup == None:
        info = state_store.load_info()

        if info == None or info.get('local_ip') != local_ip:
            print('Warning: Certificate is generated for a new IP address, use --setup to upload it to the ESP32')

    try:
        state_store.ensure_cert(local_ip)
    except (OSError, subprocess.CalledProcessError) as e:
        print(f'Error: Could not generate certificate: {e}', file=sys.stderr)
        return 1

    if firmware == None:
        try:
            setup_device(args, state_store, local_ip)
        except (RuntimeError, urllib.error.URLError, OSError, KeyError, ValueError) as e:
            print(f'Error: Setup failed: {e}', file=sys.stderr)
            return 1

        return 0

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(state_store.cert_path, state_store.key_path)

    product_id = firmware.info.product_id if firmware.info != None else None
    server = UpdateServer((args.bind, args.port), firmware.data, firmware.name, firmware.version, product_id)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)

    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    print(f'Serving {firmware.name} as version {firmware.version} at https://{local_ip}:{args.port}/')

    if product_id != None:
        print(f'  Index:    https://{local_ip}:{args.port}/{product_id}_firmware_v1.txt (or _v3.txt)')
        print(f'  Firmware: https://{local_ip}:{args.port}/{product_id}_firmware_{firmware.version.url_infix()}_merged.bin (or _ota.bin)')

    if args.setup != None:
        try:
            setup_device(args, state_store, local_ip)
        except (RuntimeError, urllib.error.URLError, OSError, KeyError, ValueError) as e:
            print(f'Error: Setup failed: {e}', file=sys.stderr)
            server.shutdown()
            return 1

    try:
        server_thread.join()
    except KeyboardInterrupt:
        print('Stopping server')
        server.shutdown()

    return 0


if __name__ == '__main__':
    sys.exit(main())
