#!/usr/bin/env -S uv run --group tests --script

"""Exercise manual and monthly charge-log uploads against a local relay."""

import base64
import json
import os
import queue
import struct
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from functools import partial
from typing import TYPE_CHECKING
import uuid

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext
from software.test_runner.remote_access_snapshot import RemoteAccessSnapshot
from software.test_runner.testbox.testbox import TestBox
from software.src.modules.charge_tracker.tests._common import make_standalone_charger, unplug_test_vehicle
from software.src.modules.charge_tracker.generated.csv_flavor_enum import CSVFlavor
from software.src.modules.charge_tracker.generated.file_type_enum import FileType
from software.src.modules.charge_tracker.generated.generation_state_enum import GenerationState
from software.src.generated.language_enum import Language

from software.src.modules.charge_manager.box_emu import Charger

if TYPE_CHECKING:
    from software.src.modules.remote_access.tests.remote_access import WireGuardTestPeer


CERT_ID = 2
USER_UUID = uuid.UUID("e4535915-0069-4b3c-9c7f-5a447e82cd08")
PACKET_ACK = 1
PACKET_NACK = 2
PACKET_METADATA = 3
PACKET_REQUEST = 4

# Both sockets use the relay's random link-local address. Discovery also runs
# after reboots, which replace the device's address during monthly upload tests.
RELAY_SCRIPT = r"""
import base64
import json
import os
import select
import socket
import sys
import threading
import time

from discovery import discover

local = sys.argv[1]
index = socket.if_nametoindex("wg0")

def keep_discovering():
    while True:
        try:
            discover(local, 0x4d47)
        except (AssertionError, OSError):
            pass  # Retry while the device is rebooting or reconnecting.
        time.sleep(1)

threading.Thread(target=keep_discovering, daemon=True).start()

udp = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
udp.bind((local, 12345, 0, index))
tcp = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
tcp.bind((local, 8080, 0, index))
tcp.listen(1)
print(json.dumps({'kind': 'ready'}), flush=True)

client = None
size = 0
prefix = b''
pending = b''
peer = None
while True:
    readers = [0, udp, tcp]
    if client is not None:
        readers.append(client)
    for source in select.select(readers, [], [])[0]:
        if source == 0:
            chunk = os.read(0, 4096)
            if not chunk:
                sys.exit(0)
            pending += chunk
            while b'\n' in pending:
                line, pending = pending.split(b'\n', 1)
                command = json.loads(line)
                payload = bytes.fromhex(command['packet'])
                assert peer is not None
                udp.sendto(payload, peer)
        elif source is udp:
            packet, source_address = udp.recvfrom(2048)
            peer = source_address
            print(json.dumps({'kind': 'udp', 'packet': packet.hex()}), flush=True)
        elif source is tcp:
            client, _ = tcp.accept()
            size = 0
            prefix = b''
        else:
            chunk = client.recv(8192)
            if chunk:
                size += len(chunk)
                prefix += chunk[:max(0, 512 - len(prefix))]
            else:
                client.close()
                client = None
                print(json.dumps({'kind': 'tcp', 'size': size,
                                  'prefix': base64.b64encode(prefix).decode()}), flush=True)
"""


