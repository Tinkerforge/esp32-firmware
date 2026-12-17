import hashlib
import hmac
import os
import struct
import time
from dataclasses import dataclass

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import _common as common

TLS_STATUS_REQUEST = 5
TLS_STATUS_REQUEST_V2 = 17
TLS_EARLY_DATA = 42


@dataclass
class Tls13ServerFlight:
    server_random: bytes
    server_hello_extensions: dict[int, bytes]
    handshake_messages: list[tuple[int, bytes]]
    certificate_entries: list[tuple[bytes, dict[int, bytes]]]


def read_u24(data, offset):
    if offset + 3 > len(data):
        raise ValueError("truncated uint24")
    return int.from_bytes(data[offset:offset + 3], "big")


def parse_certificate_message(message):
    if len(message) < 8 or message[0] != 11:
        raise ValueError("invalid TLS Certificate message")
    message_length = read_u24(message, 1)
    if message_length != len(message) - 4:
        raise ValueError("invalid TLS Certificate message length")
    context_length = message[4]
    offset = 5 + context_length
    certificate_list_length = read_u24(message, offset)
    offset += 3
    if offset + certificate_list_length != len(message):
        raise ValueError("invalid TLS certificate_list length")

    entries = []
    while offset < len(message):
        certificate_length = read_u24(message, offset)
        offset += 3
        if certificate_length == 0 or offset + certificate_length > len(message):
            raise ValueError("invalid TLS CertificateEntry certificate length")
        certificate = message[offset:offset + certificate_length]
        offset += certificate_length
        if offset + 2 > len(message):
            raise ValueError("truncated TLS CertificateEntry extensions")
        extensions_length = int.from_bytes(message[offset:offset + 2], "big")
        offset += 2
        extensions_end = offset + extensions_length
        if extensions_end > len(message):
            raise ValueError("invalid TLS CertificateEntry extensions length")
        extensions = {}
        while offset < extensions_end:
            if offset + 4 > extensions_end:
                raise ValueError("truncated TLS CertificateEntry extension")
            extension_type = int.from_bytes(message[offset:offset + 2], "big")
            extension_length = int.from_bytes(message[offset + 2:offset + 4], "big")
            offset += 4
            if extension_type in extensions or offset + extension_length > extensions_end:
                raise ValueError("invalid TLS CertificateEntry extension")
            extensions[extension_type] = message[offset:offset + extension_length]
            offset += extension_length
        entries.append((certificate, extensions))
    return entries


def tls_extension(extension_type, data):
    return struct.pack("!HH", extension_type, len(data)) + data


def hkdf_extract(salt, key_material):
    return hmac.new(salt, key_material, hashlib.sha384).digest()


