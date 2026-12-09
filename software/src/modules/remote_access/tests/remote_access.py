#!/usr/bin/env -S uv run --group tests --script

# Tests for the remote access reconnection mechanism.
#
# These tests verify the reconnection state machine, including:
# - Connection state reporting via the API
# - Behavior on authentication failure (401)
# - Retry behavior after server errors
# - State reset when disabling the module
# - Timeout-based reconnection
# - Full registration with a functioning management connection
# - Server-side reachability after removing one of multiple users
# - User-level WireGuard tunnels driven by Connect/Disconnect management
#   commands (state updates, full handshake, disconnect cleanup, command
#   sequence-number handling, and disable-while-open)
# - Server-prompted user removal (PacketType::RemoveUser) closes active
#   tunnels and drops the matching local user
# - Service-token (support account) registration and removal
#
# A local HTTPS server is started to simulate the relay server for most
# tests. For full registration tests, a WireGuard peer runs inside a Docker
# container to simulate the relay's WireGuard endpoint. This requires
# Docker to be installed and the host kernel to support WireGuard
# (Linux 5.6+ or wireguard-dkms).
# Tests require an empty user list and leave remote-access keys empty.
#
# Service-token tests point the device at the production relay
# (my.warp-charger.com) instead of the local mock server. They require
# signed firmware (signature_sodium_public_key_length != 0) and a relay
# that is willing to issue service tokens for the test device.
# Public-key upload tests use debug-fs and the local mock relay instead.

import base64
from contextlib import ExitStack, contextmanager
import ctypes
import ipaddress
import json
import os
from pathlib import Path
import select
import shutil
import struct
import subprocess
import tempfile
import time
import threading
import uuid as uuid_mod
from urllib.error import HTTPError

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from tinkerforge.ip_connection import base58encode
import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext
from software.test_runner.remote_access_snapshot import RemoteAccessSnapshot
from software.src.modules.remote_access.tests._wireguard_relay import MANAGEMENT_PORT, USER_PORT_BASE
from software.util import load_libsodium


# Connection state values (from remote_access.cpp)
STATE_DISCONNECTED = 1
STATE_CONNECTED = 2

# Number of connection slots (MAX_USER_CONNECTIONS + 1 management slot)
NUM_CONNECTION_SLOTS = 6

# Replaced at suite setup with a free certificate ID.
TEST_CERT_ID = 2
TEST_CERT_NAME = "remote_access_test_cert"

# WireGuard management tunnel parameters (must match remote_access.cpp)
WG_MANAGEMENT_PORT = 51820
WG_MTU = 1280

_snapshot: RemoteAccessSnapshot | None = None
_server = None
_wg_peer: "WireGuardTestPeer | None" = None
_request_log: list[dict] = []
_request_log_lock = threading.Lock()

# NaCl X25519 keypair used as the seal-receiver for the last
# _do_full_registration() call. We hold on to the private key so the
# user-tunnel helper can unseal the per-user WireGuard private keys and PSKs
# that the device ships (sealed) in the registration request body.
_last_registration_nacl_priv: X25519PrivateKey | None = None
_last_registration_nacl_pub_b64: str | None = None


def _log_request(method: str, path: str, body: bytes) -> None:
    with _request_log_lock:
        _request_log.append({
            "method": method,
            "path": path,
            "body": body.decode("utf-8", errors="replace"),
            "time": time.monotonic(),
        })


def _get_request_log() -> list[dict]:
    with _request_log_lock:
        return list(_request_log)


def _clear_request_log() -> None:
    with _request_log_lock:
        _request_log.clear()


# ---------------------------------------------------------------------------
# WireGuard key helpers
# ---------------------------------------------------------------------------


def _generate_wg_keypair() -> tuple[str, str]:
    """Generate a WireGuard (X25519) key pair.

    Returns (private_key_b64, public_key_b64) each 44 chars base64.
    """
    priv = X25519PrivateKey.generate()
    priv_bytes = priv.private_bytes_raw()
    pub_bytes = priv.public_key().public_bytes_raw()
    return (
        base64.b64encode(priv_bytes).decode(),
        base64.b64encode(pub_bytes).decode(),
    )


def _generate_wg_psk() -> str:
    """Generate a random 32-byte pre-shared key, base64-encoded (44 chars)."""
    return base64.b64encode(os.urandom(32)).decode()


def _password_key(password: str, salt: bytes, length: int) -> bytes:
    """Match the web client's Argon2id parameters for login and secret keys."""
    return Argon2id(salt=salt, length=length, iterations=2,
                    lanes=1, memory_cost=19 * 1024).derive(password.encode())


def _encrypt_user_secret(secret: bytes, key: bytes, nonce: bytes) -> bytes:
    """Create the libsodium secretbox value returned by /api/user/get_secret."""
    sodium = load_libsodium()
    sodium.crypto_secretbox_easy.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                             ctypes.c_ulonglong, ctypes.c_void_p,
                                             ctypes.c_void_p]
    sodium.crypto_secretbox_easy.restype = ctypes.c_int
    encrypted = ctypes.create_string_buffer(len(secret) + 16)
    if sodium.crypto_secretbox_easy(encrypted, secret, len(secret), nonce, key) != 0:
        raise RuntimeError("Could not encrypt the mock user's secret")
    return encrypted.raw


# ---------------------------------------------------------------------------
# WireGuard test peer (Docker container simulating the relay's WireGuard endpoint)
# ---------------------------------------------------------------------------

# Docker image used for the WireGuard container.
# Alpine-based, lightweight, only needs wireguard-tools and iproute2.
WG_DOCKER_IMAGE = "alpine:latest"
WG_CONTAINER_NAME = "wg-ra-test"

# Written into the container so both this suite and the charge-log relay can
# discover the device without installing the test runner's Python dependencies.
WG_DISCOVERY_SCRIPT = r"""
import ipaddress
import os
import socket
import struct
import sys
import time


def discover(local, identifier, interface="wg0"):
    index = socket.if_nametoindex(interface)
    nonce = os.urandom(16)
    outstanding = set()
    with socket.socket(socket.AF_INET6, socket.SOCK_RAW, socket.IPPROTO_ICMPV6) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.encode() + b"\0")
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_IF, index)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 1)
        sock.bind((local, 0, 0, index))
        for sequence in range(20):
            # Linux computes the ICMPv6 checksum, including its pseudo-header.
            request = struct.pack("!BBHHH", 128, 0, 0, identifier, sequence) + nonce
            sock.sendto(request, ("ff02::1", 0, 0, index))
            outstanding.add(sequence)
            deadline = time.monotonic() + 0.5
            while (remaining := deadline - time.monotonic()) > 0:
                sock.settimeout(remaining)
                try:
                    reply, source = sock.recvfrom(4096)
                except socket.timeout:
                    break
                if len(reply) != len(request):
                    continue
                kind, code, _, ident, seq = struct.unpack("!BBHHH", reply[:8])
                if (kind, code, ident) != (129, 0, identifier) or seq not in outstanding or reply[8:] != nonce:
                    continue
                address = ipaddress.IPv6Address(source[0])
                if not address.is_link_local or str(address) == local or source[3] != index:
                    continue
                pseudo_header = (address.packed + ipaddress.IPv6Address(local).packed
                                 + struct.pack("!I3xB", len(reply), socket.IPPROTO_ICMPV6))
                checksum = sum(struct.unpack("!32H", pseudo_header + reply))
                while checksum >> 16:
                    checksum = (checksum & 0xffff) + (checksum >> 16)
                if checksum == 0xffff:
                    return str(address)
    raise AssertionError(f"No valid ICMPv6 discovery reply for identifier {identifier:#x} on {interface} within 10 seconds")


if __name__ == "__main__":
    print(discover(sys.argv[1], int(sys.argv[2], 0),
                   sys.argv[3] if len(sys.argv) > 3 else "wg0"))
"""


def _docker_available() -> bool:
    """Check if docker CLI is available and the daemon is running."""
    try:
        result = subprocess.run(
            ["docker", "info"],
            capture_output=True, text=True, timeout=10,
        )
        return result.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


# ---------------------------------------------------------------------------
# libsodium bindings (ctypes) for unsealing the user-tunnel WireGuard keys
# ---------------------------------------------------------------------------
#
# The device seals the relay-side WireGuard private key and shared PSK with
# the public key the test sends in the registration body (see
# crypto_box_seal in remote_access.cpp). We unseal them here so the test
# WireGuard container can act as the peer. crypto_box_seal_open is not
# exposed by the Python `cryptography` package, so we load the system
# libsodium via ctypes.

_sodium_lib: ctypes.CDLL | None = None


def _load_sodium() -> ctypes.CDLL:
    """Load system libsodium via ctypes (cached)."""
    global _sodium_lib
    if _sodium_lib is None:
        lib = load_libsodium()
        lib.crypto_box_seal_open.restype = ctypes.c_int
        lib.crypto_box_seal_open.argtypes = [
            ctypes.c_char_p,  # m (output, plaintext)
            ctypes.c_char_p,  # c (input, ciphertext)
            ctypes.c_ulonglong,  # clen
            ctypes.c_char_p,  # pk (32 bytes)
            ctypes.c_char_p,  # sk (32 bytes)
        ]

        _sodium_lib = lib
    return _sodium_lib


def _sealed_box_open(ciphertext: bytes, pk: bytes, sk: bytes) -> bytes:
    """Open a crypto_box_seal ciphertext.

    Args:
        ciphertext: Sealed box (ephemeral pubkey || XSalsa20-Poly1305 ciphertext).
        pk: Receiver's X25519 public key (32 bytes).
        sk: Receiver's X25519 private key (32 bytes).

    Returns:
        Plaintext bytes.

    Raises:
        RuntimeError: If the box fails to open (e.g. wrong key or truncated input).
    """
    sodium = _load_sodium()
    out = ctypes.create_string_buffer(len(ciphertext))
    ret = sodium.crypto_box_seal_open(out, ciphertext, len(ciphertext), pk, sk)
    if ret != 0:
        raise RuntimeError(
            "crypto_box_seal_open failed (wrong key or malformed ciphertext)"
        )
    return out.raw[: len(ciphertext) - 48]


