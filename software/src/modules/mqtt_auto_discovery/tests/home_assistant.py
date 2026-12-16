#!/usr/bin/env -S uv run --group tests --script

# End-to-end tests for the MQTT auto discovery with a real Home Assistant instance.
#
# Mosquitto and Home Assistant run in Docker containers (host network) on the test machine.
# Home Assistant is onboarded headlessly. The DUT and Home Assistant are both connected to the broker.
#
# Requires Docker; skipped without it or without enough free disk space for the images.
# The images can be overridden with the HA_TEST_IMAGE and MOSQUITTO_TEST_IMAGE environment variables.
# Set HA_TEST_KEEP=1 to keep the containers running after the suite for debugging.

import json
import logging
import os
import re
import time

import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import run_testsuite, TestContext
from software.src.modules.mqtt.tests._common import MqttHelper, ensure_mqtt_connected
from software.test_runner.docker_container import docker_skip_reason
from software.src.modules.mqtt_auto_discovery.tests._home_assistant import HomeAssistant, MosquittoBroker, DOCKER_IMAGES
from software.src.modules.mqtt_auto_discovery.generated.mqtt_auto_discovery_mode_enum import MqttAutoDiscoveryMode
from software.src.generated.language_enum import Language

CLIENT_NAME = "tf-ha-test"
RENAMED_CLIENT_NAME = "tf-ha-renamed"
TOPIC_PREFIX = "tf_ha_test"
DISCOVERY_PREFIX = "homeassistant"

METER_DISPLAY_NAME = "HA Test"

CHARGE_MODE_SENSOR_OPTIONS_DE = ["Schnell", "Aus", "PV", "Min + PV", "Min", "Eco", "Eco + PV", "Eco + Min", "Eco + Min + PV", "Standardmodus"]
CHARGE_MODE_SENSOR_OPTIONS_EN = ["Fast", "Off", "PV", "Min + PV", "Min", "Eco", "Eco + PV", "Eco + Min", "Eco + Min + PV", "Default mode"]

