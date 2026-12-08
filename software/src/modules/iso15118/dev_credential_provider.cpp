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

#include "dev_credential_provider.h"

#include <string.h>

#include "dev_certs.h"
#include "tools.h"
#include "options.h"

#include "gcc_warnings.h"

#if OPTIONS_ISO15118_DEV_CERTS_ENABLED()

#pragma GCC diagnostic ignored "-Wsuggest-attribute=const"

static std::unique_ptr<char[]> copy_pem(const char *pem, size_t *capacity_out = nullptr)
{
    const size_t len = strlen(pem) + 1;
    auto copy = heap_alloc_array<char>(len);
    if (copy != nullptr) {
        memcpy(copy.get(), pem, len);
        if (capacity_out != nullptr) {
            *capacity_out = len;
        }
    }
    return copy;
}

const char *DevCredentialProvider::get_name() const
{
    return "dev certs";
}

bool DevCredentialProvider::is_available()
{
    return true;
}

size_t DevCredentialProvider::get_secc_chains(bool iso20, SeccChain *chains_out, size_t capacity)
{
    if (chains_out == nullptr || capacity == 0) {
        return 0;
    }

    SeccChain chain;
    chain.chain_pem = copy_pem(iso20 ? dev_cert_chain_pem_iso20 : dev_cert_chain_pem_iso2);
    chain.key_pem = copy_pem(iso20 ? dev_private_key_pem_iso20 : dev_private_key_pem_iso2, &chain.key_pem_capacity);
    chain.root_pem = copy_pem(iso20 ? dev_v2g_root_ca_pem_iso20 : dev_v2g_root_ca_pem_iso2);
    if (chain.chain_pem == nullptr || chain.key_pem == nullptr || chain.root_pem == nullptr) {
        return 0;
    }

    chains_out[0] = std::move(chain);
    return 1;
}

std::unique_ptr<char[]> DevCredentialProvider::get_root_bundle(RootGroup group)
{
    switch (group) {
        case RootGroup::V2G:
            return copy_pem(dev_v2g_root_ca_pem_iso20);

        case RootGroup::OEM:
            return copy_pem(dev_oem_root_ca_pem_iso20);

        case RootGroup::MO:
        default:
            return nullptr;
    }
}

#endif
