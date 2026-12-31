#!/usr/bin/env -S uv run --group tests --script

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import partial
import math
import os
import struct
import time
from unittest.mock import Mock
from uuid import uuid4

from pymodbus.client import ModbusTcpClient
from pymodbus.constants import ExcCodes
from pymodbus.exceptions import ModbusException
from pymodbus.pdu import ExceptionResponse
from tinkerforge.ip_connection import base58decode

import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import TestContext, run_testsuite
from software.test_runner.testbox.testbox import TestBox
from software.src.modules.modbus_tcp.tests.modbus_constants import (
    AUTOSTART_BUTTON_SLOT,
    BENDER_FIRMWARE_VERSION,
    CHARGER_NOT_PLUGGED_IN,
    CHARGE_STATE_OBSERVATION_S,
    EVSE_V2_MIN_VERSION,
    EVSE_V3_MIN_VERSION,
    EVSE_V4_MIN_VERSION,
    EXTERNAL_PHASE_CONTROL_API,
    IEC_STATE_A,
    IEC_STATE_B,
    IEC_STATE_C,
    INDICATOR_LED_API,
    KEBA_CURRENT_LIMIT_HOLDING_REGISTER,
    KEBA_ENERGY_LIMIT_HOLDING_REGISTER,
    KEBA_ENERGY_WH_PER_REGISTER_UNIT,
    KEBA_FIRMWARE_VERSION,
    KEBA_PHASE_REQUEST_HOLDING_REGISTER,
    KEBA_PHASE_REQUEST_VALUES,
    KEBA_STATION_DISABLED,
    KEBA_STATION_ENABLED,
    KEBA_STATION_ENABLE_HOLDING_REGISTER,
    KEBA_TEST_CURRENT_MA,
    KEBA_TEST_ENERGY_LIMIT,
    METER_PHASE_CURRENT_INDEX,
    METER_PHASE_VOLTAGE_INDEX,
    METER_RESET_TIMEOUT_S,
    MILLIAMPS_PER_AMP,
    MILLIWATTS_PER_WATT,
    MIN_CHARGING_CURRENT_MA,
    MODBUS_CONFIG_API,
    MODBUS_CURRENT_SLOT,
    MODBUS_RELEASE_SLOT,
    MODBUS_SLOT_ACTIVE_API,
    MODBUS_WRITES_API,
    NFC_TYPE_2,
    NO_CURRENT_LIMIT_MA,
    ONE_WH_IN_KWH,
    PHASE_CONTROL_READY,
    PHASE_CONTROL_SWITCHING,
    PHASE_SWITCH_TIMEOUT_S,
    SINGLE_PHASE,
    STATE_C_REENTRY_TIMEOUT_S,
    THREE_PHASE,
    UINT16_BITS,
    UINT16_MAX,
    UINT32_MAX,
    WARP_AUTOSTART_BUTTON_COIL,
    WARP_CHARGE_RELEASE_COIL,
    WARP_CHARGE_RELEASE_HOLDING_REGISTER,
    WARP_CURRENT_LIMIT_HOLDING_REGISTER,
    WARP_GP_OUTPUT_COIL,
    WARP_IEC_STATE_INPUT_REGISTER,
    WARP_LED_INDICATION_HOLDING_REGISTER,
    WARP_METER_RESET_HOLDING_REGISTER,
    WARP_NFC_ACTION_HOLDING_REGISTER,
    WARP_NFC_BINARY_ID_INPUT_REGISTER,
    WARP_NFC_STAGING_HOLDING_REGISTER,
    WARP_NFC_STAGING_WORD_COUNT,
    WARP_NFC_START_ASCII,
    WARP_NFC_STOP_BINARY,
    WARP_NFC_TOGGLE_ASCII,
    WARP_NFC_TYPE_2_ASCII,
    WARP_NFC_TYPE_HOLDING_REGISTER,
    WARP_PHASE_COUNT_INPUT_REGISTER,
    WARP_PHASE_REQUEST_HOLDING_REGISTER,
    WARP_REBOOT_HOLDING_REGISTER,
    WARP_UNMAPPED_COIL,
    WARP_UNMAPPED_HOLDING_REGISTER,
    WATT_HOURS_PER_KWH,
)
from software.src.modules.modbus_tcp.tests.modbus_reader import (
    BENDER_REGISTER_MAP,
    KEBA_REGISTER_MAP,
    WARP_REGISTER_MAP,
    read_all_regs,
    unpack_registers,
)
from software.src.modules.modbus_tcp.generated.register_table_enum import RegisterTable


def decode_device_uid(uid):
    # UIDs through 257899 use Base58; their strings are at most three digits or start with "2".
    if len(uid) <= 3 or uid.startswith('2'):
        value = base58decode(uid)
        if value > 257899:
            raise ValueError(f'Invalid legacy device UID: {uid}')
    else:
        alphabet = 'ybndrfg8ejkmcpqxot1uwisza345h769'
        value = 0
        for digit in uid.lower():
            value = value * 32 + alphabet.index(digit)
        if not 257899 < value <= UINT32_MAX:
            raise ValueError(f'Invalid device UID: {uid}')
    return value


def test_uid_decoding(tc: TestContext):
    tc.assert_eq(257899, decode_device_uid('2jEx'))
    tc.assert_eq(257900, decode_device_uid('855c'))
    tc.assert_eq(267405, decode_device_uid('efrp'))
    tc.assert_eq(267405, decode_device_uid('EFRP'))
    tc.assert_eq(589824, decode_device_uid('1yyy'))


@dataclass
class ModbusSession:
    client: ModbusTcpClient
    cleanup: ExitStack


@contextmanager
def modbus_session(
    tc: TestContext,
    table,
    *,
    required_features,
    required_modules=(),
    testbox: TestBox | None = None,
    writes_enabled=False,
    restore_slot_currents=False,
    **config_overrides,
):
    available_features = set(tc.api('info/features'))
    missing_features = sorted(set(required_features) - available_features)
    if missing_features:
        tc.skip(f'Missing features: {", ".join(missing_features)}')

    available_modules = set(tc.api('info/modules'))
    missing_modules = sorted({'modbus_tcp', *required_modules} - available_modules)
    if missing_modules:
        tc.skip(f'Missing modules: {", ".join(missing_modules)}')

    original_writes = tc.api(MODBUS_WRITES_API)
    original_config = tc.api(MODBUS_CONFIG_API)
    session_config = {**original_config, 'enable': True, 'table': table, **config_overrides}
    # Use a one-second socket timeout and let the test runner handle retries.
    client = ModbusTcpClient(tc._esp_host, port=session_config['port'], timeout=1, retries=0)

    auto_start_api = 'evse/auto_start_charging'
    with ExitStack() as cleanup:
        cleanup.callback(tc.api, MODBUS_CONFIG_API, original_config)
        cleanup.callback(tc.api, MODBUS_WRITES_API, original_writes)
        if testbox is not None:
            original_auto_start = tc.api(auto_start_api)
            cleanup.callback(tc.api, auto_start_api, original_auto_start)

        try:
            if testbox is not None:
                testbox.set_cp('A')
                tc.api(auto_start_api, {'auto_start_charging': True})
            tc.wait_for(partial(assert_charger_idle, tc))

            cleanup.callback(stop_modbus_listener, tc, client, session_config)
            if restore_slot_currents:
                original_currents = read_modbus_slot_currents(tc)
                cleanup.callback(restore_modbus_slot_currents, tc, client, session_config, original_currents)
            start_modbus_listener(tc, client, session_config, writes_enabled)
            yield ModbusSession(client=client, cleanup=cleanup)
        finally:
            # Disconnect before restoring charging settings or removing test users.
            if testbox is not None:
                testbox.reset()


def assert_charger_idle(tc):
    state = tc.api('evse/state')
    tc.assert_eq(IEC_STATE_A, state['iec61851_state'])  # IEC state A.
    tc.assert_eq(CHARGER_NOT_PLUGGED_IN, state['charger_state'])  # Not Plugged In.


def start_modbus_listener(tc, client, config, writes_enabled):
    stop_modbus_listener(tc, client, config)
    set_modbus_writes(tc, writes_enabled)
    tc.api(MODBUS_CONFIG_API, config)


def stop_modbus_listener(tc, client, config):
    try:
        old_socket = client.socket
        tc.api(MODBUS_CONFIG_API, {**config, 'enable': False})
        # Server shutdown closes existing clients as well as the listening socket.
        if old_socket is not None:
            tc.wait_for(partial(assert_modbus_socket_disconnected, tc, old_socket))
    finally:
        client.close()


def set_modbus_writes(tc, enabled):
    tc.api(MODBUS_WRITES_API, {'enabled': enabled})
    tc.wait_for(lambda: tc.assert_eq(enabled, tc.api(MODBUS_SLOT_ACTIVE_API)))


def read_modbus_slot_currents(tc):
    slots = tc.api('evse/slots')
    return slots[MODBUS_CURRENT_SLOT]['max_current'], slots[MODBUS_RELEASE_SLOT]['max_current']


