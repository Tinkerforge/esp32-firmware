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

#pragma once

#include <atomic>
#include <memory>
#include <ArduinoJson.h>

#include "module.h"
#include "config.h"

struct TFJsonSerializer;
struct StoredPEIdentity;

struct KeyStoreStatus {
    uint16_t code;
    const char *message;

    bool ok() const { return code == 200; }
};

class KeyStore final : public IModule
{
public:
    void pre_setup() override;
    void setup() override;
    void register_urls() override;

    bool has_protected_key() const { return protected_key_present; } // any thread
    bool erase_protected_keys(); // main thread only

    // Main thread only. Verify the rollback image and any orphaned leaf before key creation.
    const char *create_device_key(bool (*verify_fallback)(), const char *orphan_sha256 = nullptr);

    // Register in pre_setup(). A null identity invalidates the previous chain.
    using PEIdentityCallback = void (*)(std::unique_ptr<StoredPEIdentity>, const char *common_name, uint32_t not_after_minutes);
    void register_pe_identity_callback(PEIdentityCallback callback) { pe_identity_callback = callback; }

    bool has_device_identity() const;
    bool has_pe_key() const;
    bool has_pe_identity() const;
    KeyStoreStatus create_pe_key(JsonVariantConst subject);
    KeyStoreStatus install_pe_chain(JsonVariantConst certificate, JsonVariantConst intermediates, JsonVariantConst root);

    enum class PERequestMode { Direct, Queue, Poll };
    static constexpr size_t SIGNED_REQUEST_CAPACITY = 6144;
    static bool is_valid_nonce(const char *value);
    static KeyStoreStatus create_pe_request(TFJsonSerializer *json, const char *nonce, PERequestMode mode = PERequestMode::Direct);

private:
    void update_state();

    ConfigRoot state;
    PEIdentityCallback pe_identity_callback = nullptr;
    std::atomic<bool> protected_key_present = false;
};
