#!/usr/bin/env python3
# esp32-firmware
# Copyright (C) 2026 Jan Knieling
#
# This library is free software; you can redistribute it and/or
# modify it under the terms of the GNU Lesser General Public
# License as published by the Free Software Foundation; either
# version 2 of the License, or (at your option) any later version.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
# Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public
# License along with this library; if not, write to the
# Free Software Foundation, Inc., 59 Temple Place - Suite 330,
# Boston, MA 02111-1307, USA.
"""KEBA KeContact P30/P40 wallbox simulator (Modbus/TCP, stdlib only).

Usage:
    ./keba_simulator.py [--model p30|p40] [--port 5020] [--plugged] [--verbose]
    then type "help" on the console. It keeps running if stdin is closed.

Behaviour follows the KEBA "Modbus TCP Programmers Guides":
P30 V1.10 (document 132578) and P40 V1.04 (document 135655):
  - chapter 2: FC03/FC06 only, unit ID 255, one UINT32 register per read
  - P30 chapter 3 / P40 chapter 3: readable registers
  - chapter 4: writable registers, P30 4.6 (phase switch cool-down),
    P30 4.7 / P40 4.7 (EMS failsafe: P30 is reset only by writes to 5004,
    P40 by any command)
  - P40 chapter 5: software below 1.2.1 reports 1036/1502 in Wh

Only the socket variant is simulated.
"""

import argparse
import random
import socket
import socketserver
import struct
import threading
import time

EXC_ILLEGAL_FUNCTION = 1
EXC_ILLEGAL_ADDRESS = 2
EXC_ILLEGAL_VALUE = 3
EXC_TARGET_NO_RESPONSE = 0x0B

BOOT_TIME = 2.0            # s in charging state 0
SWITCH_PAUSE = 3.0         # s of charging pause during a phase switch
RAMP = 2000.0              # mA/s
POWER_FACTOR = 990         # 0.1 %

READABLE_COMMON = (1000, 1004, 1006, 1008, 1010, 1012, 1014, 1016, 1018, 1020,
                   1036, 1040, 1042, 1044, 1046, 1100, 1110, 1500, 1502, 1550,
                   1552, 1600, 1602)
READABLE_P40 = (1200, 1700, 1702)


