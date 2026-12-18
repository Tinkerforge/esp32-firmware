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

#include "remote_access.h"
#include "event_log_prefix.h"
#include "generated/module_dependencies.h"

#include "options.h"
#include "gcc_warnings.h"

#if OPTIONS_REMOTE_ACCESS_DEVICE_PROVISIONING()

#if signature_sodium_public_key_length == 0 || !MODULE_KEY_STORE_AVAILABLE()
#error Device provisioning requires a signed build with Key Store
#endif

#if OPTIONS_KEY_STORE_LAB_MODE()
#include "modules/field_lab/field_lab.h"
#endif

static constexpr uint32_t provisioning_minutes = 120;

void RemoteAccess::track_provisioning_user(const char *uuid)
{
    config.get("provisioning_refusal")->updateString("");
    config.get("provisioning_user_uuid")->updateString(uuid);
    config.get("provisioning_until")->updateUint(rtc.timestamp_minutes() + provisioning_minutes);
    config.get("enable")->updateBool(true);
}

bool RemoteAccess::provisioning_active() const
{
    const uint32_t until = config.get("provisioning_until")->asUint();
    const uint32_t now = rtc.timestamp_minutes();
    return !config.get("provisioning_user_uuid")->asString().isEmpty() && config.get("provisioning_refusal")->asString().isEmpty() &&
           now != 0 && now < until && until - now <= provisioning_minutes;
}

void RemoteAccess::clear_provisioning_user(const String &uuid)
{
    if (config.get("provisioning_user_uuid")->asString() == uuid) {
        config.get("provisioning_user_uuid")->updateString("");
        config.get("provisioning_until")->updateUint(0);
    }
}

void RemoteAccess::expire_provisioning_user()
{
    const String &uuid = config.get("provisioning_user_uuid")->asString();
    // Allow time for clock synchronization after OTA without extending access indefinitely.
    if (uuid.isEmpty() || provisioning_active() || (rtc.timestamp_minutes() == 0 && now_us() < 90_s)) {
        return;
    }
    uint8_t id;
    if (get_user_id(uuid).try_unwrap(&id)) {
        remove_user(id);
        return;
    }
    clear_provisioning_user(uuid);
    api.writeConfig("remote_access/config", &config);
}

void RemoteAccess::register_provisioning_urls()
{
    // The UI needs the refusal reason after account removal.
    server.on("/remote_access/provisioning_refused", HTTP_PUT, [this](WebServerRequest request) {
        char reason[8] = {};
        const size_t len = request.contentLength();
        if (!provisioning_active() || len == 0 || len >= sizeof(reason) || request.receive(reason, len) != static_cast<int>(len) ||
            !((len == 3 && memcmp(reason, "key", 3) == 0) || (len == 7 && memcmp(reason, "support", 7) == 0) ||
              (len == 5 && memcmp(reason, "limit", 5) == 0) || (len == 7 && memcmp(reason, "version", 7) == 0))) {
            return request.send_plain(409, "Expected an active provisioning request and refusal reason");
        }
        config.get("provisioning_refusal")->updateString(reason);
        api.writeConfig("remote_access/config", &config);
        if (strcmp(reason, "limit") == 0) {
            logger.printfln("Device certificate issuance limit reached. Please try again later.");
        } else if (strcmp(reason, "version") == 0) {
            logger.printfln("Device provisioning unavailable for the installed firmware version.");
        } else {
            logger.printfln("Device provisioning refused (%s). Please contact Tinkerforge support.", reason);
        }
        // Local expiry covers failed removal via the relay.
        return request.send_plain(200);
    });

    server.on("/remote_access/provision", HTTP_PUT, [this](WebServerRequest request) {
        const Config *evse = api.getState("evse/state", false);
        const Config *store = api.getState("key_store/state", false);
        if (store == nullptr || (store->get("device")->get("key")->asBool() && store->get("device")->get("certificate")->asBool())) {
            return request.send_plain(409, "Device identity already present or key store unavailable");
        }
        if (evse == nullptr || evse->get("charger_state")->asUint() != 0 || evse->get("iec61851_state")->asUint() != 0) {
            return request.send_plain(409, "Unplug the vehicle before provisioning");
        }
        struct timeval now;
        if (!rtc.clock_synced(&now) || !management_request_allowed || https_client != nullptr ||
            !config.get("provisioning_user_uuid")->asString().isEmpty() || user_already_registered(provisioning_email) ||
            config.get("users")->count() >= OPTIONS_REMOTE_ACCESS_MAX_USERS() ||
            (config.get("users")->count() != 0 && !config.get("enable")->asBool()) ||
            config.get("relay_host")->asString() != OPTIONS_REMOTE_ACCESS_HOST() || config.get("relay_port")->asUint() != 443) {
            return request.send_plain(409, "Check time synchronization, Remote Access settings and free accounts");
        }
        management_request_allowed = false;
        authorization_token = AuthorizationToken{};
        update_registration_state(RegistrationState::InProgress);
#if OPTIONS_KEY_STORE_LAB_MODE()
        response_body = FieldLab::take_invitation();
        parse_service_token(true);
#else
        run_request_with_next_stage("https://kd.warp-charger.com/device-provisioning.token", HTTP_METHOD_GET, nullptr, 0, config,
                                    [this](const Config &/*cfg*/) { parse_service_token(true); });
#endif
        return request.send_plain(200);
    });
}

#elif OPTIONS_PRODUCT_ID_IS_WARP4()

void RemoteAccess::remove_stale_provisioning_user()
{
    // A build without expiry handling must remove any temporary account at boot.
    if (config.get("users")->count() == 0) {
        return;
    }
    ConfigRoot grant = Config::Object({{"provisioning_user_uuid", Config::Str("", 0, 36)}});
    api.restorePersistentConfig("remote_access/config", &grant, API::SavedDefaultConfig::Keep);
    uint8_t id;
    if (get_user_id(grant.get("provisioning_user_uuid")->asString()).try_unwrap(&id)) {
        remove_user(id);
    }
}

#endif