class WireGuardTestPeer:
    """Runs a WireGuard peer inside a Docker container to simulate the relay.

    Requires:
    - Docker daemon running and accessible (no sudo needed for docker)
    - Host kernel with WireGuard support (Linux 5.6+ or wireguard-dkms)
    - Port 51820/UDP available on the host

    The container listens on port 51820/UDP with a random IPv6 link-local
    address. Each device tunnel's address is learned with multicast ICMPv6 echo.
    """

    def __init__(self) -> None:
        self.relay_private: str = ""
        self.relay_public: str = ""
        self.device_private: str = ""
        self.device_public: str = ""
        self.psk: str = ""
        self.relay_ip = str(ipaddress.IPv6Address(b"\xfe\x80" + b"\0" * 6 + os.urandom(8)))
        self.device_ip: str | None = None
        self.user_peers: dict[int, str] = {}
        self.user_addresses: dict[int, str] = {}
        self._container_running: bool = False
        self._tmpdir: str | None = None
        self._relay_process: subprocess.Popen[str] | None = None
        self._user_interfaces: dict[str, str] = {}
        self._connection_interfaces: dict[int, str] = {}

    def generate_keys(self) -> None:
        """Generate all WireGuard keys for the management tunnel."""
        self.relay_private, self.relay_public = _generate_wg_keypair()
        self.device_private, self.device_public = _generate_wg_keypair()
        self.psk = _generate_wg_psk()

    def start(self) -> None:
        """Start a Docker container running a WireGuard peer.

        Raises RuntimeError if Docker is unavailable or setup fails.
        """
        if not _docker_available():
            raise RuntimeError(
                "Docker is not available. Ensure the Docker daemon is running "
                "and the current user has permission to use it."
            )

        # Remove any leftover container from a previous failed run
        subprocess.run(
            ["docker", "rm", "-f", WG_CONTAINER_NAME],
            capture_output=True, text=True,
        )

        self._tmpdir = tempfile.mkdtemp(prefix="wg_test_")

        # Write the WireGuard config file (wg-quick format)
        conf_content = (
            f"[Interface]\n"
            f"Address = {self.relay_ip}/128\n"
            f"MTU = {WG_MTU}\n"
            f"Table = off\n"
            f"ListenPort = {WG_MANAGEMENT_PORT}\n"
            f"PrivateKey = {self.relay_private}\n"
            f"\n"
            f"[Peer]\n"
            f"PublicKey = {self.device_public}\n"
            f"PresharedKey = {self.psk}\n"
            f"AllowedIPs = ::/0\n"
        )
        conf_path = os.path.join(self._tmpdir, "wg0.conf")
        with open(conf_path, "w") as f:
            f.write(conf_content)
        discovery_path = Path(self._tmpdir) / "discovery.py"
        discovery_path.write_text(WG_DISCOVERY_SCRIPT)

        try:
            # Start the container:
            # - NET_ADMIN capability to create WireGuard interface
            # - Map port 51820/UDP from host to container
            # - Mount the config directory
            # - Install wireguard-tools, bring up wg0, then sleep
            _ = subprocess.run(
                [
                    "docker", "run", "-d",
                    "--name", WG_CONTAINER_NAME,
                    "--cap-add=NET_ADMIN",
                    "--sysctl", "net.ipv6.conf.all.disable_ipv6=0",
                    "--sysctl", "net.ipv6.conf.default.disable_ipv6=0",
                    "-p", f"{WG_MANAGEMENT_PORT}:{WG_MANAGEMENT_PORT}/udp",
                    "-v", f"{self._tmpdir}:/etc/wireguard:ro",
                    "-v", f"{discovery_path}:/discovery.py:ro",
                    WG_DOCKER_IMAGE,
                    "sh", "-c",
                    "apk add --no-cache wireguard-tools iproute2 python3 "
                    "&& wg-quick up wg0 "
                    "&& ip link set wg0 multicast on "
                    "&& ip -6 route add ff02::1/128 dev wg0 "
                    "&& sleep infinity",
                ],
                check=True, capture_output=True, text=True,
            )
            self._container_running = True

            # Wait for WireGuard interface to come up inside the container
            self._wait_for_ready()

        except subprocess.CalledProcessError as exc:
            self.stop()
            raise RuntimeError(
                f"Failed to start WireGuard Docker container: {exc.stderr.strip()}"
            ) from exc
        except FileNotFoundError as exc:
            self.stop()
            raise RuntimeError(
                "Docker CLI not found. Install Docker to run WireGuard tests."
            ) from exc
        except RuntimeError:
            self.stop()
            raise

    def _wait_for_ready(self, timeout: float = 30.0) -> None:
        """Wait until the WireGuard interface is up inside the container."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                result = subprocess.run(
                    ["docker", "exec", WG_CONTAINER_NAME, "ip", "-6", "route", "show", "ff02::1/128"],
                    capture_output=True, text=True, timeout=5,
                )
                if result.returncode == 0 and "wg0" in result.stdout:
                    return
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                pass
            time.sleep(1)

        raise RuntimeError(
            f"WireGuard interface did not come up in container within {timeout}s"
        )

    def stop(self) -> None:
        """Stop and remove the Docker container, clean up temp files."""
        if self._container_running:
            try:
                subprocess.run(
                    ["docker", "rm", "-f", WG_CONTAINER_NAME],
                    capture_output=True, text=True, timeout=15,
                )
            except (FileNotFoundError, subprocess.TimeoutExpired):
                pass
            self._container_running = False

        if self._relay_process is not None:
            self._relay_process.communicate(timeout=5)
            self._relay_process = None

        if self._tmpdir:
            shutil.rmtree(self._tmpdir, ignore_errors=True)
            self._tmpdir = None

    def is_peer_connected(self) -> bool:
        """Check if the device peer has completed a WireGuard handshake."""
        if not self._container_running:
            return False
        try:
            result = subprocess.run(
                ["docker", "exec", WG_CONTAINER_NAME,
                 "wg", "show", "wg0", "latest-handshakes"],
                capture_output=True, text=True, timeout=5,
            )
            if result.returncode != 0:
                return False
            # Output format: "<public_key>\t<unix_timestamp>\n"
            for line in result.stdout.strip().splitlines():
                parts = line.split("\t")
                if len(parts) == 2 and parts[0] == self.device_public:
                    timestamp = int(parts[1])
                    return timestamp > 0
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired,
                FileNotFoundError, ValueError):
            pass
        return False

    def send_management_command(self, seq_num: int, command_id: int,
                                connection_no: int, connection_uuid: bytes) -> None:
        """Send a management command packet to the device through the WireGuard tunnel.

        The packet uses the address pair learned by management discovery.

        Packet layout is the same as the device's management protocol (see remote_access_packets.h):
        """
        assert len(connection_uuid) == 16, "connection_uuid must be exactly 16 bytes"
        if self.device_ip is None:
            self.discover_management()
        header = struct.pack('<HHHBB', 0x1234, 24, seq_num, 0, 0)
        command = struct.pack('<ii16s', command_id, connection_no, connection_uuid)
        packet_hex = (header + command).hex()

        script = (
            "import socket; "
            "s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM); "
            "index = socket.if_nametoindex('wg0'); "
            f"s.bind(('{self.relay_ip}', 0, 0, index)); "
            f"s.sendto(bytes.fromhex('{packet_hex}'), ('{self.device_ip}', 12345, 0, index)); "
            "s.close()"
        )
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME, "python3", "-c", script],
            check=True, capture_output=True, text=True,
        )

    def send_remove_user_prompt(self, user_uuid: uuid_mod.UUID) -> None:
        """Send a server-prompted user-removal packet to the device.

        The relay-side layout (``backend/src/udp_server/packet.rs``) stores the
        UUID as a ``u128`` inside a ``#[repr(C, packed)]`` struct without any
        explicit endianness conversion, so the bytes that end up on the wire are
        the native little-endian representation of ``Uuid::as_u128()`` -- i.e.
        the canonical UUID byte order with the sequence reversed. The device
        reverses them back when matching against its stored UUIDs.
        """
        raw_bytes = user_uuid.bytes
        # u128 is little-endian on the wire (see docstring).
        wire_uuid = raw_bytes[::-1]
        # The relay always sends packets padded to the size of the biggest fixed
        # packet type (32 bytes total) so that any type can be received through
        # the same-sized socket buffer. The header reports the payload length
        # (24 here: 16 bytes UUID + 8 bytes trailing padding) and the trailing
        # padding is ignored by the device, which only reads the UUID.
        padding = b'\x00' * 8
        header = struct.pack('<HHHBB', 0x1234, 24, 0, 1, 5)
        packet_hex = (header + wire_uuid + padding).hex()

        if self.device_ip is None:
            self.discover_management()
        script = (
            "import socket; "
            "s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM); "
            "index = socket.if_nametoindex('wg0'); "
            f"s.bind(('{self.relay_ip}', 0, 0, index)); "
            f"s.sendto(bytes.fromhex('{packet_hex}'), ('{self.device_ip}', 12345, 0, index)); "
            "s.close()"
        )
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME, "python3", "-c", script],
            check=True, capture_output=True, text=True,
        )

    def set_management_peer(self, charger_public: str, psk: str) -> None:
        """Replace the container's management-tunnel peer with the real device keys.

        ``WireGuardTestPeer.generate_keys`` allocates a placeholder charger keypair
        that the container is initially configured with. The device, however,
        generates its own WireGuard keys on-board during /remote_access/register
        (see ``generate_wg_key`` in remote_access.cpp) and uses those for the
        actual handshake. This method swaps the placeholder peer out for one
        configured with the device-generated public key and PSK so the
        handshake can succeed.

        ``wg(8)`` requires the preshared key to be passed as a file path
        (the ``preshared-key`` flag), not as an inline argument, so we write
        the PSK to a temp file inside the container and reference it.
        """
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME,
             "sh", "-c", f"printf '%s' '{psk}' > /tmp/wg_mgmt_psk"],
            check=True, capture_output=True, text=True,
        )
        # Remove the placeholder peer that was added during start().
        # Capture the placeholder public key first; self.device_public is
        # overwritten with the real device key below.
        placeholder_peer = self.device_public
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME,
             "wg", "set", "wg0", "peer", placeholder_peer, "remove"],
            check=True, capture_output=True, text=True,
        )
        # Add the real device peer with its on-board generated public key + PSK.
        subprocess.run(
            [
                "docker", "exec", WG_CONTAINER_NAME,
                "wg", "set", "wg0",
                "peer", charger_public,
                "preshared-key", "/tmp/wg_mgmt_psk",
                "allowed-ips", "::/0",
            ],
            check=True, capture_output=True, text=True,
        )
        # Keep self.device_public in sync with what the container is now
        # actually configured for so is_peer_connected() (and any future
        # caller that asks "who is the active peer?") sees the real key.
        self.device_public = charger_public
        self.device_ip = None

    def start_user_relay(self) -> None:
        """Give each user tunnel its own relay key while keeping management up."""
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME,
             "wg", "set", "wg0", "listen-port", str(MANAGEMENT_PORT)],
            check=True, capture_output=True, text=True, timeout=5,
        )
        script = Path(__file__).with_name("_wireguard_relay.py").read_text()
        self._relay_process = subprocess.Popen(
            ["docker", "exec", WG_CONTAINER_NAME, "python3", "-u", "-c", script],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        stdout = self._relay_process.stdout
        assert stdout is not None
        if not select.select([stdout], [], [], 5)[0] or stdout.readline().strip() != "ready":
            raise RuntimeError("WireGuard UDP relay did not start")

    def add_user_tunnel(self, charger_public: str, relay_private: str,
                        psk: str, conn_no: int) -> None:
        """Configure the relay with the keys generated by the device for a user."""
        interface = f"wg-user{conn_no}"
        config = (
            f"[Interface]\nPrivateKey = {relay_private}\n"
            f"ListenPort = {USER_PORT_BASE + conn_no}\n\n"
            f"[Peer]\nPublicKey = {charger_public}\nPresharedKey = {psk}\n"
            f"AllowedIPs = ::/0\n"
        )
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME,
             "ip", "link", "add", interface, "type", "wireguard"],
            check=True, capture_output=True, text=True, timeout=5,
        )
        subprocess.run(
            ["docker", "exec", "-i", WG_CONTAINER_NAME,
             "wg", "setconf", interface, "/dev/stdin"],
            input=config, check=True, capture_output=True, text=True, timeout=5,
        )
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME,
             "ip", "-6", "addr", "add", f"{self.relay_ip}/128", "dev", interface,
             "nodad"],
            check=True, capture_output=True, text=True, timeout=5,
        )
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME,
             "ip", "link", "set", interface, "mtu", str(WG_MTU), "multicast", "on", "up"],
            check=True, capture_output=True, text=True, timeout=5,
        )
        self._user_interfaces[charger_public] = interface
        self._connection_interfaces[conn_no] = interface
        self.user_peers[conn_no] = charger_public
        self.user_addresses.pop(conn_no, None)

    def add_user_peer(self, charger_public: str, psk: str, conn_no: int) -> None:
        """Add a user-tunnel WireGuard peer to the container's wg0 interface.

        Handshakes do not need allowed-ips. Discovery temporarily gives this
        peer ::/0, then pins its learned address to keep other peers reachable.

        Note: wg(8) requires the preshared key to be passed as a file path
        (the `preshared-key` flag), not as an inline argument, so we write the
        PSK to a temp file in the container and reference it.
        """
        self.user_peers[conn_no] = charger_public
        self.user_addresses.pop(conn_no, None)
        # Write the PSK to a temp file inside the container so `wg` can read
        # it via `preshared-key <path>`. Using a fixed name keeps cleanup simple.
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME,
             "sh", "-c", f"printf '%s' '{psk}' > /tmp/wg_user_psk"],
            check=True, capture_output=True, text=True,
        )
        subprocess.run(
            [
                "docker", "exec", WG_CONTAINER_NAME,
                "wg", "set", "wg0",
                "peer", charger_public,
                "preshared-key", "/tmp/wg_user_psk",
            ],
            check=True, capture_output=True, text=True,
        )

    def swap_wg0_private_key(self, relay_private: str) -> None:
        """Replace wg0's static private key at runtime via `wg set`.

        The container is initially brought up with the management tunnel's
        relay-side private key (``relay_private = wg.relay_private``).  Each
        user tunnel has its own device-generated relay-side key pair, so to
        complete a user-tunnel handshake the container must use that
        user-specific private key instead.  Calling this method invalidates
        any existing management-tunnel session (the device sees a peer
        handshake response with a different static public key) and is
        intended to be used right before driving a user-tunnel Connect.
        """
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME,
             "sh", "-c", f"printf '%s' '{relay_private}' > /tmp/wg0_priv"],
            check=True, capture_output=True, text=True,
        )
        subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME,
             "wg", "set", "wg0", "private-key", "/tmp/wg0_priv"],
            check=True, capture_output=True, text=True,
        )

    def is_user_peer_connected(self, charger_public: str) -> bool:
        """Return True if the given user peer has completed a WireGuard handshake."""
        if not self._container_running:
            return False
        try:
            result = subprocess.run(
                ["docker", "exec", WG_CONTAINER_NAME,
                 "wg", "show", self._user_interfaces.get(charger_public, "wg0"),
                 "latest-handshakes"],
                capture_output=True, text=True, timeout=5,
            )
            if result.returncode != 0:
                return False
            for line in result.stdout.strip().splitlines():
                parts = line.split("\t")
                if len(parts) == 2 and parts[0] == charger_public:
                    return int(parts[1]) > 0
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired,
                FileNotFoundError, ValueError):
            pass
        return False

    def get_user_tunnel_config(self, conn_no: int) -> dict:
        """Read device configuration from the relay through a user tunnel."""
        if conn_no not in self.user_addresses:
            self.user_addresses[conn_no] = self._discover_peer(self.user_peers[conn_no], 0x5757)
        address = self.user_addresses[conn_no]
        interface = self._user_interfaces.get(self.user_peers[conn_no], "wg0")
        script = (
            "import urllib.request; "
            "opener = urllib.request.build_opener(urllib.request.ProxyHandler({})); "
            f"response = opener.open('http://[{address}%{interface}]/remote_access/config', timeout=3); "
            "print(response.read().decode())"
        )
        result = subprocess.run(
            ["docker", "exec", WG_CONTAINER_NAME, "python3", "-c", script],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            raise AssertionError(f"Device unreachable through user tunnel: {result.stderr.strip()}")
        return json.loads(result.stdout)

    def discover_management(self) -> None:
        """Repeat discovery after reconnects, which choose a fresh device address."""
        self.device_ip = self._discover_peer(self.device_public, 0x4d47)

    def _discover_peer(self, public_key: str, identifier: int) -> str:
        interface = self._user_interfaces.get(public_key, "wg0")

        def execute(*args: str, timeout: float = 5) -> str:
            result = subprocess.run(
                ["docker", "exec", WG_CONTAINER_NAME, *args],
                capture_output=True, text=True, timeout=timeout,
            )
            if result.returncode != 0:
                raise AssertionError(f"WireGuard peer command failed: {result.stderr.strip()}")
            return result.stdout.strip()

        # Only the peer being discovered needs the wildcard. Once learned, its
        # /128 remains valid while another peer takes over the discovery route.
        execute("wg", "set", interface, "peer", public_key, "allowed-ips", "::/0")
        execute("ip", "-6", "route", "replace", "ff02::1/128", "dev", interface, "src", self.relay_ip)
        address = execute("python3", "/discovery.py", self.relay_ip, hex(identifier), interface, timeout=15)
        address = ipaddress.IPv6Address(address)
        if not address.is_link_local:
            raise AssertionError(f"Discovery returned a non-link-local address: {address}")
        address = str(address)
        execute("wg", "set", interface, "peer", public_key, "allowed-ips", f"{address}/128")
        execute("ip", "-6", "route", "replace", f"{address}/128", "dev", interface, "src", self.relay_ip)
        return address


# ---------------------------------------------------------------------------
# Full registration helper
# ---------------------------------------------------------------------------


def _do_full_registration(tc: TestContext, *, user_tunnels: bool = False) -> WireGuardTestPeer:
    """Perform a full registration flow including WireGuard management connection.

    With user_tunnels=True, multiplex separate user peers on the relay's UDP port.

    This simulates what the web frontend does during initial charger registration:
    1. Generate the relay-side WireGuard keys (the device generates its own
       on-board keys, so the test only needs keys for the relay side).
    2. Set up a WireGuard interface on the test machine (acting as relay)
    3. Configure the mock HTTPS server to handle relay registration + management
    4. Call the device's /remote_access/register endpoint
    5. Wait for the management connection to become STATE_CONNECTED

    The NaCl X25519 keypair used to seal charger name/note (and the relay-side
    WireGuard private key + PSK for every user-tunnel slot) is also persisted
    in a module-level variable so _do_full_registration_with_user_tunnel can
    unseal the user-tunnel keys afterwards.

    Returns the WireGuardTestPeer instance (caller must call .stop() to clean up).

    Raises:
        RuntimeError: If WireGuard setup fails.
        AssertionError: If registration or connection fails within timeout.
    """
    global _wg_peer, _last_registration_nacl_priv, _last_registration_nacl_pub_b64

    # 1. Generate WireGuard keys (relay side only; the device generates its own
    #    private/public/PSK on-board during the /remote_access/register call).
    wg = WireGuardTestPeer()
    wg.generate_keys()

    # Generate a NaCl X25519 key pair for encrypting charger name/note and for
    # sealing the per-user-tunnel WireGuard private keys + PSKs. We keep it
    # around so _extract_user_tunnel_keys can unseal them.
    nacl_priv = X25519PrivateKey.generate()
    nacl_pub_b64 = base64.b64encode(nacl_priv.public_key().public_bytes_raw()).decode()
    _last_registration_nacl_priv = nacl_priv
    _last_registration_nacl_pub_b64 = nacl_pub_b64

    # 2. Set up the WireGuard interface
    wg.start()
    _wg_peer = wg
    if user_tunnels:
        wg.start_user_relay()

    # 3. Configure mock HTTPS server to handle registration and management
    charger_uuid = str(uuid_mod.uuid4())
    charger_password = base64.b64encode(os.urandom(16)).decode()

    # Track registration state
    registration_received = threading.Event()

    def relay_handler(method: str, path: str, body: bytes) -> tuple[int, str]:
        _log_request(method, path, body)

        # Registration endpoint (called during /remote_access/register)
        if "/api/charger/add" in path or "/api/add_with_token" in path:
            registration_received.set()
            return (200, json.dumps({
                "charger_uuid": charger_uuid,
                "charger_password": charger_password,
                "management_pub": wg.relay_public,
                "user_id": str(uuid_mod.uuid4()),
            }))

        # Management endpoint (periodic check-in after registration)
        if "/api/management" in path:
            return (200, json.dumps({
                "configured_users": [1],
                "configured_users_emails": ["test@example.com"],
                "configured_users_uuids": [str(uuid_mod.uuid4())],
            }))

        # Fallback
        return (404, '{"error": "not found"}')

    _server.set_response_fn(relay_handler)

    # 4. Call the device's /remote_access/register endpoint. WireGuard keys are
    #    no longer supplied by the client: the device generates them itself
    #    and ships the (sealed) relay-side private keys plus the device-side
    #    public keys in the registration request to the relay.
    registration_body = {
        "config": _make_config_update(tc),
        "note": "",
        "public_key": nacl_pub_b64,
        "user_uuid": "null",
        "auth_token": "null",
    }

    tc.api("remote_access/register", registration_body, timeout=10)

    # 5. Wait for the relay to receive the registration request
    if not registration_received.wait(timeout=15):
        raise AssertionError("Device did not send registration request to mock relay")

    # 6. Swap the container's management peer for the device-generated keys.
    # The device generates its own WireGuard keypair on-board during
    # /remote_access/register (see generate_wg_key in remote_access.cpp) and
    # sends charger.charger_pub + charger.psk in plain text inside the
    # /api/charger/add body. Without this step the container is still
    # configured with the test's placeholder keys and the WireGuard handshake
    # never completes.
    for entry in _get_request_log():
        if "/api/charger/add" in entry["path"] or "/api/add_with_token" in entry["path"]:
            try:
                body = json.loads(entry["body"])
                charger_pub = body["charger"]["charger_pub"]
                psk = body["charger"]["psk"]
            except (json.JSONDecodeError, KeyError, TypeError) as exc:
                raise AssertionError(
                    f"Could not extract management tunnel keys from registration body: {exc}"
                ) from exc
            tc.assert_true(ipaddress.IPv6Address(body["charger"]["wg_server_ip"]).is_link_local)
            for key in body["keys"]:
                tc.assert_true(ipaddress.IPv6Address(key["web_address"]).is_link_local)
            wg.set_management_peer(charger_pub, psk)
            break
    else:
        raise AssertionError("No /api/charger/add request found in request log")

    return wg


# ---------------------------------------------------------------------------
# User-tunnel registration helper
# ---------------------------------------------------------------------------


def _extract_user_tunnel_keys(
        tc: TestContext, *, conn_no: int) -> tuple[str, str, str]:
    """Recover the WireGuard keys needed to act as the relay for one user tunnel.

    The device generates one user-tunnel key set per ``connection_no`` slot
    during /remote_access/register, seals the relay-side WireGuard private
    key and the shared PSK with the registration ``public_key`` (X25519), and
    ships the sealed blobs as arrays of bytes inside the registration body.
    We unseal them here using libsodium's ``crypto_box_seal_open`` and the
    X25519 keypair that was last passed to ``/remote_access/register`` via
    ``_do_full_registration``.

    The device stores every WireGuard key as a 44-char base64 string (see
    ``generate_wg_key`` in remote_access.cpp) and seals the wire-format
    strings directly, so the unsealed relay-side WireGuard private key and
    PSK are already in wire format and can be passed to ``wg set`` as-is.

    Returns:
        (charger_public_b64, relay_private_b64, psk_b64) for the requested
        ``connection_no``. ``relay_private_b64`` is the relay-side WireGuard
        private key for this tunnel; the device expects the matching public
        key (``relay_keys[i].pub``) on every handshake response it gets back,
        so the test container must use this key as its ``wg0`` private key
        (replacing the management-tunnel one) before driving the user tunnel.

    Raises:
        AssertionError: If the expected user-tunnel entry is missing from the
            registration body.
        RuntimeError: If the sealed box cannot be opened.
    """
    if _last_registration_nacl_priv is None:
        raise AssertionError(
            "No registration has been performed yet; call "
            "_do_full_registration first"
        )

    pk_bytes = _last_registration_nacl_priv.public_key().public_bytes_raw()
    sk_bytes = _last_registration_nacl_priv.private_bytes_raw()

    for entry in _get_request_log():
        path = entry["path"]
        if "/api/charger/add" not in path and "/api/add_with_token" not in path:
            continue
        try:
            body = json.loads(entry["body"])
        except json.JSONDecodeError:
            continue

        for key in body.get("keys", []):
            if int(key.get("connection_no", -1)) != conn_no:
                continue

            sealed_web_private = bytes(int(b) for b in key["web_private"])
            sealed_psk = bytes(int(b) for b in key["psk"])

            web_private = _sealed_box_open(sealed_web_private, pk_bytes, sk_bytes)
            psk_bytes = _sealed_box_open(sealed_psk, pk_bytes, sk_bytes)

            return (
                key["charger_public"],
                web_private.decode("ascii"),
                psk_bytes.decode("ascii"),
            )

        raise AssertionError(
            f"No entry for connection_no={conn_no} in registration keys"
        )

    raise AssertionError(
        "No /api/charger/add or /api/add_with_token request found in request log"
    )


def _do_full_registration_with_user_tunnel(
        tc: TestContext) -> tuple["WireGuardTestPeer", str, str, str]:
    """Like _do_full_registration but also recovers the user-tunnel-0 keys.

    Runs the full registration flow (including the management-tunnel
    handshake) and then unseals the first user tunnel (``connection_no=0``)
    using the NaCl X25519 keypair the device sealed against.  Tests can then
    drive Connect/Disconnect management commands and observe the WireGuard
    handshake via the test peer.

    Returns:
        (wg, charger_public, relay_private, psk) for the user tunnel at
        ``connection_no=0``. ``relay_private`` is the (unsealed) relay-side
        WireGuard private key for this tunnel; ``test_user_full_wg_handshake``
        swaps it onto the container's wg0 so the user-tunnel handshake can
        complete.

    Raises:
        RuntimeError: WireGuard setup fails.
        AssertionError: Registration does not complete within timeout, or the
            expected user-tunnel-0 entry is missing.
    """
    wg = _do_full_registration(tc)
    charger_public, relay_private, psk = _extract_user_tunnel_keys(tc, conn_no=0)
    return wg, charger_public, relay_private, psk


def _wait_for_management_connected(tc: TestContext, *, timeout: float = 60.0) -> None:
    """Wait until the management connection slot (index 0) reports STATE_CONNECTED."""
    tc.wait_for(
        lambda: tc.assert_eq(STATE_CONNECTED, _get_connection_state(tc)[0]["state"]),
        timeout=timeout,
    )

    assert _wg_peer is not None
    _wg_peer.discover_management()


def _make_management_response_ok() -> str:
    """Return a minimal valid management response for the V2 API."""
    return json.dumps({
        "configured_users": [],
        "configured_users_emails": [],
        "configured_users_uuids": [],
    })


def _make_response_fn(status: int = 200, body: str | None = None):
    """Create a response function that logs requests and returns the given status/body."""
    if body is None:
        body = _make_management_response_ok()

    def handler(method: str, path: str, req_body: bytes) -> tuple[int, str]:
        _log_request(method, path, req_body)
        return (status, body)

    return handler


def _make_config_update(tc: TestContext, enable: bool = True, **overrides) -> dict:
    """Build a config update payload for the local mock relay."""
    cfg = {
        "enable": enable,
        "relay_host": tc.get_local_ip(),
        "relay_port": _server.port if _server else 443,
        "email": "test@example.com",
        "cert_id": TEST_CERT_ID,
        "mtu": WG_MTU,
    }
    cfg.update(overrides)
    return cfg


def _point_at_local_relay(tc: TestContext, *, enable: bool = False) -> None:
    """Configure the device to use the local HTTPS mock relay."""
    tc.api(
        "remote_access/config_update",
        _make_config_update(tc, enable=enable),
        timeout=3,
    )


def _get_connection_state(tc: TestContext) -> list[dict]:
    """Fetch the remote_access/state and return as list of dicts."""
    return tc.api("remote_access/state")


def _assert_all_disconnected(tc: TestContext) -> None:
    """Assert all connection slots report disconnected."""
    state = _get_connection_state(tc)
    for i, slot in enumerate(state):
        if slot["state"] != STATE_DISCONNECTED:
            raise AssertionError(
                f"Expected slot {i} state={STATE_DISCONNECTED} (disconnected), got {slot['state']}"
            )


def _wait_for_management_request(tc: TestContext, *, timeout: float = 45.0) -> None:
    """Wait until the device sends at least one request to our mock relay server."""
    tc.wait_for(
        lambda: tc.assert_true(any("/api/management" in r["path"] for r in _get_request_log())),
        timeout=timeout,
    )


# ---------------------------------------------------------------------------
# Service-token helpers
# ---------------------------------------------------------------------------

# Production relay used for service-token tests. The device must be configured
# to point at this host before running the tests, otherwise the device cannot
# fetch /api/auth/service_token and registration will fail.
PRODUCTION_RELAY_HOST = "my.warp-charger.com"
PRODUCTION_RELAY_PORT = 443

# cert_id = -1 selects the system default CA bundle, which trusts the public CA
# that signs my.warp-charger.com's certificate.
PRODUCTION_CERT_ID = -1

# Registration state values (from Registration State.uint8.enum, 0-indexed)
REG_STATE_NONE = 0
REG_STATE_IN_PROGRESS = 1
REG_STATE_SUCCESS = 2
REG_STATE_ERROR = 3


def _point_at_production_relay(tc: TestContext, *, enable: bool = False) -> None:
    """Reconfigure the device so it talks to the production relay (my.warp-charger.com).

    The device keeps whatever charger UUID/password/MTU it already had. The
    relay_host/relay_port/cert_id are overwritten so any subsequent relay
    traffic goes to the production relay over the system-trusted CA bundle.

    enable is False by default: most service-token tests trigger
    service_token_register themselves, which flips enable=true via the
    parse_service_token() path; starting enabled here would otherwise kick
    off the periodic management polling against the production relay.
    """
    tc.api(
        "remote_access/config_update",
        {
            "enable": enable,
            "relay_host": PRODUCTION_RELAY_HOST,
            "relay_port": PRODUCTION_RELAY_PORT,
            "cert_id": PRODUCTION_CERT_ID,
            "email": "test@example.com",
            "mtu": WG_MTU,
        },
        timeout=3,
    )


def _get_registration_state(tc: TestContext) -> dict:
    """Fetch the remote_access/registration_state."""
    return tc.api("remote_access/registration_state")


def _get_service_token_user_uuid(tc: TestContext) -> str:
    """Return the current service_token_user_uuid from the device config."""
    return tc.api("remote_access/config").get("service_token_user_uuid", "") or ""


def _get_service_token_timestamp_minutes(tc: TestContext) -> int:
    """Return the current service_token_timestamp_minutes from the device config.

    This is the wall-clock minute (epoch / 60) when the service-token
    registration was last refreshed. The device uses it together with the
    24 h deadline in setup() to schedule the automatic removal task on the
    next boot.
    """
    return tc.api("remote_access/config").get("service_token_timestamp_minutes", 0) or 0


def _service_token_feature_available(tc: TestContext) -> bool:
    """Return True if an embedded key is available for production service tokens.

    Signed firmware embeds a sodium public key and sets
    firmware_update/state.publisher (via signature_publisher). Unsigned debug
    builds also provide the endpoint, but require an uploaded key and therefore
    cannot exercise the production service-token tests below.

    We probe via firmware_update/state instead of calling
    /remote_access/service_token_register directly: that endpoint kicks off an
    HTTPS GET to my.warp-charger.com in fetch_service_token() and the device
    has only one AsyncHTTPSClient, so probing and then actually registering
    races and the second call hits "AsyncHTTPSClient busy".
    """
    try:
        state = tc.api("firmware_update/state")
    except Exception:
        # If we cannot reach firmware_update/state at all the device is in
        # such a bad state that no remote-access test could pass; skip.
        return False
    return bool(state.get("publisher"))


def _register_service_token(tc: TestContext, *, timeout: float = 30.0) -> None:
    """Trigger /remote_access/service_token_register and wait for success."""
    tc.http_request("PUT", "/remote_access/service_token_register", timeout=timeout)

    tc.wait_for(
        lambda: tc.assert_eq(REG_STATE_SUCCESS, _get_registration_state(tc)["state"]),
        timeout=timeout,
    )


def _wait_for_remote_access_idle(tc: TestContext, *, timeout: float = 15.0) -> None:
    """Wait until the firmware is ready to accept another remote_access HTTPS request.

    The module shares a single AsyncHTTPSClient between all requests
    (self-destruct, /api/auth/service_token, register, add_user, etc.). Tests
    that issue requests back-to-back have to make sure the previous request
    has fully released the client, otherwise the new request fails with
    ESP_ERR_NOT_SUPPORTED / "AsyncHTTPSClient busy".

    The registration state is set to InProgress at request start and only
    updated when the next-stage callback runs, so a non-InProgress value is a
    reliable signal that the shared client is idle.
    """
    tc.wait_for(
        lambda: tc.assert_ne(REG_STATE_IN_PROGRESS, _get_registration_state(tc).get("state")),
        timeout=timeout,
    )


def _reset_registration_state(tc: TestContext, *, timeout: float = 5.0) -> None:
    """Clear the registration_state enum back to None."""
    try:
        tc.api("remote_access/reset_registration_state", timeout=timeout)
    except (TimeoutError, OSError):
        pass


def _clear_service_token_registration(tc: TestContext) -> None:
    """Reset the device's remote_access state so a fresh service-token
    registration can run.

    The service-token flow in firmware (parse_service_token) takes a
    different relay path depending on whether users[] is empty:

    * empty users[]   -> register_with_relay() POSTs /api/add_with_token
                         using the auth_token from the signed service_token
                         (the device's own credentials are not used).
    * non-empty users -> allow_user_at_relay() PUTs /api/allow_user with
                         the device's uuid+password. The production relay
                         only accepts this when the device is registered with
                         it; if the device was previously registered against
                         the local mock relay (as happens when service-token
                         tests run after a full_registration test in the same
                         suite) the production relay returns HTTP 401.

    To get the device into the empty-users[] state, remove every user. The
    last removal fires /api/selfdestruct. Point the device at the local mock
    relay first so the self-destruct is observable via the test server's
    request log, and wait for the request to be received before continuing.
    """
    # Point the device at the local mock relay so the eventual
    # /api/selfdestruct is observable (and so any retry cannot reach the
    # production relay).
    _point_at_local_relay(tc, enable=False)
    # Give the firmware time to apply the new config and stop talking to the
    # previous relay.
    time.sleep(1)
    _wait_for_remote_access_idle(tc, timeout=20)

    config = tc.api("remote_access/config")
    users = list(config.get("users", []))
    if not users:
        _reset_registration_state(tc)
        return

    for user in users:
        user_id = user.get("id")
        if user_id is None or user_id == 255:
            continue
        _clear_request_log()
        try:
            tc.api("remote_access/remove_user", {"id": user_id}, timeout=10)
        except (TimeoutError, OSError):
            pass
        # Wait for the local mock to receive the relay-side request
        # (resolve_management for non-last removals, /api/selfdestruct for
        # the last one). The default response handler logs every request.
        try:
            tc.wait_for(
                lambda: tc.assert_true(bool(_get_request_log())),
                timeout=10,
            )
        except Exception:
            pass
        # Give the firmware time to receive and process the response, and
        # for the shared AsyncHTTPSClient to be released. The
        # /api/management and /api/selfdestruct requests do not transition
        # registration_state, so we cannot rely on the idle probe here.
        time.sleep(2)
        _wait_for_remote_access_idle(tc, timeout=20)

    # After the self-destruct, the firmware's apply_config() runs and may
    # reschedule the management loop. Give it time to settle.
    time.sleep(1)
    _wait_for_remote_access_idle(tc, timeout=20)
    _reset_registration_state(tc)


def suite_setup(tc: TestContext) -> None:
    global _snapshot, _server, TEST_CERT_ID

    _snapshot = RemoteAccessSnapshot.capture(tc)
    TEST_CERT_ID = _snapshot.cert_id

    # Create the HTTPS test server (generates self-signed cert and uploads it)
    _server = tc.create_test_https_server(TEST_CERT_ID, TEST_CERT_NAME)

    # Default: return a valid management response
    _server.set_response_fn(_make_response_fn(200))


def suite_teardown(tc: TestContext) -> None:
    global _server, _wg_peer, _snapshot

    if _server is None:
        return

    errors: list[Exception] = []

    def attempt(fn):
        try:
            fn()
        except Exception as exc:
            errors.append(exc)

    # Stop the tunnel before removing the test user and its keys.
    attempt(lambda: _point_at_local_relay(tc, enable=False))
    time.sleep(2)

    if _wg_peer:
        attempt(_wg_peer.stop)
        _wg_peer = None

    if _snapshot is not None:
        attempt(lambda: _snapshot.clear_registration(tc, _server))

    # Clean up the cert
    attempt(lambda: tc.api("certs/remove", {"id": TEST_CERT_ID}))

    if _server:
        attempt(_server.stop)
        _server = None

    if _snapshot is not None:
        attempt(lambda: _snapshot.restore(tc))
        _snapshot = None

    if errors:
        raise RuntimeError(f"Remote-access teardown had {len(errors)} cleanup error(s)") from errors[0]


def setup(tc: TestContext) -> None:
    """Reset state before each test."""
    _clear_request_log()

    # Ensure remote access is disabled before each test
    _point_at_local_relay(tc, enable=False)
    time.sleep(1)


def teardown(tc: TestContext) -> None:
    """Disable remote access after each test to leave clean state."""
    global _wg_peer

    try:
        _point_at_local_relay(tc, enable=False)
    except (TimeoutError, OSError):
        pass
    time.sleep(1)

    # Tear down per-test WireGuard interfaces
    if _wg_peer:
        _wg_peer.stop()
        _wg_peer = None


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_state_structure(tc: TestContext) -> None:
    """Verify the remote_access/state API returns correct structure."""
    state = _get_connection_state(tc)

    # Should have MAX_USER_CONNECTIONS + 1 = 6 slots
    tc.assert_eq(NUM_CONNECTION_SLOTS, len(state))

    # Each slot should have the expected fields
    for slot in state:
        tc.assert_("state" in slot)
        tc.assert_("user" in slot)
        tc.assert_("connection" in slot)
        tc.assert_("last_state_change" in slot)


def test_all_disconnected_when_disabled(tc: TestContext) -> None:
    """When remote access is disabled, all slots should be disconnected."""
    _assert_all_disconnected(tc)


def test_mtu_below_ipv6_minimum_persists(tc: TestContext) -> None:
    """Verify that the configuration accepts MTUs below 1280 and restores them after reboot."""
    tc.set_test_timeout(60)
    stored_mtu = 1279
    for mtu in (576, 1240, stored_mtu):
        tc.api("remote_access/config_update", _make_config_update(tc, enable=False, mtu=mtu), timeout=3)
        tc.assert_eq(mtu, tc.api("remote_access/config")["mtu"])

    tc.reboot()
    tc.assert_eq(stored_mtu, tc.api("remote_access/config")["mtu"])


def test_enable_triggers_management_request(tc: TestContext) -> None:
    """Enabling remote access should trigger a management request to the relay server."""
    tc.set_test_timeout(60)

    _server.set_response_fn(_make_response_fn(200))
    _clear_request_log()

    _point_at_local_relay(tc, enable=True)

    # The device should send a management request within ~30s (periodic interval + jitter)
    _wait_for_management_request(tc, timeout=45)

    log = _get_request_log()
    management_reqs = [r for r in log if "/api/management" in r["path"]]
    tc.assert_ge(1, len(management_reqs))

    # Verify it was a PUT request
    tc.assert_eq("PUT", management_reqs[0]["method"])

    # Verify the body contains expected fields
    body = json.loads(management_reqs[0]["body"])
    tc.assert_("data" in body)


def test_auth_failure_disables_module(tc: TestContext) -> None:
    """A 401 response from the relay should disable remote access."""
    tc.set_test_timeout(60)

    # Configure mock to return 401 (authentication failure)
    _server.set_response_fn(_make_response_fn(401, '{"error":"unauthorized"}'))
    _clear_request_log()

    _point_at_local_relay(tc, enable=True)

    # Wait for the management request to happen
    _wait_for_management_request(tc, timeout=45)

    # After auth failure, the module should disable itself
    tc.wait_for(
        lambda: tc.assert_false(tc.api("remote_access/config")["enable"]),
        timeout=10,
    )

    # All connections should remain disconnected
    _assert_all_disconnected(tc)


def test_password_login_error_messages(tc: TestContext) -> None:
    """Distinguish rejected credentials from other relay errors."""
    config = _make_config_update(tc, enable=False)
    wrong_credentials = "remote_access.content.wrong_credentials"

    def expect_error(endpoint: str, payload: dict, status: int, body: str, message: str) -> None:
        _server.set_response(body, status=status)
        tc.api("remote_access/reset_registration_state", {}, timeout=5)
        tc.api(f"remote_access/{endpoint}", payload, timeout=5)
        tc.wait_for(
            lambda: tc.assert_eq(
                {"state": REG_STATE_ERROR, "message": message},
                _get_registration_state(tc),
            ),
            timeout=10,
        )

    expect_error("get_login_salt", config, 400, '{"error":"unknown account"}', wrong_credentials)

    login = {"config": config, "login_key": base64.b64encode(bytes(24)).decode()}
    expect_error("login", login, 401, '{"error":"wrong credentials"}', wrong_credentials)
    expect_error("login", login, 401, "", wrong_credentials)
    expect_error("login", login, 500, '{"error":"server error"}', "remote_access.script.error.received_status_code\n500")


def test_server_error_retries(tc: TestContext) -> None:
    """After a server error (500), the module should retry on the next periodic tick."""
    tc.set_test_timeout(120)

    call_count = {"n": 0}
    call_count_lock = threading.Lock()

    def counting_handler(method: str, path: str, body: bytes) -> tuple[int, str]:
        _log_request(method, path, body)
        with call_count_lock:
            call_count["n"] += 1
            n = call_count["n"]

        if n <= 1:
            # First request: return server error
            return (500, '{"error":"internal server error"}')
        else:
            # Subsequent requests: return success
            return (200, _make_management_response_ok())

    _server.set_response_fn(counting_handler)
    _clear_request_log()

    _point_at_local_relay(tc, enable=True)

    # Wait for at least 2 management requests (first fails, second succeeds on retry)
    # The retry happens after ~30s, so total wait needs to be >60s
    tc.wait_for(
        lambda: tc.assert_ge(2, sum(1 for r in _get_request_log() if "/api/management" in r["path"])),
        timeout=90,
        poll_delay=2.0,
    )

    # Verify the module is still enabled (did not give up)
    cfg = tc.api("remote_access/config")
    tc.assert_true(cfg["enable"])


def test_disable_resets_state(tc: TestContext) -> None:
    """Disabling remote access should reset all connection states to disconnected."""
    tc.set_test_timeout(60)

    _server.set_response_fn(_make_response_fn(200))
    _clear_request_log()

    # Enable remote access
    _point_at_local_relay(tc, enable=True)

    # Wait for at least one management request
    _wait_for_management_request(tc, timeout=45)

    # Now disable
    _point_at_local_relay(tc, enable=False)

    # All slots should be disconnected
    tc.wait_for(lambda: _assert_all_disconnected(tc), timeout=5)


def test_enable_disable_enable_cycle(tc: TestContext) -> None:
    """Cycling enable -> disable -> enable should restart the connection flow cleanly."""
    tc.set_test_timeout(120)

    _server.set_response_fn(_make_response_fn(200))
    _clear_request_log()

    # First enable
    _point_at_local_relay(tc, enable=True)
    _wait_for_management_request(tc, timeout=45)

    # Disable
    _point_at_local_relay(tc, enable=False)
    time.sleep(2)
    _assert_all_disconnected(tc)

    # Clear log and re-enable
    _clear_request_log()
    _point_at_local_relay(tc, enable=True)

    # Should make a new management request
    _wait_for_management_request(tc, timeout=45)

    log = _get_request_log()
    management_reqs = [r for r in log if "/api/management" in r["path"]]
    tc.assert_ge(1, len(management_reqs))


def test_states_initially_disconnected(tc: TestContext) -> None:
    """The management connection slot (index 0) should start as disconnected."""
    state = _get_connection_state(tc)
    tc.assert_eq(STATE_DISCONNECTED, state[0]["state"])
    tc.assert_eq(255, state[0]["user"])
    tc.assert_eq(255, state[0]["connection"])

    for i in range(1, NUM_CONNECTION_SLOTS):
        tc.assert_eq(STATE_DISCONNECTED, state[i]["state"])
        tc.assert_eq(255, state[i]["user"])
        tc.assert_eq(255, state[i]["connection"])


def test_config_preserved_after_server_error(tc: TestContext) -> None:
    """Server errors should not modify the stored config (uuid, users, etc.)."""
    tc.set_test_timeout(60)

    # Get config before enabling
    config_before = tc.api("remote_access/config")

    # Return 500 from server
    _server.set_response_fn(_make_response_fn(500, '{"error":"server error"}'))
    _clear_request_log()

    _point_at_local_relay(tc, enable=True)
    _wait_for_management_request(tc, timeout=45)

    # Wait a bit for error processing
    time.sleep(3)

    # Config should be unchanged (except enable which was set to True)
    config_after = tc.api("remote_access/config")
    tc.assert_eq(config_before.get("uuid", ""), config_after.get("uuid", ""))
    tc.assert_eq(config_before.get("users", []), config_after.get("users", []))
    tc.assert_eq(True, config_after.get("enable", []))


def test_reconnection(tc: TestContext) -> None:
    """After management timeout (60s), the module should re-resolve and reconnect."""
    tc.set_test_timeout(400)

    # Perform a full registration so we have a working management connection
    try:
        wg = _do_full_registration(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    # Wait for management connection to become connected
    _wait_for_management_connected(tc, timeout=60)

    # Now tear down the WireGuard interface to simulate connection loss
    wg.stop()
    _clear_request_log()

    # The device should detect the timeout (after ~60s) and attempt to re-resolve
    tc.wait_for(
        lambda: tc.assert_true(any("/api/management" in r["path"] for r in _get_request_log())),
        timeout=300,
        poll_delay=5.0,
    )

    # Verify the module is still enabled (it should keep retrying)
    cfg = tc.api("remote_access/config")
    tc.assert_true(cfg["enable"])

def test_fallback_reconnection(tc: TestContext) -> None:
    """After the WireGuard tunnel is lost, the module should keep re-resolving
    the management connection over multiple rounds, even after a successful
    HTTP request that ultimately fails to establish the WireGuard tunnel.

    Unlike test_reconnection (which only verifies one re-resolve attempt after
    a single 60 s management timeout), this test asserts that the device
    continues to retry across consecutive 60 s cycles.
    """
    tc.set_test_timeout(400)

    # Perform a full registration so we have a working management connection
    try:
        wg = _do_full_registration(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    # Now tear down the WireGuard interface to simulate connection loss
    wg.stop()

    _clear_request_log()

    # Round 1: device should detect the tunnel loss and attempt to re-resolve.
    # Use a generous timeout (>60 s timeout + jitter) so the assertion actually
    # observes the device's behaviour rather than timing out prematurely.
    tc.wait_for(
        lambda: tc.assert_true(any("/api/management" in r["path"] for r in _get_request_log())),
        timeout=200,
        poll_delay=5.0,
    )

    # Round 2: after the next cycle the device should keep retrying even when
    # the previous HTTP request succeeded but the WireGuard tunnel could not
    # be rebuilt (the local mock relay is still up; only the WG interface is gone).
    _clear_request_log()
    tc.wait_for(
        lambda: tc.assert_true(any("/api/management" in r["path"] for r in _get_request_log())),
        timeout=200,
        poll_delay=5.0,
    )

    # Verify the module is still enabled (it should keep retrying)
    cfg = tc.api("remote_access/config")
    tc.assert_true(cfg["enable"])

def test_full_registration_management_connected(tc: TestContext) -> None:
    """Full registration flow should result in a functioning management connection."""
    tc.set_test_timeout(90)

    try:
        _do_full_registration(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    # Wait for the management connection to report STATE_CONNECTED
    _wait_for_management_connected(tc, timeout=60)

    # Verify the management slot shows connected
    state = _get_connection_state(tc)
    tc.assert_eq(STATE_CONNECTED, state[0]["state"])

    # Verify config was updated with the charger UUID
    cfg = tc.api("remote_access/config")
    tc.assert_true(cfg["enable"])
    tc.assert_ne("", cfg.get("uuid", ""))


def test_full_registration_wg_handshake(tc: TestContext) -> None:
    """After full registration, the WireGuard handshake should complete on the relay side."""
    tc.set_test_timeout(90)

    try:
        wg = _do_full_registration(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    # Wait for the WireGuard handshake to complete on our side
    tc.wait_for(lambda: tc.assert_true(wg.is_peer_connected()), timeout=60, poll_delay=2.0)

    # Also verify via the device API
    _wait_for_management_connected(tc, timeout=10)


def test_full_registration_reconnect_after_disable_enable(tc: TestContext) -> None:
    """After full registration, disable/enable should reconnect management."""
    tc.set_test_timeout(120)

    try:
        wg = _do_full_registration(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    # Wait for management connection
    _wait_for_management_connected(tc, timeout=60)
    previous_address = wg.device_ip

    # Disable remote access
    _point_at_local_relay(tc, enable=False)
    time.sleep(2)

    # Verify disconnected
    _assert_all_disconnected(tc)

    # Re-enable (keys are still stored on the device)
    _clear_request_log()
    _point_at_local_relay(tc, enable=True)

    # Should re-establish management connection
    _wait_for_management_connected(tc, timeout=60)
    tc.assert_ne(previous_address, wg.device_ip)

    state = _get_connection_state(tc)
    tc.assert_eq(STATE_CONNECTED, state[0]["state"])


# ---------------------------------------------------------------------------
# User-level WireGuard tunnel tests
# ---------------------------------------------------------------------------
#
# These tests verify that the Connect/Disconnect management commands drive
# the user tunnels correctly. The management connection is established by
# _do_full_registration_with_user_tunnel (full registration flow including
# the WireGuard management handshake), then we unseal the user-tunnel keys
# that the device shipped (sealed) in the registration body.

_CONN_COMMAND_CONNECT = 0
_CONN_COMMAND_DISCONNECT = 1


def _wait_for_any_user_slot_active(tc: TestContext, *, timeout: float = 15.0) -> None:
    """Wait until at least one user slot (index 1-5) has user != 255."""
    tc.wait_for(
        lambda: tc.assert_true(any(
            s["user"] != 255 for s in _get_connection_state(tc)[1:]
        )),
        timeout=timeout,
    )


def _assert_all_user_slots_cleared(tc: TestContext) -> None:
    """Assert every user slot (index 1-5) is reset to user=255, connection=255,
    and state=Disconnected."""
    for i, slot in enumerate(_get_connection_state(tc)[1:], start=1):
        if slot["user"] != 255 or slot["connection"] != 255:
            raise AssertionError(f"Slot {i} not cleared after Disconnect: {slot}")
        if slot["state"] != STATE_DISCONNECTED:
            raise AssertionError(
                f"Slot {i} not in Disconnected state after Disconnect: {slot}"
            )


def _monthly_charge_log_config(user_id: int, *, file_type: int = 0) -> dict:
    return {
        "user_id": user_id,
        "file_type": file_type,
        "language": 1,
        "letterhead": "",
        "user_filter": -2,
        "device_filter": -2,
        "csv_delimiter": 0,
        "filter_empty_charges": True,
        "last_upload_timestamp_min": int(time.time() // 60),
    }


def _check_device_reachable_after_user_removal(tc: TestContext, *, use_password: bool) -> None:
    """Open a connection for the remaining user after removal and config save."""
    tc.set_test_timeout(240 if use_password else 180)

    try:
        wg = _do_full_registration(tc, user_tunnels=True)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    _wait_for_management_connected(tc, timeout=60)
    initial_config = tc.api("remote_access/config")
    tc.assert_eq(1, len(initial_config["users"]))
    removed_user_id = initial_config["users"][0]["id"]

    remaining_uuid = str(uuid_mod.uuid4())
    user_keys: list[dict] = []
    password = "test-user-password"
    login_salt = os.urandom(48)
    secret_salt = os.urandom(48)
    secret_nonce = os.urandom(24)
    user_private = X25519PrivateKey.generate()
    user_secret = user_private.private_bytes_raw()
    user_public = user_private.public_key().public_bytes_raw()
    login_key = _password_key(password, login_salt, 24) if use_password else b""
    secret_key = _password_key(password, secret_salt, 32) if use_password else b""
    encrypted_secret = (_encrypt_user_secret(user_secret, secret_key, secret_nonce)
                        if use_password else b"")

    def relay_handler(method: str, path: str, body: bytes) -> tuple[int, str]:
        _log_request(method, path, body)
        if use_password and path.startswith("/api/auth/get_login_salt?") and method == "GET":
            if "email=remaining%40example.com" not in path:
                return 400, '{"error": "wrong email"}'
            return 200, json.dumps(list(login_salt))
        if use_password and path == "/api/auth/login" and method == "POST":
            request = json.loads(body)
            if request.get("email") != "remaining@example.com" or request.get("login_key") != list(login_key):
                return 401, '{"error": "wrong credentials"}'
            return 200, "{}"
        if use_password and path == "/api/user/get_secret" and method == "GET":
            return 200, json.dumps({
                "secret": list(encrypted_secret),
                "secret_nonce": list(secret_nonce),
                "secret_salt": list(secret_salt),
            })
        if path == "/api/allow_user" and method == "PUT":
            request = json.loads(body)
            if use_password:
                if (request.get("user_auth") != {"LoginKey": base64.b64encode(login_key).decode()}
                        or request.get("email") != "remaining@example.com"
                        or "user_uuid" in request):
                    return 401, '{"error": "wrong credentials"}'
            else:
                if request.get("user_auth") != {"AuthToken": "test-token"}:
                    return 401, '{"error": "wrong credentials"}'
            user_keys.extend(request["wg_keys"])
            return 200, json.dumps({"user_id": remaining_uuid})
        if path == "/api/management" and method == "PUT":
            users = json.loads(body)["data"]["V2"]["configured_users"]
            return 200, json.dumps({
                "configured_users": [1] * len(users),
                # The protocol's string "null" leaves existing user details unchanged.
                "configured_users_emails": ["null"] * len(users),
                "configured_users_uuids": [user["user_id"] for user in users],
            })
        return 404, '{"error": "not found"}'

    _server.set_response_fn(relay_handler)
    add_user = {
        "email": "remaining@example.com",
        "note": "",
    }
    if use_password:
        registration_config = _make_config_update(tc, email="remaining@example.com")

        def wait_for_registration_message():
            state = tc.api("remote_access/registration_state")
            tc.assert_eq(2, state["state"])
            tc.assert_true(state["message"])
            return base64.b64decode(state["message"])

        tc.api("remote_access/get_login_salt", registration_config, timeout=5)
        tc.assert_eq(login_salt, tc.wait_for(wait_for_registration_message, timeout=10))
        tc.api("remote_access/login", {
            "config": registration_config,
            "login_key": base64.b64encode(login_key).decode(),
        }, timeout=5)

        def wait_for_login():
            state = tc.api("remote_access/registration_state")
            tc.assert_eq(2, state["state"])
            tc.assert_eq("", state["message"])

        tc.wait_for(wait_for_login, timeout=10)
        tc.api("remote_access/get_secret_salt", registration_config, timeout=5)
        tc.assert_eq(secret_salt, tc.wait_for(wait_for_registration_message, timeout=10))
        add_user.update({
            "user_uuid": "null",
            "secret_key": base64.b64encode(secret_key).decode(),
            "login_key": base64.b64encode(login_key).decode(),
        })
    else:
        add_user.update({
            "user_uuid": remaining_uuid,
            "auth_token": "test-token",
            "public_key": base64.b64encode(user_public).decode(),
        })

    tc.api("remote_access/add_user", add_user, timeout=10)

    def added_user():
        users = tc.api("remote_access/config")["users"]
        tc.assert_eq(2, len(users))
        tc.assert_eq(remaining_uuid, users[1]["uuid"])
        return users[1]

    remaining_user = tc.wait_for(added_user, timeout=15)
    tc.assert_ge(2, len(user_keys))
    first_conn_no, second_conn_no = [key["connection_no"] for key in user_keys[:2]]
    tc.assert_eq(first_conn_no + 1, second_conn_no)
    for key in user_keys[:2]:
        relay_private = _sealed_box_open(bytes(key["web_private"]), user_public, user_secret).decode("ascii")
        psk = _sealed_box_open(bytes(key["psk"]), user_public, user_secret).decode("ascii")
        wg.add_user_tunnel(key["charger_public"], relay_private, psk, key["connection_no"])

    def assert_reachable(conn_no: int, expected_users: list[dict]):
        config = wg.get_user_tunnel_config(conn_no)
        tc.assert_true(config["enable"])
        tc.assert_eq(initial_config["uuid"], config["uuid"])
        tc.assert_eq(expected_users, config["users"])

    conn_uuid = uuid_mod.uuid4().bytes
    wg.send_management_command(1, _CONN_COMMAND_CONNECT, first_conn_no, conn_uuid)
    tc.wait_for(lambda: assert_reachable(first_conn_no, initial_config["users"] + [remaining_user]),
                timeout=20, poll_delay=1)

    def assert_remaining_user_connected(expected_connections: list[int]):
        slots = _get_connection_state(tc)[1:]
        connected = [slot["connection"] for slot in slots
                     if slot["user"] == remaining_user["id"] - 1
                     and slot["state"] == STATE_CONNECTED]
        tc.assert_eq(expected_connections, sorted(connected))

    tc.wait_for(lambda: assert_remaining_user_connected([0]), timeout=10)

    # Keep the surviving user's connection open while removing the other user.
    with ExitStack() as cleanup:
        remaining_upload = None
        if tc.api("info/modules").get("charge_tracker"):
            removed_upload = _monthly_charge_log_config(removed_user_id)
            remaining_upload = {**removed_upload, "user_id": remaining_user["id"]}
            uploads = [removed_upload, remaining_upload, {**removed_upload, "file_type": 1}]
            tc.override_config(cleanup, "charge_tracker/config", {"remote_upload_configs": uploads}, timeout=5)
            tc.assert_eq(uploads, tc.api("charge_tracker/config")["remote_upload_configs"])

        tc.api("remote_access/remove_user", {"id": removed_user_id}, timeout=5)

        if remaining_upload is not None:
            tc.assert_eq([remaining_upload], tc.api("charge_tracker/config")["remote_upload_configs"])

    def assert_user_removed():
        config = tc.api("remote_access/config")
        tc.assert_true(config["enable"])
        tc.assert_eq([remaining_user], config["users"])

    tc.wait_for(assert_user_removed, timeout=10)
    tc.wait_for(lambda: assert_reachable(first_conn_no, [remaining_user]),
                timeout=20, poll_delay=1)
    assert_remaining_user_connected([0])

    management_requests_before_save = len([req for req in _get_request_log()
                                           if req["path"] == "/api/management"])
    tc.api("remote_access/config_update", _make_config_update(tc, email="remaining@example.com"),
           timeout=5)

    def assert_management_synced_after_save():
        management_requests = [req for req in _get_request_log()
                               if req["path"] == "/api/management"]
        if len(management_requests) <= management_requests_before_save:
            raise AssertionError("No fresh relay management request after saving remote access config")
        users = json.loads(management_requests[-1]["body"])["data"]["V2"]["configured_users"]
        tc.assert_eq([remaining_uuid], [user["user_id"] for user in users])

    tc.wait_for(assert_management_synced_after_save, timeout=45)
    _wait_for_management_connected(tc, timeout=60)

    def assert_user_tunnels_closed():
        for slot in _get_connection_state(tc)[1:]:
            tc.assert_eq(255, slot["user"])
            tc.assert_eq(STATE_DISCONNECTED, slot["state"])

    tc.wait_for(assert_user_tunnels_closed, timeout=10)
    tc.assert_false(wg.is_user_peer_connected(user_keys[1]["charger_public"]))
    time.sleep(2)
    wg.send_management_command(1, _CONN_COMMAND_CONNECT, second_conn_no, uuid_mod.uuid4().bytes)

    def assert_second_peer_connected():
        tc.assert_true(wg.is_user_peer_connected(user_keys[1]["charger_public"]))

    tc.wait_for(assert_second_peer_connected, timeout=20, poll_delay=1)
    tc.wait_for(lambda: assert_reachable(second_conn_no, [remaining_user]),
                timeout=20, poll_delay=1)
    tc.wait_for(lambda: assert_remaining_user_connected([1]), timeout=10)
    tc.assert_eq(STATE_CONNECTED, _get_connection_state(tc)[0]["state"])
    tc.assert_false(any("/api/selfdestruct" in req["path"] for req in _get_request_log()))


def test_device_reachable_after_user_removal(tc: TestContext) -> None:
    """A token user can open a tunnel after removal and config save."""
    _check_device_reachable_after_user_removal(tc, use_password=False)


def test_device_reachable_after_password_user_removal(tc: TestContext) -> None:
    """A password user can open a tunnel after removal and config save."""
    _check_device_reachable_after_user_removal(tc, use_password=True)


def test_user_connect_command_updates_state(tc: TestContext) -> None:
    """A Connect management command should populate a user slot with the right IDs."""
    tc.set_test_timeout(90)

    try:
        wg, _charger_public, _relay_priv, _psk = _do_full_registration_with_user_tunnel(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    _wait_for_management_connected(tc, timeout=60)

    conn_uuid = uuid_mod.uuid4()
    wg.send_management_command(
        seq_num=1, command_id=_CONN_COMMAND_CONNECT,
        connection_no=0, connection_uuid=conn_uuid.bytes,
    )

    # connect_remote_access() calls update_connection_state(conn_idx, user_id=0,
    # conn_id=0, Disconnected) after loading the key.  Wait for that.
    _wait_for_any_user_slot_active(tc, timeout=15)

    active = [s for s in _get_connection_state(tc)[1:] if s["user"] != 255]
    tc.assert_eq(1, len(active))
    tc.assert_eq(0, active[0]["user"])
    tc.assert_eq(0, active[0]["connection"])


def test_user_full_wg_handshake(tc: TestContext) -> None:
    """After a Connect command the user WireGuard handshake should complete and
    the slot should transition to STATE_CONNECTED."""
    tc.set_test_timeout(120)

    try:
        wg, user_charger_public, user_relay_priv, user_psk = _do_full_registration_with_user_tunnel(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    _wait_for_management_connected(tc, timeout=60)

    # The device generates its own relay-side key per user tunnel at
    # registration time. To complete the user-tunnel handshake, the
    # container's wg0 must use the user tunnel's relay-side private key
    # (not the management tunnel's). Sending the Connect command must
    # happen while the management tunnel is still up (we use it to
    # deliver the command) -- immediately afterwards we re-key wg0 and
    # the user tunnel handshake can then complete.  The management tunnel
    # is intentionally invalidated by the re-key; this test only cares
    # about the user tunnel.
    conn_uuid = os.urandom(16)
    wg.send_management_command(
        seq_num=1, command_id=_CONN_COMMAND_CONNECT,
        connection_no=0, connection_uuid=conn_uuid,
    )

    # Give the device a moment to start its user-tunnel WG interface
    # (DNS resolve + connect_remote_access); handshakes typically start
    # immediately afterwards.
    time.sleep(1)

    wg.swap_wg0_private_key(user_relay_priv)
    wg.add_user_peer(user_charger_public, user_psk, conn_no=0)

    # Wait for the WireGuard handshake from the relay side.
    tc.wait_for(
        lambda: tc.assert_true(wg.is_user_peer_connected(user_charger_public)),
        timeout=30, poll_delay=1.0,
    )

    # A handshake alone does not establish the IPv6 address pair or HTTP access.
    tc.assert_true(wg.get_user_tunnel_config(0)["enable"])

    # Wait for the device API to reflect STATE_CONNECTED.
    tc.wait_for(
        lambda: tc.assert_true(any(
            s["state"] == STATE_CONNECTED for s in _get_connection_state(tc)[1:]
        )),
        timeout=15,
    )

    connected = [s for s in _get_connection_state(tc)[1:] if s["state"] == STATE_CONNECTED]
    tc.assert_eq(1, len(connected))
    tc.assert_eq(0, connected[0]["user"])
    tc.assert_eq(0, connected[0]["connection"])


def test_user_disconnect_command_clears_state(tc: TestContext) -> None:
    """A Disconnect management command should tear down the tunnel and reset the slot."""
    tc.set_test_timeout(90)

    try:
        wg, _charger_public, _relay_priv, _psk = _do_full_registration_with_user_tunnel(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    _wait_for_management_connected(tc, timeout=60)

    conn_uuid = os.urandom(16)

    # Connect first.
    wg.send_management_command(
        seq_num=1, command_id=_CONN_COMMAND_CONNECT,
        connection_no=0, connection_uuid=conn_uuid,
    )
    _wait_for_any_user_slot_active(tc, timeout=15)

    # Now disconnect.
    wg.send_management_command(
        seq_num=2, command_id=_CONN_COMMAND_DISCONNECT,
        connection_no=0, connection_uuid=conn_uuid,
    )

    # All user slots should return to Disconnected with user=255 and connection=255.
    tc.wait_for(lambda: _assert_all_user_slots_cleared(tc), timeout=10)


def test_connect_repeated_after_disconnect_ignored(tc: TestContext) -> None:
    """The relay repeats a Connect until the device answers it, so a repetition
    may arrive after the Disconnect for it. It must not reopen the connection,
    while a new Connect for the same connection number must still work."""
    tc.set_test_timeout(90)

    try:
        wg, _charger_public, _relay_priv, _psk = _do_full_registration_with_user_tunnel(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    _wait_for_management_connected(tc, timeout=60)

    conn_uuid = os.urandom(16)
    wg.send_management_command(
        seq_num=1, command_id=_CONN_COMMAND_CONNECT,
        connection_no=0, connection_uuid=conn_uuid,
    )
    _wait_for_any_user_slot_active(tc, timeout=15)

    wg.send_management_command(
        seq_num=2, command_id=_CONN_COMMAND_DISCONNECT,
        connection_no=0, connection_uuid=os.urandom(16),
    )
    tc.wait_for(lambda: _assert_all_user_slots_cleared(tc), timeout=10)

    # Late repetition of the Connect that was just closed.
    wg.send_management_command(
        seq_num=3, command_id=_CONN_COMMAND_CONNECT,
        connection_no=0, connection_uuid=conn_uuid,
    )
    time.sleep(3)
    _assert_all_user_slots_cleared(tc)

    # A new client connecting to the same connection number.
    wg.send_management_command(
        seq_num=4, command_id=_CONN_COMMAND_CONNECT,
        connection_no=0, connection_uuid=os.urandom(16),
    )
    _wait_for_any_user_slot_active(tc, timeout=15)


def test_duplicate_seq_num_ignored(tc: TestContext) -> None:
    """A command with the same sequence number as the last processed command
    should be silently dropped."""
    tc.set_test_timeout(90)

    try:
        wg, _, _, _ = _do_full_registration_with_user_tunnel(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    _wait_for_management_connected(tc, timeout=60)

    conn_uuid = os.urandom(16)

    # First Connect for connection_no=0 (seq=1).
    wg.send_management_command(
        seq_num=1, command_id=_CONN_COMMAND_CONNECT,
        connection_no=0, connection_uuid=conn_uuid,
    )
    _wait_for_any_user_slot_active(tc, timeout=15)

    # Second command with the SAME seq=1 but for connection_no=1 – must be ignored.
    conn_uuid_2 = os.urandom(16)
    wg.send_management_command(
        seq_num=1, command_id=_CONN_COMMAND_CONNECT,
        connection_no=1, connection_uuid=conn_uuid_2,
    )

    # Give the device time to process (or ignore) the duplicate.
    time.sleep(2)

    # Only connection_no=0 should be active; connection_no=1 must not have opened.
    active = [s for s in _get_connection_state(tc)[1:] if s["user"] != 255]
    tc.assert_eq(1, len(active))
    tc.assert_eq(0, active[0]["connection"])


def test_out_of_order_command_ignored(tc: TestContext) -> None:
    """A command whose sequence number is not greater than the last seen value
    should be ignored, leaving the existing connection intact."""
    tc.set_test_timeout(90)

    try:
        wg, _, _, _ = _do_full_registration_with_user_tunnel(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    _wait_for_management_connected(tc, timeout=60)

    conn_uuid = os.urandom(16)

    # Connect with seq=3; this sets in_seq_number=3 on the device.
    wg.send_management_command(
        seq_num=3, command_id=_CONN_COMMAND_CONNECT,
        connection_no=0, connection_uuid=conn_uuid,
    )
    _wait_for_any_user_slot_active(tc, timeout=15)

    # Send Disconnect with seq=2 (lower than in_seq_number=3) – must be ignored.
    # (seq=1 would be accepted as a new sequence started by the relay.)
    wg.send_management_command(
        seq_num=2, command_id=_CONN_COMMAND_DISCONNECT,
        connection_no=0, connection_uuid=conn_uuid,
    )

    # Give the device time to process (or ignore) the out-of-order packet.
    time.sleep(2)

    # The connection for connection_no=0 should still be active (the
    # out-of-order Disconnect with seq=2 must be ignored because in_seq_number
    # is now 3).
    active = [s for s in _get_connection_state(tc)[1:] if s["user"] != 255]
    tc.assert_ge(1, len(active))
    tc.assert_eq(0, active[0]["connection"])


def test_relay_new_sequence_accepted(tc: TestContext) -> None:
    """The relay starts counting at 1 again when it recreates its side of the
    management tunnel (e.g. after a restart or when the device's NAT address
    changed), while the device's WireGuard connection stays up. A command with
    seq=1 must then be accepted although it is not newer than the last seen
    sequence number."""
    tc.set_test_timeout(90)

    try:
        wg, _, _, _ = _do_full_registration_with_user_tunnel(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    _wait_for_management_connected(tc, timeout=60)

    wg.send_management_command(
        seq_num=11, command_id=_CONN_COMMAND_CONNECT,
        connection_no=0, connection_uuid=os.urandom(16),
    )
    _wait_for_any_user_slot_active(tc, timeout=15)

    # Relay started a new sequence: seq=1 must be accepted and open connection_no=1.
    wg.send_management_command(
        seq_num=1, command_id=_CONN_COMMAND_CONNECT,
        connection_no=1, connection_uuid=os.urandom(16),
    )

    def assert_both_active() -> None:
        active = [s for s in _get_connection_state(tc)[1:] if s["user"] != 255]
        tc.assert_eq([0, 1], sorted(s["connection"] for s in active))

    tc.wait_for(assert_both_active, timeout=15)

    # The sequence continues from 1, so seq=2 must be accepted as well.
    wg.send_management_command(
        seq_num=2, command_id=_CONN_COMMAND_DISCONNECT,
        connection_no=1, connection_uuid=os.urandom(16),
    )

    def assert_only_first_active() -> None:
        active = [s for s in _get_connection_state(tc)[1:] if s["user"] != 255]
        tc.assert_eq([0], [s["connection"] for s in active])

    tc.wait_for(assert_only_first_active, timeout=15)


def test_disable_closes_user_connections(tc: TestContext) -> None:
    """Disabling remote access while a user tunnel is open should tear it down
    and reset all user slots to Disconnected."""
    tc.set_test_timeout(90)

    try:
        wg, _charger_public, _relay_priv, _psk = _do_full_registration_with_user_tunnel(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    _wait_for_management_connected(tc, timeout=60)

    conn_uuid = os.urandom(16)
    wg.send_management_command(
        seq_num=1, command_id=_CONN_COMMAND_CONNECT,
        connection_no=0, connection_uuid=conn_uuid,
    )
    _wait_for_any_user_slot_active(tc, timeout=15)

    # Disable remote access.  apply_config() calls close_all_remote_connections().
    _point_at_local_relay(tc, enable=False)
    tc.wait_for(lambda: _assert_all_disconnected(tc), timeout=10)


def test_remove_user_prompt_removes_user(tc: TestContext) -> None:
    """A `PacketType::RemoveUser` prompt from the relay must drop the matching
    user from the device's configured-users list (and any of their active
    WireGuard tunnels)."""
    tc.set_test_timeout(90)

    try:
        wg, _charger_public, _relay_priv, _psk = _do_full_registration_with_user_tunnel(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    _wait_for_management_connected(tc, timeout=60)

    # Find the user that the full registration flow created. The device stores
    # it with `id=1` because it's the first (and only) user in the array.
    cfg = tc.api("remote_access/config")
    tc.assert_eq(1, len(cfg["users"]))
    user_uuid = uuid_mod.UUID(cfg["users"][0]["uuid"])

    # Open a user tunnel so we can also verify that the prompt tears it down.
    conn_uuid = os.urandom(16)
    wg.send_management_command(
        seq_num=1, command_id=_CONN_COMMAND_CONNECT,
        connection_no=0, connection_uuid=conn_uuid,
    )
    _wait_for_any_user_slot_active(tc, timeout=15)

    # Relay sends the user-removal prompt.
    wg.send_remove_user_prompt(user_uuid)

    # The user-tunnel slot must reset to Disconnected (the prompt closes any
    # active tunnels for the removed user before dropping them locally).
    tc.wait_for(lambda: _assert_all_user_slots_cleared(tc), timeout=10)

    # The user must be gone from the configured-users list.
    tc.wait_for(
        lambda: tc.assert_eq(0, len(tc.api("remote_access/config")["users"])),
        timeout=10,
    )


def test_remove_user_prompt_unknown_uuid_is_ignored(tc: TestContext) -> None:
    """A `PacketType::RemoveUser` prompt for a UUID the device doesn't know
    must be silently dropped without affecting existing users or tunnels."""
    tc.set_test_timeout(90)

    try:
        wg, _charger_public, _relay_priv, _psk = _do_full_registration_with_user_tunnel(tc)
    except RuntimeError as exc:
        tc.skip(f"WireGuard setup not available: {exc}")
        return

    _wait_for_management_connected(tc, timeout=60)

    # Confirm the user we registered with is still there before we send a
    # prompt for a UUID that doesn't match.
    cfg = tc.api("remote_access/config")
    tc.assert_eq(1, len(cfg["users"]))
    user_count_before = len(cfg["users"])

    # Pick a UUID that doesn't match the registered user.
    bogus_uuid = uuid_mod.uuid4()
    while str(bogus_uuid) == cfg["users"][0]["uuid"]:
        bogus_uuid = uuid_mod.uuid4()

    wg.send_remove_user_prompt(bogus_uuid)

    # Give the device time to process (and ignore) the prompt.
    time.sleep(2)

    # Existing users must still be there.
    cfg = tc.api("remote_access/config")
    tc.assert_eq(user_count_before, len(cfg["users"]))


# ---------------------------------------------------------------------------
# Service-token tests
# ---------------------------------------------------------------------------
#
# Public-key upload tests use debug-fs and a locally signed service token.

SERVICE_TOKEN_KEY_ENDPOINT = "/remote_access/service_token_public_key"
SERVICE_TOKEN_KEY_FILE = "/remote-access-service-token-public-key"


def _read_service_token_key(tc: TestContext) -> bytes | None:
    try:
        return tc.download_file(SERVICE_TOKEN_KEY_FILE)
    except HTTPError as exc:
        if exc.code != 404:
            raise
        return None


def _restore_service_token_key(tc: TestContext, key: bytes | None) -> None:
    # Use debug-fs so even a malformed pre-existing file is restored verbatim.
    if key is None:
        tc.http_request("DELETE", SERVICE_TOKEN_KEY_ENDPOINT)
    else:
        tc.upload_file(SERVICE_TOKEN_KEY_FILE, key)


def test_service_token_public_key_upload_validation(tc: TestContext) -> None:
    """Bad uploads preserve the current key; replacement and deletion take effect."""
    saved_key = _read_service_token_key(tc)
    try:
        for _ in range(2):
            key = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
            tc.http_request("PUT", SERVICE_TOKEN_KEY_ENDPOINT, key)
            tc.assert_eq(key, tc.download_file(SERVICE_TOKEN_KEY_FILE))

            for bad_key in (b"", key[:-1], key + b"\0"):
                try:
                    tc.http_request("PUT", SERVICE_TOKEN_KEY_ENDPOINT, bad_key)
                except HTTPError as exc:
                    tc.assert_eq(400, exc.code)
                else:
                    raise AssertionError("Invalid public-key length was accepted")
                tc.assert_eq(key, tc.download_file(SERVICE_TOKEN_KEY_FILE))

        tc.http_request("DELETE", SERVICE_TOKEN_KEY_ENDPOINT)
        tc.assert_eq(None, _read_service_token_key(tc))
        tc.http_request("DELETE", SERVICE_TOKEN_KEY_ENDPOINT)  # Idempotent.
    finally:
        _restore_service_token_key(tc, saved_key)


def test_service_token_public_key_verification(tc: TestContext) -> None:
    """Only the uploaded key can authorize the mock relay's support account."""
    tc.set_test_timeout(120)
    with _mock_service_token_relay(tc) as expected_user:
        public_key = _read_service_token_key(tc)

        # An unknown key, a different trusted key, and a damaged override must
        # all fail before the relay sees an account-registration request.
        for key in (None, Ed25519PrivateKey.generate().public_key().public_bytes_raw(), b"broken"):
            _restore_service_token_key(tc, key)
            _reset_registration_state(tc)
            tc.http_request("PUT", "/remote_access/service_token_register")
            tc.wait_for(lambda: tc.assert_eq(REG_STATE_ERROR, _get_registration_state(tc)["state"]), timeout=15)
            tc.assert_eq("remote_access.script.error.service_token_signature_failed", _get_registration_state(tc)["message"])
            tc.assert_false(any("/api/add_with_token" in r["path"] for r in _get_request_log()))

        tc.http_request("PUT", SERVICE_TOKEN_KEY_ENDPOINT, public_key)
        _register_service_token(tc, timeout=30)
        tc.assert_true(any("/api/add_with_token" in r["path"] for r in _get_request_log()))
        tc.assert_eq(expected_user["uuid"], _get_service_token_user_uuid(tc))
        user = tc.api("remote_access/config")["users"][0]
        for field, value in expected_user.items():
            tc.assert_eq(value, user[field])


