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
#include "../iso15118.h"

#include "event_log_prefix.h"
#include "tools/malloc.h"

#include "mbedtls/platform_util.h"

extern ISO15118 iso15118;

void ISOTLS::free_iso2_candidate(size_t index)
{
    iso2_candidate_t &candidate = iso2_candidates[index];

    if (candidate.cert_chain != nullptr) {
        mbedtls_x509_crt_free(candidate.cert_chain);
        free_any(candidate.cert_chain);
    }
    if (candidate.private_key != nullptr) {
        mbedtls_pk_free(candidate.private_key);
        free_any(candidate.private_key);
    }
    if (candidate.root != nullptr) {
        mbedtls_x509_crt_free(candidate.root);
        free_any(candidate.root);
    }
    free_any(candidate.cert_chain_pem);
    if (candidate.private_key_pem != nullptr) {
        mbedtls_platform_zeroize(candidate.private_key_pem, candidate.private_key_pem_len);
    }
    free_any(candidate.private_key_pem);
    free_any(candidate.root_pem);
    candidate = {};
}

bool ISOTLS::parse_iso2_candidates()
{
    size_t valid_count = 0;
    const size_t loaded_count = iso2_candidate_count;

    for (size_t i = 0; i < loaded_count; ++i) {
        iso2_candidate_t &candidate = iso2_candidates[i];
        candidate.cert_chain = static_cast<mbedtls_x509_crt *>(calloc_psram_or_dram(1, sizeof(mbedtls_x509_crt)));
        candidate.private_key = static_cast<mbedtls_pk_context *>(calloc_psram_or_dram(1, sizeof(mbedtls_pk_context)));
        candidate.root = static_cast<mbedtls_x509_crt *>(calloc_psram_or_dram(1, sizeof(mbedtls_x509_crt)));
        if (candidate.cert_chain != nullptr) {
            mbedtls_x509_crt_init(candidate.cert_chain);
        }
        if (candidate.private_key != nullptr) {
            mbedtls_pk_init(candidate.private_key);
        }
        if (candidate.root != nullptr) {
            mbedtls_x509_crt_init(candidate.root);
        }
        if (candidate.cert_chain == nullptr || candidate.private_key == nullptr || candidate.root == nullptr) {
            iso15118.trace("ISOTLS: Failed to allocate ISO2 candidate %zu contexts", i);
            free_iso2_candidate(i);
            continue;
        }

        int ret = mbedtls_x509_crt_parse(candidate.cert_chain, candidate.cert_chain_pem, candidate.cert_chain_pem_len);
        if (ret == 0) {
            ret = mbedtls_pk_parse_key(candidate.private_key, candidate.private_key_pem, candidate.private_key_pem_len,
                                       nullptr, 0, mbedtls_ctr_drbg_random, ctr_drbg);
        }
        if (ret == 0) {
            ret = mbedtls_x509_crt_parse(candidate.root, candidate.root_pem, candidate.root_pem_len);
        }
        if (ret == 0) {
            ret = mbedtls_pk_check_pair(&candidate.cert_chain->pk, candidate.private_key,
                                        mbedtls_ctr_drbg_random, ctr_drbg);
        }
        if (ret != 0) {
            iso15118.trace("ISOTLS: Ignoring invalid ISO2 candidate %zu: -0x%04x", i, static_cast<unsigned>(-ret));
            free_iso2_candidate(i);
            continue;
        }

        if (valid_count != i) {
            iso2_candidates[valid_count] = candidate;
            candidate = {};
        }
        ++valid_count;
    }

    iso2_candidate_count = valid_count;
    return valid_count > 0;
}