def restore_modbus_slot_currents(tc, client, config, original_currents):
    if read_modbus_slot_currents(tc) == original_currents:
        return

    # WARP can restore the exact mA limit, including values Bender cannot express in whole amps.
    start_modbus_listener(tc, client, {**config, 'table': RegisterTable.WARP}, writes_enabled=True)
    wait_for_warp(tc, client)
    current, release_current = original_currents
    # Holding register 1000 restores charge release, followed by the current limit at 1002.
    words = u32_words(int(release_current > 0)) + u32_words(current)
    check_write(tc, client.write_registers(WARP_CHARGE_RELEASE_HOLDING_REGISTER, words))
    tc.wait_for(lambda: tc.assert_eq(original_currents, read_modbus_slot_currents(tc)))


def verify_register_blocks(tc, client, register_map):
    wait_for_modbus(tc, client, lambda: read_all_regs(client, register_map))


def build_register_readers(tc, client, register_map):
    readers_by_type = {}
    for block in register_map:
        readers = readers_by_type.setdefault(block.reg_type, {})
        for field_name in block.field_names:
            if field_name in readers:
                tc.fail(f'Duplicate {block.reg_type} field {field_name}')
            readers[field_name] = partial(read_register, client, block, field_name)
    return readers_by_type


def read_register(client, block, field_name):
    _, _, _, value = block.read_single(field_name, client)
    return value


def check_write(tc, response):
    if response.isError():
        tc.fail(f'Modbus write failed: {response}')


def check_registers(tc, response, expected):
    if response.isError():
        tc.fail(f'Modbus read failed: {response}')
    tc.assert_eq(expected, response.registers)


def check_registers_at(tc, read, address, expected):
    check_registers(tc, read(address, count=len(expected)), expected)


def check_bits(tc, response, expected):
    if response.isError():
        tc.fail(f'Modbus read failed: {response}')
    tc.assert_eq(expected, response.bits[:len(expected)])


def check_exception(tc, table, request, address, code, /, **kwargs):
    operation = f'{table} {request.__name__} at address {address}'
    try:
        response = request(address=address, **kwargs)
    except (ModbusException, OSError) as exc:
        tc.fail(f'{operation}: expected {code.name}, request failed: {exc}')
    if not isinstance(response, ExceptionResponse) or response.exception_code != code:
        tc.fail(f'{operation}: expected {code.name}, got {response}')


def u32_words(value):
    # A uint32 occupies two 16-bit registers, high word first.
    return [value >> UINT16_BITS, value & UINT16_MAX]


def read_u32(read, address):
    # Read the high and low 16-bit words of one uint32.
    response = read(address, count=2)
    if response.isError():
        raise ModbusException(f'Modbus read at {address} failed: {response}')
    high, low = response.registers
    return high << UINT16_BITS | low


def write_u32(tc, client, address, value):
    check_write(tc, client.write_registers(address, u32_words(value)))


def wait_for_modbus(tc, client, read):
    poll_delay = 0.1
    if client.socket is None:
        # Listener startup is asynchronous. Let it settle before the first TCP connection.
        time.sleep(1)
        poll_delay = 0.3
    return tc.wait_for(partial(read_modbus_or_fail, tc, client, read), poll_delay=poll_delay)


def read_modbus_or_fail(tc, client, read):
    try:
        return read()
    except (ModbusException, OSError) as exc:
        client.close()
        tc.fail(str(exc))


def enable_writes(tc, client, read):
    old_socket = client.socket
    if old_socket is None:
        tc.fail('Expected an open read-only Modbus connection')
    set_modbus_writes(tc, True)

    # Observe the restart on the existing socket before trying to reconnect.
    tc.wait_for(partial(assert_modbus_socket_disconnected, tc, old_socket))
    client.close()
    wait_for_modbus(tc, client, read)


def assert_modbus_socket_disconnected(tc, old_socket):
    old_socket.setblocking(False)
    try:
        pending_data = old_socket.recv(4096)
    except BlockingIOError:
        tc.fail('The Modbus connection is still open')
    except ConnectionResetError:
        return

    tc.assert_eq(b'', pending_data)


def wait_for_warp(tc, client):
    # WARP input registers 12-13 hold the uptime in seconds.
    read_uptime = partial(read_u32, client.read_input_registers, 12)
    wait_for_modbus(tc, client, read_uptime)
    return read_uptime


def verify_slots(tc, read_slots):
    slots = tc.api('evse/slots')
    # UINT32_MAX means inactive or absent from the model's list of charging slots.
    expected = [s['max_current'] if s['active'] else UINT32_MAX for s in slots]
    actual = read_slots()
    tc.assert_ge(len(expected), len(actual))
    tc.assert_eq(expected + [UINT32_MAX] * (len(actual) - len(expected)), actual)


def text_register(read):
    # Fixed-width text registers use NUL padding.
    return read().rstrip(b'\x00').decode('ascii')


def assert_phase_meter_values(tc, expected, actual, *, scale=1, tolerance=1):
    # By default, compare in the same units and allow one register unit of rounding.
    for api_value, register_value in zip(expected, actual, strict=True):
        if api_value is None:
            continue
        tc.assert_epsilon(api_value * scale, tolerance, register_value)


def assert_meter_value(tc, expected, actual, tolerance):
    if expected is None:
        tc.assert_true(math.isnan(actual))
    else:
        tc.assert_epsilon(expected, tolerance, actual)


def test_warp_registers(tc: TestContext):
    with modbus_session(
        tc, RegisterTable.WARP,
        required_features=('evse', 'meter', 'meter_phases', 'meter_all_values'),
        required_modules=('charge_tracker',),
        send_illegal_data_address=True,
    ) as session:
        register_map = [block for block in WARP_REGISTER_MAP if block.name != 'nfc_input_regs']
        # Check that the register blocks can be read in bulk before checking individual values.
        verify_register_blocks(tc, session.client, register_map)
        regs = build_register_readers(tc, session.client, register_map)
        verify_warp_registers(tc, regs)


def test_warp_read_only(tc: TestContext):
    with modbus_session(
        tc, RegisterTable.WARP, required_features=('evse',), ignore_writes=False,
    ) as session:
        wait_for_warp(tc, session.client)
        regs = build_register_readers(tc, session.client, WARP_REGISTER_MAP)
        verify_warp_read_only(tc, session.client, regs)


def test_warp_charge_control(tc: TestContext):
    testbox = tc.get_testbox()
    with modbus_session(
        tc, RegisterTable.WARP,
        required_features=('evse', 'meter'),
        required_modules=('charge_tracker',),
        testbox=testbox,
        restore_slot_currents=True,
        send_illegal_data_address=True,
        ignore_writes=False,
    ) as session:
        wait_for_warp(tc, session.client)
        regs = build_register_readers(tc, session.client, WARP_REGISTER_MAP)
        verify_warp_charge_control(tc, session.client, testbox, regs)


def test_warp_nfc(tc: TestContext):
    with modbus_session(
        tc, RegisterTable.WARP,
        required_features=('evse', 'nfc'),
        required_modules=('nfc_injection',),
        writes_enabled=True,
        send_illegal_data_address=True,
    ) as session:
        register_map = [block for block in WARP_REGISTER_MAP if block.name == 'nfc_input_regs']
        verify_register_blocks(tc, session.client, register_map)
        inputs = build_register_readers(tc, session.client, register_map)['input']
        verify_warp_nfc(tc, session.client, inputs)


