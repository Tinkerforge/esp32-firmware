#!/usr/bin/env -S uv run --locked --group iso15118-tests --script
"""Import of the OEM root certificates for ISO 15118-20 mutual TLS.

Needs a firmware with the development certificates. They provide the SECC
chain, and their provider adds the imported roots to the trusted roots.
"""

from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import socket
import ssl
import tempfile
import time
from urllib.error import HTTPError

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec, ed448
from cryptography.x509.oid import NameOID

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext

import _common as common
import _vehicle_certificate as fixtures

STATE_IN_PROGRESS = 1
STATE_OK = 2
STATE_FAILED = 3

SOURCE_NONE = 0
SOURCE_SERVER = 1
SOURCE_UPLOAD = 2

MAX_BUNDLE_SIZE = 96 * 1024

environment = None
client = None
cleanup = None
server = None
work = None
saved_config = None

roots = {}
vehicles = {}
offer = {}
requests = []


def make_root(label, key=None):
    key = key or ec.generate_private_key(ec.SECP521R1())
    name = fixtures.name(f"OEM import test root {label}", None)
    signing_hash = fixtures.hashes.SHA256() if isinstance(key, ec.EllipticCurvePrivateKey) and key.curve.name == "secp256r1" else None
    cert = fixtures.issue(name, key, name, key, ca=True, path_length=2, source=None, signing_hash=signing_hash)
    return cert, key


def make_vehicle(label):
    root, root_key = roots[label]
    sub1_key, sub2_key, leaf_key = [ec.generate_private_key(ec.SECP521R1()) for _ in range(3)]
    n1 = fixtures.name(f"Sub1 {label}", ["EV"])
    n2 = fixtures.name(f"Sub2 {label}", ["EV"])
    sub1 = fixtures.issue(n1, sub1_key, root.subject, root_key, ca=True, path_length=1)
    sub2 = fixtures.issue(n2, sub2_key, n1, sub1_key, ca=True, path_length=0)
    leaf = fixtures.issue(fixtures.name(fixtures.evccid(), ["EV"]), leaf_key, n2, sub2_key, eku=[fixtures.EKU.CLIENT_AUTH])
    chain = work / f"vehicle-{label}.pem"
    chain.write_bytes(b"".join(fixtures.pem(c) for c in [leaf, sub2, sub1]))
    key = work / f"vehicle-{label}.key"
    fixtures.write_key(key, leaf_key)
    vehicles[label] = (chain, key, [leaf, sub2, sub1])


def bundle(*labels):
    return b"".join(fixtures.pem(roots[label][0]) for label in labels).decode()


def sha256(pem):
    return hashlib.sha256(pem.encode()).hexdigest()


def set_offer(version, pem, **overrides):
    offer.clear()
    offer["bundle"] = pem
    offer["meta"] = json.dumps({
        "environment": "test",
        "version": version,
        "sha256": sha256(pem),
        "count": pem.count("-----BEGIN CERTIFICATE-----"),
        "size": len(pem.encode()),
        "updated_at": "2026-12-10T00:00:00Z",
    } | overrides)
    offer["meta_status"] = 200
    offer["bundle_status"] = 200


def respond(method, path, body):
    requests.append(path)
    if path == "/oem-roots/meta":
        return offer["meta_status"], offer["meta"]
    if path == "/oem-roots/bundle":
        return offer["bundle_status"], offer["bundle"]
    return 404, ""


def state(tc):
    return tc.api("iso15118/oem_roots_state", timeout=5)


def details(tc):
    return tc.api("iso15118/oem_roots_details", timeout=5)


def update(tc):
    requests.clear()
    tc.api("iso15118/oem_roots_update", None, timeout=5)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        result = state(tc)
        if result["state"] != STATE_IN_PROGRESS:
            return result
        time.sleep(0.2)
    tc.fail("OEM root update did not finish")


def upload(tc, pem):
    data = pem if isinstance(pem, bytes) else pem.encode()
    try:
        tc.http_request("POST", "/iso15118/oem_roots_upload", data, headers={"Content-Type": "application/x-pem-file"}, timeout=30)
        return None
    except HTTPError as e:
        tc.assert_eq(400, e.code)
        # http_request appends the body to the message
        return e.msg


