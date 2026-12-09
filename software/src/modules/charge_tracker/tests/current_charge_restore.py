#!/usr/bin/env -S uv run --group tests --script

"""Check that charge_tracker/current_charge survives an ESP reboot while a vehicle is charging or paused."""

import time
from contextlib import ExitStack

import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.charge_tracker.tests._common import make_standalone_charger, unplug_test_vehicle
from software.src.modules.charge_manager.generated.cm_phase_rotation_enum import CMPhaseRotation

RESTORE_TIMEOUT_S = 60

CHARGER_STATE_WAITING_FOR_RELEASE = 1
CHARGER_STATE_CHARGING = 3


def _current_charge(tc: TestContext) -> dict:
    return tc.api("charge_tracker/current_charge", timeout=3)


def _tracked_charges(tc: TestContext) -> int:
    return tc.api("charge_tracker/state/tracked_charges", timeout=3)


def _wait_for_charger_state(tc: TestContext, charger_state: int, timeout: float = 30) -> None:
    tc.wait_for(lambda: tc.assert_eq(charger_state, tc.api("evse/state/charger_state", timeout=3)), timeout=timeout, poll_delay=0.5)


def _wait_for_charge_user(tc: TestContext, user_id: int, timeout: float = 30) -> dict:
    def check() -> dict:
        cc = _current_charge(tc)
        tc.assert_eq(user_id, cc["user_id"])
        return cc

    return tc.wait_for(check, timeout=timeout, poll_delay=0.5)


def _assert_same_charge(tc: TestContext, before: dict, after: dict) -> None:
    for key in ("user_id", "meter_start", "timestamp_minutes", "evse_uptime_start", "charger_name"):
        tc.assert_eq(before[key], after[key])


def _reboot_and_check_restore(tc: TestContext, before: dict, charger_state: int) -> int:
    tracked_charges = _tracked_charges(tc)

    tc.api("reboot", "")
    tc.wait_for_reboot(9)

    _wait_for_charger_state(tc, charger_state)

    deadline = time.monotonic() + RESTORE_TIMEOUT_S
    after = _current_charge(tc)
    while after["user_id"] == -1 and time.monotonic() < deadline:
        time.sleep(1)
        after = _current_charge(tc)

    print(f"\n    before reboot: {before}\n    after reboot:  {after}")

    event_log = tc.http_request("GET", "/event_log", timeout=10).decode(errors="replace")
    for line in event_log.splitlines():
        if any(module in line for module in ("| users", "| charge_tracker", "| charge_manager")):
            print(f"    {line.strip()}")

    _assert_same_charge(tc, before, after)
    tc.assert_eq(tracked_charges, _tracked_charges(tc))
    return tracked_charges


def _check_resumed(tc: TestContext, before: dict, tracked_charges: int) -> None:
    _wait_for_charger_state(tc, CHARGER_STATE_CHARGING, timeout=60)

    _assert_same_charge(tc, before, _current_charge(tc))
    tc.assert_eq(tracked_charges, _tracked_charges(tc))


def _stop_charge_manager(tc: TestContext) -> None:
    # Shrinking the charger list while the manager is running crashes the firmware, so stop the manager first.
    tc.api("charge_manager/config_update", {**tc.api("charge_manager/config"), "enable_charge_manager": False})
    tc.reboot()


def _start_local_charge(tc: TestContext, cleanup: ExitStack) -> dict:
    tc.set_test_timeout(300)
    tc.require_modules("evse_common", "charge_tracker")
    testbox = tc.get_testbox()

    unplug_test_vehicle(tc, testbox)

    make_standalone_charger(tc, cleanup)

    tc.override_config(cleanup, "evse/user_enabled", {"enabled": False})
    tc.override_config(cleanup, "evse/auto_start_charging", {"auto_start_charging": True})
    tc.override_config(cleanup, "evse/global_current", {"current": 32000})
    cleanup.callback(unplug_test_vehicle, tc, testbox)

    testbox.set_cp("C")
    before = _wait_for_charge_user(tc, 0)
    _wait_for_charger_state(tc, CHARGER_STATE_CHARGING)
    return before


