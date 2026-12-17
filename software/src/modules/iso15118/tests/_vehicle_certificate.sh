#!/bin/bash
set -eu
cd "$(dirname "$0")"
BUILD=$(mktemp -d "${TMPDIR:-/tmp}/iso15118-vehicle.XXXXXXXX")
trap 'if [ "${KEEP_BUILD:-0}" = 1 ]; then printf "%s\n" "$BUILD"; else rm -rf -- "$BUILD"; fi' EXIT
if [ -n "${MBEDTLS_SRC:-}" ]; then
    cp -r "$MBEDTLS_SRC" "$BUILD/mbedtls"
else
    git clone --quiet --depth 1 --branch v3.6.7 --recurse-submodules --shallow-submodules \
        https://github.com/Mbed-TLS/mbedtls "$BUILD/mbedtls"
fi
COMMON_ROOT=$(realpath ../../../../patches/lib-builder/esp-idf/components/mbedtls/mbedtls)
PATCH_ROOT=$(realpath ../../../../patches/lib-builder-secure/esp-idf/components/mbedtls/mbedtls)
patch -s -d "$BUILD/mbedtls" -p1 -F0 --forward < "$COMMON_ROOT/0006-Add-support-for-migrated-cross-signed-root-certifica.patch"
patch -s -d "$BUILD/mbedtls/include" -p0 --forward < "$PATCH_ROOT/include/mbedtls/0009-Add-Ed448-PK-headers.rawpatch"
git -C "$BUILD/mbedtls" apply "$PATCH_ROOT/0007-Expose-TLS-1.3-server-certificate-authorities-hooks.patch"
git -C "$BUILD/mbedtls" apply --ignore-space-change "$PATCH_ROOT/0008-Fix-TLS-1.3-server-rejection-alert-keys.patch"
python3 "$BUILD/mbedtls/scripts/config.py" unset MBEDTLS_HAVE_TIME_DATE
make -C "$BUILD/mbedtls" clean > /dev/null
make -C "$BUILD/mbedtls" lib -j"$(nproc)" > /dev/null
g++ -Wall -Wextra -Werror -std=c++17 -I "$BUILD/mbedtls/include" -I ../../.. \
    -x c++ _certificate_time.cpp.inc -o "$BUILD/certificate-time"
"$BUILD/certificate-time"
# The host has no credential provider for the post-handshake handoff.
python3 - "$BUILD/verification.inc" <<'PY'
from pathlib import Path
import sys
text = Path('../isotls/isotls_verification.cpp').read_text()
text = '\n'.join(line for line in text.splitlines() if not line.startswith('#include'))
start = text.index('void ISOTLS::hand_off_vehicle_chain()')
end = text.index('void ISOTLS::verify_intermediate_certs()', start)
text = text[:start] + text[end:]
Path(sys.argv[1]).write_text(text)
PY
g++ -Wall -Wextra -Werror -std=c++17 -O1 -g \
    -I "$BUILD/mbedtls/include" -I ../isotls -I ../../.. -I "$BUILD" \
    -o "$BUILD/server" -x c++ _vehicle_certificate_server.cpp.inc ../isotls/vehicle_certificate.cpp -x none \
    "$BUILD/mbedtls/library/libmbedtls.a" "$BUILD/mbedtls/library/libmbedx509.a" "$BUILD/mbedtls/library/libmbedcrypto.a"
python3 _vehicle_certificate.py "$BUILD/server"
VEHICLE_BACKPRESSURE=1 python3 _vehicle_certificate.py "$BUILD/server"
python3 _pe_tls.py "$BUILD"
