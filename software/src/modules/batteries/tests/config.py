#!/usr/bin/env -S uv run --group tests --script

import struct
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from socketserver import StreamRequestHandler, ThreadingTCPServer
from threading import Thread

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.batteries.generated.battery_class_id_enum import BatteryClassID
from software.src.modules.batteries.generated.battery_mode_enum import BatteryMode
from software.src.modules.batteries_modbus_tcp.generated.battery_modbus_tcp_table_id_enum import BatteryModbusTCPTableID
from software.src.modules.modbus_tcp_client.generated.modbus_function_code_enum import ModbusFunctionCode
from software.src.modules.modbus_tcp_client.generated.modbus_register_address_mode_enum import ModbusRegisterAddressMode


ENABLED_PATH = 'batteries/config'
BATTERY_PATH = 'batteries/0/config'
STATE_PATH = 'batteries/0/state'
CONTROL_MODE_PATH = 'battery_control/state/mode'
RULES_PATHS = ('battery_control/rules_charge', 'battery_control/rules_discharge')
NO_BATTERY = [BatteryClassID.NONE, None]
MODES = [mode for mode in BatteryMode if mode != BatteryMode.NONE]
# Highest limit of all products
MAX_BLOCKS = 16
MAX_VALUES_PER_BLOCK = 16
UNREACHABLE_HOST = '192.0.2.1'
UNKNOWN_FUNCTION_CODES = (7, 99, 218)
TWO_VALUE_FUNCTION_CODES = {
    ModbusFunctionCode.MASK_WRITE_REGISTER,
    ModbusFunctionCode.READ_MASK_WRITE_SINGLE_REGISTER,
    ModbusFunctionCode.READ_MASK_WRITE_MULTIPLE_REGISTERS,
    ModbusFunctionCode.IF_DIFFERENT_MASK_WRITE_REGISTER,
    ModbusFunctionCode.IF_DIFFERENT_READ_MASK_WRITE_SINGLE_REGISTER,
    ModbusFunctionCode.IF_DIFFERENT_READ_MASK_WRITE_MULTIPLE_REGISTERS,
    ModbusFunctionCode.COPY_SINGLE_COIL,
    ModbusFunctionCode.COPY_SINGLE_DISCRETE_INPUT,
    ModbusFunctionCode.COPY_SINGLE_HOLDING_REGISTER,
    ModbusFunctionCode.COPY_SINGLE_INPUT_REGISTER,
    ModbusFunctionCode.COPY_MULTIPLE_COILS,
    ModbusFunctionCode.COPY_MULTIPLE_DISCRETE_INPUTS,
    ModbusFunctionCode.COPY_MULTIPLE_HOLDING_REGISTERS,
    ModbusFunctionCode.COPY_MULTIPLE_INPUT_REGISTERS,
}


class ModbusServer(ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, port: int):
        super().__init__(('', port), ModbusHandler)
        self.connections = 0
        self.writes = []


class ModbusHandler(StreamRequestHandler):
    def handle(self) -> None:
        self.server.connections += 1
        while len(header := self.rfile.read(8)) == 8:
            transaction_id, protocol_id, length, device_address, function_code = struct.unpack('>HHHBB', header)
            data = self.rfile.read(length - 2)
            address, count = struct.unpack('>HH', data[:4])
            self.server.writes.append((device_address, function_code, address, struct.unpack(f'>{count}H', data[5:])))
            self.wfile.write(struct.pack('>HHHBBHH', transaction_id, protocol_id, 6, device_address, function_code, address, count))


def register_block(address: int, values: list[int], function_code: int = ModbusFunctionCode.WRITE_MULTIPLE_REGISTERS) -> dict:
    return {'desc': '', 'func': function_code, 'addr': address, 'vals': values}


