"""Shared helpers for charge_tracker test suites."""

import ipaddress
import struct
import threading
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from software.test_runner.test_context import TestContext
from software.test_runner.testbox.testbox import TestBox
from software.src.modules.charge_manager.box_emu import Charger

CHARGER_STATE_NOT_PLUGGED_IN = 0
CHARGER_STATE_WAITING_FOR_RELEASE = 1
CHARGER_STATE_CHARGING = 3

SIMULATED_REBOOT_DURATION_S = 10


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


def stop_charge_manager(tc: TestContext) -> None:
    # Shrinking the charger list while the manager is running crashes the firmware, so stop the manager first.
    tc.api("charge_manager/config_update", {**tc.api("charge_manager/config"), "enable_charge_manager": False})
    tc.reboot()


def override_charge_manager_config(tc: TestContext, cleanup: ExitStack, changes: dict) -> None:
    # A running manager assigns the UIDs of its current chargers to the entries at the same index of a changed charger list.
    original = tc.api("charge_manager/config")
    cleanup.callback(tc.api, "charge_manager/config_update", original)
    cleanup.callback(stop_charge_manager, tc)

    stop_charge_manager(tc)
    tc.api("charge_manager/config_update", {**original, **changes})


class SimulatedCharger:
    def __init__(self, listen_addr: str):
        self.uid = struct.unpack(">I", ipaddress.ip_address(listen_addr).packed)[0]
        self._charger = Charger(uid=self.uid, listen_addr=listen_addr, auto_mode=True, supported_current=32000, energy_abs=100.0)
        self._lock = threading.Lock()
        self._vehicle_charging = False
        self._offline = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        last_send = 0.0
        while not self._stop.is_set():
            with self._lock:
                if not self._offline:
                    received = self._charger.recv()
                    if received or time.monotonic() - last_send > 1:
                        self._charger.tick()
                        # The vehicle starts to draw current as soon as the charger allows it.
                        if self._vehicle_charging and self._charger.charger_state == 2:
                            self._charger.charger_state = CHARGER_STATE_CHARGING
                        self._charger.send()
                        last_send = time.monotonic()
            time.sleep(0.01)

    @property
    def charger_state(self) -> int:
        with self._lock:
            return self._charger.charger_state

    def plug_in(self):
        with self._lock:
            self._vehicle_charging = True
            self._charger.charger_state = CHARGER_STATE_WAITING_FOR_RELEASE

    def plug_out(self):
        with self._lock:
            self._vehicle_charging = False
            self._charger.charger_state = CHARGER_STATE_NOT_PLUGGED_IN
            self._charger.iec61851_state = 0

    @contextmanager
    def reboot(self) -> Iterator[None]:
        # The ESP of a managed charger reboots: No packets are sent and the sequence number restarts. The EVSE uptime keeps counting.
        with self._lock:
            self._offline = True
        try:
            time.sleep(SIMULATED_REBOOT_DURATION_S)
            yield
        finally:
            with self._lock:
                self._charger.next_seq_num = 0
                self._offline = False

    def stop(self):
        self._stop.set()
        self._thread.join()
        self._charger._sock.close()
