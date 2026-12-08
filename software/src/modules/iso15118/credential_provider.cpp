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

#include "credential_provider.h"

#include "mbedtls/platform_util.h"

#include "gcc_warnings.h"

// The defaults are constant, the overrides are not.
#pragma GCC diagnostic ignored "-Wsuggest-attribute=const"

IIso15118CredentialProvider::SeccChain::~SeccChain()
{
    if (key_pem != nullptr) {
        mbedtls_platform_zeroize(key_pem.get(), key_pem_capacity);
    }
}

bool IIso15118CredentialProvider::is_iso20_chain_ready(uint32_t /*chain_id*/)
{
    return true;
}

bool IIso15118CredentialProvider::is_iso20_suite_enabled(Iso20Suite /*suite*/)
{
    return true;
}

bool IIso15118CredentialProvider::get_ocsp_staple(uint32_t /*chain_id*/, uint8_t /*cert_idx*/, std::unique_ptr<uint8_t[]> * /*der_out*/, size_t * /*der_len_out*/)
{
    return false;
}

bool IIso15118CredentialProvider::is_secc_ocsp_required()
{
    return false;
}

bool IIso15118CredentialProvider::is_vehicle_ocsp_required()
{
    return true;
}

bool IIso15118CredentialProvider::request_vehicle_chain_status(const CertDer * /*chain*/, size_t /*chain_len*/, const uint8_t * /*root_der*/, size_t /*root_len*/)
{
    return false;
}

IIso15118CredentialProvider::VehicleChainCheck IIso15118CredentialProvider::get_vehicle_chain_check()
{
    return VehicleChainCheck::NotRequired;
}

bool IIso15118CredentialProvider::is_iso15118_enabled()
{
    return true;
}

bool IIso15118CredentialProvider::get_controller_values(ControllerValues * /*out*/)
{
    return false;
}

bool IIso15118CredentialProvider::is_pnc_available()
{
    return false;
}

bool IIso15118CredentialProvider::is_contract_install_enabled()
{
    return false;
}

bool IIso15118CredentialProvider::request_ev_certificate(bool /*iso20*/, bool /*update*/, const uint8_t * /*exi*/, size_t /*exi_len*/, int32_t /*max_contract_chains*/)
{
    return false;
}

IIso15118CredentialProvider::EvCertStatus IIso15118CredentialProvider::get_ev_cert_status()
{
    return EvCertStatus::Idle;
}

bool IIso15118CredentialProvider::take_ev_cert_response(std::unique_ptr<uint8_t[]> * /*exi_out*/, size_t * /*exi_len_out*/, int32_t * /*remaining_out*/)
{
    return false;
}

void IIso15118CredentialProvider::reset_ev_cert_response()
{
}
