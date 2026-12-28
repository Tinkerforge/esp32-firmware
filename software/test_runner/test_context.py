from pathlib import Path
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from functools import partial
import hashlib
import traceback
import typing
from dataclasses import dataclass, field
import argparse
import fnmatch
import json
import os
import re
import io
import ssl
import socket
import subprocess
import sys
import tempfile
import time
import random
from urllib.error import URLError, HTTPError
from urllib.request import Request, urlopen, HTTPDigestAuthHandler, build_opener, install_opener
from uuid import uuid4

import esptool.cmds
from esptool.targets import ESP32ROM

from tinkerforge.ip_connection import IPConnection, Device

from . import parttool
from .https_server import TestHTTPSServer
from .testbox.emulator import CONTROL_PORT, create_emulated_testbox
from .testbox.testbox import TestBox
from .testbox.warp2 import WARP2TestBox
from .testbox.warp3 import WARP3TestBox
from .testbox.warp4 import WARP4TestBox
from .testbox.wem import WEMTestBox
from .device_type import DeviceType

import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')

from tinkerforge_util.colored import red, green, blue, purple, gray

type TestFn = Callable[[TestContext], typing.Any]

@dataclass
class TestCaseInfo:
    name: str
    fn: TestFn

@dataclass
class TestSuiteInfo:
    module: str
    suite: str
    tests: list[TestCaseInfo]
    suite_setup:    TestFn | None = None
    suite_teardown: TestFn | None = None
    setup:     TestFn | None = None
    teardown:  TestFn | None = None

type JSON = typing.Mapping[str, JSON] | typing.Sequence[JSON] | str | int | float | bool | None

_HTTP_DIGEST_REALM = 'esp32-lib'


class _IECStateMismatch(AssertionError):
    pass


def _missing_test_modules(modules: Mapping[str, bool], *names: str) -> list[str]:
    return [name for name in names if not modules.get(name)]


def minutes_since_epoch(ts: float | None = None) -> int:
    return int(time.time() if ts is None else ts) // 60


def midnight_today_minutes(ts: float | None = None) -> int:
    """Return midnight UTC in minutes since the epoch."""
    minutes_per_day = 24 * 60
    return minutes_since_epoch(ts) // minutes_per_day * minutes_per_day


def random_nfc_tag_id() -> str:
    return uuid4().bytes[:7].hex(':').upper()


def listener_open(family: int, address: tuple) -> bool:
    with socket.socket(family, socket.SOCK_STREAM) as connection:
        connection.settimeout(1)
        try:
            connection.connect(address)
        except ConnectionRefusedError:
            return False
        return True


AUTOMATION_HTTP_GET_POST_PUT = 4


def make_automation_http_trigger(url_suffix: str, method: int = AUTOMATION_HTTP_GET_POST_PUT, payload: str = '') -> list[JSON]:
    from software.src.modules.automation.generated.automation_trigger_id_enum import AutomationTriggerID
    return [AutomationTriggerID.HTTP, {'method': method, 'url_suffix': url_suffix, 'payload': payload}]


def make_automation_print_action(message: str) -> list[JSON]:
    from software.src.modules.automation.generated.automation_action_id_enum import AutomationActionID
    return [AutomationActionID.PRINT, {'message': message}]


def make_automation_task(trigger: list[JSON], action: list[JSON], delay: int = 0) -> dict[str, JSON]:
    return {'trigger': trigger, 'action': action, 'delay': delay}


