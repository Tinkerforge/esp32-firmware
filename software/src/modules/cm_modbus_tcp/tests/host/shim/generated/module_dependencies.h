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

// Replaces the generated header: task_scheduler and logger for the host build.
#pragma once

#include <functional>
#include <stdint.h>
#include <stdio.h>
#include <string>
#include <type_traits>
#include <vector>

#include "TFTools/Micros.h"
#include "tools.h"

// Same semantics as the real scheduler: Tasks run if their deadline is strictly in the past,
// fixed delay tasks are rescheduled relative to the end of their execution.
class TaskScheduler
{
public:
    uint64_t scheduleOnce(std::function<void()> &&fn, millis_t delay = 0_ms) {return add(std::move(fn), delay, 0_ms, true);}
    uint64_t scheduleWithFixedDelay(std::function<void()> &&fn, millis_t first_delay, millis_t delay) {return add(std::move(fn), first_delay, delay, false);}
    void cancel(uint64_t task_id);

    // Runs every task that is due.
    void run();

    size_t task_count() const {return tasks.size();}

private:
    struct Task {
        uint64_t id;
        micros_t deadline;
        micros_t delay;
        bool once;
        std::function<void()> fn;
    };

    uint64_t add(std::function<void()> &&fn, micros_t first_delay, micros_t delay, bool once);

    std::vector<Task> tasks;
    uint64_t last_id = 0;
    uint64_t current_id = 0;
    bool current_cancelled = false;
};

class EventLog
{
public:
    // All integers are widened, because uint32_t is unsigned long on the ESP32 but not on the host.
    template <typename... Args>
    void printfln_prefixed(const char * /*prefix*/, size_t /*prefix_len*/, const char *fmt, Args... args)
    {
        char buf[512];

        if constexpr (sizeof...(args) == 0) {
            snprintf(buf, sizeof(buf), "%s", fmt);
        }
        else {
            snprintf(buf, sizeof(buf), fmt, widen(args)...);
        }

        write(buf);
    }

    void write(const char *message);

    std::vector<std::string> lines;

private:
    template <typename T>
    static auto widen(T value)
    {
        if constexpr (std::is_integral_v<T> && std::is_unsigned_v<T>) {
            return static_cast<unsigned long>(value);
        }
        else if constexpr (std::is_integral_v<T>) {
            return static_cast<long>(value);
        }
        else {
            return value;
        }
    }
};

extern TaskScheduler task_scheduler;
extern EventLog logger;
