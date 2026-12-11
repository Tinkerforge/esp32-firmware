/* esp32-firmware
 * Copyright (C) 2024 Mattias Schäffersmann <mattias@tinkerforge.com>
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

#include "backtrace.h"

#include <stdint.h>
#include <string.h>
#include "esp_debug_helpers.h"
#include "esp_memory_utils.h"
#include "freertos/projdefs.h"
#include "freertos/portable.h"
#include <xtensa_context.h>
#include "esp_cpu_utils.h"
#include "header_logger.h"
#include "tools/printf.h"

#include "gcc_warnings.h"

size_t strn_backtrace(char *strn, size_t remaining, unsigned skip_frames)
{
    size_t total_written = 0;

    esp_backtrace_frame_t frame;
    frame.exc_frame = nullptr; // Unused

    esp_backtrace_get_start(&(frame.pc), &(frame.sp), &(frame.next_pc));

    bool corrupt = !esp_stack_ptr_is_sane(frame.sp) || !esp_ptr_executable(reinterpret_cast<void *>(esp_cpu_process_stack_pc(frame.pc)));

    if (remaining >= 23) {
        for (;;) {
            if (skip_frames > 0) {
                skip_frames--;
            } else {
                size_t written = snprintf_u(strn + total_written, remaining, "0x%08lx:0x%08lx ", esp_cpu_process_stack_pc(frame.pc), frame.sp);
                if (written == 0) {
                    return total_written;
                }
                total_written += written;
                remaining -= written;
            }

            if (frame.next_pc == 0 || corrupt || remaining < 23) {
                break;
            }

            if (!esp_backtrace_get_next_frame(&frame)) {
                corrupt = true;
            }
        }
    }

    const char *fin;
    if (corrupt) {
        fin = "|<-CRPT";
    } else if (frame.next_pc != 0) {
        fin = "|<-CONT";
    } else {
        fin = NULL;
    }

    if (fin) {
        size_t required = strlen(fin) + 1;
        if (remaining < required) {
            size_t missing = required - remaining;
            if (total_written >= missing) {
                total_written -= missing;
                remaining = required;
            } else {
                remaining += total_written;
                total_written = 0;
            }
        }
        total_written += snprintf_u(strn + total_written, remaining, "%s", fin);
    }

    return total_written;
}

void console_backtrace(unsigned skip_frames)
{
    char backtrace_buf[384];
    strn_backtrace(backtrace_buf, sizeof(backtrace_buf), skip_frames + 1);
    puts(backtrace_buf);
}

void event_log_backtrace(unsigned skip_frames)
{
    char backtrace_buf[224];
    strn_backtrace(backtrace_buf, sizeof(backtrace_buf), skip_frames + 1);
    header_printfln("[backtrace]", "%s", backtrace_buf);
}
