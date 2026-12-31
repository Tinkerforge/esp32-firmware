/* esp32-firmware
 * Copyright (C) 2026 Jan Knieling
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2 of the License, or (at your option) any later version.
 *
 * This library is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
 * Lesser General Public License for more details.
 *
 * You should have received a copy of the GNU Lesser General Public
 * License along with this library; if not, write to the
 * Free Software Foundation, Inc., 59 Temple Place - Suite 330,
 * Boston, MA 02111-1307, USA.
 */

// Runs the unmodified KebaClient against keba_simulator.py. Started by run.sh, one process per scenario:
//   test_keba_client <path to keba_simulator.py> <scenario>
// "test_keba_client --list" prints all scenarios.
//
// Time is virtual: ff() advances it without sleeping, rt() sleeps for the same time.
// The simulator always runs in real time.

#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include <map>
#include <memory>
#include <string>
#include <vector>

#include "keba_client.h"
#include "generated/module_dependencies.h"

typedef TFModbusTCPClientTransactionResult Result;

// --- clock, checks ---

static micros_t virtual_now = 10_s;

micros_t now_us()
{
    return virtual_now;
}

static double seconds(micros_t t)
{
    return static_cast<double>(t.t) / 1e6;
}

static int failures = 0;

[[gnu::format(printf, 2, 3)]] static bool check(bool ok, const char *fmt, ...)
{
    char buf[512];
    va_list args;
    va_start(args, fmt);
    vsnprintf(buf, sizeof(buf), fmt, args);
    va_end(args);

    printf("  %s  %s\n", ok ? "PASS" : "FAIL", buf);

    if (!ok) {
        ++failures;
    }

    return ok;
}

[[gnu::format(printf, 1, 2)]] static void info(const char *fmt, ...)
{
    va_list args;
    va_start(args, fmt);
    printf("  INFO  ");
    vprintf(fmt, args);
    printf("\n");
    va_end(args);
}

void EventLog::write(const char *message)
{
    lines.push_back(message);
    printf("        [%9.3f] %s\n", seconds(virtual_now), message);
}

static size_t log_count(const char *needle)
{
    size_t count = 0;

    for (const std::string &line : logger.lines) {
        count += line.find(needle) != std::string::npos;
    }

    return count;
}

// --- simulator process ---

static const char *simulator_path;

class Simulator
{
public:
    ~Simulator() {kill_hard();}

    void start(const std::vector<std::string> &args, uint16_t fixed_port = 0)
    {
        for (int attempt = 0; attempt < 5; ++attempt) {
            port = fixed_port != 0 ? fixed_port : find_free_port();
            spawn(args);

            if (wait_for("simulator on", 10)) {
                return;
            }

            kill_hard();
            usleep(200000);
        }

        fprintf(stderr, "Could not start the simulator\n");
        exit(2);
    }

    void kill_hard()
    {
        if (pid <= 0) {
            return;
        }

        kill(pid, SIGKILL);
        waitpid(pid, nullptr, 0);
        pid = 0;
        close(in_fd);
        close(out_fd);
    }

    // Async-signal-safe, for crashes and interrupts: The simulator would outlive its console.
    void kill_from_signal_handler() const
    {
        if (pid > 0) {
            kill(pid, SIGKILL);
        }
    }

    void pause() {kill(pid, SIGSTOP);}

    void command(const char *line)
    {
        std::string s = std::string(line) + "\n";

        if (write(in_fd, s.data(), s.size()) != static_cast<ssize_t>(s.size())) {
            check(false, "simulator accepts console command '%s'", line);
        }
    }

    void drain(int wait_ms = 0)
    {
        if (pid <= 0) {
            return;
        }

        pollfd pfd = {out_fd, POLLIN, 0};

        while (poll(&pfd, 1, wait_ms) > 0) {
            char buf[4096];
            const ssize_t length = read(out_fd, buf, sizeof(buf));

            if (length <= 0) {
                return;
            }

            partial.append(buf, static_cast<size_t>(length));
            wait_ms = 0;

            for (size_t end; (end = partial.find('\n')) != std::string::npos; partial.erase(0, end + 1)) {
                lines.push_back(partial.substr(0, end));

                if (lines.back().find("failsafe") == 0 || lines.back().find("phase switch ignored") == 0) {
                    printf("        [%9.3f] simulator: %s\n", seconds(virtual_now), lines.back().c_str());
                }
            }
        }
    }

    size_t count(const std::string &needle)
    {
        size_t result = 0;

        drain();

        for (const std::string &line : lines) {
            result += line.find(needle) != std::string::npos;
        }

        return result;
    }

