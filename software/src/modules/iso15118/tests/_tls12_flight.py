import os
import struct
import time
from dataclasses import dataclass

import _common as common

TLS_ECDHE_ECDSA_WITH_AES_128_CBC_SHA256 = 0xC023


@dataclass
class ServerFlight:
    messages: list[tuple[int, bytes]]
    extensions: dict[int, bytes]
    certificates: list[bytes]


def u24(value: int) -> bytes:
    assert 0 <= value <= 0xFFFFFF
    return value.to_bytes(3, "big")


def read_u24(data: bytes, offset: int) -> int:
    if offset + 3 > len(data):
        raise ValueError("truncated uint24")
    return int.from_bytes(data[offset:offset + 3], "big")


def extension(extension_type: int, data: bytes) -> bytes:
    return struct.pack("!HH", extension_type, len(data)) + data


def client_hello(compression_methods: bytes) -> bytes:
    extensions = [
        extension(10, b"\x00\x02\x00\x17"),  # supported_groups: secp256r1
        extension(11, b"\x01\x00"),          # ec_point_formats: uncompressed
        extension(13, b"\x00\x02\x04\x03"), # signature_algorithms: ecdsa_secp256r1_sha256
    ]
    extension_block = b"".join(extensions)
    body = (
        b"\x03\x03" + os.urandom(32) + b"\x00"
        + b"\x00\x02" + struct.pack("!H", TLS_ECDHE_ECDSA_WITH_AES_128_CBC_SHA256)
        + bytes([len(compression_methods)]) + compression_methods
        + struct.pack("!H", len(extension_block)) + extension_block
    )
    handshake = b"\x01" + u24(len(body)) + body
    return b"\x16\x03\x01" + struct.pack("!H", len(handshake)) + handshake


def recv_exact(sock, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError(f"TLS connection closed after {len(data)} of {size} bytes")
        data.extend(chunk)
    return bytes(data)


def parse_server_hello(body: bytes) -> dict[int, bytes]:
    if len(body) < 38:
        raise ValueError("truncated ServerHello")
    assert body[:2] == b"\x03\x03", body[:2].hex()
    offset = 34
    session_id_len = body[offset]
    offset += 1 + session_id_len
    if offset + 3 > len(body):
        raise ValueError("truncated ServerHello session or cipher suite")
    cipher_suite = int.from_bytes(body[offset:offset + 2], "big")
    assert cipher_suite == TLS_ECDHE_ECDSA_WITH_AES_128_CBC_SHA256, hex(cipher_suite)
    offset += 2
    assert body[offset] == 0, body[offset]
    offset += 1
    if offset == len(body):
        return {}
    if offset + 2 > len(body):
        raise ValueError("truncated ServerHello extensions length")
    total = int.from_bytes(body[offset:offset + 2], "big")
    offset += 2
    assert offset + total == len(body), (offset, total, len(body))
    extensions = {}
    end = offset + total
    while offset < end:
        if offset + 4 > end:
            raise ValueError("truncated ServerHello extension")
        extension_type, length = struct.unpack("!HH", body[offset:offset + 4])
        offset += 4
        if offset + length > end:
            raise ValueError("truncated ServerHello extension data")
        assert extension_type not in extensions, extension_type
        extensions[extension_type] = body[offset:offset + length]
        offset += length
    return extensions


def parse_certificate(body: bytes) -> list[bytes]:
    if len(body) < 3:
        raise ValueError("truncated Certificate message")
    total = read_u24(body, 0)
    assert total == len(body) - 3, (total, len(body))
    certificates = []
    offset = 3
    while offset < len(body):
        length = read_u24(body, offset)
        offset += 3
        if length == 0 or offset + length > len(body):
            raise ValueError("invalid TLS certificate-list entry")
        certificates.append(body[offset:offset + length])
        offset += length
    return certificates


def receive_server_flight(sock) -> ServerFlight:
    messages = []
    handshake_data = bytearray()
    while True:
        header = recv_exact(sock, 5)
        content_type, major, minor, length = struct.unpack("!BBBH", header)
        assert major == 3 and minor <= 3, (major, minor)
        assert length <= 18432, length
        payload = recv_exact(sock, length)
        if content_type == 21:
            alerts = [tuple(payload[i:i + 2]) for i in range(0, len(payload), 2)]
            raise RuntimeError(f"TLS alert before ServerHelloDone: {alerts}")
        if content_type != 22:
            continue
        handshake_data.extend(payload)
        while len(handshake_data) >= 4:
            message_length = read_u24(handshake_data, 1)
            if len(handshake_data) < 4 + message_length:
                break
            message_type = handshake_data[0]
            body = bytes(handshake_data[4:4 + message_length])
            del handshake_data[:4 + message_length]
            messages.append((message_type, body))
            if message_type == 14:
                server_hellos = [item for item in messages if item[0] == 2]
                certificate_messages = [item for item in messages if item[0] == 11]
                assert len(server_hellos) == 1, [item[0] for item in messages]
                assert len(certificate_messages) == 1, [item[0] for item in messages]
                return ServerFlight(
                    messages,
                    parse_server_hello(server_hellos[0][1]),
                    parse_certificate(certificate_messages[0][1]),
                )


def probe(charger: str, iface: str, compression_methods: bytes) -> ServerFlight:
    sock = common.connect_secc(charger, iface)
    try:
        sock.settimeout(30)
        sock.sendall(client_hello(compression_methods))
        return receive_server_flight(sock)
    finally:
        sock.close()
        time.sleep(1)
