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
#include <functional>
#include <memory>
#include <ArduinoJson.h>

#include "module.h"
#include "config.h"
#include "async_https_client.h"
#include "generated/pe_request_state.enum.h"

// Keys that are created on the device and never leave it, with the
// certificates that were issued for them. Stored in the factorydata partition.
class KeyStore final : public IModule
{
public:
    void pre_setup() override;
    void setup() override;
    void register_urls() override;
    void register_events() override;

    // Protected keys must not be readable by a firmware that is not trusted.
    // The firmware update erases them before it lets such a firmware boot.
    bool has_protected_key() const { return protected_key_present; } // any thread
    bool erase_protected_keys(); // main thread only

private:
    void update_state();
    void request_pe_certificate(String &errmsg);
    void iso15118_switched_on();
    void send_pe_certificate_request();
    void post_signed_request(const char *path, const char *purpose, bool with_pe_csr, std::function<void(JsonObjectConst)> &&handler);
    void finish_pe_request(PERequestState result, const char *message, bool contact_support = false);

    ConfigRoot state;
    ConfigRoot config;
    ConfigRoot pe_request_state;
    AsyncHTTPSClient https_client;
    std::unique_ptr<char[]> response;
    size_t response_len = 0;
    String pe_nonce;
    std::atomic<bool> protected_key_present = false;
};