def remove(tc):
    tc.api("iso15118/oem_roots_remove", None, timeout=5)
    tc.assert_eq(SOURCE_NONE, state(tc)["source"])
    tc.assert_eq({"sha256": "", "size": 0, "names_size": 0}, details(tc))


# The charger answers a TLS 1.3 client before it has checked the vehicle chain.
# Only the answer to the first message shows whether the chain was accepted.
def is_accepted(tc, label):
    chain, key, _ = vehicles[label]
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.check_hostname = False
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cafile=str(common.CERTS_DIR / "iso20/certs/v2gRootCACert.pem"))
    context.load_cert_chain(certfile=str(chain), keyfile=str(key))

    environment.reset_session()
    try:
        with common.managed_socket(client.connect_tls(context)) as tls:
            tc.assert_eq("TLSv1.3", tls.version())
            result = client.sap(tls, [common.ISO20_AC])
    except (ssl.SSLError, ConnectionError, socket.timeout) as e:
        print(f"Vehicle chain {label} refused: {e}", flush=True)
        return False
    tc.assert_eq("OK_SuccessfulNegotiation", result["ResponseCode"])
    return True


def suite_setup(tc: TestContext):
    global environment, client, cleanup, server, work, saved_config

    try:
        saved_config = tc.api("iso15118/oem_roots_config", timeout=5)
    except HTTPError:
        tc.skip("Firmware has no OEM root import")

    if state(tc)["source"] != SOURCE_NONE:
        tc.skip("OEM root tests require an empty root store")

    cleanup = ExitStack()
    environment = common.IsoTestEnvironment(tc)
    cleanup.callback(environment.stop)
    environment.start()
    client = common.EVTestClient(environment.host, environment.iface, environment.secc_ll)

    work = Path(tempfile.mkdtemp(prefix="oem-roots-"))
    for label in ["a", "b"]:
        roots[label] = make_root(label)
        make_vehicle(label)
    roots["ed448"] = make_root("ed448", ed448.Ed448PrivateKey.generate())
    roots["p256"] = make_root("p256", ec.generate_private_key(ec.SECP256R1()))

    used = {cert["id"] for cert in tc.api("certs/state", timeout=5)["certs"]}
    cert_id = next(candidate for candidate in range(7, -1, -1) if candidate not in used)
    server = tc.create_test_https_server(cert_id, "OEM root test server", cleanup=cleanup)
    server.set_response_fn(respond)

    cleanup.callback(tc.api, "iso15118/oem_roots_config_update", saved_config, timeout=15)
    tc.api("iso15118/oem_roots_config_update", {"server_url": server.url + "oem-roots", "cert_id": cert_id, "auto_update": False}, timeout=5)
    cleanup.callback(remove, tc)

    if is_accepted(tc, "a"):
        tc.fail("Vehicle chain of an unknown root is accepted. Is this a firmware with development certificates?")


def setup(tc: TestContext):
    tc.set_test_timeout(300)


def suite_teardown(tc: TestContext):
    if cleanup is not None:
        cleanup.close()


def test_upload_refuses_unusable_bundles(tc: TestContext):
    remove(tc)
    _, _, (leaf, sub2, sub1) = vehicles["a"]

    cases = [
        ("no certificate", "this is not a certificate\n", "invalid certificate"),
        ("damaged certificate", bundle("a").replace("A", "B", 20), "invalid certificate"),
        ("leaf", fixtures.pem(leaf).decode(), "not a CA"),
        ("sub CA", fixtures.pem(sub1).decode(), "not a root"),
        ("secp256r1 root", bundle("p256"), "cannot be used for ISO 15118-20"),
        ("good root with secp256r1 root", bundle("a", "p256"), "cannot be used for ISO 15118-20"),
        ("too large", "x" * (MAX_BUNDLE_SIZE + 1), "size"),
    ]
    for label, pem, expected in cases:
        error = upload(tc, pem)
        print(f"{label}: {error}", flush=True)
        tc.assert_(error is not None)
        tc.assert_contains(expected, error)
        tc.assert_eq(SOURCE_NONE, state(tc)["source"])