    // FC06 requests in the --verbose log.
    size_t writes() {return count(" unit 255: 06");}
    size_t reads(uint16_t address)
    {
        char needle[32];
        snprintf(needle, sizeof(needle), " unit 255: 03%04x", address);
        return count(needle);
    }

    // Registers and internal state from the "status" console command.
    std::map<std::string, std::string> status()
    {
        drain();
        const size_t begin = lines.size();
        command("status");
        wait_for("phase cool-down left", 5, begin);

        std::map<std::string, std::string> result;

        for (size_t i = begin; i < lines.size(); ++i) {
            for (const char *separator : {" = ", ": "}) {
                const size_t pos = lines[i].find(separator);

                if (pos != std::string::npos) {
                    result[lines[i].substr(0, pos)] = lines[i].substr(pos + strlen(separator));
                    break;
                }
            }
        }

        return result;
    }

    uint16_t port = 0;

private:
    static uint16_t find_free_port()
    {
        int fd = socket(AF_INET, SOCK_STREAM, 0);
        sockaddr_in addr = {};
        socklen_t length = sizeof(addr);
        addr.sin_family = AF_INET;
        addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        bind(fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr));
        getsockname(fd, reinterpret_cast<sockaddr *>(&addr), &length);
        close(fd);
        return ntohs(addr.sin_port);
    }

    bool wait_for(const char *needle, int timeout_s, size_t begin = 0)
    {
        for (int i = 0; i < timeout_s * 50; ++i) {
            drain(20);

            for (size_t k = begin; k < lines.size(); ++k) {
                if (lines[k].find(needle) != std::string::npos) {
                    return true;
                }
            }

            if (waitpid(pid, nullptr, WNOHANG) == pid) {
                pid = 0;
                close(in_fd);
                close(out_fd);
                return false;
            }
        }

        return false;
    }

    void spawn(const std::vector<std::string> &extra_args)
    {
        std::vector<std::string> args = {"python3", simulator_path, "--verbose", "--port", std::to_string(port)};
        args.insert(args.end(), extra_args.begin(), extra_args.end());

        std::vector<char *> argv;

        for (std::string &arg : args) {
            argv.push_back(arg.data());
        }

        argv.push_back(nullptr);

        int in_pipe[2];
        int out_pipe[2];

        if (pipe(in_pipe) != 0 || pipe(out_pipe) != 0) {
            perror("pipe");
            exit(2);
        }

        lines.clear();
        partial.clear();
        fflush(stdout);
        pid = fork();

        if (pid == 0) {
            dup2(in_pipe[0], STDIN_FILENO);
            dup2(out_pipe[1], STDOUT_FILENO);
            for (int fd = 3; fd < 64; ++fd) {
                close(fd);
            }
            execvp(argv[0], argv.data());
            _exit(127);
        }

        close(in_pipe[0]);
        close(out_pipe[1]);
        in_fd = in_pipe[1];
        out_fd = out_pipe[0];
    }

    pid_t pid = 0;
    int in_fd = -1;
    int out_fd = -1;
    std::string partial;
    std::vector<std::string> lines;
};

// --- fixture ---

static Simulator simulator;
static TFModbusTCPClientPool pool;
static std::unique_ptr<KebaClient> client;

// Slightly above the 100 ms tick interval, because tasks only run if their deadline is strictly in the past.
static constexpr micros_t STEP = 101_ms;

static void step(bool real_time)
{
    if (real_time) {
        usleep(static_cast<useconds_t>(STEP.t));
    }

    virtual_now += STEP;
    task_scheduler.run();
    pool.tick();
    simulator.drain();
}

static void ff(micros_t duration)
{
    for (const micros_t end = virtual_now + duration; virtual_now < end;) {
        step(false);
    }
}

static void rt(micros_t duration)
{
    for (const micros_t end = virtual_now + duration; virtual_now < end;) {
        step(true);
    }
}

template <typename F>
static bool wait_until(F &&condition, micros_t timeout, bool real_time)
{
    for (const micros_t end = virtual_now + timeout; virtual_now < end;) {
        if (condition()) {
            return true;
        }

        step(real_time);
    }

    return condition();
}

static void create_client(keba::Model model)
{
    client = std::make_unique<KebaClient>(static_cast<uint8_t>(0), "Charger 0: ", &pool);
    client->setup("127.0.0.1", simulator.port, 255, model);
}

static bool start_client()
{
    client->start();
    return check(wait_until([]() {return client->has_complete_data();}, 15_s, false), "connects and has complete data");
}

static uint32_t value(KebaValue v)
{
    return client->get_value(v);
}

static std::vector<ShimRequest> writes_to(int address, micros_t since = 0_us)
{
    std::vector<ShimRequest> result;

    for (const ShimRequest &request : shim.requests) {
        if (request.function_code == 6 && (address < 0 || request.address == address) && request.sent_at > since) {
            result.push_back(request);
        }
    }

    return result;
}

