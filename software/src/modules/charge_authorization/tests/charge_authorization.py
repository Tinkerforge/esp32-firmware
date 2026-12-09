#!/usr/bin/env -S uv run --group tests --script

from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from uuid import uuid4

from tinkerforge.bricklet_nfc import BrickletNFC
import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import JSON, TestContext, random_nfc_tag_id, run_testsuite
from software.test_runner.testbox.testbox import TestBox


AUTH_HISTORY = 'charge_authorization/last_seen'
CURRENT_CHARGE = 'charge_tracker/current_charge'
USER_SLOT = 'evse/slots/6'
REQUIRE_METER_SLOT = 'evse/slots/13'
IEC_STATE = 'evse/state/iec61851_state'
HISTORY_LENGTH = 3
IEC_STATE_A = 0
IEC_STATE_B = 1
IEC_STATE_C = 2
NO_CHARGE_USER = -1
TEST_CURRENT_MA = 6000
EV_START_DEADTIME_MS = 3000
NFC_STOP_DEBOUNCE_MS = 3000
METER_READY_TIMEOUT = 30


def suite_setup(tc: TestContext) -> None:
    tc.require_modules('charge_authorization', 'evse_common', 'cm_networking')


def new_test_tag() -> dict[str, str | int]:
    return {'tag_type': BrickletNFC.TAG_TYPE_TYPE2, 'tag_id': random_nfc_tag_id()}


def scan_test_tag(tc: TestContext) -> dict[str, JSON]:
    from software.src.modules.cm_networking.generated.cm_auth_type_enum import CMAuthType

    tag = new_test_tag()
    tc.api('nfc/inject_tag', tag)
    return {'auth_info': [CMAuthType.INJECTED_NFC, tag], 'seen_at': tc.api('nfc/seen_tags_at/0/seen_at')}


def new_test_mac() -> str:
    return '02:' + uuid4().bytes[:5].hex(':').upper()


def inject_test_ev(tc: TestContext, mac: str) -> None:
    from software.src.modules.cm_networking.generated.cm_auth_type_enum import CMAuthType

    tc.api('ev/inject_ev', {'mac': mac})
    tc.assert_eq([CMAuthType.INJECTED_EV, {'mac': mac}], tc.api(AUTH_HISTORY)[0]['auth_info'])


def wait_for_iec_state_age(tc: TestContext, age_ms: int) -> None:
    tc.wait_for(
        lambda: tc.assert_gt(age_ms, tc.api('evse/low_level_state/time_since_state_change')),
        timeout=10,
    )


def assert_charger_meter_ready(tc: TestContext) -> None:
    from software.src.modules.meters.generated.meter_value_id import MeterValueID

    # Value IDs the firmware reads the charger meter's energy from when a charge starts.
    charger_energy_value_ids = (
        MeterValueID.EnergyActiveLSumImport,
        MeterValueID.EnergyDCImport,
        MeterValueID.EnergyDCCharge,
        MeterValueID.EnergyActiveLSumImExSum,
        MeterValueID.EnergyDCImExSum,
        MeterValueID.EnergyDCChaDisSum,
    )

    require_meter = tc.api(REQUIRE_METER_SLOT)
    if not require_meter['active']:
        return

    # Starting a charge without a meter reading blocks charging until the meter reports again.
    tc.assert_gt(0, require_meter['max_current'])
    meter_slot = tc.api('evse/meter_config/slot')
    value_ids = tc.api(f'meters/{meter_slot}/value_ids')
    values = tc.api(f'meters/{meter_slot}/values')
    tc.assert_eq(len(value_ids), len(values))
    tc.assert_true(any(values[value_ids.index(v)] != None for v in charger_energy_value_ids if v in value_ids))


@contextmanager
def charge_testbox(tc: TestContext, *, require_ev: bool = False) -> Generator[TestBox, None, None]:
    modules = tc.require_modules('charge_tracker', 'meters')
    if require_ev and not modules.get('ev'):
        tc.skip('The EV module is not available')

    testbox = tc.get_testbox()
    tc.wait_for(lambda: assert_charger_meter_ready(tc), timeout=METER_READY_TIMEOUT)
    tc.assert_eq('A', testbox.get_cp())
    tc.wait_for_iec_state(IEC_STATE_A)
    tc.assert_eq(NO_CHARGE_USER, tc.api(f'{CURRENT_CHARGE}/user_id'))

    with ExitStack() as cleanup:
        # Keep the simulated vehicle in IEC 61851 mode.
        if modules.get('iso15118'):
            config = tc.api('iso15118/config')
            disabled = {**config, 'autocharge': False, 'read_soc': False, 'charge_via_iso15118': False}
            if disabled != config:
                cleanup.callback(tc.api, 'iso15118/config_update', config)
                tc.api('iso15118/config_update', disabled)

        cleanup.callback(tc.unplug_test_vehicle, testbox)
        yield testbox


def add_test_user(tc: TestContext, cleanup: ExitStack) -> int:
    user_id = tc.create_test_user(
        username=f'charge-auth-{uuid4().hex[:12]}',
        display_name='Charge authorization test', current_ma=TEST_CURRENT_MA,
    )
    cleanup.callback(tc.api, 'users/remove', {'id': user_id})
    return user_id


