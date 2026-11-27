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

#pragma once

#include "module.h"
#include "config.h"
#include "modules/cm_networking/cm_networking_defs.h"
#include "generated/module_available.h"
#include "modules/cm_networking/generated/cm_auth_type.enum.h"

#define LAST_AUTH_LIST_LENGTH 3

class ChargeAuthorization final : public IModule {
public:
    void pre_setup() override;
    void setup() override;
    void register_urls() override;

    // Finds the user matching the given authentication info.
    // Returns the user_id (>= 0) if a known user was found,
    // or -1 if the tag was not recognized or auth type is unsupported.
    int16_t find_user(const cm_auth_info &info);

    void notify_auth(int16_t user_id, millis_t seen_at, CMAuthType auth_type, int action /*currently users.h TRIGGER_CHARGE_* should be an enum*/, const Config::ConfVariant &auth_info);

    // Only use for "level-triggered" authentications such as connecting/disconnecting an identifiable EV, or turning a key lock.
    // Don't call this for "edge-triggered" authentications such as NFC tokens:
    // A user stays authenticated when the token is removed from the reader, but not when the car is unplugged or the key is removed from a lock.
    // This assumes that only one authentication of each level-triggered CMAuthType can be active: **All** authentications of the given type are removed.
    void notify_deauth(CMAuthType auth_type);

    ConfigRoot last_seen_authentications;

private:
    ConfUnionPrototype<CMAuthType> auth_prototypes[6];

    Config last_seen_auth_prototype;
};

#include "generated/module_available_end.h"