static size_t reads_of(uint16_t address)
{
    size_t count = 0;

    for (const ShimRequest &request : shim.requests) {
        count += request.function_code == 3 && request.address == address;
    }

    return count;
}

static void print_writes(size_t max = 12)
{
    const std::vector<ShimRequest> all = writes_to(-1);

    for (size_t i = 0; i < all.size() && i < max; ++i) {
        info("write %zu at %.3f: %u = %u -> %s", i, seconds(all[i].sent_at), all[i].address, all[i].value,
             all[i].done ? get_tf_modbus_tcp_client_transaction_result_name(all[i].result) : "pending");
    }
}

static double min_gap(const std::vector<ShimRequest> &requests)
{
    double gap = 1e9;

    for (size_t i = 1; i < requests.size(); ++i) {
        gap = std::min(gap, seconds(requests[i].sent_at - requests[i - 1].sent_at));
    }

    return gap;
}

static double max_gap(const std::vector<ShimRequest> &requests)
{
    double gap = 0;

    for (size_t i = 1; i < requests.size(); ++i) {
        gap = std::max(gap, seconds(requests[i].sent_at - requests[i - 1].sent_at));
    }

    return gap;
}

static void check_registers(const std::vector<std::pair<KebaValue, const char *>> &registers)
{
    std::map<std::string, std::string> status = simulator.status();

    for (const auto &[v, name] : registers) {
        const std::string actual = std::to_string(value(v));
        check(client->has_value(v) && actual == status[name], "register %s: client %s, simulator %s", name, actual.c_str(), status[name].c_str());
    }
}

// --- required scenarios ---

static void s01_read_only()
{
    simulator.start({"--plugged", "--rfid", "0xD4CD7650"});
    create_client(keba::Model::P30);
    uint32_t callbacks = 0;
    client->set_update_callback([&callbacks]() {++callbacks;});
    client->set_failsafe(30, 0);
    start_client();
    check(client->is_fresh() && client->is_connected(), "is fresh and connected");
    rt(12_s); // Boot time and ramp to 16 A of the simulator
    check_registers({
        {KebaValue::SerialNumber, "1014"}, {KebaValue::Product, "1016"}, {KebaValue::Firmware, "1018"},
        {KebaValue::ChargingState, "1000"}, {KebaValue::CableState, "1004"}, {KebaValue::MaxSupportedCurrent, "1110"},
        {KebaValue::MaxChargingCurrent, "1100"}, {KebaValue::CurrentL1, "1008"}, {KebaValue::RFIDCard, "1500"},
        {KebaValue::PhaseSwitchSource, "1550"}, {KebaValue::PhaseSwitchState, "1552"},
    });

    client->set_current(8000);
    client->set_phases(1);
    const uint32_t cycles = client->get_cycle_count();
    const micros_t begin = virtual_now;
    ff(2_min);
    const double cycle_time = seconds(virtual_now - begin) / (client->get_cycle_count() - cycles);
    check(cycle_time > 0.8 && cycle_time < 1.3, "cycle time is about one second: %.3f s", cycle_time);
    check(callbacks == client->get_cycle_count(), "one update callback per cycle");
    check(client->get_read_error_count() == 0, "no read errors");
    check(simulator.writes() == 0 && writes_to(-1).empty(), "no writes, even after set_current (simulator saw %zu)", simulator.writes());

    double fastest = 1e9;
    std::map<uint16_t, micros_t> last;
    for (const ShimRequest &request : shim.requests) {
        if (last.contains(request.address)) {
            fastest = std::min(fastest, seconds(request.sent_at - last[request.address]));
        }
        last.insert_or_assign(request.address, request.sent_at);
    }
    check(fastest >= 0.5, "no register is read more often than every 0.5 s (fastest %.3f s)", fastest);

    client->stop();
    ff(1_s);
    check(!client->is_connected() && !client->is_fresh(), "stop() disconnects");
    const size_t requests = shim.requests.size();
    ff(30_s);
    check(shim.requests.size() == requests, "no requests after stop()");
    client->start();
    check(wait_until([]() {return client->is_fresh();}, 15_s, false), "start() after stop() works");
}

static void s02_control_without_current()
{
    simulator.start({"--plugged", "--phase-switch"});
    create_client(keba::Model::P30);
    client->set_failsafe(30, 0);
    client->set_control_enabled(true);
    start_client();
    client->set_phases(3);
    ff(3_min);
    check(simulator.writes() == 0 && writes_to(-1).empty(), "no writes without set_current (simulator saw %zu)", simulator.writes());
}

