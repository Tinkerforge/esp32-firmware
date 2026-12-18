/* esp32-firmware
 * Copyright (C) 2026 Olaf Lüke <olaf@tinkerforge.com>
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

#include "key_store.h"
#include "stored_pe_identity.h"

#include <algorithm>
#include <ArduinoJson.h>
#include <esp_ota_ops.h>
#include <esp_partition.h>
#include <esp_wifi.h>
#include <LittleFS.h>
#include <mbedtls/base64.h>
#include <cerrno>
#include <sys/stat.h>
#include <mbedtls/ctr_drbg.h>
#include <mbedtls/ecp.h>
#include <mbedtls/entropy.h>
#include <mbedtls/md.h>
#include <mbedtls/oid.h>
#include <mbedtls/pem.h>
#include <mbedtls/pk.h>
#include <mbedtls/platform_util.h>
#include <mbedtls/x509_crt.h>
#include <mbedtls/x509_csr.h>
#include <TFJson.h>

#include "build.h"
#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "musl_libc_timegm.h"
#include "tools.h"
#include "tools/flash.h"

#include "options.h"
#include "gcc_warnings.h"

#if OPTIONS_KEY_STORE_LAB_MODE()
#include "modules/field_lab/field_lab.h"
#include "tools/fs.h"
#define SLOT_PREFIX "/field-lab"
#define SLOT_MOUNT DATA_MOUNTPOINT
#else
#define SLOT_PREFIX ""
#define SLOT_MOUNT "/factorydata"
#endif

#define MAX_REQUEST_LENGTH 16384
#define MAX_KEY_DER_LENGTH 256
#define MAX_PUBLIC_KEY_DER_LENGTH 192
#define MAX_CSR_DER_LENGTH 1024
#define MAX_CERT_DER_LENGTH 2048
#define MAX_CHAIN_CERTS 5 // leaf, up to three intermediates, root
#define MAX_CHAIN_FILE_LENGTH (MAX_CHAIN_CERTS * (MAX_CERT_DER_LENGTH + 2))
#define MAX_PEM_LENGTH 3072
#define MAX_SUBJECT_LENGTH 208
#define MAX_NAME_LENGTH 64
#define SHA256_LENGTH 32

#define PEM_CSR_BEGIN "-----BEGIN CERTIFICATE REQUEST-----\n"
#define PEM_CSR_END "-----END CERTIFICATE REQUEST-----\n"
#define PEM_CERT_BEGIN "-----BEGIN CERTIFICATE-----\n"
#define PEM_CERT_END "-----END CERTIFICATE-----\n"

#define PE_REQUEST_PURPOSE "pe-certificate"
#define PE_SUBJECT_PURPOSE "pe-subject"
#define MAX_NONCE_LENGTH 64

#define FACTORY_PARTITION_LABEL "factorydata"
#define SCRUB_PATH SLOT_PREFIX "/ks_scrub"
#define SCRUB_ROUNDS 8
#define SCRUB_FILES_PER_ROUND 12
#define SCRUB_FILE_LENGTH 400
#define SCRUB_CHUNK_LENGTH 4096
#define MAX_PRIVATE_KEY_LENGTH 66

struct Slot {
    const char *name;
    mbedtls_ecp_group_id curve;
    mbedtls_md_type_t md;
    const char *key_path;
    const char *subject_path;
    const char *chain_path;
    bool is_protected;
};

enum {
    SLOT_DEVICE,
    SLOT_PE,
};

static const Slot slots[] = {
    {"device", MBEDTLS_ECP_DP_SECP384R1, MBEDTLS_MD_SHA384, SLOT_PREFIX "/ks_device_key", SLOT_PREFIX "/ks_device_subject", SLOT_PREFIX "/ks_device_chain", true},
    {"pe",     MBEDTLS_ECP_DP_SECP521R1, MBEDTLS_MD_SHA512, SLOT_PREFIX "/ks_pe_key",     SLOT_PREFIX "/ks_pe_subject",     SLOT_PREFIX "/ks_pe_chain",     true},
};

#if !OPTIONS_KEY_STORE_ACCEPT_ANY_ROOT() && !OPTIONS_KEY_STORE_LAB_MODE()
// SHA-256 of the DER-encoded trust anchors.
struct PinnedRoot {
    uint8_t slot;
    uint8_t sha256[SHA256_LENGTH];
};

static const PinnedRoot pinned_roots[] = {
    // Tinkerforge Device Root CA G1
    {SLOT_DEVICE, {
        0xba, 0xe5, 0x95, 0x16, 0x54, 0x2d, 0x19, 0xeb,
        0xc0, 0x1b, 0xbf, 0xb1, 0xe2, 0x81, 0x56, 0x26,
        0xf2, 0x63, 0xdb, 0xa4, 0xfb, 0xa3, 0x38, 0x7a,
        0x38, 0xb5, 0xe4, 0xd9, 0xe9, 0x0e, 0xeb, 0x57,
    }},
    // PE root G1
    {SLOT_PE, {
        0x9d, 0x5c, 0xb4, 0xd0, 0x60, 0x9e, 0x8b, 0x76,
        0xd8, 0xa8, 0xd4, 0x7b, 0xec, 0x19, 0xb0, 0x7e,
        0xbd, 0x75, 0x44, 0x4e, 0x19, 0xed, 0x2b, 0x21,
        0x1c, 0x47, 0x8c, 0xc6, 0xc9, 0xf3, 0xad, 0x16,
    }},
};
#endif

static const mbedtls_x509_crt_profile chain_profile = {
    MBEDTLS_X509_ID_FLAG(MBEDTLS_MD_SHA384) | MBEDTLS_X509_ID_FLAG(MBEDTLS_MD_SHA512),
    MBEDTLS_X509_ID_FLAG(MBEDTLS_PK_ECKEY) | MBEDTLS_X509_ID_FLAG(MBEDTLS_PK_ECDSA),
    MBEDTLS_X509_ID_FLAG(MBEDTLS_ECP_DP_SECP384R1) | MBEDTLS_X509_ID_FLAG(MBEDTLS_ECP_DP_SECP521R1),
    0, // rsa_min_bitlen
    0, // skip_signature_verification
};

using Status = KeyStoreStatus;

static const Status STATUS_OK = {200, ""};

class FactoryFS
{
public:
#if OPTIONS_KEY_STORE_LAB_MODE()
    // Lab keys must stay off the factory partition.
    FactoryFS() : fs(LittleFS), mounted(FieldLab::matches() && (fs.exists(SLOT_PREFIX) || fs.mkdir(SLOT_PREFIX))) {}
    fs::LittleFSFS &fs;
#else
    FactoryFS() : fs(), mounted(false)
    {
        LogSilencer ls;
        // Never format here. A failed mount must not destroy keys.
        mounted = fs.begin(false, "/factorydata", 10, FACTORY_PARTITION_LABEL);
    }

    ~FactoryFS()
    {
        if (mounted) {
            fs.end();
        }
    }

    fs::LittleFSFS fs;
#endif
    bool mounted;
};

class Rng
{
public:
    Rng() : entropy(), ctr_drbg()
    {
        mbedtls_entropy_init(&entropy);
        mbedtls_ctr_drbg_init(&ctr_drbg);
    }

    ~Rng()
    {
        mbedtls_ctr_drbg_free(&ctr_drbg);
        mbedtls_entropy_free(&entropy);
    }

    bool seed()
    {
        static const char personalization[] = "key_store";
        return mbedtls_ctr_drbg_seed(&ctr_drbg, mbedtls_entropy_func, &entropy, reinterpret_cast<const unsigned char *>(personalization), sizeof(personalization) - 1) == 0;
    }

    mbedtls_entropy_context entropy;
    mbedtls_ctr_drbg_context ctr_drbg;
};

class Key
{
public:
    Key() : pk() { mbedtls_pk_init(&pk); }
    ~Key() { mbedtls_pk_free(&pk); }

    mbedtls_pk_context pk;
};

class Certificates
{
public:
    Certificates() : crt() { mbedtls_x509_crt_init(&crt); }
    ~Certificates() { mbedtls_x509_crt_free(&crt); }

    size_t count() const
    {
        size_t n = 0;
        for (const mbedtls_x509_crt *c = &crt; c != nullptr && c->raw.p != nullptr; c = c->next) {
            ++n;
        }
        return n;
    }

    mbedtls_x509_crt crt;
};

static const Slot *find_slot(const char *name)
{
    if (name != nullptr) {
        for (const Slot &slot : slots) {
            if (strcmp(slot.name, name) == 0) {
                return &slot;
            }
        }
    }

    return nullptr;
}

// Mbed TLS is built without date checks.
static bool is_valid_now(const mbedtls_x509_crt &crt)
{
    const time_t now = time(nullptr);
    struct tm utc;

    if (now < build_timestamp() || gmtime_r(&now, &utc) == nullptr) {
        return true;
    }

    const int current[] = {utc.tm_year + 1900, utc.tm_mon + 1, utc.tm_mday, utc.tm_hour, utc.tm_min, utc.tm_sec};
    const auto is_before = [](const int a[6], const int b[6]) {
        return std::lexicographical_compare(a, a + 6, b, b + 6);
    };
    const int from[] = {crt.valid_from.year, crt.valid_from.mon, crt.valid_from.day, crt.valid_from.hour, crt.valid_from.min, crt.valid_from.sec};
    const int to[] = {crt.valid_to.year, crt.valid_to.mon, crt.valid_to.day, crt.valid_to.hour, crt.valid_to.min, crt.valid_to.sec};

    return !is_before(current, from) && !is_before(to, current);
}

static int read_file(fs::LittleFSFS &fs, const char *path, uint8_t *buf, size_t buf_len)
{
    if (!fs.exists(path)) {
        return -1;
    }

    File file = fs.open(path);
    const size_t size = file.size();

    if (size > buf_len) {
        file.close();
        return -1;
    }

    const size_t read = file.read(buf, size);
    file.close();

    return read == size ? static_cast<int>(read) : -1;
}

static bool write_file(fs::LittleFSFS &fs, const char *path, const uint8_t *data, size_t data_len)
{
    char tmp_path[40];
    snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", path);

    File file = fs.open(tmp_path, FILE_WRITE);
    const size_t written = file.write(data, data_len);
    file.close();

    if (written != data_len || !fs.rename(tmp_path, path)) {
        fs.remove(tmp_path);
        return false;
    }

    return true;
}

static void sha256(const uint8_t *data, size_t data_len, uint8_t out[SHA256_LENGTH])
{
    mbedtls_md(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), data, data_len, out);
}

static void to_hex(const uint8_t *data, size_t data_len, bool uppercase, char *out)
{
    static const char *lower = "0123456789abcdef";
    static const char *upper = "0123456789ABCDEF";
    const char *digits = uppercase ? upper : lower;

    for (size_t i = 0; i < data_len; ++i) {
        out[2 * i] = digits[data[i] >> 4];
        out[2 * i + 1] = digits[data[i] & 0x0F];
    }

    out[2 * data_len] = '\0';
}

static Status load_key(fs::LittleFSFS &fs, const Slot &slot, Key *key, Rng *rng)
{
    uint8_t der[MAX_KEY_DER_LENGTH];
    const int der_len = read_file(fs, slot.key_path, der, sizeof(der));

    if (der_len < 0) {
        return {404, "No key in this slot"};
    }

    const int ret = mbedtls_pk_parse_key(&key->pk, der, static_cast<size_t>(der_len), nullptr, 0, mbedtls_ctr_drbg_random, &rng->ctr_drbg);
    mbedtls_platform_zeroize(der, sizeof(der));

    if (ret != 0 || mbedtls_pk_get_type(&key->pk) != MBEDTLS_PK_ECKEY || mbedtls_ecp_keypair_get_group_id(mbedtls_pk_ec(key->pk)) != slot.curve) {
        return {500, "Stored key is damaged"};
    }

    return STATUS_OK;
}

static bool public_key_sha256(mbedtls_pk_context *pk, uint8_t out[SHA256_LENGTH])
{
    uint8_t der[MAX_PUBLIC_KEY_DER_LENGTH];
    const int der_len = mbedtls_pk_write_pubkey_der(pk, der, sizeof(der));

    if (der_len < 0) {
        return false;
    }

    sha256(der + sizeof(der) - der_len, static_cast<size_t>(der_len), out);
    return true;
}

static Status write_pem(const char *begin, const char *end, const uint8_t *der, size_t der_len, char *out, size_t out_len)
{
    size_t written;

    if (mbedtls_pem_write_buffer(begin, end, der, der_len, reinterpret_cast<unsigned char *>(out), out_len, &written) != 0) {
        return {500, "Could not encode PEM"};
    }

    return STATUS_OK;
}

static Status create_csr(const Slot &slot, Key *key, const char *subject, Rng *rng, char *pem, size_t pem_len)
{
    auto der = heap_alloc_array<uint8_t>(MAX_CSR_DER_LENGTH);

    if (der == nullptr) {
        return {500, "Out of memory"};
    }

    mbedtls_x509write_csr csr;
    mbedtls_x509write_csr_init(&csr);
    mbedtls_x509write_csr_set_md_alg(&csr, slot.md);
    mbedtls_x509write_csr_set_key(&csr, &key->pk);

    int ret = mbedtls_x509write_csr_set_subject_name(&csr, subject);

    if (ret == 0) {
        ret = mbedtls_x509write_csr_der(&csr, der.get(), MAX_CSR_DER_LENGTH, mbedtls_ctr_drbg_random, &rng->ctr_drbg);
    }

    mbedtls_x509write_csr_free(&csr);

    if (ret < 0) {
        return {500, "Could not create CSR"};
    }

    return write_pem(PEM_CSR_BEGIN, PEM_CSR_END, der.get() + MAX_CSR_DER_LENGTH - ret, static_cast<size_t>(ret), pem, pem_len);
}

static Status load_csr(fs::LittleFSFS &fs, const Slot &slot, Rng *rng, char *pem, size_t pem_len)
{
    Key key;
    Status status = load_key(fs, slot, &key, rng);

    if (!status.ok()) {
        return status;
    }

    char subject[MAX_SUBJECT_LENGTH];
    const int subject_len = read_file(fs, slot.subject_path, reinterpret_cast<uint8_t *>(subject), sizeof(subject) - 1);

    if (subject_len <= 0) {
        return {500, "Stored subject is missing"};
    }

    subject[subject_len] = '\0';

    return create_csr(slot, &key, subject, rng, pem, pem_len);
}

// Leaf to root, each DER certificate prefixed with its 16-bit big-endian length.
static int read_chain_certificate(const uint8_t *chain, size_t chain_len, size_t index, const uint8_t **der)
{
    size_t offset = 0;

    for (size_t i = 0; offset + 2 <= chain_len; ++i) {
        const size_t len = (static_cast<size_t>(chain[offset]) << 8) | chain[offset + 1];
        offset += 2;

        if (len == 0 || offset + len > chain_len) {
            return -1;
        }

        if (i == index) {
            *der = chain + offset;
            return static_cast<int>(len);
        }

        offset += len;
    }

    return -1;
}

static bool is_pinned_root(const Slot &slot, const mbedtls_x509_crt &root)
{
#if OPTIONS_KEY_STORE_ACCEPT_ANY_ROOT()
    (void)slot;
    (void)root;
    return true;
#else
    uint8_t hash[SHA256_LENGTH];
    sha256(root.raw.p, root.raw.len, hash);

#if !OPTIONS_KEY_STORE_LAB_MODE()
    for (const PinnedRoot &pinned : pinned_roots) {
        if (&slots[pinned.slot] == &slot && memcmp(pinned.sha256, hash, sizeof(hash)) == 0) {
            return true;
        }
    }

#endif
    const char *test_device_root = OPTIONS_KEY_STORE_TEST_DEVICE_ROOT_SHA256();
    const char *test_pe_root = OPTIONS_KEY_STORE_TEST_PE_ROOT_SHA256();

    if (test_device_root[0] != '\0' || test_pe_root[0] != '\0') {
        char hex[2 * SHA256_LENGTH + 1];
        to_hex(hash, sizeof(hash), false, hex);
        return (&slot == &slots[SLOT_DEVICE] && strcasecmp(hex, test_device_root) == 0)
            || (&slot == &slots[SLOT_PE] && strcasecmp(hex, test_pe_root) == 0);
    }

    return false;
#endif
}

StoredPEIdentity::~StoredPEIdentity()
{
    mbedtls_x509_crt_free(&chain);
    mbedtls_x509_crt_free(&root);
}

// Verify the stored chain once on refresh, outside the TLS handshake deadline.
static std::unique_ptr<StoredPEIdentity> load_pe_identity(const uint8_t *file, size_t length)
{
    std::unique_ptr<StoredPEIdentity> next{new (std::nothrow) StoredPEIdentity};
    if (next == nullptr) {
        return nullptr;
    }
    for (size_t i = 0; i < MAX_CHAIN_CERTS; ++i) {
        const uint8_t *der;
        const int len = read_chain_certificate(file, length, i, &der);
        if (len <= 0 || len > MAX_CERT_DER_LENGTH) {
            return nullptr;
        }
        const bool last = der + len == file + length;
        auto &crt = last ? next->root : next->chain;
        if (mbedtls_x509_crt_parse_der(&crt, der, static_cast<size_t>(len)) != 0) {
            return nullptr;
        }
        if (last) {
            break;
        }
    }

    auto &leaf = next->chain;
    auto &root = next->root;
    uint32_t flags = 0;
    if (leaf.raw.p == nullptr || root.raw.p == nullptr || !is_pinned_root(slots[SLOT_PE], root)
     || leaf.MBEDTLS_PRIVATE(ca_istrue) || mbedtls_pk_get_type(&leaf.pk) != MBEDTLS_PK_ECKEY
     || mbedtls_ecp_keypair_get_group_id(mbedtls_pk_ec(leaf.pk)) != slots[SLOT_PE].curve
     || mbedtls_x509_crt_verify_with_profile(&leaf, &root, nullptr, &chain_profile, nullptr, &flags, nullptr, nullptr) != 0 || flags != 0) {
        return nullptr;
    }
    return next;
}

bool StoredPEIdentity::write_key_pem(char *out, size_t capacity) const
{
    FactoryFS factory;
    if (!factory.mounted) {
        return false;
    }
    uint8_t der[MAX_KEY_DER_LENGTH];
    const int len = read_file(factory.fs, slots[SLOT_PE].key_path, der, sizeof(der));
    const bool ok = len > 0 && write_pem("-----BEGIN EC PRIVATE KEY-----\n", "-----END EC PRIVATE KEY-----\n",
                                         der, static_cast<size_t>(len), out, capacity).ok();
    mbedtls_platform_zeroize(der, sizeof(der));
    return ok;
}

std::unique_ptr<char[]> StoredPEIdentity::encode(const mbedtls_x509_crt &list)
{
    size_t capacity = 0;
    for (const auto *crt = &list; crt != nullptr; crt = crt->next) {
        capacity += MAX_PEM_LENGTH;
    }
    auto pem = heap_alloc_array<char>(capacity);
    size_t used = 0;
    for (const auto *crt = &list; crt != nullptr; crt = crt->next) {
        if (!pem || !write_pem(PEM_CERT_BEGIN, PEM_CERT_END, crt->raw.p, crt->raw.len, pem.get() + used, capacity - used).ok()) {
            return nullptr;
        }
        used += strlen(pem.get() + used);
    }
    return pem;
}

static bool parse_pem_certificate(mbedtls_x509_crt *crt, JsonVariantConst pem)
{
    if (!pem.is<const char *>()) {
        return false;
    }

    const char *str = pem.as<const char *>();
    return mbedtls_x509_crt_parse(crt, reinterpret_cast<const unsigned char *>(str), strlen(str) + 1) == 0;
}

static Status install_chain(const Slot &slot, JsonVariantConst certificate, JsonVariantConst intermediates, JsonVariantConst root_pem)
{
    Certificates chain;
    Certificates root;
    size_t expected = 1;

    if (!parse_pem_certificate(&chain.crt, certificate)) {
        return {400, "certificate is missing or invalid"};
    }

    if (!intermediates.isNull()) {
        if (!intermediates.is<JsonArrayConst>()) {
            return {400, "chain is invalid"};
        }

        for (JsonVariantConst intermediate : intermediates.as<JsonArrayConst>()) {
            if (!parse_pem_certificate(&chain.crt, intermediate)) {
                return {400, "chain is invalid"};
            }

            ++expected;
        }
    }

    if (chain.count() != expected || expected + 1 > MAX_CHAIN_CERTS) {
        return {400, "Unexpected number of certificates"};
    }

    if (!parse_pem_certificate(&root.crt, root_pem) || root.count() != 1) {
        return {400, "root is missing or invalid"};
    }

    if (!is_pinned_root(slot, root.crt)) {
        return {400, "Root certificate is not trusted"};
    }

    uint32_t flags = 0;
    const int ret = mbedtls_x509_crt_verify_with_profile(&chain.crt, &root.crt, nullptr, &chain_profile, nullptr, &flags, nullptr, nullptr);

    if (ret != 0 || flags != 0) {
        logger.printfln("Chain for slot %s was rejected: ret -0x%04x, flags 0x%08lx", slot.name, static_cast<unsigned>(-ret), static_cast<unsigned long>(flags));
        return {400, "Certificate chain is not valid"};
    }

    for (const mbedtls_x509_crt *list : {&chain.crt, &root.crt}) {
        for (const mbedtls_x509_crt *crt = list; crt != nullptr; crt = crt->next) {
            if (!is_valid_now(*crt)) {
                return {400, "Certificate chain is expired or not valid yet"};
            }
        }
    }

    FactoryFS factory;
    Rng rng;

    if (!factory.mounted) {
        return {500, "Could not mount factorydata partition"};
    }

    if (!rng.seed()) {
        return {500, "Could not seed random number generator"};
    }

    {
        Key key;
        Status status = load_key(factory.fs, slot, &key, &rng);

        if (!status.ok()) {
            return status;
        }

        if (mbedtls_pk_check_pair(&chain.crt.pk, &key.pk, mbedtls_ctr_drbg_random, &rng.ctr_drbg) != 0) {
            return {400, "Certificate does not belong to the key in this slot"};
        }
    }

    auto file = heap_alloc_array<uint8_t>(MAX_CHAIN_FILE_LENGTH);

    if (file == nullptr) {
        return {500, "Out of memory"};
    }

    size_t file_len = 0;

    for (const mbedtls_x509_crt *list : {&chain.crt, &root.crt}) {
        for (const mbedtls_x509_crt *crt = list; crt != nullptr; crt = crt->next) {
            if (crt->raw.len > MAX_CERT_DER_LENGTH) {
                return {400, "Certificate is too long"};
            }

            file[file_len++] = static_cast<uint8_t>(crt->raw.len >> 8);
            file[file_len++] = static_cast<uint8_t>(crt->raw.len & 0xFF);
            memcpy(file.get() + file_len, crt->raw.p, crt->raw.len);
            file_len += crt->raw.len;
        }
    }

    {
        auto installed = heap_alloc_array<uint8_t>(MAX_CHAIN_FILE_LENGTH);

        if (installed != nullptr
         && read_file(factory.fs, slot.chain_path, installed.get(), MAX_CHAIN_FILE_LENGTH) == static_cast<int>(file_len)
         && memcmp(installed.get(), file.get(), file_len) == 0) {
            return STATUS_OK;
        }
    }

    if (!write_file(factory.fs, slot.chain_path, file.get(), file_len)) {
        return {500, "Could not write certificate chain"};
    }

    logger.printfln("Installed certificate chain for slot %s", slot.name);
    return STATUS_OK;
}

// Include unused blocks and treat read errors as matches.
static bool partition_contains(const uint8_t *needle, size_t needle_len)
{
    const esp_partition_t *partition = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_ANY, FACTORY_PARTITION_LABEL);
    auto buf = heap_alloc_array<uint8_t>(SCRUB_CHUNK_LENGTH + needle_len);

    if (partition == nullptr || buf == nullptr) {
        return true;
    }

    bool found = false;
    size_t carry = 0;

    for (size_t offset = 0; offset < partition->size && !found; offset += SCRUB_CHUNK_LENGTH) {
        const size_t len = std::min<size_t>(SCRUB_CHUNK_LENGTH, partition->size - offset);

        if (esp_partition_read(partition, offset, buf.get() + carry, len) != ESP_OK) {
            found = true;
            break;
        }

        const size_t filled = carry + len;
        found = memmem(buf.get(), filled, needle, needle_len) != nullptr;

        // Keep the tail to find a match that spans two chunks.
        carry = std::min(needle_len - 1, filled);
        memmove(buf.get(), buf.get() + filled - carry, carry);
    }

    mbedtls_platform_zeroize(buf.get(), SCRUB_CHUNK_LENGTH + needle_len);
    return found;
}

// Deleting a file leaves its contents in flash until LittleFS reuses the blocks.
static void scrub_free_space(fs::LittleFSFS &fs)
{
    uint8_t filler[SCRUB_FILE_LENGTH];
    memset(filler, 0, sizeof(filler));

    for (size_t i = 0; i < SCRUB_FILES_PER_ROUND; ++i) {
        File file = fs.open(SCRUB_PATH, FILE_WRITE);
        file.write(filler, sizeof(filler));
        file.close();
        fs.remove(SCRUB_PATH);
    }

    // Leave room for the metadata of the file system.
    const size_t used_bytes = fs.usedBytes() + 2 * SCRUB_CHUNK_LENGTH;
    const size_t free_bytes = fs.totalBytes() > used_bytes ? fs.totalBytes() - used_bytes : 0;
    File file = fs.open(SCRUB_PATH, FILE_WRITE);

    for (size_t written = 0; written + sizeof(filler) <= free_bytes; written += sizeof(filler)) {
        if (file.write(filler, sizeof(filler)) != sizeof(filler)) {
            break;
        }
    }

    file.close();
    fs.remove(SCRUB_PATH);
}

// Keep the certificate to identify the previous key.
static bool erase_key(fs::LittleFSFS &fs, const Slot &slot, Rng *rng)
{
    char tmp_path[40];
    snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", slot.key_path);

    if (!fs.exists(slot.key_path) && !fs.exists(tmp_path)) {
        return true;
    }

    uint8_t private_key[MAX_PRIVATE_KEY_LENGTH];
    size_t private_key_len = 0;

    {
        Key key;

        if (load_key(fs, slot, &key, rng).ok()
         && mbedtls_ecp_write_key_ext(mbedtls_pk_ec(key.pk), &private_key_len, private_key, sizeof(private_key)) != 0) {
            private_key_len = 0;
        }
    }

    fs.remove(slot.key_path);
    fs.remove(tmp_path);

    bool erased = false;

    for (size_t round = 0; round < SCRUB_ROUNDS && !erased; ++round) {
        scrub_free_space(fs);
        // A damaged key file cannot be searched for. It gets all rounds.
        erased = private_key_len > 0 && !partition_contains(private_key, private_key_len);
    }

    mbedtls_platform_zeroize(private_key, sizeof(private_key));

    if (private_key_len == 0) {
        erased = !fs.exists(slot.key_path);
    }

    logger.printfln("%s key of slot %s", erased ? "Erased" : "Could not erase", slot.name);
    return erased;
}

// The hardware RNG needs the radio enabled. WiFi keeps station mode active.
static bool has_rf_entropy()
{
    wifi_mode_t mode;
    return esp_wifi_get_mode(&mode) == ESP_OK && mode != WIFI_MODE_NULL;
}

static bool is_name_value(const char *value)
{
    const size_t len = strlen(value);

    if (len == 0 || len > MAX_NAME_LENGTH) {
        return false;
    }

    for (size_t i = 0; i < len; ++i) {
        const char c = value[i];

        if (!isalnum(static_cast<unsigned char>(c)) && c != ' ' && c != '.' && c != '_' && c != '-') {
            return false;
        }
    }

    return true;
}

static bool is_country_code(const char *value)
{
    return strlen(value) == 2 && isupper(static_cast<unsigned char>(value[0])) && isupper(static_cast<unsigned char>(value[1]));
}

bool KeyStore::is_valid_nonce(const char *value)
{
    if (value == nullptr) {
        return false;
    }

    const size_t len = strlen(value);

    if (len == 0 || len > MAX_NONCE_LENGTH) {
        return false;
    }

    for (size_t i = 0; i < len; ++i) {
        if (!isalnum(static_cast<unsigned char>(value[i])) && value[i] != '.' && value[i] != '-' && value[i] != '_') {
            return false;
        }
    }

    return true;
}

static bool build_subject(JsonVariantConst subject, char out[MAX_SUBJECT_LENGTH])
{
    if (subject.isNull()) {
        snprintf(out, MAX_SUBJECT_LENGTH, "CN=%s", esp32_common.get_uid_str().c_str());
        return true;
    }

    static const struct {
        const char *key;
        const char *attribute;
    } fields[] = {
        {"country", "C"},
        {"organization", "O"},
        {"common_name", "CN"},
        {"domain_component", "DC"},
    };

    StringWriter sw(out, MAX_SUBJECT_LENGTH);

    for (const auto &field : fields) {
        JsonVariantConst value = subject[field.key];

        if (value.isNull()) {
            continue;
        }

        if (!value.is<const char *>() || !is_name_value(value.as<const char *>())) {
            return false;
        }

        if (strcmp(field.attribute, "C") == 0 && !is_country_code(value.as<const char *>())) {
            return false;
        }

        sw.printf("%s%s=%s", sw.getLength() > 0 ? "," : "", field.attribute, value.as<const char *>());
    }

    return !subject["common_name"].isNull();
}

static bool has_protected_key(fs::LittleFSFS &fs)
{
    return std::any_of(std::begin(slots), std::end(slots), [&fs](const Slot &slot) {
        return slot.is_protected && fs.exists(slot.key_path);
    });
}

// The bootloader cannot start a firmware without its first sector.
static bool other_firmware_is_erased()
{
    const esp_partition_t *partition = esp_ota_get_next_update_partition(nullptr);

    if (partition == nullptr) {
        return false;
    }

    uint32_t buf[64];

    for (uint32_t offset = 0; offset < partition->erase_size; offset += sizeof(buf)) {
        if (esp_partition_read_raw(partition, offset, buf, sizeof(buf)) != ESP_OK) {
            return false;
        }

        if (std::any_of(std::begin(buf), std::end(buf), [](uint32_t value) { return value != 0xFFFFFFFFUL; })) {
            return false;
        }
    }

    return true;
}

// A failed read must not allow field provisioning to overwrite a key.
static bool absent(const char *path)
{
    struct stat info;
    return stat(path, &info) != 0 && errno == ENOENT;
}

static bool check_device_slot(fs::LittleFSFS &fs, const char *orphan_sha256)
{
    if (!absent(SLOT_MOUNT SLOT_PREFIX "/ks_device_key") || !absent(SLOT_MOUNT SLOT_PREFIX "/ks_device_key.tmp")) {
        return false;
    }
    if (orphan_sha256 == nullptr) {
        return absent(SLOT_MOUNT SLOT_PREFIX "/ks_device_chain");
    }
    auto chain = heap_alloc_array<uint8_t>(MAX_CHAIN_FILE_LENGTH);
    const int size = chain ? read_file(fs, slots[SLOT_DEVICE].chain_path, chain.get(), MAX_CHAIN_FILE_LENGTH) : -1;
    const uint8_t *der;
    const int len = size > 0 ? read_chain_certificate(chain.get(), static_cast<size_t>(size), 0, &der) : -1;
    if (len <= 0) {
        return false;
    }
    uint8_t hash[SHA256_LENGTH];
    char fingerprint[2 * SHA256_LENGTH + 1];
    sha256(der, static_cast<size_t>(len), hash);
    to_hex(hash, sizeof(hash), false, fingerprint);
    return strcmp(fingerprint, orphan_sha256) == 0;
}

static Status generate_key(const Slot &slot, const char *subject, bool force, char *csr_pem, size_t csr_pem_len,
                           bool (*verify_fallback)() = nullptr, const char *orphan_sha256 = nullptr)
{
    if (!has_rf_entropy()) {
        return {409, "WiFi must be available to generate a key"};
    }

    if (verify_fallback != nullptr && (&slot != &slots[SLOT_DEVICE] || force || !verify_fallback())) {
        return {409, "The fallback firmware or device storage is not trusted"};
    }

    FactoryFS factory;
    Rng rng;

    if (!factory.mounted) {
        return {500, "Could not mount factorydata partition"};
    }

    if (verify_fallback != nullptr && !check_device_slot(factory.fs, orphan_sha256)) {
        return {409, "Device slot is not empty or orphaned certificate does not match"};
    }

    // A rollback image installed before the first key may lack key protection.
    if (verify_fallback == nullptr && slot.is_protected && !has_protected_key(factory.fs) && !other_firmware_is_erased()) {
        return {409, "The other firmware partition must be erased before the first key is generated"};
    }

    if (!rng.seed()) {
        return {500, "Could not seed random number generator"};
    }

    if (factory.fs.exists(slot.key_path)) {
        if (!force) {
            return {409, "This slot already has a key"};
        }

        if (!erase_key(factory.fs, slot, &rng)) {
            return {500, "Could not erase the old key"};
        }
    }

    Key key;

    if (mbedtls_pk_setup(&key.pk, mbedtls_pk_info_from_type(MBEDTLS_PK_ECKEY)) != 0
     || mbedtls_ecp_gen_key(slot.curve, mbedtls_pk_ec(key.pk), mbedtls_ctr_drbg_random, &rng.ctr_drbg) != 0) {
        return {500, "Could not generate key"};
    }

    Status status = create_csr(slot, &key, subject, &rng, csr_pem, csr_pem_len);

    if (!status.ok()) {
        return status;
    }

    uint8_t der[MAX_KEY_DER_LENGTH];
    const int der_len = mbedtls_pk_write_key_der(&key.pk, der, sizeof(der));

    if (der_len < 0) {
        mbedtls_platform_zeroize(der, sizeof(der));
        return {500, "Could not encode key"};
    }

    // Store the subject first so key_store/csr can resume after power loss.
    if (verify_fallback != nullptr && !write_file(factory.fs, slot.subject_path, reinterpret_cast<const uint8_t *>(subject), strlen(subject))) {
        mbedtls_platform_zeroize(der, sizeof(der));
        return {500, "Could not write subject"};
    }
    const bool key_written = write_file(factory.fs, slot.key_path, der + sizeof(der) - der_len, static_cast<size_t>(der_len));
    mbedtls_platform_zeroize(der, sizeof(der));

    if (!key_written) {
        return {500, "Could not write key"};
    }

    if (verify_fallback == nullptr) {
        factory.fs.remove(slot.chain_path);
        if (!write_file(factory.fs, slot.subject_path, reinterpret_cast<const uint8_t *>(subject), strlen(subject))) {
            return {500, "Could not write subject"};
        }
    }

    logger.printfln("Generated key for slot %s", slot.name);
    return STATUS_OK;
}

const char *KeyStore::create_device_key(bool (*verify_fallback)(), const char *orphan_sha256)
{
    char subject[MAX_SUBJECT_LENGTH];
    if (verify_fallback == nullptr || !build_subject(JsonVariantConst{}, subject)) {
        return "Missing fallback verifier or device subject";
    }
    auto csr = heap_alloc_array<char>(MAX_PEM_LENGTH);
    if (!csr) {
        return "Out of memory";
    }
    const Status status = generate_key(slots[SLOT_DEVICE], subject, false, csr.get(), MAX_PEM_LENGTH, verify_fallback, orphan_sha256);
    update_state();
    return status.ok() ? nullptr : status.message;
}

bool KeyStore::has_device_identity() const
{
    const Config *device = static_cast<const Config *>(state.get(slots[SLOT_DEVICE].name));
    return device->get("key")->asBool() && device->get("certificate")->asBool();
}

bool KeyStore::has_pe_key() const
{
    return state.get(slots[SLOT_PE].name)->get("key")->asBool();
}

bool KeyStore::has_pe_identity() const
{
    return has_pe_key() && state.get(slots[SLOT_PE].name)->get("certificate")->asBool();
}

KeyStoreStatus KeyStore::create_pe_key(JsonVariantConst subject)
{
    char name[MAX_SUBJECT_LENGTH];
    if (subject.isNull() || !build_subject(subject, name)) {
        return {400, "Key server sent an invalid subject"};
    }
    auto csr = heap_alloc_array<char>(MAX_PEM_LENGTH);
    if (!csr) {
        return {500, "Out of memory"};
    }
    const Status status = generate_key(slots[SLOT_PE], name, false, csr.get(), MAX_PEM_LENGTH);
    update_state();
    return status;
}

KeyStoreStatus KeyStore::install_pe_chain(JsonVariantConst certificate, JsonVariantConst intermediates, JsonVariantConst root)
{
    const Status status = install_chain(slots[SLOT_PE], certificate, intermediates, root);
    update_state();
    return status;
}

// The device key may sign only a subject request or this charger's PE CSR.
KeyStoreStatus KeyStore::create_pe_request(TFJsonSerializer *json, const char *nonce, PERequestMode mode)
{
    const bool with_pe_csr = nonce != nullptr && mode != PERequestMode::Poll;
    const char *purpose = nonce != nullptr ? PE_REQUEST_PURPOSE : PE_SUBJECT_PURPOSE;
    const Slot &device = slots[SLOT_DEVICE];
    const Slot &pe = slots[SLOT_PE];

    if (nonce != nullptr && !is_valid_nonce(nonce)) {
        return {400, "nonce is invalid"};
    }

    FactoryFS factory;
    Rng rng;

    if (!factory.mounted) {
        return {500, "Could not mount factorydata partition"};
    }

    if (!rng.seed()) {
        return {500, "Could not seed random number generator"};
    }

    auto pem = heap_alloc_array<char>(MAX_PEM_LENGTH);
    auto payload = heap_alloc_array<char>(MAX_PEM_LENGTH);
    auto chain = heap_alloc_array<uint8_t>(MAX_CHAIN_FILE_LENGTH);

    if (pem == nullptr || payload == nullptr || chain == nullptr) {
        return {500, "Out of memory"};
    }

    Status status = STATUS_OK;

    if (with_pe_csr) {
        status = load_csr(factory.fs, pe, &rng, pem.get(), MAX_PEM_LENGTH);

        if (!status.ok()) {
            return status;
        }
    }

    TFJsonSerializer payload_json{payload.get(), MAX_PEM_LENGTH};
    payload_json.addObject();
    payload_json.addMemberString("purpose", purpose);
    payload_json.addMemberString("esp_uid", esp32_common.get_uid_str().c_str());

    if (with_pe_csr) {
        payload_json.addMemberString("csr", pem.get());
        payload_json.addMemberString("firmware_version", build_version_full_str());
    }

    if (nonce != nullptr) {
        payload_json.addMemberString("nonce", nonce);
        if (mode != PERequestMode::Direct) {
            payload_json.addMemberString("mode", mode == PERequestMode::Poll ? "poll" : "queue");
        }
    }

    payload_json.endObject();
    const size_t payload_len = payload_json.end();

    if (payload_len >= MAX_PEM_LENGTH) {
        return {500, "Request is too long"};
    }

    const int chain_len = read_file(factory.fs, device.chain_path, chain.get(), MAX_CHAIN_FILE_LENGTH);
    const uint8_t *certificate;
    const int certificate_len = chain_len < 0 ? -1 : read_chain_certificate(chain.get(), static_cast<size_t>(chain_len), 0, &certificate);

    if (certificate_len < 0) {
        return {404, "No device certificate"};
    }

    status = write_pem(PEM_CERT_BEGIN, PEM_CERT_END, certificate, static_cast<size_t>(certificate_len), pem.get(), MAX_PEM_LENGTH);

    if (!status.ok()) {
        return status;
    }

    uint8_t hash[MBEDTLS_MD_MAX_SIZE];
    uint8_t signature[MBEDTLS_PK_SIGNATURE_MAX_SIZE];
    size_t signature_len = 0;
    const mbedtls_md_info_t *md_info = mbedtls_md_info_from_type(device.md);

    {
        Key key;
        status = load_key(factory.fs, device, &key, &rng);

        if (!status.ok()) {
            return status;
        }

        if (mbedtls_md(md_info, reinterpret_cast<const unsigned char *>(payload.get()), payload_len, hash) != 0
         || mbedtls_pk_sign(&key.pk, device.md, hash, mbedtls_md_get_size(md_info), signature, sizeof(signature), &signature_len, mbedtls_ctr_drbg_random, &rng.ctr_drbg) != 0) {
            return {500, "Could not sign request"};
        }
    }

    json->addObject();
    json->addMemberString("certificate", pem.get());

    size_t base64_len;

    if (mbedtls_base64_encode(reinterpret_cast<unsigned char *>(pem.get()), MAX_PEM_LENGTH, &base64_len, reinterpret_cast<const unsigned char *>(payload.get()), payload_len) != 0) {
        return {500, "Request is too long"};
    }

    json->addMemberString("payload", pem.get());

    if (mbedtls_base64_encode(reinterpret_cast<unsigned char *>(pem.get()), MAX_PEM_LENGTH, &base64_len, signature, signature_len) != 0) {
        return {500, "Request is too long"};
    }

    json->addMemberString("signature", pem.get());
    json->endObject();

    return STATUS_OK;
}

static void get_common_name(const mbedtls_x509_name *name, char out[MAX_NAME_LENGTH + 1])
{
    out[0] = '\0';

    for (; name != nullptr; name = name->next) {
        if (MBEDTLS_OID_CMP(MBEDTLS_OID_AT_CN, &name->oid) == 0) {
            snprintf(out, MAX_NAME_LENGTH + 1, "%.*s", static_cast<int>(name->val.len), name->val.p);
            return;
        }
    }
}

static void format_time(const mbedtls_x509_time &t, char out[21])
{
    snprintf(out, 21, "%04d-%02d-%02dT%02d:%02d:%02dZ", t.year, t.mon, t.day, t.hour, t.min, t.sec);
}

static uint32_t certificate_minutes(const mbedtls_x509_time &t)
{
    struct tm utc = {};
    utc.tm_year = t.year - 1900;
    utc.tm_mon = t.mon - 1;
    utc.tm_mday = t.day;
    utc.tm_hour = t.hour;
    utc.tm_min = t.min;
    const time_t seconds = timegm(&utc);
    return seconds > 0 ? static_cast<uint32_t>(seconds / 60) : 0;
}

static Config slot_state()
{
    return Config::Object({
        {"key", Config::Bool(false)},
        {"certificate", Config::Bool(false)},
    });
}

void KeyStore::pre_setup()
{
    state = Config::Object({
        {slots[SLOT_DEVICE].name, slot_state()},
        {slots[SLOT_PE].name, slot_state()},
    });
}

void KeyStore::setup()
{
    {
        // Left over if the power failed while a key was erased.
        FactoryFS factory;

        if (factory.mounted && factory.fs.exists(SCRUB_PATH)) {
            factory.fs.remove(SCRUB_PATH);
        }
    }

    update_state();

    initialized = true;
}

struct SlotSnapshot {
    bool key = false;
    bool certificate = false;
    uint8_t public_key_hash[SHA256_LENGTH] = {};
    size_t chain_len = 0;
    Certificates leaf{};
};

// An orphaned certificate can coexist with a replacement key.
static bool read_slot(fs::LittleFSFS &fs, Rng *rng, const Slot &slot, uint8_t *chain, SlotSnapshot *snapshot)
{
    const bool key_present = fs.exists(slot.key_path);
    if (key_present) {
        Key key;
        snapshot->key = load_key(fs, slot, &key, rng).ok() && public_key_sha256(&key.pk, snapshot->public_key_hash);
    }

    if (!fs.exists(slot.chain_path)) {
        return !key_present || snapshot->key;
    }
    const int len = chain ? read_file(fs, slot.chain_path, chain, MAX_CHAIN_FILE_LENGTH) : -1;
    if (len <= 0) {
        return false;
    }
    snapshot->chain_len = static_cast<size_t>(len);
    const uint8_t *der;
    const int der_len = read_chain_certificate(chain, snapshot->chain_len, 0, &der);
    if (der_len <= 0 || mbedtls_x509_crt_parse_der(&snapshot->leaf.crt, der, static_cast<size_t>(der_len)) != 0) {
        return false;
    }

    uint8_t leaf_hash[SHA256_LENGTH];
    snapshot->certificate = !snapshot->key || (public_key_sha256(&snapshot->leaf.crt.pk, leaf_hash)
                           && memcmp(snapshot->public_key_hash, leaf_hash, sizeof(leaf_hash)) == 0);
    return !key_present || snapshot->key;
}

void KeyStore::update_state()
{
    FactoryFS factory;
    Rng rng;
    const bool usable = factory.mounted && rng.seed();
    auto chain = heap_alloc_array<uint8_t>(MAX_CHAIN_FILE_LENGTH);
    bool has_protected_key = false;

    for (const Slot &slot : slots) {
        SlotSnapshot snapshot;
        if (usable) {
            read_slot(factory.fs, &rng, slot, chain.get(), &snapshot);
        }

        // Unreadable keys still require erasure.
        has_protected_key |= slot.is_protected && (snapshot.key || (factory.mounted && factory.fs.exists(slot.key_path)));
        state.get(slot.name)->get("key")->updateBool(snapshot.key);
        state.get(slot.name)->get("certificate")->updateBool(snapshot.certificate);

        if (&slot == &slots[SLOT_PE] && pe_identity_callback != nullptr) {
            char common_name[MAX_NAME_LENGTH + 1] = "";
            uint32_t not_after = 0;
            std::unique_ptr<StoredPEIdentity> identity;
            if (snapshot.key && snapshot.certificate) {
                get_common_name(&snapshot.leaf.crt.subject, common_name);
                not_after = certificate_minutes(snapshot.leaf.crt.valid_to);
                identity = load_pe_identity(chain.get(), snapshot.chain_len);
                if (!identity) {
                    logger.printfln("Stored PE certificate chain is invalid");
                }
            }
            pe_identity_callback(std::move(identity), common_name, not_after);
        }
    }

    protected_key_present = has_protected_key;
}

struct SlotDetails {
    bool key = false;
    bool certificate = false;
    char public_key_sha256[65] = {};
    char csr_subject[MAX_SUBJECT_LENGTH] = {};
    char common_name[MAX_NAME_LENGTH + 1] = {};
    char issuer_common_name[MAX_NAME_LENGTH + 1] = {};
    char serial[2 * MBEDTLS_X509_RFC5280_MAX_SERIAL_LEN + 1] = {};
    char not_before[21] = {};
    char not_after[21] = {};
    char fingerprint_sha256[65] = {};
    char root_fingerprint_sha256[65] = {};
};

struct KeyStoreDetails {
    SlotDetails device{};
    SlotDetails pe{};
};

static std::unique_ptr<KeyStoreDetails> read_details()
{
    std::unique_ptr<KeyStoreDetails> details{new (std::nothrow) KeyStoreDetails};
    if (!details) {
        return nullptr;
    }
    FactoryFS factory;
    if (!factory.mounted) {
#if !OPTIONS_KEY_STORE_LAB_MODE()
        // First-time field enrollment may start with a completely blank partition.
        const auto *partition = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_LITTLEFS, FACTORY_PARTITION_LABEL);
        if (partition != nullptr && is_partition_erased(partition)) {
            return details;
        }
#endif
        return nullptr;
    }

    auto chain = heap_alloc_array<uint8_t>(MAX_CHAIN_FILE_LENGTH);
    Rng rng;
    if (!chain || !rng.seed()) {
        return nullptr;
    }
    for (const Slot &slot : slots) {
        SlotSnapshot snapshot;
        if (!read_slot(factory.fs, &rng, slot, chain.get(), &snapshot)) {
            return nullptr;
        }
        SlotDetails &out = &slot == &slots[SLOT_DEVICE] ? details->device : details->pe;
        out.key = snapshot.key;
        out.certificate = snapshot.certificate;
        if (snapshot.key) {
            to_hex(snapshot.public_key_hash, SHA256_LENGTH, false, out.public_key_sha256);
        }
        const int n = read_file(factory.fs, slot.subject_path, reinterpret_cast<uint8_t *>(out.csr_subject), sizeof(out.csr_subject) - 1);
        out.csr_subject[n > 0 ? n : 0] = '\0';
        if (snapshot.chain_len == 0) {
            continue;
        }

        // Preserve the old leaf fingerprint even when the new key does not match yet.
        const auto &leaf = snapshot.leaf.crt;
        get_common_name(&leaf.subject, out.common_name);
        get_common_name(&leaf.issuer, out.issuer_common_name);
        format_time(leaf.valid_from, out.not_before);
        format_time(leaf.valid_to, out.not_after);
        const uint8_t *serial = leaf.serial.p;
        size_t len = leaf.serial.len;
        while (len > 1 && *serial == 0) {
            ++serial;
            --len;
        }
        if (len <= MBEDTLS_X509_RFC5280_MAX_SERIAL_LEN) {
            to_hex(serial, len, true, out.serial);
        }

        uint8_t hash[SHA256_LENGTH];
        sha256(leaf.raw.p, leaf.raw.len, hash);
        to_hex(hash, sizeof(hash), false, out.fingerprint_sha256);
        const uint8_t *der;
        for (size_t i = 0; i < MAX_CHAIN_CERTS; ++i) {
            const int size = read_chain_certificate(chain.get(), snapshot.chain_len, i, &der);
            if (size <= 0) {
                break;
            }
            if (der + size == chain.get() + snapshot.chain_len) {
                sha256(der, static_cast<size_t>(size), hash);
                to_hex(hash, sizeof(hash), false, out.root_fingerprint_sha256);
                break;
            }
        }
    }
    return details;
}

static void write_slot_details(TFJsonSerializer &json, const char *name, const SlotDetails &slot)
{
    json.addMemberObject(name);
    json.addMemberBoolean("key", slot.key);
    json.addMemberBoolean("certificate", slot.certificate);
    json.addMemberString("public_key_sha256", slot.public_key_sha256);
    json.addMemberString("csr_subject", slot.csr_subject);
    json.addMemberString("common_name", slot.common_name);
    json.addMemberString("issuer_common_name", slot.issuer_common_name);
    json.addMemberString("serial", slot.serial);
    json.addMemberString("not_before", slot.not_before);
    json.addMemberString("not_after", slot.not_after);
    json.addMemberString("fingerprint_sha256", slot.fingerprint_sha256);
    json.addMemberString("root_fingerprint_sha256", slot.root_fingerprint_sha256);
    json.endObject();
}

bool KeyStore::erase_protected_keys()
{
#if OPTIONS_KEY_STORE_LAB_MODE()
    // Lab keys share the configuration volume.
    logger.printfln("Refusing untrusted update on the lab fixture");
    return false;
#endif
    bool erased = true;

    {
        FactoryFS factory;
        Rng rng;

        if (factory.mounted) {
            if (!rng.seed()) {
                return false;
            }

            for (const Slot &slot : slots) {
                if (slot.is_protected && !erase_key(factory.fs, slot, &rng)) {
                    erased = false;
                }
            }
        }
    }

    update_state();
    return erased;
}

// The JSON document borrows the request body.
static Status receive_json(WebServerRequest &request, std::unique_ptr<char[]> *body, DynamicJsonDocument *doc)
{
    const size_t content_len = request.contentLength();

    if (content_len > MAX_REQUEST_LENGTH) {
        return {413, "Request is too long"};
    }

    if (content_len == 0) {
        doc->to<JsonObject>();
        return STATUS_OK;
    }

    *body = heap_alloc_array<char>(content_len + 1);

    if (*body == nullptr) {
        return {500, "Out of memory"};
    }

    if (request.receive(body->get(), content_len) != static_cast<int>(content_len)) {
        return {500, "Could not receive request"};
    }

    if (deserializeJson(*doc, body->get(), content_len) != DeserializationError::Ok || !doc->is<JsonObject>()) {
        return {400, "Request is not a JSON object"};
    }

    return STATUS_OK;
}

static Status receive_slot_request(WebServerRequest &request, std::unique_ptr<char[]> *body, DynamicJsonDocument *doc, const Slot **slot)
{
    Status status = receive_json(request, body, doc);

    if (!status.ok()) {
        return status;
    }

    *slot = find_slot((*doc)["slot"].as<const char *>());

    if (*slot == nullptr) {
        return {400, "slot is missing or unknown"};
    }

    return STATUS_OK;
}

static WebServerRequestReturnProtect send_csr(WebServerRequest &request, const char *csr_pem)
{
    auto buf = heap_alloc_array<char>(MAX_PEM_LENGTH);

    if (buf == nullptr) {
        return request.send_plain(500, "Out of memory");
    }

    TFJsonSerializer json{buf.get(), MAX_PEM_LENGTH};
    json.addObject();
    json.addMemberString("csr", csr_pem);
    json.endObject();
    json.end();

    return request.send_json(200, json);
}

void KeyStore::register_urls()
{
    api.addState("key_store/state", &state);

    server.on("/key_store/details", HTTP_GET, [](WebServerRequest request) {
        auto details = read_details();
        if (!details) {
            return request.send_plain(500, "Could not read key store");
        }
        constexpr size_t capacity = 4096;
        auto buf = heap_alloc_array<char>(capacity);
        if (!buf) {
            return request.send_plain(500, "Out of memory");
        }
        TFJsonSerializer json{buf.get(), capacity};
        json.addObject();
        write_slot_details(json, "device", details->device);
        write_slot_details(json, "pe", details->pe);
        json.endObject();
        if (json.end() >= capacity) {
            return request.send_plain(500, "Key store details too long");
        }
        return request.send_json(200, json);
    });

#if OPTIONS_KEY_STORE_ENABLE_GENERATE_API()
    server.on("/key_store/generate", HTTP_PUT, [this](WebServerRequest request) {
        std::unique_ptr<char[]> body;
        DynamicJsonDocument doc{1024};
        const Slot *slot;
        Status status = receive_slot_request(request, &body, &doc, &slot);

        if (!status.ok()) {
            return request.send_plain(status.code, status.message);
        }

        auto csr_pem = heap_alloc_array<char>(MAX_PEM_LENGTH);

        if (csr_pem == nullptr) {
            return request.send_plain(500, "Out of memory");
        }

        char subject[MAX_SUBJECT_LENGTH];

        if (!build_subject(doc["subject"], subject)) {
            return request.send_plain(400, "subject is invalid");
        }

        status = generate_key(*slot, subject, doc["force"] | false, csr_pem.get(), MAX_PEM_LENGTH);
        this->update_state();

        if (!status.ok()) {
            return request.send_plain(status.code, status.message);
        }

        return send_csr(request, csr_pem.get());
    });

    server.on("/key_store/erase_protected", HTTP_PUT, [this](WebServerRequest request) {
        if (!this->erase_protected_keys()) {
            return request.send_plain(500, "Could not erase keys");
        }

        return request.send_plain(200);
    });

    // Only the factory station needs a signed request. Release firmware sends it directly to the server.
    server.on("/key_store/pe_request", HTTP_PUT, [](WebServerRequest request) {
        std::unique_ptr<char[]> body;
        DynamicJsonDocument doc{256};
        Status status = receive_json(request, &body, &doc);

        if (!status.ok()) {
            return request.send_plain(status.code, status.message);
        }

        const char *nonce = doc["nonce"] | "";

        if (!is_valid_nonce(nonce)) {
            return request.send_plain(400, "nonce is missing or invalid");
        }

        auto buf = heap_alloc_array<char>(SIGNED_REQUEST_CAPACITY);

        if (buf == nullptr) {
            return request.send_plain(500, "Out of memory");
        }

        TFJsonSerializer json{buf.get(), SIGNED_REQUEST_CAPACITY};
        status = KeyStore::create_pe_request(&json, nonce);

        if (!status.ok()) {
            return request.send_plain(status.code, status.message);
        }

        if (json.end() >= SIGNED_REQUEST_CAPACITY) {
            return request.send_plain(500, "Request is too long");
        }

        return request.send_json(200, json);
    });
#endif

    server.on("/key_store/csr", HTTP_PUT, [](WebServerRequest request) {
        std::unique_ptr<char[]> body;
        DynamicJsonDocument doc{256};
        const Slot *slot;
        Status status = receive_slot_request(request, &body, &doc, &slot);

        if (!status.ok()) {
            return request.send_plain(status.code, status.message);
        }

        auto csr_pem = heap_alloc_array<char>(MAX_PEM_LENGTH);

        if (csr_pem == nullptr) {
            return request.send_plain(500, "Out of memory");
        }

        {
            FactoryFS factory;
            Rng rng;

            if (!factory.mounted) {
                status = {500, "Could not mount factorydata partition"};
            } else if (!rng.seed()) {
                status = {500, "Could not seed random number generator"};
            } else {
                status = load_csr(factory.fs, *slot, &rng, csr_pem.get(), MAX_PEM_LENGTH);
            }
        }

        if (!status.ok()) {
            return request.send_plain(status.code, status.message);
        }

        return send_csr(request, csr_pem.get());
    });

    server.on("/key_store/install", HTTP_PUT, [this](WebServerRequest request) {
        std::unique_ptr<char[]> body;
        DynamicJsonDocument doc{1024};
        const Slot *slot;
        Status status = receive_slot_request(request, &body, &doc, &slot);

        if (status.ok()) {
            status = install_chain(*slot, doc["certificate"], doc["chain"], doc["root"]);
            this->update_state();
        }

        return request.send_plain(status.code, status.message);
    });
}