class ChargeLogRelay:
    def __init__(self):
        self.process: subprocess.Popen | None = None
        self.events: queue.Queue[dict] = queue.Queue()
        self.reader: threading.Thread | None = None

    def start(self, peer: "WireGuardTestPeer"):
        from software.src.modules.remote_access.tests.remote_access import WG_CONTAINER_NAME

        # This suite has only one management peer. Keep its wildcard and link-local
        # route so discovery and replies still work when a reboot changes IPs.
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME, "wg", "set", "wg0",
             "peer", peer.device_public, "allowed-ips", "::/0"],
            check=True, capture_output=True, text=True,
        )
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME, "ip", "-6", "route",
             "replace", "fe80::/64", "dev", "wg0", "src", peer.relay_ip],
            check=True, capture_output=True, text=True,
        )
        self.process = subprocess.Popen(
            ["docker", "exec", "-i", WG_CONTAINER_NAME, "python3", "-u", "-c", RELAY_SCRIPT, peer.relay_ip],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1,
        )
        self.reader = threading.Thread(target=self._read_events, daemon=True)
        self.reader.start()
        self.next_event("ready", timeout=10)

    def _read_events(self):
        assert self.process is not None and self.process.stdout is not None
        for line in self.process.stdout:
            self.events.put(json.loads(line))

    def next_event(self, kind: str, timeout: float = 30) -> dict:
        try:
            event = self.events.get(timeout=timeout)
        except queue.Empty as exc:
            details = ""
            if self.process is not None and self.process.poll() is not None:
                details = f" (relay exited {self.process.returncode}: {self.process.stderr.read()})"
            raise AssertionError(f"Timed out waiting for relay {kind} event{details}") from exc
        assert event["kind"] == kind, f"Expected {kind}, received {event}"
        return event

    def send_response(self, packet_type: int, reason: int | None = None):
        assert self.process is not None and self.process.stdin is not None
        payload = bytes([reason]) if reason is not None else b""
        header = struct.pack("<HHHBB", 0x1234, len(payload), 0, 1, packet_type)
        self.process.stdin.write(json.dumps({"packet": (header + payload).hex()}) + "\n")
        self.process.stdin.flush()

    def stop(self):
        if self.process is None:
            return
        if self.process.stdin is not None:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=5)
        if self.reader is not None:
            self.reader.join(timeout=5)
        self.process = None


_server = None
_peer: "WireGuardTestPeer | None" = None
_relay: ChargeLogRelay | None = None
_original_charge_config: dict | None = None
_snapshot: RemoteAccessSnapshot | None = None


def _handle_relay_request(
    peer: "WireGuardTestPeer",
    registered: threading.Event,
    registration_response: str,
    _method: str,
    path: str,
    body: bytes,
) -> tuple[int, str]:
    if "/api/charger/add" in path or "/api/add_with_token" in path:
        # Registration generates the device's management keys on-board.
        charger = json.loads(body)["charger"]
        peer.set_management_peer(charger["charger_pub"], charger["psk"])
        registered.set()
        return 200, registration_response

    if "/api/management" in path:
        return 200, json.dumps({
            "configured_users": [1],
            "configured_users_emails": ["test@example.com"],
            "configured_users_uuids": [str(USER_UUID)],
        })

    return 404, '{"error":"not found"}'


def _wait_for_management_connection(tc: TestContext, *, timeout: float) -> None:
    from software.src.modules.remote_access.generated.connection_state_enum import ConnectionState

    tc.wait_for(
        lambda: tc.assert_eq(ConnectionState.CONNECTED, tc.api("remote_access/state", timeout=3)[0]["state"]),
        timeout=timeout,
    )


