#!/usr/bin/env -S uv run --group tests --script

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.modbus_tcp_client.generated.modbus_function_code_enum import ModbusFunctionCode


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('modbus_tcp_debug')


def test_transact_rejects_unknown_function_codes(tc: TestContext) -> None:
    transaction = {
        'host': '192.0.2.1', 'port': 502, 'device_address': 1, 'start_address': 0, 'data_count': 1,
        'write_data': '', 'timeout': 2000, 'cookie': 1,
    }

    for code in set(range(256)) - set(ModbusFunctionCode):
        in_range = min(ModbusFunctionCode) <= code <= max(ModbusFunctionCode)
        tc.assert_api_error(
            'modbus_tcp_debug/transact', transaction | {'function_code': code},
            'Unbekannter Funktionscode' if in_range else '"function_code"',
        )


if __name__ == '__main__':
    run_testsuite(locals())
