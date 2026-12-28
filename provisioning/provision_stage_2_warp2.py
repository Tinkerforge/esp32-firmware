#!/usr/bin/env -S uv run --active --script

import datetime
import getpass
import json
import os
import re
import sys
import time
import urllib.request
import csv
import traceback
import glob
import subprocess
import atexit
from pathlib import Path
from collections import namedtuple
from selenium import webdriver
from pypdf import PdfReader, PdfWriter
from tinkerforge_util.colored import red, green, blink, cyan, yellow
import tinkerforge_util as tfutil

tfutil.create_parent_module(__file__, 'provisioning')

from provisioning.tinkerforge.ip_connection import IPConnection, BASE58
from provisioning.tinkerforge.bricklet_nfc import BrickletNFC, SimpleGetTagID
from provisioning.tinkerforge.bricklet_evse_v2 import BrickletEVSEV2
from provisioning.provision_common.provision_common import *
from provisioning.provision_common.zbase32 import ZBASE32
from provisioning.provision_common.key_provisioning import (KeyProvisioningError, check_warp4_ota, is_warp4_release,
                                                          load_config as load_key_server_config, needs_provisioning_firmware,
                                                          provision_keys, verify_device_identity)
from provisioning.provision_stage_3_warp2 import Stage3

WARP_CHARGER_DIRECTORY = os.path.abspath(os.path.join(os.path.dirname(os.path.realpath(__file__)), '..', '..', 'warp-charger'))

files_to_commit = []
commit_message = None
evse = None
host = None
power_off_on_error = True
generation = None
sys_stdout = sys.stdout
sys_stderr = sys.stderr
sys_print = print

class TestAborted(Exception):
    pass

class LogWriter:
    def __init__(self):
        self.fp = None
        self.pending_data = ''

    def set_filename(self, filename):
        if self.fp != None:
            self.fp.close()

        self.fp = open(filename, 'a')
        self.fp.write(self.pending_data)
        self.fp.flush()
        self.pending_data = ''

    def write(self, data):
        sys_stdout.write(data)
        self.write_log(data)

    def write_log(self, data):
        log_data = tfutil.colored.strip(data.replace('\r', '\n'))

        if self.fp != None:
            return self.fp.write(log_data)

        self.pending_data += log_data

        return len(data)

    def flush(self):
        sys_stdout.flush()

        if self.fp != None:
            self.fp.flush()

log_writer = LogWriter()

def orig_print(*args, **kwargs):
    sys_print(*args, **kwargs)
    sys.stdout.flush()
    sys.stderr.flush()

def tprint(*args, **kwargs):
    global orig_print

    prefix = ''
    args = tuple(str(x) for x in args)

    if len(args) > 0 and args[0].startswith('\r'):
        args = (args[0][1:],) + args[1:]
        prefix = '\r'

    orig_print(prefix + datetime.datetime.now().isoformat(), *args, **kwargs)

print = tprint
dprint = tprint

def run_bricklet_tests(ipcon, result, scanner, ssid, stage3):
    global evse
    global generation

    enumerations = enumerate_devices(ipcon)

    master = next((e for e in enumerations if e.device_identifier == 13), None)
    evse_enum = next((e for e in enumerations if e.device_identifier == BrickletEVSEV2.DEVICE_IDENTIFIER), None)
    nfc_enum = next((e for e in enumerations if e.device_identifier == BrickletNFC.DEVICE_IDENTIFIER), None)
    warp4_co_enum = next((e for e in enumerations if e.device_identifier == 2184), None)

    if evse_enum is None:
        fatal_error("No EVSE Bricklet found!")

    # Don't check len(enumeraions) if this is a basic:
    # In this case we are connected to localhost and there's a lot of bricks and bricklets connected to the test PC

    if scanner.qr_variant != "B":
        if nfc_enum is None:
            fatal_error("No NFC Bricklet found!")

        if generation == 4:
            if warp4_co_enum is None:
                fatal_error("No WARP4-Co Bricklet found!")

            expected = 3
        else:
            expected = 2

        if len(enumerations) != expected:
            fatal_error("Unexpected number of devices! Expected {} but got {}.".format(expected, len(enumerations)))

    is_basic = master is not None

    evse = BrickletEVSEV2(evse_enum.uid, ipcon)
    jumper_config, has_lock_switch, evse_version, energy_meter_type = evse.get_hardware_configuration()

    is_smart = not is_basic and energy_meter_type == 0
    is_pro = not is_basic and energy_meter_type != 0

    if is_smart or is_pro:
        host = ssid + ".local"

    automatic = scanner.qr_stand == '0' or scanner.qr_stand_wiring == '0'

    stage3.test_front_panel_button(automatic)
    result["front_panel_button_tested"] = True

    if generation >= 3:
        def manual_check_color(color):
            stage3.beep_notify()

            input_result = "n"

            while input_result := input(green(f'Is front LED {color}? [y/n]')) not in ["y", "n"]:
                pass

            if input_result == "n":
                fatal_error(f"Front LED not {color}!")

        evse.set_indicator_led(255, 60000, 0, 255, 255)
        time.sleep(0.5)
        if automatic and not stage3.is_front_panel_led_red():
            fatal_error("Front LED not red!")
        elif not automatic:
            manual_check_color('red')

        evse.set_indicator_led(255, 60000, 120, 255, 255)
        time.sleep(0.5)
        if automatic and not stage3.is_front_panel_led_green():
            fatal_error("Front LED not green!")
        elif not automatic:
            manual_check_color('green')

        evse.set_indicator_led(255, 60000, 240, 255, 255)
        time.sleep(0.5)
        if automatic and not stage3.is_front_panel_led_blue():
            fatal_error("Front LED not blue!")
        elif not automatic:
            manual_check_color('blue')

        evse.set_indicator_led(255, 60000, 0, 0, 255)
        time.sleep(0.5)
        if automatic and not stage3.is_front_panel_led_white():
            fatal_error("Front LED not white!")
        elif not automatic:
            manual_check_color('white')

        evse.set_indicator_led(-1, 1000, 0, 0, 0)

        result["front_panel_led_tested"] = True

    if is_smart or is_pro:
        if scanner.qr_stand != '0' and scanner.qr_stand_wiring != '0':
            def download_seen_tags():
                with urllib.request.urlopen('http://{}/nfc/seen_tags'.format(host), timeout=3) as f:
                    nfc_str = f.read()

                local_seen_tags = []

                for tag_info in json.loads(nfc_str):
                    if len(tag_info['tag_id']) == 0:
                        continue

                    local_seen_tags.append(SimpleGetTagID(tag_info['tag_type'], tuple([int(x, base=16) for x in tag_info['tag_id'].split(':')]), tag_info['last_seen']))

                return local_seen_tags

            collect_nfc_tag_ids(stage3, download_seen_tags, True, expected_count=1)
        else:
            with urllib.request.urlopen('http://{}/nfc/seen_tags'.format(host), timeout=3) as f:
                nfc_str = f.read()

            nfc_data = json.loads(nfc_str)
            ref_tag_id = "04:BA:38:42:EF:6C:80"

            if nfc_data[0]['tag_type'] != 2 or \
               nfc_data[0]['tag_id'] != ref_tag_id or \
               nfc_data[0]['last_seen'] > 1000:
                fatal_error(f"Did not find reference NFC tag {ref_tag_id}: {json.dumps(nfc_data, indent=4)}")

    d = {"E": "Eichrecht", "P": "Pro", "S": "Smart", "B": "Basic"}

    if is_basic and scanner.qr_variant != "B":
        fatal_error("Scanned QR code implies variant {}, but detected was Basic (i.e. a Master Brick was found)".format(d[scanner.qr_variant]))

    if is_smart and scanner.qr_variant != "S":
        fatal_error("Scanned QR code implies variant {}, but detected was Smart: An ESP32 Brick was found, but no energy meter. Is the meter not connected or the display not lighting up? Is the QR code correct?".format(d[scanner.qr_variant]))

    if is_pro and scanner.qr_variant != "P":
        fatal_error("Scanned QR code implies variant {}, but detected was Pro: An ESP32 Brick and an energy meter was found. Is the QR code correct?".format(d[scanner.qr_variant]))

    result["evse_version"] = evse_version
    print("EVSE version is {}".format(evse_version))

    result["evse_uid"] = evse_enum.uid
    print("EVSE UID is {}".format(evse_enum.uid))

    if is_basic:
        result["master_uid"] = master.uid
        print("Master UID is {}".format(master.uid))

    expected_power = scanner.qr_power
    if expected_power == "CC":
        if scanner.qr_custom_type2_power != None:
            expected_power = scanner.qr_custom_type2_power
        else:
            # test charger without type-2 cable as 11kW
            expected_power = "11"

    if expected_power == "11" and jumper_config != 3:
        fatal_error("Wrong jumper config detected: {} but expected {} as the configured power is {} kW.".format(jumper_config, 3, expected_power))

    if expected_power == "22" and jumper_config != 6:
        fatal_error("Wrong jumper config detected: {} but expected {} as the configured power is {} kW.".format(jumper_config, 6, expected_power))

    result["jumper_config_checked"] = True
    if has_lock_switch:
        fatal_error("Charger has lock switch. Is the diode missing?")

    result["diode_checked"] = True

    if '--no-pp-resistor-check' in sys.argv:
        print('Skipping PP resistor check')
        result["resistor_checked"] = False
    else:
        outgoing = evse.get_charging_slot(1).max_current
        if expected_power == "11" and outgoing != 20000:
            fatal_error("Wrong type-2 cable config detected: Allowed current is {} but expected 20 A, as this is a 11 kW box.".format(outgoing / 1000))
        if expected_power == "22" and outgoing != 32000:
            fatal_error("Wrong type-2 cable config detected: Allowed current is {} but expected 32 A, as this is a 22 kW box.".format(outgoing / 1000))

        result["resistor_checked"] = True

    if is_pro:
        meter_str = urllib.request.urlopen('http://{}/meter/live'.format(host), timeout=3).read()
        meter_data = json.loads(meter_str)
        sps = meter_data["samples_per_second"]
        samples = meter_data["samples"]
        # if not 0.2 < sps < 2.5:
        #     fatal_error("Expected between 0.2 and 2.5 energy meter samples per second, but got {}".format(sps))
        if len(samples) < 2:
            fatal_error("Expected at least 2 samples but got {}".format(len(samples)))

        for i in range(3):
            error_count = evse.get_energy_meter_errors()
            if any(x != 0 for x in error_count):
                # Allow exactly one timeout in the third attempt. This can happen for some reason, but one timeout is "still fine™".
                if i == 2 and (any(x != 0 for x in error_count[1:]) or error_count[0] > 1):
                    fatal_error("Energy meter error count is {}, expected only zeros or at most one timeout (first member)! ".format(error_count) + blink("Complain to Erik!"))
                else:
                    print(".")
            else:
                break
            time.sleep(3)

        result["energy_meter_reachable"] = True

        meter_str = urllib.request.urlopen('http://{}/meter/values'.format(host), timeout=3).read()
        meter_data = json.loads(meter_str)
        if meter_data["energy_abs"] >= 1:
            stage3.beep_notify()
            while my_input(f'Energy meter reports {meter_data["energy_abs"]:.3f} kWh. Only < 1 kWh is allowed. Check if this is okay and press y + return to continue') != "y":
                pass

