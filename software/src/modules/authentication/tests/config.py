#!/usr/bin/env -S uv run --group tests --script

from contextlib import ExitStack
from functools import partial
from urllib.error import HTTPError

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext


CONFIG_PATH = 'authentication/config'
FIRST_LOGIN = ('auth-config-first', 'first-test-password')
SECOND_LOGIN = ('auth-config-second', 'second-test-password')
FIRST_AUTH = TestContext.digest_credentials(*FIRST_LOGIN)
SECOND_AUTH = TestContext.digest_credentials(*SECOND_LOGIN)


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('authentication')
    config = tc.api(CONFIG_PATH)
    if config['enable_auth'] or config['digest_hash'] != '':
        tc.skip('Authentication tests require a bench device without an existing digest hash')


def config_for(auth: tuple[str, str]) -> dict:
    username, digest_hash = auth
    return {'enable_auth': True, 'username': username, 'digest_hash': digest_hash}


def config_status(tc: TestContext, auth: tuple[str, str] | None = None) -> int:
    try:
        tc.api(CONFIG_PATH, auth=auth, timeout=2)
    except HTTPError as error:
        if error.code != 401:
            raise
        tc.assert_(error.headers.get('WWW-Authenticate', '').startswith('Digest '))
        return error.code
    return 200


def restore_config_once(tc: TestContext, original: dict) -> None:
    for auth in (None, SECOND_AUTH, FIRST_AUTH):
        try:
            tc.api(CONFIG_PATH, original, auth=auth, timeout=2)
        except HTTPError as error:
            if error.code != 401:
                raise
        else:
            return
    tc.fail('Could not restore the authentication config with the test credentials')


def restore_config(tc: TestContext, original: dict) -> None:
    tc.wait_for(partial(restore_config_once, tc, original), timeout=10)
    tc.wait_for(lambda: tc.assert_eq(200, config_status(tc)))
    tc.assert_eq(original, tc.api(CONFIG_PATH))


def test_enable_requires_username_and_digest_hash(tc: TestContext) -> None:
    with ExitStack() as cleanup:
        cleanup.callback(restore_config, tc, tc.api(CONFIG_PATH))
        config = config_for(FIRST_AUTH)
        tc.assert_config_update_rejected(CONFIG_PATH, config | {'username': ''}, 'no username')
        tc.assert_config_update_rejected(CONFIG_PATH, config | {'digest_hash': ''}, 'no password/digest hash')
        tc.assert_eq(200, config_status(tc))


def test_digest_auth_reconfigure_and_persist(tc: TestContext) -> None:
    with ExitStack() as cleanup:
        cleanup.callback(restore_config, tc, tc.api(CONFIG_PATH))
        tc.api(CONFIG_PATH, config_for(FIRST_AUTH))
        tc.wait_for(lambda: tc.assert_eq(401, config_status(tc)))
        wrong_auth = tc.digest_credentials(FIRST_LOGIN[0], 'wrong-test-password')
        tc.assert_eq(401, config_status(tc, wrong_auth))
        tc.assert_eq(200, config_status(tc, FIRST_AUTH))

        tc.assert_config_update_rejected(
            CONFIG_PATH, config_for(FIRST_AUTH) | {'username': SECOND_LOGIN[0]},
            'digest hash also has to be updated', auth=FIRST_AUTH,
        )

        tc.api(CONFIG_PATH, config_for(SECOND_AUTH), auth=FIRST_AUTH)
        tc.wait_for(lambda: tc.assert_eq(401, config_status(tc, FIRST_AUTH)))
        tc.assert_eq(200, config_status(tc, SECOND_AUTH))

        tc.enable_digest_auth(*SECOND_LOGIN)
        try:
            tc.reboot()
        finally:
            tc.disable_digest_auth()

        tc.assert_eq(401, config_status(tc))
        tc.assert_eq(401, config_status(tc, FIRST_AUTH))
        tc.assert_eq(config_for(SECOND_AUTH) | {'digest_hash': None}, tc.api(CONFIG_PATH, auth=SECOND_AUTH))
        tc.api(f'{CONFIG_PATH}/enable_auth', False, auth=SECOND_AUTH)
        tc.wait_for(lambda: tc.assert_eq(200, config_status(tc)))


if __name__ == '__main__':
    run_testsuite(locals())
