/* esp32-firmware
 * Copyright (C) 2026 Frederic Henrichs <frederic@tinkerforge.com>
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

#include "charge_authorization.h"
#include "generated/module_dependencies.h"
#include "modules/cm_networking/generated/cm_auth_type.enum.h"

void ChargeAuthorization::pre_setup()
{
    auth_prototypes[0] = {CMAuthType::None, *Config::Null()};
    auth_prototypes[1] = {CMAuthType::Lost, *Config::Null()};
    auth_prototypes[2] = {CMAuthType::NFC, Config::Object({
        {"tag_id", Config::Str("", 0, NFC_TAG_ID_STRING_LENGTH)},
        {"tag_type", Config::Uint8(0)}
    })};
    auth_prototypes[3] = {CMAuthType::InjectedNFC, Config::Object({
        {"tag_id", Config::Str("", 0, NFC_TAG_ID_STRING_LENGTH)},
        {"tag_type", Config::Uint8(0)}
    })};
    auth_prototypes[4] = {CMAuthType::EV, Config::Object({
        {"mac", Config::Str("", 0, 17)}
    })};
    auth_prototypes[5] = {CMAuthType::InjectedEV, Config::Object({
        {"mac", Config::Str("", 0, 17)}
    })};

    last_seen_auth_prototype = Config::Object({
        {"seen_at", Config::Uptime()},
        {"auth_info", Config::Union<CMAuthType>(
            *Config::Null(),
            CMAuthType::None,
            auth_prototypes,
            ARRAY_SIZE(auth_prototypes)
        )}
    });

    last_seen_authentications = Config::Array(
        {},
        &last_seen_auth_prototype,
        LAST_AUTH_LIST_LENGTH,
        LAST_AUTH_LIST_LENGTH
    );
}

void ChargeAuthorization::setup()
{
    initialized = true;

    for (size_t i = 0; i < LAST_AUTH_LIST_LENGTH; ++i)
        last_seen_authentications.add();
}

void ChargeAuthorization::notify_auth(int16_t user_id, millis_t seen_at, CMAuthType auth_type, int action, const Config::ConfVariant &auth_info)
{
    size_t insert_at = 0;

    for (size_t i = 0; i < LAST_AUTH_LIST_LENGTH; ++i) {
        // Empty slots have a seen_at timestamp of 0.
        // This is always less than now_us()
        if (last_seen_authentications.get(i)->get("seen_at")->asUptime() >= seen_at)
            continue;

        insert_at = i;
        break;
    }

    for (int i = LAST_AUTH_LIST_LENGTH - 1; i > insert_at; --i) {
        Config *src = static_cast<Config *>(last_seen_authentications.get(i - 1));
        Config *dst = static_cast<Config *>(last_seen_authentications.get(i));
        *dst = *src;
    }

    auto dst = last_seen_authentications.get(insert_at);
    dst->get("seen_at")->updateUptime(seen_at);
    dst->get("auth_info")->changeUnionVariant(auth_type);
    static_cast<Config *>(dst->get("auth_info")->get())->value = auth_info;

    bool blink_handled = false;
#if MODULE_OCPP_AVAILABLE()
    // TODO: this is a hack but good enough for now.
    if (auth_type == CMAuthType::NFC || auth_type == CMAuthType::InjectedNFC) {
        char buf_ocpp[NFC_TAG_ID_STRING_WITHOUT_SEPARATOR_LENGTH + 1];
        remove_separator(dst->get("auth_info")->get()->get("tag_id")->asEphemeralCStr(), buf_ocpp);
        blink_handled = ocpp.on_tag_seen(buf_ocpp);
    } else if (auth_type == CMAuthType::EV || auth_type == CMAuthType::InjectedEV) {
        // There seems to be consensus to send the MAC address "01:02:03:04:05:06" as "VID:010203040506"
        // See for example:
        // https://github.com/Autocharge-EV/Autocharge/blob/master/autocharge-final.pdf
        // https://cdn.vector.com/cms/content/products/vcharm/docs/WhitePaper_Identification_of_ElectricVehicles_in_CSMS_via_OCPP.pdf
        // https://support.charge-keeper.com/en/features/auto-charge#auto-charge-identifier-format
        char buf_ocpp[NFC_TAG_ID_STRING_WITHOUT_SEPARATOR_LENGTH + 1 + 4 /*VID:*/] = "VID:\0";
        remove_separator(dst->get("auth_info")->get()->get("mac")->asEphemeralCStr(), buf_ocpp + 4);
        blink_handled = ocpp.on_tag_seen(buf_ocpp);
    }
#endif

#if MODULE_EVSE_LED_AVAILABLE()
    if (!blink_handled)
        evse_led.set_module(user_id >= 0 ? EvseLed::Blink::Ack : EvseLed::Blink::Nack, 2000);
#else
    (void) blink_handled;
#endif

#if MODULE_EVSE_COMMON_AVAILABLE()
    if (user_id >= 0)
        users.trigger_charge_action(user_id, auth_type, auth_info, action, 3_s, /*TODO: De-hack */nfc.get_deadtime_post_start());

    // TODO: Maybe let notify_new_auth return blink_handled so that central user auth wins against local?
    evse_common.notify_new_auth();
#endif
}

void ChargeAuthorization::notify_deauth(CMAuthType auth_type)
{
    for (size_t i = 0; i < last_seen_authentications.count(); ++i) {
        auto auth = last_seen_authentications.get(i);
        auto un = auth->get("auth_info");

        if (un->getTag<CMAuthType>() == auth_type) {
            last_seen_authentications.remove(i);
            last_seen_authentications.add();
        }
    }
}

void ChargeAuthorization::register_urls()
{
    api.addState("charge_authorization/last_seen", &last_seen_authentications, {}, {"tag_id", "mac"});
}

int16_t ChargeAuthorization::find_user(const cm_auth_info &info)
{
    switch (info.auth_method) {
        case CMAuthType::NFC:
        case CMAuthType::InjectedNFC: {
            NFC::tag_t tag;
            tag.type = info.nfc.tag_type;
            tag.id_length = info.nfc.tag_id_len;

            static_assert(sizeof(tag.id_bytes) == sizeof(info.nfc.tag_id), "Tag ID size mismatch");
            memcpy(tag.id_bytes, info.nfc.tag_id, sizeof(info.nfc.tag_id));

            return nfc.get_user_id(tag);
        }
        case CMAuthType::EV:
        case CMAuthType::InjectedEV: {
#if MODULE_EV_AVAILABLE()
            return ev.get_user_id(info.ev.mac);
#else
            // Without the EV module there is no EV profile list -> not authorized.
            return -1;
#endif
        }
        case CMAuthType::None:
        case CMAuthType::Lost:
            return -1;
    }
    return -1;
}