class ModbusError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class Wallbox:
    """Wallbox and vehicle state. All public methods are thread-safe."""

    def __init__(self, args):
        self.lock = threading.RLock()
        self.p30 = args.model == "p30"
        self.args = args
        self.hw_max = args.max_hw_current
        self.cooldown = args.phase_cooldown
        if self.cooldown is None:
            self.cooldown = 300 if self.p30 else 0

        self.serial = args.serial
        if self.p30:
            # P30 3 | socket 0 | 32 A 4 | x-series 0 | national certification 3 | RFID 1
            self.product = 304031
            self.firmware = 0x30A2A00  # 3.10.42
        else:
            # family 4 | 32 A 2 | socket 2 | 3-phase 2 / switching 3 | MessEV 3 | RFID 1 | button 1
            self.product = 4223311 if args.phase_switch else 4222311
            self.firmware = 10200 if args.fw_below_121 else 10201

        self.start = self.last_tick = time.monotonic()

        self.user_current = self.hw_max
        self.enabled = True
        self.fast_charging = False
        self.energy_limit = 0      # Wh, 0 = none
        self.error = 0

        self.plugged = False
        self.car_max = args.car_max_current * 1000
        self.car_phases = args.car_phases
        self.car_full = False
        self.terminated = False    # session ended by energy limit or unlock
        self.rfid_hold = False     # P30: RFID session survives 5014 = 0

        self.current = 0.0         # mA per used phase
        self.voltage = [230, 230, 230]
        self.total_wh = float(args.total_energy)
        self.session_wh = 0.0

        self.failsafe_current = 0
        self.failsafe_timeout = 0
        self.failsafe_persisted = None
        self.failsafe_active = False
        self.failsafe_timer = self.start

        self.phase_source = 3 if args.phase_switch else 0
        self.three_phase = not self.p30   # P30 guide: 1p default, P40: 3p default
        self.switch_target = None
        self.switch_done = 0.0
        # A phase switch that happened before the client connected.
        self.cooldown_end = time.monotonic() + (args.phase_cooldown_remaining or 0.0)

        if args.plugged:
            self.plug()

    # --- vehicle -----------------------------------------------------------

    def plug(self):
        with self.lock:
            if not self.plugged:
                self.plugged = True
                self.session_wh = 0.0
                self.car_full = False
                self.terminated = False

    def unplug(self):
        with self.lock:
            self.plugged = False
            self.current = 0.0
            self.car_full = False
            self.terminated = False
            self.rfid_hold = False
            self.fast_charging = False
            self.energy_limit = 0

    def set_car(self, max_a, phases):
        with self.lock:
            self.car_max = max_a * 1000
            self.car_phases = phases
            self.car_full = False

    # --- model -------------------------------------------------------------

    def booting(self):
        return time.monotonic() - self.start < BOOT_TIME

    def limit(self):
        """Current limit in mA before the hardware limit."""
        if self.failsafe_active:
            return self.failsafe_current
        if self.fast_charging:
            return self.hw_max
        return self.user_current

    def suspended(self):
        disabled = not self.enabled and not self.rfid_hold
        return self.switch_target is not None or disabled or self.limit() == 0

    def target_current(self):
        if (self.booting() or self.error or not self.plugged or self.terminated
                or self.car_full or self.suspended()):
            return 0
        target = min(self.limit(), self.hw_max, self.car_max)
        return target if target >= 6000 else 0

    def phases(self):
        # P30 needs an external phase switch (--phase-switch) to actually drop L2/L3.
        switchable = not self.p30 or self.args.phase_switch
        if switchable and not self.three_phase:
            return 1
        return self.car_phases

    def currents(self):
        used = self.phases()
        return [int(self.current) if i < used else 0 for i in range(3)]

    def state(self):
        if self.booting():
            return 0
        if self.error:
            return 4
        if not self.plugged or self.terminated:
            return 1
        if self.suspended():
            return 5
        return 3 if self.current > 0 else 2

    def tick(self):
        with self.lock:
            now = time.monotonic()
            dt = now - self.last_tick
            self.last_tick = now

            if (self.failsafe_timeout and not self.failsafe_active
                    and now - self.failsafe_timer >= self.failsafe_timeout):
                self.failsafe_active = True
                if self.p30:
                    self.enabled = True  # "permissions are discarded"
                print("failsafe: timeout expired, applying %d mA" % self.failsafe_current, flush=True)

            if self.switch_target is not None and now >= self.switch_done:
                self.three_phase = self.switch_target
                self.switch_target = None

            self.voltage = [230 + random.randint(-2, 2) for _ in range(3)]

            target = self.target_current()
            step = RAMP * dt
            if target == 0:
                self.current = 0.0  # contactor opens immediately
            elif self.current < target:
                self.current = min(target, self.current + step)
            else:
                self.current = max(target, self.current - step)

            wh = self.power_mw() / 1000.0 * dt / 3600.0
            self.total_wh += wh
            self.session_wh += wh
            if self.energy_limit and self.session_wh >= self.energy_limit:
                self.terminated = True
                self.energy_limit = 0
                self.current = 0.0

    def power_mw(self):
        return sum(u * i for u, i in zip(self.voltage, self.currents()))

    # --- registers ---------------------------------------------------------

    def registers(self):
        with self.lock:
            state = self.state()
            currents = self.currents()
            # 0.1 Wh, except for old P40 software which reports Wh
            scale = 1 if not self.p30 and self.args.fw_below_121 else 10
            if not self.plugged:
                cable = 0
            else:
                cable = 7 if state == 3 else 5
            hw = self.hw_max
            if self.p30 and not self.plugged:
                hw = 6000  # P30 socket variant without cable
            regs = {
                1000: state,
                1004: cable,
                1006: self.error,
                1008: currents[0],
                1010: currents[1],
                1012: currents[2],
                1014: self.serial,
                1016: self.product,
                1018: self.firmware,
                1020: self.power_mw(),
                1036: int(self.total_wh * scale),
                1040: self.voltage[0],
                1042: self.voltage[1],
                1044: self.voltage[2],
                1046: POWER_FACTOR if self.current > 0 else 0,
                # A disabled P30 reports a limit of 0 (seen with firmware 3.10.80).
                1100: 0 if (self.p30 and not self.enabled and not self.rfid_hold) else min(self.limit(), self.hw_max),
                1110: hw,
                1500: self.args.rfid if self.plugged else 0,
                1502: int(self.session_wh * scale),
                1550: self.phase_source,
                1552: int(self.three_phase) if self.p30 else (3 if self.three_phase else 1),
                1600: self.failsafe_current,
                1602: self.failsafe_timeout,
            }
            if not self.p30:
                regs.update({1200: int(self.fast_charging), 1700: 3, 1702: 3})
            return regs

    def command_received(self, address=None):
        """Feed the failsafe watchdog after a successful Modbus command."""
        if self.p30 and address != 5004:
            return
        self.failsafe_timer = time.monotonic()
        if self.failsafe_active:
            self.failsafe_active = False
            print("failsafe: left", flush=True)

    def read(self, address, quantity):
        with self.lock:
            readable = READABLE_COMMON if self.p30 else READABLE_COMMON + READABLE_P40
            if address not in readable or quantity != 2:
                raise ModbusError(EXC_ILLEGAL_ADDRESS)
            if not self.p30:
                self.command_received()  # first, so this read already sees normal operation
            return self.registers()[address] & 0xFFFFFFFF

    def write(self, address, value):
        with self.lock:
            def check(ok):
                if not ok:
                    raise ModbusError(EXC_ILLEGAL_VALUE)

            def current_ok(maximum):
                return value == 0 or 6000 <= value <= maximum

            if address == 5004:
                check(current_ok(63000 if self.p30 else 32000))
                # Seen with a real P30 x-series, firmware 3.10.80: 0 is acknowledged, but the
                # previous limit stays in use. Only 5014 = 0 suspends the charge.
                if value != 0 or not self.p30:
                    self.user_current = value
            elif address == 5010:
                self.energy_limit = value * 10
            elif address == 5012:
                check(value == 0)
                # P30 only unlocks while suspended; P40 stops the running session.
                if not self.p30 and self.plugged:
                    self.terminated = True
                    self.current = 0.0
            elif address == 5014:
                check(value in (0, 1))
                if value == 0 and self.p30 and self.args.rfid and self.state() == 3:
                    self.rfid_hold = True  # P30 4.4: RFID sessions are not interrupted
                self.enabled = bool(value)
            elif address == 5016:
                check(current_ok(32000))
                self.failsafe_current = value
            elif address == 5018:
                check(value == 0 or 5 <= value <= 600)
                if self.failsafe_timeout == 0:
                    self.failsafe_timer = time.monotonic()  # arm
                self.failsafe_timeout = value
                if value == 0:
                    self.failsafe_active = False
            elif address == 5020 and self.p30:
                check(value == 1)
                self.failsafe_persisted = (self.failsafe_current, self.failsafe_timeout)
            elif address == 5050:
                check(value <= (4 if self.p30 else 3))
                self.phase_source = value
            elif address == 5052:
                check(value in (0, 1))
                self.trigger_phase_switch(bool(value))
            elif address == 5200 and not self.p30:
                check(value == 1)
                if self.plugged:
                    self.fast_charging = True
            else:
                raise ModbusError(EXC_ILLEGAL_ADDRESS)
            self.command_received(address)

    def trigger_phase_switch(self, three_phase):
        # Ignored commands are still acknowledged; there is no exception code for them.
        now = time.monotonic()
        if self.phase_source != 3:
            print("phase switch ignored: source is %d, not 3" % self.phase_source, flush=True)
        elif now < self.cooldown_end:
            print("phase switch ignored: cool-down for %.0f s" % (self.cooldown_end - now), flush=True)
        elif three_phase != self.three_phase and self.switch_target is None:
            self.switch_target = three_phase
            self.switch_done = now + SWITCH_PAUSE
            self.cooldown_end = now + self.cooldown
            self.current = 0.0

    def status(self):
        with self.lock:
            lines = ["%d: %d" % item for item in sorted(self.registers().items())]
            internal = ("plugged", "car_max", "car_phases", "car_full", "terminated", "rfid_hold",
                        "user_current", "enabled", "fast_charging", "energy_limit", "error",
                        "failsafe_active", "failsafe_persisted", "switch_target")
            lines += ["%s = %r" % (name, getattr(self, name)) for name in internal]
            now = time.monotonic()
            if self.failsafe_timeout:
                lines.append("failsafe timer age = %.1f s" % (now - self.failsafe_timer))
            lines.append("phase cool-down left = %.0f s" % max(0.0, self.cooldown_end - now))
            return "\n".join(lines)


