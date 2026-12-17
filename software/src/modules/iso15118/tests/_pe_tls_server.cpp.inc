// Stand-ins for flash, the RTOS and the monotonic clock. Use stock Mbed TLS
// signature verification in addition to the firmware verification worker.
#include <algorithm>
#include <cstdint>
#include <cstdarg>
#include <cstring>
#include <cstdio>
#include <fstream>
#include <netinet/in.h>
#include <unistd.h>
#include <signal.h>
#include <mbedtls/ssl.h>
#include <mbedtls/net_sockets.h>
#include <mbedtls/oid.h>
#include <mbedtls/error.h>
#include <mbedtls/sha1.h>
#include <mbedtls/pem.h>
#include <mbedtls/entropy.h>
#include <mbedtls/ctr_drbg.h>
#include <mbedtls/platform_util.h>
#include "../pe_credential_provider.h"
#include "vehicle_certificate.h"
#include "tools/certificate_time.h"
#include "rtos.inc"

using StaticSemaphore_t = int;
using SemaphoreHandle_t = void *;
using QueueHandle_t = void *;
void *xSemaphoreCreateBinaryStatic_nowarn(int *buf) { return buf; }
void vQueueDelete(void *) {}
struct micros_t {
    micros_t operator-(micros_t) const { return {}; }
    template<class T> T to() const { return {}; }
    template<class T> T as() const { return {}; }
};
using millis_t = micros_t;
micros_t operator""_us(unsigned long long) { return {}; }
micros_t now_us() { return {}; }
static time_t clock_override;
static time_t build_timestamp() { return 1700000000; }
template<typename T> auto heap_alloc_array(size_t n) { return std::make_unique<T[]>(n); }
#define calloc_psram_or_dram calloc
#define malloc_psram_or_dram malloc
#define free_any free
#define calloc_to(n, size, where) calloc(n, size)
#define ARRAY_SIZE(x) (sizeof(x) / sizeof(*x))
#define SLOT_PREFIX ""
#define OPTIONS_KEY_STORE_ACCEPT_ANY_ROOT() 0
#define OPTIONS_KEY_STORE_LAB_MODE() 0
#define OPTIONS_KEY_STORE_TEST_DEVICE_ROOT_SHA256() ""
#define OPTIONS_KEY_STORE_TEST_PE_ROOT_SHA256() test_pin
#define MODULE_KEY_STORE_AVAILABLE() 1
struct { void printfln(const char *) {} } logger;
static const char *test_pin;
struct FactoryFS { int fs = 0; bool mounted = true; };
int read_file(int, const char *name, uint8_t *data, size_t size) {
    if (strcmp(name, "/ks_pe_key") != 0) abort();
    return std::ifstream("key", std::ios::binary).read(reinterpret_cast<char *>(data), size).gcount();
}
static std::string load(const char *name) {
    std::ifstream file(name, std::ios::binary);
    return {std::istreambuf_iterator<char>(file), {}};
}
struct ISO15118 {
    struct Roots {
        std::string bundle = load("oem");
        bool has_bundle() { return !bundle.empty(); }
        auto get_bundle() {
            auto buf = heap_alloc_array<char>(bundle.size() + 1);
            memcpy(buf.get(), bundle.c_str(), bundle.size() + 1);
            return buf;
        }
    } oem_roots;
    IIso15118CredentialProvider &credentials();
    void trace(const char *fmt, ...) {
        if (!getenv("PE_TRACE")) return;
        va_list args;
        va_start(args, fmt);
        vfprintf(stderr, fmt, args);
        va_end(args);
        fputc('\n', stderr);
    }
} iso15118;
#define time(p) (clock_override ? clock_override : std::time(p))
#include "provider.inc"
#undef time
static PeCredentialProvider provider;
IIso15118CredentialProvider &ISO15118::credentials() { return provider; }
#include "tls.inc"

int main(int argc, char **argv) {
    if (argc != 4) return 1;
    signal(SIGPIPE, SIG_IGN);
    test_pin = argv[1];
    clock_override = atol(argv[2]);
    auto file = load("pe");
    auto reload = [&]() { provider.refresh(load_pe_identity(reinterpret_cast<const uint8_t *>(file.data()), file.size())); };
    reload();
    if (provider.is_available()) {
        provider.refresh(nullptr);
        if (provider.is_available() || provider.is_tls_ready()) return 8;
        reload();
    }
    ISOTLS tls;
    if (!tls.setup()) return 2;
    int fd = socket(AF_INET6, SOCK_STREAM, 0);
    sockaddr_in6 addr{};
    addr.sin6_family = AF_INET6;
    addr.sin6_addr = in6addr_loopback;
    socklen_t len = sizeof(addr);
    if (bind(fd, reinterpret_cast<sockaddr *>(&addr), len) || listen(fd, 1) || getsockname(fd, reinterpret_cast<sockaddr *>(&addr), &len)) return 3;
    printf("%u\n", ntohs(addr.sin6_port));
    fflush(stdout);
    for (int i = 0; i < atoi(argv[3]); ++i) {
        int peer = accept(fd, nullptr, nullptr);
        if (peer < 0 || !tls.start_session(peer)) return 4;
        if (tls.do_handshake()) {
            uint8_t buf[4];
            if (!tls.is_mutual_auth_session() || !tls.is_tls13_active() || tls.read(buf, 4) != 4 || memcmp(buf, "ping", 4) != 0) return 5;
            if (tls.write(reinterpret_cast<const uint8_t *>("pong"), 4) != 4) return 6;
            puts("ACCEPT");
        } else if (tls.get_handshake_state() == TlsHandshakeState::LEGACY_TLS12_REJECTED) {
            puts("LEGACY_REJECT");
        } else {
            if (tls.get_handshake_state() != TlsHandshakeState::FAILED) return 7;
            puts("REJECT");
        }
        fflush(stdout);
        tls.end_session();
        close(peer);
    }
    tls.cleanup();
    close(fd);
}
