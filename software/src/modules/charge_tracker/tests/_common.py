"""Shared helpers for charge_tracker test suites."""

import time
from contextlib import ExitStack

from software.test_runner.test_context import TestContext
from software.test_runner.testbox.testbox import TestBox


def unplug_test_vehicle(tc: TestContext, testbox: TestBox) -> None:
    testbox.set_cp("A")
    for _ in range(4):
        try:
            tc.wait_for_iec_state(0, timeout=5)
            break
        except AssertionError:
            # Pulse both CP relays in case one stayed closed after leaving state C.
            testbox.set_cp("C")
            time.sleep(1)
            testbox.set_cp("A")
    else:
        # A phase switch can delay unplug detection by about a minute.
        tc.wait_for_iec_state(0, timeout=90)

    tc.wait_for(lambda: tc.assert_eq(-1, tc.api("charge_tracker/current_charge/user_id", timeout=3)), timeout=30)


def make_standalone_charger(tc: TestContext, cleanup: ExitStack) -> None:
    """Run the local charger without a charge manager until the cleanup stack exits."""
    if tc.api("info/modules").get("charge_manager") and tc.api("charge_manager/config/enable_charge_manager"):
        cleanup.callback(tc.reboot)
        tc.override_config(cleanup, "charge_manager/config", {"enable_charge_manager": False})
        tc.reboot()

    tc.override_config(cleanup, "evse/management_enabled", {"enabled": False})
