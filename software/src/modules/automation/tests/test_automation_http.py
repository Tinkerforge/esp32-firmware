#!/usr/bin/env -S uv run --group tests --script
"""Integration tests for HTTP automation triggers and their response codes."""

from contextlib import ExitStack

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')

from software.src.modules.automation.tests._common import (
    assert_print_count,
    assert_trigger_status,
    clear_automation as teardown,
    log_marker,
    prepare_automation,
    set_automation_config,
    wait_for_print,
)
from software.test_runner.test_context import (
    TestContext,
    make_automation_http_trigger,
    make_automation_print_action,
    make_automation_task,
    run_testsuite,
)


HTTP_GET = 0
HTTP_POST = 1
HTTP_PUT = 2


def http_print_task(suffix, marker, method, payload=''):
    return make_automation_task(
        make_automation_http_trigger(suffix, method, payload),
        make_automation_print_action(marker),
    )


def test_01_http_get_trigger(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [http_print_task('test_get', marker, HTTP_GET)])

    assert_trigger_status(tc, 'test_get')
    wait_for_print(tc, marker)


def test_02_http_get_triggers_again(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [http_print_task('test_get', marker, HTTP_GET)])

    assert_trigger_status(tc, 'test_get')
    wait_for_print(tc, marker)
    assert_trigger_status(tc, 'test_get')
    wait_for_print(tc, marker, count=2)


def test_03_http_post_trigger(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [http_print_task('test_post', marker, HTTP_POST)])

    assert_trigger_status(tc, 'test_post', method='POST')
    wait_for_print(tc, marker)


def test_04_wrong_method_rejected(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [http_print_task('test_method', marker, HTTP_GET)])

    assert_trigger_status(tc, 'test_method', method='POST', status=405)
    assert_print_count(tc, marker, count=0)


def test_05_wrong_suffix_rejected(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [http_print_task('correct_suffix', marker, HTTP_GET)])

    assert_trigger_status(tc, 'wrong_suffix', status=404)
    assert_print_count(tc, marker, count=0)


def test_06_payload_matching(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [http_print_task('test_payload', marker, HTTP_POST, 'secret')])

    assert_trigger_status(tc, 'test_payload', method='POST', payload='short', status=422)
    assert_trigger_status(tc, 'test_payload', method='POST', payload='wrong!', status=422)
    assert_print_count(tc, marker, count=0)

    assert_trigger_status(tc, 'test_payload', method='POST', payload='secret')
    wait_for_print(tc, marker)


def test_07_print_action(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [make_automation_task(
        make_automation_http_trigger('test_print'),
        make_automation_print_action(marker),
    )])

    assert_trigger_status(tc, 'test_print')
    wait_for_print(tc, marker)


def test_08_multiple_http_rules(tc: TestContext):
    first_marker = log_marker()
    second_marker = log_marker()
    set_automation_config(tc, [
        http_print_task('first', first_marker, HTTP_GET),
        http_print_task('second', second_marker, HTTP_GET),
    ])

    assert_trigger_status(tc, 'first')
    wait_for_print(tc, first_marker)
    assert_print_count(tc, second_marker, count=0)

    assert_trigger_status(tc, 'second')
    wait_for_print(tc, second_marker)
    assert_print_count(tc, first_marker)


def test_09_put_method(tc: TestContext):
    marker = log_marker()
    set_automation_config(tc, [http_print_task('test_put', marker, HTTP_PUT)])

    assert_trigger_status(tc, 'test_put', method='PUT')
    wait_for_print(tc, marker)


cleanup = ExitStack()


def suite_setup(tc: TestContext):
    prepare_automation(tc, cleanup, 'http')


def suite_teardown(tc: TestContext):
    cleanup.close()


if __name__ == '__main__':
    run_testsuite(locals())
