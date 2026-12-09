/* esp32-firmware
 * Copyright (C) 2026 Frederic Henrichs <frederic@tinkerforge.com>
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

#include "nfc_injection.h"

#include "generated/module_dependencies.h"

#include "gcc_warnings.h"

static void tag_injected(const Config &cfg, int action)
{
    const auto tag = NFC::parse_tag(cfg.get("tag_type")->asUint8(), cfg.get("tag_id")->asString());
    nfc.tag_seen(&tag, CMAuthType::InjectedNFC, action);
}

void NFCInjection::pre_setup()
{
    inject_tag = ConfigRoot{Config::Object({
        {"tag_type", Config::Uint8(0, 6)},
        {"tag_id", Config::Str("", 0, NFC_TAG_ID_STRING_LENGTH)}
    }), [](Config &cfg, ConfigSource /*source*/) -> String {
        return NFC::normalize_tag_id(cfg.get("tag_id"));
    }};

#if MODULE_AUTOMATION_AVAILABLE()
    automation.register_action(
        AutomationActionID::NFCInjectTag,
        Config::Object({
            {"tag_type", Config::Uint8(0, 6)},
            {"tag_id", Config::Str("", 0, NFC_TAG_ID_STRING_LENGTH)},
            {"action", Config::Uint8(0, 2)}
        }),
        [](const Config *cfg) {
            tag_injected(*cfg, cfg->get("action")->asUint8());
        }
    );
#endif
}

void NFCInjection::register_urls()
{
    api.addCommand("nfc/inject_tag", &inject_tag, {"tag_id"}, [this](Language /*language*/, String &/*errmsg*/) {
        tag_injected(inject_tag, TRIGGER_CHARGE_ANY);
    }, true);

    api.addCommand("nfc/inject_tag_start", &inject_tag, {"tag_id"}, [this](Language /*language*/, String &/*errmsg*/) {
        tag_injected(inject_tag, TRIGGER_CHARGE_START);
    }, true);

    api.addCommand("nfc/inject_tag_stop", &inject_tag, {"tag_id"}, [this](Language /*language*/, String &/*errmsg*/) {
        tag_injected(inject_tag, TRIGGER_CHARGE_STOP);
    }, true);
}