@contextmanager
def _mock_service_token_relay(tc: TestContext, *, with_regular_user: bool = False):
    """Install a test signing key and restore the device's trust after the test."""
    saved_key = _read_service_token_key(tc)
    signing_key = Ed25519PrivateKey.generate()
    public_key = signing_key.public_key().public_bytes_raw()
    user_id = str(uuid_mod.uuid4())
    email = "support@example.com"
    authorization = os.urandom(32)
    user_key = X25519PrivateKey.generate().public_key().public_bytes_raw()
    token_bytes = authorization + user_id.encode() + user_key + email.encode() + os.urandom(32)
    leading_zeros = len(token_bytes) - len(token_bytes.lstrip(b"\0"))
    token = ("1" * leading_zeros + base58encode(int.from_bytes(token_bytes, "big"))).encode()
    signed_token = base64.b64encode(signing_key.sign(token) + token).decode()
    configured_user_ids = [user_id]

    def relay_handler(method: str, path: str, body: bytes) -> tuple[int, str]:
        _log_request(method, path, body)
        if "/api/auth/service_token" in path:
            return 200, signed_token
        if "/api/add_with_token" in path:
            return 200, json.dumps({
                "charger_uuid": str(uuid_mod.uuid4()),
                "charger_password": base64.b64encode(os.urandom(16)).decode(),
                "management_pub": base64.b64encode(X25519PrivateKey.generate().public_key().public_bytes_raw()).decode(),
                "user_id": user_id,
            })
        if path == "/api/allow_user":
            return 200, json.dumps({"user_id": user_id})
        if path == "/api/management":
            return 200, json.dumps({
                "configured_users": [1] * len(configured_user_ids),
                "configured_users_emails": ["null"] * len(configured_user_ids),
                "configured_users_uuids": configured_user_ids,
            })
        return 200, _make_management_response_ok()

    try:
        _server.set_response_fn(_make_response_fn(200))
        _clear_service_token_registration(tc)
        _clear_request_log()
        tc.http_request("PUT", SERVICE_TOKEN_KEY_ENDPOINT, public_key)
        if with_regular_user:
            configured_user_ids.insert(0, _do_auth_token_register(tc))
        _server.set_response_fn(relay_handler)
        yield {"uuid": user_id, "email": email, "public_key": base64.b64encode(user_key).decode()}
    finally:
        _server.set_response_fn(_make_response_fn(200))
        try:
            _clear_service_token_registration(tc)
        finally:
            _restore_service_token_key(tc, saved_key)


