#!/bin/bash
# Builds KebaClient (unmodified) for the host and runs it against keba_simulator.py.
#
#   ./run.sh [scenario...]     default: all scenarios, in parallel
#
# BUILD_DIR overrides the build directory, which must be outside of the repository.
# KEBA_SOURCES overrides the directory of keba_client.* and keba_protocol.*, to try out changes.
# TFTOOLS overrides the path of the TFTools library (default: the copy fetched by PlatformIO, read only).

set -eu

here=$(cd "$(dirname "$0")" && pwd)
module=$(cd "$here/../.." && pwd)
software=$(cd "$module/../../.." && pwd)
build=${BUILD_DIR:-${TMPDIR:-/tmp}/keba_hosttest}
sources=${KEBA_SOURCES:-$module}

tftools=${TFTOOLS:-}

if [ -z "$tftools" ]; then
    for candidate in "$software"/.pio/libdeps/*/TFTools/src; do
        [ -f "$candidate/TFTools/Micros.h" ] && tftools=$candidate && break
    done
fi

[ -n "$tftools" ] || { echo "TFTools not found, set TFTOOLS=<TFTools>/src" >&2; exit 2; }

# The sources are compiled from a copy: next to the originals, "generated/module_dependencies.h"
# would resolve to the firmware header instead of the shim.
mkdir -p "$build/src/modules/network_lib" "$build/log"
cp "$sources"/keba_client.{h,cpp} "$sources"/keba_protocol.{h,cpp} "$build/src/"
cp "$software"/src/modules/network_lib/generic_tcp_client_pool_connector.{h,cpp} "$build/src/modules/network_lib/"

c++ -std=c++20 -Wall -Wextra -g -O1 -fsanitize=address,undefined -fno-sanitize-recover=undefined \
    -I "$here/shim" -I "$build/src" -isystem "$tftools" \
    "$build/src/keba_client.cpp" "$build/src/keba_protocol.cpp" \
    "$build/src/modules/network_lib/generic_tcp_client_pool_connector.cpp" \
    "$tftools/TFTools/Micros.cpp" "$here/shim/shim.cpp" "$here/test_keba_client.cpp" \
    -o "$build/test_keba_client"

if [ $# -gt 0 ]; then
    scenarios=$*
else
    scenarios=$("$build/test_keba_client" --list)
fi

pids=()
trap 'kill "${pids[@]}" 2>/dev/null; exit 130' INT TERM

for scenario in $scenarios; do
    "$build/test_keba_client" "$module/tests/keba_simulator.py" "$scenario" > "$build/log/$scenario.log" 2>&1 &
    pids+=($!)
done

failed=0

for pid in "${pids[@]}"; do
    wait "$pid" || failed=$((failed + 1))
done

for scenario in $scenarios; do
    cat "$build/log/$scenario.log"
    echo
done

echo "=== Summary"

for scenario in $scenarios; do
    grep '^RESULT' "$build/log/$scenario.log" | sed 's/^RESULT //' || echo "FAIL $scenario: crashed, see $build/log/$scenario.log"
done

echo "$failed scenario(s) failed"
[ "$failed" -eq 0 ]
