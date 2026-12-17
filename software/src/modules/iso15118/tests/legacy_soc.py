#!/usr/bin/env -S uv run --locked --group iso15118-tests --script
"""Exercise a private-use charger's plaintext legacy retry over debug Ethernet."""

import shutil
import socket
import time

import tinkerforge_util as tfutil
from iso15118.shared.messages.enums import Namespace

tfutil.create_parent_module(__file__, "software")
from software.test_runner.test_context import TestContext, run_testsuite
from _common import DIN, EVTestClient, ISO2, IsoTestEnvironment, SDP_SECURITY_NO_TLS, sdp_request


environment = None
client = None


def suite_setup(tc: TestContext):
    global environment, client
    if shutil.which("java") is None:
        tc.skip("Legacy SoC tests require Java for the EXI codec")
    environment = IsoTestEnvironment(tc)
    modules = tc.api("info/modules")
    if not modules.get("key_store") or "field_lab" in modules or tc.api("debug_report")["env"] == "warp4_dev":
        tc.skip("Requires a private-use test charger with ISO 15118-20 enabled")
    environment.start(legacy=True)
    client = EVTestClient(environment.host, environment.iface, environment.secc_ll)


def suite_teardown(tc: TestContext):
    if environment is not None:
        environment.stop()


def probe(tc, sock, protocols, expected_protocol, *, early_stop=False):
    sap = client.sap(sock, protocols)
    if expected_protocol is None:
        tc.assert_eq("Failed_NoNegotiation", sap["ResponseCode"])
        return

    din = expected_protocol["ProtocolNamespace"] == Namespace.DIN_MSG_DEF
    tc.assert_eq("OK_SuccessfulNegotiation", sap["ResponseCode"])
    tc.assert_eq(expected_protocol["SchemaID"], sap["SchemaID"])
    namespace = Namespace.DIN_MSG_DEF if din else Namespace.ISO_V2_MSG_DEF
    session_id = "0000000000000000"

    def exchange(name, fields, expected="OK"):
        nonlocal session_id
        request = {"V2G_Message": {"Header": {"SessionID": session_id}, "Body": {name + "Req": fields}}}
        response = client.exchange(sock, request, namespace)["V2G_Message"]
        session_id = response["Header"]["SessionID"]
        body = response["Body"][name + "Res"]
        tc.assert_eq(expected, body["ResponseCode"])
        return body

    exchange("SessionSetup", {"EVCCID": "020000000001"}, "OK_NewSessionEstablished")
    if not early_stop:
        service = exchange("ServiceDiscovery", {})["ChargeService"]
        if din:
            tc.assert_eq("DC_extended", service["EnergyTransferType"])
        else:
            tc.assert_eq(["DC_extended"], service["SupportedEnergyTransferMode"]["EnergyTransferMode"])
        exchange("ServicePaymentSelection" if din else "PaymentServiceSelection", {
            "SelectedPaymentOption": "ExternalPayment",
            "SelectedServiceList": {"SelectedService": [{"ServiceID": 1}]},
        })
        exchange("ContractAuthentication" if din else "Authorization", {})
        for status in ("EVSE_Ready", "EVSE_Shutdown"):
            parameters = exchange("ChargeParameterDiscovery", {
                ("EVRequestedEnergyTransferType" if din else "RequestedEnergyTransferMode"): "DC_extended",
                "DC_EVChargeParameter": {
                    "DC_EVStatus": {"EVReady": False, "EVErrorCode": "NO_ERROR", "EVRESSSOC": 47},
                    "EVMaximumCurrentLimit": {"Multiplier": 0, "Unit": "A", "Value": 120},
                    "EVMaximumVoltageLimit": {"Multiplier": 0, "Unit": "V", "Value": 400},
                },
            })
            tc.assert_eq(status, parameters["DC_EVSEChargeParameter"]["DC_EVSEStatus"]["EVSEStatusCode"])
        tc.assert_eq(47, tc.api("iso15118/state_din70121" if din else "iso15118/state_iso2")["soc"])

    exchange("SessionStop", {} if din else {"ChargingSession": "Terminate"})
    # The vehicle must get the chance to close first, especially on MEB.
    sock.settimeout(0.2)
    try:
        sock.recv(1)
    except TimeoutError:
        return
    tc.fail("Unexpected data or charger-initiated FIN after SessionStopRes")


def run_probe(tc, protocols, expected_protocol, *, early_stop=False):
    config = dict(environment.saved_config, read_soc=expected_protocol is not None)
    tc.api("iso15118/config", config, timeout=5)
    environment.reset_session()
    response = sdp_request(environment.iface, SDP_SECURITY_NO_TLS, expected_from=environment.secc_ll)
    assert response is not None
    tc.assert_eq(SDP_SECURITY_NO_TLS, response["security"])
    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect((response["secc_ll"], response["port"], 0, socket.if_nametoindex(environment.iface)))
        probe(tc, sock, protocols, expected_protocol, early_stop=early_stop)

    # Only inspect the current attempt, never an earlier test's successful handoff.
    time.sleep(2.5)
    _, accepted, trace = tc.http_request("GET", "/trace_log", timeout=15).rpartition(b"Common: Accepted connection")
    tc.assert_eq(True, bool(accepted))
    tc.assert_eq(True, b"Switching to IEC 61851 temporary mode" in trace)
    tc.assert_eq(config, tc.api("iso15118/config"))


def test_early_terminate(tc: TestContext):
    run_probe(tc, [DIN, ISO2], ISO2, early_stop=True)


def test_iso2_soc(tc: TestContext):
    run_probe(tc, [ISO2], ISO2)


def test_din_soc(tc: TestContext):
    run_probe(tc, [DIN], DIN)


def test_iso2_when_ev_prefers_din(tc: TestContext):
    iso2 = dict(ISO2, SchemaID=0)
    run_probe(tc, [dict(DIN, SchemaID=1), iso2], iso2)


def test_iso2_preferred(tc: TestContext):
    iso2 = dict(ISO2, SchemaID=0, Priority=1)
    run_probe(tc, [dict(DIN, SchemaID=1, Priority=2), iso2], iso2)


def test_iso2_first_in_list(tc: TestContext):
    run_probe(tc, [ISO2, DIN], ISO2)


def test_equal_priority(tc: TestContext):
    run_probe(tc, [dict(DIN, Priority=2), ISO2], ISO2)


def test_skip_soc(tc: TestContext):
    run_probe(tc, [DIN, ISO2], None)


if __name__ == "__main__":
    run_testsuite(locals(), factory_reset=False)