def suite_setup(tc: TestContext):
    global _server, _peer, _relay, _original_charge_config, _snapshot, CERT_ID
    tc.set_test_timeout(120)
    tc.require_modules("remote_access")
    from software.src.modules.remote_access.tests.remote_access import WG_MTU, WireGuardTestPeer

    initial_state = tc.api("charge_tracker/state")  # Skip if no device is configured.
    tc.assert_eq(GenerationState.READY, initial_state["generator_state"])
    tc.get_local_ip()
    charge_config = tc.api("charge_tracker/config")
    if "remote_upload_configs" not in charge_config:
        tc.skip("Firmware does not include charge-log sending")
    if charge_config["remote_upload_configs"]:
        tc.skip("Monthly uploads are configured and could interfere with this relay test")
    _original_charge_config = charge_config
    _snapshot = RemoteAccessSnapshot.capture(tc)
    CERT_ID = _snapshot.cert_id

    _server = tc.create_test_https_server(CERT_ID, "charge_log_send_test_cert")
    _peer = WireGuardTestPeer()
    _peer.generate_keys()
    try:
        _peer.start()
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")

    registered = threading.Event()
    registration_response = json.dumps({
        "charger_uuid": str(uuid.uuid4()),
        "charger_password": base64.b64encode(os.urandom(16)).decode(),
        "management_pub": _peer.relay_public,
        "user_id": str(USER_UUID),
    })
    _server.set_response_fn(partial(_handle_relay_request, _peer, registered, registration_response))
    nacl_public = X25519PrivateKey.generate().public_key().public_bytes_raw()
    tc.api("remote_access/register", {
        "config": {
            "enable": True, "relay_host": tc.get_local_ip(), "relay_port": _server.port,
            "email": "test@example.com", "cert_id": CERT_ID, "mtu": WG_MTU,
        },
        "note": "", "public_key": base64.b64encode(nacl_public).decode(),
        "user_uuid": "null", "auth_token": "null",
    }, timeout=10)
    tc.assert_(registered.wait(timeout=15))

    _wait_for_management_connection(tc, timeout=60)
    _peer.discover_management()
    _relay = ChargeLogRelay()
    _relay.start(_peer)


def suite_teardown(tc: TestContext):
    global _server, _peer, _relay, _snapshot
    if _server is None:
        return

    from software.src.modules.remote_access.tests.remote_access import WG_MTU

    server, peer, relay, snapshot = _server, _peer, _relay, _snapshot
    _server = _peer = _relay = _snapshot = None
    with ExitStack() as cleanup:
        if snapshot is not None:
            cleanup.callback(snapshot.restore, tc)
        cleanup.callback(server.stop)
        cleanup.callback(tc.api, "certs/remove", {"id": CERT_ID})
        if snapshot is not None:
            cleanup.callback(snapshot.clear_registration, tc, server)
        if peer is not None:
            cleanup.callback(peer.stop)
        if relay is not None:
            cleanup.callback(relay.stop)
        cleanup.callback(time.sleep, 1)

        tc.api("remote_access/config_update", {
            "enable": False, "relay_host": tc.get_local_ip(), "relay_port": server.port,
            "email": "test@example.com", "cert_id": CERT_ID, "mtu": WG_MTU,
        }, timeout=3)


