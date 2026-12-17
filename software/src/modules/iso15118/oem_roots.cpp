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

#include "oem_roots.h"

#include <string.h>
#include <ArduinoJson.h>
#include <TFJson.h>
#include <LittleFS.h>
#include <esp_random.h>

#include "mbedtls/sha256.h"
#include "mbedtls/x509_crt.h"

#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "isotls.h"
#include "options.h"
#include "tools.h"
#include "tools/hexdump.h"
#include "tools/malloc.h"

#include "gcc_warnings.h"

#define OEM_ROOTS_DIRECTORY   "/iso15118/oem_roots"
#define OEM_ROOTS_BUNDLE_PATH OEM_ROOTS_DIRECTORY "/bundle.pem"
#define OEM_ROOTS_TMP_PATH    OEM_ROOTS_DIRECTORY "/bundle.tmp"
#define OEM_ROOTS_STORED_PATH "iso15118/oem_roots_stored"

static constexpr size_t MAX_URL_LENGTH = 128;
static constexpr size_t MAX_ERROR_LENGTH = 96;
static constexpr size_t MAX_META_LENGTH = 512;

// The V2G roots of the credential provider have to fit into the same list.
static constexpr size_t MAX_NAMES_SIZE = ISOTLS::ISO20_CERTIFICATE_AUTHORITIES_CAPACITY - 1024;

static constexpr millis_t CHECK_INTERVAL = 24_h;
static constexpr millis_t CHECK_SOON_DELAY = 10_s;
static constexpr millis_t RETRY_DELAYS[] = {15_min, 1_h, 6_h, 24_h};

static millis_t jitter(millis_t max)
{
    return millis_t{static_cast<int64_t>(esp_random() % static_cast<uint32_t>(max.as<int64_t>()))};
}

// Unusable roots would waste space in CertificateRequest.
static bool is_iso20_root(const mbedtls_x509_crt &cert)
{
    const mbedtls_pk_type_t key_type = mbedtls_pk_get_type(&cert.pk);
    const mbedtls_pk_type_t sig_pk = cert.MBEDTLS_PRIVATE(sig_pk);

    if (key_type == MBEDTLS_PK_ED448) {
        return sig_pk == MBEDTLS_PK_ED448;
    }

    if ((key_type != MBEDTLS_PK_ECKEY) && (key_type != MBEDTLS_PK_ECDSA)) {
        return false;
    }

    const mbedtls_ecp_keypair *key = mbedtls_pk_ec(cert.pk);

    return (key != nullptr) &&
           (key->MBEDTLS_PRIVATE(grp).id == MBEDTLS_ECP_DP_SECP521R1) &&
           (sig_pk == MBEDTLS_PK_ECDSA) &&
           (cert.MBEDTLS_PRIVATE(sig_md) == MBEDTLS_MD_SHA512);
}

const char *OemRoots::validate_bundle(const char *pem, size_t pem_len, BundleInfo *info, const uint8_t *expected_sha256)
{
    if (pem_len == 0 || pem_len > MAX_BUNDLE_SIZE) {
        return "Bundle size is not allowed";
    }

    if (mbedtls_sha256(reinterpret_cast<const uint8_t *>(pem), pem_len, info->sha256, 0) != 0) {
        return "Could not hash the bundle";
    }
    if (expected_sha256 != nullptr && memcmp(info->sha256, expected_sha256, sizeof(info->sha256)) != 0) {
        return "Bundle does not have the announced checksum";
    }

    if (memchr(pem, '\0', pem_len) != nullptr) {
        return "Bundle is not PEM";
    }

    mbedtls_x509_crt chain;
    mbedtls_x509_crt_init(&chain);

    const char *error = nullptr;
    uint32_t count = 0;

    if (mbedtls_x509_crt_parse(&chain, reinterpret_cast<const uint8_t *>(pem), pem_len + 1) != 0) {
        error = "Bundle contains an invalid certificate";
    }

    for (const mbedtls_x509_crt *cert = &chain; error == nullptr && cert != nullptr && cert->raw.p != nullptr; cert = cert->next) {
        ++count;

        if (count > MAX_ROOT_COUNT) {
            error = "Bundle contains too many certificates";
        }
        else if (cert->MBEDTLS_PRIVATE(ca_istrue) == 0) {
            error = "Bundle contains a certificate that is not a CA";
        }
        else if (cert->issuer_raw.len != cert->subject_raw.len || memcmp(cert->issuer_raw.p, cert->subject_raw.p, cert->subject_raw.len) != 0) {
            error = "Bundle contains a certificate that is not a root";
        }
        else if (!is_iso20_root(*cert)) {
            error = "Bundle contains a root that cannot be used for ISO 15118-20";
        }
    }

    if (error == nullptr && count == 0) {
        error = "Bundle contains no certificate";
    }

    if (error == nullptr) {
        auto names = heap_alloc_array<uint8_t>(MAX_NAMES_SIZE);
        size_t names_size = 0;

        if (names == nullptr) {
            error = "Out of memory";
        }
        else {
            error = ISOTLS::encode_iso20_certificate_authorities(&chain, names.get(), MAX_NAMES_SIZE, &names_size);
        }

        if (error == nullptr) {
            static_assert(MAX_ROOT_COUNT <= UINT8_MAX && MAX_NAMES_SIZE <= UINT16_MAX);
            info->size = pem_len;
            info->count = static_cast<uint8_t>(count);
            info->names_size = static_cast<uint16_t>(names_size);
        }
    }

    mbedtls_x509_crt_free(&chain);
    return error;
}

