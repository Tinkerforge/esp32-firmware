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

#include "pe_certificate_request.h"

#include <TFJson.h>

#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "tools.h"
#include "options.h"
#include "gcc_warnings.h"

#if MODULE_KEY_STORE_AVAILABLE()

#define PE_REQUEST_PATH "v1/pe-certificate"
#define PE_SUBJECT_PATH "v1/pe-subject"
#define MAX_SERVER_URL_LENGTH 128
#define MAX_RESPONSE_LENGTH 16384

#if !MODULE_CERTS_AVAILABLE()
#define MAX_CERT_ID -1
#endif

static bool needs_support(const KeyStoreStatus &status)
{
    return status.code != 409 && strcmp(status.message, "Out of memory") != 0;
}

void PeCertificateRequest::pre_setup()
{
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
        {"pe_id", Config::Str("", 0, 64)},
        {"not_after", Config::Uint32(0)}, // UTC minutes since the Unix epoch
    });
}

void PeCertificateRequest::set_certificate(const char *pe_id, uint32_t not_after)
{
    pe_request_state.get("pe_id")->updateString(pe_id);
    pe_request_state.get("not_after")->updateUint(not_after);
}

void PeCertificateRequest::setup()
{
    api.restorePersistentConfig("key_store/config", &config);
}

