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

#include "../isotls.h"

#include <string.h>
#include <memory>

#include "event_log_prefix.h"
#include "../generated/module_dependencies.h"
#include "tools/malloc.h"

namespace {

uint8_t *copy_pem(const char *pem, size_t *len_out)
{
    size_t len = strlen(pem) + 1;
    uint8_t *buf = static_cast<uint8_t*>(calloc_psram_or_dram(len, 1));
    if (buf != nullptr) {
        memcpy(buf, pem, len);
        *len_out = len;
    }
    return buf;
}

} // namespace

bool ISOTLS::load_certificates()
{
    IIso15118CredentialProvider &provider = iso15118.credentials();
    iso20_allowed = false;

    if (!provider.is_tls_ready()) {
        iso15118.trace("ISOTLS: Credentials not ready for TLS");
        return false;
    }

    if (!provider.is_secc_ocsp_required()) {
        IIso15118CredentialProvider::SeccChain chains[ISO20_CANDIDATE_MAX];
        const size_t chain_count = provider.get_secc_chains(true, chains, ISO20_CANDIDATE_MAX);
        for (size_t i = 0; i < chain_count; ++i) {
            if (!provider.is_iso20_chain_ready(chains[i].chain_id) ||
                chains[i].chain_pem == nullptr || chains[i].key_pem == nullptr) {
                continue;
            }

            iso20_candidate_t &candidate = iso20_candidates[iso20_candidate_count];
            candidate.chain_id = chains[i].chain_id;
            if (chains[i].root_pem == nullptr) {
                continue;
            }
            candidate.cert_chain_pem = copy_pem(chains[i].chain_pem.get(), &candidate.cert_chain_pem_len);
            candidate.private_key_pem = copy_pem(chains[i].key_pem.get(), &candidate.private_key_pem_len);
            candidate.root_pem = copy_pem(chains[i].root_pem.get(), &candidate.root_pem_len);
            if ((candidate.cert_chain_pem == nullptr) || (candidate.private_key_pem == nullptr) || (candidate.root_pem == nullptr)) {
                free_iso20_candidate(iso20_candidate_count);
                continue;
            }

            ++iso20_candidate_count;
        }
        iso20_allowed = iso20_candidate_count > 0;
    }

    certificate_provider = &provider;
    {
        IIso15118CredentialProvider::SeccChain chains[ISO2_CANDIDATE_MAX];
        const size_t chain_count = provider.get_secc_chains(false, chains, ISO2_CANDIDATE_MAX);

        for (size_t i = 0; i < chain_count; ++i) {
            iso2_candidate_t &candidate = iso2_candidates[iso2_candidate_count];
            candidate.chain_id = chains[i].chain_id;
            if (chains[i].chain_pem == nullptr || chains[i].key_pem == nullptr || chains[i].root_pem == nullptr) {
                continue;
            }
            candidate.cert_chain_pem = copy_pem(chains[i].chain_pem.get(), &candidate.cert_chain_pem_len);
            candidate.private_key_pem = copy_pem(chains[i].key_pem.get(), &candidate.private_key_pem_len);
            candidate.root_pem = copy_pem(chains[i].root_pem.get(), &candidate.root_pem_len);
            if (candidate.cert_chain_pem == nullptr || candidate.private_key_pem == nullptr || candidate.root_pem == nullptr) {
                free_iso2_candidate(iso2_candidate_count);
                continue;
            }

            ++iso2_candidate_count;
        }
    }

    if (iso2_candidate_count == 0 && !iso20_allowed) {
        iso15118.trace("ISOTLS: No usable SECC chain available");
        return false;
    }

    std::unique_ptr<char[]> oem_roots = provider.get_root_bundle(IIso15118CredentialProvider::RootGroup::OEM);
    std::unique_ptr<char[]> v2g_roots = provider.get_root_bundle(IIso15118CredentialProvider::RootGroup::V2G);
    if (oem_roots != nullptr) {
        oem_root_ca_pem_iso20 = copy_pem(oem_roots.get(), &oem_root_ca_pem_len_iso20);
    }
    if (v2g_roots != nullptr) {
        v2g_root_ca_pem_iso20 = copy_pem(v2g_roots.get(), &v2g_root_ca_pem_len_iso20);
    }

    iso15118.trace("ISOTLS: Loaded %zu ISO 15118-2 SECC candidate(s) from %s",
                    iso2_candidate_count, provider.get_name());
    if (iso20_allowed) {
        iso15118.trace("ISOTLS: Loaded %zu ISO 15118-20 SECC candidate(s) from %s",
                        iso20_candidate_count, provider.get_name());
    } else {
        iso15118.trace("ISOTLS: -20 SECC chain missing, expired or without good OCSP status, offering TLS 1.2 only [HUB20-532-002]");
    }
    iso15118.trace("ISOTLS: Trusted roots for ISO 15118-20 mutual TLS from %s: OEM %zu bytes, V2G %zu bytes",
                    provider.get_name(),
                    oem_root_ca_pem_len_iso20 > 0 ? oem_root_ca_pem_len_iso20 - 1 : 0,
                    v2g_root_ca_pem_len_iso20 > 0 ? v2g_root_ca_pem_len_iso20 - 1 : 0);

    return true;
}
