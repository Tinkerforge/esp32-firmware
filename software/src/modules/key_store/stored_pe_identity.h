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

#include <memory>
#include <mbedtls/x509_crt.h>

// A validated certificate chain, excluding the root from the leaf list.
// Only the PE key is loaded on demand. The device key stays in Key Store.
struct StoredPEIdentity final {
    StoredPEIdentity() = default;
    StoredPEIdentity(const StoredPEIdentity &) = delete;
    StoredPEIdentity &operator=(const StoredPEIdentity &) = delete;
    ~StoredPEIdentity();

    mbedtls_x509_crt chain{};
    mbedtls_x509_crt root{};

    static std::unique_ptr<char[]> encode(const mbedtls_x509_crt &list);
    bool write_key_pem(char *out, size_t capacity) const;
};