def process_pdu(box, args, unit_id, pdu):
    """Return the response PDU for a request PDU."""
    function = pdu[0]
    try:
        if unit_id != args.unit_id:
            raise ModbusError(EXC_TARGET_NO_RESPONSE)
        if function not in (3, 6):
            raise ModbusError(EXC_ILLEGAL_FUNCTION)
        if len(pdu) != 5:
            raise ModbusError(EXC_ILLEGAL_VALUE)
        address, argument = struct.unpack(">HH", pdu[1:])
        if function == 3:
            return struct.pack(">BBI", 3, 4, box.read(address, argument))
        if args.readonly == "deny":
            raise ModbusError(EXC_ILLEGAL_FUNCTION)
        if args.readonly != "ignore":
            box.write(address, argument)
        return pdu  # FC06 echoes the request
    except ModbusError as e:
        return struct.pack(">BB", function | 0x80, e.code)


class Handler(socketserver.BaseRequestHandler):
    def receive(self, length):
        data = b""
        while len(data) < length:
            chunk = self.request.recv(length - len(data))
            if not chunk:
                raise ConnectionError("closed")
            data += chunk
        return data

    def handle(self):
        args = self.server.args
        peer = "%s:%d" % self.client_address[:2]
        if args.verbose:
            print("%s connected" % peer, flush=True)
        try:
            while True:
                transaction, protocol, length, unit_id = struct.unpack(">HHHB", self.receive(7))
                if protocol != 0 or not 2 <= length <= 254:
                    break
                pdu = self.receive(length - 1)
                response = process_pdu(self.server.box, args, unit_id, pdu)
                if args.verbose:
                    print("%s unit %d: %s -> %s" % (peer, unit_id, pdu.hex(), response.hex()), flush=True)
                header = struct.pack(">HHHB", transaction, 0, len(response) + 1, unit_id)
                self.request.sendall(header + response)
        except OSError:
            pass
        if args.verbose:
            print("%s disconnected" % peer, flush=True)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


