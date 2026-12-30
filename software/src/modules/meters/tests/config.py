#!/usr/bin/env -S uv run --group tests --script

from contextlib import ExitStack, contextmanager
from urllib.error import HTTPError

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.meters.generated.meter_class_id_enum import MeterClassID
from software.src.modules.meters.generated.meter_location_enum import MeterLocation
from software.src.modules.meters.generated.meter_value_id import MeterValueID


MAX_VALUES = 96
NO_METER = [MeterClassID.NONE, None]


def api_meter(*value_ids: int, name: str = 'Config test') -> list:
    return [MeterClassID.API, {
        'display_name': name, 'location': MeterLocation.OTHER, 'excluded': False, 'value_ids': list(value_ids),
    }]


def config_path(slot: int) -> str:
    return f'meters/{slot}/config'


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('meters', 'meters_api')


def free_slots(tc: TestContext, count: int) -> list[int]:
    slots = []
    slot = 0
    while len(slots) < count:
        try:
            if tc.api(config_path(slot))[0] == MeterClassID.NONE:
                slots.append(slot)
        except HTTPError as error:
            if error.code != 404:
                raise
            tc.skip(f'{count} free meter slots required')
        slot += 1
    return slots


@contextmanager
def configured_meters(tc: TestContext, configs: dict[int, list]):
    with ExitStack() as cleanup:
        cleanup.callback(tc.reboot)
        for slot, config in configs.items():
            cleanup.callback(tc.api, config_path(slot), tc.api(config_path(slot)))
            tc.api(config_path(slot), config)
        tc.reboot()
        yield


def test_rejects_malformed_config(tc: TestContext) -> None:
    slot, = free_slots(tc, 1)
    meter_class, meter_config = api_meter()
    incomplete_config = {field: value for field, value in meter_config.items() if field != 'location'}

    for config, error_text in (
        (meter_config, 'not an array'),
        ([meter_class], 'length != 2'),
        ([max(MeterClassID) + 1, None], 'Unknown union tag'),
        ([meter_class, incomplete_config], "missing key 'location'"),
        ([meter_class, meter_config | {'unknown': 1}], "unknown key 'unknown'"),
    ):
        tc.assert_config_update_rejected(config_path(slot), config, error_text)


def test_rejects_out_of_range_values(tc: TestContext) -> None:
    slot, = free_slots(tc, 1)
    meter_class, meter_config = api_meter()

    for field, value, error_text in (
        ('display_name', 'a' * 33, 'maximum length 32'),
        ('location', max(MeterLocation) + 1, 'allowed maximum'),
        ('value_ids', [65536], 'too big'),
        ('value_ids', [MeterValueID.VoltageL1N] * (MAX_VALUES + 1), f'only {MAX_VALUES} are allowed'),
    ):
        tc.assert_config_update_rejected(
            config_path(slot), [meter_class, meter_config | {field: value}], f'"{field}"', error_text,
        )


def test_new_class_starts_with_default_config(tc: TestContext) -> None:
    slot, = free_slots(tc, 1)
    tc.restore_before_teardown(config_path(slot))

    tc.api(config_path(slot), [MeterClassID.API, None])
    tc.assert_eq(
        [MeterClassID.API, {'display_name': '', 'location': MeterLocation.UNKNOWN, 'excluded': False, 'value_ids': []}],
        tc.api(config_path(slot)),
    )