def test_upload_refuses_names_that_do_not_fit(tc: TestContext):
    remove(tc)
    # The largest allowed number of roots with names of about 280 bytes
    # needs more than the room for OEM root names in the CertificateRequest.
    many = []
    for i in range(64):
        key = ec.generate_private_key(ec.SECP521R1())
        name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "o" * 64),
                          x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, "u" * 64),
                          x509.NameAttribute(NameOID.COMMON_NAME, f"OEM import test root with a long name {i:03d}".ljust(64, "x"))])
        many.append(fixtures.pem(fixtures.issue(name, key, name, key, ca=True, path_length=2, source=None)).decode())

    error = upload(tc, "".join(many))
    tc.assert_(error is not None)
    tc.assert_contains("do not fit in CertificateRequest", error)
    tc.assert_eq(SOURCE_NONE, state(tc)["source"])

    tc.assert_eq(None, upload(tc, "".join(many[:8])))
    result = state(tc)
    tc.assert_eq(8, result["count"])
    print("names_size of 8 long names:", details(tc)["names_size"], flush=True)
    remove(tc)


def test_upload_is_used_without_reboot(tc: TestContext):
    remove(tc)
    tc.assert_not(is_accepted(tc, "a"))

    pem = bundle("a", "ed448")
    tc.assert_eq(None, upload(tc, pem))
    result = state(tc)
    tc.assert_eq(SOURCE_UPLOAD, result["source"])
    tc.assert_eq(0, result["version"])
    tc.assert_eq(2, result["count"])
    tc.assert_eq({"state", "error", "source", "version", "count", "last_update"}, set(result))
    info = details(tc)
    tc.assert_eq(len(pem), info["size"])
    tc.assert_eq(sha256(pem), info["sha256"])
    tc.assert_gt(2, info["names_size"])

    tc.assert_(is_accepted(tc, "a"))
    tc.assert_not(is_accepted(tc, "b"))

    remove(tc)
    tc.assert_not(is_accepted(tc, "a"))


def test_fifty_roots(tc: TestContext):
    remove(tc)
    pem = "".join(fixtures.pem(make_root(f"filler {i:02d}")[0]).decode() for i in range(50)) + bundle("a")
    tc.assert_eq(None, upload(tc, pem))
    result = state(tc)
    tc.assert_eq(51, result["count"])
    info = details(tc)
    print("size:", info["size"], "names_size:", info["names_size"], flush=True)
    tc.assert_(is_accepted(tc, "a"))
    tc.assert_not(is_accepted(tc, "b"))
    remove(tc)


def test_download_install_skip_and_replace(tc: TestContext):
    remove(tc)
    set_offer(1, bundle("a"))
    result = update(tc)
    tc.assert_eq("", result["error"])
    tc.assert_eq(STATE_OK, result["state"])
    tc.assert_eq(SOURCE_SERVER, result["source"])
    tc.assert_eq(1, result["version"])
    tc.assert_eq(1, result["count"])
    tc.assert_eq(sha256(bundle("a")), details(tc)["sha256"])
    tc.assert_eq(["/oem-roots/meta", "/oem-roots/bundle"], requests)
    tc.assert_(is_accepted(tc, "a"))

    result = update(tc)
    tc.assert_eq(STATE_OK, result["state"])
    tc.assert_eq(["/oem-roots/meta"], requests)

    set_offer(2, bundle("b", "ed448"))
    result = update(tc)
    tc.assert_eq(STATE_OK, result["state"])
    tc.assert_eq(2, result["version"])
    tc.assert_eq(2, result["count"])
    tc.assert_(is_accepted(tc, "b"))
    tc.assert_not(is_accepted(tc, "a"))