def exists_evse_test_report(evse_uid):
    global generation
    evse_version = {2: 2, 3: 3, 4: 4}[generation]
    with open(os.path.join("..", "..", "test-reports", f"evse_v{evse_version}", "full_test_log.csv"), newline='') as csvfile:
        reader = csv.reader(csvfile, delimiter=',')
        for row in reader:
            if row[0] == evse_uid:
                return True
    return False

def retry_wrapper(fn, s):
    for i in range(3):
        try:
            return fn()
        except Exception as e:
            print("Failed to {}. ".format(s), end='')
            if i == 2:
                orig_print("(3/3) Giving up.")
                raise e
            orig_print("({}/3). Retrying in 3 seconds.".format(i + 1))
            time.sleep(3)

def is_front_panel_button_pressed():
    global evse
    global generation
    assert generation in (2, 3, 4)
    return retry_wrapper(lambda: evse.get_low_level_state().gpio[{2: 6, 3: 5, 4: 5}[generation]], "check if front panel button is pressed")

def get_iec_state():
    global evse
    return retry_wrapper(lambda: chr(ord('A') + evse.get_state().iec61851_state), "get IEC state")

def reset_dc_fault():
    global evse
    return retry_wrapper(lambda: evse.reset_dc_fault_current_state(0xDC42FA23), "reset DC fault current state")

def get_evse_error():
    global evse
    return retry_wrapper(lambda: evse.get_state().error_state, "get EVSE error state")

def get_dc_fault_current_bits():
    global evse
    return retry_wrapper(lambda: evse.get_state().dc_fault_current_state, "get EVSE DC fault current bits")

def get_contactor_state():
    global evse
    return retry_wrapper(lambda: evse.get_state().contactor_state, "get EVSE contactor error")

def switch_phases(phases):
    global evse
    return retry_wrapper(lambda: evse.set_phase_control(phases), "set phases")

def get_cp_pwm():
    global evse
    return retry_wrapper(lambda: evse.get_low_level_state().cp_pwm_duty_cycle, "get cp pwm")

def get_evse_uptime():
    global evse
    return retry_wrapper(lambda: evse.get_low_level_state().uptime, "get EVSE uptime")

def get_meter_voltages():
    global evse
    meter_values = retry_wrapper(lambda: evse.get_all_energy_meter_values(), "get EVSE energy meter values")
    # The EVSE firmware will always return the LX-N voltages as the first three values if they are available
    # All meters that we support currently (and probably will in the future) support measuring phase voltages
    # The old (non-dynamic) variant of this function also returns the voltages first
    # -> This will work
    if len(meter_values) >= 3:
        return meter_values[:3]
    return None

def set_evse_test_mode(password=0xdeadbeef, name=''):
    global evse
    for i in range(3):
        retry_wrapper(lambda: evse.set_test_mode(True, password), f"enable EVSE {name}test mode")
        if retry_wrapper(lambda: evse.get_test_mode(), "read back EVSE test mode"):
            break

def reset_evse():
    global evse
    retry_wrapper(lambda: evse.reset(), "reset EVSE")
    time.sleep(2)
    set_evse_test_mode()

