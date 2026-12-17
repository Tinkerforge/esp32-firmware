# ISO 15118 tests

These suites run ISO 15118 tests against a WARP4 through the firmware debug
mode. Debug mode uses Ethernet for SDP and V2G communication, so these tests do
not cover PLC, SLAC or CP behavior.

## Prerequisites

* Java for the EcoG EXI codec, OpenSSL, GCC
* IPv6 link-local multicast connectivity to the WARP4
* A generated development PKI in `../tools/certs/output`
* `warp4_dev` with the matching development certificates for the simulator and
  TLS device suites. Keep the key server URL empty. The OEM import suite also
  requires an empty OEM root store.

The device suites preserve the initial configuration instead of performing a
factory reset. The legacy fallback suite uses a PE test charger as described below.

## PE-only TLS on the host

From `software/`, run `uv run --locked --group tests python test_runner/test_runner.py 'iso15118/host_tls/*'`.
The ClientHello parser, certificate profiles and vehicle certificate policy tests
run without a charger or a development PKI. The named group test skips if the
ISO 15118-2 or -20 development PKI is missing. The fragment length test only
needs the ISO 15118-20 development PKI. Generate both with
`../tools/certs/generate_certs.sh` from this directory.

Run `bash _vehicle_certificate.sh` from this directory with Python, cryptography,
GCC and IPv6 loopback. Set `MBEDTLS_SRC` to a clean Mbed TLS 3.6.7 checkout
with submodules to avoid cloning it. `KEEP_BUILD=1` prints the retained build
directory for reruns with `python3 _pe_tls.py <build-directory>`.

The PE test generates separate vehicle and charger PKIs. It compiles the key
store provider and ISOTLS with host adapters for flash, the clock and the RTOS.
It uses the EV simulator's client context, checks mutual TLS and exchanges
application data. Host Mbed TLS also verifies signatures itself. The test checks
that the V2G server issues no session tickets. Use `evsim.py` on a test charger for
an AC session and timing. Its test PKI needs `vehicleCertChain.pem` and
`vehicleLeaf.key` from `generate_vehicle_certs.py`. The charger must trust the
matching OEM test root and the simulator must trust the charger's test root.

## Legacy fallback on a private-use test charger

After building `warp4`, run `python3 _legacy_sdp_retry.py` on the host for the
setup timer, both observed Born timings and the one-shot limit. The PE-only TLS
test above checks that only the TLS 1.2 mismatch signals a legacy retry.

Run `legacy_soc.py` with ISO 15118-20 already enabled, the PE provider selected
and default experimental options. It uses plaintext SDP like a legacy EV retry,
checks the DC-only offer, 47% SoC, shutdown and IEC handoff for ISO 15118-2 and
DIN 70121, and covers immediate termination and disabled SoC reading. When both
protocols are offered, it expects ISO 15118-2 regardless of EV priority or list
order. It uses the charger trace for the handoff. Confirm actual PWM and power
on a real EVSE.