def test_meters_are_added_and_removed_by_reboot(tc: TestContext) -> None:
    first, second = free_slots(tc, 2)
    value_ids = [MeterValueID.VoltageL1N, MeterValueID.FrequencyLAvg]
    configs = {first: api_meter(*value_ids, name='First'), second: api_meter(MeterValueID.VoltageL2N, name='Second')}

    with configured_meters(tc, configs):
        for slot, config in configs.items():
            tc.assert_eq(config, tc.api(config_path(slot)))
        tc.assert_eq(value_ids, tc.api(f'meters/{first}/value_ids'))
        tc.assert_eq([None, None], tc.api(f'meters/{first}/values'))

        tc.api(f'meters/{first}/update', [230.5, 50])
        tc.assert_eq([230.5, 50], tc.api(f'meters/{first}/values'))
        tc.assert_eq([None], tc.api(f'meters/{second}/values'))
        tc.assert_api_error(f'meters/{first}/update', [230.5], 'expected 2 but got 1')

        # The running meter keeps its values until the changed config is used after the reboot.
        tc.assert_config_update_rejected(config_path(first), [max(MeterClassID) + 1, None], 'Unknown union tag')
        tc.api(config_path(first), NO_METER)
        tc.assert_eq([230.5, 50], tc.api(f'meters/{first}/values'))

    for slot in configs:
        tc.assert_eq(NO_METER, tc.api(config_path(slot)))
        tc.assert_eq([], tc.api(f'meters/{slot}/value_ids'))
        tc.assert_api_error(f'meters/{slot}/update', [230.5], status=404)


def test_missing_values_are_calculated(tc: TestContext) -> None:
    slot, = free_slots(tc, 1)
    configured = {
        MeterValueID.CurrentL1ImExSum: 1, MeterValueID.CurrentL2ImExSum: 2, MeterValueID.CurrentL3ImExSum: 3,
        MeterValueID.PowerActiveL1Import: 100, MeterValueID.PowerActiveL1Export: 0,
        MeterValueID.PowerActiveL2Import: 0, MeterValueID.PowerActiveL2Export: 200,
        MeterValueID.PowerActiveL3Import: 300, MeterValueID.PowerActiveL3Export: 0,
    }
    calculated = {
        MeterValueID.PowerActiveL1ImExDiff: 100, MeterValueID.PowerActiveL2ImExDiff: -200, MeterValueID.PowerActiveL3ImExDiff: 300,
        MeterValueID.CurrentL1ImExDiff: 1, MeterValueID.CurrentL2ImExDiff: -2, MeterValueID.CurrentL3ImExDiff: 3,
        MeterValueID.PowerActiveLSumImExDiff: 200,
    }
    config = api_meter(*configured)

    with configured_meters(tc, {slot: config}):
        tc.assert_eq(config, tc.api(config_path(slot)))
        tc.api(f'meters/{slot}/update', list(configured.values()))
        values = dict(zip(tc.api(f'meters/{slot}/value_ids'), tc.api(f'meters/{slot}/values'), strict=True))
        tc.assert_eq(configured | calculated, values)


def test_last_reset_persists(tc: TestContext) -> None:
    resettable_slot, other_slot = free_slots(tc, 2)

    with configured_meters(tc, {
        resettable_slot: api_meter(MeterValueID.EnergyActiveLSumImExSumResettable),
        other_slot: api_meter(MeterValueID.EnergyActiveLSumImExSum),
    }):
        tc.assert_api_error(f'meters/{other_slot}/reset', None, status=404)

        before = tc.api(f'meters/{resettable_slot}/last_reset')
        tc.api(f'meters/{resettable_slot}/reset', None)
        after = tc.api(f'meters/{resettable_slot}/last_reset')
        tc.assert_ne(before, after)

        tc.reboot()
        tc.assert_eq(after, tc.api(f'meters/{resettable_slot}/last_reset'))


def test_default_meter_stays_removed_after_reboot(tc: TestContext) -> None:
    if tc.api(config_path(0))[0] == MeterClassID.NONE:
        tc.skip('A meter in slot 0 is required')

    with configured_meters(tc, {0: NO_METER}):
        tc.assert_eq(NO_METER, tc.api(config_path(0)))
        tc.assert_eq([], tc.api('meters/0/value_ids'))
    tc.assert_ne(NO_METER, tc.api(config_path(0)))


if __name__ == '__main__':
    run_testsuite(locals())