class Scanner:
    def __init__(self):
        if os.getenv('DISPLAY') == None:
            print('DISPLAY not set, skipping "numlockx on" call')
        else:
            try:
                subprocess.check_call(['numlockx', 'on'])
            except Exception as e:
                fatal_error('Could not turn numlock on. Is numlockx installed?', other_exception=e)

        self.qr_charger_code = None
        self.qr_gen = None
        self.qr_variant = None
        self.qr_power = None
        self.qr_extras = None

        self.qr_extras_code = None
        self.qr_stand = '0'
        self.qr_stand_wiring = '0'
        self.qr_stand_lock = False
        self.qr_supply_cable = 0.0
        self.qr_cee = False
        self.qr_custom_engraving = False
        self.qr_custom_type2_cable = False
        self.qr_custom_type2_power = None

        self.qr_esp_code = None
        self.qr_hardware_type = None

        while self.qr_charger_code == None or self.qr_extras_code == None or self.qr_esp_code == None:
            missing_codes = []

            if self.qr_charger_code == None:
                missing_codes.append('charger')

            if self.qr_extras_code == None:
                if self.qr_extras == True:
                    missing_codes.append('extras')
                else:
                    missing_codes.append('extras (if available)')

            if self.qr_esp_code == None:
                missing_codes.append('ESP Brick')

            if len(missing_codes) == 3:
                missing_codes_str = f'{missing_codes[0]}, {missing_codes[1]} or {missing_codes[2]}'
            elif len(missing_codes) == 2:
                missing_codes_str = f'{missing_codes[0]} or {missing_codes[1]}'
            else:
                missing_codes_str = missing_codes[0]

            tfutil.drop_stdin_buffer()
            orig_print(green(f"Scan the {missing_codes_str} QR code: "), end="")
            code = getpass.getpass('')

            log_writer.write_log('\n')

            if code.startswith('T:'):
                if not self.read_charger_code(code):
                    print(yellow('Malformed charger QR code, try again'))
                else:
                    if self.qr_charger_code != None:
                        if self.qr_charger_code == code:
                            print(yellow('The same charger QR code was already scanned'))
                        else:
                            fatal_error('Another charger QR code was scanned before')
                    else:
                        if self.qr_hardware_type != None and f'warp{self.qr_gen}' != self.qr_hardware_type:
                            fatal_error('Generation mismatch with ESP Brick QR code')

                        self.qr_charger_code = code

                        print(f"Charger QR code scanned: {self.qr_charger_code}")
                        print("    WARP{} Charger {}".format(self.qr_gen, {"B": "Basic", "S": "Smart", "P": "Pro", "E": "Eichrecht"}[self.qr_variant]))

                        if self.qr_power == 'CC' and self.qr_cable_len == 'CC':
                            print("    Type-2 Cable: Custom")
                        else:
                            print("    Type-2 Power: {} kW".format(self.qr_power))

                            if self.qr_cable_len == 'CC':
                                print("    Type-2 Length: Custom")
                            else:
                                print("    Type-2 Length: {:1.1f} m".format(int(self.qr_cable_len) / 10.0))

                        print("    Material: {}".format(self.qr_material))
                        print("    Custom Engraving: {}".format(self.qr_custom_engraving))
                        print("    HW Version: {}".format(self.qr_hw_version))
                        print("    Serial: {}".format(self.qr_serial))
                        print("    Build Month: {}".format(self.qr_built))
                        print("    Extras: {}".format(self.qr_extras))
                        print("    Shipping: {}".format(self.qr_shipping))
                        print("    Order ID: {}".format(self.qr_order_id))

                        if not self.qr_extras:
                            if self.qr_extras_code != None:
                                fatal_error('An extras QR code was scanned while the charger QR code does not indicate one')

                            self.qr_extras_code = ''

                        if self.qr_variant == 'B':
                            if self.qr_esp_code != None:
                                fatal_error('An ESP Brick QR code was scanned while the charger QR code does not indicate one')

                            self.qr_esp_code = ''
            elif code.startswith('S:'):
                success, error_message = self.read_extras_code(code)

                if not success:
                    print(yellow(error_message))
                else:
                    if self.qr_extras == False:
                        fatal_error('An extras QR code was scanned while the charger QR code does not indicate one')

                    if self.qr_extras_code != None:
                        if self.qr_extras_code == code:
                            print(yellow('The same extras QR code was already scanned'))
                        else:
                            fatal_error('Another extras QR code was scanned before')
                    else:
                        self.qr_extras_code = code

                        print(f"Extras QR code scanned: {self.qr_extras_code}")
                        print("    Stand: {}".format(self.qr_stand))
                        print("    Stand Wiring: {}".format(self.qr_stand_wiring))
                        print("    Stand Lock: {}".format(self.qr_stand_lock))
                        print("    Supply Cable: {} m".format(self.qr_supply_cable))
                        print("    CEE: {}".format(self.qr_cee))
                        print("    Custom Engraving: {}".format(self.qr_custom_engraving))
                        print("    Custom Type-2 Cable: {}".format(self.custom_type2_cable))
            elif code.startswith('WIFI:'):
                if not self.read_esp_code(code):
                    print(yellow('Malformed ESP Brick QR code, try again'))
                else:
                    if self.qr_variant == 'B':
                        fatal_error('An ESP Brick QR code was scanned while the charger QR code does not indicate one')

                    if self.qr_esp_code != None:
                        if self.qr_esp_code == code:
                            print(yellow('The same ESP Brick QR code was already scanned'))
                        else:
                            fatal_error('Another ESP Brick QR code was scanned before')
                    else:
                        if self.qr_gen != None and self.qr_hardware_type != f'warp{self.qr_gen}':
                            fatal_error('Generation mismatch between charger QR code and ESP Brick QR code')

                        self.qr_esp_code = code

                        print("ESP Brick QR code scanned: [hidden]")
                        print("    Hardware type: {}".format(self.qr_hardware_type))
                        print("    UID: {}".format(self.qr_esp_uid))
            elif len(code) == 0:
                print(yellow('Empty QR code, try again'))
            else:
                print(yellow('Malformed QR code, try again'))

        if self.qr_custom_engraving == True:
            answer = None

            while answer not in ['y', 'n']:
                tfutil.drop_stdin_buffer()
                answer = input(green('Does front panel have custom engraving? [y/n] '))

            if answer == 'n':
                fatal_error('Front panel does not have custom engraving')

    def read_charger_code(self, code):
        # T:WARP2-CP-22KW-50;V:2.1;S:5000000001;B:2021-09;A:1;;;
        pattern_4 = r'^T:(WARP(4)-C(S|P|E)-(SS|PC)-((?:11|22)?(?:50|75)?|CC)-(W|C));V:(\d+\.\d+);S:(5\d{9});B:(\d{4}-\d{2})(?:;A:(0|1))?(?:;Z:(0|1))?(?:;O:(SO/(:?B\d{7}|\d{5})|))?;;;*$'
        pattern_3_2 = r'^T:(WARP(2|3)-C(B|S|P)-(11|22)KW-(50|75|CC)(?:-(PC))?);V:(\d+\.\d+);S:(5\d{9});B:(\d{4}-\d{2})(?:;A:(0|1))?(?:;Z:(0|1))?(?:;O:(SO/(:?B\d{7}|\d{5})|))?;;;*$'

        m_4 = re.match(pattern_4, code)

        if m_4 == None:
            m_3_2 = re.match(pattern_3_2, code)

            if m_3_2 == None:
                return False

        if m_4 != None:
            self.qr_sku = m_4.group(1)
            self.qr_gen = m_4.group(2)
            self.qr_variant = m_4.group(3)

            if m_4.group(5).startswith('11'):
                self.qr_power = '11'
            elif m_4.group(5).startswith('22'):
                self.qr_power = '22'
            elif m_4.group(5) == 'CC':
                self.qr_power = 'CC'

            if m_4.group(5).endswith('50'):
                self.qr_cable_len = '50'
            elif m_4.group(5).endswith('75'):
                self.qr_cable_len = '75'
            elif m_4.group(5) == 'CC':
                self.qr_cable_len = 'CC'

            self.qr_material = m_4.group(4)
            self.qr_custom_engraving = m_4.group(6) == 'C'
            self.qr_hw_version = m_4.group(7)
            self.qr_serial = m_4.group(8)
            self.qr_built = m_4.group(9)
            self.qr_extras = bool(int(m_4.group(10) if m_4.group(10) != None else '0'))
            self.qr_shipping = bool(int(m_4.group(11) if m_4.group(11) != None else '0'))
            self.qr_order_id = m_4.group(12)
        else:
            self.qr_sku = m_3_2.group(1)
            self.qr_gen = m_3_2.group(2)
            self.qr_variant = m_3_2.group(3)
            self.qr_power = m_3_2.group(4)
            self.qr_cable_len = m_3_2.group(5)
            self.qr_material = m_3_2.group(6) if m_3_2.group(6) != None else 'SS'
            self.qr_custom_engraving = '?'
            self.qr_hw_version = m_3_2.group(7)
            self.qr_serial = m_3_2.group(8)
            self.qr_built = m_3_2.group(9)
            self.qr_extras = bool(int(m_3_2.group(10) if m_3_2.group(10) != None else '0'))
            self.qr_shipping = bool(int(m_3_2.group(11) if m_3_2.group(11) != None else '0'))
            self.qr_order_id = m_3_2.group(12)

        return True

    def read_extras_code(self, code):
        # S:1;W:1;E:2.5;C:1;CFP:1;CT2:MH100;;;
        pattern = r'^(?:S:(0|1|2|1-PC|2-PC);)?(?:W:(0|1|2);)?(?:L:(0|1);)?E:(\d+\.\d+(?:_[64])?);C:(0|1);(?:(?:CFP|CE):(0|1);)?(?:CT2:(0|1|M(?:H|F)?(?:9|10|11|12|13|14|15)0|T(?:H|F)?(?:3|4|5|6|7|8|9|10|11|12|13|14|15)0|C(?:H|F)?\d+);)?;;*$'

        m = re.match(pattern, code)

        if m == None:
            return False, 'Malformed extras QR code, try again'

        supply_cable_parts = m.group(4).split('_')

        self.qr_stand = m.group(1) if m.group(1) != None else '0'
        self.qr_stand_wiring = m.group(2) if m.group(2) != None else '0'
        self.qr_stand_lock = bool(int(m.group(3) if m.group(3) != None else '0'))
        self.qr_supply_cable = float(supply_cable_parts[0])
        self.qr_cee = bool(int(m.group(5)))
        self.qr_custom_engraving = bool(int(m.group(6) if m.group(6) != None else '0'))

        if m.group(7) == None or m.group(7) == '0':
            self.custom_type2_cable = 'no'
        elif m.group(7) == '1':
            if self.qr_power == None:
                return False, 'Scan the charger QR code before the extras QR code'

            if self.qr_power == 'CC':
                fatal_error('Custom Type-2 power unknown')

            self.qr_custom_type2_power = self.qr_power

            self.custom_type2_cable = 'yes'
        else:
            parts = m.group(7).replace('M', 'Metron ').replace('T', 'Tesla ').replace('C', 'Custom ').replace('H', '11kW ').replace('F', '22kW ').split(' ')
            parts[-1] = str(round(int(parts[-1]) / 10, 1))
            self.custom_type2_cable = ' '.join(parts) + ' m'

            if 'H' in m.group(7):
                self.qr_custom_type2_power = '11'
            elif 'F' in m.group(7):
                self.qr_custom_type2_power = '22'
            else:
                fatal_error('Custom Type-2 power unknown')

        return True, None

    def read_esp_code(self, code):
        # WIFI:S:warp2-abcd;T:WPA;P:aaaa-6666-aaaa-6666;;
        pattern = rf"^WIFI:S:(warp\d)-([{BASE58}]{{3,6}}|[{ZBASE32}{{3,7}}]);T:WPA;P:([{BASE58}]{{4}}-[{BASE58}]{{4}}-[{BASE58}]{{4}}-[{BASE58}]{{4}});;$"

        m = re.match(pattern, code)

        if m == None:
            return False

        self.qr_hardware_type = m.group(1)
        self.qr_esp_uid = m.group(2)
        self.qr_passphrase = m.group(3)

        return True