def test_service_token_mock_register_sets_tracking(tc: TestContext) -> None:
    """After successful service-token registration the device must populate
    service_token_user_uuid so the user can be removed automatically later."""
    tc.set_test_timeout(60)

    with _mock_service_token_relay(tc) as expected_user:
        # This issues a GET /api/auth/service_token
        # against the local mock relay and then adds the user through
        # /api/add_with_token.
        _register_service_token(tc, timeout=30)

        # service_token_user_uuid must now be non-empty.
        uuid = _get_service_token_user_uuid(tc)
        tc.assert_eq(expected_user["uuid"], uuid)


def test_service_token_mock_register_enables_remote_access(tc: TestContext) -> None:
    """A successful service-token registration must flip enable=true (it replaces
    the manual config_update step)."""
    tc.set_test_timeout(60)

    with _mock_service_token_relay(tc):
        _register_service_token(tc, timeout=30)
        # The registration handler updates enable=true in-memory and parse_registration()
        # persists it via API::writeConfig() before it sets registration_state=Success.
        # _register_service_token() only waits for the latter, so there is a small
        # window where state is Success but the writeConfig has not been picked up by
        # the state reader yet (or the WebServer handler is running on a different
        # task that hasn't released the lock). Poll until enable is actually True.

        tc.wait_for(lambda: tc.assert_true(tc.api("remote_access/config").get("enable")), timeout=10)