def modbus_battery(blocks: dict[BatteryMode, list[dict]], host: str = UNREACHABLE_HOST, port: int = 502) -> list:
    return [BatteryClassID.MODBUS_TCP, {
        'display_name': 'Config test', 'host': host, 'port': port,
        'table': [BatteryModbusTCPTableID.CUSTOM, {
            'device_address': 7, 'repeat_interval': 60, 'register_address_mode': ModbusRegisterAddressMode.ADDRESS,
            'battery_modes': [{'effective_mode': mode, 'register_blocks': blocks.get(mode, [])} for mode in MODES],
        }],
    }]


def sun_spec_battery() -> list:
    return [BatteryClassID.SUN_SPEC, {
        'display_name': 'Config test', 'host': UNREACHABLE_HOST, 'port': 1502, 'device_address': 7,
        'manufacturer_name': 'Manufacturer', 'model_name': 'Model', 'serial_number': '12345', 'model_instance': 2,
        'force_charge_rate': 80, 'force_discharge_rate': 60,
    }]


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('batteries', 'batteries_modbus_tcp', 'batteries_sun_spec', 'battery_control')
    if tc.api(BATTERY_PATH) != NO_BATTERY:
        tc.skip('A free battery slot 0 is required')


def setup(tc: TestContext) -> None:
    for path in (ENABLED_PATH, BATTERY_PATH):
        tc.restore_before_teardown(path)


@contextmanager
def restored_by_reboot(tc: TestContext, *paths: str) -> Iterator[ExitStack]:
    with ExitStack() as cleanup:
        cleanup.callback(tc.reboot)
        for path in paths:
            cleanup.callback(tc.api, path, tc.api(path))
        yield cleanup


def test_rejects_malformed_config(tc: TestContext) -> None:
    battery_class, config = sun_spec_battery()
    incomplete_config = {field: value for field, value in config.items() if field != 'host'}

    tc.assert_config_update_rejected(ENABLED_PATH, {'enabled': 1}, 'not a boolean')
    for battery, error_text in (
        (config, 'not an array'),
        ([battery_class], 'length != 2'),
        ([max(BatteryClassID) + 1, None], 'Unknown union tag'),
        ([battery_class, incomplete_config], "missing key 'host'"),
        ([battery_class, config | {'unknown': 1}], "unknown key 'unknown'"),
    ):
        tc.assert_config_update_rejected(BATTERY_PATH, battery, error_text)


def test_rejects_out_of_range_values(tc: TestContext) -> None:
    battery_class, config = sun_spec_battery()

    for field, value, error_text in (
        ('display_name', 'a' * 33, 'maximum length 32'),
        ('host', 'a' * 65, 'maximum length 64'),
        ('port', 65536, 'too big'),
        ('device_address', 256, 'too big'),
        ('serial_number', 'a' * 33, 'maximum length 32'),
        ('force_charge_rate', 101, 'allowed maximum of 100'),
        ('force_discharge_rate', 101, 'allowed maximum of 100'),
    ):
        tc.assert_config_update_rejected(BATTERY_PATH, [battery_class, config | {field: value}], f'"{field}"', error_text)


