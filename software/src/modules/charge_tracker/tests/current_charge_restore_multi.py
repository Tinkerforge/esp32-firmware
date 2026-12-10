#!/usr/bin/env -S uv run --group tests --script

"""Check that current charges survive reboots of the manager and of a managed charger with central management of two chargers.

The second charger is simulated with the charger emulator of the charge_manager module.
"""

import ipaddress
import socket
import struct
import threading
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.charge_manager.box_emu import Charger
from software.src.modules.charge_tracker.tests._common import unplug_test_vehicle
from software.src.modules.charge_manager.generated.cm_phase_rotation_enum import CMPhaseRotation

CHARGER_STATE_NOT_PLUGGED_IN = 0
CHARGER_STATE_WAITING_FOR_RELEASE = 1
CHARGER_STATE_CHARGING = 3

CHARGE_KEYS = ("user_id", "meter_start", "timestamp_minutes", "evse_uptime_start", "charger_name")

SIMULATED_REBOOT_DURATION_S = 10


class SimulatedCharger:
    def __init__(self, listen_addr: str):
        uid = struct.unpack(">I", ipaddress.ip_address(listen_addr).packed)[0]
        self._charger = Charger(uid=uid, listen_addr=listen_addr, auto_mode=True, supported_current=32000, energy_abs=100.0)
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


def _local_address_towards(host: str) -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((socket.gethostbyname(host), 80))
        return s.getsockname()[0]


def _wait_for_charger_state(tc: TestContext, charger_state: int, timeout: float = 60) -> None:
    tc.wait_for(lambda: tc.assert_eq(charger_state, tc.api("evse/state/charger_state", timeout=3)), timeout=timeout, poll_delay=0.5)


def _wait_for_simulated_state(tc: TestContext, sim: SimulatedCharger, charger_state: int, timeout: float = 60) -> None:
    tc.wait_for(lambda: tc.assert_eq(charger_state, sim.charger_state), timeout=timeout, poll_delay=0.5)


def _reboot_simulated_charger(tc: TestContext, sim: SimulatedCharger) -> None:
    def last_update() -> int:
        return tc.api("charge_manager/state", timeout=3)["chargers"][0]["lu"]

    with sim.reboot():
        offline_last_update = last_update()

    tc.wait_for(lambda: tc.assert_gt(offline_last_update, last_update()), timeout=60, poll_delay=0.5)


def _last_charge(tc: TestContext) -> dict | None:
    last_charges = tc.api("charge_tracker/last_charges", timeout=3)
    return last_charges[-1] if last_charges else None


def _plug_out_simulated(tc: TestContext, sim: SimulatedCharger, user_id: int) -> None:
    # Ends of charges of managed chargers don't increase tracked_charges, so wait for the finished charge instead.
    last_charge = _last_charge(tc)
    sim.plug_out()

    def check():
        charge = _last_charge(tc)
        assert charge is not None
        tc.assert_ne(last_charge, charge)
        tc.assert_eq(user_id, charge["user_id"])

    tc.wait_for(check, timeout=30, poll_delay=1)


def _stop_charge_manager(tc: TestContext) -> None:
    # Shrinking the charger list while the manager is running crashes the firmware, so stop the manager first.
    tc.api("charge_manager/config_update", {**tc.api("charge_manager/config"), "enable_charge_manager": False})
    tc.reboot()


def _override_charge_manager_config(tc: TestContext, cleanup: ExitStack, changes: dict) -> None:
    # A running manager assigns the UIDs of its current chargers to the entries at the same index of a changed charger list.
    original = tc.api("charge_manager/config")
    cleanup.callback(tc.api, "charge_manager/config_update", original)
    cleanup.callback(_stop_charge_manager, tc)

    _stop_charge_manager(tc)
    tc.api("charge_manager/config_update", {**original, **changes})


def _snapshot(tc: TestContext) -> dict:
    last_charge = _last_charge(tc)
    # Names in last_charges are resolved on boot. The manager learns the charger UIDs after the first boot with a new charger list.
    if last_charge is not None:
        del last_charge["charger_name"]

    return {
        "current_charge": {k: v for k, v in tc.api("charge_tracker/current_charge", timeout=3).items() if k in CHARGE_KEYS},
        "auth_users": [c["u"] for c in tc.api("charge_manager/state", timeout=3)["chargers"]],
        "tracked_charges": tc.api("charge_tracker/state/tracked_charges", timeout=3),
        "last_charge": last_charge,
    }


def _check_after_reboot(tc: TestContext, sim: SimulatedCharger, before: dict, charger_state: int, label: str) -> None:
    _wait_for_charger_state(tc, charger_state)
    _wait_for_simulated_state(tc, sim, charger_state)

    try:
        tc.wait_for(lambda: tc.assert_eq(before, _snapshot(tc)), timeout=60, poll_delay=1)
    finally:
        print(f"\n    {label}\n    before: {before}\n    after:  {_snapshot(tc)}")


