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

#include <algorithm>
#include <ArduinoJson.h>
#include <esp_ota_ops.h>
#include <esp_partition.h>
#include <esp_wifi.h>
#include <LittleFS.h>
#include <mbedtls/base64.h>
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
#include "tools.h"

#include "options.h"
#include "gcc_warnings.h"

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
#define PE_REQUEST_PATH "v1/pe-certificate"
#define PE_SUBJECT_PATH "v1/pe-subject"
#define MAX_SERVER_URL_LENGTH 128
#define MAX_RESPONSE_LENGTH 16384
#define MAX_NONCE_LENGTH 64

#if !MODULE_CERTS_AVAILABLE()
#define MAX_CERT_ID -1
#endif

#define FACTORY_PARTITION_LABEL "factorydata"
#define SCRUB_PATH "/ks_scrub"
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
    // The key is erased before a firmware runs that is not trusted to protect it.
    bool is_protected;
};

enum {
    SLOT_DEVICE,
    SLOT_PE,
};

static const Slot slots[] = {
    {"device", MBEDTLS_ECP_DP_SECP384R1, MBEDTLS_MD_SHA384, "/ks_device_key", "/ks_device_subject", "/ks_device_chain", true},
    {"pe",     MBEDTLS_ECP_DP_SECP521R1, MBEDTLS_MD_SHA512, "/ks_pe_key",     "/ks_pe_subject",     "/ks_pe_chain",     true},
};

#if !OPTIONS_KEY_STORE_ACCEPT_ANY_ROOT()
// SHA-256 of the DER encoded root certificates that an installed chain may end at.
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
};
#endif

static const mbedtls_x509_crt_profile chain_profile = {
    MBEDTLS_X509_ID_FLAG(MBEDTLS_MD_SHA384) | MBEDTLS_X509_ID_FLAG(MBEDTLS_MD_SHA512),
    MBEDTLS_X509_ID_FLAG(MBEDTLS_PK_ECKEY) | MBEDTLS_X509_ID_FLAG(MBEDTLS_PK_ECDSA),
    MBEDTLS_X509_ID_FLAG(MBEDTLS_ECP_DP_SECP384R1) | MBEDTLS_X509_ID_FLAG(MBEDTLS_ECP_DP_SECP521R1),
    0, // rsa_min_bitlen
    0, // skip_signature_verification
};

struct Status {
    uint16_t code;
    const char *message;

    bool ok() const { return code == 200; }
};

static const Status STATUS_OK = {200, ""};

class FactoryFS
{
public:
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

// Mbed TLS is built without date checks. Without a clock the dates cannot be checked at all.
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

// The chain file holds the leaf, the intermediates and the root. Every certificate is
// DER encoded and has its length as a 16 bit big endian number in front of it.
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

    for (const PinnedRoot &pinned : pinned_roots) {
        if (&slots[pinned.slot] == &slot && memcmp(pinned.sha256, hash, sizeof(hash)) == 0) {
            return true;
        }
    }

    // A test build can pin the PE root of a test PKI.
    const char *test_pe_root = OPTIONS_KEY_STORE_TEST_PE_ROOT_SHA256();

    if (&slot == &slots[SLOT_PE] && test_pe_root[0] != '\0') {
        char hex[2 * SHA256_LENGTH + 1];
        to_hex(hash, sizeof(hash), false, hex);
        return strcasecmp(hex, test_pe_root) == 0;
    }

