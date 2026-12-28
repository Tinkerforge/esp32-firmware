#!/usr/bin/env -S uv run --group tests --script

from pathlib import Path
import argparse
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

from littlefs import LittleFS
from tinkerforge.ip_connection import base58decode

from testbox.emulated_products import PRODUCTS
from testbox.emulator import CONTROL_PORT

SOFTWARE_DIR = Path(__file__).resolve().parent.parent

FLASH_SIZE = 16 * 1024 * 1024
FIRMWARE_OFFSET = 0x1000
PARTITION_TABLE_OFFSETS = [0x8000, 0xe000]
PARTITION_TABLE_MAGIC = b'\xaa\x50'
BLOCK_SIZE = 4096

DEFAULT_PRODUCT = 'warp4'

# The firmware detects the emulator with the first three bytes and uses the generic Ethernet PHY. See ethernet.cpp.
FACTORY_MAC = bytes.fromhex('024223000010')
UID = 'emu'
WIFI_PASSPHRASE = 'test-test-test-test'

FACTORY_NFC_TAGS = json.dumps([{'tag_type': 2, 'tag_id': f'04:00:00:00:00:00:0{i}'} for i in range(1, 4)])

VSPI_PINS = {'CLK': 18, 'MOSI': 23, 'MISO': 19}
HSPI_PINS = {'CLK': 14, 'MOSI': 13, 'MISO': 12}
ETHERNET_BRICK_SPI_PINS = {'CLK': 32, 'MOSI': 33, 'MISO': 35}

PORT_PINS = {
    'esp32': {
        'A': VSPI_PINS | {'CS_LOW': 16},
        'B': VSPI_PINS | {'CS_LOW': 33},
        'C': VSPI_PINS | {'CS_LOW': 17},
        'D': HSPI_PINS | {'CS_LOW': 25},
        'E': HSPI_PINS | {'CS_LOW': 26},
        'F': HSPI_PINS | {'CS_LOW': 27},
    },
    # The Bricklets are selected with a demultiplexer. The emulator does not support this, every virtual Bricklet needs its own chip select pin.
    # With these three ports, there is a pin for each port that has a different level than for the other two.
    # Port A only works if port F is used too.
    'esp32_ethernet': {
        'C': ETHERNET_BRICK_SPI_PINS | {'CS_LOW': 12, 'LOW1': 13, 'LOW2': 14},
        'F': ETHERNET_BRICK_SPI_PINS | {'HIGH0': 12, 'CS_HIGH': 13, 'LOW2': 14},
        'A': ETHERNET_BRICK_SPI_PINS | {'HIGH0': 12, 'LOW1': 13, 'CS_HIGH': 14},
    },
}

# slirp4netns uses 10.0.2.2 as gateway, 10.0.2.3 as DNS server and starts its DHCP range at 10.0.2.15.
SUBNET = '10.0.2.0/24'
HOST_IP = '10.0.2.1'
ESP_IP = '10.0.2.15'

TEST_PORTS = [80, 443, 502, 4223] # HTTP, HTTPS, Modbus TCP, TFP

CLOCK_PORT = 5557
CLOCK_STEP = 0.001
CLOCK_MAX_LAG = 0.2

# Protobuf messages with length prefix: Registration with a TimeClaim, TimeGrant of CLOCK_STEP and the end of TimeWaiting.
# See https://github.com/espressif/esp-emulator/blob/main/proto/esp_cosim.proto
CLOCK_REGISTER = b'\x10\0\0\0\x22\x0e\x08\x01\x12\x05clock\x1a\x03\xba\x01\0'
CLOCK_GRANT = b'\x07\0\0\0\xc2\x02\x04\x08\xc0\x84\x3d'
CLOCK_WAITING = b'\xca\x02\0'

def find_latest_firmware(product):
    for suffix in ['esptool', 'merged']:
        path = SOFTWARE_DIR / 'build' / f'{product.env}_firmware_latest_{suffix}.bin'
        if path.exists():
            return path

    return None