def verify_warp_registers(tc, regs):
    # regs groups reader functions by register type. Calling a reader issues a
    # fresh Modbus request, including on retries by tc.wait_for.
    inputs, holding = regs['input'], regs['holding']

    tc.wait_for(lambda: tc.assert_eq(6, inputs['table_version']()))
    version, timestamp = tc.api('info/version/firmware').split('+')
    release, _, beta = version.partition('-beta.')
    major, minor, patch = map(int, release.split('.'))
    tc.wait_for(lambda: tc.assert_eq(major, inputs['firmware_major']()))
    tc.wait_for(lambda: tc.assert_eq(minor, inputs['firmware_minor']()))
    tc.wait_for(lambda: tc.assert_eq(patch, inputs['firmware_patch']()))
    # Release builds have beta number zero; the API build timestamp is hexadecimal.
    tc.wait_for(lambda: tc.assert_eq(int(beta or 0), inputs['firmware_beta']()))
    tc.wait_for(lambda: tc.assert_eq(int(timestamp, 16), inputs['firmware_build_ts']()))
    tc.wait_for(lambda: tc.assert_eq(decode_device_uid(tc.api('info/name/uid')), inputs['box_id']()))

    uptime = inputs['uptime']()
    tc.wait_for(lambda: tc.assert_gt(uptime, inputs['uptime']()))

    # Idle: IEC state A, Not Plugged In, UINT32_MAX for no user, and zero charge times.
    tc.wait_for(lambda: tc.assert_eq(IEC_STATE_A, inputs['iec_state']()))
    tc.wait_for(lambda: tc.assert_eq(CHARGER_NOT_PLUGGED_IN, inputs['charger_state']()))
    tc.wait_for(lambda: tc.assert_eq(UINT32_MAX, inputs['current_user']()))
    tc.wait_for(lambda: tc.assert_eq(0, inputs['start_time_min']()))
    tc.wait_for(lambda: tc.assert_eq(0, inputs['charging_time_sec']()))
    tc.wait_for(lambda: tc.assert_eq(tc.api('evse/state/allowed_charging_current'), inputs['max_current']()))
    tc.wait_for(partial(verify_slots, tc, inputs['slots']))

    tc.wait_for(lambda: tc.assert_eq(tc.api('meter/state/type'), inputs['meter_type']()))
    # Allow one unit of each measured quantity (W for power, kWh for energy).
    tc.wait_for(lambda: assert_meter_value(tc, tc.api('meter/values/power'), inputs['power'](), 1))
    tc.wait_for(lambda: assert_meter_value(tc, tc.api('meter/values/energy_rel'), inputs['energy_relative'](), 1))
    tc.wait_for(lambda: assert_meter_value(tc, tc.api('meter/values/energy_abs'), inputs['energy_absolute'](), 1))
    tc.wait_for(lambda: tc.assert_eq(0, inputs['energy_this_charge']()))  # No active charge.

    tc.wait_for(partial(verify_warp_meter_values, tc, inputs['meter_values']))

    # The command registers read as zero; the inactive Modbus slots read as UINT32_MAX.
    tc.wait_for(lambda: tc.assert_eq(0, holding['reboot']()))
    tc.wait_for(lambda: tc.assert_eq(0, holding['trigger_reset']()))
    tc.wait_for(lambda: tc.assert_eq(UINT32_MAX, holding['enable_charging_deprecated']()))
    tc.wait_for(lambda: tc.assert_eq(UINT32_MAX, holding['allowed_current']()))
    tc.wait_for(partial(verify_warp_led_registers, tc, holding))

    features = tc.api('info/features')
    discrete = regs['discrete']
    for feature in ('evse', 'meter', 'meter_phases', 'meter_all_values', 'phase_switch', 'nfc'):
        tc.wait_for(lambda: tc.assert_eq(feature in features, discrete[feature]()))
    evse_version = tc.api('evse/hardware_configuration/evse_version')
    # General-purpose output requires EVSE v2 or newer; inputs 3 and 4 are v2-only (20-29).
    tc.wait_for(lambda: tc.assert_eq(evse_version >= EVSE_V2_MIN_VERSION, discrete['gp_output_supported']()))
    supports_extra_inputs = EVSE_V2_MIN_VERSION <= evse_version < EVSE_V3_MIN_VERSION
    tc.wait_for(lambda: tc.assert_eq(supports_extra_inputs, discrete['input_3_supported']()))
    tc.wait_for(lambda: tc.assert_eq(supports_extra_inputs, discrete['input_4_supported']()))
    tc.wait_for(partial(verify_warp_meter_phases, tc, discrete))

    tc.wait_for(lambda: tc.assert_true(regs['coil']['enable_charging']()))


def verify_warp_led_registers(tc, holding):
    led = tc.api('evse/indicator_led')
    # Preserve the unsigned 32-bit wire representation (-1 means EVSE-controlled).
    tc.assert_eq(led['indication'] & UINT32_MAX, holding['led_blink_state']())
    tc.assert_eq(led['duration'], holding['led_blink_duration']())


def verify_warp_meter_phases(tc, discrete):
    phases = tc.api('meter/phases')
    for i, phase in enumerate(('one', 'two', 'three')):
        tc.assert_eq(phases['phases_connected'][i], discrete[f'phase_{phase}_connected']())
        tc.assert_eq(phases['phases_active'][i], discrete[f'phase_{phase}_active']())


def verify_warp_meter_values(tc, read_values):
    # Match the legacy meter array within one unit of each reading.
    for expected, actual in zip(tc.api('meter/all_values'), read_values(), strict=True):
        assert_meter_value(tc, expected, actual, 1)


def verify_warp_read_only(tc, client, regs):
    counter_api = 'modbus_tcp/error_counters/illegal_function'
    count = tc.api(counter_api)
    # Slots 9 and 10 (current limit and charge release) must stay unchanged after both rejected writes.
    slots = tc.api('evse/slots')[MODBUS_CURRENT_SLOT:MODBUS_RELEASE_SLOT + 1]
    check_exception(tc, 'WARP', client.write_coil, WARP_CHARGE_RELEASE_COIL, ExcCodes.ILLEGAL_FUNCTION, value=False)
    check_exception(
        tc, 'WARP', client.write_registers, WARP_CURRENT_LIMIT_HOLDING_REGISTER,
        ExcCodes.ILLEGAL_FUNCTION, values=u32_words(MIN_CHARGING_CURRENT_MA),
    )
    tc.wait_for(lambda: tc.assert_eq(count + 2, tc.api(counter_api)))  # One exception per write.
    tc.wait_for(lambda: tc.assert_eq(slots, tc.api('evse/slots')[MODBUS_CURRENT_SLOT:MODBUS_RELEASE_SLOT + 1]))
    tc.wait_for(lambda: tc.assert_true(regs['coil']['enable_charging']()))
    # The current-limit slot is still inactive.
    tc.wait_for(lambda: tc.assert_eq(UINT32_MAX, regs['holding']['allowed_current']()))


def test_warp_address_handling(tc: TestContext):
    for strict in (True, False):
        with modbus_session(
            tc, RegisterTable.WARP,
            required_features=('evse',),
            send_illegal_data_address=strict,
            ignore_writes=False,
        ) as session:
            client = session.client
            # The hexadecimal firmware timestamp spans input registers 8 (high) and 9 (low).
            # Read them separately to test both halves of a uint32.
            timestamp = int(tc.api('info/version/firmware').rsplit('+', 1)[1], 16)
            verify_timestamp_high_word = partial(
                check_registers_at, tc, client.read_input_registers, 8, [timestamp >> UINT16_BITS],
            )
            wait_for_modbus(tc, client, verify_timestamp_high_word)
            tc.wait_for(lambda: check_registers(tc, client.read_input_registers(9, count=1), [timestamp & UINT16_MAX]))

            counter_api = 'modbus_tcp/error_counters/illegal_data_address'
            count = tc.api(counter_api)
            # The first unmapped address after each block: permissive reads return zero or false.
            gaps = (
                (client.read_input_registers, 16, check_registers, [0]),  # Firmware information.
                (client.read_holding_registers, WARP_UNMAPPED_HOLDING_REGISTER, check_registers, [0]),
                (client.read_discrete_inputs, 9, check_bits, [False]),  # Feature flags.
                (client.read_coils, WARP_UNMAPPED_COIL, check_bits, [False]),  # Charging control.
            )
            for read, address, check_read, empty_value in gaps:
                if strict:
                    check_exception(tc, 'WARP', read, address, ExcCodes.ILLEGAL_ADDRESS, count=1)
                else:
                    tc.wait_for(lambda: check_read(tc, read(address, count=1), empty_value))
            expected_count = count + len(gaps) if strict else count
            tc.wait_for(lambda: tc.assert_eq(expected_count, tc.api(counter_api)))

            enable_writes(tc, client, verify_timestamp_high_word)
            tc.wait_for(lambda: tc.assert_eq(0, tc.api(counter_api)))  # The server restart cleared the counter.
            # Write two values to unmapped coils and holding registers to exercise both write paths.
            writes = (
                (client.write_coils, WARP_UNMAPPED_COIL, [True, False]),
                (client.write_registers, WARP_UNMAPPED_HOLDING_REGISTER, [0, 0]),
            )
            for write, address, values in writes:
                if strict:
                    check_exception(tc, 'WARP', write, address, ExcCodes.ILLEGAL_ADDRESS, values=values)
                else:
                    check_write(tc, write(address, values))
            tc.wait_for(lambda: tc.assert_eq(len(writes) if strict else 0, tc.api(counter_api)))


def test_warp_partial_holding_writes(tc: TestContext):
    with modbus_session(
        tc, RegisterTable.WARP,
        required_features=('evse', 'nfc'),
        writes_enabled=True,
        send_illegal_data_address=True,
        ignore_writes=False,
    ) as session:
        client = session.client
        # Holding register 4000 starts the NFC staging buffer; exercise its first four words.
        verify_empty_buffer = partial(
            check_registers_at, tc, client.read_holding_registers, WARP_NFC_STAGING_HOLDING_REGISTER, [0] * 4,
        )
        wait_for_modbus(tc, client, verify_empty_buffer)

        # Stage ASCII "01234567" without writing the tag type that triggers injection.
        initial_words = [0x3031, 0x3233, 0x3435, 0x3637]
        check_write(tc, client.write_registers(WARP_NFC_STAGING_HOLDING_REGISTER, initial_words))
        # Overwrite the low word of one uint32 and the high word of the next: "01234567" becomes "0189AB67".
        partial_write_address = WARP_NFC_STAGING_HOLDING_REGISTER + 1
        replacement_words = [0x3839, 0x4142]
        check_write(tc, client.write_registers(partial_write_address, replacement_words))
        tc.wait_for(partial(
            check_registers_at, tc, client.read_holding_registers, partial_write_address, replacement_words,
        ))
        tc.wait_for(partial(
            check_registers_at, tc, client.read_holding_registers, WARP_NFC_STAGING_HOLDING_REGISTER,
            [initial_words[0], *replacement_words, initial_words[-1]],
        ))