def set_iso15118_enabled(enable: bool):
    req = urllib.request.Request("http://{}/iso15118/config".format(host), data=json.dumps({
        "autocharge": False,
        "read_soc": enable,
        "charge_via_iso15118": False,
        "min_charge_current": None,
        "fast_timeout": None
        }).encode('utf-8'))
    try:
        with urllib.request.urlopen(req, timeout=6) as f:
            f.read()
    except urllib.error.HTTPError as e:
        fatal_error("Failed to enable ISO 15118: {} {}".format(e, e.read()), other_exception=e)
    except Exception as e:
        fatal_error("Failed to enable ISO 15118: {}".format(e), other_exception=e)

def get_iso15118_ev_mac():
    try:
        with urllib.request.urlopen("http://{}/iso15118/state_slac/pev_mac".format(host), timeout=5) as f:
            return ":".join(["{:02x}".format(x) for x in json.loads(f.read())])
    except urllib.error.HTTPError as e:
        fatal_error("Failed to get ISO 15118 EV MAC address: {} {}".format(e, e.read()), other_exception=e)
    except Exception as e:
        fatal_error("Failed to get ISO 15118 EV MAC address: {}".format(e), other_exception=e)

def get_iso15118_attenuation_profile():
    try:
        with urllib.request.urlopen("http://{}/iso15118/state_slac/attenuation_profile".format(host), timeout=5) as f:
            return json.loads(f.read())
    except urllib.error.HTTPError as e:
        fatal_error("Failed to get ISO 15118 attenuation profile: {} {}".format(e, e.read()), other_exception=e)
    except Exception as e:
        fatal_error("Failed to get ISO 15118 attenuation profile: {}".format(e), other_exception=e)

# Values of ModemUpdateState (src/modules/iso15118/Modem Update State.uint8.enum)
MODEM_UPDATE_STATE_UP_TO_DATE = 2
MODEM_UPDATE_STATE_FAILED = 6

def update_iso15118_modem_firmware():
    set_iso15118_enabled(True)

    # Always rewrite firmware and PIB once, also if the modem is already up to date: The PIB contains our calibration.
    # The automatic check after boot might still be running, retry until the forced update is accepted.
    req = urllib.request.Request("http://{}/iso15118/modem_firmware_update".format(host),
                                 data=json.dumps({"force": True}).encode('utf-8'))
    start = time.time()
    while True:
        try:
            with urllib.request.urlopen(req, timeout=6) as f:
                f.read()
            break
        except urllib.error.HTTPError as e:
            message = e.read().decode('utf-8')

            if "already in progress" not in message or time.time() - start > 120:
                fatal_error("Failed to start PLC modem firmware update: {} {}".format(e, message), other_exception=e)
        except Exception as e:
            fatal_error("Failed to start PLC modem firmware update: {}".format(e), other_exception=e)

        time.sleep(1)

    modem_firmware = None
    start = time.time()
    while time.time() - start < 180:
        time.sleep(1)
        try:
            with urllib.request.urlopen("http://{}/iso15118/modem_firmware".format(host), timeout=5) as f:
                modem_firmware = json.loads(f.read())
        except Exception:
            continue

        if not modem_firmware["available"]:
            fatal_error("Firmware was built without PLC modem firmware")

        if modem_firmware["state"] == MODEM_UPDATE_STATE_FAILED:
            fatal_error("PLC modem firmware update failed: {}".format(modem_firmware["error"]))

        if modem_firmware["state"] == MODEM_UPDATE_STATE_UP_TO_DATE:
            break
    else:
        fatal_error("PLC modem firmware update timed out: {}".format(modem_firmware))

    # Progress is only 100 after firmware and PIB were written and verified.
    if modem_firmware["progress"] != 100:
        fatal_error("PLC modem firmware was not written: {}".format(modem_firmware))

    if not modem_firmware["modem_version"].endswith("-" + modem_firmware["embedded_version"]):
        fatal_error("PLC modem reports firmware {}, expected {}".format(modem_firmware["modem_version"], modem_firmware["embedded_version"]))

    set_iso15118_enabled(False)

def get_gpio_state():
    global evse
    return retry_wrapper(lambda: evse.get_low_level_state().gpio, "get GPIO state")