def _set_default_available_current(tc: TestContext, current: int) -> None:
    tc.api("charge_manager/config_update", {**tc.api("charge_manager/config"), "default_available_current": current})


def test_local_and_simulated_charger(tc: TestContext):
    tc.set_test_timeout(900)
    tc.require_modules("evse_common", "charge_tracker", "charge_manager", "users", "cm_networking")
    from software.src.modules.cm_networking.generated.config_charge_mode_enum import ConfigChargeMode

    testbox = tc.get_testbox()

    unplug_test_vehicle(tc, testbox)

    with ExitStack() as cleanup:
        cleanup.callback(tc.reboot)

        user_ids = []
        for i in range(2):
            user_id = tc.api("users/config")["next_user_id"]
            tc.assert_ne(0, user_id)
            tc.api("users/add", {
                "id": user_id,
                "roles": 0xFFFF,
                "current": 32000,
                "display_name": f"Issue 491 {i}",
                "username": f"issue491_{i}_{int(time.time()) % 100000}",
                "digest_hash": "",
            })
            cleanup.callback(tc.api, "users/remove", {"id": user_id})
            user_ids.append(user_id)

        sim_address = _local_address_towards(tc._esp_host)
        sim = SimulatedCharger(sim_address)
        cleanup.callback(sim.stop)

        tc.override_config(cleanup, "evse/user_enabled", {"enabled": False})
        tc.override_config(cleanup, "evse/auto_start_charging", {"auto_start_charging": True})

        # The simulated charger comes first to make sure the local charger is not tracked as charger 0 only.
        _override_charge_manager_config(tc, cleanup, {
            "enable_charge_manager": True,
            "enable_central_management": True,
            "default_available_current": 32000,
            "maximum_available_current": 32000,
            "chargers": [
                {"host": sim_address, "name": "simulated", "rot": CMPhaseRotation.UNKNOWN, "uid": 0},
                {"host": "127.0.0.1", "name": "local", "rot": CMPhaseRotation.UNKNOWN, "uid": 0},
            ],
        })
        tc.override_config(cleanup, "evse/management_enabled", {"enabled": True})
        tc.override_config(cleanup, "power_manager/charge_mode", {"mode": ConfigChargeMode.FAST})

        tc.reboot()
        tc.wait_for(lambda: tc.assert_(all(c["lu"] != 0 for c in tc.api("charge_manager/state")["chargers"])), timeout=60, poll_delay=1)

        cleanup.callback(unplug_test_vehicle, tc, testbox)
        testbox.set_cp("B")
        _wait_for_charger_state(tc, CHARGER_STATE_WAITING_FOR_RELEASE)

        cleanup.callback(sim.plug_out)
        sim.plug_in()

        for idx, user_id in enumerate(user_ids):
            tc.api("charge_manager/authorize_charger", {"charger_idx": idx, "user_id": user_id})

        testbox.set_cp("C")
        _wait_for_charger_state(tc, CHARGER_STATE_CHARGING)
        _wait_for_simulated_state(tc, sim, CHARGER_STATE_CHARGING)

        tc.wait_for(lambda: tc.assert_eq(user_ids, _snapshot(tc)["auth_users"]), timeout=30, poll_delay=1)
        tc.wait_for(lambda: tc.assert_eq(user_ids[1], tc.api("charge_tracker/current_charge")["user_id"]), timeout=30, poll_delay=1)

        before = _snapshot(tc)

        tc.reboot()
        _check_after_reboot(tc, sim, before, CHARGER_STATE_CHARGING, "manager rebooted while charging")

        _reboot_simulated_charger(tc, sim)
        _check_after_reboot(tc, sim, before, CHARGER_STATE_CHARGING, "simulated charger rebooted while charging")

        _set_default_available_current(tc, 0)
        tc.api("charge_manager/available_current_update", {"current": 0})
        _wait_for_charger_state(tc, CHARGER_STATE_WAITING_FOR_RELEASE)
        _wait_for_simulated_state(tc, sim, CHARGER_STATE_WAITING_FOR_RELEASE)

        tc.reboot()
        _check_after_reboot(tc, sim, before, CHARGER_STATE_WAITING_FOR_RELEASE, "manager rebooted while paused")

        _reboot_simulated_charger(tc, sim)
        _check_after_reboot(tc, sim, before, CHARGER_STATE_WAITING_FOR_RELEASE, "simulated charger rebooted while paused")

        tc.api("charge_manager/available_current_update", {"current": 32000})
        _check_after_reboot(tc, sim, before, CHARGER_STATE_CHARGING, "resumed after pause")

        _plug_out_simulated(tc, sim, user_ids[0])


if __name__ == "__main__":
    run_testsuite(locals())