static void s03_control()
{
    simulator.start({"--plugged"});
    create_client(keba::Model::P30);
    client->set_control_enabled(true);
    start_client();

    micros_t requested_at = virtual_now;
    client->set_current(8000);
    rt(10_s);
    std::vector<ShimRequest> writes = writes_to(-1);
    check(writes.size() == 2, "two writes in 10 s: %zu", writes.size());
    check(!writes.empty() && writes[0].address == 5004 && writes[0].value == 8000 && writes[0].sent_at - requested_at < 500_ms, "5004 = 8000 is written promptly");
    check(writes.size() > 1 && writes[1].address == 5014 && writes[1].value == 1, "followed by 5014 = 1");
    check(client->get_written_current() == 8000, "written current is 8000");
    check(value(KebaValue::ChargingState) == 3, "charging, state %u", value(KebaValue::ChargingState));
    check(value(KebaValue::CurrentL1) == 8000 && value(KebaValue::CurrentL3) == 8000, "current ramped to %u mA", value(KebaValue::CurrentL1));

    client->set_current(8500);
    rt(1_s);
    client->set_current(10000);
    rt(7_s);
    writes = writes_to(5004);
    check(writes.size() == 3 && writes.back().value == 10000, "raise to 10000 is written once");
    double gap = writes.size() < 2 ? 0 : seconds(writes.back().sent_at - writes[writes.size() - 2].sent_at);
    check(gap >= 5 && gap < 6, "raise is delayed to %.3f s after the previous write", gap);

    client->set_current(11000);
    requested_at = virtual_now;
    wait_until([]() {return client->get_written_current() == 11000;}, 6_s, true);
    client->set_current(6000);
    requested_at = virtual_now;
    rt(1_s);
    writes = writes_to(5004, requested_at);
    check(writes.size() == 1 && writes[0].value == 6000 && writes[0].sent_at - requested_at < 500_ms, "reduction to 6000 is written immediately");

    client->set_current(0);
    requested_at = virtual_now;
    rt(3_s);
    writes = writes_to(5004, requested_at);
    check(writes.size() == 1 && writes[0].value == 0 && writes[0].sent_at - requested_at < 500_ms, "0 is written immediately");
    // A real P30 keeps charging after 5004 = 0: It has to be disabled as well.
    writes = writes_to(5014, requested_at);
    check(writes.size() == 1 && writes[0].value == 0 && writes[0].sent_at - requested_at < 1_s, "followed by 5014 = 0");
    check(value(KebaValue::ChargingState) == 5, "suspended, state %u", value(KebaValue::ChargingState));
    check(value(KebaValue::MaxChargingCurrent) == 0, "suspended charger reports a limit of %u mA", value(KebaValue::MaxChargingCurrent));

    const micros_t begin = virtual_now;
    ff(5_min);
    writes = writes_to(5004, begin);
    check(min_gap(writes) >= 30 && max_gap(writes) < 31, "keep-alive interval without failsafe: %.3f .. %.3f s", min_gap(writes), max_gap(writes));
    check(writes_to(5014, begin).empty(), "5014 is not written again while suspended");

    client->set_current(7000);
    requested_at = virtual_now;
    rt(8_s);
    writes = writes_to(5014, requested_at);
    check(writes.size() == 1 && writes[0].value == 1, "resuming writes 5014 = 1");
    writes = writes_to(5004, requested_at);
    check(!writes.empty() && writes[0].value == 7000 && writes_to(5014, requested_at)[0].sent_at > writes[0].sent_at, "after the current limit of 7000 was written");
    rt(15_s);
    check(value(KebaValue::ChargingState) == 3, "charging again, state %u", value(KebaValue::ChargingState));
    check(writes_to(-1).size() == simulator.writes(), "simulator saw all %zu writes", simulator.writes());

    // The simulator accepts 0 and 6000..63000 only.
    client->set_current(5999);
    check(client->get_requested_current() == 0, "currents below 6 A suspend");
    client->set_current(65535);
    ff(10_s);
    check(client->get_written_current() == 63000 && client->get_write_error_count() == 0, "limited to 63 A");
}