def led_wrap():
    global commit_message
    global files_to_commit

    dprint("pre scanner")

    scanner = Scanner()

    dprint("post scanner")

    if scanner.qr_variant != "B":
        product = scanner.qr_hardware_type
        ssid = f'{product}-{scanner.qr_esp_uid}'
        commit_message = f'Add stage 2 test report for {product.upper()} Charger with UID {scanner.qr_esp_uid}'
    else:
        product = f'warp{scanner.qr_gen}'
        ssid = f'{product}-basic'
        commit_message = f'Add stage 2 test report for {product.upper()} Charger Basic'

    result = {}
    result["start"] = now()

    report_path_prefix = os.path.join(TEST_REPORTS_DIRECTORY, product, "{}_{}_report_stage_2".format(ssid, result["start"].replace(":", "-")))
    report_path_log = report_path_prefix + ".log"

    log_writer.set_filename(report_path_log)

    files_to_commit.append(report_path_log)

    try:
        stage3 = Stage3(int(scanner.qr_gen),
                        is_front_panel_button_pressed_function=is_front_panel_button_pressed,
                        get_evse_error_function=get_evse_error,
                        get_dc_fault_current_bits_function=get_dc_fault_current_bits,
                        get_iec_state_function=get_iec_state,
                        reset_dc_fault_function=reset_dc_fault,
                        switch_phases_function=switch_phases,
                        get_contactor_state_function=get_contactor_state,
                        get_evse_uptime_function=get_evse_uptime,
                        reset_evse_function=reset_evse,
                        get_cp_pwm_function=get_cp_pwm,
                        get_meter_voltages_function=get_meter_voltages,
                        set_iso15118_enabled_function=set_iso15118_enabled,
                        get_iso15118_ev_mac_function=get_iso15118_ev_mac,
                        get_iso15118_attenuation_profile_function=get_iso15118_attenuation_profile,
                        get_gpio_state_function=get_gpio_state)

        stage3.setup()
        stage3.set_led_strip_color((0, 0, 255))
    except BaseException as e:
        e_str = str(e)

        if len(e_str) == 0:
            e_str = type(e).__name__

        print(red(f'Setup failed: {e_str}'))
        orig_print(red(traceback.format_exc().rstrip()))

        commit_message += ' (setup failure)'

        raise TestAborted() from e

    try:
        main(stage3, scanner, result)

        report_path_json = report_path_prefix + ".json"

        with mkdir_open(report_path_json, "w") as f:
            json.dump(result, f, indent=4)

        files_to_commit.append(report_path_json)

        print(green('Test successful. Aftermath pending...'))
    except BaseException as e:
        e_str = str(e)

        if len(e_str) == 0:
            e_str = type(e).__name__

        print(red(f'Test failed: {e_str}'))

        result['failure_exception'] = e_str
        result['failure_traceback'] = traceback.format_exc()

        if power_off_on_error:
            stage3.power_off()

        stage3.set_led_strip_color((255, 0, 0))
        stage3.beep_failure()

        report_path_json = report_path_prefix + "_failure.json"

        try:
            with mkdir_open(report_path_json, "w") as f:
                json.dump(result, f, indent=4)
        except Exception as e2:
            print(red(f'Failed to write failure report: {e2}'))

        commit_message += ' (test failure)'
        files_to_commit.append(report_path_json)

        raise TestAborted() from e

    try:
        report_path_pdf = report_path_prefix + ".pdf"

        if os.system(f"./report_to_pdf.py {report_path_json} {report_path_pdf} > /dev/null") != 0:
            fatal_error(f"Could not generate PDF report file from {report_path_json}")

        files_to_commit.append(report_path_pdf)

        print(f"Printing report {report_path_pdf}")

        if os.system(f'pdftops {report_path_pdf} - | lpr') != 0:
            fatal_error("Could not print report")

        drilling_template_path = os.path.join(WARP_CHARGER_DIRECTORY, 'documents', f'WARP{scanner.qr_hw_version.replace(".0", "").replace(".", "_")}_Bohrschablone.pdf')

        print(f"Printing drilling template {drilling_template_path}")

        if os.system(f'pdftops {drilling_template_path} - | lpr -o scaling=100') != 0:
            fatal_error("Could not print drilling template")

        if not scanner.qr_shipping:
            print(cyan('No shipping'))
        else:
            print(cyan(f'Shipping order {scanner.qr_order_id}'))

            shipping_success = False

            try:
                output = subprocess.check_output(f'./ship_order.py --output-prefix={report_path_prefix} {scanner.qr_order_id}', stderr=subprocess.STDOUT, shell=True).decode('utf-8').rstrip()
                shipping_success = True
            except subprocess.CalledProcessError as e:
                if e.output == b'Error: NOT INCLUDED\n':
                    output = yellow('Shipping skipped due to potentially malformed shipping address')
                else:
                    output = yellow(f'Shipping skipped due to error: {e.output}')
            except Exception as e:
                output = yellow(f'Shipping skipped due to error: {e}')

            orig_print(output)

            if shipping_success:
                packing_slip_path = f"{report_path_prefix}_packing_slip.pdf"
                shipping_label_path = f"{report_path_prefix}_shipping_label.pdf"

                files_to_commit.append(packing_slip_path)
                files_to_commit.append(shipping_label_path)

                print(f"Printing packing slip {packing_slip_path}")

                folding_marks_path = os.path.abspath(os.path.join(os.path.dirname(os.path.realpath(__file__)), 'folding_marks.pdf'))
                folding_marks = PdfReader(folding_marks_path).pages[0]

                pdf_writer = PdfWriter(clone_from=packing_slip_path)

                for page in pdf_writer.pages:
                    page.merge_page(folding_marks, over=False)

                pdf_writer.write(packing_slip_path)

                if os.system(f'pdftops {packing_slip_path} - | lpr') != 0:
                    fatal_error("Could not print packing slip")

                print(f"Printing shipping slip {shipping_label_path}")

                if os.system(f'pdftops {shipping_label_path} - | lpr -P Wallbox-DHL') != 0:
                    fatal_error("Could not print shipping label")

        print(green('Done!'))
    except BaseException as e:
        e_str = str(e)

        if len(e_str) == 0:
            e_str = type(e).__name__

        print(red(f'Aftermath failed: {e_str}'))
        orig_print(red(traceback.format_exc().rstrip()))

        stage3.set_led_strip_color((255, 0, 0))
        stage3.beep_failure()

        commit_message += ' (aftermath failure)'

        raise TestAborted() from e

    stage3.power_off()
    stage3.set_led_strip_color((0, 255, 0))
    stage3.beep_success()

    dprint("exit led_wrap")

blink_start = None
blink_count = 0

def start_blink(count):
    global blink_start, blink_count
    assert count in [3, 2, 1, 0], count
    blink_start = time.monotonic()
    blink_count = count

def blink_tick(stage3):
    diff = (time.monotonic() - blink_start)
    diff -= int(diff)
    color = (255, 127, 0) if diff <= 0.5 else (0, 0, 0)
    if blink_count >= 3:
        stage3.set_led_strip_color(color)
    elif blink_count == 2:
        stage3.set_led_strip_color((0, 0, 255), color)
    elif blink_count == 1:
        stage3.set_led_strip_color((0, 0, 255), (0, 0, 255), color)
    else:
        stage3.set_led_strip_color((0, 0, 255))

def stop_blink(stage3):
    global blink_start, blink_count
    blink_start = None
    blink_count = 0
    stage3.set_led_strip_color((0, 0, 255))

class ContentTypeRemover(urllib.request.BaseHandler):
    def http_request(self, req):
        if req.has_header('Content-type'):
            req.remove_header('Content-type')
        return req
    https_request = http_request

def factory_reset(ssid):
    host = ssid + ".local"
    print("Triggering factory reset")
    print("Connecting via ethernet to {}".format(host), end="")
    for i in range(45):
        start = time.monotonic()
        try:
            req = urllib.request.Request(f"http://{host}/factory_reset",
                                         data=json.dumps({"do_i_know_what_i_am_doing": True}).encode("utf-8"),
                                         method='PUT',
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=1) as f:
                f.read()
                break
        except Exception as e:
            pass
        t = max(0, 1 - (time.monotonic() - start))
        time.sleep(t)
        orig_print(".", end="")
    else:
        fatal_error("Failed to connect via ethernet!")
    orig_print(" Connected.")
    print("Factory reset triggered.. Waiting 10 seconds")
    time.sleep(10)

def connect_to_ethernet(ssid, url):
    host = ssid + ".local"
    print("Connecting via ethernet to {} [{}]".format(host, url), end="")
    for i in range(45):
        start = time.monotonic()
        try:
            with urllib.request.urlopen(f"http://{host}/{url}", timeout=1) as f:
                result = f.read()
                break
        except:
            pass
        t = max(0, 1 - (time.monotonic() - start))
        time.sleep(t)
        orig_print(".", end="")
    else:
        fatal_error("Failed to connect via ethernet!")
    orig_print(" Connected.")
    return result

TagInfo = namedtuple('TagInfo', 'tag_type tag_id')