def create_littlefs(size, files):
    # The firmware is configured to use disk version 2.0 and can't mount newer ones.
    fs = LittleFS(block_size=BLOCK_SIZE, block_count=size // BLOCK_SIZE, name_max=64, disk_version=0x00020000)

    for name, content in files.items():
        with fs.open(name, 'w') as f:
            f.write(content)

    return fs.context.buffer

def find_product_name(firmware_path):
    # The firmware contains paths of the libraries with the name of the PlatformIO environment.
    match = re.search(rb'libdeps/(\w+)/', firmware_path.read_bytes())
    if match is None:
        return None

    env = match.group(1).decode()
    names = [name for name, product in PRODUCTS.items() if f'{env}_'.startswith(f'{product.env}_')]
    return max(names, key=lambda name: len(PRODUCTS[name].env), default=None)

def create_missing_filesystems(flash, product):
    filesystems = {
        'factorydata': {'sku': product.sku, 'nfc_tags': FACTORY_NFC_TAGS} if product.sku is not None else {},
        'data': {},
        'spiffs': {},
    }

    entry_offset = next(x for x in PARTITION_TABLE_OFFSETS if flash.startswith(PARTITION_TABLE_MAGIC, x))

    while flash.startswith(PARTITION_TABLE_MAGIC, entry_offset):
        offset, size, label = struct.unpack_from('<4xII16s', flash, entry_offset)
        files = filesystems.get(label.rstrip(b'\0').decode())
        entry_offset += 32

        if files is not None and flash[offset:offset + 2 * BLOCK_SIZE] == b'\xff' * 2 * BLOCK_SIZE:
            flash[offset:offset + size] = create_littlefs(size, files)

def write_flash(firmware_path, flash_path, product):
    firmware = firmware_path.read_bytes()

    if not any(firmware[x - FIRMWARE_OFFSET:].startswith(PARTITION_TABLE_MAGIC) for x in PARTITION_TABLE_OFFSETS):
        sys.exit(f"{firmware_path} has no partition table. Use an unencrypted *_esptool.bin or *_merged.bin")

    # Like esptool, only overwrite what is part of the firmware image. This keeps the config.
    flash = bytearray(flash_path.read_bytes() if flash_path.exists() else b'\xff' * FLASH_SIZE)
    flash[FIRMWARE_OFFSET:FIRMWARE_OFFSET + len(firmware)] = firmware
    create_missing_filesystems(flash, product)
    flash_path.write_bytes(flash)

def write_efuses(efuse_path):
    block0 = bytearray(28)
    block0[4:10] = FACTORY_MAC[::-1]
    block0[10] = mac_crc(FACTORY_MAC)
    # Chip revision 3
    block0[13] = 0x80
    block0[22] = 0x10

    # See esp32_common.cpp for the layout. The firmware would burn random values if the unused bytes were zero.
    passphrase = b''.join(base58decode(x).to_bytes(3, 'little') for x in WIFI_PASSPHRASE.split('-'))
    block3 = bytearray(range(32))
    block3[0:2] = b'\0\0'
    block3[7:12] = passphrase[:5]
    block3[20:23] = passphrase[5:8]
    block3[23] = 0
    block3[24:28] = passphrase[8:]
    block3[28:32] = struct.pack('<I', base58decode(UID))

    efuse_path.write_bytes(block0 + bytes(64) + block3)

def mac_crc(mac):
    crc = 0

    for byte in mac:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8c if crc & 1 else 0)

    return crc

def enter_network_namespace():
    uid = os.getuid()
    gid = os.getgid()

    os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWNET)

    Path('/proc/self/setgroups').write_text('deny')
    Path('/proc/self/uid_map').write_text(f'0 {uid} 1')
    Path('/proc/self/gid_map').write_text(f'0 {gid} 1')

    subprocess.check_call(['ip', 'link', 'set', 'lo', 'up'])