void PeCertificateRequest::finish_pe_request(PERequestState result, const char *message, bool contact_support)
{
    // Errors can arrive inside the client callback. Keep it alive until it returns.
    if (active) {
        task_scheduler.scheduleOnce([this]() { active.reset(); });
    }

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

void PeCertificateRequest::post_signed_request(const char *nonce, std::function<void(JsonObjectConst)> &&handler)
{
    auto body = heap_alloc_array<char>(KeyStore::SIGNED_REQUEST_CAPACITY);

    if (body == nullptr) {
        finish_pe_request(PERequestState::Failed, "Out of memory");
        return;
    }

    TFJsonSerializer json{body.get(), KeyStore::SIGNED_REQUEST_CAPACITY};
    const auto mode = active->polls ? KeyStore::PERequestMode::Poll : KeyStore::PERequestMode::Queue;
    const KeyStoreStatus status = KeyStore::create_pe_request(&json, nonce, mode);
    const size_t body_len = status.ok() ? json.end() : 0;

    if (!status.ok() || body_len >= KeyStore::SIGNED_REQUEST_CAPACITY) {
        finish_pe_request(PERequestState::Failed, status.ok() ? "Request is too long" : status.message, status.ok() || needs_support(status));
        return;
    }

    // The nonce points into the previous response until signing completes.
    String url = config.get("server_url")->asString();

    if (!url.endsWith("/")) {
        url += "/";
    }

    url += (nonce == nullptr ? PE_SUBJECT_PATH : PE_REQUEST_PATH);

    if (!active->response) {
        active->response = heap_alloc_array<char>(MAX_RESPONSE_LENGTH);
    }
    active->response_len = 0;
    if (!active->response) {
        finish_pe_request(PERequestState::Failed, "Out of memory");
        return;
    }

    active->client.set_header("Content-Type", "application/json");
    active->client.post_async(url.c_str(), config.get("cert_id")->asInt(), body.get(), body_len, [this, handler = std::move(handler)](AsyncHTTPSClientEvent *client_event) {
        if (pe_request_state.get("state")->asEnum<PERequestState>() != PERequestState::InProgress) {
            return;
        }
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
            if (active->response && client_event->data_chunk_len < MAX_RESPONSE_LENGTH - active->response_len) {
                memcpy(active->response.get() + active->response_len, client_event->data_chunk, client_event->data_chunk_len);
                active->response_len += client_event->data_chunk_len;
            }
            else {
                active->response.reset();
            }

            break;

        case AsyncHTTPSClientEventType::Aborted:
            finish_pe_request(PERequestState::Failed, "Request was aborted");
            break;

        case AsyncHTTPSClientEventType::Finished:
            // The client is only free again after this callback has returned.
            task_scheduler.scheduleOnce([this, handler]() {
                DynamicJsonDocument doc{2048};

                if (!active->response || deserializeJson(doc, active->response.get(), active->response_len) != DeserializationError::Ok || !doc.is<JsonObject>()) {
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

void PeCertificateRequest::send_pe_certificate_request(const char *nonce)
{
    post_signed_request(nonce, [this](JsonObjectConst answer) {
        const char *answer_state = answer["state"] | "";

        if (strcmp(answer_state, "pending") == 0) {
            const char *next = answer["nonce"] | "";
            if (active->polls < 20 && KeyStore::is_valid_nonce(next)) {
                const auto delay = active->polls == 0 ? 5_s : active->polls == 1 ? 10_s : 20_s;
                ++active->polls;
                task_scheduler.scheduleOnce([this, token = String(next)]() {
                    send_pe_certificate_request(token.c_str());
                }, delay);
                active->response.reset();
                return;
            }
            finish_pe_request(PERequestState::Pending, "");
            return;
        }

        if (strcmp(answer_state, "issued") != 0) {
            finish_pe_request(PERequestState::Failed, "Key server did not issue a certificate", true);
            return;
        }

        const KeyStoreStatus status = key_store.install_pe_chain(answer["certificate"], answer["chain"], answer["root"]);

        if (!status.ok()) {
            finish_pe_request(PERequestState::Failed, status.message, needs_support(status));
            return;
        }

        finish_pe_request(PERequestState::Issued, "");
    });
}

void PeCertificateRequest::request_pe_certificate(String &errmsg)
{
#if OPTIONS_KEY_STORE_LAB_MODE()
    errmsg = "PE issuance disabled on the test fixture";
    return;
#endif
    if (config.get("server_url")->asString().length() == 0) {
        errmsg = "No key server configured";
        return;
    }

    if (active) {
        errmsg = "A request is already in progress";
        return;
    }

    if (!key_store.has_device_identity()) {
        errmsg = "No device certificate";
        finish_pe_request(PERequestState::Failed, "This charger has no device certificate", true);
        return;
    }

    active.reset(new (std::nothrow) Request);
    if (!active) {
        errmsg = "Out of memory";
        finish_pe_request(PERequestState::Failed, "Out of memory");
        return;
    }
    pe_request_state.get("state")->updateEnum(PERequestState::InProgress);
    pe_request_state.get("message")->updateString("");
    pe_request_state.get("contact_support")->updateBool(false);

    post_signed_request(nullptr, [this](JsonObjectConst answer) {
        const char *nonce = answer["nonce"] | "";

        if (!KeyStore::is_valid_nonce(nonce)) {
            finish_pe_request(PERequestState::Failed, "Key server sent no valid nonce", true);
            return;
        }

        if (!key_store.has_pe_key()) {
            const KeyStoreStatus status = key_store.create_pe_key(answer["pe_subject"]);
            if (!status.ok()) {
                finish_pe_request(PERequestState::Failed, status.message, needs_support(status));
                return;
            }
        }

        send_pe_certificate_request(nonce);
    });
}

void PeCertificateRequest::iso15118_switched_on()
{
    if (key_store.has_pe_identity()) {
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

void PeCertificateRequest::register_urls()
{
    api.addState("key_store/pe_request_state", &pe_request_state);
    api.addPersistentConfig("key_store/config", &config);

    api.addCommand("key_store/request_pe_certificate", Config::Null(), {}, [this](Language /*language*/, String &errmsg) {
        this->request_pe_certificate(errmsg);
    }, true);
}

void PeCertificateRequest::register_events()
{
    // Restoring an enabled setting at boot must not trigger issuance.
    event.registerEvent("iso15118/config", {"charge_via_iso15118"}, [this, was_on = -1](const Config *charge_via_iso15118) mutable {
        const int on = charge_via_iso15118->asBool() ? 1 : 0;

        if (was_on == 0 && on == 1) {
            this->iso15118_switched_on();
        }

        was_on = on;
        return EventResult::OK;
    });
}

#endif