def collect_nfc_tag_ids(stage3, getter, beep_notify, expected_count=3):
    print(green("Waiting for NFC tags"), end="")
    seen_tags = {}
    last_len = 0
    start_blink(expected_count)
    while len(seen_tags) < expected_count:
        seen_tags = {}
        for x in getter():  # filter duplicate tags created by the async sampling of the NFC Bricklet API
            if not any(y != 0 for y in x.tag_id):
                continue
            if x.tag_id not in seen_tags:
                seen_tags[x.tag_id] = x
        if len(seen_tags) != last_len:
            if beep_notify:
                stage3.beep_notify()
            start_blink(max(expected_count - len(seen_tags), 0))
            last_len = len(seen_tags)
            print("\r" + green("Waiting for NFC tags. {} seen".format(len(seen_tags))), end="")
        blink_tick(stage3)
        time.sleep(0.1)
    stop_blink(stage3)
    print(f"\r{expected_count} NFC tag{'s' if expected_count != 1 else ''} seen." + " " * 20)
    return [TagInfo(x.tag_type, ":".join("{:02X}".format(i) for i in x.tag_id)) for x in seen_tags.values()]

def pull_git(name):
    github_reachable = True
    try:
        with urllib.request.urlopen(f'https://github.com/Tinkerforge/{name}', timeout=5.0) as req:
            req.read()
    except:
        print(f"github.com not reachable: Will not pull {name} git.")
        github_reachable = False

    dprint("post github reachable")

    if github_reachable:
        with tfutil.ChangedDirectory(os.path.join("..", "..", name)):
            run(["git", "pull"])

    dprint("post git pull")

def latest_firmware_path(generation):
    for arg in sys.argv:
        if arg.startswith('--latest-firmware='):
            return arg.removeprefix('--latest-firmware=')

    pull_git('warp-charger')
    directory = os.path.join(WARP_CHARGER_DIRECTORY, 'firmwares')
    suffix = '_ota' if generation >= 4 else '_merged'
    return os.path.realpath(os.path.join(directory, f'warp{generation}_firmware_latest{suffix}.bin'))


def flash_firmware(firmware_path, ssid, do_factory_reset=True, *, fw=None):
    host = ssid + '.local'

    if fw is None:
        fw = Path(firmware_path).read_bytes()

    opener = urllib.request.build_opener(ContentTypeRemover())
    for i in range(5):
        try:
            req = urllib.request.Request("http://{}/flash_firmware".format(host), fw)
            print(opener.open(req).read().decode())
            break
        except urllib.error.HTTPError as e:
            print("HTTP error", e)
            if e.code == 423:
                fatal_error("Charger blocked firmware update. Is the EVSE working correctly?", other_exception=e)
            else:
                fatal_error(e.read().decode("utf-8"), other_exception=e)
        except urllib.error.URLError as e:
            print("URL error", e)
            if i != 4:
                print("Failed to flash firmware. Retrying...")
                time.sleep(3)
            else:
                if isinstance(e.reason, ConnectionResetError):
                    fatal_error("Charger blocked firmware update. Is the EVSE working correctly?", other_exception=e)
                fatal_error("Can't flash firmware!", other_exception=e)

    time.sleep(3)
    connect_to_ethernet(ssid, "firmware_update/validate")
    if do_factory_reset:
        factory_reset(ssid)


def detect_meter(stage3, expected_variant):
    meter_type, c = stage3.detect_meter()

    if meter_type == 'meter' and expected_variant == 'P':
        print(f"Meter detected ({c=})")
        return

    if meter_type == 'no_meter' and expected_variant != 'P':
        print(f"No meter detected ({c=})")
        return

    stage3.beep_notify()

    msg = {
        'meter': f'Detected meter ({c=}), but QR code indicates this is not a Pro!',
        'no_meter': f'Detected no meter ({c=}), but QR code indicates this is a Pro!',
        'unknown': f'Meter detection inconclusive ({c=}).'
    }[meter_type]

    print(msg)

    while (i := my_input(
        f'Press [p] if there is a meter, [s] otherwise.'
    ).lower()) not in ('p', 's'):
        pass

    if i == 'p' and i != expected_variant.lower():
        fatal_error(msg)

    if i == 's' and expected_variant not in ['S', 'B']:
        fatal_error(msg)


def detect_front_plate(stage3, expected_material):
    front_plate_type, c = stage3.detect_front_plate_type()

    if front_plate_type == 'powder' and expected_material == 'PC':
        print(f"Power coated front plate detected ({c=})")
        return

    if front_plate_type == 'stainless' and expected_material != 'PC':
        print(f"stainless steel front plate detected ({c=})")
        return

    stage3.beep_notify()

    msg = {
        'powder': f'Detected power coated front plate ({c=}), but QR code indicates it should be stainless steel!',
        'stainless': f'Detected stainless steel front plate ({c=}), but QR code indicates it should be power coated!',
        'unknown': f'Front plate detection inconclusive ({c=}).'
    }[front_plate_type]

    print(msg)

    while (i := my_input(
        f'Press [p] if the front plate is power-coated, [s] if it is stainless steel.'
    ).lower()) not in ('p', 's'):
        pass

    if i == 'p' and expected_material != 'PC':
        fatal_error(msg)

    if i == 's' and expected_material != 'SS':
        fatal_error(msg)