def _start_centrally_managed_charge(tc: TestContext, cleanup: ExitStack) -> dict:
    tc.set_test_timeout(500)
    tc.require_modules("evse_common", "charge_tracker", "charge_manager", "users")
    testbox = tc.get_testbox()

    unplug_test_vehicle(tc, testbox)

    cleanup.callback(tc.reboot)

    users = tc.api("users/config")
    user_id = users["next_user_id"]
    tc.assert_ne(0, user_id)
    tc.api("users/add", {
        "id": user_id,
        "roles": 0xFFFF,
        "current": 32000,
        "display_name": "Issue 491",
        "username": f"issue491_{int(time.time()) % 100000}",
        "digest_hash": "",
    })
    cleanup.callback(tc.api, "users/remove", {"id": user_id})

    tc.override_config(cleanup, "evse/user_enabled", {"enabled": False})
    tc.override_config(cleanup, "evse/auto_start_charging", {"auto_start_charging": True})
    # The available current falls back to the default after a reboot. Keep it at 0 A to check that a paused charge stays paused.
    tc.override_config(cleanup, "charge_manager/config", {
        "enable_charge_manager": True,
        "enable_central_management": True,
        "default_available_current": 0,
        "maximum_available_current": 32000,
        "chargers": [{"host": "127.0.0.1", "name": "local", "rot": CMPhaseRotation.UNKNOWN, "uid": 0}],
    })
    cleanup.callback(_stop_charge_manager, tc)
    tc.override_config(cleanup, "evse/management_enabled", {"enabled": True})

    tc.reboot()
    tc.wait_for(lambda: tc.assert_ne(0, tc.api("charge_manager/state")["chargers"][0]["lu"]), timeout=60, poll_delay=1)
    tc.api("charge_manager/available_current_update", {"current": 32000})

    cleanup.callback(unplug_test_vehicle, tc, testbox)
    testbox.set_cp("B")
    _wait_for_charger_state(tc, CHARGER_STATE_WAITING_FOR_RELEASE)

    tc.api("charge_manager/authorize_charger", {"charger_idx": 0, "user_id": user_id})
    testbox.set_cp("C")

    before = _wait_for_charge_user(tc, user_id, timeout=60)
    _wait_for_charger_state(tc, CHARGER_STATE_CHARGING, timeout=60)
    return before


def test_restore_without_central_management(tc: TestContext):
    with ExitStack() as cleanup:
        before = _start_local_charge(tc, cleanup)
        _reboot_and_check_restore(tc, before, CHARGER_STATE_CHARGING)


def test_restore_paused_without_central_management(tc: TestContext):
    with ExitStack() as cleanup:
        before = _start_local_charge(tc, cleanup)

        tc.api("evse/global_current_update", {"current": 0})
        _wait_for_charger_state(tc, CHARGER_STATE_WAITING_FOR_RELEASE)

        tracked_charges = _reboot_and_check_restore(tc, before, CHARGER_STATE_WAITING_FOR_RELEASE)

        tc.api("evse/global_current_update", {"current": 32000})
        _check_resumed(tc, before, tracked_charges)


def test_restore_with_central_management(tc: TestContext):
    with ExitStack() as cleanup:
        before = _start_centrally_managed_charge(tc, cleanup)

        # Without an update the available current falls back to the default of 0 A after the reboot.
        tc.api("charge_manager/config_update", {**tc.api("charge_manager/config"), "default_available_current": 32000})

        _reboot_and_check_restore(tc, before, CHARGER_STATE_CHARGING)


def test_restore_paused_with_central_management(tc: TestContext):
    with ExitStack() as cleanup:
        before = _start_centrally_managed_charge(tc, cleanup)

        tc.api("charge_manager/available_current_update", {"current": 0})
        _wait_for_charger_state(tc, CHARGER_STATE_WAITING_FOR_RELEASE, timeout=60)

        tracked_charges = _reboot_and_check_restore(tc, before, CHARGER_STATE_WAITING_FOR_RELEASE)

        tc.api("charge_manager/available_current_update", {"current": 32000})
        _check_resumed(tc, before, tracked_charges)


if __name__ == "__main__":
    run_testsuite(locals())