static void s04_keepalive()
{
    simulator.start({"--plugged"});
    create_client(keba::Model::P30);
    client->set_failsafe(30, 0);
    client->set_control_enabled(true);
    start_client();
    client->set_current(8000);
    ff(2_min);
    std::vector<ShimRequest> all = writes_to(-1);
    print_writes(4);
    check(all.size() > 3 && all[0].address == 5004 && all[1].address == 5014 && all[2].address == 5016 && all[2].value == 0
          && all[3].address == 5018 && all[3].value == 30, "order: 5004, 5014, 5016, 5018");
    check(writes_to(5016).size() == 1 && writes_to(5018).size() == 1, "failsafe is configured once");
    std::vector<ShimRequest> writes = writes_to(5004);
    check(min_gap(writes) >= 10 && max_gap(writes) < 11, "keep-alive interval for a 30 s timeout: %.3f .. %.3f s", min_gap(writes), max_gap(writes));
    info("%.1f writes of 5004 per minute", static_cast<double>(writes.size()) / 2);

    // Shorter timeout in real time, so that the watchdog of the simulator is actually exercised.
    client->set_failsafe(9, 6000);
    const micros_t begin = virtual_now;
    rt(40_s);
    writes = writes_to(5004, begin);
    check(writes_to(5018, begin).size() == 1 && writes_to(5018, begin)[0].value >= 9, "new failsafe timeout is written");
    check(min_gap(writes) >= 5 && max_gap(writes) < 5.5, "keep-alive interval for a 9 s timeout: %.3f .. %.3f s", min_gap(writes), max_gap(writes));
    check(simulator.count("failsafe: timeout") == 0, "simulator never enters failsafe within 40 s of real time");
}

static void s05_p40()
{
    simulator.start({"--model", "p40", "--plugged", "--phase-switch"});
    create_client(keba::Model::P40);
    client->set_control_enabled(true);
    start_client();
    check(client->phase_switch_supported() && client->get_phases() == 3 && value(KebaValue::PhaseSwitchState) == 3, "three-phase: state 3");
    check(client->has_value(KebaValue::FastChargingState) && reads_of(1200) > 0 && simulator.reads(1200) > 0, "1200 is polled");
    client->set_current(40000);
    ff(1_s);
    check(client->get_written_current() == 32000, "limited to 32 A");
    client->set_phases(1);
    check(wait_until([]() {return client->is_switching_phases();}, 2_s, true), "phase switch is pending");
    check(wait_until([]() {return !client->is_switching_phases();}, 15_s, true) && client->get_phases() == 1 && value(KebaValue::PhaseSwitchState) == 1, "single-phase: state 1");
    ff(1_min);
    check(writes_to(5014).empty() && client->get_write_error_count() == 0, "no 5014 write, no write errors");
    check(writes_to(5052).size() == 1 && writes_to(5052)[0].value == 0, "5052 = 0 is written once");

    // P30 does not poll 1200.
    client.reset();
    simulator.kill_hard();
    simulator.start({"--plugged"});
    shim.requests.clear();
    create_client(keba::Model::P30);
    start_client();
    ff(1_min);
    check(reads_of(1200) == 0 && simulator.reads(1200) == 0, "P30: 1200 is not polled");
}

static void s06_unsupported_register()
{
    // A client configured for the P40 polls 1200, which the P30 simulator rejects with "illegal data address".
    simulator.start({"--plugged"});
    create_client(keba::Model::P40);
    start_client();
    ff(2_min);
    check(!client->has_value(KebaValue::FastChargingState), "1200 has no value");
    check(reads_of(1200) == 1 && simulator.reads(1200) == 1, "1200 is read once (%zu)", simulator.reads(1200));
    check(client->is_fresh() && client->get_cycle_count() > 90, "cycles complete (%u)", client->get_cycle_count());
    check(client->get_read_error_count() == 0, "not counted as read error");
    check(log_count("does not look like the configured charger model") == 1, "wrong model is reported once");
}

static void s07_phase_switch()
{
    simulator.start({"--plugged", "--phase-switch", "--phase-cooldown", "20"});
    create_client(keba::Model::P30);
    client->set_control_enabled(true);
    start_client();
    check(client->phase_switch_supported() && client->get_phases() == 1 && client->can_switch_phases_now(), "supported, single-phase, can switch");
    client->set_current(8000);
    rt(6_s);
    client->set_phases(3);
    check(wait_until([]() {return client->is_switching_phases();}, 1_s, true), "is_switching_phases() after the request");
    // The charge manager must not see the charger as stuck on its phases while it switches.
    check(client->can_switch_phases_now(), "still reports \"can switch\" while switching");
    const bool done = wait_until([]() {return !client->is_switching_phases();}, 20_s, true);
    const micros_t first = writes_to(5052).empty() ? 0_us : writes_to(5052)[0].sent_at;
    check(done && client->get_phases() == 3 && value(KebaValue::PhaseSwitchState) == 1, "switched to three phases after %.1f s", seconds(virtual_now - first));
    check(writes_to(5052).size() == 1 && writes_to(5052)[0].value == 1, "5052 = 1 is written once");
    rt(1_s);
    check(writes_to(5014).size() == 2, "5014 is written again after the switch");
    check(!client->can_switch_phases_now(), "can't switch during the cool-down");
    client->set_phases(1);
    rt(20_s); // Cool-down of the simulator
    ff(4_min);
    check(writes_to(5052).size() == 1 && !client->can_switch_phases_now(), "second request is not written during the cool-down");
    wait_until([]() {return writes_to(5052).size() > 1;}, 2_min, false);
    const double gap = max_gap(writes_to(5052));
    check(writes_to(5052).size() == 2 && gap >= 310 && gap < 312, "second request is written after %.1f s", gap);
    check(wait_until([]() {return !client->is_switching_phases();}, 20_s, true) && client->get_phases() == 1, "switched back to one phase");
    check(simulator.count("phase switch ignored") == 0, "simulator ignored no request");
}