void OemRoots::pre_setup()
{
    config = ConfigRoot{Config::Object({
        {"server_url", Config::Str(OPTIONS_ISO15118_OEM_ROOTS_URL(), 0, MAX_URL_LENGTH)},
        {"cert_id", Config::Int(-1, -1, 7)},
        {"auto_update", Config::Bool(true)},
    }), [this](Config &new_config, ConfigSource source) -> String {
        const String &url = new_config.get("server_url")->asString();

        if (url.length() > 0 && !url.startsWith("https://")) {
            return "The server URL has to start with https://";
        }

        if (source != ConfigSource::File) {
            task_scheduler.scheduleOnce([this]() { check_soon(); });
        }

        return "";
    }};

    state = Config::Object({
        {"state", Config::Enum(OEMRootsUpdateState::Idle)},
        {"error", Config::Str("", 0, MAX_ERROR_LENGTH)},
        {"source", Config::Enum(OEMRootsSource::None)},
        {"version", Config::Uint32(0)},
        {"count", Config::Uint8(0)},
        {"last_update", Config::Uint32(0)},
    });
}

void OemRoots::setup()
{
    api.restorePersistentConfig("iso15118/oem_roots_config", &config);

    load_bundle();

    if (is_auto_update_wanted()) {
        schedule_check(millis_t{1_min} + jitter(9_min));
    }
}

void OemRoots::set_bundle_state(const BundleInfo &info, OEMRootsSource source, uint32_t version, uint32_t last_update)
{
    bundle = info;
    state.get("source")->updateEnum(source);
    state.get("version")->updateUint(version);
    state.get("last_update")->updateUint(last_update);
    state.get("count")->updateUint(info.count);
}

void OemRoots::load_bundle()
{
    if (!LittleFS.exists(OEM_ROOTS_BUNDLE_PATH)) {
        return;
    }

    File file = LittleFS.open(OEM_ROOTS_BUNDLE_PATH, "r");
    const size_t size = file ? file.size() : 0;

    if (size == 0 || size > MAX_BUNDLE_SIZE) {
        logger.printfln("Stored OEM root bundle has an invalid size");
        return;
    }

    auto pem = heap_alloc_array<char>(size + 1);

    if (pem == nullptr || file.read(reinterpret_cast<uint8_t *>(pem.get()), size) != size) {
        logger.printfln("Could not read the stored OEM root bundle");
        return;
    }

    file.close();
    pem[size] = '\0';

    BundleInfo info;
    const char *error = validate_bundle(pem.get(), size, &info);

    if (error != nullptr) {
        logger.printfln("Stored OEM root bundle is not used: %s", error);
        return;
    }

    // A power loss between the two renames may leave an older record.
    StaticJsonDocument<256> meta;
    char hex[65];
    hexdump(info.sha256, sizeof(info.sha256), hex, sizeof(hex), HexdumpCase::Lower);
    File record = LittleFS.open(API::getLittleFSConfigPath(OEM_ROOTS_STORED_PATH), "r");
    if (record && !deserializeJson(meta, record) && meta["sha256"] == hex) {
        const auto source = static_cast<OEMRootsSource>(meta["source"].as<uint8_t>());
        if (source == OEMRootsSource::Server || source == OEMRootsSource::Upload) {
            set_bundle_state(info, source, meta["version"] | 0u, meta["last_update"] | 0u);
            return;
        }
    }
    set_bundle_state(info, OEMRootsSource::Upload, 0, 0);
}