def wait_for_slot_current(tc, slot, current):
    tc.wait_for(lambda: tc.assert_eq(current, tc.api(f'evse/slots/{slot}/max_current')))


def verify_warp_charge_control(tc, client, testbox, regs):
    inputs, holding, coils = regs['input'], regs['holding'], regs['coil']
    # Slot 4 is the autostart button; slots 9 and 10 are the Modbus current limit and charge release.
    autostart_current = tc.api(f'evse/slots/{AUTOSTART_BUTTON_SLOT}/max_current')
    tc.wait_for(lambda: tc.assert_eq(autostart_current > 0, coils['autostart_button']()))

    # Enabling the server alone leaves the EVSE slots inactive.
    # IEC codes 0/1/2 mean A (disconnected), B (connected), and C (requests charging).
    testbox.set_cp('C')
    tc.wait_for(lambda: tc.assert_eq(IEC_STATE_C, inputs['iec_state']()))
    tc.wait_for(lambda: tc.assert_eq(3, inputs['charger_state']()))  # Charging.
    tc.wait_for(lambda: tc.assert_eq(0, inputs['current_user']()))  # Anonymous user.
    # Convert the host timestamp to minutes; allow one minute for rounding and clock skew.
    tc.wait_for(lambda: tc.assert_epsilon(time.time() // 60, 1, inputs['start_time_min']()))
    charging_time = tc.wait_for(lambda: tc.assert_gt(0, inputs['charging_time_sec']()))
    tc.wait_for(lambda: tc.assert_gt(charging_time, inputs['charging_time_sec']()))
    meter_start = tc.api('charge_tracker/current_charge/meter_start')
    # The meter reports kWh; allow 0.001 kWh (1 Wh) between the two readings.
    tc.wait_for(lambda: tc.assert_epsilon(
        tc.api('meter/values/energy_abs') - meter_start, ONE_WH_IN_KWH, inputs['energy_this_charge'](),
    ))

    enable_writes(tc, client, inputs['iec_state'])
    assert_iec_state_stable(tc, inputs['iec_state'], IEC_STATE_C, duration=CHARGE_STATE_OBSERVATION_S)

    # Unplugging returns to IEC A / Not Plugged In and clears the user and timestamps.
    testbox.set_cp('A')
    tc.wait_for(lambda: tc.assert_eq(IEC_STATE_A, inputs['iec_state']()))
    tc.wait_for(lambda: tc.assert_eq(CHARGER_NOT_PLUGGED_IN, inputs['charger_state']()))
    tc.wait_for(lambda: tc.assert_eq(UINT32_MAX, inputs['current_user']()))
    tc.wait_for(lambda: tc.assert_eq(0, inputs['start_time_min']()))
    tc.wait_for(lambda: tc.assert_eq(0, inputs['charging_time_sec']()))

    # Coil 1000 controls charge release: slot 10 is 0 mA when blocked, 32000 mA when released.
    check_write(tc, client.write_coil(WARP_CHARGE_RELEASE_COIL, False))
    wait_for_slot_current(tc, MODBUS_RELEASE_SLOT, 0)
    tc.wait_for(lambda: tc.assert_false(coils['enable_charging']()))
    testbox.set_cp('C')
    tc.wait_for(lambda: tc.assert_eq(IEC_STATE_B, inputs['iec_state']()))
    assert_iec_state_stable(tc, inputs['iec_state'], IEC_STATE_B, duration=CHARGE_STATE_OBSERVATION_S)
    check_write(tc, client.write_coil(WARP_CHARGE_RELEASE_COIL, True))
    wait_for_slot_current(tc, MODBUS_RELEASE_SLOT, NO_CURRENT_LIMIT_MA)
    tc.wait_for(lambda: tc.assert_true(coils['enable_charging']()))
    tc.wait_for(lambda: tc.assert_eq(IEC_STATE_C, inputs['iec_state']()))

    # Holding register 1002 sets the current limit: 6 A and 32 A permit C; 0 mA holds the car in B.
    for current, iec_state in (
        (MIN_CHARGING_CURRENT_MA, IEC_STATE_C),
        (0, IEC_STATE_B),
        (NO_CURRENT_LIMIT_MA, IEC_STATE_C),
    ):
        write_u32(tc, client, WARP_CURRENT_LIMIT_HOLDING_REGISTER, current)
        wait_for_slot_current(tc, MODBUS_CURRENT_SLOT, current)
        wait_for_slot_current(tc, MODBUS_RELEASE_SLOT, NO_CURRENT_LIMIT_MA)
        tc.wait_for(lambda: tc.assert_eq(current, holding['allowed_current']()))
        tc.wait_for(partial(verify_slots, tc, inputs['slots']))
        tc.wait_for(lambda: tc.assert_eq(iec_state, inputs['iec_state']()), timeout=STATE_C_REENTRY_TIMEOUT_S)

    # The deprecated charge-release register interprets even a current-limit value as a flag.
    for value, enabled_current, iec_state in (
        (MIN_CHARGING_CURRENT_MA, NO_CURRENT_LIMIT_MA, IEC_STATE_C),
        (0, 0, IEC_STATE_B),
        (1, NO_CURRENT_LIMIT_MA, IEC_STATE_C),
    ):
        write_u32(tc, client, WARP_CHARGE_RELEASE_HOLDING_REGISTER, value)
        wait_for_slot_current(tc, MODBUS_CURRENT_SLOT, NO_CURRENT_LIMIT_MA)
        wait_for_slot_current(tc, MODBUS_RELEASE_SLOT, enabled_current)
        tc.wait_for(lambda: tc.assert_eq(enabled_current, holding['enable_charging_deprecated']()))
        tc.wait_for(partial(verify_slots, tc, inputs['slots']))
        tc.wait_for(lambda: tc.assert_eq(iec_state, inputs['iec_state']()), timeout=STATE_C_REENTRY_TIMEOUT_S)

    # Coil 1001 toggles the autostart button slot between blocked (0 mA) and released (32 A).
    try:
        check_write(tc, client.write_coil(WARP_AUTOSTART_BUTTON_COIL, False))
        wait_for_slot_current(tc, AUTOSTART_BUTTON_SLOT, 0)
        tc.wait_for(lambda: tc.assert_false(coils['autostart_button']()))
        check_write(tc, client.write_coil(WARP_AUTOSTART_BUTTON_COIL, True))
        wait_for_slot_current(tc, AUTOSTART_BUTTON_SLOT, NO_CURRENT_LIMIT_MA)
        tc.wait_for(lambda: tc.assert_true(coils['autostart_button']()))
    finally:
        check_write(tc, client.write_coil(WARP_AUTOSTART_BUTTON_COIL, autostart_current > 0))


def verify_warp_nfc(tc, client, inputs):
    # Use a synthetic Type 2 tag at the register map's 10-byte ID limit.
    tc.api('nfc/inject_tag', {'tag_type': NFC_TYPE_2, 'tag_id': '01:23:45:67:89:AB:CD:EF:AB:CD'})
    tc.wait_for(lambda: tc.assert_eq('0123456789ABCDEFABCD', text_register(inputs['tag_id'])))
    # Input registers 4020-4025 expose the binary ID, two bytes per word with zero padding.
    tc.wait_for(partial(
        check_registers_at, tc, client.read_input_registers, WARP_NFC_BINARY_ID_INPUT_REGISTER,
        [0x0123, 0x4567, 0x89AB, 0xCDEF, 0xABCD, 0],
    ))
    tc.wait_for(lambda: tc.assert_eq('0002', text_register(inputs['tag_type'])))
    tc.wait_for(lambda: tc.assert_gt(0, inputs['tag_id_age']()))
    # Age is in milliseconds; age the first tag by two seconds before testing that a new tag resets it.
    age = tc.wait_for(lambda: tc.assert_gt(2000, inputs['tag_id_age']()))

    # A shorter, four-byte Type 2 tag replaces the previous ID.
    tc.api('nfc/inject_tag', {'tag_type': NFC_TYPE_2, 'tag_id': '01:23:45:68'})
    tc.wait_for(lambda: tc.assert_lt(age, inputs['tag_id_age']()))
    tc.wait_for(lambda: tc.assert_eq('01234568', text_register(inputs['tag_id'])))

    tag_id = '0102030405060708090A'
    # Holding registers 4000-4009 stage 20 ASCII hex digits, two per word.
    tag_words = list(struct.unpack('>10H', tag_id.encode('ascii')))
    check_write(tc, client.write_registers(WARP_NFC_STAGING_HOLDING_REGISTER, tag_words))
    write_u32(tc, client, WARP_NFC_ACTION_HOLDING_REGISTER, WARP_NFC_TOGGLE_ASCII)
    # The 14-word staging buffer includes two words each for the action and tag type.
    tc.wait_for(partial(
        check_registers_at, tc, client.read_holding_registers, WARP_NFC_STAGING_HOLDING_REGISTER,
        [*tag_words, 0, WARP_NFC_TOGGLE_ASCII, 0, 0],
    ))
    write_u32(tc, client, WARP_NFC_TYPE_HOLDING_REGISTER, WARP_NFC_TYPE_2_ASCII)
    tc.wait_for(lambda: tc.assert_eq(tag_id, text_register(inputs['tag_id'])))
    tc.wait_for(partial(
        check_registers_at, tc, client.read_input_registers, WARP_NFC_BINARY_ID_INPUT_REGISTER,
        [0x0102, 0x0304, 0x0506, 0x0708, 0x090A, 0],
    ))
    # Writing the type triggers injection and clears all 14 staging words.
    tc.wait_for(partial(
        check_registers_at, tc, client.read_holding_registers, WARP_NFC_STAGING_HOLDING_REGISTER,
        [0] * WARP_NFC_STAGING_WORD_COUNT,
    ))

    # Stage only ASCII "0102" and inject a synthetic Type 4 tag ("04"); the binary tail stays zero.
    write_u32(tc, client, WARP_NFC_STAGING_HOLDING_REGISTER, 0x30313032)
    write_u32(tc, client, WARP_NFC_ACTION_HOLDING_REGISTER, WARP_NFC_TOGGLE_ASCII)
    write_u32(tc, client, WARP_NFC_TYPE_HOLDING_REGISTER, 0x3034)
    tc.wait_for(lambda: tc.assert_eq('0102', text_register(inputs['tag_id'])))
    tc.wait_for(lambda: tc.assert_eq('0004', text_register(inputs['tag_type'])))
    tc.wait_for(partial(
        check_registers_at, tc, client.read_input_registers, WARP_NFC_BINARY_ID_INPUT_REGISTER, [0x0102, 0, 0, 0, 0, 0],
    ))


def test_warp_button(tc: TestContext):
    testbox = tc.get_testbox()
    with modbus_session(tc, RegisterTable.WARP, required_features=('evse',), testbox=testbox) as session:
        client = session.client
        verify_button = partial(verify_warp_button, tc, client)

        testbox.set_button_pressed(False)
        released = wait_for_modbus(tc, client, lambda: verify_button(False))
        testbox.set_button_pressed(True)
        pressed = tc.wait_for(
            lambda: verify_button(True, changed='button_press_time', old_time=released['button_press_time'])
        )
        testbox.set_button_pressed(False)
        tc.wait_for(
            lambda: verify_button(False, changed='button_release_time', old_time=pressed['button_release_time'])
        )


def verify_warp_button(tc, client, pressed, *, changed=None, old_time=None):
    # Keep each button-state API read to one second so it can be polled.
    state = tc.api('evse/button_state', timeout=1)
    tc.assert_eq(pressed, state['button_pressed'])
    if changed is not None:
        tc.assert_ne(old_time, state[changed])
    check_bits(tc, client.read_discrete_inputs(1102, count=1), [pressed])  # Button pressed flag.
    # Input registers 1100-1103 hold the two uint32 press/release timestamps.
    check_registers(
        tc, client.read_input_registers(1100, count=4),
        u32_words(state['button_press_time']) + u32_words(state['button_release_time']),
    )
    return state


def test_warp_shutdown_input(tc: TestContext):
    version = tc.api('evse/hardware_configuration/evse_version')
    # The testbox shutdown input is supported on WARP2 (20-29) and WARP3 (30-39).
    if not EVSE_V2_MIN_VERSION <= version < EVSE_V4_MIN_VERSION:
        tc.skip('Requires a WARP2 or WARP3 shutdown input')
    testbox = tc.get_testbox()
    with modbus_session(tc, RegisterTable.WARP, required_features=('evse',), testbox=testbox) as session:
        client = session.client
        closed = testbox.is_gpio_shutdown_closed()
        verify_input = partial(verify_warp_shutdown_input, tc, client)

        wait_for_modbus(tc, client, lambda: verify_input(closed))
        for state in (not closed, closed):
            testbox.set_gpio_shutdown_closed(state)
            tc.wait_for(lambda: verify_input(state))


def verify_warp_shutdown_input(tc, client, closed):
    # Discrete input 1100 reports the shutdown pin level, low when the contact closes.
    check_bits(tc, client.read_discrete_inputs(1100, count=1), [not closed])


def test_warp_general_purpose_io(tc: TestContext):
    if 'evse_gp_output' not in tc.api('info/features'):
        tc.skip('Missing features: evse_gp_output')
    testbox = tc.get_testbox()
    with modbus_session(
        tc, RegisterTable.WARP,
        required_features=('evse', 'evse_gp_output'),
        testbox=testbox,
        writes_enabled=True,
    ) as session:
        client = session.client
        wait_for_warp(tc, client)
        input_closed = testbox.is_gpio_input_closed()
        output_api = 'evse/gp_output'
        output = tc.api(output_api)
        session.cleanup.callback(tc.api, output_api, output)

        # Discrete input 1101 reports the GP input pin level, low when the contact closes.
        for closed in (not input_closed, input_closed):
            testbox.set_gpio_input_closed(closed)
            tc.wait_for(lambda: check_bits(tc, client.read_discrete_inputs(1101, count=1), [not closed]))

        high_impedance = bool(output['gp_output'])
        # Coil 1100 drives the GP output: true for high impedance, false for closed.
        for state in (not high_impedance, high_impedance):
            check_write(tc, client.write_coil(WARP_GP_OUTPUT_COIL, state))
            tc.wait_for(partial(verify_warp_gp_output, tc, client, testbox, output_api, state))


def verify_warp_gp_output(tc, client, testbox, output_api, high_impedance):
    tc.assert_eq(high_impedance, testbox.is_gpio_output_closed())
    tc.assert_eq(int(high_impedance), tc.api(output_api + '/gp_output'))
    check_bits(tc, client.read_coils(WARP_GP_OUTPUT_COIL, count=1), [high_impedance])


def test_warp_indicator_led(tc: TestContext):
    with modbus_session(
        tc, RegisterTable.WARP,
        required_features=('evse',),
        required_modules=('evse_led',),
        writes_enabled=True,
    ) as session:
        client = session.client
        config_api = 'evse/led_configuration'
        original_config = tc.api(config_api)
        session.cleanup.callback(tc.api, config_api, original_config)
        original_state = tc.api(INDICATOR_LED_API)
        session.cleanup.callback(tc.api, INDICATOR_LED_API, original_state)
        tc.api(config_api, {**original_config, 'enable_api': True})
        wait_for_warp(tc, client)

        # Use a dimmed PWM level of 64/255 for 10 seconds (duration is in ms).
        write_and_verify_warp_led(tc, client, 64, 10000)
        if 'rgb_led' in tc.api('info/features'):
            # Test a second PWM level, 128/255 for 12 seconds, with hue 251 degrees and 8-bit S/V.
            write_and_verify_warp_led(tc, client, 128, 12000, (251, 170, 125))


def write_and_verify_warp_led(tc, client, indication, duration, hsv=()):
    # Starting at holding register 1004, write indication, duration, and optional HSV together.
    words = [word for value in (indication, duration, *hsv) for word in u32_words(value)]
    sent_at = time.monotonic()
    check_write(tc, client.write_registers(WARP_LED_INDICATION_HOLDING_REGISTER, words))
    tc.wait_for(partial(verify_warp_led, tc, client, indication, duration, hsv, sent_at))


def verify_warp_led(tc, client, indication, duration, hsv, sent_at):
    state = tc.api(INDICATOR_LED_API)
    tc.assert_eq(indication, state['indication'])
    if hsv:
        tc.assert_eq(hsv, (state['color_h'], state['color_s'], state['color_v']))

    # Holding registers 1004 and 1006 start the uint32 indication and duration fields.
    tc.assert_eq(indication, read_u32(client.read_holding_registers, WARP_LED_INDICATION_HOLDING_REGISTER))
    modbus_duration = read_u32(client.read_holding_registers, 1006)
    # Compare remaining milliseconds with 100 ms of timing slack; 1 ms means the LED is still active.
    elapsed_ms = math.ceil((time.monotonic() - sent_at) * 1000)
    for remaining in (state['duration'], modbus_duration):
        tc.assert_ge(max(1, duration - elapsed_ms - 100), remaining)
        tc.assert_le(duration, remaining)


def phase_switch_control_available(tc):
    evse_version = tc.api('evse/hardware_configuration/evse_version')
    if evse_version >= EVSE_V2_MIN_VERSION and tc.api('evse/phases_connected/phases') <= SINGLE_PHASE:
        return False
    return tc.api(EXTERNAL_PHASE_CONTROL_API) == PHASE_CONTROL_READY


def test_phase_switch_control_available(tc: TestContext):
    values = {
        'evse/hardware_configuration/evse_version': EVSE_V4_MIN_VERSION,
        'evse/phases_connected/phases': SINGLE_PHASE,
        EXTERNAL_PHASE_CONTROL_API: PHASE_CONTROL_READY,
    }
    device = Mock()
    device.api.side_effect = values.__getitem__
    tc.wait_for(lambda: tc.assert_false(phase_switch_control_available(device)))
    values['evse/phases_connected/phases'] = THREE_PHASE
    tc.wait_for(lambda: tc.assert_true(phase_switch_control_available(device)))
    values[EXTERNAL_PHASE_CONTROL_API] = 3
    tc.wait_for(lambda: tc.assert_false(phase_switch_control_available(device)))


def test_warp_phase_switch(tc: TestContext):
    with modbus_session(
        tc, RegisterTable.WARP,
        required_features=('evse', 'phase_switch'),
        required_modules=('power_manager',),
        writes_enabled=True,
    ) as session:
        client = session.client
        # External control code 0 means ready; toggle between single- and three-phase charging.
        if not phase_switch_control_available(tc):
            tc.skip('External phase control is not available')
        original_phases = THREE_PHASE if tc.api('power_manager/low_level_state/is_3phase') else SINGLE_PHASE
        wait_for_warp(tc, client)

        tc.wait_for(partial(verify_warp_phases, tc, client, original_phases))
        other_phases = SINGLE_PHASE if original_phases == THREE_PHASE else THREE_PHASE
        try:
            switch_warp_phases(tc, client, other_phases, verify_switching=True)
        finally:
            # Give the physical phase switch up to 45 seconds before requesting the original mode.
            tc.wait_for(
                lambda: tc.assert_eq(PHASE_CONTROL_READY, tc.api(EXTERNAL_PHASE_CONTROL_API)),
                timeout=PHASE_SWITCH_TIMEOUT_S,
            )
            switch_warp_phases(tc, client, original_phases)


def verify_warp_phases(tc, client, phases):
    tc.assert_eq(PHASE_CONTROL_READY, tc.api(EXTERNAL_PHASE_CONTROL_API))
    tc.assert_eq(phases == THREE_PHASE, tc.api('power_manager/low_level_state/is_3phase'))
    # Input registers 3100-3103 report two uint32s: actual phase count and state (0 = ready).
    check_registers_at(
        tc, client.read_input_registers, WARP_PHASE_COUNT_INPUT_REGISTER, [0, phases, 0, PHASE_CONTROL_READY],
    )


def check_warp_phase_switch_started(tc, client, phases):
    response = client.read_input_registers(WARP_PHASE_COUNT_INPUT_REGISTER, count=4)
    if response.isError():
        tc.fail(f'Modbus read failed: {response}')
    _, current_phases, _, state = response.registers
    if state != PHASE_CONTROL_SWITCHING:
        tc.assert_eq((phases, PHASE_CONTROL_READY), (current_phases, state))


def switch_warp_phases(tc, client, phases, *, verify_switching=False):
    # Holding register 3100 requests 1 or 3 phases; the matching input register reports the result.
    write_u32(tc, client, WARP_PHASE_REQUEST_HOLDING_REGISTER, phases)
    if verify_switching:
        # Input register 3102 reports state 3 (Switching) as soon as the request is accepted.
        # Without a car, the switch can be done before the state is read.
        tc.wait_for(partial(check_warp_phase_switch_started, tc, client, phases))
    tc.wait_for(partial(
        check_registers_at, tc, client.read_holding_registers, WARP_PHASE_REQUEST_HOLDING_REGISTER, [0, phases],
    ))
    # Give the physical switch up to 45 seconds to reach the requested phase count.
    tc.wait_for(partial(verify_warp_phases, tc, client, phases), timeout=PHASE_SWITCH_TIMEOUT_S)


def test_warp_nfc_charge_actions(tc: TestContext):
    testbox = tc.get_testbox()
    with modbus_session(
        tc, RegisterTable.WARP,
        required_features=('evse', 'nfc'),
        required_modules=('charge_authorization', 'charge_tracker', 'nfc_injection', 'users'),
        testbox=testbox,
        writes_enabled=True,
    ) as session:
        client = session.client
        wait_for_warp(tc, client)
        # Six random hex digits plus a two-digit case number make each synthetic tag ID four bytes.
        nonce = uuid4().hex[:6]
        user_id = tc.create_test_user(
            username=f'modbus-{nonce}', display_name='Modbus NFC test', current_ma=MIN_CHARGING_CURRENT_MA,
        )
        session.cleanup.callback(tc.api, 'users/remove', {'id': user_id})

        # Assign one NFC Forum Type 2 tag to each of the four injection cases.
        tag_ids = [bytes.fromhex(f'{nonce}{i:02X}').hex(':').upper() for i in range(4)]
        tags = [{'tag_type': NFC_TYPE_2, 'tag_id': tag_id, 'user_id': user_id} for tag_id in tag_ids]
        nfc_config = tc.api('nfc/config')
        session.cleanup.callback(tc.api, 'nfc/config', nfc_config)
        tc.api('nfc/config', {**nfc_config, 'authorized_tags': [*nfc_config['authorized_tags'], *tags]})
        user_api = 'evse/user_enabled'
        original_user_config = tc.api(user_api)
        session.cleanup.callback(tc.api, user_api, original_user_config)
        tc.api(user_api, {'enabled': True})
        # Slot 6 enforces user authorization and the user's current limit.
        tc.wait_for(lambda: tc.assert_true(tc.api('evse/slots/6/active')))

        # Input register 1000 starts the uint32 IEC state: B (1) is connected and C (2) requests charging.
        read_iec_state = partial(read_u32, client.read_input_registers, WARP_IEC_STATE_INPUT_REGISTER)
        inject = partial(inject_warp_nfc_action, tc, client)

        session.cleanup.callback(wait_for_charge_end, tc)
        testbox.set_cp('C')
        tc.wait_for(lambda: tc.assert_eq(IEC_STATE_B, read_iec_state()))

        inject(tag_ids[0], WARP_NFC_STOP_BINARY)  # Binary action 2 is stop-only; it must not start a charge.
        assert_iec_state_stable(tc, read_iec_state, IEC_STATE_B)
        inject(tag_ids[1], WARP_NFC_START_ASCII)  # ASCII action suffix "01" is start-only.
        tc.wait_for(lambda: tc.assert_eq(IEC_STATE_C, read_iec_state()))
        tc.wait_for(lambda: tc.assert_eq(user_id, tc.api('charge_tracker/current_charge/user_id')))
        # Let the charging state settle for three seconds before testing the next tag.
        tc.wait_for(lambda: tc.assert_gt(3000, tc.api('evse/low_level_state/time_since_state_change')))

        inject(tag_ids[2], WARP_NFC_START_ASCII)  # Start-only must not stop a charge.
        assert_iec_state_stable(tc, read_iec_state, IEC_STATE_C)
        inject(tag_ids[3], WARP_NFC_STOP_BINARY)  # Stop-only.
        tc.wait_for(lambda: tc.assert_eq(IEC_STATE_B, read_iec_state()))


def inject_warp_nfc_action(tc, client, tag_id, action):
    tag_chars = tag_id.replace(':', '').encode('ascii')
    # Stage the four-byte ID as eight ASCII hex characters in four words.
    check_write(tc, client.write_registers(WARP_NFC_STAGING_HOLDING_REGISTER, list(struct.unpack('>4H', tag_chars))))
    write_u32(tc, client, WARP_NFC_ACTION_HOLDING_REGISTER, action)  # Action field in the staging buffer.
    write_u32(tc, client, WARP_NFC_TYPE_HOLDING_REGISTER, WARP_NFC_TYPE_2_ASCII)  # Type 2 ("02") triggers injection.
    # Index 0 is the most recently seen tag.
    tc.wait_for(lambda: tc.assert_eq(tag_id, tc.api('nfc/seen_tags/0/tag_id')))


def assert_iec_state_stable(tc, read_iec_state, expected, *, duration=1):
    deadline = time.monotonic() + duration
    while True:
        # Check each sample so a later recovery cannot hide a transient state change.
        state = read_iec_state()
        tc.wait_for(partial(tc.assert_eq, expected, state))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.1, remaining))


