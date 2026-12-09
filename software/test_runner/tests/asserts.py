#!/usr/bin/env -S uv run --group tests --script

from unittest.mock import Mock, patch

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.meters.generated.meter_class_id_enum import MeterClassID
from software.src.modules.meters.generated.meter_value_id import MeterValueID

def test_asserts(tc: TestContext):
    tc.assert_(True)
    tc.assert_false(False)
    tc.assert_eq(1, 1)
    tc.assert_ne(1, 2)
    tc.assert_le(3, 1)
    tc.assert_lt(3, 1)
    tc.assert_gt(1, 3)
    tc.assert_ge(1, 3)
    tc.assert_search("[0-9]123[0-9]", "-1012345")
    tc.assert_in([1, 3, 27], 3)
    tc.assert_in(range(5), 3)
    tc.assert_epsilon(1, 0.2, 0.9)
    import time
    start = time.monotonic()
    tc.wait_for(lambda: tc.assert_gt(start + 2.5, time.monotonic()))
    tc.assert_fail(lambda: tc.fail("fail"))
    tc.assert_xor(lambda: tc.fail("fail"), lambda: tc.assert_(True))

    tc.assert_fail(lambda: tc.assert_(False))
    tc.assert_fail(lambda: tc.assert_false(True))
    tc.assert_fail(lambda: tc.assert_eq(1, 2))
    tc.assert_fail(lambda: tc.assert_ne(1, 1))
    tc.assert_fail(lambda: tc.assert_le(1, 3))
    tc.assert_fail(lambda: tc.assert_lt(1, 3))
    tc.assert_fail(lambda: tc.assert_gt(3, 1))
    tc.assert_fail(lambda: tc.assert_ge(3, 1))
    tc.assert_fail(lambda: tc.assert_search("[0-9]123[0-9]", "abcd"))
    tc.assert_fail(lambda: tc.assert_in([1,2,3], 4))
    tc.assert_fail(lambda: tc.assert_in(range(5), 6))
    tc.assert_fail(lambda: tc.assert_epsilon(1, 0.2, 1.9))

    start = time.monotonic()
    tc.assert_fail(lambda: tc.wait_for(lambda: tc.assert_gt(start + 2.5, time.monotonic()), timeout=1))
    tc.assert_fail(lambda: tc.assert_fail(lambda: tc.assert_(True)))
    tc.assert_fail(lambda: tc.assert_xor(lambda: tc.fail("fail"), lambda: tc.fail("fail2")))
    tc.assert_fail(lambda: tc.assert_xor(lambda: tc.assert_(True), lambda: tc.assert_(True)))


def test_wait_for_iec_state(tc: TestContext):
    message = "EVSE phase control: {'phases_current': 1}"
    timeout_header = "Timed out while waiting for assert to not fail. Last failure:\n    "
    diagnostics = Mock(return_value=message)
    with patch.object(tc, "api", side_effect=[{"evse_common": True}, 0, 1]):
        tc.wait_for_iec_state(1, error_message=diagnostics)
    diagnostics.assert_not_called()

    for error_message in (None, message, diagnostics):
        with patch.object(tc, "api", side_effect=[{"evse_common": True}, 0]):
            try:
                tc.wait_for_iec_state(1, timeout=0.1, error_message=error_message)
            except AssertionError as error:
                if error_message is None:
                    tc.assert_contains(f"{timeout_header}Expected actual=0 to be equal to expected=1", str(error))
                else:
                    tc.assert_eq(f"{timeout_header}Expected IEC 61851 state 1, got 0. {message}", str(error))
            else:
                tc.fail("Expected IEC state wait to time out")
    diagnostics.assert_called_once_with()


def test_wait_for_evse_phases_settled(tc: TestContext):
    connected_phases = Mock(side_effect=[3, 1])
    three_phase_state = {"phases_current": 3, "phases_requested": 3, "phases_state": 0}
    phase_state = Mock(side_effect=[three_phase_state, {"phases_current": 1, "phases_requested": 1, "phases_state": 0}])
    responses = {
        "evse/hardware_configuration/evse_version": lambda: 40,
        "meters/0/config": lambda: [MeterClassID.EVSE_V2, {}],
        "meters/0/value_ids": lambda: [MeterValueID.VoltageL1N, MeterValueID.VoltageL2N, MeterValueID.VoltageL3N],
        "meters/0/values": lambda: [230.0, 0.0, 0.0],
        "evse/phases_connected/phases": connected_phases,
        "evse/low_level_state": phase_state,
    }
    with patch.object(tc, "api", side_effect=lambda path: responses[path]()):
        tc.wait_for_evse_phases_settled()
        tc.assert_eq(2, connected_phases.call_count)
        tc.assert_eq(2, phase_state.call_count)

        responses["meters/0/values"] = lambda: [230.0, 230.0, 230.0]
        responses["evse/low_level_state"] = lambda: three_phase_state
        del responses["evse/phases_connected/phases"]
        tc.wait_for_evse_phases_settled()

        uptime = Mock(side_effect=[1_000, 30_000])
        responses["meters/0/value_ids"] = lambda: []
        responses["evse/hardware_configuration/energy_meter_type"] = lambda: 0
        responses["evse/low_level_state/uptime"] = uptime
        del responses["meters/0/values"]
        tc.wait_for_evse_phases_settled()
        tc.assert_eq(2, uptime.call_count)


if __name__ == '__main__':
    run_testsuite(locals())