    return false;
#endif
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

// True if the bytes are found anywhere in the partition, also in blocks that
// the file system no longer uses. Also true if the partition cannot be read.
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

// Removing a file leaves its content in the flash. Writing and removing files
// makes the file system compact its metadata and reuse its free blocks.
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

// Removes the key and checks that it is gone from the whole partition.
// The certificate stays, so that it is visible what the device had.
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

// The hardware RNG only delivers true random numbers while the radio is enabled.
// The WiFi module keeps the station mode on for that reason.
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

static bool is_nonce(const char *value)
{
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

// Missing memory and missing entropy go away by themselves. Every other local error needs support.
static bool needs_support(const Status &status)
{
    return status.code != 409 && strcmp(status.message, "Out of memory") != 0;
}

// Without a subject the common name is the UID of the device.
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

static Status generate_key(const Slot &slot, const char *subject, bool force, char *csr_pem, size_t csr_pem_len)
{
    if (!has_rf_entropy()) {
        return {409, "WiFi must be available to generate a key"};
    }

    FactoryFS factory;
    Rng rng;

    if (!factory.mounted) {
        return {500, "Could not mount factorydata partition"};
    }

    // The bootloader can start the firmware in the other partition at any time, for example to
    // roll back an update. While a key exists the firmware update only writes firmware there
    // that protects keys. Nothing is known about a firmware that was written before the first key.
    if (slot.is_protected && !has_protected_key(factory.fs) && !other_firmware_is_erased()) {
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

    // Create the CSR first. A key is only stored if it can be used.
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

    const bool key_written = write_file(factory.fs, slot.key_path, der + sizeof(der) - der_len, static_cast<size_t>(der_len));
    mbedtls_platform_zeroize(der, sizeof(der));

    if (!key_written) {
        return {500, "Could not write key"};
    }

    // A certificate of a replaced key is useless.
    factory.fs.remove(slot.chain_path);

    if (!write_file(factory.fs, slot.subject_path, reinterpret_cast<const uint8_t *>(subject), strlen(subject))) {
        return {500, "Could not write subject"};
    }

    logger.printfln("Generated key for slot %s", slot.name);
    return STATUS_OK;
}

// Only fixed requests are signed with the device key. One asks for the subject
// and one for a certificate for the PE key of this device. There is no call
// that signs arbitrary data. The nonce comes from the key server.
static Status create_signed_request(TFJsonSerializer *json, const char *purpose, bool with_pe_csr, const char *nonce = nullptr)
{
    const Slot &device = slots[SLOT_DEVICE];
    const Slot &pe = slots[SLOT_PE];

    if (nonce != nullptr && !is_nonce(nonce)) {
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

static Config slot_state()
{
    return Config::Object({
        {"key", Config::Bool(false)},
        {"public_key_sha256", Config::Str("", 0, 2 * SHA256_LENGTH)},
        {"csr_subject", Config::Str("", 0, MAX_SUBJECT_LENGTH)},
        {"certificate", Config::Bool(false)},
        {"common_name", Config::Str("", 0, MAX_NAME_LENGTH)},
        {"issuer_common_name", Config::Str("", 0, MAX_NAME_LENGTH)},
        {"serial", Config::Str("", 0, 2 * MBEDTLS_X509_RFC5280_MAX_SERIAL_LEN)},
        {"not_before", Config::Str("", 0, 20)},
        {"not_after", Config::Str("", 0, 20)},
        {"fingerprint_sha256", Config::Str("", 0, 2 * SHA256_LENGTH)},
        {"root_fingerprint_sha256", Config::Str("", 0, 2 * SHA256_LENGTH)},
    });
}

void KeyStore::pre_setup()
{
    state = Config::Object({
        {slots[SLOT_DEVICE].name, slot_state()},
        {slots[SLOT_PE].name, slot_state()},
    });

    config = ConfigRoot{Config::Object({
        {"server_url", Config::Str(OPTIONS_KEY_STORE_SERVER_URL(), 0, MAX_SERVER_URL_LENGTH)},
        {"cert_id", Config::Int(-1, -1, MAX_CERT_ID)},
    }), [](Config &update, ConfigSource /*source*/) -> String {
        const String &url = update.get("server_url")->asString();

        if (url.length() > 0 && !url.startsWith("https://")) {
            return "HTTPS required for key server URL";
        }

        return "";
    }};

    pe_request_state = Config::Object({
        {"state", Config::Enum(PERequestState::Idle)},
        {"message", Config::Str("", 0, 96)},
        {"contact_support", Config::Bool(false)},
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

    api.restorePersistentConfig("key_store/config", &config);
    update_state();

    initialized = true;
}

void KeyStore::update_state()
{
    FactoryFS factory;
    Rng rng;
    const bool usable = factory.mounted && rng.seed();
    auto chain = heap_alloc_array<uint8_t>(MAX_CHAIN_FILE_LENGTH);
    bool has_protected_key = false;

    for (const Slot &slot : slots) {
        Config *slot_state = static_cast<Config *>(state.get(slot.name));
        char public_key_hex[2 * SHA256_LENGTH + 1] = "";
        char subject[MAX_SUBJECT_LENGTH] = "";
        char common_name[MAX_NAME_LENGTH + 1] = "";
        char issuer_common_name[MAX_NAME_LENGTH + 1] = "";
        char serial[2 * MBEDTLS_X509_RFC5280_MAX_SERIAL_LEN + 1] = "";
        char not_before[21] = "";
        char not_after[21] = "";
        char fingerprint[2 * SHA256_LENGTH + 1] = "";
        char root_fingerprint[2 * SHA256_LENGTH + 1] = "";
        uint8_t hash[SHA256_LENGTH];
        bool has_key = false;
        bool has_certificate = false;

        if (usable) {
            Key key;

            if (load_key(factory.fs, slot, &key, &rng).ok() && public_key_sha256(&key.pk, hash)) {
                has_key = true;
                to_hex(hash, sizeof(hash), false, public_key_hex);
            }

            const int subject_len = read_file(factory.fs, slot.subject_path, reinterpret_cast<uint8_t *>(subject), sizeof(subject) - 1);
            subject[subject_len > 0 ? subject_len : 0] = '\0';
        }

        const int chain_len = usable && chain != nullptr ? read_file(factory.fs, slot.chain_path, chain.get(), MAX_CHAIN_FILE_LENGTH) : -1;

        if (chain_len > 0) {
            const uint8_t *der;
            int der_len = read_chain_certificate(chain.get(), static_cast<size_t>(chain_len), 0, &der);
            Certificates leaf;

            if (der_len > 0 && mbedtls_x509_crt_parse_der(&leaf.crt, der, static_cast<size_t>(der_len)) == 0) {
                has_certificate = true;
                get_common_name(&leaf.crt.subject, common_name);
                get_common_name(&leaf.crt.issuer, issuer_common_name);
                format_time(leaf.crt.valid_from, not_before);
                format_time(leaf.crt.valid_to, not_after);

                const uint8_t *serial_bytes = leaf.crt.serial.p;
                size_t serial_len = leaf.crt.serial.len;

                while (serial_len > 1 && *serial_bytes == 0) {
                    ++serial_bytes;
                    --serial_len;
                }

                if (serial_len <= MBEDTLS_X509_RFC5280_MAX_SERIAL_LEN) {
                    to_hex(serial_bytes, serial_len, true, serial);
                }

                sha256(der, static_cast<size_t>(der_len), hash);
                to_hex(hash, sizeof(hash), false, fingerprint);

                size_t last = 0;

                while (read_chain_certificate(chain.get(), static_cast<size_t>(chain_len), last + 1, &der) > 0) {
                    ++last;
                }

                der_len = read_chain_certificate(chain.get(), static_cast<size_t>(chain_len), last, &der);
                sha256(der, static_cast<size_t>(der_len), hash);
                to_hex(hash, sizeof(hash), false, root_fingerprint);
            }
        }

        // A key file that cannot be parsed still counts. It has to be erased as well.
        has_protected_key |= slot.is_protected && (has_key || (usable && factory.fs.exists(slot.key_path)));

        slot_state->get("key")->updateBool(has_key);
        slot_state->get("public_key_sha256")->updateString(public_key_hex);
        slot_state->get("csr_subject")->updateString(subject);
        slot_state->get("certificate")->updateBool(has_certificate);
        slot_state->get("common_name")->updateString(common_name);
        slot_state->get("issuer_common_name")->updateString(issuer_common_name);
        slot_state->get("serial")->updateString(serial);
        slot_state->get("not_before")->updateString(not_before);
        slot_state->get("not_after")->updateString(not_after);
        slot_state->get("fingerprint_sha256")->updateString(fingerprint);
        slot_state->get("root_fingerprint_sha256")->updateString(root_fingerprint);
    }

    protected_key_present = has_protected_key;
}

bool KeyStore::erase_protected_keys()
{
    bool erased = true;

    {
        FactoryFS factory;
        Rng rng;

        // Without a file system there is no key that this module could have stored.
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

// The owner retries by switching ISO 15118-20 off and on again.
void KeyStore::finish_pe_request(PERequestState result, const char *message, bool contact_support)
{
    response = nullptr;
    response_len = 0;
    pe_nonce = "";

    pe_request_state.get("state")->updateEnum(result);
    pe_request_state.get("message")->updateString(message);
    pe_request_state.get("contact_support")->updateBool(result == PERequestState::Failed && contact_support);

    switch (result) {
    case PERequestState::Issued:
        logger.printfln("ISO 15118-20 certificate is installed");
        break;

    case PERequestState::Pending:
        logger.printfln("ISO 15118-20 certificate was requested but is not issued yet. Switch ISO 15118-20 off and on again later to get it");
        break;

    case PERequestState::Failed:
        if (contact_support) {
            logger.printfln("Could not get the ISO 15118-20 certificate: %s. A retry will not help, please contact support", message);
        }
        else {
            logger.printfln("Could not get the ISO 15118-20 certificate: %s. Switch ISO 15118-20 off and on again later to retry", message);
        }
        break;

    case PERequestState::Idle:
    case PERequestState::InProgress:
    default:
        break;
    }
}

// Sends one of the signed requests to the key server and hands over the JSON response.
void KeyStore::post_signed_request(const char *path, const char *purpose, bool with_pe_csr, std::function<void(JsonObjectConst)> &&handler)
{
    auto body = heap_alloc_array<char>(2 * MAX_PEM_LENGTH);
    response = heap_alloc_array<char>(MAX_RESPONSE_LENGTH);
    response_len = 0;

    if (body == nullptr || response == nullptr) {
        finish_pe_request(PERequestState::Failed, "Out of memory");
        return;
    }

    TFJsonSerializer json{body.get(), 2 * MAX_PEM_LENGTH};
    const Status status = create_signed_request(&json, purpose, with_pe_csr, pe_nonce.length() > 0 ? pe_nonce.c_str() : nullptr);
    const size_t body_len = status.ok() ? json.end() : 0;

    if (!status.ok() || body_len >= 2 * MAX_PEM_LENGTH) {
        finish_pe_request(PERequestState::Failed, status.ok() ? "Request is too long" : status.message, status.ok() || needs_support(status));
        return;
    }

    String url = config.get("server_url")->asString();

    if (!url.endsWith("/")) {
        url += "/";
    }

    url += path;

    https_client.set_header("Content-Type", "application/json");
    https_client.post_async(url.c_str(), config.get("cert_id")->asInt(), body.get(), body_len, [this, handler = std::move(handler)](AsyncHTTPSClientEvent *client_event) {
        switch (client_event->type) {
        case AsyncHTTPSClientEventType::Error:
            if (client_event->error == AsyncHTTPSClientError::HTTPStatusError) {
                char message[64];
                bool contact_support = true;

                switch (client_event->error_http_status) {
                case 400:
                    snprintf(message, sizeof(message), "Key server refused the request");
                    break;

                case 403:
                    snprintf(message, sizeof(message), "Key server does not accept the device certificate");
                    break;

                case 409:
                    snprintf(message, sizeof(message), "Key server has another key for this device");
                    break;

                case 422:
                    snprintf(message, sizeof(message), "Certificate request was rejected");
                    break;

                case 429:
                    snprintf(message, sizeof(message), "Too many requests to the key server");
                    contact_support = false;
                    break;

                default:
                    snprintf(message, sizeof(message), "Key server answered with HTTP status %d", client_event->error_http_status);
                    contact_support = false;
                    break;
                }

                finish_pe_request(PERequestState::Failed, message, contact_support);
            }
            else {
                finish_pe_request(PERequestState::Failed, translate_error(client_event));
            }

            break;

        case AsyncHTTPSClientEventType::Data:
            if (response != nullptr && response_len + client_event->data_chunk_len < MAX_RESPONSE_LENGTH) {
                memcpy(response.get() + response_len, client_event->data_chunk, client_event->data_chunk_len);
                response_len += client_event->data_chunk_len;
            }
            else {
                response = nullptr;
            }

            break;

        case AsyncHTTPSClientEventType::Aborted:
            finish_pe_request(PERequestState::Failed, "Request was aborted");
            break;

        case AsyncHTTPSClientEventType::Finished:
            // The client is only free again after this callback has returned.
            task_scheduler.scheduleOnce([this, handler]() {
                DynamicJsonDocument doc{2048};

                if (response == nullptr || deserializeJson(doc, response.get(), response_len) != DeserializationError::Ok || !doc.is<JsonObject>()) {
                    finish_pe_request(PERequestState::Failed, "Key server sent an invalid response");
                    return;
                }

                handler(doc.as<JsonObjectConst>());
            });

            break;

        case AsyncHTTPSClientEventType::Redirect:
        default:
            break;
        }
    });
}

void KeyStore::send_pe_certificate_request()
{
    post_signed_request(PE_REQUEST_PATH, PE_REQUEST_PURPOSE, true, [this](JsonObjectConst answer) {
        const char *answer_state = answer["state"] | "";

        if (strcmp(answer_state, "pending") == 0) {
            finish_pe_request(PERequestState::Pending, "");
            return;
        }

        if (strcmp(answer_state, "issued") != 0) {
            finish_pe_request(PERequestState::Failed, "Key server did not issue a certificate", true);
            return;
        }

        const Status status = install_chain(slots[SLOT_PE], answer["certificate"], answer["chain"], answer["root"]);
        update_state();

        if (!status.ok()) {
            finish_pe_request(PERequestState::Failed, status.message, needs_support(status));
            return;
        }

        finish_pe_request(PERequestState::Issued, "");
    });
}

// Gets a certificate for the PE key from the key server. The PE key is created
// first if it does not exist. The key server tells which subject it expects
// and hands out the nonce for the certificate request.
void KeyStore::request_pe_certificate(String &errmsg)
{
    if (config.get("server_url")->asString().length() == 0) {
        errmsg = "No key server configured";
        return;
    }

    if (https_client.is_busy() || pe_request_state.get("state")->asEnum<PERequestState>() == PERequestState::InProgress) {
        errmsg = "A request is already in progress";
        return;
    }

    if (!state.get(slots[SLOT_DEVICE].name)->get("certificate")->asBool() || !state.get(slots[SLOT_DEVICE].name)->get("key")->asBool()) {
        errmsg = "No device certificate";
        finish_pe_request(PERequestState::Failed, "This charger has no device certificate", true);
        return;
    }

    pe_request_state.get("state")->updateEnum(PERequestState::InProgress);
    pe_request_state.get("message")->updateString("");
    pe_request_state.get("contact_support")->updateBool(false);
    pe_nonce = "";

    post_signed_request(PE_SUBJECT_PATH, PE_SUBJECT_PURPOSE, false, [this](JsonObjectConst answer) {
        const char *nonce = answer["nonce"] | "";

        if (!is_nonce(nonce)) {
            finish_pe_request(PERequestState::Failed, "Key server sent no valid nonce", true);
            return;
        }

        pe_nonce = nonce;

        if (state.get(slots[SLOT_PE].name)->get("key")->asBool()) {
            send_pe_certificate_request();
            return;
        }

        char subject[MAX_SUBJECT_LENGTH];
        auto csr_pem = heap_alloc_array<char>(MAX_PEM_LENGTH);

        if (answer["pe_subject"].isNull() || !build_subject(answer["pe_subject"], subject)) {
            finish_pe_request(PERequestState::Failed, "Key server sent an invalid subject", true);
            return;
        }

        if (csr_pem == nullptr) {
            finish_pe_request(PERequestState::Failed, "Out of memory");
            return;
        }

        const Status status = generate_key(slots[SLOT_PE], subject, false, csr_pem.get(), MAX_PEM_LENGTH);
        update_state();

        if (!status.ok()) {
            finish_pe_request(PERequestState::Failed, status.message, needs_support(status));
            return;
        }

        send_pe_certificate_request();
    });
}

void KeyStore::iso15118_switched_on()
{
    const Config *pe = static_cast<const Config *>(state.get(slots[SLOT_PE].name));

    // An erased key leaves its certificate behind.
    if (pe->get("key")->asBool() && pe->get("certificate")->asBool()) {
        return;
    }

    if (config.get("server_url")->asString().length() == 0) {
        logger.printfln("No key server configured, cannot request the ISO 15118-20 certificate");
        return;
    }

    // Failures are written to the event log by finish_pe_request.
    String errmsg;
    request_pe_certificate(errmsg);
}

// Parses the request body in place. The document points into the body.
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
    api.addState("key_store/pe_request_state", &pe_request_state);
    api.addPersistentConfig("key_store/config", &config);

    api.addCommand("key_store/request_pe_certificate", Config::Null(), {}, [this](Language /*language*/, String &errmsg) {
        this->request_pe_certificate(errmsg);
    }, true);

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

    // The normal firmware only sends this request to the key server itself.
    // Handing it out would let anybody in the network use the device key.
    // The station gets the nonce from the key server with the device certificate.
    server.on("/key_store/pe_request", HTTP_PUT, [](WebServerRequest request) {
        std::unique_ptr<char[]> body;
        DynamicJsonDocument doc{256};
        Status status = receive_json(request, &body, &doc);

        if (!status.ok()) {
            return request.send_plain(status.code, status.message);
        }

        const char *nonce = doc["nonce"] | "";

        if (!is_nonce(nonce)) {
            return request.send_plain(400, "nonce is missing or invalid");
        }

        auto buf = heap_alloc_array<char>(2 * MAX_PEM_LENGTH);

        if (buf == nullptr) {
            return request.send_plain(500, "Out of memory");
        }

        TFJsonSerializer json{buf.get(), 2 * MAX_PEM_LENGTH};
        status = create_signed_request(&json, PE_REQUEST_PURPOSE, true, nonce);

        if (!status.ok()) {
            return request.send_plain(status.code, status.message);
        }

        if (json.end() >= 2 * MAX_PEM_LENGTH) {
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

void KeyStore::register_events()
{
#if MODULE_EVENT_AVAILABLE() && MODULE_ISO15118_AVAILABLE()
    // Only a switch from off to on starts a request. The state at boot does not.
    event.registerEvent("iso15118/config", {"charge_via_iso15118"}, [this, was_on = -1](const Config *charge_via_iso15118) mutable {
        const int on = charge_via_iso15118->asBool() ? 1 : 0;

        if (was_on == 0 && on == 1) {
            this->iso15118_switched_on();
        }

        was_on = on;
        return EventResult::OK;
    });
#endif
}