def wait_for_charge_end(tc):
    tc.wait_for(lambda: tc.assert_eq(-1, tc.api('charge_tracker/current_charge/user_id')))  # No active user.


def test_warp_reboot(tc: TestContext):
    with modbus_session(tc, RegisterTable.WARP, required_features=('evse',), writes_enabled=True) as session:
        client = session.client
        read_uptime = wait_for_warp(tc, client)
        # Start from at least 15 seconds of uptime so a successful reboot is distinguishable.
        # Allow 20 seconds to reach that baseline.
        uptime_before_reboot = tc.wait_for(lambda: tc.assert_ge(15, read_uptime()), timeout=20)
        write_u32(tc, client, WARP_REBOOT_HOLDING_REGISTER, 0)  # Zero is not a valid command for the reboot register.
        tc.wait_for(lambda: tc.assert_ge(uptime_before_reboot, read_uptime()))

        # The reboot also restarts the EVSE. Its single-phase fallback disconnects CP if a later test plugs in a vehicle.
        # Wait for it even if this test fails after the reboot.
        session.cleanup.callback(tc.wait_for_evse_phases_settled)
        write_u32(tc, client, WARP_REBOOT_HOLDING_REGISTER, 0x012EB007)  # The WARP reboot command token.
        client.close()
        # Give the reboot two seconds to begin before polling the HTTP API.
        tc.wait_for_reboot(pre_reboot_delay=2)
        wait_for_modbus(tc, client, lambda: tc.assert_lt(uptime_before_reboot, read_uptime()))