def test_rejects_invalid_custom_registers(tc: TestContext) -> None:
    for block in (
        register_block(65535, [1]),
        register_block(65535, [0, 1], ModbusFunctionCode.MASK_WRITE_REGISTER),
        register_block(65534, [0, 1, 0, 1], ModbusFunctionCode.READ_MASK_WRITE_MULTIPLE_REGISTERS),
        register_block(65535, [65535, 1], ModbusFunctionCode.COPY_SINGLE_HOLDING_REGISTER),
        register_block(65536 - 1968, [65536 - 1968, 1968], ModbusFunctionCode.COPY_MULTIPLE_COILS),
        register_block(65536 - 123, [65536 - 123, 123], ModbusFunctionCode.COPY_MULTIPLE_HOLDING_REGISTERS),
    ):
        last_address = modbus_battery({BatteryMode.BLOCK: [block]})
        tc.api(BATTERY_PATH, last_address)
        tc.assert_eq(last_address, tc.api(BATTERY_PATH))

    full_block = register_block(0, [1] * MAX_VALUES_PER_BLOCK)
    for blocks, error_text in (
        ({BatteryMode.FORCE_DISCHARGE: [register_block(65535, [1, 2])]}, 'must be at most 65536'),
        ({BatteryMode.BLOCK: [register_block(0, [])]}, 'at least 1'),
        ({BatteryMode.BLOCK: [register_block(0, [1, 2], ModbusFunctionCode.WRITE_SINGLE_REGISTER)]}, 'require exactly one value'),
        ({BatteryMode.BLOCK: [register_block(0, [1], ModbusFunctionCode.MASK_WRITE_REGISTER)]}, 'require exactly two values'),
        ({BatteryMode.BLOCK: [register_block(0, [1, 2, 3], ModbusFunctionCode.READ_MASK_WRITE_MULTIPLE_REGISTERS)]}, 'require pairs of values'),
        ({BatteryMode.BLOCK: [register_block(0, [1], ModbusFunctionCode.COPY_SINGLE_HOLDING_REGISTER)]}, 'require exactly two values'),
        ({BatteryMode.BLOCK: [register_block(65535, [0, 1, 0, 1], ModbusFunctionCode.READ_MASK_WRITE_MULTIPLE_REGISTERS)]}, 'must be at most 65536'),
        ({BatteryMode.BLOCK: [register_block(0, [0, 0], ModbusFunctionCode.COPY_SINGLE_COIL)]}, 'between 1 and 1'),
        ({BatteryMode.BLOCK: [register_block(0, [0, 2], ModbusFunctionCode.COPY_SINGLE_HOLDING_REGISTER)]}, 'between 1 and 1'),
        ({BatteryMode.BLOCK: [register_block(0, [0, 1969], ModbusFunctionCode.COPY_MULTIPLE_COILS)]}, 'between 1 and 1968'),
        ({BatteryMode.BLOCK: [register_block(0, [0, 124], ModbusFunctionCode.COPY_MULTIPLE_HOLDING_REGISTERS)]}, 'between 1 and 123'),
        ({BatteryMode.BLOCK: [register_block(0, [65535, 2], ModbusFunctionCode.COPY_MULTIPLE_HOLDING_REGISTERS)]}, 'Source start address'),
        ({BatteryMode.BLOCK: [register_block(65534, [0, 3], ModbusFunctionCode.COPY_MULTIPLE_HOLDING_REGISTERS)]}, 'Register address'),
        ({BatteryMode.BLOCK: [register_block(0, [1] * (MAX_VALUES_PER_BLOCK + 1))]}, 'are allowed'),
        ({BatteryMode.BLOCK: [register_block(0, [1])] * (MAX_BLOCKS + 1)}, 'are allowed'),
        ({mode: [full_block] * MAX_BLOCKS for mode in (BatteryMode.BLOCK, BatteryMode.NORMAL)}, 'are allowed'),
    ):
        tc.assert_config_update_rejected(BATTERY_PATH, modbus_battery(blocks), error_text)

    missing_mode = modbus_battery({})
    missing_mode[1]['table'][1]['battery_modes'].pop()
    tc.assert_config_update_rejected(BATTERY_PATH, missing_mode, '"battery_modes"', 'expected 6 but got 5')


def test_accepts_only_known_function_codes(tc: TestContext) -> None:
    known_codes = list(ModbusFunctionCode)
    # Split up to stay below the lowest register limits of all products.
    for codes in (known_codes[::2], known_codes[1::2]):
        battery = modbus_battery({
            mode: [register_block(0, [0, 1] if code in TWO_VALUE_FUNCTION_CODES else [1], code) for code in codes[mode::len(MODES)]]
            for mode in MODES
        })
        tc.api(BATTERY_PATH, battery)
        tc.assert_eq(battery, tc.api(BATTERY_PATH))

    for code in UNKNOWN_FUNCTION_CODES:
        blocks = [register_block(0, [1]), register_block(0, [1], code)]
        for mode in MODES:
            tc.assert_config_update_rejected(BATTERY_PATH, modbus_battery({mode: blocks}), 'Unknown function code')
        tc.assert_api_error('batteries_modbus_tcp/test_start', {
            'slot': 0, 'host': UNREACHABLE_HOST, 'port': 502, 'cookie': 1,
            'table': [BatteryModbusTCPTableID.CUSTOM, {
                'device_address': 1, 'repeat_interval': 60, 'mode': BatteryMode.BLOCK, 'effective_mode': BatteryMode.BLOCK,
                'register_blocks': blocks,
            }],
        }, 'Unbekannter Funktionscode')


