#!/usr/bin/env -S uv run --group tests --script

from pathlib import Path
import subprocess
import os
import signal
import time
import sys
import argparse
import tempfile
import json
import select
import datetime
import atexit
import fcntl
import errno
import fnmatch
import random
import shutil
import traceback
from tinkerforge_util.colored import red, green, blue, purple, gray
from junit_xml import TestSuite as JTestSuite, TestCase as JTestCase, to_xml_report_string
import tinkerforge_util as tfutil
tfutil.create_parent_module(__file__, 'software')
from software import util

from urllib.request import urlopen
from urllib.error import HTTPError

DEFAULT_TEST_TIMEOUT = 5 * 60
DEFAULT_COREDUMP_DIR = Path(__file__).parent / "coredumps"
COREDUMP_INFO_PREFIX = b"___tf_coredump_info_start___"
COREDUMP_INFO_SUFFIX = b"___tf_coredump_info_end___"

def coredump_firmware_name(coredump):
    start = coredump.find(COREDUMP_INFO_PREFIX)
    if start < 0:
        return None

    start += len(COREDUMP_INFO_PREFIX)
    end = coredump.find(COREDUMP_INFO_SUFFIX, start)
    if end < 0:
        return None

    try:
        return json.loads(coredump[start:end])['firmware_file_name']
    except (ValueError, KeyError):
        return None

def save_firmware_elf(coredump, coredump_dir, firmware_elf):
    """
    The firmware ELF is only copied if it contains the firmware name stored in the core dump.
    The copy is named like the ELF that coredump.py searches for.
    """
    name = coredump_firmware_name(coredump)
    if name is None:
        return None

    path = coredump_dir / f"{name}.elf"
    if path.exists():
        return path

    if name.encode('utf-8') not in firmware_elf.read_bytes():
        return None

    shutil.copyfile(firmware_elf, path)
    return path