def test_warp_meter_reset(tc: TestContext):
    # Only the literal value "1" opts in to this destructive meter reset.
    if os.environ.get('MODBUS_TCP_TEST_ALLOW_METER_RESET') != '1':
        tc.skip('Set MODBUS_TCP_TEST_ALLOW_METER_RESET=1 to clear the test meter relative energy')
    with modbus_session(
        tc, RegisterTable.WARP, required_features=('evse', 'meter'), writes_enabled=True,
    ) as session:
        client = session.client
        wait_for_warp(tc, client)
        last_reset_api = 'meter/last_reset/last_reset'
        before = tc.api(last_reset_api)
        # Zero is not a valid reset command.
        write_u32(tc, client, WARP_METER_RESET_HOLDING_REGISTER, 0)
        tc.wait_for(lambda: tc.assert_eq(before, tc.api(last_reset_api)))

        # The token triggers a reset; give the reset timestamp and meter reading up to 20 seconds each.
        write_u32(tc, client, WARP_METER_RESET_HOLDING_REGISTER, 0x3E12E5E7)
        tc.wait_for(lambda: tc.assert_gt(before, tc.api(last_reset_api)), timeout=METER_RESET_TIMEOUT_S)

        tc.wait_for(partial(verify_warp_relative_energy, tc, client), timeout=METER_RESET_TIMEOUT_S)