def test_history_keeps_three_newest_authorization_events(tc: TestContext) -> None:
    tc.require_modules('nfc_injection')
    tc.assert_eq(IEC_STATE_A, tc.api(IEC_STATE))
    scans = [scan_test_tag(tc) for _ in range(HISTORY_LENGTH + 1)]

    tc.assert_eq(list(reversed(scans[-HISTORY_LENGTH:])), tc.api(AUTH_HISTORY))


def test_nfc_charge_actions(tc: TestContext) -> None:
    tc.require_modules('nfc_injection')
    with ExitStack() as cleanup, charge_testbox(tc) as testbox:
        user_id = add_test_user(tc, cleanup)
        tags = [new_test_tag() for _ in range(4)]
        stop_while_idle, start, start_while_charging, stop = tags
        tc.override_config(cleanup, 'nfc/config', {
            'authorized_tags': [{**tag, 'user_id': user_id} for tag in tags],
        })
        tc.override_config(cleanup, 'evse/user_enabled', {'enabled': True})
        tc.override_config(cleanup, 'evse/auto_start_charging', {'auto_start_charging': True})
        tc.wait_for(lambda: tc.assert_true(tc.api(f'{USER_SLOT}/active')))

        testbox.set_cp('C')
        tc.wait_for_iec_state(IEC_STATE_B)

        tc.api('nfc/inject_tag_stop', stop_while_idle)
        tc.assert_eq(NO_CHARGE_USER, tc.api(f'{CURRENT_CHARGE}/user_id'))
        tc.assert_eq(IEC_STATE_B, tc.api(IEC_STATE))

        tc.api('nfc/inject_tag_start', start)
        tc.wait_for_iec_state(IEC_STATE_C)
        tc.assert_eq(user_id, tc.api(f'{CURRENT_CHARGE}/user_id'))

        # Wait until a stop would be accepted so the debounce cannot mask a wrong action.
        wait_for_iec_state_age(tc, NFC_STOP_DEBOUNCE_MS)
        tc.api('nfc/inject_tag_start', start_while_charging)
        tc.assert_eq(user_id, tc.api(f'{CURRENT_CHARGE}/user_id'))
        tc.assert_eq(IEC_STATE_C, tc.api(IEC_STATE))

        tc.api('nfc/inject_tag_stop', stop)
        tc.wait_for_iec_state(IEC_STATE_B)
        tc.assert_eq(NO_CHARGE_USER, tc.api(f'{CURRENT_CHARGE}/user_id'))


def test_injected_ev_is_replaced_and_cleared_on_unplug(tc: TestContext) -> None:
    from software.src.modules.cm_networking.generated.cm_auth_type_enum import CMAuthType

    with charge_testbox(tc, require_ev=True) as testbox:
        testbox.set_cp('B')
        tc.wait_for_iec_state(IEC_STATE_B)
        nfc_event = scan_test_tag(tc)
        replacement_mac = new_test_mac()

        inject_test_ev(tc, new_test_mac())
        inject_test_ev(tc, replacement_mac)

        history = tc.api(AUTH_HISTORY)
        tc.assert_eq(nfc_event, history[1])
        ev_entries = [entry['auth_info'][1] for entry in history if entry['auth_info'][0] == CMAuthType.INJECTED_EV]
        tc.assert_eq([{'mac': replacement_mac}], ev_entries)

    def assert_ev_event_removed() -> None:
        history = tc.api(AUTH_HISTORY)
        tc.assert_eq(nfc_event, history[0])
        tc.assert_false(any(entry['auth_info'][0] == CMAuthType.INJECTED_EV for entry in history))

    tc.wait_for(assert_ev_event_removed)


def test_only_configured_ev_authorizes_charging(tc: TestContext) -> None:
    from software.src.modules.cm_networking.generated.cm_auth_type_enum import CMAuthType

    with ExitStack() as cleanup, charge_testbox(tc, require_ev=True) as testbox:
        user_id = add_test_user(tc, cleanup)
        mac = new_test_mac()
        tc.override_config(cleanup, 'ev/config', {'evs': [{
            'name': 'Test EV',
            'mac': mac,
            'capacity': 60,
            'charging_efficiency': 0.92,
            'user_id': user_id,
        }]})
        tc.override_config(cleanup, 'evse/user_enabled', {'enabled': True})

        testbox.set_cp('B')
        tc.wait_for_iec_state(IEC_STATE_B)
        tc.wait_for(lambda: tc.assert_true(tc.api(f'{USER_SLOT}/active')))
        wait_for_iec_state_age(tc, EV_START_DEADTIME_MS)

        inject_test_ev(tc, new_test_mac())
        tc.assert_eq(NO_CHARGE_USER, tc.api(f'{CURRENT_CHARGE}/user_id'))
        tc.assert_eq(0, tc.api(f'{USER_SLOT}/max_current'))

        inject_test_ev(tc, mac)
        charge = tc.api(CURRENT_CHARGE)
        tc.assert_eq(user_id, charge['user_id'])
        tc.assert_eq(CMAuthType.INJECTED_EV, charge['authorization_type'])
        tc.assert_eq({'mac': mac}, charge['authorization_info'])
        tc.wait_for(lambda: tc.assert_eq(TEST_CURRENT_MA, tc.api(f'{USER_SLOT}/max_current')))


if __name__ == '__main__':
    run_testsuite(locals())