def main(stage3, scanner, result):
    global host

    dprint("main")

    result["serial"] = scanner.qr_serial
    result["qr_code"] = scanner.qr_charger_code

    if scanner.qr_extras_code != None:
        result["extras_qr_code"] = scanner.qr_extras_code

    global generation
    assert scanner.qr_gen in ("2", "3", "4")
    generation = int(scanner.qr_gen)

    if generation >= 4 and '--no-key-provisioning' in sys.argv:
        fatal_error('Key provisioning is mandatory for WARP4')

    result["electrical_tests"] = {}

    if generation >= 4: # no WARP4 is tested on the stand anymore, but always in the tester, so we can assume a front panel in the tester
        if stage3.is_color_bricklet_crashed():
            fatal_error('Color Bricklet crashed, reconnect the USB cable of the upper tester box')

    if scanner.qr_variant != "B":
        if (scanner.qr_stand != '0' and scanner.qr_stand_wiring != '0') or scanner.qr_supply_cable != 0 or scanner.qr_cee:
            stage3.power_on('CEE')
        elif generation >= 3:
            stage3.power_on('Smart')
        else:
            stage3.power_on({"S": "Smart", "P": "Pro", "E": "Eichrecht"}[scanner.qr_variant])

        dprint("pre nfc tags")

        tag_infos = collect_nfc_tag_ids(stage3, stage3.get_nfc_tag_ids, False)

        dprint("post nfc tags")

        if generation >= 4: # no WARP4 is tested on the stand anymore, but always in the tester, so we can assume a front panel in the tester
            detect_meter(stage3, scanner.qr_variant)

        detect_front_plate(stage3, scanner.qr_material)

        stage3.measure_front_panel_rlow(result["electrical_tests"])

        result["uid"] = scanner.qr_esp_uid
        ssid = scanner.qr_hardware_type + "-" + scanner.qr_esp_uid
        host = ssid + ".local"
        provisioning_firmware_flashed = False
        validate_factory_data = False

        result["factory_data_written"] = False
        result["factory_data_validated"] = False
        release_ota = None

        if generation >= 4:
            provisioning_firmware_names = glob.glob(f"warp{generation}_firmware-PROVISIONING*_ota.bin")

            if len(provisioning_firmware_names) != 1:
                fatal_error(f"Wrong number of WARP{generation} provisioning firmwares found: {len(provisioning_firmware_names)}")

            try:
                firmware_path = latest_firmware_path(generation)
                release_ota = Path(firmware_path).read_bytes()
                latest_version = check_warp4_ota(release_ota, provisioning=False)
                provisioning_ota = Path(provisioning_firmware_names[0]).read_bytes()
                provisioning_version = check_warp4_ota(provisioning_ota, provisioning=True)
                latest_provisioning_version = "{}.{}.{}+{:x}".format(*provisioning_version)
                key_server_config = load_key_server_config()
                if key_server_config['provision_pe_certificate']:
                    raise KeyProvisioningError('Stage 2 must only provision the device certificate')
            except (OSError, KeyProvisioningError) as e:
                fatal_error(f"WARP4 provisioning preflight failed: {e}", other_exception=e)

            factory_data = json.loads(connect_to_ethernet(ssid, "factory_data/read").decode('utf-8'))
            factory_data_write = False

            if not factory_data['locked']:
                print("Factory data is not locked")

                info_version = json.loads(connect_to_ethernet(ssid, "info/version").decode('utf-8'))

                if latest_provisioning_version != info_version['firmware']:
                    print(f'Flashed provisioning firmware {info_version['firmware']} is outdated! Flashing {latest_provisioning_version}...')
                    flash_firmware(provisioning_firmware_names[0], ssid, do_factory_reset=False, fw=provisioning_ota)
                else:
                    print("Flashed provisioning firmware is up-to-date")

                factory_data_write = True
                provisioning_firmware_flashed = True
            else:
                print("Factory data is already locked")

                if factory_data['sku'] != scanner.qr_sku:
                    print(f"Mismatch between already locked factory data SKU {factory_data["sku"]} and scanned SKU {scanner.qr_sku}")
                    factory_data_write = True

                factory_tag_infos = [TagInfo(x['tag_type'], x['tag_id']) for x in factory_data['nfc_tags']]

                if set(factory_tag_infos) != set(tag_infos):
                    print(f"Mismatch between already locked factory data NFC tags {factory_tag_infos} and seen NFC tag {tag_infos}")
                    factory_data_write = True

                if not factory_data_write:
                    print("Already locked factory data is matching")

                    # use factory_tag_infos even if they match as a set with the seen ones,
                    # but the order might be different. preserve the tag to user assignment order
                    tag_infos = factory_tag_infos

                    result["factory_data_validated"] = True
                else:
                    print("Flashing provisioning firmware to fix factory data mismatch")
                    flash_firmware(provisioning_firmware_names[0], ssid, do_factory_reset=False, fw=provisioning_ota)

                    provisioning_firmware_flashed = True
                    validate_factory_data = True

            dprint("post factory data check")

            if factory_data_write:
                print("Writing factory data")
                req = urllib.request.Request(f"http://{host}/factory_data/write",
                                             data=json.dumps({
                                                 "sku": scanner.qr_sku,
                                                 "nfc_tags": [
                                                     {"tag_type": tag_infos[0].tag_type, "tag_id": tag_infos[0].tag_id},
                                                     {"tag_type": tag_infos[1].tag_type, "tag_id": tag_infos[1].tag_id},
                                                     {"tag_type": tag_infos[2].tag_type, "tag_id": tag_infos[2].tag_id},
                                                 ]
                                             }).encode("utf-8"),
                                             method='PUT',
                                             headers={"Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=1) as f:
                        response = f.read()

                    if len(response) > 0:
                        print(response)
                except urllib.error.HTTPError as e:
                    fatal_error(f"Failed to write factory data: {e} {e.read()}", other_exception=e)
                except Exception as e:
                    fatal_error(f"Failed to write factory data: {e}", other_exception=e)

                result["factory_data_written"] = True
                validate_factory_data = True

                dprint("post factory data write")

            security_info = json.loads(connect_to_ethernet(ssid, "esp32/security_info").decode('utf-8'))

            if not security_info['secure_boot'] or \
               not security_info['app_encrypted'] or \
               not security_info['data_encrypted'] or \
               not security_info['lockdown']:
                fatal_error(f"Unexpected ESP32 security info: {security_info}")

            result["security_info_checked"] = True
            result["keys_provisioned"] = False

            try:
                if not provisioning_firmware_flashed and needs_provisioning_firmware(host, key_server_config):
                    print("Flashing provisioning firmware to provision keys")
                    flash_firmware(provisioning_firmware_names[0], ssid, do_factory_reset=False, fw=provisioning_ota)

                    provisioning_firmware_flashed = True

                result["keys"] = provision_keys(host, key_server_config, scanner.qr_esp_uid, scanner.qr_sku, scanner.qr_serial)
            except KeyProvisioningError as e:
                fatal_error(f"Failed to provision keys: {e}", other_exception=e)

            result["keys_provisioned"] = True

            dprint("post key provisioning")

        info_version = json.loads(connect_to_ethernet(ssid, "info/version").decode('utf-8'))

        if '+' in info_version['firmware']:
            version_parts = info_version['firmware'].split('+')
        else:
            version_parts = info_version['firmware'].split('-')

        version = [int(x) for x in version_parts[0].split('.')] + [int(version_parts[1], base=16)]

        dprint("post version fetch")

        if generation >= 4 and not provisioning_firmware_flashed:
            try:
                provisioning_firmware_flashed = not is_warp4_release(host)
            except KeyProvisioningError as e:
                fatal_error(f'WARP4 firmware role check failed: {e}', other_exception=e)

        if not provisioning_firmware_flashed and '--no-firmware-update' in sys.argv:
            print('Skipping firmware update')
        else:
            if generation < 4:
                firmware_path = latest_firmware_path(generation)
                latest_version_parts = re.search(rf"warp{generation}_firmware_(\d+)_(\d+)_(\d+)_([a-f0-9]+)_merged.bin", firmware_path).groups()
                latest_version = [int(x) for x in latest_version_parts[:3]] + [int(latest_version_parts[3], base=16)]
            flash_latest_version = False

            if provisioning_firmware_flashed:
                flash_latest_version = True
            elif version > latest_version:
                fatal_error("Flashed firmware {}.{}.{}+{:x} is not released yet! Latest release is {}.{}.{}+{:x}".format(*version, *latest_version))
            elif version < latest_version:
                print("Flashed firmware {}.{}.{}+{:x} is outdated!".format(*version))
                flash_latest_version = True
            else:
                print("Flashed firmware is up-to-date.")

            if flash_latest_version:
                print("Flashing firmware {}.{}.{}+{:x}...".format(*latest_version))
                flash_firmware(firmware_path, ssid, fw=release_ota)

                result["firmware_file"] = firmware_path.split("/")[-1]
                info_version = json.loads(connect_to_ethernet(ssid, "info/version").decode('utf-8'))

        result["firmware_version"] = info_version['firmware']

        if generation >= 4:
            if ((provisioning_firmware_flashed or '--no-firmware-update' not in sys.argv) and
                    info_version['firmware'] != "{}.{}.{}+{:x}".format(*latest_version)):
                fatal_error('Expected normal WARP4 release after provisioning')
            try:
                verify_device_identity(host, result['keys'])
            except KeyProvisioningError as e:
                fatal_error(f"WARP4 identity check failed: {e}", other_exception=e)

        dprint("post firmware update")

        if validate_factory_data:
            factory_data = json.loads(connect_to_ethernet(ssid, "factory_data/read").decode('utf-8'))

            if not factory_data['locked']:
                fatal_error("Factory data is not locked")
            else:
                if factory_data['sku'] != scanner.qr_sku:
                    fatal_error(f"Mismatch between locked factory data SKU {factory_data["sku"]} and scanned SKU {scanner.qr_sku}")

                factory_tag_infos = [TagInfo(x['tag_type'], x['tag_id']) for x in factory_data['nfc_tags']]

                if factory_tag_infos != tag_infos:
                    fatal_error(f"Mismatch between locked factory data NFC tags {factory_tag_infos} and seen NFC tag {tag_infos}")

                print("Locked factory data is matching")

                result["factory_data_validated"] = True

            dprint("post factory data validate")

        connect_to_ethernet(ssid, "hidden_proxy/enable")
        ipcon = IPConnection()

        try:
            ipcon.connect(host, 4223)
        except Exception as e:
            fatal_error("Failed to connect to ESP proxy. Is the router's DHCP cache full?", other_exception=e)

        dprint("post ipcon connect")

        run_bricklet_tests(ipcon, result, scanner, ssid, stage3)
        dprint("post bricklet tests")

        if generation >= 4:
            dprint("Updating iso15118 modem firmware; takes ~ 30 s...")
            update_iso15118_modem_firmware()
            dprint("post iso15118 modem firmware")

        user_config = json.loads(connect_to_ethernet(ssid, "users/config").decode('utf-8'))
        do_factory_reset = False
        do_configure_users = True

        if len(user_config["users"]) != 4:
            do_factory_reset = len(user_config["users"]) != 1
        else:
            for i, u in enumerate(user_config["users"][1:]):
                if u["roles"] != 2 ** 16 - 1 or \
                   u["current"] != 32000 or \
                   u["display_name"] != "Benutzer {}".format(i + 1) or \
                   u["username"] != "user{}".format(i + 1) or \
                   u["digest_hash"] != "":
                    do_factory_reset = True
                    break
            else:
                do_configure_users = False

        if do_factory_reset:
            print("Invalid user configuration.")
            factory_reset(ssid)
            connect_to_ethernet(ssid, "hidden_proxy/enable")

        dprint("post user config factory reset")

        if not do_configure_users:
            print("Users already configured")
        else:
            print("Configuring users")
            for i in range(3):
                req = urllib.request.Request("http://{}/users/add".format(host),
                                             data=json.dumps({
                                                 "id": i + 1,
                                                 "roles": 2 ** 16 - 1,
                                                 "current": 32000,
                                                 "display_name": "Benutzer {}".format(i + 1),
                                                 "username": "user{}".format(i + 1),
                                                 "digest_hash": ""
                                             }).encode("utf-8"),
                                             method='PUT',
                                             headers={"Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=6) as f:
                        response = f.read()

                    if len(response) > 0:
                        print(response)
                except urllib.error.HTTPError as e:
                    fatal_error("Failed to configure user {}: {} {}".format(i, e, e.read()), other_exception=e)
                except Exception as e:
                    fatal_error("Failed to configure user {}: {}".format(i, e), other_exception=e)

        dprint("post user config")

        print("Configuring tags")
        req = urllib.request.Request("http://{}/nfc/config_update".format(host),
                                     data=json.dumps({
                                         "deadtime_post_start": None,
                                         "authorized_tags": [
                                             {"user_id": 1, "tag_type": tag_infos[0].tag_type, "tag_id": tag_infos[0].tag_id},
                                             {"user_id": 2, "tag_type": tag_infos[1].tag_type, "tag_id": tag_infos[1].tag_id},
                                             {"user_id": 3, "tag_type": tag_infos[2].tag_type, "tag_id": tag_infos[2].tag_id},
                                         ]
                                     }).encode("utf-8"),
                                     method='PUT',
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=1) as f:
                response = f.read()

            if len(response) > 0:
                print(response)
        except urllib.error.HTTPError as e:
            fatal_error("Failed to configure NFC tags: {} {}".format(e, e.read()), other_exception=e)
        except Exception as e:
            fatal_error("Failed to configure NFC tags: {}".format(e), other_exception=e)
        result["nfc_tags_configured"] = True

        dprint("post nfc config")
    else:
        if generation >= 4: # no WARP4 is tested on the stand anymore, but always in the tester, so we can assume a front panel in the tester
            detect_meter(stage3, scanner.qr_variant)

        detect_front_plate(stage3, scanner.qr_material)

        if (scanner.qr_stand != '0' and scanner.qr_stand_wiring != '0') or scanner.qr_supply_cable != 0 or scanner.qr_cee:
            stage3.power_on('CEE')
        else:
            stage3.power_on('Basic')

        stage3.measure_front_panel_rlow(result["electrical_tests"])

        result["uid"] = None

        ipcon = IPConnection()
        ipcon.connect("localhost", 4223)

        enumerations = enumerate_devices(ipcon)
        evse_enum = next((e for e in enumerations if e.device_identifier == 2167), None)

        if evse_enum is None:
            fatal_error("No EVSE Bricklet found!")

        pull_git('firmwares')

        evse_directory = os.path.join("..", "..", "firmwares", "bricklets", "evse_v2")
        evse_path = os.readlink(os.path.join(evse_directory, "bricklet_evse_v2_firmware_latest.zbin"))
        evse_path = os.path.join(evse_directory, evse_path)

        print("Flashing EVSE")
        run(["./comcu_flasher.py", evse_enum.uid, evse_path])
        result["evse_firmware"] = evse_path.split("/")[-1]

        run_bricklet_tests(ipcon, result, scanner, None, stage3)

    if result.get('keys_provisioned') and result['keys']['evse_uid'] != result['evse_uid']:
        fatal_error('EVSE UID does not match the provisioned hardware identity')

    if '--no-evse-test-report-check' in sys.argv:
        print('Skipping EVSE test report check')
        result["evse_test_report_found"] = False
    else:
        print("Checking if EVSE was tested...")
        if not exists_evse_test_report(result["evse_uid"]):
            print("No test report found for EVSE {}. Checking for new test reports...".format(result["evse_uid"]))
            with tfutil.ChangedDirectory(os.path.join("..", "..", "test-reports")):
                run(["git", "pull"])
            if not exists_evse_test_report(result["evse_uid"]):
                fatal_error("Still no test report found for EVSE {}.".format(result["evse_uid"]))

        print("EVSE test report found")
        result["evse_test_report_found"] = True

    dprint("post evse test report")

    browser = None
    try:
        if scanner.qr_variant != "B":
            browser = webdriver.Firefox()
            browser.get("http://{}/#evse".format(host))

        print("Performing the electrical tests")
        stage3.test_charger(result, has_phase_switch=generation >= 3, is_warp2=generation == 2)

        print("Electrical tests passed")
        result["electrical_tests_passed"] = True

        if scanner.qr_variant != "B":
            print("Removing tracked charges")
            print("Connecting via ethernet to {}".format(host), end="")
            for i in range(45):
                start = time.monotonic()
                try:
                    req = urllib.request.Request(f"http://{host}/charge_tracker/remove_all_charges",
                                                data=json.dumps({"do_i_know_what_i_am_doing": True}).encode("utf-8"),
                                                method='PUT',
                                                headers={"Content-Type": "application/json"})
                    with urllib.request.urlopen(req, timeout=1) as f:
                        f.read()
                        break
                except Exception as e:
                    pass
                t = max(0, 1 - (time.monotonic() - start))
                time.sleep(t)
                orig_print(".", end="")
            else:
                fatal_error("Failed to connect via ethernet!")
            orig_print(" Connected.")
            print("Tracked charges removed.")

            if generation >= 4:
                time.sleep(3)
                connect_to_ethernet(ssid, "info/version") # wait for reboot triggered by remove_all_charges command

                print("Erasing other app partition")
                try:
                    with urllib.request.urlopen(f"http://{host}/firmware_update/erase_other", timeout=45) as f:
                        response = f.read()

                    if len(response) > 0:
                        print(response)
                except urllib.error.HTTPError as e:
                    fatal_error(f"Failed to erase other app partition: {e} {e.read()}", other_exception=e)
                except Exception as e:
                    fatal_error(f"Failed to erase other app partition: {e}", other_exception=e)
    finally:
        if browser is not None:
            try:
                browser.quit()
            except:
                traceback.print_exc()
                print("Closing the browser failed. This can be ignored")

    result["end"] = now()

def print_aborted():
    orig_print(red('\n[ABORTED]'))

def outer_main():
    exit_code = 0

    atexit.register(print_aborted)

    try:
        test_report_pull()
    except FatalError as e:
        print(red(str(e)))
        exit_code = 1
    except KeyboardInterrupt:
        sys.exit(1)
    except Exception:
        traceback.print_exc()
        exit_code = 1

    if exit_code == 0:
        sys.stdout = log_writer
        sys.stderr = log_writer

        try:
            led_wrap()
        except FatalError as e:
            print(red(str(e)))
            exit_code = 1
        except TestAborted:
            pass # exception already handled in led_wrap()
        except KeyboardInterrupt:
            sys.exit(1)
        except Exception:
            traceback.print_exc()
            exit_code = 1

        atexit.unregister(print_aborted)

        sys.stdout = sys_stdout
        sys.stderr = sys_stderr

        try:
            test_report_commit_and_push(commit_message, files_to_commit)
        except FatalError as e:
            print(red(str(e)))
            exit_code = 1
        except KeyboardInterrupt:
            sys.exit(1)
        except Exception:
            traceback.print_exc()
            exit_code = 1

    input('Press return to exit ')
    sys.exit(exit_code)

if __name__ == "__main__":
    outer_main()