def test_service_token_mock_register_idempotent(tc: TestContext) -> None:
    """Calling /remote_access/service_token_register again while a service user is
    already registered must be a no-op: it must not re-issue a token and must
    keep the existing tracking UUID intact. It must, however, refresh the
    deadline so the automatic removal is rescheduled 24 h into the future."""
    tc.set_test_timeout(120)

    with _mock_service_token_relay(tc):
        # Register the service user the first time so we can exercise the
        # "already registered" branch on the second call.
        _register_service_token(tc, timeout=30)

        # The second call should not change the tracked UUID: the existing-user
        # branch in handle_service_token_register() returns early and only
        # refreshes the timestamp and re-schedules the removal.
        first_uuid = _get_service_token_user_uuid(tc)
        tc.assert_ne("", first_uuid)

        # Capture the deadline timestamp before the second call so we can verify
        # that the second call moves it forward. The field is stored as epoch
        # minutes (epoch / 60), so two calls within the same minute would be
        # indistinguishable.
        initial_ts = _get_service_token_timestamp_minutes(tc)
        tc.assert_gt(0, initial_ts)  # Must be set after the first registration.

        time.sleep(61)  # Wait for a minute to ensure the timestamp can advance.

        # The second call should not change the tracked UUID: the existing-user
        # branch in handle_service_token_register() returns early and only
        # refreshes the timestamp and re-schedules the removal.
        tc.api("remote_access/service_token_register", {}, timeout=10)

        tc.wait_for(
            lambda: tc.assert_eq(first_uuid, _get_service_token_user_uuid(tc)),
            timeout=10,
        )

        # The removal deadline must have been pushed forward: the timestamp
        # that drives setup()'s 24 h removal scheduler should now be later than
        # the one we observed after the initial registration.
        tc.wait_for(
            lambda: tc.assert_gt(initial_ts, _get_service_token_timestamp_minutes(tc)),
            timeout=10,
        )