def _send_upload(tc: TestContext, file_type: str):
    tc.api(f"charge_tracker/send_charge_log_{file_type}", {
        "api_not_final_acked": True,
        "user_filter": -2, "device_filter": -2,
        "start_timestamp_min": 0, "end_timestamp_min": 0,
        "current_timestamp_min": int(time.time() // 60),
        "language": Language.ENGLISH, "csv_delimiter": CSVFlavor.EXCEL,
        "letterhead": "Charge log test", "persist_letterhead": False,
        "cookie": 42, "remote_access_user_uuid": str(USER_UUID),
    }, timeout=10)


def _next_packet(tc: TestContext, packet_type: int, timeout: float = 30) -> bytes:
    assert _relay is not None
    packet = bytes.fromhex(_relay.next_event("udp", timeout)["packet"])
    tc.assert_ge(8, len(packet))
    magic, length, seq, version, actual_type = struct.unpack_from("<HHHBB", packet)
    tc.assert_eq((0x1234, len(packet) - 8, 0, 1, packet_type),
                 (magic, length, seq, version, actual_type))
    return packet[8:]


def _request(tc: TestContext, file_type: str) -> bytes:
    _send_upload(tc, file_type)
    digest = _next_packet(tc, PACKET_REQUEST)
    tc.assert_eq(32, len(digest))
    return digest


def _metadata(tc: TestContext, suffix: str, monthly: bool = False):
    assert _relay is not None
    _relay.send_response(PACKET_ACK)
    payload = _next_packet(tc, PACKET_METADATA)
    tc.assert_eq(USER_UUID.bytes, payload[:16])
    filename_len, display_name_len = struct.unpack_from("<HH", payload, 16)
    tc.assert_eq(b"en", payload[20:22])
    tc.assert_eq(1 if monthly else 0, payload[22])
    tc.assert_eq(23 + filename_len + display_name_len, len(payload))
    filename = payload[23:23 + filename_len].decode()
    display_name = payload[23 + filename_len:].decode()
    tc.assert_(filename.endswith(suffix))
    tc.assert_(len(display_name) > 0)


def _receive_file(tc: TestContext) -> dict:
    assert _relay is not None
    _relay.send_response(PACKET_ACK)  # Metadata accepted.
    _relay.send_response(PACKET_ACK)  # Open the data connection.
    return _relay.next_event("tcp", timeout=60)


def _wait_until_ready(tc: TestContext, timeout: float = 10):
    tc.wait_for(lambda: tc.assert_eq(GenerationState.READY, tc.api("charge_tracker/state")["generator_state"]), timeout=timeout)


def teardown(tc: TestContext):
    from software.src.modules.remote_access.generated.nack_reason_enum import NackReason

    # Every exchange must release the generation lock, including Nack paths.
    try:
        _wait_until_ready(tc, timeout=2)
    except AssertionError:
        # A failed assertion can leave a request awaiting a relay response.
        assert _relay is not None
        _relay.send_response(PACKET_NACK, NackReason.BUSY)
        _wait_until_ready(tc, timeout=5)


def test_csv_upload(tc: TestContext):
    tc.set_test_timeout(120)
    assert _relay is not None
    _request(tc, "csv")
    _metadata(tc, ".csv")
    received = _receive_file(tc)
    data = base64.b64decode(received["prefix"])
    tc.assert_(received["size"] >= len(data) > 0)
    tc.assert_(data.startswith(b"sep=;\r\n"))
    tc.assert_(b"Start time" in data)
    time.sleep(0.5)  # TCP EOF precedes the firmware's WaitingForFinalAck assignment.
    _relay.send_response(PACKET_ACK)


def test_pdf_upload(tc: TestContext):
    tc.set_test_timeout(120)
    assert _relay is not None
    _request(tc, "pdf")
    _metadata(tc, ".pdf")
    received = _receive_file(tc)
    data = base64.b64decode(received["prefix"])
    tc.assert_(received["size"] > 100)
    tc.assert_(data.startswith(b"%PDF-"))
    time.sleep(0.5)
    _relay.send_response(PACKET_ACK)


def test_already_sent_skips_transfer(tc: TestContext):
    from software.src.modules.remote_access.generated.nack_reason_enum import NackReason

    assert _relay is not None
    _request(tc, "csv")
    _relay.send_response(PACKET_NACK, NackReason.ALREADY_SENT)
    # An AlreadySent reply finishes this upload. A new request must be accepted
    # without any metadata or TCP connection from the first attempt.
    _wait_until_ready(tc)
    _request(tc, "csv")
    _relay.send_response(PACKET_NACK, NackReason.BUSY)


def test_busy_request_can_be_retried(tc: TestContext):
    from software.src.modules.remote_access.generated.nack_reason_enum import NackReason

    assert _relay is not None
    digest = _request(tc, "csv")
    _relay.send_response(PACKET_NACK, NackReason.BUSY)
    _wait_until_ready(tc)
    tc.assert_eq(digest, _request(tc, "csv"))
    _relay.send_response(PACKET_NACK, NackReason.ALREADY_SENT)


def test_metadata_rejection_can_be_retried(tc: TestContext):
    from software.src.modules.remote_access.generated.nack_reason_enum import NackReason

    assert _relay is not None
    _request(tc, "csv")
    _metadata(tc, ".csv")
    _relay.send_response(PACKET_NACK, NackReason.BUSY)
    _wait_until_ready(tc)
    _request(tc, "csv")
    _relay.send_response(PACKET_NACK, NackReason.ALREADY_SENT)


def _monthly_upload_timestamp(tc: TestContext) -> int:
    return tc.api("charge_tracker/config")["remote_upload_configs"][0]["last_upload_timestamp_min"]


def _boot_with_monthly_upload(tc: TestContext, file_type: int, *, last_upload_timestamp_min: int = 0):
    assert _original_charge_config is not None

    users = tc.api("remote_access/config")["users"]
    tc.assert_(any(user["id"] == 1 and user["uuid"] == str(USER_UUID) for user in users))

    config = dict(_original_charge_config)
    config["remote_upload_configs"] = [{
        "user_id": 1,
        "file_type": file_type,
        "language": Language.ENGLISH,
        "letterhead": "Monthly charge log test",
        "user_filter": -2,
        "device_filter": -2,
        "csv_delimiter": CSVFlavor.EXCEL,
        "filter_empty_charges": True,
        "last_upload_timestamp_min": last_upload_timestamp_min,
    }]
    tc.restore_before_teardown("charge_tracker/config")
    tc.api("charge_tracker/config_update", config, timeout=5)
    tc.assert_eq(last_upload_timestamp_min, _monthly_upload_timestamp(tc))
    tc.reboot()


def _expect_monthly_upload(tc: TestContext, file_type: int, *, timeout: float = 90):
    digest = _next_packet(tc, PACKET_REQUEST, timeout=timeout)
    tc.assert_eq(32, len(digest))
    _metadata(tc, ".pdf" if file_type == FileType.PDF else ".csv", monthly=True)


def _start_monthly_upload(tc: TestContext, file_type: int):
    _boot_with_monthly_upload(tc, file_type)
    _expect_monthly_upload(tc, file_type)


def _finish_monthly_upload(tc: TestContext):
    assert _relay is not None
    time.sleep(0.5)
    _relay.send_response(PACKET_ACK)

    tc.wait_for(lambda: tc.assert_gt(0, _monthly_upload_timestamp(tc)), timeout=15)
    _wait_until_ready(tc)


def test_monthly_csv_upload(tc: TestContext):
    tc.set_test_timeout(180)
    _start_monthly_upload(tc, file_type=FileType.CSV)
    received = _receive_file(tc)
    data = base64.b64decode(received["prefix"])
    tc.assert_(received["size"] >= len(data) > 0)
    tc.assert_(data.startswith(b"sep=;\r\n"))
    tc.assert_(b"Start time" in data)
    _finish_monthly_upload(tc)


def test_monthly_pdf_upload(tc: TestContext):
    tc.set_test_timeout(180)
    _start_monthly_upload(tc, file_type=FileType.PDF)
    received = _receive_file(tc)
    data = base64.b64decode(received["prefix"])
    tc.assert_(received["size"] > 100)
    tc.assert_(data.startswith(b"%PDF-"))
    _finish_monthly_upload(tc)


def _current_charge_user(tc: TestContext) -> int:
    return tc.api("charge_tracker/current_charge/user_id", timeout=3)


def _wait_for_charge_user(tc: TestContext, user_id: int) -> None:
    tc.wait_for(lambda: tc.assert_eq(user_id, _current_charge_user(tc)), timeout=10)


@contextmanager
def _tracked_test_charge(tc: TestContext) -> Iterator[TestBox]:
    assert _original_charge_config is not None
    modules = tc.api("info/modules")
    if not modules.get("evse_common"):
        tc.skip("A charger with a testbox is required")
    if not modules.get("debug"):
        tc.skip("Scheduler task accounting is unavailable")
    testbox = tc.get_testbox()

    unplug_test_vehicle(tc, testbox)
    with ExitStack() as cleanup:
        cleanup.callback(_wait_for_management_connection, tc, timeout=60)
        make_standalone_charger(tc, cleanup)
        for path, config in (
            ("evse/auto_start_charging", {"auto_start_charging": True}),
            ("evse/user_enabled", {"enabled": False}),
        ):
            tc.override_config(cleanup, path, config, timeout=5)
        cleanup.callback(unplug_test_vehicle, tc, testbox)
        cleanup.callback(tc.api, "charge_tracker/config_update", _original_charge_config, timeout=5)
        testbox.set_cp("C")
        _wait_for_charge_user(tc, 0)
        yield testbox


def _monthly_upload_runs(tc: TestContext) -> int:
    # Between reboot and upload, the monthly check is the only charge tracker task.
    accounting = tc.http_request("GET", "/debug/task_accounting_simple", timeout=3).decode()
    runs = [int(line.split()[1]) for line in accounting.splitlines() if "/charge_tracker.cpp:" in line]
    tc.assert_le(1, len(runs))
    return runs[0] if runs else 0


def _wait_for_monthly_run(tc: TestContext, previous: int, *, timeout: float = 13) -> int:
    return tc.wait_for(lambda: tc.assert_gt(previous, _monthly_upload_runs(tc)), timeout=timeout, poll_delay=0.25)


def _assert_no_upload_while_charging(tc: TestContext):
    assert _relay is not None
    tc.assert_ge(0, _current_charge_user(tc))
    tc.assert_true(_relay.events.empty())


def test_monthly_upload_retries_after_local_charging(tc: TestContext):
    tc.set_test_timeout(180)

    tc.restore_before_teardown('rtc/config')
    tc.api('rtc/config/auto_sync', False)

    if 'ntp' in tc.api('info/modules'):
        tc.restore_before_teardown('ntp/config')
        tc.api('ntp/config/enable', False)

    tc.api('rtc/time_update', {
        "year": 2026,
        "month": 11,
        "day": 29,
        "hour": 23,
        "minute": 0,
        "second": 0,
        "weekday": 255 # This forces rtc/time_update to accept this time
    })

    with _tracked_test_charge(tc) as testbox:
        tc.api('ntp/config/enable', True)
        _boot_with_monthly_upload(tc, file_type=FileType.CSV)
        tc.wait_for_clock_synced(timeout=15)
        _wait_for_management_connection(tc, timeout=15)

        first = _wait_for_monthly_run(tc, 0, timeout=20)
        # The first run may predate the first sample. Time two observed runs instead.
        second = _wait_for_monthly_run(tc, first)
        observed_at = time.monotonic()
        tc.assert_eq(second + 1, _wait_for_monthly_run(tc, second))
        tc.assert_epsilon(10, 1.5, time.monotonic() - observed_at)
        _assert_no_upload_while_charging(tc)

        unplug_test_vehicle(tc, testbox)
        _expect_monthly_upload(tc, file_type=FileType.CSV, timeout=12)
        _receive_file(tc)
        _finish_monthly_upload(tc)


@contextmanager
def _emulated_charger_configured(tc: TestContext) -> (Charger, int):
    tc.require_modules("charge_manager")

    emulator_running = False
    emulator_thread: threading.Thread | None = None

    # Start emulated charger
    emulated_charger = Charger(44920, "0.0.0.0", True)
    emulated_charger.supported_current = 32000

    def stop_emulator():
        nonlocal emulator_running
        nonlocal emulator_thread
        nonlocal emulated_charger

        emulator_running = False
        if emulator_thread:
            emulator_thread.join(1)
            emulator_thread = None
            emulated_charger = None

    def emulator_thread_fn():
        nonlocal emulator_running
        nonlocal emulated_charger

        while emulator_running:
            if emulated_charger.recv():
                emulated_charger.tick()
                emulated_charger.send()

            time.sleep(0.1)

    emulator_thread = threading.Thread(target=emulator_thread_fn)
    emulator_running = True
    emulator_thread.start()

    with ExitStack() as stack:
        stack.callback(stop_emulator)

        tc.restore_before_teardown("charge_manager/config")
        tc.api("charge_manager/config/chargers", [{
            "host": tc.get_local_ip(),
            "name": "emu",
            "rot": 1,
            "uid": 44920
        }])
        tc.api("charge_manager/config/enable_charge_manager", True)
        tc.api("charge_manager/config/enable_central_management", True)
        tc.api("charge_manager/config/maximum_available_current", 32000)
        tc.api("charge_manager/config/default_available_current", 32000)

        next_user_id = tc.api("users/config/next_user_id")
        tc.api("users/add", {
            "id": next_user_id,
            "roles": 0,
            "current": 32000,
            "display_name": str(uuid.uuid4())[:8], # random enough for now
            "username": str(uuid.uuid4())[:8],
            "digest_hash": ""
        })

        stack.callback(lambda: tc.api("users/remove", next_user_id))

        tc.reboot()

        # Wait for charger to receive first request
        tc.wait_for(lambda: tc.assert_gt(0, emulated_charger.req_version), timeout=30)
        # Wait for manager to receive first response
        tc.wait_for(lambda: tc.assert_gt(0, tc.api("charge_manager/state/chargers/0/lu")), timeout=30)
        yield emulated_charger, next_user_id


def test_monthly_upload_retries_after_remote_charging(tc: TestContext):
    tc.set_test_timeout(180)

    with _emulated_charger_configured(tc) as (emulated_charger, user_id):
        tc.restore_before_teardown('rtc/config')
        tc.api('rtc/config/auto_sync', False)

        if 'ntp' in tc.api('info/modules'):
            tc.restore_before_teardown('ntp/config')
            tc.api('ntp/config/enable', False)

        tc.api('rtc/time_update', {
            "year": 2026,
            "month": 11,
            "day": 29,
            "hour": 23,
            "minute": 0,
            "second": 0,
            "weekday": 255 # This forces rtc/time_update to accept this time
        })

        emulated_charger.charger_state = 1
        # Wait for charge manager to see plugged in vehicle
        tc.wait_for(lambda: tc.assert_gt(0, tc.api("charge_manager/state/chargers/0/s")))
        tc.api("charge_manager/authorize_charger", {"charger_idx": 0, "user_id": user_id})
        tc.wait_for(lambda: tc.assert_eq(2, emulated_charger.charger_state), timeout=300)


        tc.api('ntp/config/enable', True)
        _boot_with_monthly_upload(tc, file_type=FileType.CSV)
        tc.wait_for_clock_synced(timeout=15)
        _wait_for_management_connection(tc, timeout=15)

        first = _wait_for_monthly_run(tc, 0, timeout=20)
        # The first run may predate the first sample. Time two observed runs instead.
        second = _wait_for_monthly_run(tc, first)
        observed_at = time.monotonic()
        tc.assert_eq(second + 1, _wait_for_monthly_run(tc, second))
        tc.assert_epsilon(10, 1.5, time.monotonic() - observed_at)

        # Assert that no log was uploaded
        tc.assert_true(_relay.events.empty())

        emulated_charger.charger_state = 0
        tc.wait_for(lambda: tc.assert_eq(0, tc.api("charge_manager/state/chargers/0/s")))
        _expect_monthly_upload(tc, file_type=FileType.CSV, timeout=12)
        _receive_file(tc)
        _finish_monthly_upload(tc)


def test_no_fast_polling_for_monthly_upload_when_already_sent_for_this_month(tc: TestContext):
    tc.set_test_timeout(180)
    with _tracked_test_charge(tc):
        _boot_with_monthly_upload(tc, file_type=FileType.CSV, last_upload_timestamp_min=int(time.time() // 60))
        tc.wait_for_clock_synced(timeout=15)
        _wait_for_monthly_run(tc, 0, timeout=20)
        time.sleep(12)
        tc.assert_eq(1, _monthly_upload_runs(tc))
        _assert_no_upload_while_charging(tc)


if __name__ == "__main__":
    run_testsuite(locals())
