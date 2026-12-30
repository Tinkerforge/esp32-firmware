#!/usr/bin/env -S uv run --group tests --script

from contextlib import contextmanager

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.generated.language_enum import Language
from software.src.modules.system.generated.color_scheme_enum import ColorScheme
from software.src.modules.system.generated.country_enum import Country


I18N_CONFIG_PATH = 'system/i18n_config'
THEME_CONFIG_PATH = 'system/theme_config'
COUNTRY_CONFIG_PATH = 'system/country_config'
UNREACHABLE_HOST = '192.0.2.1'
SCAN_COOKIE = 1
OTHER_COOKIE = 2
WRONG_COOKIE_ERRORS = {
    Language.GERMAN: 'Kann keine andere Suche abbrechen',
    Language.ENGLISH: 'Cannot abort another scan',
}


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('system')


def setup(tc: TestContext) -> None:
    for path in (I18N_CONFIG_PATH, THEME_CONFIG_PATH, COUNTRY_CONFIG_PATH):
        tc.restore_before_teardown(path)


@contextmanager
def running_scan(tc: TestContext):
    tc.api('sun_spec/scan_start', {
        'host': UNREACHABLE_HOST, 'port': 502, 'device_address_first': 1, 'device_address_last': 1, 'cookie': SCAN_COOKIE,
    })
    try:
        yield
    finally:
        tc.api('sun_spec/scan_abort', {'cookie': SCAN_COOKIE})
        # A foreign cookie is only accepted if no scan is running.
        tc.wait_for(lambda: tc.assert_fail(
            lambda: tc.assert_api_error('sun_spec/scan_abort', {'cookie': OTHER_COOKIE}),
        ), timeout=30)


def assert_error_language(tc: TestContext, language: Language) -> None:
    tc.assert_api_error('sun_spec/scan_abort', {'cookie': OTHER_COOKIE}, WRONG_COOKIE_ERRORS[language])


def test_accepts_all_known_values(tc: TestContext) -> None:
    for path, field, values in (
        (I18N_CONFIG_PATH, 'language', (Language.ENGLISH, Language.GERMAN)),
        (THEME_CONFIG_PATH, 'color_scheme', ColorScheme),
        (COUNTRY_CONFIG_PATH, 'country', Country),
    ):
        original = tc.api(path)
        for value in values:
            tc.api(path, original | {field: value})
            tc.assert_eq(original | {field: value}, tc.api(path))


def test_rejects_unknown_values(tc: TestContext) -> None:
    for path, field, value, error_text in (
        (I18N_CONFIG_PATH, 'language', max(Language) + 1, 'allowed maximum'),
        (I18N_CONFIG_PATH, 'detect_browser_language', 1, 'not a boolean'),
        (THEME_CONFIG_PATH, 'color_scheme', len(ColorScheme), 'allowed maximum'),
        (COUNTRY_CONFIG_PATH, 'country', len(Country), 'allowed maximum'),
    ):
        tc.assert_config_update_rejected(path, tc.api(path) | {field: value}, f'"{field}"', error_text)


def test_rejects_default_as_language(tc: TestContext) -> None:
    tc.assert_config_update_rejected(
        I18N_CONFIG_PATH, tc.api(I18N_CONFIG_PATH) | {'language': Language.DEFAULT}, 'Default is not allowed',
    )


def test_configs_persist_after_rejected_update(tc: TestContext) -> None:
    configs = {
        I18N_CONFIG_PATH: {'language': Language.ENGLISH, 'detect_browser_language': False},
        THEME_CONFIG_PATH: {'color_scheme': ColorScheme.DARK},
        COUNTRY_CONFIG_PATH: {'country': Country.LUXEMBOURG},
    }
    for path, config in configs.items():
        tc.api(path, config)
    tc.assert_config_update_rejected(
        I18N_CONFIG_PATH, {'language': Language.DEFAULT, 'detect_browser_language': True}, 'Default is not allowed',
    )

    tc.reboot()
    for path, config in configs.items():
        tc.assert_eq(config, tc.api(path))


def test_language_applies_immediately_and_after_reboot(tc: TestContext) -> None:
    tc.require_modules('sun_spec')
    config = tc.api(I18N_CONFIG_PATH)

    with running_scan(tc):
        for language in (Language.GERMAN, Language.ENGLISH):
            tc.api(I18N_CONFIG_PATH, config | {'language': language})
            assert_error_language(tc, language)
        tc.assert_config_update_rejected(I18N_CONFIG_PATH, config | {'language': Language.DEFAULT})
        assert_error_language(tc, Language.ENGLISH)

    tc.reboot()
    with running_scan(tc):
        assert_error_language(tc, Language.ENGLISH)


if __name__ == '__main__':
    run_testsuite(locals())
