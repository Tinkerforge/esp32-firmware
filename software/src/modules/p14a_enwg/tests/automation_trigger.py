#!/usr/bin/env -S uv run --group tests --script

# Tests for the §14a EnWG automation trigger.

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.p14a_enwg.generated.p14a_enwg_source_enum import P14aEnwgSource


RULE_TRIGGERED = 0
RULE_NOT_TRIGGERED = 1

original_p14a_config: dict | None = None
original_automation_config: dict | None = None


def make_api_config(enable: bool = True) -> dict:
    return {
        "enable": enable,
        "source": [P14aEnwgSource.API, None],
        "limit_charger": False,
        "limit_charge_manager": False,
        "limit_heating": False,
        "heating_max_power": 0,
    }


def set_control(tc: TestContext, active: bool, limit_w: int = 4200) -> None:
    tc.api("p14a_enwg/control_update", {"active": active, "limit_w": limit_w})


def wait_p14a_active(tc: TestContext, active: bool) -> None:
    tc.wait_for(lambda: tc.assert_eq(active, tc.api("p14a_enwg/state")["active"]))


def set_rules(tc: TestContext) -> None:
    from software.src.modules.automation.generated.automation_action_id_enum import AutomationActionID
    from software.src.modules.automation.generated.automation_trigger_id_enum import AutomationTriggerID

    tc.api("automation/config_update", {"tasks": []})
    tc.wait_for(lambda: tc.assert_eq([], get_last_run(tc)))

    tc.api("automation/config_update", {"tasks": [
        {
            "trigger": [AutomationTriggerID.P14A_ENWG, {"active": True}],
            "action": [AutomationActionID.PRINT, {"message": "p14a test: triggered"}],
            "delay": 0,
        },
        {
            "trigger": [AutomationTriggerID.P14A_ENWG, {"active": False}],
            "action": [AutomationActionID.PRINT, {"message": "p14a test: not triggered"}],
            "delay": 0,
        },
    ]})

    tc.wait_for(lambda: tc.assert_eq([0, 0], get_last_run(tc)))


def get_last_run(tc: TestContext) -> list[int]:
    return tc.api("automation/state")["last_run"]


def wait_fired(tc: TestContext, rule: int, since: int) -> int:
    def check() -> int:
        last_run = get_last_run(tc)[rule]
        tc.assert_gt(since, last_run)
        return last_run

    return tc.wait_for(check)


def suite_setup(tc: TestContext) -> None:
    global original_p14a_config, original_automation_config
    tc.require_modules('p14a_enwg', 'automation')
    original_p14a_config = tc.api("p14a_enwg/config")
    original_automation_config = tc.api("automation/config")


def test_trigger_registered(tc: TestContext) -> None:
    from software.src.modules.automation.generated.automation_trigger_id_enum import AutomationTriggerID

    tc.assert_true(AutomationTriggerID.P14A_ENWG in tc.api("automation/state")["registered_triggers"])


def test_trigger_enabled_follows_module(tc: TestContext) -> None:
    from software.src.modules.automation.generated.automation_trigger_id_enum import AutomationTriggerID

    tc.api("p14a_enwg/config_update", make_api_config(enable=False))
    tc.wait_for(lambda: tc.assert_false(AutomationTriggerID.P14A_ENWG in tc.api("automation/state")["enabled_triggers"]))

    tc.api("p14a_enwg/config_update", make_api_config(enable=True))
    tc.wait_for(lambda: tc.assert_true(AutomationTriggerID.P14A_ENWG in tc.api("automation/state")["enabled_triggers"]))


def test_initial_state_fires_on_enable(tc: TestContext) -> None:
    tc.api("p14a_enwg/config_update", make_api_config(enable=False))
    set_control(tc, False)
    wait_p14a_active(tc, False)

    set_rules(tc)

    tc.api("p14a_enwg/config_update", make_api_config(enable=True))

    wait_fired(tc, RULE_NOT_TRIGGERED, 0)
    tc.assert_eq(0, get_last_run(tc)[RULE_TRIGGERED])


def test_fires_on_activate_and_deactivate(tc: TestContext) -> None:
    tc.api("p14a_enwg/config_update", make_api_config(enable=True))
    set_control(tc, False)
    wait_p14a_active(tc, False)

    set_rules(tc)

    set_control(tc, True)
    wait_p14a_active(tc, True)
    triggered_ts = wait_fired(tc, RULE_TRIGGERED, 0)
    tc.assert_eq(0, get_last_run(tc)[RULE_NOT_TRIGGERED])

    set_control(tc, False)
    wait_p14a_active(tc, False)
    wait_fired(tc, RULE_NOT_TRIGGERED, 0)
    tc.assert_eq(triggered_ts, get_last_run(tc)[RULE_TRIGGERED])


def test_no_refire_on_limit_change(tc: TestContext) -> None:
    tc.api("p14a_enwg/config_update", make_api_config(enable=True))
    set_control(tc, False)
    wait_p14a_active(tc, False)

    set_rules(tc)

    set_control(tc, True, 4200)
    triggered_ts = wait_fired(tc, RULE_TRIGGERED, 0)

    # Changing only the limit while active must not fire again.
    set_control(tc, True, 6000)
    tc.wait_for(lambda: tc.assert_eq(6000, tc.api("p14a_enwg/state")["limit_w"]))
    tc.assert_eq([triggered_ts, 0], get_last_run(tc))


def test_disable_while_active_fires_not_triggered(tc: TestContext) -> None:
    tc.api("p14a_enwg/config_update", make_api_config(enable=True))
    set_control(tc, True)
    wait_p14a_active(tc, True)

    set_rules(tc)

    tc.api("p14a_enwg/config_update", make_api_config(enable=False))
    wait_p14a_active(tc, False)
    wait_fired(tc, RULE_NOT_TRIGGERED, 0)
    tc.assert_eq(0, get_last_run(tc)[RULE_TRIGGERED])


def test_disabled_saving_config_does_not_fire(tc: TestContext) -> None:
    tc.api("p14a_enwg/config_update", make_api_config(enable=False))
    set_control(tc, False)
    wait_p14a_active(tc, False)

    set_rules(tc)

    # Saving the config while disabled must not fire anything.
    tc.api("p14a_enwg/config_update", make_api_config(enable=False))
    set_control(tc, True)
    tc.wait_for(lambda: tc.assert_eq(True, tc.api("p14a_enwg/control")["active"]))
    tc.assert_eq([0, 0], get_last_run(tc))


def suite_teardown(tc: TestContext) -> None:
    if original_p14a_config == None:
        return

    set_control(tc, False, 0)
    if original_automation_config is not None:
        tc.api("automation/config_update", original_automation_config)
    if original_p14a_config is not None:
        tc.api("p14a_enwg/config_update", original_p14a_config)


if __name__ == "__main__":
    run_testsuite(locals())
