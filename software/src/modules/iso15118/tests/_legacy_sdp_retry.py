#!/usr/bin/env python3
"""Test the firmware setup timer at both observed Cupra Born timings, without sleeping."""

from pathlib import Path
import subprocess
import tempfile


MODULE = Path(__file__).resolve().parents[1]
TOOLS = MODULE.parents[2] / '.pio/libdeps/warp4/TFTools/src'


def section(file, start, end):
    text = (MODULE / file).read_text()
    pos = text.index(start)
    return text[pos:text.index(end, pos)]


def main():
    fields = section('iso15118.h', '    micros_t communication_setup_deadline', '    void begin_reslac_for_nonegotiation')
    retry = section('iso15118.cpp', 'void ISO15118::allow_legacy_sdp_retry()', 'void ISO15118::state_machines_loop()')
    arm = section('slac.cpp', '    if (state != SLACState::WaitForSDP) {', '    if (state == SLACState::WaitForSDP) {')
    sap = section('common.cpp', '    iso15118.communication_setup_deadline = 0_us', '    iso15118.refresh_evseid()')
    source = f'''
#include <cassert>
#include <TFTools/Micros.h>
static micros_t now = 0_us;
micros_t now_us() {{ return now; }}
enum class SLACState {{ WaitForSDP, WaitForSlacMatch }};
struct ISO15118 {{
    {fields}
    void trace(const char *, ...) {{}}
}} iso15118;
{retry}
void match(SLACState state = SLACState::WaitForSlacMatch) {{ {arm} }}
void negotiate() {{ {sap} }}
''' + '''
int main()
{
    auto &deadline = iso15118.communication_setup_deadline;
    auto reject = [](micros_t time) { now = time; iso15118.allow_legacy_sdp_retry(); };
    reject(1_s);
    assert(deadline == 0_us);
    now = 100_s;
    match();
    reject(108717_ms);
    assert(deadline == 133717_ms);
    now = 129168_ms;
    assert(!deadline_elapsed(deadline));
    negotiate();
    reject(130_s);
    assert(deadline == 0_us);

    now = 200_s;
    match();
    reject(216090_ms);
    reject(229_s);
    match(SLACState::WaitForSDP);
    assert(deadline == 241090_ms);
    now = 236541_ms; // second capture plus the first capture's retry interval
    assert(!deadline_elapsed(deadline));
    now = 241091_ms;
    assert(deadline_elapsed(deadline));

    now = 300_s;
    match();
    reject(302_s); // never shorten the original timer or allow a second extension
    reject(329_s);
    assert(deadline == 330_s);
    now = 400_s;
    match();
    reject(430_s); // expired
    assert(deadline == 430_s);
    now = 500_s;
    match();
    reject(529999_ms);
    reject(550_s);
    assert(deadline == 554999_ms);
}
'''
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / 'retry'
        subprocess.run(['g++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', TOOLS,
                        '-o', binary, TOOLS / 'TFTools/Micros.cpp', '-x', 'c++', '-'], input=source, text=True, check=True)
        subprocess.run([binary], check=True)
    print('PASS legacy SDP retry timing, cancellation and bounds')


if __name__ == '__main__':
    main()