def test_service_token_mock_removal_clears_tracking(tc: TestContext) -> None:
    """Manually removing the service-token user via /remote_access/remove_user
    must cancel the pending automatic removal (via cancel_service_token_removal())
    and clear the tracking UUID. The retry loop in remove_service_token_user()
    must not re-populate the tracking field after this.
    """
    tc.set_test_timeout(120)

    with _mock_service_token_relay(tc):
        # Register first so we have a service-token user to remove.
        _register_service_token(tc, timeout=30)
        uuid = _get_service_token_user_uuid(tc)
        tc.assert_ne("", uuid)

        # Look up the user id by uuid and remove it via the regular endpoint.
        cfg = tc.api("remote_access/config")
        user_id = None
        for u in cfg["users"]:
            if u["uuid"] == uuid:
                user_id = u["id"]
                break
        tc.assert_ne(None, user_id)

        tc.api("remote_access/remove_user", {"id": user_id}, timeout=10)

        # The tracking UUID must be cleared promptly. The retry loop in
        # remove_service_token_user() must terminate on a manual removal.
        tc.wait_for(
            lambda: tc.assert_eq("", _get_service_token_user_uuid(tc)),
            timeout=20,
        )

        # Give the retry loop time to misbehave (it must not re-populate the
        # field). The first backoff is 1 minute; 5 s is well below it.
        time.sleep(5)
        tc.assert_eq("", _get_service_token_user_uuid(tc))