std::unique_ptr<char[]> OemRoots::get_bundle()
{
    if (!has_bundle()) {
        return nullptr;
    }

    File file = LittleFS.open(OEM_ROOTS_BUNDLE_PATH, "r");
    const size_t size = file ? file.size() : 0;

    if (size != bundle.size) {
        return nullptr;
    }

    auto pem = heap_alloc_array<char>(size + 1);

    if (pem == nullptr || file.read(reinterpret_cast<uint8_t *>(pem.get()), size) != size) {
        return nullptr;
    }

    uint8_t digest[32];
    if (mbedtls_sha256(reinterpret_cast<const uint8_t *>(pem.get()), size, digest, 0) != 0 ||
        memcmp(bundle.sha256, digest, sizeof(digest)) != 0) {
        return nullptr;
    }
    pem[size] = '\0';
    return pem;
}

const char *OemRoots::store_bundle(const char *pem, const BundleInfo &info, OEMRootsSource source, uint32_t version)
{
    LittleFS.mkdir("/iso15118");
    LittleFS.mkdir(OEM_ROOTS_DIRECTORY);

    File file = LittleFS.open(OEM_ROOTS_TMP_PATH, "w");
    const bool written = file && file.write(reinterpret_cast<const uint8_t *>(pem), info.size) == info.size;
    file.close();

    if (!written || !LittleFS.rename(OEM_ROOTS_TMP_PATH, OEM_ROOTS_BUNDLE_PATH)) {
        LittleFS.remove(OEM_ROOTS_TMP_PATH);
        return "Could not store the bundle";
    }

    const uint32_t last_update = rtc.timestamp_minutes();
    char hex[65];
    hexdump(info.sha256, sizeof(info.sha256), hex, sizeof(hex), HexdumpCase::Lower);
    StaticJsonDocument<256> meta;
    meta["source"] = static_cast<uint8_t>(source);
    meta["version"] = version;
    meta["sha256"] = hex;
    meta["last_update"] = last_update;
    const String tmp = API::getLittleFSConfigPath(OEM_ROOTS_STORED_PATH, true);
    File record = LittleFS.open(tmp, "w");
    const bool saved = record && serializeJson(meta, record) == measureJson(meta);
    record.close();
    if (!saved || !LittleFS.rename(tmp, API::getLittleFSConfigPath(OEM_ROOTS_STORED_PATH))) {
        logger.printfln("Could not save OEM root bundle metadata");
    }
    set_bundle_state(info, source, version, last_update);

    logger.printfln("Installed OEM root bundle with %lu certificates", static_cast<unsigned long>(info.count));
    iso15118.credentials_changed(false);

    return nullptr;
}

const char *OemRoots::upload_bundle(const char *pem, size_t pem_len)
{
    if (state.get("state")->asEnum<OEMRootsUpdateState>() == OEMRootsUpdateState::InProgress) {
        return "Update in progress, try again later";
    }

    BundleInfo info;
    const char *error = validate_bundle(pem, pem_len, &info);

    if (error != nullptr) {
        return error;
    }

    return store_bundle(pem, info, OEMRootsSource::Upload, 0);
}

void OemRoots::remove_bundle()
{
    LittleFS.remove(OEM_ROOTS_TMP_PATH);
    LittleFS.remove(OEM_ROOTS_BUNDLE_PATH);

    API::removeConfig(OEM_ROOTS_STORED_PATH);
    const bool was_usable = has_bundle();
    set_bundle_state({}, OEMRootsSource::None, 0, 0);

    if (was_usable) {
        logger.printfln("Removed OEM root bundle");
        iso15118.credentials_changed(false);
    }
}

bool OemRoots::is_auto_update_wanted()
{
    return config.get("auto_update")->asBool() &&
           config.get("server_url")->asString().length() > 0 &&
           iso15118.config.get("charge_via_iso15118")->asBool();
}

void OemRoots::schedule_check(millis_t delay)
{
    task_scheduler.cancel(check_task);

    check_task = task_scheduler.scheduleOnce([this]() {
        check_task = 0;

        if (!is_auto_update_wanted()) {
            return;
        }

        String errmsg;
        if (!start_update(errmsg)) {
            schedule_check(RETRY_DELAYS[0]);
        }
    }, delay);
}