def verify_warp_relative_energy(tc, client):
    # Input registers 2006-2007 hold relative energy as a float32 in kWh.
    response = client.read_input_registers(2006, count=2)
    if response.isError():
        tc.fail(f'Modbus read failed: {response}')
    energy, = unpack_registers('f', response.registers)
    tc.assert_epsilon(0, ONE_WH_IN_KWH, energy)  # At most 1 Wh after resetting the meter.


def test_keba(tc: TestContext):
    testbox = tc.get_testbox()
    with modbus_session(
        tc, RegisterTable.KEBA,
        required_features=('evse', 'meter', 'meter_all_values'),
        required_modules=('charge_limits',),
        testbox=testbox,
        send_illegal_data_address=False,
        ignore_writes=True,
    ) as session:
        client = session.client
        verify_register_blocks(tc, client, KEBA_REGISTER_MAP)
        holding = build_register_readers(tc, client, KEBA_REGISTER_MAP)['holding']

        tc.wait_for(lambda: tc.assert_eq(1, holding['charging_state']()))  # KEBA code for IEC state A.
        tc.wait_for(lambda: tc.assert_eq(3, holding['cable_state']()))  # Cable locked at the station only.
        tc.wait_for(lambda: tc.assert_eq(0, holding['error_code']()))  # No reported error.
        tc.wait_for(lambda: tc.assert_eq(decode_device_uid(tc.api('info/name/uid')), holding['serial_number']()))

        features = tc.api('info/features')
        slots = tc.api('evse/slots')
        jumper = tc.api('evse/hardware_configuration/jumper_configuration')
        # Encode jumper settings for 13/16/20/32 A into the thousands digit (0 = unmapped).
        supported_current = {2: 1000, 3: 2000, 4: 3000, 6: 4000}.get(jumper, 0)
        # 310100 is a c-series KC-P30 with cable; add 20 for a MID meter and 1 for RFID.
        tc.wait_for(lambda: tc.assert_eq(310100 + supported_current + 20 + int('nfc' in features), holding['features']()))
        tc.wait_for(lambda: tc.assert_eq(KEBA_FIRMWARE_VERSION, holding['firmware_version']()))
        tc.wait_for(lambda: tc.assert_eq(tc.api('evse/state/allowed_charging_current'), holding['max_current']()))
        # Slots 0 and 1 are the incoming and outgoing cable limits.
        max_hardware_current = min(slots[0]['max_current'], slots[1]['max_current'])
        tc.wait_for(lambda: tc.assert_eq(max_hardware_current, holding['max_hardware_current']()))

        # KEBA power is in mW (+/- 1 W); total energy is in tenths of a Wh (+/- 10 Wh).
        tc.wait_for(lambda: tc.assert_epsilon(
            tc.api('meter/values/power') * MILLIWATTS_PER_WATT, MILLIWATTS_PER_WATT, holding['power'](),
        ))
        tc.wait_for(lambda: tc.assert_epsilon(tc.api('meter/values/energy_abs') * 10000, 100, holding['total_energy']()))

        tc.wait_for(partial(verify_keba_meter_values, tc, holding))

        # With no active charge, there is no RFID tag or session energy to report.
        tc.wait_for(lambda: tc.assert_eq(0, holding['rfid_tag']()))
        tc.wait_for(lambda: tc.assert_eq(0, holding['charged_energy']()))
        can_switch = 'phase_switch' in features
        if can_switch:
            tc.wait_for(partial(verify_keba_phase_readback, tc, holding['phase_switching_state_read']))

        # KEBA state 3 is IEC C; cable state 7 means connected at both ends and locked.
        testbox.set_cp('C')
        tc.wait_for(lambda: tc.assert_eq(3, holding['charging_state']()))
        tc.wait_for(lambda: tc.assert_eq(7, holding['cable_state']()))
        tc.wait_for(lambda: tc.assert_eq(0, holding['error_code']()))
        testbox.set_cp('A')
        tc.wait_for(lambda: tc.assert_eq(1, holding['charging_state']()))  # Back to IEC A.
        # Wait for the charge tracker to also clear the current charge
        tc.wait_for(lambda: tc.assert_eq(-1, tc.api('charge_tracker/current_charge/user_id')))
        tc.wait_for(lambda: tc.assert_eq(0, tc.api('charge_limits/state/start_timestamp_ms')))

        verify_keba_writes(tc, client, holding, can_switch)


def verify_keba_meter_values(tc, holding):
    # Legacy meter indices 0-2 are L1-L3 voltages in V; 3-5 are currents in A.
    # KEBA uses whole volts (+/- 1 V) and mA (+/- 10 mA).
    meter_values = tc.api('meter/all_values')
    phase_voltages = meter_values[METER_PHASE_VOLTAGE_INDEX:METER_PHASE_VOLTAGE_INDEX + THREE_PHASE]
    assert_phase_meter_values(tc, phase_voltages, holding['voltages']())
    phase_currents = meter_values[METER_PHASE_CURRENT_INDEX:METER_PHASE_CURRENT_INDEX + THREE_PHASE]
    assert_phase_meter_values(tc, phase_currents, holding['currents'](), scale=MILLIAMPS_PER_AMP, tolerance=10)
    # Index 27 is total power factor; KEBA reports tenths of a percent, with one count of tolerance.
    if meter_values[27] is not None:
        tc.assert_epsilon(meter_values[27] * 10, 1, holding['power_factor']())


def verify_keba_phase_readback(tc, read_phases):
    expected = THREE_PHASE if tc.api('power_manager/low_level_state/is_3phase') else SINGLE_PHASE
    return tc.assert_eq(expected, read_phases())


def verify_keba_writes(tc, client, holding, can_switch):
    energy_api = 'charge_limits/active_limits/energy_wh'
    phase_request_api = 'power_manager/external_control/phases_wanted'
    energy = tc.api(energy_api)
    write = partial(write_keba_register, tc, client)
    check_slots = partial(check_keba_slots, tc)
    read_phases = holding['phase_switching_state_read']

    # Both Modbus slots default to 32000 mA (no restriction below 32 A).
    tc.wait_for(lambda: check_slots(NO_CURRENT_LIMIT_MA, NO_CURRENT_LIMIT_MA))
    ignored_api = 'modbus_tcp/error_counters/ignored_write'
    ignored = tc.api(ignored_api)
    write(KEBA_CURRENT_LIMIT_HOLDING_REGISTER, KEBA_TEST_CURRENT_MA)
    write(KEBA_ENERGY_LIMIT_HOLDING_REGISTER, KEBA_TEST_ENERGY_LIMIT)
    write(KEBA_STATION_ENABLE_HOLDING_REGISTER, KEBA_STATION_DISABLED)
    if can_switch:
        requested_phases = tc.api(phase_request_api)
        ignored_phases = SINGLE_PHASE if requested_phases == THREE_PHASE else THREE_PHASE
        write(KEBA_PHASE_REQUEST_HOLDING_REGISTER, KEBA_PHASE_REQUEST_VALUES[ignored_phases])
    # The write handler primes the feature cache: KEBA reports 3 with phase switching, 0 without it.
    tc.wait_for(lambda: tc.assert_eq(3 if can_switch else 0, holding['phase_switching_source_read']()))
    # Three writes are unconditional, and the phase request is the optional fourth.
    tc.wait_for(lambda: tc.assert_eq(ignored + 3 + int(can_switch), tc.api(ignored_api)))
    tc.wait_for(lambda: check_slots(NO_CURRENT_LIMIT_MA, NO_CURRENT_LIMIT_MA))
    tc.wait_for(lambda: tc.assert_eq(energy, tc.api(energy_api)))
    if can_switch:
        # The EVSE can change the physical phase count independently of the external request.
        tc.wait_for(lambda: tc.assert_eq(requested_phases, tc.api(phase_request_api)))
        tc.wait_for(partial(verify_keba_phase_readback, tc, read_phases))

    enable_writes(tc, client, holding['charging_state'])
    tc.wait_for(lambda: check_slots(NO_CURRENT_LIMIT_MA, NO_CURRENT_LIMIT_MA))
    tc.wait_for(lambda: tc.assert_eq(energy, tc.api(energy_api)))

    # Repeat with writes enabled, then restore charge release, the 32 A limit, and the old energy limit.
    with ExitStack() as restore:
        restore.callback(write, KEBA_STATION_ENABLE_HOLDING_REGISTER, KEBA_STATION_ENABLED)
        restore.callback(write, KEBA_CURRENT_LIMIT_HOLDING_REGISTER, NO_CURRENT_LIMIT_MA)
        restore.callback(tc.api, 'charge_limits/override_energy', {'energy_wh': energy})
        write(KEBA_CURRENT_LIMIT_HOLDING_REGISTER, KEBA_TEST_CURRENT_MA)
        write(KEBA_ENERGY_LIMIT_HOLDING_REGISTER, KEBA_TEST_ENERGY_LIMIT)
        write(KEBA_STATION_ENABLE_HOLDING_REGISTER, KEBA_STATION_DISABLED)
        tc.wait_for(lambda: check_slots(KEBA_TEST_CURRENT_MA, 0))
        tc.wait_for(lambda: tc.assert_eq(KEBA_TEST_ENERGY_LIMIT * KEBA_ENERGY_WH_PER_REGISTER_UNIT, tc.api(energy_api)))

    # External control code 0 means ready, which is not true on every testbox configuration.
    if not can_switch or not phase_switch_control_available(tc):
        return

    phases = tc.wait_for(partial(verify_keba_phase_readback, tc, read_phases))
    other_phases = SINGLE_PHASE if phases == THREE_PHASE else THREE_PHASE

    try:
        write(KEBA_PHASE_REQUEST_HOLDING_REGISTER, KEBA_PHASE_REQUEST_VALUES[other_phases])
        wait_for_keba_phases(tc, read_phases, other_phases)
    finally:
        tc.wait_for(
            lambda: tc.assert_eq(PHASE_CONTROL_READY, tc.api(EXTERNAL_PHASE_CONTROL_API)),
            timeout=PHASE_SWITCH_TIMEOUT_S,
        )
        write(KEBA_PHASE_REQUEST_HOLDING_REGISTER, KEBA_PHASE_REQUEST_VALUES[phases])
        wait_for_keba_phases(tc, read_phases, phases)


