#!/usr/bin/env -S uv run --locked --group iso15118-tests --script

import os
import subprocess
import sys

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext

from _common import CERTS_DIR, TEST_DIR


def require_dev_pki(tc: TestContext, *profiles: str):
    for profile in profiles:
        for name in ("certs/cpoCertChain.pem", "certs/v2gRootCACert.pem", "private_keys/seccLeaf_unencrypted.key"):
            if not (CERTS_DIR / profile / name).is_file():
                tc.skip(f"Missing {profile} development PKI. Run tools/certs/generate_certs.sh")


def run(tc: TestContext, script: str, timeout: float, env=None):
    tc.set_test_timeout(timeout)
    result = subprocess.run(
        ["bash", str(TEST_DIR / script)],
        cwd=TEST_DIR,
        capture_output=True,
        text=True,
        timeout=timeout - 5,
        env=env,
    )
    tc.dbg(result.stdout)
    tc.dbg(result.stderr)
    tc.assert_eq(0, result.returncode)


def run_python(tc: TestContext, script: str, timeout: float):
    tc.set_test_timeout(timeout)
    result = subprocess.run(
        [sys.executable, str(TEST_DIR / script)],
        cwd=TEST_DIR,
        capture_output=True,
        text=True,
        timeout=timeout - 5,
    )
    tc.dbg(result.stdout)
    tc.dbg(result.stderr)
    tc.assert_eq(0, result.returncode)


def test_client_hello_parser(tc: TestContext):
    run(tc, "_client_hello_parser.sh", 60)


def test_certificate_profiles(tc: TestContext):
    run_python(tc, "_certificate_profiles.py", 60)


def test_vehicle_certificate_policy(tc: TestContext):
    run(tc, "_vehicle_certificate.sh", 600, os.environ.copy())


def test_named_group_preference(tc: TestContext):
    require_dev_pki(tc, "iso2", "iso20")
    run(tc, "_named_group_preference.sh", 600, os.environ.copy())


def test_maximum_fragment_length_patch(tc: TestContext):
    require_dev_pki(tc, "iso20")
    env = os.environ.copy()
    env["PORT"] = str(tc.find_free_port(19443))
    run(tc, "_maximum_fragment_length_patch.sh", 600, env)


if __name__ == "__main__":
    run_testsuite(locals(), host_only=True)