void OemRoots::check_soon()
{
    if (is_auto_update_wanted()) {
        failed_checks = 0;
        schedule_check(CHECK_SOON_DELAY);
    }
    else {
        task_scheduler.cancel(check_task);
        check_task = 0;
    }
}

bool OemRoots::start_update(String &errmsg)
{
    if (config.get("server_url")->asString().length() == 0) {
        errmsg = "No server is configured";
        return false;
    }

    if (update) {
        errmsg = "Update already in progress";
        return false;
    }

    update.reset(new (std::nothrow) Update);
    if (!update) {
        errmsg = "Out of memory";
        return false;
    }
    state.get("state")->updateEnum(OEMRootsUpdateState::InProgress);
    state.get("error")->updateString("");

    request("meta", MAX_META_LENGTH, &OemRoots::handle_meta);
    return true;
}

void OemRoots::request(const char *path, size_t capacity, void (OemRoots::*handler)())
{
    update->response = heap_alloc_array<char>(capacity + 1);
    update->response_len = 0;
    update->response_capacity = capacity;
    update->response_overflow = false;

    if (!update->response) {
        finish_update(OEMRootsUpdateState::Failed, "Out of memory");
        return;
    }

    String url = config.get("server_url")->asString();

    if (!url.endsWith("/")) {
        url += "/";
    }

    url += path;

    update->client.download_async(url.c_str(), config.get("cert_id")->asInt(), [this, handler](AsyncHTTPSClientEvent *https_event) {
        if (state.get("state")->asEnum<OEMRootsUpdateState>() != OEMRootsUpdateState::InProgress) {
            return;
        }
        switch (https_event->type) {
        case AsyncHTTPSClientEventType::Error:
            if (https_event->error == AsyncHTTPSClientError::HTTPStatusError) {
                char message[MAX_ERROR_LENGTH];
                snprintf(message, sizeof(message), "Server answered with HTTP status %d", https_event->error_http_status);
                finish_update(OEMRootsUpdateState::Failed, message);
            }
            else {
                finish_update(OEMRootsUpdateState::Failed, translate_error(https_event));
            }

            break;

        case AsyncHTTPSClientEventType::Data:
            if (update->response_overflow || https_event->data_chunk_len > update->response_capacity - update->response_len) {
                update->response_overflow = true;
            }
            else {
                memcpy(update->response.get() + update->response_len, https_event->data_chunk, https_event->data_chunk_len);
                update->response_len += https_event->data_chunk_len;
            }

            break;

        case AsyncHTTPSClientEventType::Aborted:
            finish_update(OEMRootsUpdateState::Failed, "Request was aborted");
            break;

        case AsyncHTTPSClientEventType::Finished:
            // The client is only free again after this callback has returned.
            task_scheduler.scheduleOnce([this, handler]() {
                if (state.get("state")->asEnum<OEMRootsUpdateState>() == OEMRootsUpdateState::InProgress) {
                    (this->*handler)();
                }
            });

            break;

        case AsyncHTTPSClientEventType::Redirect:
        default:
            break;
        }
    });
}

void OemRoots::handle_meta()
{
    StaticJsonDocument<384> doc;

    if (update->response_overflow || deserializeJson(doc, update->response.get(), update->response_len) != DeserializationError::Ok || !doc.is<JsonObject>()) {
        finish_update(OEMRootsUpdateState::Failed, "Server sent invalid bundle information");
        return;
    }

    const char *sha256 = doc["sha256"] | "";
    update->offered_version = doc["version"] | 0u;
    update->offered_count = doc["count"] | 0u;
    update->offered_size = doc["size"] | 0u;

    if (update->offered_version == 0 || strlen(sha256) != 64 || strspn(sha256, "0123456789abcdef") != 64 ||
        hexload(sha256, 64, update->offered_sha256, sizeof(update->offered_sha256)) != 32 ||
        update->offered_count == 0 || update->offered_count > MAX_ROOT_COUNT ||
        update->offered_size == 0 || update->offered_size > MAX_BUNDLE_SIZE) {
        finish_update(OEMRootsUpdateState::Failed, "Server sent invalid bundle information");
        return;
    }

    if (has_bundle() && memcmp(bundle.sha256, update->offered_sha256, sizeof(bundle.sha256)) == 0) {
        finish_update(OEMRootsUpdateState::Ok, "");
        return;
    }

    if (has_bundle() && state.get("source")->asEnum<OEMRootsSource>() == OEMRootsSource::Server && update->offered_version <= state.get("version")->asUint()) {
        finish_update(OEMRootsUpdateState::Failed, "Server offers a bundle that is not newer than the installed one");
        return;
    }

    request("bundle", update->offered_size, &OemRoots::handle_bundle);
}