def hkdf_expand(secret, info, length):
    output = b""
    block = b""
    for counter in range(1, (length + 47) // 48 + 1):
        block = hmac.new(secret, block + info + bytes([counter]), hashlib.sha384).digest()
        output += block
    return output[:length]


def hkdf_expand_label(secret, label, context, length):
    full_label = b"tls13 " + label
    info = (struct.pack("!H", length) + bytes([len(full_label)]) + full_label
            + bytes([len(context)]) + context)
    return hkdf_expand(secret, info, length)


def receive_record(sock):
    header = bytearray()
    while len(header) < 5:
        chunk = sock.recv(5 - len(header))
        if not chunk:
            raise ConnectionError("TLS connection closed before record header")
        header.extend(chunk)
    length = int.from_bytes(header[3:5], "big")
    payload = bytearray()
    while len(payload) < length:
        chunk = sock.recv(length - len(payload))
        if not chunk:
            raise ConnectionError("TLS connection closed within record")
        payload.extend(chunk)
    return bytes(header), bytes(payload)


def parse_extension_vector(data, offset):
    if offset + 2 > len(data):
        raise ValueError("truncated TLS extension vector")
    extensions_length = int.from_bytes(data[offset:offset + 2], "big")
    offset += 2
    end = offset + extensions_length
    if end != len(data):
        raise ValueError("invalid TLS extension vector length")
    extensions = {}
    while offset < end:
        if offset + 4 > end:
            raise ValueError("truncated TLS extension")
        extension_type, extension_length = struct.unpack("!HH", data[offset:offset + 4])
        offset += 4
        if extension_type in extensions or offset + extension_length > end:
            raise ValueError("invalid TLS extension")
        extensions[extension_type] = data[offset:offset + extension_length]
        offset += extension_length
    return extensions


def parse_server_hello(server_hello):
    if server_hello[0] != 2 or read_u24(server_hello, 1) != len(server_hello) - 4:
        raise ValueError("invalid ServerHello")
    body = server_hello[4:]
    if body[:2] != b"\x03\x03":
        raise ValueError("invalid ServerHello legacy_version")
    server_random = body[2:34]
    if len(server_random) != 32:
        raise ValueError("invalid ServerHello random")
    offset = 34
    offset += 1 + body[offset]
    if body[offset:offset + 2] != b"\x13\x02" or body[offset + 2] != 0:
        raise ValueError("server did not select TLS_AES_256_GCM_SHA384")
    offset += 3
    extensions = parse_extension_vector(body, offset)
    if extensions.get(43) != b"\x03\x04":
        raise ValueError("server did not select TLS 1.3")
    key_share = extensions.get(51)
    if key_share is None or len(key_share) < 4 or key_share[:2] != b"\x00\x19":
        raise ValueError("server did not select secp521r1")
    key_length = int.from_bytes(key_share[2:4], "big")
    if key_length != len(key_share) - 4:
        raise ValueError("invalid ServerHello key_share")
    return server_random, extensions, key_share[4:]


def status_request_v2():
    ocsp_multi_request = b"\x00\x00\x00\x00"
    item = b"\x02" + struct.pack("!H", len(ocsp_multi_request)) + ocsp_multi_request
    return struct.pack("!H", len(item)) + item


def raw_tls13_client_hello(private_key, request_status=True,
                           request_status_v2=False, request_early_data=False):
    public_key = private_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    key_share = b"\x00\x19" + struct.pack("!H", len(public_key)) + public_key
    extensions = [
        tls_extension(43, b"\x02\x03\x04"),
        tls_extension(10, b"\x00\x02\x00\x19"),
        tls_extension(51, struct.pack("!H", len(key_share)) + key_share),
        tls_extension(13, b"\x00\x02\x06\x03"),
    ]
    if request_status:
        extensions.append(tls_extension(TLS_STATUS_REQUEST, b"\x01\x00\x00\x00\x00"))
    if request_status_v2:
        extensions.append(tls_extension(TLS_STATUS_REQUEST_V2, status_request_v2()))
    if request_early_data:
        extensions.append(tls_extension(TLS_EARLY_DATA, b""))
    extension_block = b"".join(extensions)
    session_id = os.urandom(32)
    body = (b"\x03\x03" + os.urandom(32)
            + bytes([len(session_id)]) + session_id
            + b"\x00\x02\x13\x02\x01\x00"
            + struct.pack("!H", len(extension_block)) + extension_block)
    return b"\x01" + len(body).to_bytes(3, "big") + body


def capture_tls13_server_flight(charger, iface, request_status=True,
                                request_status_v2=False, request_early_data=False):
    private_key = ec.generate_private_key(ec.SECP521R1())
    client_hello = raw_tls13_client_hello(
        private_key, request_status, request_status_v2, request_early_data)
    sock = common.connect_secc(charger, iface)
    try:
        sock.settimeout(30)
        sock.sendall(b"\x16\x03\x01" + struct.pack("!H", len(client_hello)) + client_hello)
        header, server_hello = receive_record(sock)
        if header[0] != 22 or server_hello[0] != 2:
            raise ValueError("first server record is not ServerHello")
        server_random, server_hello_extensions, server_key_share = parse_server_hello(server_hello)
        server_public = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP521R1(), server_key_share)
        shared_secret = private_key.exchange(ec.ECDH(), server_public)

        zero = bytes(48)
        early_secret = hkdf_extract(zero, zero)
        empty_hash = hashlib.sha384(b"").digest()
        derived_secret = hkdf_expand_label(early_secret, b"derived", empty_hash, 48)
        handshake_secret = hkdf_extract(derived_secret, shared_secret)
        transcript_hash = hashlib.sha384(client_hello + server_hello).digest()
        traffic_secret = hkdf_expand_label(
            handshake_secret, b"s hs traffic", transcript_hash, 48)
        key = hkdf_expand_label(traffic_secret, b"key", b"", 32)
        iv = hkdf_expand_label(traffic_secret, b"iv", b"", 12)

        handshake_data = bytearray()
        handshake_messages = []
        sequence = 0
        while True:
            header, ciphertext = receive_record(sock)
            if header[0] == 20:  # Compatibility ChangeCipherSpec.
                continue
            if header[0] != 23:
                raise ValueError(f"unexpected encrypted record type {header[0]}")
            nonce = bytearray(iv)
            encoded_sequence = sequence.to_bytes(12, "big")
            for index in range(12):
                nonce[index] ^= encoded_sequence[index]
            plaintext = AESGCM(key).decrypt(bytes(nonce), ciphertext, header)
            sequence += 1
            while plaintext and plaintext[-1] == 0:
                plaintext = plaintext[:-1]
            if not plaintext or plaintext[-1] != 22:
                raise ValueError("encrypted server record is not a handshake record")
            handshake_data.extend(plaintext[:-1])
            offset = 0
            while len(handshake_data) - offset >= 4:
                message_length = read_u24(handshake_data, offset + 1)
                end = offset + 4 + message_length
                if end > len(handshake_data):
                    break
                message = bytes(handshake_data[offset:end])
                message_type = message[0]
                handshake_messages.append((message_type, message))
                if message_type == 11:
                    return Tls13ServerFlight(
                        server_random,
                        server_hello_extensions,
                        handshake_messages,
                        parse_certificate_message(message),
                    )
                offset = end
            if offset:
                del handshake_data[:offset]
    finally:
        sock.close()
        time.sleep(1)


def capture_tls13_server_random(charger, iface):
    private_key = ec.generate_private_key(ec.SECP521R1())
    client_hello = raw_tls13_client_hello(private_key, request_status=False)
    sock = common.connect_secc(charger, iface)
    try:
        sock.settimeout(30)
        sock.sendall(b"\x16\x03\x01" + struct.pack("!H", len(client_hello)) + client_hello)
        header, server_hello = receive_record(sock)
        if header[0] != 22 or server_hello[0] != 2:
            raise ValueError("first server record is not ServerHello")
        server_random, _, _ = parse_server_hello(server_hello)
        return server_random
    finally:
        sock.close()
        time.sleep(0.2)