static void s08a_readonly_deny()
{
    simulator.start({"--plugged", "--readonly", "deny"});
    create_client(keba::Model::P30);
    client->set_failsafe(30, 0);
    client->set_control_enabled(true);
    start_client();
    client->set_current(8000);
    const uint32_t cycles = client->get_cycle_count();
    const size_t log_lines = logger.lines.size();
    ff(5_min);
    const std::vector<ShimRequest> writes = writes_to(-1);
    const double per_minute = static_cast<double>(simulator.writes()) / 5;
    check(client->is_fresh() && client->get_cycle_count() - cycles > 240, "keeps polling: %u cycles in 5 min", client->get_cycle_count() - cycles);
    check(client->get_write_error_count() == writes.size() && !writes.empty(), "write errors: %u", client->get_write_error_count());
    check(per_minute <= 12.5, "write attempts per minute: %.1f", per_minute);
    check(writes_to(5004).size() == writes.size(), "nothing but 5004 is tried");
    check(client->get_written_current() == UINT16_MAX, "no current is reported as written");
    check(shim.connects == 1, "no reconnects");
    info("%.1f event log lines per minute", static_cast<double>(logger.lines.size() - log_lines) / 5);
}

static void s08b_readonly_ignore()
{
    simulator.start({"--plugged", "--readonly", "ignore"});
    create_client(keba::Model::P30);
    client->set_control_enabled(true);
    start_client();
    client->set_current(8000);
    ff(5_min);
    check(client->is_fresh() && client->get_write_error_count() == 0, "keeps running without write errors");
    check(client->get_written_current() == 8000, "current is considered as written");
    info("writes per minute: %.1f", static_cast<double>(simulator.writes()) / 5);
    info("written %u mA, but the charger still reports a limit of %u mA in 1100, and nothing notices",
         client->get_written_current(), value(KebaValue::MaxChargingCurrent));
}

static void s09_connection_loss()
{
    const std::vector<std::string> args = {"--plugged"};
    simulator.start(args);
    create_client(keba::Model::P30);
    client->set_control_enabled(true);
    start_client();
    client->set_current(8000);
    rt(5_s);
    const uint16_t port = simulator.port;
    const micros_t lost_at = virtual_now;
    simulator.kill_hard();
    check(wait_until([]() {return !client->is_fresh();}, 11_s, false), "not fresh %.1f s after the connection loss", seconds(virtual_now - lost_at));
    check(!client->is_connected(), "not connected");
    ff(1_min);
    check(!client->is_connected() && !client->has_complete_data(), "still not connected after 1 min");

    std::vector<std::string> restart_args = args;
    restart_args.insert(restart_args.end(), {"--serial", "4711"});
    simulator.start(restart_args, port);
    const micros_t restarted_at = virtual_now;
    check(wait_until([]() {return client->is_fresh();}, 30_s, false), "fresh again after %.1f s", seconds(virtual_now - restarted_at));
    check(value(KebaValue::SerialNumber) == 4711, "static values are read again");
    const std::vector<ShimRequest> writes = writes_to(-1, restarted_at);
    check(writes.size() == 2 && writes[0].address == 5004 && writes[0].value == 8000 && writes[1].address == 5014, "current limit and enable are written again");
    rt(4_s);
    check(client->is_fresh() && value(KebaValue::ChargingState) == 3, "charging again, state %u", value(KebaValue::ChargingState));
}

static void s10_timeouts()
{
    simulator.start({"--plugged"});
    create_client(keba::Model::P30);
    client->set_control_enabled(true);
    start_client();
    client->set_current(8000);
    ff(5_s);

    shim.faults = {{-1, 4, true, Result::Success}};
    ff(12_s);
    check(client->is_connected() && shim.forced_releases == 0 && client->get_read_error_count() == 4, "4 timeouts are tolerated");
    check(wait_until([]() {return client->is_fresh();}, 5_s, false), "fresh again");

    shim.faults = {{-1, 5, true, Result::Success}};
    const micros_t begin = virtual_now;
    check(wait_until([]() {return shim.forced_releases == 1;}, 15_s, false), "force_reconnect after 5 timeouts, %.1f s", seconds(virtual_now - begin));
    check(!client->is_connected(), "not connected");
    check(wait_until([]() {return client->is_fresh();}, 15_s, false), "fresh again %.1f s after the first timeout", seconds(virtual_now - begin));
    ff(1_min);
    check(client->is_fresh() && shim.connects == 2, "exactly one reconnect");
}