# Values for meter_value_ids(). They are chosen to not be rounding ties.
METER_VALUES = [230.46, 401.2, 1234.56, 12345.67891, 50.01234, 55.27]

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")
HA_LOG_LINE_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \S+ (DEBUG|INFO|WARNING|ERROR|CRITICAL) \(")

DISCOVERY_TIMEOUT = 90

broker: MosquittoBroker | None = None
mqtt_helper: MqttHelper | None = None
ha: HomeAssistant | None = None
broker_host = ""
broker_port = 0
meter_slot = -1

has_charge_manager = False
ha_log_offset = 0


# ---- Helpers -----------------------------------------------------------------

def discoverable_meter_values() -> dict[int, tuple[str, int, str, str]]:
    """value_id -> (object_id suffix, fractional digits, unit, device_class)"""
    from software.src.modules.meters.generated.meter_value_id import MeterValueID

    return {
        MeterValueID.VoltageL1N:              ("voltage_l1_n", 1, "V", "voltage"),
        MeterValueID.PowerActiveLSumImExDiff: ("power_active_l_sum_im_ex_diff", 0, "W", "power"),
        MeterValueID.EnergyActiveLSumImport:  ("energy_active_l_sum_import", 3, "kWh", "energy"),
        MeterValueID.FrequencyLAvg:           ("frequency_l_avg", 3, "Hz", "frequency"),
        MeterValueID.StateOfCharge:           ("state_of_charge", 1, "%", "battery"),
    }


def meter_value_ids() -> list[int]:
    from software.src.modules.meters.generated.meter_value_id import MeterValueID

    # VoltageL1L2 is not in the auto discovery's meter value list and must not create an entity.
    return [
        MeterValueID.VoltageL1N,
        MeterValueID.VoltageL1L2,
        MeterValueID.PowerActiveLSumImExDiff,
        MeterValueID.EnergyActiveLSumImport,
        MeterValueID.FrequencyLAvg,
        MeterValueID.StateOfCharge,
    ]


def get_ha() -> HomeAssistant:
    assert ha is not None
    return ha


def get_helper() -> MqttHelper:
    assert mqtt_helper is not None
    return mqtt_helper


def make_mqtt_config(**overrides: object) -> dict:
    return {
        "enable_mqtt": True,
        "broker_host": broker_host,
        "broker_port": broker_port,
        "broker_username": "",
        "broker_password": "",
        "global_topic_prefix": TOPIC_PREFIX,
        "client_name": CLIENT_NAME,
        "interval": 1,
        "protocol": 0,
        "cert_id": -1,
        "client_cert_id": -1,
        "client_key_id": -1,
        "path": "",
        "read_only": False,
        **overrides,
    }


def set_auto_discovery(tc: TestContext, mode: int, prefix: str = DISCOVERY_PREFIX) -> None:
    tc.api("mqtt/auto_discovery_config_update", {"auto_discovery_mode": mode, "auto_discovery_prefix": prefix})


def set_language(tc: TestContext, language: int) -> None:
    cfg = tc.api("system/i18n_config")
    cfg["language"] = language
    tc.api("system/i18n_config_update", cfg)


def meter_unique_id(value_id: int, client_name: str = CLIENT_NAME) -> str:
    return f"{client_name}-meter_{meter_slot}_{discoverable_meter_values()[value_id][0]}"


def ha_device_entities(client_name: str = CLIENT_NAME) -> dict[str, dict]:
    """HA entity registry entries of the DUT, keyed by unique_id."""
    return {uid: e for uid, e in get_ha().mqtt_entities().items() if uid.startswith(f"{client_name}-")}


def announced_entities(client_name: str = CLIENT_NAME, prefix: str = DISCOVERY_PREFIX) -> dict[str, dict]:
    """Latest non-empty discovery payloads the DUT published for client_name, keyed by unique_id."""
    latest: dict[str, str] = {}
    for topic, payload in get_helper().get_messages():
        parts = topic.split("/")
        if len(parts) == 5 and parts[0] == prefix and parts[2] == client_name and parts[4] == "config":
            latest[topic] = payload

    result: dict[str, dict] = {}
    for topic, payload in latest.items():
        if payload == "":
            continue
        cfg = json.loads(payload)
        cfg["__topic"] = topic
        result[cfg["unique_id"]] = cfg
    return result


def wait_for_ha_entities(tc: TestContext, unique_ids: set[str], *, timeout: float = DISCOVERY_TIMEOUT, client_name: str = CLIENT_NAME) -> dict[str, dict]:
    def check() -> dict[str, dict]:
        entities = ha_device_entities(client_name)
        missing = unique_ids - set(entities)
        if missing:
            raise AssertionError(f"Entities missing in Home Assistant: {sorted(missing)}")
        return entities

    return tc.wait_for(check, timeout=timeout, poll_delay=1)


def wait_for_no_ha_entities(tc: TestContext, *, timeout: float = DISCOVERY_TIMEOUT, client_name: str = CLIENT_NAME) -> None:
    def check() -> None:
        remaining = set(ha_device_entities(client_name))
        if remaining:
            raise AssertionError(f"Entities still present in Home Assistant: {sorted(remaining)}")

    tc.wait_for(check, timeout=timeout, poll_delay=1)


def wait_for_announcement_settled(tc: TestContext, *, client_name: str = CLIENT_NAME, prefix: str = DISCOVERY_PREFIX) -> dict[str, dict]:
    """Waits until the DUT announced at least one entity and no new discovery messages arrived for 3 seconds."""
    last_count = -1
    last_change = time.monotonic()
    deadline = time.monotonic() + DISCOVERY_TIMEOUT

    while time.monotonic() < deadline:
        count = sum(1 for topic, _ in get_helper().get_messages() if topic.startswith(f"{prefix}/") and f"/{client_name}/" in topic)
        if count != last_count:
            last_count = count
            last_change = time.monotonic()
        elif count > 0 and time.monotonic() - last_change >= 3:
            announced = announced_entities(client_name, prefix)
            tc.assert_gt(0, len(announced))
            return announced
        time.sleep(0.5)

    raise AssertionError(f"Discovery announcement for {client_name} did not settle (saw {last_count} messages)")


def ha_state(tc: TestContext, entity_id: str) -> dict:
    st = get_ha().state(entity_id)
    if st is None:
        raise AssertionError(f"Home Assistant has no state for {entity_id}")
    return st


def mark_ha_log() -> None:
    global ha_log_offset
    ha_log_offset = len(get_ha().logs())


def assert_no_ha_problems(tc: TestContext) -> None:
    """Fails on any MQTT or template related warning or error that Home Assistant logged since the last mark_ha_log()."""
    # Group continuation lines (e.g. tracebacks) with the log line they belong to.
    entries: list[tuple[str, str]] = []
    for line in ANSI_ESCAPE_RE.sub("", get_ha().logs()[ha_log_offset:]).splitlines():
        m = HA_LOG_LINE_RE.match(line)
        if m is not None:
            entries.append((m.group(1), line))
        elif entries:
            entries[-1] = (entries[-1][0], entries[-1][1] + "\n" + line)

    problems = []
    for level, text in entries:
        if level not in ("WARNING", "ERROR", "CRITICAL"):
            continue
        lower = text.lower()
        if "mqtt" in lower or "template" in lower or CLIENT_NAME in lower or RENAMED_CLIENT_NAME in lower or TOPIC_PREFIX in lower:
            problems.append(text)

    if problems:
        raise AssertionError("Home Assistant logged problems:\n" + "\n".join(problems))


def charge_mode_select_id() -> str:
    return f"{CLIENT_NAME}-active_charge_mode"


def entity_id_of(tc: TestContext, unique_id: str) -> str:
    entities = wait_for_ha_entities(tc, {unique_id})
    return entities[unique_id]["entity_id"]


def ensure_discovery_enabled(tc: TestContext) -> None:
    """Brings the DUT back to the default state of the suite (in case a previous test failed half-way)."""
    mqtt_cfg = tc.api("mqtt/config")
    if mqtt_cfg["client_name"] != CLIENT_NAME or mqtt_cfg["read_only"] or mqtt_cfg["global_topic_prefix"] != TOPIC_PREFIX:
        set_auto_discovery(tc, MqttAutoDiscoveryMode.DISABLED)
        ensure_mqtt_connected(tc, make_mqtt_config())

    disco = tc.api("mqtt/auto_discovery_config")
    if disco["auto_discovery_mode"] != MqttAutoDiscoveryMode.HOME_ASSISTANT or disco["auto_discovery_prefix"] != DISCOVERY_PREFIX:
        set_auto_discovery(tc, MqttAutoDiscoveryMode.HOME_ASSISTANT)

    if tc.api("system/i18n_config")["language"] != Language.GERMAN:
        set_language(tc, Language.GERMAN)


# ---- Suite -------------------------------------------------------------------

def suite_setup(tc: TestContext) -> None:
    global broker, mqtt_helper, ha, broker_host, broker_port, meter_slot, has_charge_manager

    skip_reason = docker_skip_reason(DOCKER_IMAGES)
    if skip_reason is not None:
        tc.skip(skip_reason)

    # Starting Home Assistant (and pulling the image on the first run) takes a while.
    tc.set_test_timeout(15 * 60)

    logging.getLogger("amqtt").setLevel(logging.CRITICAL)

    if not tc.device_type().is_warp() and not tc.device_type().is_wem():
        tc.skip("Unsupported device type")

    modules = tc.require_modules('mqtt', 'mqtt_auto_discovery', 'meters_api', 'meters')
    from software.src.modules.meters.generated.meter_class_id_enum import MeterClassID
    from software.src.modules.meters.generated.meter_location_enum import MeterLocation

    meter_slot = tc.find_free_meter_slot()
    if meter_slot < 0:
        tc.skip("No free meter slot")

    # Configure everything that requires a reboot first.
    tc.api(f"meters/{meter_slot}/config_update", [
        MeterClassID.API,
        {
            "display_name": METER_DISPLAY_NAME,
            "location": MeterLocation.OTHER,
            "excluded": False,
            "value_ids": meter_value_ids(),
        },
    ])

    has_charge_manager = modules.get('charge_manager', False) and modules.get('cm_networking', False)
    if has_charge_manager:
        # The charge mode select is only announced if the charge manager is enabled.
        # The charge manager requires at least one charger. Use an unreachable dummy (TEST-NET-1).
        from software.src.modules.charge_manager.generated.cm_phase_rotation_enum import CMPhaseRotation

        cm = tc.api("charge_manager/config")
        if not cm["enable_charge_manager"]:
            cm["enable_charge_manager"] = True
            cm["maximum_available_current"] = max(cm["maximum_available_current"], 32000)
            cm["chargers"] = [{"host": "192.0.2.1", "name": "Dummy", "rot": CMPhaseRotation.UNKNOWN, "uid": 0}]
            tc.api("charge_manager/config_update", cm)

    tc.reboot()

    broker_host = tc.get_local_ip()
    broker_port = tc.find_free_port(18830)
    broker = MosquittoBroker(broker_port)
    broker.start()

    mqtt_helper = MqttHelper("127.0.0.1", broker_port)
    mqtt_helper.connect(client_id="ha_discovery_test_helper")
    mqtt_helper.subscribe(f"{DISCOVERY_PREFIX}/#")

    ha = HomeAssistant(tc.find_free_port(18123))
    ha.start()
    ha.onboard()
    ha.add_mqtt_integration("127.0.0.1", broker_port)

    set_language(tc, Language.GERMAN)
    ensure_mqtt_connected(tc, make_mqtt_config())
    set_auto_discovery(tc, MqttAutoDiscoveryMode.HOME_ASSISTANT)

    tc.api(f"meters/{meter_slot}/update", METER_VALUES)

    wait_for_announcement_settled(tc)


def setup(tc: TestContext) -> None:
    from software.src.modules.meters.generated.meter_value_id import MeterValueID

    ensure_discovery_enabled(tc)
    wait_for_ha_entities(tc, {meter_unique_id(MeterValueID.VoltageL1N)})
    mark_ha_log()


def test_all_announced_entities_created(tc: TestContext) -> None:
    announced = wait_for_announcement_settled(tc)
    entities = wait_for_ha_entities(tc, set(announced))

    # Home Assistant must not have any entity of the DUT that is not announced (anymore).
    tc.assert_eq(sorted(announced), sorted(entities))

    for uid, cfg in announced.items():
        component = cfg["__topic"].split("/")[1]
        tc.assert_eq(component, entities[uid]["entity_id"].split(".")[0])

    assert_no_ha_problems(tc)


def test_meter_entities(tc: TestContext) -> None:
    entities = wait_for_ha_entities(tc, {meter_unique_id(vid) for vid in discoverable_meter_values()})

    # Only the values the auto discovery knows are announced.
    meter_prefix = f"{CLIENT_NAME}-meter_{meter_slot}_"
    tc.assert_eq(sorted(meter_unique_id(vid) for vid in discoverable_meter_values()),
                 sorted(uid for uid in entities if uid.startswith(meter_prefix)))

    for vid, (_, digits, unit, device_class) in discoverable_meter_values().items():
        entity_id = entities[meter_unique_id(vid)]["entity_id"]
        attributes = ha_state(tc, entity_id)["attributes"]
        tc.assert_eq(unit, attributes.get("unit_of_measurement"))
        tc.assert_eq(device_class, attributes.get("device_class"))
        tc.assert_contains(METER_DISPLAY_NAME, attributes.get("friendly_name", ""))

    assert_no_ha_problems(tc)


def test_meter_values(tc: TestContext) -> None:
    entities = wait_for_ha_entities(tc, {meter_unique_id(vid) for vid in discoverable_meter_values()})
    value_ids = meter_value_ids()

    for values in (METER_VALUES, [v * 2 for v in METER_VALUES]):
        tc.api(f"meters/{meter_slot}/update", values)

        for vid, (_, digits, _, _) in discoverable_meter_values().items():
            entity_id = entities[meter_unique_id(vid)]["entity_id"]
            expected = round(values[value_ids.index(vid)], digits)

            def check() -> None:
                state = ha_state(tc, entity_id)["state"]
                try:
                    actual = float(state)
                except ValueError:
                    raise AssertionError(f"{entity_id} has non-numeric state {state!r}, expected {expected}")
                # The DUT stores floats; allow for float32 precision.
                tc.assert_epsilon(expected, max(abs(expected) * 1e-6, 10 ** -(digits + 3)), actual)

            tc.wait_for(check, timeout=15, poll_delay=0.5)

    assert_no_ha_problems(tc)


def test_device(tc: TestContext) -> None:
    entities = wait_for_ha_entities(tc, set(announced_entities()))

    devices = [d for d in get_ha().device_registry() if ["mqtt", CLIENT_NAME] in d["identifiers"]]
    tc.assert_eq(1, len(devices))
    device = devices[0]

    tc.assert_eq(f"{device['model']} ({CLIENT_NAME})", device["name"])
    tc.assert_true(device["manufacturer"])
    tc.assert_true(tc.api("info/name")["display_type"].startswith(device["model"]))

    for uid, entity in entities.items():
        if entity["device_id"] != device["id"]:
            raise AssertionError(f"Entity {uid} is not assigned to the device {device['id']}")

    assert_no_ha_problems(tc)


def test_charge_mode_select(tc: TestContext) -> None:
    if not has_charge_manager:
        tc.skip("No charge manager")

    from software.src.modules.cm_networking.generated.config_charge_mode_enum import ConfigChargeMode

    entity_id = entity_id_of(tc, charge_mode_select_id())
    supported = tc.api("charge_manager/supported_charge_modes")
    tc.assert_in(supported, ConfigChargeMode.FAST)
    tc.assert_in(supported, ConfigChargeMode.OFF)

    def wait_state(option: str) -> None:
        tc.wait_for(lambda: tc.assert_eq(option, ha_state(tc, entity_id)["state"]), timeout=15, poll_delay=0.5)

    tc.api("power_manager/charge_mode_update", {"mode": ConfigChargeMode.FAST})
    wait_state("Schnell")
    tc.assert_eq(["Schnell", "Aus"], ha_state(tc, entity_id)["attributes"]["options"])

    # Home Assistant -> DUT
    get_ha().call_service("select", "select_option", {"entity_id": entity_id, "option": "Aus"})
    tc.wait_for(lambda: tc.assert_eq(ConfigChargeMode.OFF, tc.api("power_manager/charge_mode")["mode"]), timeout=15, poll_delay=0.5)
    wait_state("Aus")

    get_ha().call_service("select", "select_option", {"entity_id": entity_id, "option": "Schnell"})
    tc.wait_for(lambda: tc.assert_eq(ConfigChargeMode.FAST, tc.api("power_manager/charge_mode")["mode"]), timeout=15, poll_delay=0.5)
    wait_state("Schnell")

    # DUT -> Home Assistant
    tc.api("power_manager/charge_mode_update", {"mode": ConfigChargeMode.OFF})
    wait_state("Aus")
    tc.api("power_manager/charge_mode_update", {"mode": ConfigChargeMode.FAST})
    wait_state("Schnell")

    assert_no_ha_problems(tc)


def test_read_only_makes_commands_unavailable(tc: TestContext) -> None:
    if not has_charge_manager:
        tc.skip("No charge manager")

    from software.src.modules.meters.generated.meter_value_id import MeterValueID

    select_entity = entity_id_of(tc, charge_mode_select_id())
    sensor_entity = entity_id_of(tc, meter_unique_id(MeterValueID.VoltageL1N))

    tc.wait_for(lambda: tc.assert_ne("unavailable", ha_state(tc, select_entity)["state"]), timeout=15, poll_delay=0.5)

    try:
        ensure_mqtt_connected(tc, make_mqtt_config(read_only=True))
        tc.wait_for(lambda: tc.assert_eq("unavailable", ha_state(tc, select_entity)["state"]), timeout=30, poll_delay=0.5)
        tc.assert_ne("unavailable", ha_state(tc, sensor_entity)["state"])
    finally:
        ensure_mqtt_connected(tc, make_mqtt_config())

    tc.wait_for(lambda: tc.assert_ne("unavailable", ha_state(tc, select_entity)["state"]), timeout=30, poll_delay=0.5)

    assert_no_ha_problems(tc)


def test_language(tc: TestContext) -> None:
    from software.src.modules.meters.generated.meter_value_id import MeterValueID

    uid = meter_unique_id(MeterValueID.VoltageL1N)
    entity_id = entity_id_of(tc, uid)

    def wait_name(name_part: str) -> None:
        tc.wait_for(lambda: tc.assert_contains(name_part, ha_state(tc, entity_id)["attributes"].get("friendly_name", "")), timeout=DISCOVERY_TIMEOUT, poll_delay=1)

    wait_name(f"Zähler {METER_DISPLAY_NAME} Spannung")

    if has_charge_manager:
        from software.src.modules.cm_networking.generated.config_charge_mode_enum import ConfigChargeMode

        tc.api("power_manager/charge_mode_update", {"mode": ConfigChargeMode.FAST})

    # Changing the language during a running announcement pass is not supported.
    wait_for_announcement_settled(tc)

    try:
        set_language(tc, Language.ENGLISH)
        wait_name(f"Meter {METER_DISPLAY_NAME} Voltage")

        if has_charge_manager:
            select_entity = entity_id_of(tc, charge_mode_select_id())
            tc.wait_for(lambda: tc.assert_eq(["Fast", "Off"], ha_state(tc, select_entity)["attributes"]["options"]), timeout=DISCOVERY_TIMEOUT, poll_delay=1)

            # Language-dependent sensor options are announced in both languages first, then in the new language only.
            sensor_entity = entity_id_of(tc, f"{CLIENT_NAME}-current_charge_mode")
            tc.wait_for(lambda: tc.assert_eq(CHARGE_MODE_SENSOR_OPTIONS_EN, ha_state(tc, sensor_entity)["attributes"]["options"]), timeout=DISCOVERY_TIMEOUT, poll_delay=1)
            tc.assert_eq("Fast", ha_state(tc, sensor_entity)["state"])

        wait_for_announcement_settled(tc)
    finally:
        set_language(tc, Language.GERMAN)

    wait_name(f"Zähler {METER_DISPLAY_NAME} Spannung")

    if has_charge_manager:
        sensor_entity = entity_id_of(tc, f"{CLIENT_NAME}-current_charge_mode")
        tc.wait_for(lambda: tc.assert_eq(CHARGE_MODE_SENSOR_OPTIONS_DE, ha_state(tc, sensor_entity)["attributes"]["options"]), timeout=DISCOVERY_TIMEOUT, poll_delay=1)
        tc.assert_eq("Schnell", ha_state(tc, sensor_entity)["state"])

    # The entity ID must stay stable when the name changes.
    tc.assert_eq(entity_id, ha_device_entities()[uid]["entity_id"])

    assert_no_ha_problems(tc)


def test_disable_removes_entities(tc: TestContext) -> None:
    expected = set(announced_entities())
    wait_for_ha_entities(tc, expected)

    set_auto_discovery(tc, MqttAutoDiscoveryMode.DISABLED)
    wait_for_no_ha_entities(tc)

    set_auto_discovery(tc, MqttAutoDiscoveryMode.HOME_ASSISTANT)
    wait_for_ha_entities(tc, expected)

    assert_no_ha_problems(tc)


def test_prefix_change(tc: TestContext) -> None:
    expected = set(announced_entities())
    wait_for_ha_entities(tc, expected)

    # Home Assistant only listens to the default prefix.
    set_auto_discovery(tc, MqttAutoDiscoveryMode.HOME_ASSISTANT, "tf_ha_other_prefix")
    wait_for_no_ha_entities(tc)

    set_auto_discovery(tc, MqttAutoDiscoveryMode.HOME_ASSISTANT)
    wait_for_ha_entities(tc, expected)

    assert_no_ha_problems(tc)


def test_client_name_change(tc: TestContext) -> None:
    expected_suffixes = {uid.removeprefix(f"{CLIENT_NAME}-") for uid in announced_entities()}
    wait_for_ha_entities(tc, {f"{CLIENT_NAME}-{s}" for s in expected_suffixes})

    try:
        ensure_mqtt_connected(tc, make_mqtt_config(client_name=RENAMED_CLIENT_NAME))
        wait_for_ha_entities(tc, {f"{RENAMED_CLIENT_NAME}-{s}" for s in expected_suffixes}, client_name=RENAMED_CLIENT_NAME)

        # The entities with the old client name are removed.
        wait_for_no_ha_entities(tc)

        renamed = announced_entities(RENAMED_CLIENT_NAME)
        tc.assert_eq(sorted(expected_suffixes), sorted(uid.removeprefix(f"{RENAMED_CLIENT_NAME}-") for uid in renamed))
        for cfg in renamed.values():
            tc.assert_eq(RENAMED_CLIENT_NAME, cfg["device"]["identifiers"])
    finally:
        ensure_mqtt_connected(tc, make_mqtt_config())

    wait_for_ha_entities(tc, {f"{CLIENT_NAME}-{s}" for s in expected_suffixes})
    wait_for_no_ha_entities(tc, client_name=RENAMED_CLIENT_NAME)

    assert_no_ha_problems(tc)


def test_reannounce_after_broker_restart(tc: TestContext) -> None:
    global mqtt_helper
    from software.src.modules.meters.generated.meter_value_id import MeterValueID

    expected = set(announced_entities())
    tc.assert_gt(0, len(expected))

    # A restarted broker without persistence has lost all retained discovery topics.
    get_helper().disconnect()
    assert broker is not None
    broker.restart()

    mqtt_helper = MqttHelper("127.0.0.1", broker_port)
    mqtt_helper.connect(client_id="ha_discovery_test_helper")
    mqtt_helper.subscribe(f"{DISCOVERY_PREFIX}/#")

    # The device reconnects and must announce everything again without waiting for the next periodic pass.
    tc.wait_for(lambda: tc.assert_eq(sorted(expected), sorted(announced_entities())), timeout=60, poll_delay=1)

    # Home Assistant reconnects as well and keeps all entities.
    wait_for_ha_entities(tc, expected)
    tc.assert_eq(sorted(expected), sorted(ha_device_entities()))

    # Values reach Home Assistant again. (Losing the broker connection is logged as warning, don't check the log here.)
    entity_id = entity_id_of(tc, meter_unique_id(MeterValueID.VoltageL1N))
    tc.api(f"meters/{meter_slot}/update", [v + 1 for v in METER_VALUES])
    expected_voltage = round(METER_VALUES[meter_value_ids().index(MeterValueID.VoltageL1N)] + 1, 1)
    def check() -> None:
        state = ha_state(tc, entity_id)["state"]
        try:
            actual = float(state)
        except ValueError:
            raise AssertionError(f"{entity_id} has non-numeric state {state!r}")
        tc.assert_epsilon(expected_voltage, 0.01, actual)

    tc.wait_for(check, timeout=60, poll_delay=1)


def suite_teardown(tc: TestContext) -> None:
    global broker, mqtt_helper, ha

    if mqtt_helper is not None:
        mqtt_helper.disconnect()
        mqtt_helper = None

    if ha is not None:
        if os.environ.get("HA_TEST_KEEP") == "1":
            tc.dbg(f"Keeping Home Assistant container running at {ha.base_url} (user test, token {ha.token})")
        else:
            ha.stop()
        ha = None

    if broker is not None:
        if os.environ.get("HA_TEST_KEEP") != "1":
            broker.stop()
        broker = None


if __name__ == "__main__":
    run_testsuite(locals())
