#!/usr/bin/env -S uv run --group tests --script

from contextlib import ExitStack

import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.charge_manager.generated.cm_phase_rotation_enum import CMPhaseRotation


def _wait_for_charger_update(tc: TestContext, previous_update: int = 0) -> dict:
    def check() -> dict:
        charger = tc.api("charge_manager/state")["chargers"][0]
        tc.assert_gt(previous_update, charger["lu"])
        return charger

    return tc.wait_for(check, timeout=30, poll_delay=0.5)


def test_empty_saved_charger_list_does_not_crash_running_manager(tc: TestContext):
    tc.set_test_timeout(180)
    tc.require_modules("charge_manager", "evse_common")
    tc.wait_for_iec_state(0)

    with ExitStack() as cleanup:
        cleanup.callback(tc.reboot)
        tc.override_config(cleanup, "evse/management_enabled", {"enabled": True})
        tc.override_config(cleanup, "charge_manager/config", {
            "enable_charge_manager": True,
            "enable_central_management": False,
            "enable_watchdog": False,
            "default_available_current": 0,
            "maximum_available_current": 0,
            "chargers": [{"host": "127.0.0.1", "name": "local", "rot": CMPhaseRotation.UNKNOWN, "uid": 0}],
        })
        tc.reboot()

        running = _wait_for_charger_update(tc)
        tc.assert_ne(0, running["uid"])
        config = tc.api("charge_manager/config")
        local = config["chargers"][0]
        tc.assert_eq(running["uid"], local["uid"])

        tc.api("charge_manager/config_update", {**config, "enable_charge_manager": False, "chargers": []})
        previous_update = _wait_for_charger_update(tc)["lu"]
        running = _wait_for_charger_update(tc, previous_update)
        tc.assert_eq(local["uid"], running["uid"])
        tc.assert_eq([], tc.api("charge_manager/config/chargers"))
        tc.check_device_health()


if __name__ == "__main__":
    run_testsuite(locals())