def save_and_erase_coredump(host, coredump_dir, firmware_elf, reason, tprint):
    """
    A core dump that exists before a test would fail the device health check of every test.
    """
    try:
        with urlopen(f'http://{host}/coredump/state', timeout=5) as req:
            if not json.loads(req.read())['coredump_available']:
                return
    except HTTPError as e:
        if e.code == 404:
            return  # No coredump module or no HTTP API (e.g. minimal)
        raise

    with urlopen(f'http://{host}/coredump/coredump.elf', timeout=30) as req:
        coredump = req.read()

    coredump_dir.mkdir(parents=True, exist_ok=True)
    path = coredump_dir / f"{host}_{datetime.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.elf"
    path.write_bytes(coredump)

    with urlopen(f'http://{host}/coredump/erase', timeout=10) as req:
        req.read()

    msg = f"Device had a core dump {reason}. Saved it to {path.resolve()} and erased it on the device."

    if firmware_elf is not None:
        elf_path = save_firmware_elf(coredump, coredump_dir, firmware_elf)
        if elf_path is not None:
            msg += f" Firmware ELF: {elf_path.resolve()}"
        else:
            msg += f" {firmware_elf} does not belong to this core dump."

    tprint(red(msg))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("test_filter", nargs='*',            help="[module]/[suite]/[test]; supports globbing. All modules of the ESP under test (see --host) are tested if test filter is empty.")
    parser.add_argument("--junit-xml", action='store_true',  help="Don't print anything except a JUnit compatible XML report when all tests are done.")
    parser.add_argument("--host",                            help="ESP under test. Also used to determine which tests to run if no test filter is given")
    parser.add_argument("--tty",                             help="Path to the serial device of the ESP under test.")
    parser.add_argument("--brickd",                          help="Host of the brick daemon that controls the testbox hardware")
    parser.add_argument("--emulator",                        help="Product that is emulated by emulator.py. Used instead of --brickd")
    parser.add_argument("--list-tests", action='store_true', help="Skip all tests that would be executed, only print their names")
    parser.add_argument("--no-factory-reset", action='store_true', help="Skip the factory reset and 60-second wait before each suite")
    parser.add_argument("--no-shuffle", action='store_true', help="Don't shuffle test suites and tests")
    parser.add_argument("--coredump-dir", type=Path, default=DEFAULT_COREDUMP_DIR, help="Directory for core dumps found on the ESP under test.")
    parser.add_argument("--firmware-elf", type=Path,         help="ELF of the firmware on the ESP under test. Is copied into --coredump-dir if it belongs to a saved core dump.")

    args = parser.parse_args()

    args.coredump_dir = args.coredump_dir.expanduser()

    result = []

    def tprint(*a, **kwargs):
        print(*a, **kwargs, flush=True, file=sys.stdout if not args.junit_xml else sys.stderr)

    suite_runs: list[tuple[Path, str]] = []  # (suite_path, test_filter)

    modules = []

    if args.host != None:
        BOOTUP_TIMEOUT = 30

        for retry in range(BOOTUP_TIMEOUT):
            try:
                with urlopen(f'http://{args.host}/info/modules', timeout=1) as req:
                    modules = json.loads(req.read()).keys()
                    break
            except HTTPError as e:
                if e.code != 404:
                    raise
                with urlopen(f'http://{args.host}/debug_report') as req:
                    dbg = json.loads(req.read())
                    # minimal does not have the HTTP module -> no API available.
                    modules = dbg["info/modules"].keys() if not dbg['env'] in 'minimal' else []
                    break
            except Exception:
                if retry < BOOTUP_TIMEOUT - 1:
                    time.sleep(1)
                    continue
                raise

    if len(args.test_filter) > 0:
        test_filter = args.test_filter
    else:
        if args.host is None:
            print(red("A test filter or host is required"))
            parser.print_help()
            sys.exit(1)

        test_filter = [f'{x}/*/*' for x in modules]

    for tf in test_filter:
        module_filter, suite_filter, test_filter = tf.split('/')
        paths = list(Path(__file__).parent.glob(f"../src/modules/{module_filter}/tests/{suite_filter}.py"))
        if module_filter != '*' and fnmatch.fnmatch("test_runner", module_filter):
            paths += Path(__file__).parent.glob(f"./tests/{suite_filter}.py")
        for p in paths:
            suite_runs.append((p, test_filter))

    if args.host is not None and not args.list_tests:
        save_and_erase_coredump(args.host, args.coredump_dir, args.firmware_elf, "before the first test", tprint)

    # Skip underscore-prefixed helper modules and modules without "run_testsuite"
    suite_runs = [(p, f) for p, f in suite_runs if not p.name.startswith('_') and 'run_testsuite' in p.read_text()]

    if not args.no_shuffle:
        random.shuffle(suite_runs)

    for suite_path, test_filter in suite_runs:
        path = suite_path.absolute()

        module_name = Path(path).parts[-3]
        suite_name = Path(path).stem

        jsuite = JTestSuite(f"{module_name}/{suite_name}")

        with tempfile.TemporaryDirectory() as d:
            fifo_in_path = Path(d) / "fifo_in"
            fifo_out_path = Path(d) / "fifo_out"
            os.mkfifo(fifo_in_path)
            os.mkfifo(fifo_out_path)

            [stdout, stdout_w] = os.pipe()
            [stderr, stderr_w] = os.pipe()

            fcntl.fcntl(stdout, fcntl.F_SETFL, fcntl.fcntl(stdout, fcntl.F_GETFL) | os.O_NONBLOCK)
            fcntl.fcntl(stderr, fcntl.F_SETFL, fcntl.fcntl(stderr, fcntl.F_GETFL) | os.O_NONBLOCK)

            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"

            proc_args = util.extract_shebang(path) + [
                path,
                "--test-filter", test_filter,
                "--fifo-in-path", fifo_in_path,
                "--fifo-out-path", fifo_out_path
            ]
            if args.host is not None:
                proc_args += ['--host', args.host]
            if args.tty is not None:
                proc_args += ['--tty', args.tty]
            if args.brickd is not None:
                proc_args += ['--brickd', args.brickd]
            if args.emulator is not None:
                proc_args += ['--emulator', args.emulator]
            if args.list_tests:
                proc_args += ['--list-tests']
            if args.no_factory_reset:
                proc_args += ['--no-factory-reset']
            if args.no_shuffle:
                proc_args += ['--no-shuffle']


            proc = subprocess.Popen(
                proc_args,
                stdout=stdout_w,
                stderr=stderr_w,
                start_new_session=True,
                env=env)
            atexit.register(os.killpg, proc.pid, signal.SIGKILL)

            start = time.monotonic()
            while True:
                try:
                    fifo_in = os.open(str(fifo_in_path), os.O_WRONLY | os.O_NONBLOCK)
                    break
                except OSError as e:
                    if e.errno == errno.ENXIO:
                        # Test script either is not ready yet or it crashed.
                        crashed = time.monotonic() - start > 10

                        if not crashed:
                            try:
                                rc = proc.wait(0.1)
                                crashed = True
                            except subprocess.TimeoutExpired:
                                pass

                        if crashed:
                            print(red("test script crashed"))
                            try:
                                print(os.read(stdout, 10000).decode('utf-8'))
                            except:
                                pass
                            try:
                                print(os.read(stderr, 10000).decode('utf-8'))
                            except:
                                pass
                            atexit.unregister(os.killpg)
                            sys.exit(1)
                    else:
                        raise

            fifo_out = os.open(str(fifo_out_path), os.O_RDONLY)

            test_timeout = DEFAULT_TEST_TIMEOUT

            fifo_out_buf = bytes()
            stdout_buf = bytes()
            stderr_buf = bytes()
            dbg_buf = ""

            os.write(fifo_in, b"start\n")
            start = time.monotonic()

            while True:
                timeout = test_timeout - (time.monotonic() - start)
                if timeout < 0:
                    print("test timed out")
                    os.killpg(proc.pid, signal.SIGKILL)
                    break

                to_read, to_write, to_error = select.select([
                    stdout,
                    stderr,
                    fifo_out
                ], [], [
                    stdout,
                    stderr,
                    fifo_out
                ], timeout)

                if len(to_read) == 0 and len(to_write) == 0 and len(to_error) == 0:
                    print("test timed out")
                    os.killpg(proc.pid, signal.SIGKILL)
                    break

                if len(to_error) != 0:
                    print("fd {to_error} broken")
                    os.killpg(proc.pid, signal.SIGKILL)
                    break

                if stdout in to_read:
                    stdout_buf += os.read(stdout, 1000)

                if stderr in to_read:
                    stderr_buf += os.read(stderr, 1000)

                if fifo_out in to_read:
                    new_str = os.read(fifo_out, 1000)
                    if len(new_str) == 0:
                        proc.wait()
                        #proc.poll()
                        if proc.returncode != 0:
                            print(red(f"test script returned code {proc.returncode}"))
                        break

                    fifo_out_buf += new_str
                    while b"\n" in fifo_out_buf:
                        line, fifo_out_buf = fifo_out_buf.split(b"\n", maxsplit=1)
                        line = line.decode("utf-8")

                        cmd, payload = json.loads(line)

                        now = datetime.datetime.now().isoformat()

                        meta_test = payload["testname"].split("/")[-1] in ["suite_factory_reset", "suite_setup", "suite_teardown", "setup", "teardown"]
                        test_finished = False

                        match cmd:
                            case 'notify_test_start':
                                test_timeout = DEFAULT_TEST_TIMEOUT
                                start = time.monotonic()
                                if not meta_test:
                                    tprint(f"{now} Started {payload["testname"]}", end=" ")
                                    jcase = JTestCase(payload["testname"], timestamp=now, classname=module_name)
                                    jsuite.test_cases.append(jcase)
                                else:
                                    tprint(gray(f"{now} Started {payload["testname"]}", bold=False), end=" ")

                            case 'notify_test_success':
                                test_finished = True
                                if meta_test:
                                    tprint("\r", end="")
                                else:
                                    tprint(green("Success"), f"({time.monotonic() - start:.3f}s)")

                            case 'notify_test_failure':
                                test_finished = True
                                if meta_test:
                                    # Otherwise failed setups and teardowns don't show up in the report, only the skipped tests.
                                    jsuite.test_cases.append(JTestCase(payload["testname"], timestamp=now, classname=module_name, elapsed_sec=time.monotonic() - start))
                                x: list[JTestCase] = jsuite.test_cases
                                x[-1].add_failure_info(payload["error"], payload["tb"], "failure")
                                tprint(red("Failure"), f"({time.monotonic() - start:.3f}s)")
                                tprint("    " + "\n    ".join(x.removeprefix('  ') for x in payload["error"].split("\n")))

                            case 'notify_test_error':
                                test_finished = True
                                if meta_test:
                                    jsuite.test_cases.append(JTestCase(payload["testname"], timestamp=now, classname=module_name, elapsed_sec=time.monotonic() - start))
                                x: list[JTestCase] = jsuite.test_cases
                                x[-1].add_error_info(payload["error"], payload["tb"], "error")
                                tprint(purple("Error"), f"({time.monotonic() - start:.3f}s)")
                                tprint("    " + "\n    ".join(payload["tb"].split("\n")))

                            case 'notify_test_skipped':
                                test_finished = True
                                tprint(blue("Skipped"), payload["reason"])
                                if not meta_test:
                                    x: list[JTestCase] = jsuite.test_cases
                                    x[-1].add_skipped_info(payload["reason"])

                            case 'set_test_timeout':
                                test_timeout = payload["timeout"]

                            case 'dbg':
                                dbg_buf += payload["message"]

                        if test_finished:
                            if not meta_test:
                                x: list[JTestCase] = jsuite.test_cases
                                x[-1].elapsed_sec = time.monotonic() - start
                                # TODO x[-1].log
                                x[-1].stdout = stdout_buf.decode('utf-8')
                                x[-1].stderr = stderr_buf.decode('utf-8')
                                x[-1].log = dbg_buf
                                x[-1].url = int(time.monotonic() * 1000)
                                stdout_buf = b""
                                stderr_buf = b""
                                dbg_buf = ""
                            elif payload["testname"] == "setup":
                                if len(stdout_buf) > 0:
                                    stdout_buf += b"\n---END SETUP---\n"
                                if len(stderr_buf) > 0:
                                    stderr_buf += b"\n---END SETUP---\n"
                                if len(dbg_buf) > 0:
                                    dbg_buf += "---END SETUP---\n"
                            elif payload["testname"] == "teardown":
                                x: list[JTestCase] = jsuite.test_cases
                                if len(stdout_buf) > 0:
                                    x[-1].stdout = (x[-1].stdout or "") + "\n---BEGIN TEARDOWN---\n" + stdout_buf.decode('utf-8')
                                if len(stderr_buf) > 0:
                                    x[-1].stderr = (x[-1].stderr or "") + "\n---BEGIN TEARDOWN---\n" + stderr_buf.decode('utf-8')
                                if len(dbg_buf) > 0:
                                    x[-1].log += "\n---BEGIN TEARDOWN---\n" + dbg_buf
                                stdout_buf = b""
                                stderr_buf = b""
                                dbg_buf = ""

                            if payload["testname"] != "suite_teardown":
                                try:
                                    os.write(fifo_in, b"start\n")
                                except BrokenPipeError:
                                    # If the fifo is already closed, this was the last test in the suite
                                    break

            # Either the process group was killed or the leader exited.
            atexit.unregister(os.killpg)

        result.append(jsuite)

        # The factory reset before the next suite will erases the core dump. Safe it before the next suite runs.
        if args.host is not None and not args.list_tests:
            try:
                save_and_erase_coredump(args.host, args.coredump_dir, args.firmware_elf, f"after suite {module_name}/{suite_name}", tprint)
            except Exception:
                tprint(red(f"Failed to save core dump after suite {module_name}/{suite_name}:\n{traceback.format_exc()}"))

        # print(f"Suite {path.stem} done.\n---stdout---")
        # print(stdout_buf.decode("utf-8"))
        # print("---stderr---")
        # print(stderr_buf.decode("utf-8"))
        # print("---")

        # foo: list[JTestCase] = jsuite.test_cases
        # for tc in foo:
        #     print(tc.name)
        #     print("---stdout---")
        #     print(tc.stdout)
        #     print("---stderr---")
        #     print(tc.stderr)
        #     print("\n\n\n")

    if args.junit_xml:
        print(to_xml_report_string(result), file=sys.stdout)

if __name__ == '__main__':
    main()
