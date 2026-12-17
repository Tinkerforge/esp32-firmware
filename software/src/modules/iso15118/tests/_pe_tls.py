#!/usr/bin/env python3
"""Run the key store provider and ISOTLS on loopback with independent PE and OEM test roots."""
from datetime import timedelta
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile

from _vehicle_certificate import EKU, NOW, ec, evccid, hashes, issue, name, pem, serialization, write_key

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools/evsim'))
from vehicle_tls import vehicle_context


def build_server(build):
    def source(path):
        return '\n'.join(line for line in Path(path).read_text().splitlines()
                         if not line.startswith(('#include', '#pragma once')))

    store = source('../../key_store/key_store.cpp')
    def part(start, end, text=store):
        pos = text.index(start)
        return text[pos:text.index(end, pos)]

    src = [part('struct KeyStoreStatus {', 'class KeyStore final', source('../../key_store/key_store.h')),
           part('#define MAX_REQUEST_LENGTH', 'class FactoryFS'),
           part('static void sha256(', 'static Status load_key('), part('static Status write_pem(', 'static Status create_csr('),
           part('static int read_chain_certificate(', 'static bool parse_pem_certificate('),
           source('../pe_credential_provider.cpp')]
    (build / 'provider.inc').write_text('\n'.join(src).replace('0, // skip_signature_verification', ''))
    header = source('../isotls.h')
    (build / 'tls.inc').write_text(header + '\n' + source('../credential_provider.cpp') + '\n' + '\n'.join(
        source('../isotls/isotls' + suffix + '.cpp') for suffix in ('_cert_store', '_iso2', '_iso20', '_policy', '', '_verification')
    ).replace('1,    // skip_signature_verification', ''))
    platform = Path('_vehicle_verification_host.h').read_text()
    (build / 'rtos.inc').write_text(platform[platform.index('using BaseType_t'):platform.index('class ISOTLS')])
    lib = build / 'mbedtls/library'
    server = build / 'pe-server'
    subprocess.run(['g++', '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror', '-I', build, '-I', build / 'mbedtls/include',
                    '-I', '../isotls', '-I', '../../..', '-o', server, '-x', 'c++', '_pe_tls_server.cpp.inc',
                    '../isotls/vehicle_certificate.cpp', '-x', 'none', lib / 'libmbedtls.a', lib / 'libmbedx509.a',
                    lib / 'libmbedcrypto.a'], check=True)
    return server


def chain(role, *, expired_root=False, eku=None):
    keys = [ec.generate_private_key(ec.SECP521R1()) for _ in range(4)]
    pe = role == 'PE'
    names = [name(role + ' root', None), name('Sub1', [role]), name('Sub2', [role]),
             name('DETINP' + '1'.zfill(32) if pe else evccid(), [role])]
    certs = [issue(names[i], keys[i], names[max(0, i - 1)], keys[max(0, i - 1)], source=None,
                   ca=True, path_length=2 - i, expired=expired_root and i == 0) for i in range(3)]
    certs.append(issue(names[3], keys[3], names[2], keys[2], source=None,
                        eku=[eku or (EKU.SERVER_AUTH if pe else EKU.CLIENT_AUTH)]))
    return certs[::-1], keys[-1]


def stored(certs):
    result = bytearray()
    for cert in certs:
        der = cert.public_bytes(serialization.Encoding.DER)
        result.extend(len(der).to_bytes(2, 'big') + der)
    return result


