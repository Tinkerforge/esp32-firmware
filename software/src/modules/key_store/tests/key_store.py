#!/usr/bin/env -S uv run --group tests --script

# KEY_STORE_TEST_UID selects a disposable controller. Both keys and the rollback image are erased.

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError


from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import TestContext, run_testsuite

TEST_CA_PREFIX = "key_store test "
TEST_CERT_ID = 7
PE_SUBJECT = {"country": "DE", "organization": "Test Org", "common_name": "ZZTSTP00000000000000000000000000000001", "domain_component": "PE"}
NONCE = "1796997000.28a2b4121033b3cf.9337a95d3a7becfd221ec1685cd6a78d"


def put(tc, path, payload, timeout=120):
    result = tc.api(path, payload, timeout=timeout)
    return json.loads(result) if result else None


def expect_error(tc, path, payload, status, message=None):
    try:
        tc.api(path, payload)
    except HTTPError as error:
        tc.assert_eq(status, error.code)
        if message is not None:
            tc.assert_contains(message, str(error))
    else:
        tc.fail(f"{path} unexpectedly accepted the request")


def pem(cert):
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def public_key_sha256(key):
    der = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()


def signature_hash(key):
    return hashes.SHA384() if key.curve.key_size <= 384 else hashes.SHA512()