def test_new_class_starts_with_default_config(tc: TestContext) -> None:
    tc.api(BATTERY_PATH, [BatteryClassID.MODBUS_TCP, None])
    tc.assert_eq(
        [BatteryClassID.MODBUS_TCP, {
            'display_name': '', 'host': '', 'port': 502, 'table': [BatteryModbusTCPTableID.NONE, None],
        }],
        tc.api(BATTERY_PATH),
    )


def test_battery_is_added_and_removed_by_reboot(tc: TestContext) -> None:
    with restored_by_reboot(tc, BATTERY_PATH):
        battery = sun_spec_battery()
        tc.api(BATTERY_PATH, battery)
        tc.assert_config_update_rejected(BATTERY_PATH, [max(BatteryClassID) + 1, None], 'Unknown union tag')
        tc.assert_eq(None, tc.api(STATE_PATH))

        tc.reboot()
        tc.assert_eq(battery, tc.api(BATTERY_PATH))
        tc.assert_eq(BatteryMode.NONE, tc.api(STATE_PATH)['mode'])

        tc.api(BATTERY_PATH, NO_BATTERY)
        tc.assert_ne(None, tc.api(STATE_PATH))

        tc.reboot()
        tc.assert_eq(NO_BATTERY, tc.api(BATTERY_PATH))
        tc.assert_eq(None, tc.api(STATE_PATH))


def test_battery_is_only_controlled_when_enabled(tc: TestContext) -> None:
    with restored_by_reboot(tc, ENABLED_PATH, BATTERY_PATH, *RULES_PATHS) as cleanup:
        for path in RULES_PATHS:
            tc.api(path, [])

        server = cleanup.enter_context(ModbusServer(tc.find_free_port(5020)))
        Thread(target=server.serve_forever, daemon=True).start()
        cleanup.callback(server.shutdown)

        battery = modbus_battery(
            {BatteryMode.BLOCK: [register_block(50, [1])], BatteryMode.NORMAL: [register_block(100, [1234, 65535])]},
            tc.get_local_ip(), server.server_address[1],
        )
        tc.api(BATTERY_PATH, battery)
        tc.api(ENABLED_PATH, {'enabled': False})

        tc.reboot()
        tc.assert_eq(battery, tc.api(BATTERY_PATH))
        tc.assert_eq({'enabled': False}, tc.api(ENABLED_PATH))
        tc.wait_for(lambda: tc.assert_eq(1, server.connections))

        tc.api(ENABLED_PATH, {'enabled': True})
        tc.assert_eq(BatteryMode.NONE, tc.api(CONTROL_MODE_PATH))
        tc.assert_eq(BatteryMode.NONE, tc.api(STATE_PATH)['active_mode'])
        tc.assert_eq([], server.writes)

        tc.reboot()
        tc.assert_eq({'enabled': True}, tc.api(ENABLED_PATH))
        tc.assert_eq(BatteryMode.NORMAL, tc.api(CONTROL_MODE_PATH))
        tc.wait_for(lambda: tc.assert_eq(BatteryMode.NORMAL, tc.api(STATE_PATH)['active_mode']))
        tc.assert_eq([(7, ModbusFunctionCode.WRITE_MULTIPLE_REGISTERS, 100, (1234, 65535))], server.writes)


if __name__ == '__main__':
    run_testsuite(locals())