HELP = """plug                  connect the car
unplug                disconnect the car
car <max_A> <phases>  set car maximum current and phases (1 or 3)
full                  car stops drawing (battery full)
error <code>          set error code (charging state 4)
clear                 clear the error
status                print all registers and internal state
help                  this text
quit                  stop the simulator"""


def console(box):
    """Run commands from stdin. Returns True on 'quit', False on EOF."""
    while True:
        try:
            words = input().split()
        except EOFError:
            return False
        if not words:
            continue
        command, params = words[0], words[1:]
        try:
            if command == "plug":
                box.plug()
            elif command == "unplug":
                box.unplug()
            elif command == "car":
                max_a, phases = int(params[0]), int(params[1])
                if max_a < 0 or phases not in (1, 3):
                    raise ValueError
                box.set_car(max_a, phases)
            elif command == "full":
                with box.lock:
                    box.car_full = True
                    box.current = 0.0
            elif command == "error":
                code = int(params[0], 0)
                with box.lock:
                    box.error = code
                    box.current = 0.0
            elif command == "clear":
                with box.lock:
                    box.error = 0
            elif command == "status":
                print(box.status(), flush=True)
            elif command == "help":
                print(HELP, flush=True)
            elif command == "quit":
                return True
            else:
                print("unknown command, try 'help'", flush=True)
        except (IndexError, ValueError):
            print("invalid arguments, try 'help'", flush=True)


def parse_args():
    parser = argparse.ArgumentParser(description="KEBA KeContact P30/P40 Modbus/TCP simulator")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5020)
    parser.add_argument("--unit-id", type=int, default=255)
    parser.add_argument("--model", choices=("p30", "p40"), default="p30")
    parser.add_argument("--serial", type=int, default=18416854)
    parser.add_argument("--max-hw-current", type=int, default=32000, metavar="MA")
    parser.add_argument("--phase-switch", action="store_true",
                        help="phase switching available, source = 3 (Modbus)")
    parser.add_argument("--phase-cooldown", type=float, metavar="S",
                        help="default: 300 for p30, 0 for p40")
    parser.add_argument("--phase-cooldown-remaining", type=float, metavar="S",
                        help="start within the cool-down of an earlier phase switch")
    parser.add_argument("--readonly", choices=("deny", "ignore"),
                        help="emulate a read-only proxy")
    parser.add_argument("--fw-below-121", action="store_true",
                        help="P40 only: old software, 1036/1502 in Wh")
    parser.add_argument("--rfid", type=lambda s: int(s, 0), default=0, metavar="UID",
                        help="first 4 UID bytes, e.g. 0xD4CD7650")
    parser.add_argument("--total-energy", type=int, default=1234567, metavar="WH")
    parser.add_argument("--plugged", action="store_true", help="start with a car connected")
    parser.add_argument("--car-max-current", type=int, default=16, metavar="A")
    parser.add_argument("--car-phases", type=int, choices=(1, 3), default=3)
    parser.add_argument("--verbose", action="store_true", help="log every request")
    return parser.parse_args()


def main():
    args = parse_args()
    box = Wallbox(args)
    stop = threading.Event()

    def model():
        while not stop.wait(0.1):
            box.tick()

    server_class = Server
    if ":" in args.host:
        server_class = type("Server6", (Server,), {"address_family": socket.AF_INET6})

    with server_class((args.host, args.port), Handler) as server:
        server.args = args
        server.box = box
        threading.Thread(target=model, daemon=True).start()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print("KEBA %s simulator on %s:%d, unit ID %d" %
              (args.model.upper(), args.host, args.port, args.unit_id), flush=True)
        try:
            if not console(box):
                stop.wait()  # stdin closed: keep serving
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            server.shutdown()


if __name__ == "__main__":
    main()