def test_service_token_mock_expiry_removes_monthly_charge_logs(tc: TestContext) -> None:
    """Boot-time service-account expiry removes its monthly settings permanently."""
    tc.require_modules("charge_tracker")
    tc.set_test_timeout(120)
    tc.wait_for_clock_synced(timeout=15)

    with _mock_service_token_relay(tc) as expected_user, ExitStack() as cleanup:
        _register_service_token(tc, timeout=30)
        config = _get_remote_access_config_with_user(tc, expected_user["uuid"])
        user_id = config["users"][0]["id"]
        tc.assert_eq(expected_user["uuid"], config["service_token_user_uuid"])
        tc.assert_gt(0, config["service_token_timestamp_minutes"])

        uploads = [_monthly_charge_log_config(user_id, file_type=file_type) for file_type in (0, 1)]
        charge_config = tc.api("charge_tracker/config")
        cleanup.callback(tc.api, "charge_tracker/config_update", charge_config, timeout=5)
        tc.upload_file("/config/charge_tracker_config", json.dumps({**charge_config, "remote_upload_configs": uploads}).encode())

        # Disable relay reconciliation and backdate the registration read at boot.
        _point_at_local_relay(tc, enable=False)
        config_path = "/config/remote_access_config"
        config = json.loads(tc.download_file(config_path))
        config["service_token_timestamp_minutes"] -= 25 * 60
        tc.upload_file(config_path, json.dumps(config).encode())

        tc.reboot()
        tc.wait_for(lambda: tc.assert_eq([], tc.api("remote_access/config")["users"]), timeout=15)
        tc.assert_eq("", _get_service_token_user_uuid(tc))
        tc.assert_eq([], tc.api("charge_tracker/config")["remote_upload_configs"])

        tc.reboot()
        tc.assert_eq([], tc.api("charge_tracker/config")["remote_upload_configs"])


def test_service_token_mock_cannot_receive_monthly_charge_logs(tc: TestContext) -> None:
    """Reject service-account recipients and preserve the regular user's settings."""
    tc.require_modules("charge_tracker")
    tc.set_test_timeout(120)

    with _mock_service_token_relay(tc, with_regular_user=True) as expected_user, ExitStack() as cleanup:
        regular_user, = tc.api("remote_access/config")["users"]
        regular_upload = _monthly_charge_log_config(regular_user["id"])
        _register_service_token(tc, timeout=30)
        config = _get_remote_access_config_with_user(tc, expected_user["uuid"])
        tc.assert_eq(expected_user["uuid"], config["service_token_user_uuid"])
        service_user = next(user for user in config["users"] if user["uuid"] == expected_user["uuid"])

        tc.override_config(cleanup, "charge_tracker/config", {"remote_upload_configs": [regular_upload]}, timeout=5)
        charge_config = tc.api("charge_tracker/config")
        tc.assert_eq([regular_upload], charge_config["remote_upload_configs"])
        for file_type in (0, 1):
            upload = _monthly_charge_log_config(service_user["id"], file_type=file_type)
            try:
                tc.api("charge_tracker/config_update", {**charge_config, "remote_upload_configs": [regular_upload, upload]}, timeout=5)
            except HTTPError as exc:
                tc.assert_eq(400, exc.code)
                tc.assert_eq("The remote access service account cannot receive monthly charge logs", exc.read().decode())
            else:
                raise AssertionError("The service account was accepted as a monthly charge-log recipient")
            tc.assert_eq(charge_config, tc.api("charge_tracker/config"))


# The following registration/removal tests use the production relay. They
# require signed firmware with its embedded production key and a reachable
# relay willing to issue a service token for the test device.