@dataclass
class TestContext:
    _fifo_in:  typing.TextIO | None
    _fifo_out: typing.TextIO | None

    _serial_port: str | None
    _esp_host: str | None
    _brickd_host: str | None

    _emulated_product: str | None = None

    _testbox: TestBox | None = None

    _to_restore_suite: dict[str, JSON] = field(default_factory=dict)
    _to_restore: dict[str, JSON] = field(default_factory=dict)

    _debug_fs_enabled: bool | None = None

    _args: typing.Any = None
    _host_only: bool = False

    _test_start: float = None

    _http_digest_credentials: tuple[str, str] = None

    api_schema_port_list: list[tuple[str, int]] = field(default_factory=lambda: [('http', 80), ('https', 443)])

    def init_testbox(self):
        if self._emulated_product is not None:
            testbox = create_emulated_testbox(self._emulated_product)
            testbox.tc = self
            testbox.start('127.0.0.1', CONTROL_PORT)
            self._testbox = testbox
            return True

        if self._brickd_host is None:
            return False

        testbox_host = self._brickd_host
        if testbox_host in ('localhost', '127.0.0.1', '::1'):
            testbox_host = socket.gethostname()

        if testbox_host.startswith('warp4'):
            testbox = WARP4TestBox()
        elif testbox_host.startswith('warp3'):
            testbox = WARP3TestBox()
        elif testbox_host.startswith('warp2'):
            testbox = WARP2TestBox()
        elif testbox_host.startswith('wem'):
            testbox = WEMTestBox()
        else:
            return False

        testbox.tc = self
        testbox.start(self._brickd_host, 4223)
        self._testbox = testbox
        return True

    def get_testbox(self) -> TestBox:
        if self._testbox is None:
            if not self.init_testbox():
                self.skip("No testbox connected")

        assert self._testbox is not None
        return self._testbox

    def _get_callee(self):
        stack = traceback.extract_stack()
        return traceback.format_list([stack[-3]])[0]

    class SkipTestError(Exception):
        pass

    def skip(self, reason=""):
        raise TestContext.SkipTestError(reason)

    def require_modules(self, *names: str) -> Mapping[str, bool]:
        """Skip if any requested module is disabled or absent on the device."""
        modules = self.api('info/modules')
        missing = _missing_test_modules(modules, *names)
        if missing:
            self.skip(f"Required modules not available: {', '.join(missing)}")
        return modules

    def _to_runner(self, cmd, **kwargs):
        kwargs = dict({"testname": self.testname}, **kwargs)
        payload = json.dumps([cmd, kwargs], separators=(',', ':')) + "\n"
        if self._fifo_out is not None:
            self._fifo_out.write(payload)
        else:
            match cmd:
                case 'notify_test_start':
                    self._test_start = time.monotonic()
                    print(f"Started {kwargs["testname"]}", end=" ")
                    sys.stdout.flush()

                case 'notify_test_success':
                    print(green("Success"), f"({time.monotonic() - self._test_start:.3f}s)")

                case 'notify_test_failure':
                    print(red("Failure"), f"({time.monotonic() - self._test_start:.3f}s)")
                    print("    " + "\n    ".join(x.removeprefix('  ') for x in kwargs["error"].split("\n")))

                case 'notify_test_error':
                    print(purple("Error"), f"({time.monotonic() - self._test_start:.3f}s)")
                    print("    " + "\n    ".join(kwargs["tb"].split("\n")))

                case 'notify_test_skipped':
                    print(blue("Skipped"), kwargs["reason"])

                case 'set_test_timeout':
                    print(gray("Set test timeout to"), kwargs["timeout"])

                case 'dbg':
                    print(kwargs["message"], end="")

    def set_test_timeout(self, timeout: float):
        self._to_runner("set_test_timeout", timeout=timeout)

    def _notify_test_start(self, testname: str):
        self.testname = testname
        self._to_runner("notify_test_start")

    def _notify_test_success(self):
        self._to_runner("notify_test_success")
        self.testname = ""

    def _notify_test_failure(self, error: str, tb: str):
        self._to_runner("notify_test_failure", error=error, tb=tb)
        self.testname = ""

    def _notify_test_error(self, error: str, tb: str):
        self._to_runner("notify_test_error", error=error, tb=tb)
        self.testname = ""

    def _notify_test_skipped(self, reason: str):
        self._to_runner("notify_test_skipped", reason=reason)
        self.testname = ""

    def dbg(self, *args, **kwargs):
        x = io.StringIO()
        print(*args, file=x, **kwargs)
        message = x.getvalue()
        self._to_runner("dbg", message=message + ("\n" if not message.endswith("\n") else ""))

    def _wait_for_start(self):
        if self._fifo_in is not None:
            self._fifo_in.readline()

    def _erase_littlefs_header(self):
        if not self._serial_port:
            return False

        with esptool.cmds.connect_with_retries(self._serial_port, 115200, "esp32", max_retries=3) as esp, ExitStack() as stack:
            stack.callback(esptool.cmds.reset_chip, esp)

            esp.change_baud(2000000)

            esptool.cmds.attach_flash(esp)

            # Hardcode partition offset for now.
            partition_offset = 0xc90000

            esptool.cmds.erase_region(esp, partition_offset, 8192, force=True)

        return True

    @staticmethod
    def digest_credentials(username: str, password: str) -> tuple[str, str]:
        """Return the username and digest hash for config writes and api(auth=...)."""
        digest_hash = hashlib.md5(f'{username}:{_HTTP_DIGEST_REALM}:{password}'.encode('utf-8')).hexdigest()
        return username, digest_hash

    def enable_digest_auth(self, user, password):
        self._http_digest_credentials = (user, password)

    def disable_digest_auth(self):
        self._http_digest_credentials = None

    def http_request(self,
                     method: typing.Literal['GET', 'PUT', 'POST', 'DELETE'],
                     path: str, payload: str | bytes = "",
                     headers: typing.MutableMapping[str, str] = {},
                     timeout: float = 120,
                     parse: bool = False,
                     schema_port: tuple[str, int] = None,
                     verify_cert: bool = False,
                     credentials: tuple[str, str] = None):
        if self._esp_host is None:
            self.skip("ESP Host not passed. Can't send HTTP requests")

        if isinstance(payload, str):
            payload = payload.encode('utf-8')

        if not verify_cert:
            old_default_context = ssl._create_default_https_context
            ssl._create_default_https_context = ssl._create_unverified_context

        try:
            if schema_port is not None:
                schema_list = [schema_port]
            else:
                schema_list = self.api_schema_port_list

            exc = None
            for schema, port in schema_list:
                uri = f'{schema}://{self._esp_host}:{port}{path}'

                req = Request(uri, data=payload, method=method, headers=headers)

                if credentials is None and self._http_digest_credentials is None:
                    open_fn = urlopen
                else:
                    creds = credentials if credentials else self._http_digest_credentials

                    auth_handler = HTTPDigestAuthHandler()
                    auth_handler.add_password(realm=_HTTP_DIGEST_REALM,
                                              uri=uri,
                                              user=creds[0],
                                              passwd=creds[1])
                    opener = build_opener(auth_handler)
                    open_fn = opener.open

                try:
                    with open_fn(req, timeout=timeout) as resp:
                        result = resp.read()
                        if parse:
                            return json.loads(result)
                        else:
                            return result
                except HTTPError as e:
                    e.msg += ":" + e.read().decode('utf-8')
                    # Non-redirect HTTP errors imply that this schema/port combination works.
                    if e.code == 307:
                        exc = e
                    else:
                        raise
                except URLError as e:
                    if exc is None or not isinstance(e.reason, ConnectionRefusedError):
                        exc = e
                except Exception as e:
                    exc = e

            raise exc
        finally:
            if not verify_cert:
                ssl._create_default_https_context = old_default_context


    def factory_reset(self, skip_health_check=True) -> typing.Literal['api', 'usb']:
        if not skip_health_check:
            self.check_device_health()

        try:
            self.api('factory_reset', {"do_i_know_what_i_am_doing": True}, timeout=10)
            return 'api'
        except:
            if self._serial_port:
                self._erase_littlefs_header()
                return 'usb'
            raise


    def wait_for_reboot(self, pre_reboot_delay=10, bootup_timeout=30):
        time.sleep(pre_reboot_delay)

        # Wait for the host to be responsive

        for retry in range(bootup_timeout):
            try:
                self.api('info/version', timeout=1)
                break
            except Exception as e:
                if retry < bootup_timeout - 1:
                    time.sleep(1)
                    continue
                raise

    def reboot(self, wait_for_host_responsive=True):
        self.check_device_health()

        # Fast reboot via esptool, if serial port available
        if self._serial_port:
            with ESP32ROM(self._serial_port) as esp:
                esp.connect()
                esptool.cmds.reset_chip(esp)
        else:
            # No serial port, use slow reboot via API
            self.api('reboot', '')

        if wait_for_host_responsive:
            self.wait_for_reboot(6.5 if self._serial_port else 9)

    def assert_(self, actual):
        if not actual:
            raise AssertionError(f"Expected {actual=} to be true\n" + self._get_callee())

        return actual

    def assert_true(self, actual):
        if not actual:
            raise AssertionError(f"Expected {actual=} to be true\n" + self._get_callee())

        return actual

    def assert_false(self, actual):
        if actual:
            raise AssertionError(f"Expected {actual=} to be false\n" + self._get_callee())

        return actual

    def assert_not(self, actual):
        if actual:
            raise AssertionError(f"Expected {actual=} to be false\n" + self._get_callee())

        return actual

    def assert_eq(self, expected, actual):
        if not (actual == expected):
            raise AssertionError(f"Expected {actual=} to be equal to {expected=}\n" + self._get_callee())

        return actual

    def assert_ne(self, expected, actual):
        if not (actual != expected):
            raise AssertionError(f"Expected {actual=} to not be equal to {expected=}\n" + self._get_callee())

        return actual

    def assert_le(self, expected, actual):
        if not (actual <= expected):
            raise AssertionError(f"Expected {actual=} to be less than or equal to {expected=}\n" + self._get_callee())

        return actual

    def assert_lt(self, expected, actual):
        if not (actual < expected):
            raise AssertionError(f"Expected {actual=} to be less than {expected=}\n" + self._get_callee())

        return actual

    def assert_ge(self, expected, actual):
        if not (actual >= expected):
            raise AssertionError(f"Expected {actual=} to be greater than {expected=}\n" + self._get_callee())

        return actual

    def assert_gt(self, expected, actual):
        if not (actual > expected):
            raise AssertionError(f"Expected {actual=} to be greater than {expected=}\n" + self._get_callee())

        return actual

    def assert_search(self, expected: typing.Union[str, re.Pattern], actual) -> re.Match:
        if isinstance(expected, re.Pattern):
            match = expected.search(actual)
        else:
            match = re.search(expected, actual)

        if match is None:
            raise AssertionError(f"Expected {actual=} to contain pattern {expected=}\n" + self._get_callee())

        return match

    def assert_contains(self, expected, actual):
        if not (expected in actual):
            raise AssertionError(f"Expected {actual=} to contain {expected=}\n" + self._get_callee())

        return actual

    def assert_in(self, expected, actual):
        if not (actual in expected):
            raise AssertionError(f"Expected {actual=} to be in {expected=}\n" + self._get_callee())

        return actual

    def assert_epsilon(self, expected, epsilon, actual):
        if not (expected - epsilon) <= actual <= (expected + epsilon):
            raise AssertionError(f"Expected {actual=} to be in range {expected=} ± {epsilon=}\n" + self._get_callee())

        return actual

    def assert_list_eq(self, expected, actual):
        if len(expected) != len(actual):
            missing = set(expected).difference(set(actual))
            unexpected = set(actual).difference(set(expected))
            msg = f"Expected list of length {len(actual)} but got list of length {len(expected)}."
            if missing:
                msg += f"\n\tMissing {", ".join(missing)}"
            if unexpected:
                msg += f"\n\tUnexpected {", ".join(unexpected)}"
            raise AssertionError(msg)

        errors = []

        for i, tup in enumerate(zip(expected, actual)):
            e, a = tup
            if e != a:
                errors.append(f"At index {i}: Expected {e} but got {a}")

        if len(errors) > 0:
            raise AssertionError(f"Expected lists to be equal but they are not.\n\t{'\n\t'.join(errors)}")

    def assert_not_raising(self, expected: type, actual: Callable[[], typing.Any]):
        try:
            actual()
        except Exception as e:
            if isinstance(e, expected):
                traceback.print_exc(e)
                raise AssertionError(f"Expected to not raise {expected} but an exception of this type was raised!")
            raise e

    class NoPayload:
        pass

    def api(self, api: str, payload: JSON | NoPayload = NoPayload(), *, timeout: float = 120, auth: tuple[str, str] | None = None) -> typing.Any:
        if isinstance(payload, TestContext.NoPayload):
            method, body, extra_headers = 'GET', '', {}
        else:
            method, body, extra_headers = 'PUT', json.dumps(payload), {"Content-Type": "application/json"}

        headers: dict[str, str] = dict(extra_headers)

        try:
            return self.http_request(method, '/' + api, body, headers=headers, timeout=timeout, parse=isinstance(payload, TestContext.NoPayload))
        except HTTPError as e:
            if auth is None or e.code != 401:
                raise

            www_auth = e.headers.get('WWW-Authenticate', '') if e.headers is not None else ''
            if not www_auth.lower().startswith('digest '):
                raise

            challenge = www_auth[7:]
            user, digest_hash = auth
            headers['Authorization'] = self._build_digest_authorization(challenge, user, digest_hash, method, '/' + api)
            try:
                return self.http_request(method, '/' + api, body, headers=headers, timeout=timeout, parse=isinstance(payload, TestContext.NoPayload))
            except HTTPError as e2:
                e2.msg += ":" + e2.read().decode('utf-8')
                raise

    def assert_api_error(
        self, path: str, payload: JSON, *message_parts: str, status: int = 400, auth: tuple[str, str] | None = None,
    ) -> None:
        try:
            self.api(path, payload, auth=auth)
        except HTTPError as error:
            self.assert_eq(status, error.code)
            for part in message_parts:
                self.assert_contains(part, error.msg)
        else:
            self.fail(f'{path} unexpectedly accepted the request')

    def assert_config_update_rejected(
        self, path: str, payload: JSON, *message_parts: str, auth: tuple[str, str] | None = None,
    ) -> None:
        original = self.api(path, auth=auth)
        self.assert_api_error(path, payload, *message_parts, auth=auth)
        self.assert_eq(original, self.api(path, auth=auth))

    @staticmethod
    def _parse_digest_challenge(challenge: str) -> dict[str, str]:
        fields: dict[str, str] = {}
        remainder = challenge + ', '
        while True:
            comma = remainder.find(',')
            if comma < 0:
                break
            pair = remainder[:comma].strip()
            remainder = remainder[comma + 1:]

            eq = pair.find('=')
            if eq < 0:
                continue
            name = pair[:eq].strip()
            value = pair[eq + 1:].strip()
            if value.startswith('"') and value.endswith('"') and len(value) >= 2:
                value = value[1:-1]
            fields[name] = value
        return fields

    @staticmethod
    def _build_digest_authorization(challenge: str, user: str, digest_hash: str, method: str, uri: str) -> str:
        fields = TestContext._parse_digest_challenge(challenge)
        realm = fields.get('realm', '')
        nonce = fields.get('nonce', '')
        qop = fields.get('qop', '')
        opaque = fields.get('opaque', '')

        nc = '00000001'
        cnonce = hashlib.md5(os.urandom(8)).hexdigest()[:16]

        ha2 = hashlib.md5(f'{method}:{uri}'.encode('utf-8')).hexdigest()
        response_input = f'{digest_hash}:{nonce}:{nc}:{cnonce}:{qop}:{ha2}'
        response = hashlib.md5(response_input.encode('utf-8')).hexdigest()

        parts = [
            f'username="{user}"',
            f'realm="{realm}"',
            f'nonce="{nonce}"',
            f'uri="{uri}"',
            f'qop={qop}',
            f'nc={nc}',
            f'cnonce="{cnonce}"',
            f'response="{response}"',
        ]
        if opaque:
            parts.append(f'opaque="{opaque}"')
        return 'Digest ' + ', '.join(parts)

    def fail(self, message: str):
        raise AssertionError(f"Test failure: {message}")

    def wait_for(
        self, assert_fn: typing.Callable[[], typing.Any], *, timeout: float = 5.0, poll_delay: float = 0.1,
        format_last_failure: Callable[[AssertionError | None], str] = str,
    ) -> typing.Any:
        start = time.monotonic()
        end = start + timeout

        act = '___assert_fn did not succeed yet___'
        e: AssertionError | None = None
        while time.monotonic() <= end:
            try:
                act = assert_fn()
                break
            except AssertionError as ae:
                e = ae
                time.sleep(poll_delay)
        else:
            failure = "\n    ".join(format_last_failure(e).splitlines())
            raise AssertionError(f"Timed out while waiting for assert to not fail. Last failure:\n    {failure}")

        return act

    def wait_for_iec_state(
        self, state: int, *, timeout: float = 10, error_message: str | Callable[[], str] | None = None,
    ) -> None:
        """Wait for an IEC 61851 state, appending an optional message on timeout.

        A callable message is evaluated only when the wait times out.
        """
        self.require_modules('evse_common')
        self._wait_for_iec_state(state, timeout, error_message=error_message)

    def _wait_for_iec_state(
        self, state: int, timeout: float, *, error_message: str | Callable[[], str] | None = None,
    ) -> None:
        self.wait_for(
            partial(self._assert_iec_state, state, detailed_failure=error_message is not None),
            timeout=timeout,
            poll_delay=0.25,
            format_last_failure=str if error_message is None else partial(self._format_iec_state_failure, error_message),
        )

    def _assert_iec_state(self, state: int, *, detailed_failure: bool) -> None:
        actual = self.api('evse/state/iec61851_state', timeout=3)
        if detailed_failure and actual is not None and actual != state:
            raise _IECStateMismatch(f"Expected IEC 61851 state {state}, got {actual}.")
        self.assert_eq(state, actual)

    @staticmethod
    def _format_iec_state_failure(error_message: str | Callable[[], str], error: AssertionError | None) -> str:
        message = error_message() if callable(error_message) else error_message
        separator = ' ' if isinstance(error, _IECStateMismatch) else '\n'
        return f"{error}{separator}{message}"

    def _evse_meter_voltages(self) -> list[float] | None:
        """Return L1-L3 voltages from the EVSE's own meter, not an external meter."""
        from software.src.modules.meters.generated.meter_class_id_enum import MeterClassID
        from software.src.modules.meters.generated.meter_value_id import MeterValueID

        def meter_detected() -> bool:
            if self.api('evse/hardware_configuration/energy_meter_type') != 0:
                return True
            # Give the Bricklet time to detect a meter before treating it as absent.
            self.assert_ge(30_000, self.api('evse/low_level_state/uptime'))
            return False

        slot = 0
        while True:
            try:
                config = self.api(f'meters/{slot}/config')
            except HTTPError as error:
                if error.code != 404:
                    raise
                if self.wait_for(meter_detected, timeout=90, poll_delay=1):
                    # The Bricklet has a meter, but no slot exposes its voltages.
                    # Allow the full 10-second fallback interval plus API update time.
                    time.sleep(11)
                return None
            if config[0] == MeterClassID.EVSE_V2:
                break
            slot += 1

        def get_voltages() -> list[float] | None:
            value_ids = self.api(f'meters/{slot}/value_ids')
            if not value_ids and not meter_detected():
                return None

            values = self.api(f'meters/{slot}/values')
            self.assert_eq(len(value_ids), len(values))
            voltages = []
            for value_id in (MeterValueID.VoltageL1N, MeterValueID.VoltageL2N, MeterValueID.VoltageL3N):
                self.assert_in(value_ids, value_id)
                voltage = values[value_ids.index(value_id)]
                self.assert_ne(None, voltage)
                voltages.append(voltage)
            return voltages

        return self.wait_for(get_voltages, timeout=90, poll_delay=1)

    def wait_for_evse_phases_settled(self) -> None:
        """Wait for the EVSE's single-phase supply fallback and any resulting switch."""
        if self.api('evse/hardware_configuration/evse_version') < 20:
            return  # EVSE 1.x does not report phase control.

        connected_voltage = 180.0
        voltages = self._evse_meter_voltages()
        l1_only = voltages is not None and voltages[0] > connected_voltage and all(v <= connected_voltage for v in voltages[1:])
        if l1_only:
            # The Bricklet starts its 10-second timer after it has read the meter.
            self.wait_for(lambda: self.assert_eq(1, self.api('evse/phases_connected/phases')), timeout=30, poll_delay=1)

        def check() -> None:
            state = self.api('evse/low_level_state')
            self.assert_eq(0, state['phases_state'])
            self.assert_eq(state['phases_requested'], state['phases_current'])
            if l1_only:
                self.assert_eq(1, state['phases_current'])

        # A phase switch after the contactor was switched on can disconnect CP for about a minute.
        self.wait_for(check, timeout=90, poll_delay=1)

    def wait_for_meter_check(self) -> None:
        """Wait until require_meter allows charging. It blocks until its first check of a newly detected meter."""
        if not self.api('info/modules').get('require_meter'):
            return

        if self.api('evse/hardware_configuration/evse_version') < 20:
            has_meter = len(self.api('meters/0/value_ids')) > 0
        else:
            has_meter = self.api('evse/hardware_configuration/energy_meter_type') != 0

        if has_meter:
            self.wait_for(lambda: self.assert_gt(0, self.api('evse/slots/13/max_current')), timeout=60, poll_delay=1)

    def unplug_test_vehicle(self, testbox: TestBox, *, disconnect_timeout: float = 10) -> None:
        self.require_modules('evse_common', 'charge_tracker')
        testbox.set_cp('A')
        self._wait_for_iec_state(0, disconnect_timeout)
        self.wait_for(
            lambda: self.assert_eq(-1, self.api('charge_tracker/current_charge/user_id', timeout=3)),
            timeout=10,
        )

    def wait_for_clock_synced(self, timeout: float = 30) -> dict:
        """Waits until the device clock is synced (e.g. via NTP after a reboot) and returns rtc/time."""
        def check() -> dict:
            t = self.api('rtc/time')
            self.assert_ne(0, t['year'])
            return t

        return self.wait_for(check, timeout=timeout, poll_delay=0.5)

    def assert_fail(self, assert_fn: typing.Callable[[], typing.Any]):
        """Assert that the passed function raises an AssertionError"""
        error = None

        try:
            assert_fn()
        except AssertionError as e:
            error = e

        if error is None:
            raise AssertionError(f"Assertion failed: expected inner asserts to fail but all succeeded. ({self._get_callee()})")

    def assert_xor(self, assert_fn_left, assert_fn_right):
        """Assert that exactly one of the passed functions raises an AssertionError"""
        left_error = None
        right_error = None

        try:
            assert_fn_left()
        except AssertionError as e:
            left_error = e

        try:
            assert_fn_right()
        except AssertionError as e:
            right_error = e

        if left_error is None and right_error is None:
            raise AssertionError(f"Assertion failed: expected one failed assertion but both succeeded\n" + self._get_callee())

        if left_error is not None and right_error is not None:
            raise AssertionError(f"Assertion failed: expected one failed assertion but both failed. Left {left_error} right {right_error}\n" + self._get_callee())

    def get_local_ip(self) -> str:
        """Returns local IP address that can reach the DUT.

        Uses UDP-connect trick: Connecting a UDP socket to the
        device (without sending data) lets the OS pick the right source address.
        """
        if self._esp_host is None:
            self.skip("Can't detect local IP")
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((self._esp_host, 80))
            return s.getsockname()[0]
        finally:
            s.close()

    def generate_self_signed_cert(self, ip: str | None = None) -> tuple[str, str]:
        """Generate a self-signed EC P-256 certificate valid for the given IP.

        If ip is None, use get_local_ip.
        Returns (cert_pem, key_pem).
        Requires the openssl CLI to be available on the test machine.
        """
        if ip is None:
            ip = self.get_local_ip()
        with tempfile.TemporaryDirectory() as d:
            key_path = os.path.join(d, "key.pem")
            cert_path = os.path.join(d, "cert.pem")
            subprocess.check_call([
                "openssl", "req", "-x509",
                "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-days", "3650", "-nodes",
                "-subj", "/CN=test",
                "-addext", f"subjectAltName=IP:{ip}",
                "-keyout", key_path,
                "-out", cert_path,
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            with open(key_path) as f:
                key_pem = f.read()
            with open(cert_path) as f:
                cert_pem = f.read()

        return cert_pem, key_pem

    def create_test_user(self, *, username: str, display_name: str, current_ma: int = 6000) -> int:
        """Create a test user and return its ID. The caller handles removal."""
        if not self.api('info/modules').get('users'):
            self.skip('The users module is not available')

        user_id = self.api('users/config/next_user_id')
        if user_id == 0:
            self.skip('No free user ID to create a test user')

        self.api('users/add', {
            'id': user_id,
            'roles': 0,
            'current': current_ma,
            'display_name': display_name,
            'username': username,
            'digest_hash': '',
        })
        return user_id

    def create_test_https_server(
        self, cert_id: int, cert_name: str, *, cleanup: ExitStack | None = None,
    ) -> TestHTTPSServer:
        """Create an HTTPS test server with auto-generated self-signed cert.

        - Generates a self-signed cert for the local IP
        - Starts the HTTPS server
        - Uploads the CA cert to the device

        Pass a cleanup stack to stop the server and remove the certificate
        automatically. Otherwise the caller is responsible for both.
        """
        self.require_modules('certs')
        local_ip = self.get_local_ip()
        ca_pem, key_pem = self.generate_self_signed_cert(local_ip)

        server = TestHTTPSServer(ca_pem, key_pem, local_ip)
        server.start()

        with ExitStack() as startup:
            startup.callback(server.stop)
            self.api('certs/add', {
                'id': cert_id,
                'name': cert_name,
                'cert': ca_pem,
            })
            startup.pop_all()

        if cleanup is not None:
            cleanup.callback(self.api, 'certs/remove', {'id': cert_id})
            cleanup.callback(server.stop)

        return server

    def device_type(self) -> DeviceType:
        """Example usage:
        dt = tc.device_type()
        dt.is_wem()        # any WARP Energy Manager
        dt.is_warp()       # any WARP Charger
        dt.is_warp(3)      # only WARP3
        dt.is_warp([2, 3]) # WARP2 or WARP3
        dt.is_eltako() # Eltako Wallbox
        """
        return DeviceType(self.api('info/name/type'))

    def restore_before_suite_teardown(self, api: str):
        self._to_restore_suite[api] = self.api(api)

    def _restore_suite(self):
        for api, payload in self._to_restore_suite.items():
            self.api(api, payload)

    def restore_before_teardown(self, api: str):
        original = self.api(api)
        self._to_restore[api] = original
        return original

    def _restore(self):
        for api, payload in self._to_restore.items():
            self.api(api, payload)
        self._to_restore.clear()

    def override_config(
        self, cleanup: ExitStack, path: str, changes: Mapping[str, JSON], *, timeout: float = 120,
    ) -> None:
        """Apply changes and restore the original config when the cleanup stack exits."""
        original = self.api(path, timeout=timeout)
        cleanup.callback(self.api, path, original, timeout=timeout)
        self.api(path, {**original, **changes}, timeout=timeout)

    def find_free_port(self, start: int) -> int:
        """Return *start* if it is available, otherwise increment until a free port is found."""
        for port in range(start, start + 100):
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.bind(("0.0.0.0", port))
                    return port
            except OSError:
                continue
        raise RuntimeError(f"No free TCP port found in range {start}..{start + 99}")

    def find_free_meter_slot(self) -> int:
        """Return the first unused meter slot, or -1 if all slots are occupied."""
        self.require_modules('meters')
        from software.src.modules.meters.generated.meter_class_id_enum import MeterClassID
        slot = 0
        while True:
            try:
                config = self.api(f'meters/{slot}/config')
            except HTTPError as error:
                if error.code == 404:
                    return -1
                raise
            if config[0] == MeterClassID.NONE:
                return slot
            slot += 1

    def debug_fs_enabled(self):
        if self._debug_fs_enabled is None:
            try:
                self.http_request('GET', '/debug/fs/')
                self._debug_fs_enabled = True
            except HTTPError as e:
                if e.code == 404:
                    self._debug_fs_enabled = False
                else:
                    raise
        return self._debug_fs_enabled

    def create_directory(self, path: str):
        if not self.debug_fs_enabled():
            self.skip("Firmware was built without DEBUG_FS_ENABLE")

        self.http_request('PUT', f"/debug/fs{path}{'' if path.endswith('/') else '/'}")

    def upload_file(self, path: str, data: bytes):
        if not self.debug_fs_enabled():
            self.skip("Firmware was built without DEBUG_FS_ENABLE")

        self.http_request('PUT', f"/debug/fs{path}", data)

    def download_file(self, path: str):
        if not self.debug_fs_enabled():
            self.skip("Firmware was built without DEBUG_FS_ENABLE")

        return self.http_request('GET', f"/debug/fs{path}")

    def remove_file(self, path: str, missing_ok: bool = False):
        if not self.debug_fs_enabled():
            self.skip("Firmware was built without DEBUG_FS_ENABLE")

        try:
            self.http_request('DELETE', f"/debug/fs{path}")
        except HTTPError as e:
            if missing_ok and e.code == 404:
                return
            raise

    def list_dir(self, path: str, recursive: bool = False):
        if not path.endswith('/'):
            path = path + '/'

        if not self.debug_fs_enabled():
            self.skip("Firmware was built without DEBUG_FS_ENABLE")

        html = self.http_request('GET', f"/debug/fs{path}").decode('utf-8')

        if listed_path := re.search('<h1>([^<]+)</h1>', html).group(1) != (path.removesuffix('/') if path != '/' else path):
            raise Exception(f"Attempted to list directory {path}, but received listing of directory {listed_path}!")

        entries = [path + e for e in re.findall('<a href="([^"]+)"', html)]

        if not recursive:
            return entries

        files = []

        for f in entries:
            if not f.endswith("/"):
                files.append(f)
            else:
                files += self.list_dir(f, True)

        return files

    @dataclass
    class Bricklet[T]:
        tc: 'TestContext'
        device_class: type[Device]
        enumeration_timeout: float = 1

        active_counter: typing.ClassVar[int] = 0

        def __enter__(self) -> T:
            self.ipcon = IPConnection()

            dev = None

            def cb_enumerate(uid, connected_uid, position, hardware_version, firmware_version, device_identifier, enumeration_type):
                nonlocal dev

                if enumeration_type == IPConnection.ENUMERATION_TYPE_DISCONNECTED:
                    return

                if device_identifier == self.device_class.DEVICE_IDENTIFIER:
                    dev = self.device_class(uid, self.ipcon)

            self.ipcon.register_callback(IPConnection.CALLBACK_ENUMERATE, cb_enumerate)

            if TestContext.Bricklet.active_counter == 0:
                self.tc.http_request('GET', '/hidden_proxy/enable')

            TestContext.Bricklet.active_counter += 1

            self.ipcon.connect(self.tc._esp_host, 4223)
            self.ipcon.enumerate()

            start = time.monotonic()
            while dev is None and time.monotonic() - start < self.enumeration_timeout:
                time.sleep(0.01)

            if dev is None:
                self.tc.skip(f"No {self.device_class.DEVICE_DISPLAY_NAME} enumerated.")

            return dev

        def __exit__(self, exc_type, exc_val, exc_tb):
            self.ipcon.disconnect()

            TestContext.Bricklet.active_counter -= 1
            if TestContext.Bricklet.active_counter == 0:
                self.tc.http_request('GET', '/hidden_proxy/disable')

            return False

    def check_device_health(self):
        if self._host_only:
            return

        self.assert_false(self.api('coredump/state/coredump_available'))

        if self.debug_fs_enabled():
            self.assert_(self.api('debug/state_slow/heap_integrity_ok'))
            self.assert_(self.api('debug/state_slow/slot_accounting_ok'))


    # @dataclass
    # class Cap:
    #     val: typing.Any
    #     "Value at the given point in time"

    #     at: float = -1
    #     "Absolute timestamp of captured data point"

    #     after: float = -1
    #     "Relative (to last) timestamp of captured data point"

    #     less: float = 0
    #     "Allow data point to be this much before the specified timestamp"

    #     more: float = 0
    #     "Allow data point to be this much after the specified timestamp"

    # def assert_capture_eq(self, expected: list[Cap], actual, *, print_cap_on_fail = False):
    #     """Assert that collected capture (see start_capture() and stop_capture()) is equal to the expected capture."""
    #     try:
    #         if len(expected) != len(actual):
    #             raise AssertionError(f"Assertion failed: actual capture has length {len(actual)}, expected {len(expected)}: " + self._get_callee())

    #         abs_time = 0

    #         for i, x in enumerate(zip(expected, actual)):
    #             e: TestContext.Cap = x[0]
    #             if e.at == -1 and e.after == -1:
    #                 raise Exception("Both at and after of an expected capture datapoint were not set! Set exactly one.")
    #             if e.at != -1 and e.after != -1:
    #                 raise Exception("Both at and after of an expected capture datapoint were set! Set exactly one.")

    #             if e.at == -1:
    #                 e.at = abs_time + e.after

    #             a_time, a_val = x[1]

    #             if not e.val.get(a_val):
    #                 raise AssertionError(f"Assertion failed: actual capture \"{e.val.message(a_val)}\" at index {i} (timestamp{a_time:.3f}): " + self._get_callee())

    #             lower = e.at - e.less
    #             upper = e.at + e.more
    #             if not lower <= a_time <= upper:
    #                 raise AssertionError(f"Assertion failed: actual capture has correct value {a_val} but timestamp {a_time:.3f} at index {i}, expected in range of {lower:.3f} to {upper:.3f}: " + self._get_callee())

    #             abs_time = a_time
    #     except:
    #         if print_cap_on_fail:
    #             print(f'{expected=}')
    #             print(f'{actual=}')
    #         raise


def _reset_before_suite(tc: TestContext, suite: TestSuiteInfo) -> bool:
    tc._wait_for_start()
    tc._notify_test_start(f"{suite.module}/{suite.suite}/suite_factory_reset")

    try:
        reset_method = tc.factory_reset(skip_health_check=True)

        if reset_method == 'usb' and tc.get_testbox().is_secure_boot_enabled():
            # USB factory reset destroyed the SBv2 cache. Wait for it to regenerate.
            tc.wait_for_reboot(pre_reboot_delay=10, bootup_timeout=60)
        else:
            tc.wait_for_reboot()

        tc.check_device_health()
        if tc.api("info/modules").get("evse_common", False):
            tc.wait_for_evse_phases_settled()
            tc.wait_for_meter_check()

    except Exception as e:
        tc._notify_test_error(error=str(e), tb=traceback.format_exc())
        return False

    tc._notify_test_success()
    return True


def _run_test(
    tc: TestContext, name: str, fn: TestFn | None, force_skip: bool,
    *, skip_reason: str = "Preceding setup or teardown not finished",
) -> typing.Literal['skipped', 'skip_called', 'failed', 'errored', 'finished']:
    if tc._args.list_tests:
        if fn is not None:
            tc._wait_for_start()
            tc._notify_test_start(name)
            tc._notify_test_skipped(reason="Listing tests")
        return True


    tc._wait_for_start()
    tc._notify_test_start(name)

    try:
        if name.endswith("/teardown"):
            tc._restore()
        if name.endswith("/suite_teardown"):
            tc._restore_suite()

        if force_skip:
            tc._notify_test_skipped(reason=skip_reason)
            return 'skipped'

        if fn is not None:
            tc.check_device_health()
            fn(tc)
            tc.check_device_health()
        tc._notify_test_success()
        return 'finished'
    except TestContext.SkipTestError as e:
        tc._notify_test_skipped(reason=str(e.args[0]))
        return 'skip_called'
    except AssertionError as e:
        tc._notify_test_failure(error=str(e), tb=traceback.format_exc())
        return 'failed'
    except Exception as e:
        tc._notify_test_error(error=str(e), tb=traceback.format_exc())
        return 'errored'

    raise Exception("unreachable")


# Splits abc{1,2,3,}ghi{,4}
# into ['abc1ghi', 'abc2ghi', 'abc3ghi', 'abcghi', 'abc1ghi4', 'abc2ghi4', 'abc3ghi4', 'abcghi4']
def brace_expand(test_filter):
    prefix = [""]
    for l in re.split(r"(\{[^\}]+\})", test_filter):
        if not l.startswith('{'):
            prefix = [x + l for x in prefix]
        else:
            l = l.removeprefix('{').removesuffix('}')
            old_prefix = prefix
            prefix = []
            for entry in l.split(","):
                prefix += [x + entry for x in old_prefix]

    return prefix


def run_testsuite(l: dict[str, typing.Any], *, factory_reset: bool = True, host_only: bool = False):
    suite = TestSuiteInfo(Path(l['__file__']).parts[-3], Path(l['__file__']).stem, [])

    parser = argparse.ArgumentParser()
    parser.add_argument("--test-filter", default='*')
    parser.add_argument("--fifo-in-path")
    parser.add_argument("--fifo-out-path")
    parser.add_argument("--host")
    parser.add_argument("--tty")
    parser.add_argument("--brickd")
    parser.add_argument("--emulator")
    parser.add_argument("--list-tests", action='store_true')
    parser.add_argument("--no-factory-reset", action='store_true', help="Skip the factory reset and 60-second wait before the suite")
    parser.add_argument("--no-shuffle", action='store_true')
    args = parser.parse_args()

    test_filter = brace_expand(args.test_filter)

    # l is locals() of the calling test suite script, containing test, setup and teardown functions.
    for k, v in l.items():
        if not callable(v):
            continue

        if k.startswith("test_") and any(fnmatch.fnmatch(k, f) for f in test_filter):
            suite.tests.append(TestCaseInfo(f"{suite.module}/{suite.suite}/{k}", v))

        if k == "suite_setup": suite.suite_setup = v
        if k == "suite_teardown": suite.suite_teardown = v
        if k == "setup": suite.setup = v
        if k == "teardown": suite.teardown = v

    tc = TestContext(
            open(args.fifo_in_path, 'r', buffering=1) if args.fifo_in_path else None,
            open(args.fifo_out_path, 'w', buffering=1) if args.fifo_in_path else None,
            args.tty,
            args.host,
            args.brickd,
            _emulated_product=args.emulator,
            _args=args,
            _host_only=host_only
        )

    if len(suite.tests) == 0:
        return

    if not args.no_shuffle:
        random.shuffle(suite.tests)

    reset_suite = factory_reset and not host_only and not args.list_tests and not args.no_factory_reset
    if reset_suite and not _reset_before_suite(tc, suite):
        for t in suite.tests:
            _run_test(tc, t.name, t.fn, force_skip=True, skip_reason="Suite factory reset failed")
        sys.exit(1)

    run = [
        'suite_setup',
        'setup',
        'test',
        'teardown',
        'suite_teardown'
    ]

    match _run_test(tc, f"{suite.module}/{suite.suite}/suite_setup", suite.suite_setup, 'suite_setup' not in run):
        case 'skipped':
            run = []
        case 'skip_called' | 'failed' | 'errored':
            run = ['suite_teardown']


    for t in suite.tests:
        run_test = run[:]


        match _run_test(tc, f"{suite.module}/{suite.suite}/setup", suite.setup, 'setup' not in run_test):
            case 'skipped':
                run_test = []
            case 'skip_called' | 'failed' | 'errored':
                run_test = ['teardown']
                run = ['suite_teardown']


        _run_test(tc, t.name, t.fn, 'test' not in run_test)

        if _run_test(tc, f"{suite.module}/{suite.suite}/teardown", suite.teardown, 'teardown' not in run_test) in ('failed', 'errored'):
            run = ['suite_teardown']


    _run_test(tc, f"{suite.module}/{suite.suite}/suite_teardown", suite.suite_teardown, 'suite_teardown' not in run)