// --- probes for suspected defects ---

static void d1_reconnect_after_hang()
{
    // The charger hangs (no responses) and then reboots, so that the peer closes the connection while the fifth
    // request in a row is pending.
    simulator.start({"--plugged"});
    create_client(keba::Model::P30);
    start_client();
    const uint16_t port = simulator.port;
    simulator.pause();
    wait_until([]() {return client->get_read_error_count() >= 4;}, 20_s, false);
    ff(500_ms);
    simulator.kill_hard();
    ff(1_s);
    simulator.start({"--plugged"}, port);
    const bool recovered = wait_until([]() {return client->is_fresh();}, 10_min, false);
    check(recovered, "reconnects within 10 min after hang + connection loss (%zu scheduled tasks left, %u connects)", task_scheduler.task_count(), shim.connects);
}

static void d2_first_cycle_error()
{
    simulator.start({"--plugged"});
    create_client(keba::Model::P30);
    shim.faults = {{1014, 1, true, Result::Success}};
    start_client();
    const micros_t begin = virtual_now;
    check(client->has_value(KebaValue::SerialNumber), "complete data includes the serial number after one lost response (value %u)", value(KebaValue::SerialNumber));
    wait_until([]() {return client->has_value(KebaValue::SerialNumber);}, 10_min, false);
    info("serial number was missing for %.0f s with has_complete_data() = true", seconds(virtual_now - begin));
}

static void d3_enable_busy()
{
    simulator.start({"--plugged"});
    create_client(keba::Model::P30);
    client->set_control_enabled(true);
    start_client();
    shim.faults = {{5014, UINT32_MAX, false, Result::ModbusServerDeviceBusy}};
    client->set_current(8000);
    const uint32_t cycles = client->get_cycle_count();
    const micros_t begin = virtual_now;
    ff(5_min);
    const double per_minute = static_cast<double>(writes_to(5014, begin).size()) / 5;
    check(per_minute <= 12.5, "5014 attempts per minute if it fails with \"busy\": %.1f", per_minute);
    check(client->get_cycle_count() - cycles > 200, "polling continues: %u cycles in 5 min", client->get_cycle_count() - cycles);
    check(shim.forced_releases == 0, "no forced reconnects: %u in 5 min", shim.forced_releases);
}

static void d4_lost_write_response()
{
    simulator.start({"--plugged"});
    create_client(keba::Model::P30);
    client->set_control_enabled(true);
    start_client();
    client->set_current(8000);
    ff(6_s);
    shim.faults = {{5004, 1, true, Result::Success}};
    client->set_current(16000); // Is applied by the charger, but the response gets lost.
    ff(1_s);
    client->set_current(8000);
    const micros_t begin = virtual_now;
    check(simulator.status()["user_current"] == "16000", "charger applied the write whose response got lost");
    double corrected = -1;

    for (int i = 0; i < 60 && corrected < 0; ++i) {
        ff(1_s);

        if (simulator.status()["user_current"] == "8000") {
            corrected = seconds(virtual_now - begin);
        }
    }

    check(corrected >= 0 && corrected <= 8, "charger is back to 8 A after %.0f s (written_current claimed %u)", corrected, client->get_written_current());
}

static void d5_failsafe_minimum()
{
    simulator.start({"--plugged"});
    create_client(keba::Model::P30);
    client->set_failsafe(5, 0);
    client->set_control_enabled(true);
    start_client();
    client->set_current(8000);
    const micros_t begin = virtual_now;
    rt(25_s);
    info("keep-alive interval %.3f .. %.3f s", min_gap(writes_to(5004, begin)), max_gap(writes_to(5004, begin)));
    check(simulator.count("failsafe: timeout") == 0, "no failsafe with the minimum timeout of 5 s: entered %zu times in 25 s", simulator.count("failsafe: timeout"));
}