def test_service_token_register_sets_tracking(tc: TestContext) -> None:
    """After successful service-token registration the device must populate
    service_token_user_uuid so the user can be removed automatically later."""
    if not _service_token_feature_available(tc):
        tc.skip("Service-token endpoint not compiled in (firmware is likely unsigned)")
        return

    tc.set_test_timeout(60)

    # Point the device at the production relay before exercising the flow.
    _clear_service_token_registration(tc)
    _point_at_production_relay(tc, enable=False)

    # This issues a GET /api/auth/service_token
    # against my.warp-charger.com and then adds the user through
    # /api/add_with_token.
    _register_service_token(tc, timeout=30)

    # service_token_user_uuid must now be non-empty.
    uuid = _get_service_token_user_uuid(tc)
    tc.assert_ne("", uuid)


def test_service_token_register_enables_remote_access(tc: TestContext) -> None:
    """A successful service-token registration must flip enable=true (it replaces
    the manual config_update step)."""
    if not _service_token_feature_available(tc):
        tc.skip("Service-token endpoint not compiled in (firmware is likely unsigned)")
        return

    tc.set_test_timeout(60)

    _clear_service_token_registration(tc)
    _point_at_production_relay(tc, enable=False)

    _register_service_token(tc, timeout=30)
    # The registration handler updates enable=true in-memory and parse_registration()
    # persists it via API::writeConfig() before it sets registration_state=Success.
    # _register_service_token() only waits for the latter, so there is a small
    # window where state is Success but the writeConfig has not been picked up by
    # the state reader yet (or the WebServer handler is running on a different
    # task that hasn't released the lock). Poll until enable is actually True.

    tc.wait_for(lambda: tc.assert_true(tc.api("remote_access/config").get("enable")), timeout=10)


def test_service_token_register_idempotent(tc: TestContext) -> None:
    """Calling /remote_access/service_token_register again while a service user is
    already registered must be a no-op: it must not re-issue a token and must
    keep the existing tracking UUID intact. It must, however, refresh the
    deadline so the automatic removal is rescheduled 24 h into the future."""
    if not _service_token_feature_available(tc):
        tc.skip("Service-token endpoint not compiled in (firmware is likely unsigned)")
        return

    tc.set_test_timeout(120)

    _clear_service_token_registration(tc)
    _point_at_production_relay(tc, enable=False)

    # Register the service user the first time so we can exercise the
    # "already registered" branch on the second call.
    _register_service_token(tc, timeout=30)

    # The second call should not change the tracked UUID: the existing-user
    # branch in handle_service_token_register() returns early and only
    # refreshes the timestamp and re-schedules the removal.
    first_uuid = _get_service_token_user_uuid(tc)
    tc.assert_ne("", first_uuid)

    # Capture the deadline timestamp before the second call so we can verify
    # that the second call moves it forward. The field is stored as epoch
    # minutes (epoch / 60), so two calls within the same minute would be
    # indistinguishable.
    initial_ts = _get_service_token_timestamp_minutes(tc)
    tc.assert_gt(0, initial_ts)  # Must be set after the first registration.

    time.sleep(61)  # Wait for a minute to ensure the timestamp can advance.

    # The second call should not change the tracked UUID: the existing-user
    # branch in handle_service_token_register() returns early and only
    # refreshes the timestamp and re-schedules the removal.
    tc.api("remote_access/service_token_register", {}, timeout=10)

    tc.wait_for(
        lambda: tc.assert_eq(first_uuid, _get_service_token_user_uuid(tc)),
        timeout=10,
    )

    # The removal deadline must have been pushed forward: the timestamp
    # that drives setup()'s 24 h removal scheduler should now be later than
    # the one we observed after the initial registration.
    tc.wait_for(
        lambda: tc.assert_gt(initial_ts, _get_service_token_timestamp_minutes(tc)),
        timeout=10,
    )


def test_service_token_removal_clears_tracking(tc: TestContext) -> None:
    """Manually removing the service-token user via /remote_access/remove_user
    must cancel the pending automatic removal (via cancel_service_token_removal())
    and clear the tracking UUID. The retry loop in remove_service_token_user()
    must not re-populate the tracking field after this.
    """
    if not _service_token_feature_available(tc):
        tc.skip("Service-token endpoint not compiled in (firmware is likely unsigned)")
        return

    tc.set_test_timeout(120)

    _clear_service_token_registration(tc)
    _point_at_production_relay(tc, enable=False)

    # Register first so we have a service-token user to remove.
    _register_service_token(tc, timeout=30)
    uuid = _get_service_token_user_uuid(tc)
    tc.assert_ne("", uuid)

    # Look up the user id by uuid and remove it via the regular endpoint.
    cfg = tc.api("remote_access/config")
    user_id = None
    for u in cfg["users"]:
        if u["uuid"] == uuid:
            user_id = u["id"]
            break
    tc.assert_ne(None, user_id)

    tc.api("remote_access/remove_user", {"id": user_id}, timeout=10)

    # The tracking UUID must be cleared promptly. The retry loop in
    # remove_service_token_user() must terminate on a manual removal.
    tc.wait_for(
        lambda: tc.assert_eq("", _get_service_token_user_uuid(tc)),
        timeout=20,
    )

    # Give the retry loop time to misbehave (it must not re-populate the
    # field). The first backoff is 1 minute; 5 s is well below it.
    time.sleep(5)
    tc.assert_eq("", _get_service_token_user_uuid(tc))


# ---------------------------------------------------------------------------
# Auth-token (non-service-token) registration tests
# ---------------------------------------------------------------------------
#
# These tests verify that enabling remote access via a normal user
# auth-token -- the path taken when an existing warp-charger.com user adds a
# new charger to their account -- goes through the same /api/add_with_token
# endpoint as the service-token flow, but is parameterized with
# is_service_token=false. The two paths share the relay handshake but the
# auth-token one must NOT touch the service_token_user_uuid tracking field,
# because that field is only meaningful for support accounts that have to be
# removed automatically after 24 h.


def _do_auth_token_register(tc: TestContext, *, timeout: float = 15.0) -> str:
    """Register a new charger via /remote_access/register using an auth-token.

    Points the device at the local mock relay, issues the auth-token register
    call and waits for registration_state=Success. The mock returns the
    minimal response shape parse_registration() needs.

    Returns the user_id the relay assigned (taken from the response body), so
    callers can compare it against service_token_user_uuid.
    """
    # Generate a NaCl X25519 key pair that the device will seal the relay-side
    # WireGuard keys and charger name/note against. We hold on to it so we can
    # also verify the management-tunnel keys afterwards (mirrors the pattern in
    # _do_full_registration).
    global _last_registration_nacl_priv, _last_registration_nacl_pub_b64
    nacl_priv = X25519PrivateKey.generate()
    nacl_pub_b64 = base64.b64encode(nacl_priv.public_key().public_bytes_raw()).decode()
    _last_registration_nacl_priv = nacl_priv
    _last_registration_nacl_pub_b64 = nacl_pub_b64

    assigned_user_id = str(uuid_mod.uuid4())
    registration_received = threading.Event()

    def relay_handler(method: str, path: str, body: bytes) -> tuple[int, str]:
        _log_request(method, path, body)
        # The auth-token register path goes to /api/add_with_token (when
        # user_uuid and auth_token are both set in the body). It must NOT use
        # /api/charger/add -- if we observe /api/charger/add, the firmware
        # ignored the auth-token fields and the test is meaningless.
        if "/api/add_with_token" in path or "/api/charger/add" in path:
            registration_received.set()
            return (200, json.dumps({
                "charger_uuid": str(uuid_mod.uuid4()),
                "charger_password": base64.b64encode(os.urandom(16)).decode(),
                # management_pub is required by parse_registration() but we
                # don't drive the WireGuard handshake here; a syntactically
                # valid base64 32-byte X25519 public key is enough.
                "management_pub": base64.b64encode(os.urandom(32)).decode(),
                "user_id": assigned_user_id,
            }))
        # Subsequent periodic management polling (the device enables itself
        # once registration succeeds) must also get a valid response so the
        # connection state machine does not loop with errors.
        if "/api/management" in path:
            return 200, json.dumps({
                "configured_users": [1],
                "configured_users_emails": ["null"],
                "configured_users_uuids": [assigned_user_id],
            })
        return (404, '{"error": "not found"}')

    _server.set_response_fn(relay_handler)

    _point_at_local_relay(tc, enable=False)
    _clear_request_log()

    register_body = {
        "config": _make_config_update(tc),
        "note": "",
        "public_key": nacl_pub_b64,
        # Non-null user_uuid + auth_token selects the /api/add_with_token
        # (auth-token) path in register_urls(); see use_token_path at
        # remote_access.cpp:1345.
        "user_uuid": str(uuid_mod.uuid4()),
        "auth_token": "test-auth-token-" + os.urandom(8).hex(),
    }

    tc.api("remote_access/register", register_body, timeout=10)

    if not registration_received.wait(timeout=timeout):
        raise AssertionError("Device did not send registration request to mock relay")

    tc.wait_for(
        lambda: tc.assert_eq(REG_STATE_SUCCESS, _get_registration_state(tc)["state"]),
        timeout=timeout,
    )

    return assigned_user_id


def test_auth_token_register_enables_remote_access(tc: TestContext) -> None:
    """Enabling remote access via /remote_access/register with a normal
    auth_token must flip enable=true (the register endpoint applies the
    submitted config's enable flag via parse_registration()) and must NOT
    populate service_token_user_uuid.

    The service_token_user_uuid field is only written by the service-token
    branch of register_with_relay() / allow_user_at_relay() (the is_service_token
    argument). The auth-token branch is parameterized with is_service_token=false
    and must leave the tracking field empty, otherwise the 24 h automatic
    removal task would also remove this user's account.

    The invariant is checked both right after registration and after the
    device has had time to run at least one periodic management poll, so a
    bug that lazily populates the field later (for example from the management
    response) would still be caught.
    """
    tc.set_test_timeout(60)

    _clear_service_token_registration(tc)

    assigned_user_id = _do_auth_token_register(tc)

    # The relay's response must have populated a new user in the config.
    cfg = tc.wait_for(lambda: _get_remote_access_config_with_user(tc, assigned_user_id), timeout=10)

    # remote access must be enabled after a successful registration. The
    # config_update we sent inside the register body contains enable=true and
    # parse_registration() writes it back into the live config.
    tc.assert_true(cfg["enable"])

    # The newly-added user must be present (sanity check that the relay
    # response was actually applied, not that we just flipped enable locally).
    tc.assert_eq(1, len(cfg.get("users", [])))
    tc.assert_eq(assigned_user_id, cfg["users"][0]["uuid"])

    # The auth-token branch must NOT populate the service-token tracking
    # fields. Both must stay empty/zero: the user_uuid that came back from the
    # relay belongs to a real user, not to the support account, so it would be
    # a bug if the firmware treated it as a service-token user.
    tc.assert_eq("", _get_service_token_user_uuid(tc))
    tc.assert_eq(0, _get_service_token_timestamp_minutes(tc))

    # The auth-token register path goes straight to /api/add_with_token and
    # must not hit the production-only /api/auth/service_token endpoint that
    # service-token registrations use. If we observed such a request, the
    # firmware took the wrong branch.
    log = _get_request_log()
    service_token_requests = [r for r in log if "/api/auth/service_token" in r["path"]]
    tc.assert_eq(0, len(service_token_requests))

    # The relay must have observed the auth-token registration on the
    # /api/add_with_token endpoint, not /api/charger/add (which is the path
    # used when the client did not supply user_uuid + auth_token).
    add_with_token_requests = [r for r in log if "/api/add_with_token" in r["path"]]
    tc.assert_ge(1, len(add_with_token_requests))

    # /api/charger/add must NOT have been called: that endpoint is used when
    # the client supplies only secret_key/public_key without an auth_token,
    # i.e. a charger-only registration flow that knows nothing about a user
    # account. Using it here would mean the firmware ignored our
    # user_uuid + auth_token fields.
    charger_add_requests = [r for r in log if "/api/charger/add" in r["path"]]
    tc.assert_eq(0, len(charger_add_requests))

    # The body we received must contain the auth_token we submitted so the
    # relay can verify it.
    body = json.loads(add_with_token_requests[0]["body"])
    tc.assert_("token" in body)
    tc.assert_("user_id" in body)

    # The service-token tracking field must stay empty even after the device
    # has had a chance to do some work: wait for at least one periodic
    # management poll to arrive at the mock relay, then re-check both the
    # tracking UUID and the timestamp. This catches any race where the field
    # is populated lazily from a later code path (e.g. a buggy management
    # response handler that copies user_id into the tracking field).
    _wait_for_management_request(tc, timeout=30)
    tc.assert_eq("", _get_service_token_user_uuid(tc))
    tc.assert_eq(0, _get_service_token_timestamp_minutes(tc))


def test_relay_reconciliation_removes_monthly_charge_logs(tc: TestContext) -> None:
    """A user dropped by relay reconciliation no longer receives monthly charge logs."""
    tc.require_modules("charge_tracker")
    tc.set_test_timeout(120)

    _clear_service_token_registration(tc)
    user_uuid = _do_auth_token_register(tc)
    config = _get_remote_access_config_with_user(tc, user_uuid)
    user_id = config["users"][0]["id"]
    _point_at_local_relay(tc, enable=False)

    with ExitStack() as cleanup:
        uploads = [_monthly_charge_log_config(user_id, file_type=file_type) for file_type in (0, 1)]
        tc.override_config(cleanup, "charge_tracker/config", {"remote_upload_configs": uploads}, timeout=5)
        tc.assert_eq(uploads, tc.api("charge_tracker/config")["remote_upload_configs"])

        _server.set_response_fn(_make_response_fn(200, json.dumps({
            "configured_users": [0],
            "configured_users_emails": ["null"],
            "configured_users_uuids": [user_uuid],
        })))
        _point_at_local_relay(tc, enable=True)
        tc.wait_for(lambda: tc.assert_eq([], tc.api("remote_access/config")["users"]), timeout=45)
        tc.assert_eq([], tc.api("charge_tracker/config")["remote_upload_configs"])

        tc.reboot()
        tc.assert_eq([], tc.api("charge_tracker/config")["remote_upload_configs"])


def _get_remote_access_config_with_user(tc: TestContext, user_uuid: str) -> dict:
    """Fetch remote_access/config and assert that ``user_uuid`` is in users[].

    Returns the full config dict so callers can chain more assertions on it
    without re-reading the API.
    """
    cfg = tc.api("remote_access/config")
    for user in cfg.get("users", []):
        if user.get("uuid") == user_uuid:
            return cfg
    raise AssertionError(
        f"User with uuid={user_uuid} not found in remote_access/config users[]"
    )


if __name__ == "__main__":
    run_testsuite(locals())
