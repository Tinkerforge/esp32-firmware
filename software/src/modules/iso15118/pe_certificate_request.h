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

#include <functional>
#include <memory>
#include <ArduinoJson.h>

#include "async_https_client.h"
#include "config.h"
#include "generated/pe_request_state.enum.h"

// The API and persistent config keep their original key_store/ paths.
class PeCertificateRequest final
{
public:
    void pre_setup();
    void setup();
    void register_urls();
    void register_events();
    void set_certificate(const char *pe_id, uint32_t not_after);

private:
    void request_pe_certificate(String &errmsg);
    void iso15118_switched_on();
    void send_pe_certificate_request(const char *nonce);
    void post_signed_request(const char *nonce, std::function<void(JsonObjectConst)> &&handler);
    void finish_pe_request(PERequestState result, const char *message, bool contact_support = false);

    ConfigRoot config;
    ConfigRoot pe_request_state;

    struct Request {
        AsyncHTTPSClient client;
        std::unique_ptr<char[]> response;
        size_t response_len = 0;
        uint8_t polls = 0;
    };
    std::unique_ptr<Request> active;
};