static void d6_phase_request_reverted()
{
    simulator.start({"--plugged", "--phase-switch", "--phase-cooldown", "20"});
    create_client(keba::Model::P30);
    client->set_control_enabled(true);
    start_client();
    client->set_current(8000);
    rt(3_s);
    client->set_phases(3);
    wait_until([]() {return client->is_switching_phases();}, 1_s, true);
    client->set_phases(1); // Changed its mind while the charger is still switching to three phases.
    bool consistent = true;

    wait_until([&consistent]() {
        const std::string target = simulator.status()["switch_target"];
        consistent = consistent && (target == "None" || client->is_switching_phases());
        return target == "None";
    }, 10_s, true);

    check(consistent, "is_switching_phases() stays true while the charger is switching, even if the request is reverted");
}

static void d7_cooldown_unknown_after_restart()
{
    // The charger was switched shortly before this client was started: Its cool-down is still running.
    simulator.start({"--plugged", "--phase-switch", "--phase-cooldown", "20", "--phase-cooldown-remaining", "32"});
    create_client(keba::Model::P30);
    client->set_control_enabled(true);
    start_client();
    client->set_current(8000);
    rt(3_s);
    client->set_phases(3);
    check(wait_until([]() {return client->is_switching_phases();}, 1_s, true), "request is written");
    check(wait_until([]() {return !client->is_switching_phases();}, 30_s, true), "gives up waiting for the switch");
    check(client->get_phases() == 1 && simulator.count("phase switch ignored") == 1, "charger ignored the request");
    check(!client->can_switch_phases_now(), "can't switch until the cool-down has elapsed");
    check(writes_to(5052).size() == 1, "request is not repeated right away");
    rt(8_s); // Rest of the cool-down of the simulator
    wait_until([]() {return writes_to(5052).size() > 1;}, 6_min, false);
    const double gap = max_gap(writes_to(5052));
    check(writes_to(5052).size() == 2 && gap >= 310 && gap < 312, "request is repeated after %.1f s", gap);
    check(wait_until([]() {return !client->is_switching_phases();}, 20_s, true) && client->get_phases() == 3, "switched to three phases");
}

static const struct {
    const char *name;
    const char *description;
    void (*fn)();
} scenarios[] = {
    {"s01", "Read-only: control disabled", s01_read_only},
    {"s02", "Control enabled, no current requested", s02_control_without_current},
    {"s03", "Control: current limit, enable, rate limit", s03_control},
    {"s04", "Failsafe configuration and keep-alive", s04_keepalive},
    {"s05", "P40", s05_p40},
    {"s06", "Unsupported register", s06_unsupported_register},
    {"s07", "Phase switching", s07_phase_switch},
    {"s08a", "Read-only proxy: writes are denied", s08a_readonly_deny},
    {"s08b", "Read-only proxy: writes are ignored", s08b_readonly_ignore},
    {"s09", "Connection loss", s09_connection_loss},
    {"s10", "Timeouts", s10_timeouts},
    {"d1", "Probe: connection loss right after 4 timeouts", d1_reconnect_after_hang},
    {"d2", "Probe: lost response in the first cycle", d2_first_cycle_error},
    {"d3", "Probe: enable register answers busy", d3_enable_busy},
    {"d4", "Probe: response to a current write gets lost", d4_lost_write_response},
    {"d5", "Probe: minimum failsafe timeout", d5_failsafe_minimum},
    {"d6", "Probe: phase request reverted while switching", d6_phase_request_reverted},
    {"d7", "Probe: cool-down of the charger still running at start", d7_cooldown_unknown_after_restart},
};

int main(int argc, char **argv)
{
    if (argc == 2 && strcmp(argv[1], "--list") == 0) {
        for (const auto &scenario : scenarios) {
            printf("%s\n", scenario.name);
        }

        return 0;
    }

    if (argc != 3) {
        fprintf(stderr, "Usage: %s --list | <keba_simulator.py> <scenario>\n", argv[0]);
        return 2;
    }

    signal(SIGPIPE, SIG_IGN);

    for (int signal_number : {SIGABRT, SIGSEGV, SIGBUS, SIGINT, SIGTERM}) {
        signal(signal_number, [](int caught) {
            simulator.kill_from_signal_handler();
            signal(caught, SIG_DFL);
            raise(caught);
        });
    }

    setvbuf(stdout, nullptr, _IOLBF, 0);
    simulator_path = argv[1];

    for (const auto &scenario : scenarios) {
        if (strcmp(scenario.name, argv[2]) != 0) {
            continue;
        }

        printf("=== %s: %s\n", scenario.name, scenario.description);
        scenario.fn();
        check(shim.reentrancy_violations == 0, "pool is never used from inside a callback");
        client.reset();
        simulator.kill_hard();
        printf("RESULT %s %s: %s\n", failures == 0 ? "PASS" : "FAIL", scenario.name, scenario.description);
        return failures == 0 ? 0 : 1;
    }

    fprintf(stderr, "Unknown scenario %s\n", argv[2]);
    return 2;
}