def run(server, path):
    pe, key = chain('PE')
    ev, ev_key = chain('EV')
    other, other_key = chain('EV')
    old, old_key = chain('EV', expired_root=True)
    pin = pe[-1].fingerprint(hashes.SHA256()).hex()
    (path / 'pe').write_bytes(stored(pe))
    (path / 'certs').mkdir()
    (path / 'private_keys').mkdir()
    (path / 'certs/v2gRootCACert.pem').write_bytes(pem(pe[-1]))
    (path / 'certs/vehicleCertChain.pem').write_bytes(b''.join(map(pem, ev[:-1])))
    (path / 'private_keys/oemLeafPassword.txt').write_text('test-only')
    (path / 'private_keys/vehicleLeaf.key').write_bytes(ev_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.BestAvailableEncryption(b'test-only')))
    for label, certs, private in [('other', other, other_key), ('expired', old, old_key)]:
        (path / label).write_bytes(b''.join(map(pem, certs[:-1])))
        write_key(path / (label + '.key'), private)

    def write_der(k):
        (path / 'key').write_bytes(k.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.TraditionalOpenSSL,
                                                  serialization.NoEncryption()))
    write_der(key)
    (path / 'oem').write_bytes(pem(ev[-1]))
    def rejected(label, fingerprint=pin, clock=0):
        result = subprocess.run([server, fingerprint, str(clock), '0'], cwd=path, capture_output=True, timeout=5)
        assert result.returncode == 2, (label, result)
        print('PASS reject', label)

    rejected('untrusted PE root', '0' * 64)
    rejected('clock unavailable', clock=1)
    rejected('expired chain', clock=int((NOW + timedelta(days=32)).timestamp()))
    wrong_usage, wrong_key = chain('PE', eku=EKU.CLIENT_AUTH)
    (path / 'pe').write_bytes(stored(wrong_usage))
    write_der(wrong_key)
    rejected('PE leaf without server authentication', wrong_usage[-1].fingerprint(hashes.SHA256()).hex())
    write_der(key)
    (path / 'pe').write_bytes(stored(pe)[:-1])
    rejected('truncated root')
    (path / 'pe').write_bytes(stored(pe) + b'\x00')
    rejected('trailing byte')
    (path / 'pe').write_bytes(stored([pe[0], other[1], *pe[2:]]))
    rejected('wrong intermediate')
    (path / 'pe').write_bytes(stored(pe))
    write_der(ev_key)
    rejected('wrong local private key')
    write_der(key)
    (path / 'oem').write_bytes(b'')
    rejected('no OEM roots')
    (path / 'oem').write_bytes(pem(ev[-1]) + pem(old[-1]))

    cases = [('vehicle', True), ('legacy', False), ('other', False), ('expired', False), ('none', False), ('vehicle', True)]
    with subprocess.Popen([server, pin, '0', str(len(cases))], cwd=path, stdout=subprocess.PIPE, text=True) as proc:
        try:
            port = int(proc.stdout.readline())
            for label, expected in cases:
                if label == 'vehicle':
                    ctx = vehicle_context(path)
                else:
                    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    ctx.check_hostname = False
                    ctx.load_verify_locations(cadata=pem(pe[-1]).decode())
                    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_2 if label == 'legacy' else ssl.TLSVersion.TLSv1_3
                    ctx.set_ecdh_curve('secp521r1')
                    if label in ('other', 'expired'):
                        ctx.load_cert_chain(path / label, path / (label + '.key'))
                try:
                    with socket.create_connection(('::1', port), timeout=5) as raw, ctx.wrap_socket(raw) as tls:
                        assert tls.getpeercert(binary_form=True) == pe[0].public_bytes(serialization.Encoding.DER)
                        if hasattr(tls, 'get_unverified_chain'):
                            assert tls.get_unverified_chain() == [c.public_bytes(serialization.Encoding.DER) for c in pe[:-1]]
                        tls.sendall(b'ping')
                        ok = tls.recv(4) == b'pong'
                        if ok:
                            assert not tls.session_reused and not tls.session.has_ticket
                except (ssl.SSLError, ConnectionError):
                    ok = False
                assert ok == expected, label
                result = proc.stdout.readline().strip()
                want = 'LEGACY_REJECT' if label == 'legacy' else ('ACCEPT' if expected else 'REJECT')
                assert result == want, (label, result)
                print('PASS PE-only', label, 'accepted' if ok else 'rejected')
            assert proc.wait(timeout=5) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        run(build_server(Path(sys.argv[1]).resolve()), Path(tmp))