def enter_network_namespace_with_internet():
    ready_read, ready_write = os.pipe()
    exit_read, exit_write = os.pipe()

    # slirp4netns has to be started outside of the namespace but needs it to exist.
    slirp = subprocess.Popen(['sh', '-c', f'read _; exec slirp4netns --disable-host-loopback --ready-fd={ready_write} --exit-fd={exit_read} {os.getpid()} slirp0'],
                             pass_fds=[ready_write, exit_read], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    os.close(ready_write)
    os.close(exit_read)

    enter_network_namespace()
    slirp.stdin.write(b'\n')
    slirp.stdin.close()

    if os.read(ready_read, 1) != b'1':
        sys.exit("slirp4netns failed to start")

    for command in [
        'link add br0 type bridge',
        'tuntap add dev tap0 mode tap',
        'link set slirp0 master br0 up',
        'link set tap0 master br0 up',
        f'addr add {HOST_IP}/24 dev br0',
        'link set br0 up',
    ]:
        subprocess.check_call(['ip'] + command.split())

def port_forwarding(ports):
    return f'user,net={SUBNET}' + ''.join(f',hostfwd=tcp:127.0.0.1:{host_port}-:{port}' for host_port, port in ports.items())

def run_clock():
    # The emulator is too slow with a TAP interface: It sleeps for the whole time the ESP is idle, without subtracting the time it needed for the emulation.
    # Control its clock instead.
    while True:
        try:
            sock = socket.create_connection(('127.0.0.1', CLOCK_PORT))
            break
        except ConnectionRefusedError:
            time.sleep(0.1)

    with sock, sock.makefile('rb') as f:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.sendall(CLOCK_REGISTER)
        due = time.monotonic()

        while len(header := f.read(4)) == 4:
            if not f.read(struct.unpack('<I', header)[0]).endswith(CLOCK_WAITING):
                continue

            # Only catch up a bit after high load. Otherwise the ESP would run faster than real time for too long.
            now = time.monotonic()
            due = max(due + CLOCK_STEP, now - CLOCK_MAX_LAG)
            time.sleep(max(0, due - now))
            sock.sendall(CLOCK_GRANT)

def find_bricklet(bricklet):
    # The .wasm has to match the Bricklet firmware that is embedded in the ESP firmware.
    zbin, = (SOFTWARE_DIR / 'src' / 'modules').glob(f'{bricklet.firmware}*.zbin')
    return zbin.with_suffix('.wasm')

def write_board(product, bricklet_paths, board_path):
    parts = {}

    for name, bricklet in product.bricklets.items():
        path = bricklet_paths.get(name, find_bricklet(bricklet))
        if not path.exists():
            sys.exit(f"{path} not found. Build it in the repository of the Bricklet or pass --bricklet {name}=PATH")

        parts[name] = {'module': str(path.resolve()), 'pins': PORT_PINS[product.brick][bricklet.port], 'addr': bricklet.variant}

    board_path.write_text(json.dumps({'parts': parts}))

def emulator_args(args, flash_path, efuse_path, board_path, net):
    return [
        args.emulator,
        '--chip', 'esp32',
        '--psram-size', '8M',
        '--firmware', flash_path,
        '--efuse', efuse_path,
        '--save-state',
        '--net', net,
        '--wifi-fw-ap-password', WIFI_PASSPHRASE,
        '--control-tcp', f'127.0.0.1:{CONTROL_PORT}',
        '--cosim-board', board_path,
    ]

def run_interactive(args, flash_path, efuse_path, board_path, env):
    print(f"Web interface: http://127.0.0.1:{args.http_port} https://127.0.0.1:{args.https_port}", flush=True)

    proc = subprocess.Popen(emulator_args(args, flash_path, efuse_path, board_path, port_forwarding({args.http_port: 80, args.https_port: 443})), env=env)

    while True:
        try:
            return proc.wait()
        except KeyboardInterrupt:
            # The emulator receives the SIGINT too and saves the flash before it exits.
            pass

def run_tests(args, flash_path, efuse_path, board_path, env):
    # uv can't download anything in the network namespace.
    subprocess.check_call(['uv', 'run', '-q', '--isolated', '--locked', '--group', 'iso15118-tests', 'true'], cwd=SOFTWARE_DIR)

    # The tests expect the web server on ports 80 and 443. In a network namespace those can be used without root.
    if b'Running in esp-emulator' in args.firmware.read_bytes():
        if shutil.which('slirp4netns') is None:
            sys.exit("slirp4netns not found. Install it with: sudo apt install slirp4netns")

        enter_network_namespace_with_internet()
        host = ESP_IP
        net = f'tap,ifname=tap0,net={SUBNET}'
        clock_args = ['--cosim-tcp', f'127.0.0.1:{CLOCK_PORT}']
        threading.Thread(target=run_clock, daemon=True).start()
    else:
        print("The firmware does not support Ethernet in the emulator. The ESP can't connect to servers started by tests", flush=True)
        enter_network_namespace()
        host = '127.0.0.1'
        net = port_forwarding({port: port for port in TEST_PORTS})
        clock_args = []

    print(f"Console log: {args.console_log}", flush=True)

    with open(args.console_log, 'wb') as console_log:
        proc = subprocess.Popen(emulator_args(args, flash_path, efuse_path, board_path, net) + clock_args, env=env, stdin=subprocess.DEVNULL, stdout=console_log, stderr=subprocess.STDOUT)

        # Containers are not reachable from the network namespace. Hide Docker to skip tests that need it.
        try:
            return subprocess.call([sys.executable, SOFTWARE_DIR / 'test_runner' / 'test_runner.py', '--host', host, '--emulator', args.type] + args.test_runner_args,
                                   env=dict(os.environ, UV_OFFLINE='1', DOCKER_HOST='unix:///nonexistent'))
        finally:
            proc.terminate()
            proc.wait()

def main():
    parser = argparse.ArgumentParser(description="Run a firmware in https://github.com/espressif/esp-emulator")
    parser.add_argument("test_runner_args", nargs='*', help="Run test_runner.py with these arguments against the emulator. Put -- in front if they contain options.")
    parser.add_argument("--firmware", type=Path, help="*_esptool.bin or *_merged.bin to run. Default: latest build of the product")
    parser.add_argument("--type", choices=PRODUCTS, help=f"Product to emulate. Default: product of --firmware or {DEFAULT_PRODUCT}")
    parser.add_argument("--flash", type=Path, help="Flash image that keeps the config between runs. Created if missing. Default: start with an empty flash")
    parser.add_argument("--emulator", default=shutil.which('esp-emu'), help="Path to esp-emu. Default: search in PATH")
    parser.add_argument("--bricklet", action='append', default=[], metavar="NAME=PATH", help="Use another *.wasm for a Bricklet, for example evse=/tmp/evse.wasm")
    parser.add_argument("--http-port", type=int, default=18080, help="Local port of the web interface. Not used when running tests")
    parser.add_argument("--https-port", type=int, default=18443, help="Local port of the web interface (HTTPS). Not used when running tests")
    parser.add_argument("--console-log", type=Path, default=Path(tempfile.gettempdir()) / 'esp_emulator_console.log', help="Serial console output when running tests")

    args = parser.parse_args()

    if args.emulator is None:
        sys.exit("esp-emu not found. Install it from https://github.com/espressif/esp-emulator/releases or pass --emulator")

    if args.type is None:
        args.type = (find_product_name(args.firmware) if args.firmware is not None else None) or DEFAULT_PRODUCT

    product = PRODUCTS[args.type]

    if args.firmware is None:
        args.firmware = find_latest_firmware(product)

    if args.firmware is None:
        sys.exit(f"No {args.type} firmware found in build/. Build one or pass --firmware")

    if find_product_name(args.firmware) not in (args.type, None):
        sys.exit(f"{args.firmware} is not a firmware for {args.type}")

    bricklet_paths = {name: Path(path) for name, _, path in (x.partition('=') for x in args.bricklet)}
    if unknown := bricklet_paths.keys() - product.bricklets.keys():
        sys.exit(f"{args.type} has no Bricklet {', '.join(sorted(unknown))}. It has {', '.join(product.bricklets)}")

    print(f"Firmware: {args.firmware.resolve()}", flush=True)

    env = dict(os.environ)
    env.setdefault('RUST_LOG', 'warn')

    with tempfile.TemporaryDirectory() as d:
        flash_path = args.flash if args.flash is not None else Path(d) / 'flash.bin'
        write_flash(args.firmware, flash_path, product)

        efuse_path = Path(d) / 'efuse.bin'
        write_efuses(efuse_path)

        board_path = Path(d) / 'board.json'
        write_board(product, bricklet_paths, board_path)

        if len(args.test_runner_args) > 0:
            return run_tests(args, flash_path, efuse_path, board_path, env)

        return run_interactive(args, flash_path, efuse_path, board_path, env)

if __name__ == '__main__':
    sys.exit(main())