def write_keba_register(tc, client, address, value):
    check_write(tc, client.write_registers(address, [value]))


def check_keba_slots(tc, current, enabled_current):
    tc.assert_eq((current, enabled_current), read_modbus_slot_currents(tc))


def wait_for_keba_phases(tc, read_phases, expected):
    # Allow 45 seconds for the physical switch and another 10 for external control to report ready (0).
    tc.wait_for(lambda: tc.assert_eq(expected, read_phases()), timeout=PHASE_SWITCH_TIMEOUT_S)
    tc.wait_for(lambda: tc.assert_eq(PHASE_CONTROL_READY, tc.api(EXTERNAL_PHASE_CONTROL_API)), timeout=10)


def test_bender(tc: TestContext):
    with modbus_session(
        tc, RegisterTable.BENDER, required_features=('evse', 'meter_all_values'), restore_slot_currents=True,
    ) as session:
        client = session.client
        verify_register_blocks(tc, client, BENDER_REGISTER_MAP)
        holding = build_register_readers(tc, client, BENDER_REGISTER_MAP)['holding']
        tc.wait_for(lambda: tc.assert_eq(BENDER_FIRMWARE_VERSION, text_register(holding['firmware_version'])))
        tc.wait_for(lambda: tc.assert_eq(0, holding['ocpp_cp_state']()))  # Idle with no vehicle plugged in.
        tc.wait_for(lambda: tc.assert_eq([0, 0, 0, 0], holding['errorcodes']()))  # No error in any of the four fields.
        tc.wait_for(lambda: tc.assert_eq('0.14', text_register(holding['protocol_version'])))  # Fixed protocol revision for compatibility.
        tc.wait_for(lambda: tc.assert_eq(1, holding['vehicle_state']()))  # Bender encodes IEC A as 1.
        tc.wait_for(lambda: tc.assert_eq(0, holding['chargepoint_available']()))  # Operative.
        tc.wait_for(lambda: tc.assert_eq(0, holding['safe_current']()))  # The emulation leaves this field at zero.

        tc.wait_for(partial(verify_bender_meter_values, tc, holding))
        verify_bender_writes(tc, client, holding)


def verify_bender_meter_values(tc, holding):
    # Each tuple gives the legacy meter index for L1, scaling, and tolerance in register units.
    meter_values = tc.api('meter/all_values')
    for name, first, scale, tolerance in (
        ('energy', 67, WATT_HOURS_PER_KWH, 10),  # Import energy: kWh to Wh, +/- 10 Wh.
        ('power', 6, 1, 1),  # Active power: W, +/- 1 W.
        ('current', METER_PHASE_CURRENT_INDEX, MILLIAMPS_PER_AMP, 10),  # A to mA, +/- 10 mA.
        ('voltage', METER_PHASE_VOLTAGE_INDEX, 1, 1),  # Line-to-neutral voltage: V, +/- 1 V.
    ):
        expected = meter_values[first:first + THREE_PHASE]
        assert_phase_meter_values(tc, expected, holding[name](), scale=scale, tolerance=tolerance)

    # Index 30 feeds total import energy (kWh to Wh, +/- 10 Wh); index 24 is total power (W, +/- 1 W).
    tc.assert_epsilon(meter_values[30] * WATT_HOURS_PER_KWH, 10, holding['total_energy']())
    tc.assert_epsilon(meter_values[24], 1, holding['total_power']())


def verify_bender_writes(tc, client, holding):
    # The Modbus current slot is inactive before enabling writes.
    tc.wait_for(lambda: tc.assert_eq(0, holding['hems_limit']()))
    enable_writes(tc, client, holding['hems_limit'])

    # Holding register 1000 is the HEMS limit in A; test 13 A and 32 A against slot 9 in mA.
    for limit in (13, NO_CURRENT_LIMIT_MA // MILLIAMPS_PER_AMP):
        check_write(tc, client.write_registers(1000, [limit]))
        wait_for_slot_current(tc, MODBUS_CURRENT_SLOT, limit * MILLIAMPS_PER_AMP)
        tc.wait_for(lambda: tc.assert_eq(limit, holding['hems_limit']()))

    # Holding register 124 encodes availability: 1 blocks slot 10, 0 releases it to 32000 mA.
    for availability, current in ((1, 0), (0, NO_CURRENT_LIMIT_MA)):
        check_write(tc, client.write_register(124, availability))
        wait_for_slot_current(tc, MODBUS_RELEASE_SLOT, current)
        tc.wait_for(lambda: tc.assert_eq(availability, holding['chargepoint_available']()))


def test_compatibility_table_exceptions(tc: TestContext):
    # Each case gives the firmware version address and words, followed by an unmapped read address.
    # Bender zero-fills gaps even in strict mode; KEBA rejects them.
    bender_version_words = list(struct.unpack('>2H', BENDER_FIRMWARE_VERSION.encode('ascii')))
    tables = (
        (RegisterTable.BENDER, 'Bender', 100, bender_version_words, 102, False),
        (RegisterTable.KEBA, 'KEBA', 1018, u32_words(KEBA_FIRMWARE_VERSION), 1022, True),
    )
    for table, table_name, version_address, version, gap, reject_gap_read in tables:
        with modbus_session(
            tc, table,
            required_features=('evse',),
            writes_enabled=True,
            send_illegal_data_address=True,
            ignore_writes=False,
        ) as session:
            client = session.client
            verify_version = partial(check_registers_at, tc, client.read_holding_registers, version_address, version)
            wait_for_modbus(tc, client, verify_version)

            counters_api = 'modbus_tcp/error_counters'
            counters = tc.api(counters_api)
            # Use address zero in unsupported banks; mask-write targets the valid version register.
            unsupported = (
                (client.read_coils, 0, {'count': 1}),
                (client.read_discrete_inputs, 0, {'count': 1}),
                (client.read_input_registers, 0, {'count': 1}),
                (client.write_coils, 0, {'values': [False, False]}),
                (client.mask_write_register, version_address, {}),
            )
            for request, address, kwargs in unsupported:
                check_exception(tc, table_name, request, address, ExcCodes.ILLEGAL_FUNCTION, **kwargs)

            # Probe a two-word gap: Bender fills both words with zero, but neither table permits writing it.
            if reject_gap_read:
                check_exception(tc, table_name, client.read_holding_registers, gap, ExcCodes.ILLEGAL_ADDRESS, count=2)
            else:
                tc.wait_for(lambda: check_registers_at(tc, client.read_holding_registers, gap, [0, 0]))
            check_exception(tc, table_name, client.write_register, gap, ExcCodes.ILLEGAL_ADDRESS, value=0)

            counters['illegal_function'] += len(unsupported)
            # Both tables reject the gap write; only KEBA also rejects the gap read.
            counters['illegal_data_address'] += 1 + int(reject_gap_read)
            tc.wait_for(lambda: tc.assert_eq(counters, tc.api(counters_api)))
            tc.wait_for(verify_version)


if __name__ == '__main__':
    run_testsuite(locals())