void OemRoots::handle_bundle()
{
    if (update->response_overflow || update->response_len != update->offered_size) {
        finish_update(OEMRootsUpdateState::Failed, "Bundle does not have the announced size");
        return;
    }

    update->response[update->response_len] = '\0';
    BundleInfo info;
    const char *error = validate_bundle(update->response.get(), update->response_len, &info, update->offered_sha256);

    if (error == nullptr && info.count != update->offered_count) {
        error = "Bundle does not have the announced number of certificates";
    }

    if (error == nullptr) {
        error = store_bundle(update->response.get(), info, OEMRootsSource::Server, update->offered_version);
    }

    finish_update(error == nullptr ? OEMRootsUpdateState::Ok : OEMRootsUpdateState::Failed, error == nullptr ? "" : error);
}

void OemRoots::finish_update(OEMRootsUpdateState result, const char *error)
{
    // Errors can arrive inside the client callback. Keep it alive until it returns.
    task_scheduler.scheduleOnce([this]() { update.reset(); });

    state.get("state")->updateEnum(result);
    state.get("error")->updateString(error);

    millis_t delay;

    if (result == OEMRootsUpdateState::Ok) {
        failed_checks = 0;
        delay = CHECK_INTERVAL + jitter(1_h);
    }
    else {
        iso15118.trace("OEM roots: Update failed: %s", error);
        delay = RETRY_DELAYS[failed_checks];
        if (failed_checks < ARRAY_SIZE(RETRY_DELAYS) - 1) {
            ++failed_checks;
        }
    }

    if (is_auto_update_wanted()) {
        schedule_check(delay);
    }
}

void OemRoots::register_urls()
{
    api.addPersistentConfig("iso15118/oem_roots_config", &config);
    api.addState("iso15118/oem_roots_state", &state);

    server.on("/iso15118/oem_roots_details", HTTP_GET, [this](WebServerRequest request) {
        char hex[65] = {};
        if (has_bundle()) {
            hexdump(bundle.sha256, sizeof(bundle.sha256), hex, sizeof(hex), HexdumpCase::Lower);
        }
        char buf[160];
        TFJsonSerializer json{buf, sizeof(buf)};
        json.addObject();
        json.addMemberString("sha256", hex);
        json.addMemberNumber("size", static_cast<uint32_t>(bundle.size));
        json.addMemberNumber("names_size", bundle.names_size);
        json.endObject();
        json.end();
        return request.send_json(200, json);
    });

    api.addCommand("iso15118/oem_roots_update", Config::Null(), {}, [this](Language /*language*/, String &errmsg) {
        start_update(errmsg);
    }, true);

    api.addCommand("iso15118/oem_roots_remove", Config::Null(), {}, [this](Language /*language*/, String &errmsg) {
        if (state.get("state")->asEnum<OEMRootsUpdateState>() == OEMRootsUpdateState::InProgress) {
            errmsg = "Update in progress, try again later";
            return;
        }

        remove_bundle();
    }, true);

    server.on_HTTPThread("/iso15118/oem_roots_upload", HTTP_POST, [this](WebServerRequest request) {
        const size_t content_len = request.contentLength();

        if (content_len == 0 || content_len > MAX_BUNDLE_SIZE) {
            return request.send_plain(400, "Bundle size is not allowed");
        }

        auto pem = heap_alloc_array<char>(content_len + 1);

        if (pem == nullptr) {
            return request.send_plain(500, "Out of memory");
        }

        size_t received = 0;
        while (received < content_len) {
            const int ret = request.receive(pem.get() + received, content_len - received);
            if (ret <= 0) {
                return request.send_plain(400, "Could not receive the bundle");
            }
            received += static_cast<size_t>(ret);
        }

        pem[received] = '\0';
        const char *error = "Timeout";
        const bool done = task_scheduler.await([this, &pem, content_len, &error]() {
            error = upload_bundle(pem.get(), content_len);
        });

        if (!done) {
            return request.send_plain(500, "Timeout");
        }

        if (error != nullptr) {
            return request.send_plain(400, error);
        }

        return request.send_plain(200, "");
    });
}
