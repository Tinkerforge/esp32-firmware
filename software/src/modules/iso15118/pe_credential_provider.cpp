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

#include "pe_credential_provider.h"

#include <mbedtls/oid.h>

#include "build.h"
#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "tools.h"
#include "tools/certificate_time.h"

#include "options.h"
#include "gcc_warnings.h"

#if MODULE_KEY_STORE_AVAILABLE()
#if !OPTIONS_KEY_STORE_LAB_MODE()

#pragma GCC diagnostic ignored "-Wsuggest-attribute=const"

const char *PeCredentialProvider::get_name() const { return "PE key store"; }
bool PeCredentialProvider::is_available() { return identity != nullptr; }
bool PeCredentialProvider::supports_iso2_ac() const { return false; }
bool PeCredentialProvider::is_vehicle_ocsp_required() { return false; }
bool PeCredentialProvider::is_iso20_suite_enabled(Iso20Suite suite) { return suite == Iso20Suite::Secp521r1; }

void PeCredentialProvider::refresh(std::unique_ptr<StoredPEIdentity> next)
{
    if (next && (mbedtls_x509_crt_check_key_usage(&next->chain, MBEDTLS_X509_KU_DIGITAL_SIGNATURE) != 0
              || mbedtls_x509_crt_check_extended_key_usage(&next->chain, MBEDTLS_OID_SERVER_AUTH, MBEDTLS_OID_SIZE(MBEDTLS_OID_SERVER_AUTH)) != 0)) {
        logger.printfln("Stored PE certificate is not usable for TLS server authentication");
        next.reset();
    }
    identity = std::move(next);
}

bool PeCredentialProvider::is_tls_ready()
{
    const time_t now = time(nullptr);
    if (!identity || !iso15118.oem_roots.has_bundle() || now < build_timestamp()
     || certificate_time_flags(identity->root, now) != 0) {
        return false;
    }
    for (const auto *crt = &identity->chain; crt != nullptr; crt = crt->next) {
        if (certificate_time_flags(*crt, now) != 0) {
            return false;
        }
    }
    return true;
}

size_t PeCredentialProvider::get_secc_chains(bool iso20, SeccChain *out, size_t capacity)
{
    if (!iso20 || out == nullptr || capacity == 0 || !is_tls_ready()) {
        return 0;
    }

    SeccChain chain;
    chain.chain_pem = StoredPEIdentity::encode(identity->chain);
    chain.root_pem = StoredPEIdentity::encode(identity->root);
    chain.key_pem_capacity = 512;
    chain.key_pem = heap_alloc_array<char>(chain.key_pem_capacity);
    if (!chain.chain_pem || !chain.root_pem || !chain.key_pem) {
        return 0;
    }

    if (!identity->write_key_pem(chain.key_pem.get(), chain.key_pem_capacity)) {
        return 0;
    }
    out[0] = std::move(chain);
    return 1;
}

std::unique_ptr<char[]> PeCredentialProvider::get_root_bundle(RootGroup group)
{
    return group == RootGroup::OEM ? iso15118.oem_roots.get_bundle() : nullptr;
}

#endif // !OPTIONS_KEY_STORE_LAB_MODE()
#endif // MODULE_KEY_STORE_AVAILABLE()
