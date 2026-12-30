#!/usr/bin/env -S uv run --group tests --script

from contextlib import ExitStack, contextmanager

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.cm_networking.generated.config_charge_mode_enum import ConfigChargeMode
from software.src.modules.power_manager.generated.battery_priority_enum import BatteryPriority


CONFIG_PATH = 'power_manager/config'
DYNAMIC_LOAD_CONFIG_PATH = 'power_manager/dynamic_load_config'
CONFIG_ERROR_FLAGS_PATH = 'power_manager/state/config_error_flags'
SUPPORTED_CHARGE_MODES_PATH = 'charge_manager/supported_charge_modes'
AUTOMATIC = 0
EXTERNAL_CONTROL = 3
CLOUD_FILTER_STRONG = 3
NO_BATTERY = 255
MAX_TARGET_POWER = 1048576
NO_MAX_CURRENT = 1 << 1
EXCESS_NO_METER = 1 << 3
DYNAMIC_LOAD_NO_METER = 1 << 4


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('power_manager', 'charge_manager', 'meters')
    if tc.api(CONFIG_PATH)['enabled']:
        tc.skip('Power manager tests require a disabled power manager')
    charge_manager = tc.api('charge_manager/config')
    if charge_manager['enable_charge_manager'] or charge_manager['maximum_available_current'] != 0:
        tc.skip('Power manager tests require a disabled charge manager without a maximum current')


@contextmanager
def enabled_power_manager(tc: TestContext, path: str, changes: dict):
    with ExitStack() as cleanup:
        cleanup.callback(tc.reboot)
        tc.override_config(cleanup, path, changes)
        tc.assert_false(tc.api(f'{CONFIG_PATH}/enabled'))
        tc.reboot()
        tc.assert_true(tc.api(f'{CONFIG_PATH}/enabled'))
        tc.assert_api_error(
            'charge_manager/available_current_update', {'current': 0}, 'if the Power Manager is enabled',
        )
        yield


def free_meter_slot(tc: TestContext) -> int:
    slot = tc.find_free_meter_slot()
    if slot < 0:
        tc.skip('One free meter slot required')
    return slot