def test_download_refusals_keep_the_bundle(tc: TestContext):
    remove(tc)
    good = bundle("b")
    set_offer(5, good)
    tc.assert_eq(STATE_OK, update(tc)["state"])

    other = bundle("a")

    def broken_meta():
        offer["meta"] = "not json"

    def missing_meta():
        offer["meta_status"] = 404

    def missing_bundle():
        offer["bundle_status"] = 500

    def other_bundle():
        offer["bundle"] = bundle("a", "ed448")

    cases = [
        ("older version", lambda: set_offer(4, other), "not newer"),
        ("same version, other bundle", lambda: set_offer(5, other), "not newer"),
        ("wrong checksum", lambda: set_offer(6, other, sha256="0" * 64), "checksum"),
        ("malformed checksum", lambda: set_offer(6, other, sha256="xyz"), "invalid bundle information"),
        ("size too small", lambda: set_offer(6, other, size=len(other) - 1), "size"),
        ("size too large", lambda: set_offer(6, other, size=len(other) + 1), "size"),
        ("size not allowed", lambda: set_offer(6, other, size=MAX_BUNDLE_SIZE + 1), "invalid bundle information"),
        ("wrong count", lambda: set_offer(6, other, count=2), "number of certificates"),
        ("no count", lambda: set_offer(6, other, count=0), "invalid bundle information"),
        ("version 0", lambda: set_offer(0, other), "invalid bundle information"),
        ("unusable root", lambda: set_offer(6, bundle("a", "p256")), "cannot be used for ISO 15118-20"),
        ("no certificate", lambda: set_offer(6, "this is not a certificate\n", count=1), "invalid certificate"),
        ("other bundle than announced", lambda: (set_offer(6, other), other_bundle()), "size"),
        ("broken bundle information", lambda: (set_offer(6, other), broken_meta()), "invalid bundle information"),
        ("no bundle information", lambda: (set_offer(6, other), missing_meta()), "HTTP status 404"),
        ("no bundle", lambda: (set_offer(6, other), missing_bundle()), "HTTP status 500"),
    ]
    for label, prepare, expected in cases:
        prepare()
        result = update(tc)
        print(f"{label}: {result['error']}", flush=True)
        tc.assert_eq(STATE_FAILED, result["state"])
        tc.assert_contains(expected, result["error"])
        tc.assert_eq(SOURCE_SERVER, result["source"])
        tc.assert_eq(5, result["version"])
        tc.assert_eq(sha256(good), details(tc)["sha256"])

    tc.assert_(is_accepted(tc, "b"))
    tc.assert_not(is_accepted(tc, "a"))

    set_offer(6, other)
    result = update(tc)
    tc.assert_eq(STATE_OK, result["state"])
    tc.assert_eq("", result["error"])
    tc.assert_eq(6, result["version"])


def test_server_replaces_upload(tc: TestContext):
    remove(tc)
    tc.assert_eq(None, upload(tc, bundle("a")))
    set_offer(1, bundle("b"))
    result = update(tc)
    tc.assert_eq(STATE_OK, result["state"])
    tc.assert_eq(SOURCE_SERVER, result["source"])
    tc.assert_eq(1, result["version"])
    tc.assert_eq(sha256(bundle("b")), details(tc)["sha256"])


def test_automatic_update_after_config_change(tc: TestContext):
    remove(tc)
    set_offer(7, bundle("a"))
    config = tc.api("iso15118/oem_roots_config", timeout=5)
    try:
        tc.api("iso15118/oem_roots_config_update", config | {"auto_update": True}, timeout=5)
        tc.wait_for(lambda: tc.assert_eq(7, state(tc)["version"]), timeout=40, poll_delay=1)
        tc.assert_eq(SOURCE_SERVER, state(tc)["source"])
    finally:
        tc.api("iso15118/oem_roots_config_update", config, timeout=5)


def test_bundle_survives_reboot(tc: TestContext):
    remove(tc)
    set_offer(3, bundle("a", "b"))
    before = update(tc)
    tc.assert_eq(STATE_OK, before["state"])
    before_details = details(tc)

    # start() must not record the state of the running test as the state to restore.
    saved = environment.saved_config, environment.saved_debug
    tc.reboot()
    environment.start()
    environment.saved_config, environment.saved_debug = saved

    after = state(tc)
    tc.assert_eq(before_details, details(tc))
    for key in ["source", "version", "count", "last_update"]:
        tc.assert_eq(before[key], after[key])
    tc.assert_(is_accepted(tc, "a"))
    tc.assert_(is_accepted(tc, "b"))


if __name__ == "__main__":
    run_testsuite(locals(), factory_reset=False)