class CA:
    def __init__(self, name, curve, issuer=None, md=None):
        self.key = ec.generate_private_key(curve)
        self.name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, TEST_CA_PREFIX + name)])
        signer = issuer or self
        self.cert = signer._build(self.name, self.key.public_key(), ca=True).sign(signer.key, md or signature_hash(signer.key))

    def _build(self, subject, public_key, ca, days=365, not_before=None):
        not_before = not_before or datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=1)
        builder = (x509.CertificateBuilder()
                   .subject_name(subject)
                   .issuer_name(self.name)
                   .public_key(public_key)
                   .serial_number(x509.random_serial_number())
                   .not_valid_before(not_before)
                   .not_valid_after(not_before + timedelta(days=days))
                   .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
        if ca:
            builder = builder.add_extension(x509.KeyUsage(
                digital_signature=False, content_commitment=False, key_encipherment=False, data_encipherment=False,
                key_agreement=False, key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
        return builder

    def issue(self, csr_or_key, common_name, md=None, **kwargs):
        public_key = csr_or_key.public_key()
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
        return self._build(subject, public_key, ca=False, **kwargs).sign(self.key, md or signature_hash(self.key))


class PKI:
    def __init__(self, curve, levels):
        self.root = CA("root", curve)
        self.cas = [self.root]
        for i in range(levels):
            self.cas.append(CA(f"sub {i + 1}", curve, self.cas[-1]))
        self.issuer = self.cas[-1]

    def chain(self):
        return [pem(ca.cert) for ca in reversed(self.cas[1:])]

    def install_request(self, slot, leaf):
        return {"slot": slot, "certificate": pem(leaf), "chain": self.chain(), "root": pem(self.root.cert)}


device_pki = None
pe_pki = None

# None if the other firmware partition was already erased before the tests.
first_key_error = None


# Returns False if there was nothing to erase.
def erase_other_firmware(tc):
    result = tc.http_request("GET", "/firmware_update/erase_other", timeout=120).decode()
    return "already erased" not in result


def generate(tc, slot, subject=None, force=True):
    payload = {"slot": slot, "force": force}
    if subject is not None:
        payload["subject"] = subject
    csr = x509.load_pem_x509_csr(put(tc, "key_store/generate", payload)["csr"].encode())
    tc.assert_(csr.is_signature_valid)
    return csr


def read_details(tc):
    details = tc.api("key_store/details")
    flags = {name: {k: slot[k] for k in ("key", "certificate")} for name, slot in details.items()}
    tc.assert_eq(flags, tc.api("key_store/state"))
    pe = details["pe"]
    installed = pe["key"] and pe["certificate"]
    request = tc.api("key_store/pe_request_state")
    tc.assert_eq(pe["common_name"] if installed else "", request["pe_id"])
    tc.assert_eq(int(datetime.fromisoformat(pe["not_after"]).timestamp()) // 60 if installed else 0, request["not_after"])
    return details


def suite_setup(tc: TestContext):
    global device_pki, pe_pki

    uid = os.environ.get("KEY_STORE_TEST_UID")
    if not uid or tc.api("info/name")["uid"] != uid:
        tc.skip("Set KEY_STORE_TEST_UID to the disposable controller's UID")
    if tc.api("debug_report")["env"] != "warp4_key_store_anyroot":
        tc.skip("Requires warp4_key_store_anyroot")
    if tc.api("key_store/config")["server_url"]:
        tc.skip("Disable the key server on the test controller")

    try:
        state = tc.api("key_store/details")
    except HTTPError:
        tc.skip("Firmware has no key store")

    for slot in ("device", "pe"):
        entry = state[slot]
        if (entry["key"] or entry["certificate"] or entry["fingerprint_sha256"]) and not (
                entry["key"] and entry["certificate"] and entry["issuer_common_name"].startswith(TEST_CA_PREFIX)):
            tc.skip(f"Slot {slot} contains an identity not verified as a test pair")

    try:
        tc.api("key_store/generate", {"slot": "unknown"})
    except HTTPError as error:
        if error.code != 400:
            tc.skip("Firmware has no key generation API")
    else:
        tc.fail("Expected an invalid slot error")

    device_pki = PKI(ec.SECP384R1(), 1)
    pe_pki = PKI(ec.SECP521R1(), 2)

    # Later tests recreate the first key, which requires an empty rollback slot.
    global first_key_error

    tc.api("key_store/erase_protected", {})

    try:
        tc.api("key_store/generate", {"slot": "device"})
        error = ""
    except HTTPError as e:
        error = f"{e.code} {e}"

    if erase_other_firmware(tc):
        first_key_error = error
    else:
        tc.assert_eq("", error)


def test_generate_device_key(tc: TestContext):
    csr = generate(tc, "device")
    tc.assert_eq("secp384r1", csr.public_key().curve.name)
    tc.assert_eq("sha384", csr.signature_hash_algorithm.name)

    uid = tc.api("info/name")["uid"]
    tc.assert_eq(f"CN={uid}", csr.subject.rfc4514_string())

    state = read_details(tc)["device"]
    tc.assert_(state["key"])
    tc.assert_(not state["certificate"])
    tc.assert_eq(public_key_sha256(csr.public_key()), state["public_key_sha256"])
    tc.assert_eq(f"CN={uid}", state["csr_subject"])
    tc.assert_eq("", state["fingerprint_sha256"])


def test_first_key_needs_erased_other_firmware(tc: TestContext):
    if first_key_error is None:
        tc.skip("The other firmware partition was already erased")

    tc.assert_contains("409", first_key_error)
    tc.assert_contains("other firmware partition", first_key_error)


def test_generate_keeps_existing_key(tc: TestContext):
    csr = generate(tc, "device")
    expect_error(tc, "key_store/generate", {"slot": "device"}, 409, "already has a key")
    expect_error(tc, "key_store/generate", {"slot": "device", "force": False}, 409)
    tc.assert_eq(public_key_sha256(csr.public_key()), read_details(tc)["device"]["public_key_sha256"])


def test_csr_of_existing_key(tc: TestContext):
    first = generate(tc, "device")
    second = x509.load_pem_x509_csr(put(tc, "key_store/csr", {"slot": "device"})["csr"].encode())
    tc.assert_(second.is_signature_valid)
    tc.assert_eq(public_key_sha256(first.public_key()), public_key_sha256(second.public_key()))
    tc.assert_eq(first.subject, second.subject)


def test_invalid_requests(tc: TestContext):
    expect_error(tc, "key_store/generate", {"slot": "other"}, 400, "slot")
    expect_error(tc, "key_store/generate", {}, 400, "slot")
    expect_error(tc, "key_store/csr", {"slot": 1}, 400, "slot")
    expect_error(tc, "key_store/install", [], 400)

    for subject in ({"organization": "Test Org"}, {"common_name": ""}, {"common_name": "a,b"}, {"common_name": "a=b"},
                    {"common_name": "x" * 65}, {"common_name": 1}, {"common_name": "ok", "organization": "a+b"},
                    {"common_name": "ok", "country": "DEU"}, {"common_name": "ok", "country": "de"}):
        expect_error(tc, "key_store/generate", {"slot": "pe", "force": True, "subject": subject}, 400, "subject")


def test_install_device_chain(tc: TestContext):
    csr = generate(tc, "device")
    leaf = device_pki.issuer.issue(csr, "device under test")
    put(tc, "key_store/install", device_pki.install_request("device", leaf))

    state = read_details(tc)["device"]
    tc.assert_(state["certificate"])
    tc.assert_eq("device under test", state["common_name"])
    tc.assert_eq(TEST_CA_PREFIX + "sub 1", state["issuer_common_name"])
    serial = format(leaf.serial_number, "X")
    tc.assert_eq("0" * (len(serial) % 2) + serial, state["serial"])
    tc.assert_eq(leaf.fingerprint(hashes.SHA256()).hex(), state["fingerprint_sha256"])
    tc.assert_eq(device_pki.root.cert.fingerprint(hashes.SHA256()).hex(), state["root_fingerprint_sha256"])
    tc.assert_eq(leaf.not_valid_before_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), state["not_before"])
    tc.assert_eq(leaf.not_valid_after_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), state["not_after"])


def test_install_rejects_bad_chains(tc: TestContext):
    csr = generate(tc, "device")
    good = device_pki.issuer.issue(csr, "device under test")

    other_key = ec.generate_private_key(ec.SECP384R1())
    wrong_key = device_pki.install_request("device", device_pki.issuer.issue(other_key, "other"))
    expect_error(tc, "key_store/install", wrong_key, 400, "does not belong to the key")

    other_pki = PKI(ec.SECP384R1(), 1)
    wrong_root = device_pki.install_request("device", good)
    wrong_root["root"] = pem(other_pki.root.cert)
    expect_error(tc, "key_store/install", wrong_root, 400, "not valid")

    missing_intermediate = device_pki.install_request("device", good)
    missing_intermediate["chain"] = []
    expect_error(tc, "key_store/install", missing_intermediate, 400, "not valid")

    weak_hash = device_pki.install_request("device", device_pki.issuer.issue(csr, "weak hash", md=hashes.SHA256()))
    expect_error(tc, "key_store/install", weak_hash, 400, "not valid")

    small_pki = PKI(ec.SECP256R1(), 1)
    small_ca = small_pki.install_request("device", small_pki.issuer.issue(csr, "small ca", md=hashes.SHA384()))
    expect_error(tc, "key_store/install", small_ca, 400, "not valid")

    two_in_one = device_pki.install_request("device", good)
    two_in_one["certificate"] += pem(device_pki.issuer.cert)
    expect_error(tc, "key_store/install", two_in_one, 400, "number of certificates")

    for field in ("certificate", "root"):
        broken = device_pki.install_request("device", good)
        broken[field] = "not a certificate"
        expect_error(tc, "key_store/install", broken, 400, field)

    wrong_slot = device_pki.install_request("pe", good)
    try:
        tc.api("key_store/install", wrong_slot)
    except HTTPError as error:
        tc.assert_in((400, 404), error.code)
    else:
        tc.fail("Chain was installed in the wrong slot")

    tc.assert_(not tc.api("key_store/state")["device"]["certificate"])

    tc.wait_for_clock_synced()

    expired = device_pki.issuer.issue(csr, "expired", days=1, not_before=datetime.now(timezone.utc) - timedelta(days=10))
    expect_error(tc, "key_store/install", device_pki.install_request("device", expired), 400, "expired")

    future = device_pki.issuer.issue(csr, "future", not_before=datetime.now(timezone.utc) + timedelta(days=10))
    expect_error(tc, "key_store/install", device_pki.install_request("device", future), 400, "not valid yet")

    tc.assert_(not tc.api("key_store/state")["device"]["certificate"])


def test_pe_key_and_request(tc: TestContext):
    device_csr = generate(tc, "device")
    device_leaf = device_pki.issuer.issue(device_csr, "device under test")

    pe_csr = generate(tc, "pe", PE_SUBJECT)
    tc.assert_eq("secp521r1", pe_csr.public_key().curve.name)
    tc.assert_eq("sha512", pe_csr.signature_hash_algorithm.name)

    for oid, key in ((NameOID.COUNTRY_NAME, "country"), (NameOID.ORGANIZATION_NAME, "organization"),
                     (NameOID.COMMON_NAME, "common_name"), (NameOID.DOMAIN_COMPONENT, "domain_component")):
        tc.assert_eq([PE_SUBJECT[key]], [attribute.value for attribute in pe_csr.subject.get_attributes_for_oid(oid)])

    tc.assert_eq([NameOID.COUNTRY_NAME, NameOID.ORGANIZATION_NAME, NameOID.COMMON_NAME, NameOID.DOMAIN_COMPONENT],
                 [attribute.oid for attribute in pe_csr.subject])

    expect_error(tc, "key_store/pe_request", {"nonce": NONCE}, 404, "No device certificate")

    put(tc, "key_store/install", device_pki.install_request("device", device_leaf))

    for body in ({}, {"nonce": ""}, {"nonce": "a b"}, {"nonce": "x" * 65}, {"nonce": 1}):
        expect_error(tc, "key_store/pe_request", body, 400, "nonce")

    request = put(tc, "key_store/pe_request", {"nonce": NONCE})
    tc.assert_eq(sorted(["certificate", "payload", "signature"]), sorted(request.keys()))

    certificate = x509.load_pem_x509_certificate(request["certificate"].encode())
    tc.assert_eq(device_leaf, certificate)

    payload_bytes = base64.b64decode(request["payload"], validate=True)
    certificate.public_key().verify(base64.b64decode(request["signature"], validate=True), payload_bytes, ec.ECDSA(hashes.SHA384()))

    payload = json.loads(payload_bytes)
    tc.assert_eq(sorted(["purpose", "esp_uid", "csr", "firmware_version", "nonce"]), sorted(payload.keys()))
    tc.assert_eq("pe-certificate", payload["purpose"])
    tc.assert_eq(NONCE, payload["nonce"])
    tc.assert_eq(tc.api("info/name")["uid"], payload["esp_uid"])
    tc.assert_eq(tc.api("info/version")["firmware"], payload["firmware_version"])

    request_csr = x509.load_pem_x509_csr(payload["csr"].encode())
    tc.assert_(request_csr.is_signature_valid)
    tc.assert_eq(public_key_sha256(pe_csr.public_key()), public_key_sha256(request_csr.public_key()))
    tc.assert_eq(pe_csr.subject, request_csr.subject)

    pe_leaf = pe_pki.issuer.issue(pe_csr, PE_SUBJECT["common_name"])
    put(tc, "key_store/install", pe_pki.install_request("pe", pe_leaf))

    state = read_details(tc)["pe"]
    tc.assert_(state["certificate"])
    tc.assert_eq(PE_SUBJECT["common_name"], state["common_name"])
    tc.assert_eq(pe_leaf.fingerprint(hashes.SHA256()).hex(), state["fingerprint_sha256"])
    tc.assert_eq(pe_pki.root.cert.fingerprint(hashes.SHA256()).hex(), state["root_fingerprint_sha256"])


def test_new_key_removes_certificate(tc: TestContext):
    csr = generate(tc, "device")
    put(tc, "key_store/install", device_pki.install_request("device", device_pki.issuer.issue(csr, "device under test")))
    tc.assert_(tc.api("key_store/state")["device"]["certificate"])

    generate(tc, "device")
    tc.assert_(not tc.api("key_store/state")["device"]["certificate"])


def test_state_survives_reboot_and_factory_reset(tc: TestContext):
    device_csr = generate(tc, "device")
    put(tc, "key_store/install", device_pki.install_request("device", device_pki.issuer.issue(device_csr, "device under test")))
    pe_csr = generate(tc, "pe", PE_SUBJECT)
    put(tc, "key_store/install", pe_pki.install_request("pe", pe_pki.issuer.issue(pe_csr, PE_SUBJECT["common_name"])))
    before = read_details(tc)
    tc.assert_(before["device"]["certificate"] and before["pe"]["certificate"])

    tc.reboot()
    tc.assert_eq(before, read_details(tc))

    tc.api("factory_reset", {"do_i_know_what_i_am_doing": True})
    tc.wait_for_reboot(30)
    tc.assert_eq(before, read_details(tc))

    request = put(tc, "key_store/pe_request", {"nonce": NONCE})
    certificate = x509.load_pem_x509_certificate(request["certificate"].encode())
    certificate.public_key().verify(base64.b64decode(request["signature"]), base64.b64decode(request["payload"]), ec.ECDSA(hashes.SHA384()))


def read_factorydata(tc):
    table = Path(__file__).parents[4] / "default_16MB_secure.csv"
    offset, size = next((int(fields[3], 16), int(fields[4], 16)) for fields in
                        ([field.strip() for field in line.split(",")] for line in table.read_text().splitlines())
                        if fields[0] == "factorydata")

    with tempfile.TemporaryDirectory(prefix="key-store-") as directory:
        path = Path(directory) / "factorydata.bin"

        # Resets the device before and after reading.
        subprocess.run([sys.executable, "-m", "esptool", "--port", tc._serial_port, "--baud", "460800",
                        "read-flash", hex(offset), hex(size), str(path)], check=True, capture_output=True)
        tc.wait_for_reboot(6.5)

        return path.read_bytes()


def find_private_key(dump, curve, public_key_hash):
    # SEC1 ECPrivateKey: version 1, then the private key as octet string
    length = (curve.key_size + 7) // 8
    marker = bytes([0x02, 0x01, 0x01, 0x04, length])
    offset = dump.find(marker)

    while offset >= 0:
        private_key = dump[offset + len(marker):offset + len(marker) + length]

        try:
            if public_key_sha256(ec.derive_private_key(int.from_bytes(private_key, "big"), curve).public_key()) == public_key_hash:
                return private_key
        except ValueError:
            pass

        offset = dump.find(marker, offset + 1)

    return None


def test_erased_key_is_gone_from_flash(tc: TestContext):
    if tc._serial_port is None:
        tc.skip("Serial port required to read the flash")

    try:
        if tc.api("esp32/security_info")["data_encrypted"]:
            tc.skip("Flash is encrypted")
    except HTTPError:
        pass

    device_csr = generate(tc, "device")
    put(tc, "key_store/install", device_pki.install_request("device", device_pki.issuer.issue(device_csr, "device under test")))
    device_with_certificate = read_details(tc)["device"]

    first_csr = generate(tc, "pe", PE_SUBJECT)
    first_key = find_private_key(read_factorydata(tc), ec.SECP521R1(), public_key_sha256(first_csr.public_key()))
    tc.assert_(first_key is not None)

    second_csr = generate(tc, "pe", PE_SUBJECT)
    put(tc, "key_store/install", pe_pki.install_request("pe", pe_pki.issuer.issue(second_csr, PE_SUBJECT["common_name"])))
    with_certificate = read_details(tc)["pe"]

    dump = read_factorydata(tc)
    second_key = find_private_key(dump, ec.SECP521R1(), public_key_sha256(second_csr.public_key()))
    device_key = find_private_key(dump, ec.SECP384R1(), public_key_sha256(device_csr.public_key()))
    tc.assert_(second_key is not None)
    tc.assert_(device_key is not None)
    tc.assert_(first_key not in dump)

    tc.api("key_store/erase_protected", {})

    state = read_details(tc)

    for slot, before in (("pe", with_certificate), ("device", device_with_certificate)):
        tc.assert_(not state[slot]["key"])
        tc.assert_eq("", state[slot]["public_key_sha256"])
        tc.assert_(state[slot]["certificate"])
        tc.assert_eq(before["fingerprint_sha256"], state[slot]["fingerprint_sha256"])

    dump = read_factorydata(tc)
    tc.assert_(second_key not in dump)
    tc.assert_(device_key not in dump)
    tc.assert_eq(state, read_details(tc))

    expect_error(tc, "key_store/pe_request", {"nonce": NONCE}, 404, "No key in this slot")
    expect_error(tc, "key_store/csr", {"slot": "pe"}, 404, "No key in this slot")
    expect_error(tc, "key_store/csr", {"slot": "device"}, 404, "No key in this slot")


class FakeKeyServer:
    def __init__(self):
        self.requests = []
        self.pending = False
        self.status = 200
        self.leaf = None
        self.error = None
        self.nonce = NONCE
        self.issued_nonces = []

    def handle(self, method, path, body):
        try:
            request = json.loads(body)
            certificate = x509.load_pem_x509_certificate(request["certificate"].encode())
            payload_bytes = base64.b64decode(request["payload"], validate=True)
            certificate.public_key().verify(base64.b64decode(request["signature"], validate=True), payload_bytes, ec.ECDSA(hashes.SHA384()))
            payload = json.loads(payload_bytes)
            self.requests.append((method, path, payload["purpose"], payload["esp_uid"], certificate.fingerprint(hashes.SHA256()).hex()))

            if self.status != 200:
                return self.status, json.dumps({"error": "test"})

            if path == "/v1/pe-subject":
                if "nonce" in payload:
                    raise ValueError("subject request has a nonce")

                answer = {"environment": "test", "pe_subject": PE_SUBJECT}

                if self.nonce is not None:
                    nonce = f"{self.nonce}{len(self.issued_nonces)}"
                    self.issued_nonces.append(nonce)
                    answer["nonce"] = nonce

                return 200, json.dumps(answer)

            if payload.get("nonce") != self.issued_nonces[-1]:
                raise ValueError(f"nonce {payload.get('nonce')} was not issued last")

            csr = x509.load_pem_x509_csr(payload["csr"].encode())

            if not csr.is_signature_valid:
                raise ValueError("CSR signature is invalid")

            if self.pending:
                return 200, json.dumps({"environment": "test", "state": "pending"})

            self.leaf = pe_pki.issuer.issue(csr, PE_SUBJECT["common_name"])
            return 200, json.dumps({"environment": "test", "state": "issued", **pe_pki.install_request("pe", self.leaf)})
        except Exception as e:
            self.error = e
            return 500, ""


def request_pe_certificate(tc, expected_state):
    tc.api("key_store/request_pe_certificate", None)

    def check():
        state = tc.api("key_store/pe_request_state")
        tc.assert_ne(1, state["state"])
        return state

    state = tc.wait_for(check, timeout=60, poll_delay=0.5)
    tc.assert_eq(expected_state, state["state"])
    return state


def event_log(tc):
    return tc.http_request("GET", "/event_log").decode("utf-8", errors="replace")


def test_charger_requests_pe_certificate(tc: TestContext):
    PENDING, ISSUED, FAILED = 2, 3, 4

    tc.api("key_store/erase_protected", {})

    with ExitStack() as cleanup:
        original_config = tc.api("key_store/config")
        cleanup.callback(tc.api, "key_store/config_update", original_config)

        tc.api("key_store/config_update", {"server_url": "", "cert_id": -1})
        expect_error(tc, "key_store/request_pe_certificate", None, 400, "No key server configured")

        server = tc.create_test_https_server(TEST_CERT_ID, "key-store-test", cleanup=cleanup)
        fake = FakeKeyServer()
        server.set_response_fn(fake.handle)

        expect_error(tc, "key_store/config_update", {"server_url": "http://example.com", "cert_id": -1}, 400, "HTTPS")
        tc.api("key_store/config_update", {"server_url": server.url, "cert_id": TEST_CERT_ID})
        expect_error(tc, "key_store/request_pe_certificate", None, 400, "No device certificate")
        state = tc.api("key_store/pe_request_state")
        tc.assert_eq((FAILED, True), (state["state"], state["contact_support"]))

        device_csr = generate(tc, "device")
        device_leaf = device_pki.issuer.issue(device_csr, "device under test")
        put(tc, "key_store/install", device_pki.install_request("device", device_leaf))
        device_fingerprint = device_leaf.fingerprint(hashes.SHA256()).hex()
        uid = tc.api("info/name")["uid"]
        subject_request = ("POST", "/v1/pe-subject", "pe-subject", uid, device_fingerprint)
        certificate_request = ("POST", "/v1/pe-certificate", "pe-certificate", uid, device_fingerprint)

        fake.pending = True
        tc.assert_eq(False, request_pe_certificate(tc, PENDING)["contact_support"])
        tc.assert_contains("ISO 15118-20 certificate was requested but is not issued yet", event_log(tc))
        tc.assert_eq(None, fake.error)
        tc.assert_eq([subject_request, certificate_request], fake.requests)

        state = read_details(tc)["pe"]
        tc.assert_(state["key"])
        tc.assert_(not state["certificate"])
        tc.assert_eq("C=DE,O=Test Org,CN=ZZTSTP00000000000000000000000000000001,DC=PE", state["csr_subject"])
        public_key_hash = state["public_key_sha256"]

        # A retry needs a fresh nonce for the same key.
        fake.pending = False
        fake.requests = []
        request_pe_certificate(tc, ISSUED)
        tc.assert_eq(None, fake.error)
        tc.assert_eq([subject_request, certificate_request], fake.requests)
        tc.assert_eq(2, len(set(fake.issued_nonces)))

        state = read_details(tc)["pe"]
        tc.assert_(state["certificate"])
        tc.assert_eq(public_key_hash, state["public_key_sha256"])
        tc.assert_eq(public_key_sha256(fake.leaf.public_key()), public_key_hash)
        tc.assert_eq(fake.leaf.fingerprint(hashes.SHA256()).hex(), state["fingerprint_sha256"])

        for status, message, contact_support in ((400, "refused", True), (403, "does not accept", True), (409, "another key", True),
                                                 (422, "rejected", True), (429, "Too many", False), (500, "HTTP status 500", False)):
            fake.status = status
            state = request_pe_certificate(tc, FAILED)
            tc.assert_contains(message, state["message"])
            tc.assert_eq(contact_support, state["contact_support"])
            hint = "A retry will not help, please contact support" if contact_support else "Switch ISO 15118-20 off and on again later to retry"
            tc.assert_contains(f"Could not get the ISO 15118-20 certificate: {state['message']}. {hint}", event_log(tc))

        fake.status = 200
        fake.nonce = None
        fake.requests = []
        state = request_pe_certificate(tc, FAILED)
        tc.assert_contains("nonce", state["message"])
        tc.assert_eq(True, state["contact_support"])
        tc.assert_eq([subject_request], fake.requests)

        tc.assert_eq(fake.leaf.fingerprint(hashes.SHA256()).hex(), read_details(tc)["pe"]["fingerprint_sha256"])

        server.stop()
        tc.assert_eq(False, request_pe_certificate(tc, FAILED)["contact_support"])


def test_iso15118_switch_requests_pe_certificate(tc: TestContext):
    PENDING, ISSUED = 2, 3

    tc.api("key_store/erase_protected", {})

    with ExitStack() as cleanup:
        original_config = tc.api("key_store/config")
        cleanup.callback(tc.api, "key_store/config_update", original_config)
        original_iso15118_config = tc.api("iso15118/config")
        cleanup.callback(tc.api, "iso15118/config_update", original_iso15118_config)

        def switch(on):
            tc.api("iso15118/config_update", {**original_iso15118_config, "charge_via_iso15118": on})
            # Faster toggles can merge into a single state update.
            time.sleep(2)

        switch(False)

        server = tc.create_test_https_server(TEST_CERT_ID, "key-store-test", cleanup=cleanup)
        fake = FakeKeyServer()
        server.set_response_fn(fake.handle)
        tc.api("key_store/config_update", {"server_url": server.url, "cert_id": TEST_CERT_ID})

        device_csr = generate(tc, "device")
        put(tc, "key_store/install", device_pki.install_request("device", device_pki.issuer.issue(device_csr, "device under test")))

        def wait_for_requests(count, expected_state):
            def check():
                tc.assert_eq(count, len(fake.requests))
                state = tc.api("key_store/pe_request_state")
                tc.assert_eq(expected_state, state["state"])
                return state

            return tc.wait_for(check, timeout=60, poll_delay=0.5)

        fake.pending = True
        switch(True)
        wait_for_requests(2, PENDING)
        tc.assert_eq(None, fake.error)

        switch(True)
        time.sleep(3)
        tc.assert_eq(2, len(fake.requests))

        fake.pending = False
        switch(False)
        switch(True)
        wait_for_requests(4, ISSUED)
        tc.assert_eq(None, fake.error)
        tc.assert_(tc.api("key_store/state")["pe"]["certificate"])

        switch(False)
        switch(True)
        time.sleep(3)
        tc.assert_eq(4, len(fake.requests))

        # An orphaned certificate must not block a new request.
        tc.api("key_store/erase_protected", {})
        device_csr = generate(tc, "device")
        put(tc, "key_store/install", device_pki.install_request("device", device_pki.issuer.issue(device_csr, "device under test")))
        tc.assert_(tc.api("key_store/state")["pe"]["certificate"])
        switch(False)
        switch(True)
        wait_for_requests(6, ISSUED)
        tc.assert_eq(None, fake.error)


def test_state_has_no_key_material(tc: TestContext):
    expected = sorted(["key", "public_key_sha256", "csr_subject", "certificate", "common_name", "issuer_common_name", "serial",
                       "not_before", "not_after", "fingerprint_sha256", "root_fingerprint_sha256"])
    state = read_details(tc)
    tc.assert_eq(["device", "pe"], sorted(state.keys()))
    for slot in state.values():
        tc.assert_eq(expected, sorted(slot.keys()))


if __name__ == "__main__":
    run_testsuite(locals(), factory_reset=False)