def test_rejects_out_of_range_values(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    for field, value, error_text in (
        ('phase_switching_mode', 5, 'allowed maximum'),
        ('default_mode', len(ConfigChargeMode), 'allowed maximum'),
        ('meter_slot_grid_power', NO_BATTERY, 'allowed maximum'),
        ('meter_slot_battery_power', NO_BATTERY + 1, 'too big'),
        ('battery_mode', len(BatteryPriority), 'allowed maximum'),
        ('battery_deadzone', 65536, 'too big'),
        ('guaranteed_power', 65536, 'too big'),
        ('cloud_filter_mode', CLOUD_FILTER_STRONG + 1, 'allowed maximum'),
    ):
        tc.assert_config_update_rejected(CONFIG_PATH, original | {field: value}, f'"{field}"', error_text)


def test_target_power_is_limited_in_both_directions(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    for limit, outside in ((MAX_TARGET_POWER, MAX_TARGET_POWER + 1), (-MAX_TARGET_POWER, -MAX_TARGET_POWER - 1)):
        config = original | {'target_power_from_grid': limit}
        tc.api(CONFIG_PATH, config)
        tc.assert_eq(config, tc.api(CONFIG_PATH))
        tc.assert_config_update_rejected(
            CONFIG_PATH, original | {'target_power_from_grid': outside}, 'Target power from grid must be within',
        )


def test_obsolete_phase_switching_modes_become_automatic(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    for mode in (1, 2, 4):
        tc.api(CONFIG_PATH, original | {'phase_switching_mode': EXTERNAL_CONTROL})
        tc.assert_eq(EXTERNAL_CONTROL, tc.api(f'{CONFIG_PATH}/phase_switching_mode'))
        tc.api(CONFIG_PATH, original | {'phase_switching_mode': mode})
        tc.assert_eq(AUTOMATIC, tc.api(f'{CONFIG_PATH}/phase_switching_mode'))


def test_excess_charging_rejects_external_control(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    config = original | {'phase_switching_mode': EXTERNAL_CONTROL, 'excess_charging_enable': False}

    tc.api(CONFIG_PATH, config)
    tc.assert_eq(config, tc.api(CONFIG_PATH))
    tc.assert_config_update_rejected(
        CONFIG_PATH, config | {'excess_charging_enable': True}, "Can't enable excess charging",
    )


def test_excess_charging_requires_separate_battery_meter(tc: TestContext) -> None:
    original = tc.restore_before_teardown(CONFIG_PATH)
    config = original | {'meter_slot_battery_power': original['meter_slot_grid_power'], 'excess_charging_enable': False}

    tc.api(CONFIG_PATH, config)
    tc.assert_eq(config, tc.api(CONFIG_PATH))
    tc.assert_config_update_rejected(
        CONFIG_PATH, config | {'excess_charging_enable': True}, 'cannot use the same power meter',
    )


def test_dynamic_load_config_rejects_out_of_range_values(tc: TestContext) -> None:
    original = tc.restore_before_teardown(DYNAMIC_LOAD_CONFIG_PATH)
    for field, value in (('meter_slot_grid_currents', 255), ('safety_margin_pct', 51)):
        tc.assert_config_update_rejected(
            DYNAMIC_LOAD_CONFIG_PATH, original | {field: value}, f'"{field}"', 'allowed maximum',
        )


def test_dynamic_load_currents_are_checked_only_when_enabled(tc: TestContext) -> None:
    original = tc.restore_before_teardown(DYNAMIC_LOAD_CONFIG_PATH)
    for current_limit, largest_consumer, error_text in (
        (15999, 15999, 'Must be at least 16A'),
        (524288, 32000, 'Must be at most 524A'),
        (16000, 16001, 'cannot be above grid current limit'),
    ):
        config = original | {
            'enabled': False, 'current_limit': current_limit, 'largest_consumer_current': largest_consumer,
        }
        tc.api(DYNAMIC_LOAD_CONFIG_PATH, config)
        tc.assert_eq(config, tc.api(DYNAMIC_LOAD_CONFIG_PATH))
        tc.assert_config_update_rejected(DYNAMIC_LOAD_CONFIG_PATH, config | {'enabled': True}, error_text)

    for current in (16000, 524287):
        config = original | {'enabled': True, 'current_limit': current, 'largest_consumer_current': current}
        tc.api(DYNAMIC_LOAD_CONFIG_PATH, config)
        tc.assert_eq(config, tc.api(DYNAMIC_LOAD_CONFIG_PATH))


def test_disabled_config_persists_after_rejected_update(tc: TestContext) -> None:
    config = tc.restore_before_teardown(CONFIG_PATH) | {
        'enabled': True,
        'phase_switching_mode': EXTERNAL_CONTROL,
        'default_mode': ConfigChargeMode.PV,
        'meter_slot_grid_power': 0,
        'meter_slot_battery_power': 1,
        'battery_mode': BatteryPriority.TARGET_SOC,
        'battery_target_soc': 80,
        'battery_inverted': True,
        'battery_deadzone': 250,
        'target_power_from_grid': -500,
        'guaranteed_power': 2000,
        'cloud_filter_mode': CLOUD_FILTER_STRONG,
    }
    dynamic_load_config = tc.restore_before_teardown(DYNAMIC_LOAD_CONFIG_PATH) | {
        'meter_slot_grid_currents': 0,
        'current_limit': 50000,
        'largest_consumer_current': 20000,
        'safety_margin_pct': 10,
    }

    tc.api(CONFIG_PATH, config)
    tc.api(DYNAMIC_LOAD_CONFIG_PATH, dynamic_load_config)
    tc.assert_config_update_rejected(
        CONFIG_PATH, config | {'excess_charging_enable': True, 'guaranteed_power': 3000}, "Can't enable excess charging",
    )

    tc.reboot()
    # The power manager decides at boot whether it is enabled and ignores the configured value.
    tc.assert_eq(config | {'enabled': False}, tc.api(CONFIG_PATH))
    tc.assert_eq(dynamic_load_config, tc.api(DYNAMIC_LOAD_CONFIG_PATH))
    tc.assert_eq(0, tc.api(CONFIG_ERROR_FLAGS_PATH))


def test_excess_charging_enables_power_manager_after_reboot(tc: TestContext) -> None:
    tc.assert_false(ConfigChargeMode.PV in tc.api(SUPPORTED_CHARGE_MODES_PATH))
    changes = {'excess_charging_enable': True, 'meter_slot_grid_power': free_meter_slot(tc)}
    with enabled_power_manager(tc, CONFIG_PATH, changes):
        tc.assert_in(tc.api(SUPPORTED_CHARGE_MODES_PATH), ConfigChargeMode.PV)
        tc.assert_eq(EXCESS_NO_METER | NO_MAX_CURRENT, tc.api(CONFIG_ERROR_FLAGS_PATH))


def test_dynamic_load_enables_power_manager_after_reboot(tc: TestContext) -> None:
    changes = {'enabled': True, 'current_limit': 32000, 'meter_slot_grid_currents': free_meter_slot(tc)}
    with enabled_power_manager(tc, DYNAMIC_LOAD_CONFIG_PATH, changes):
        tc.assert_false(ConfigChargeMode.PV in tc.api(SUPPORTED_CHARGE_MODES_PATH))
        tc.assert_eq(DYNAMIC_LOAD_NO_METER | NO_MAX_CURRENT, tc.api(CONFIG_ERROR_FLAGS_PATH))


if __name__ == '__main__':
    run_testsuite(locals())
