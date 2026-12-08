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

#include "generated/module_dependencies.h"

#if MODULE_ISO15118_AVAILABLE()

#include "iso15118_credential_provider.h"

#include <stdio.h>

#include "tools.h"

static_assert(OCPP21_ISO15118_EVSE_ID_MAX_LEN <= IIso15118CredentialProvider::EVSE_ID_MAX_LEN, "EVSE ID of the OCPP device model does not fit");

const char *OcppIso15118CredentialProvider::get_name() const
{
    return "OCPP store";
}

bool OcppIso15118CredentialProvider::is_available()
{
    return ocpp.is_iso15118_store_live();
}

size_t OcppIso15118CredentialProvider::get_secc_chains(bool iso20, SeccChain *chains_out, size_t capacity)
{
    if (chains_out == nullptr || capacity == 0) {
        return 0;
    }

    auto chains = heap_alloc_array<Ocpp::Iso15118SeccChain>(capacity);
    const size_t count = ocpp.get_iso15118_secc_chains(iso20, chains.get(), capacity);

    for (size_t i = 0; i < count; ++i) {
        SeccChain chain;
        chain.chain_id = chains[i].chain_id;
        chain.chain_pem = std::move(chains[i].chain_pem);
        chain.key_pem = std::move(chains[i].key_pem);
        chain.key_pem_capacity = chains[i].key_pem_capacity;
        chain.root_pem = std::move(chains[i].root_pem);
        chains_out[i] = std::move(chain);
    }

    return count;
}

std::unique_ptr<char[]> OcppIso15118CredentialProvider::get_root_bundle(RootGroup group)
{
    switch (group) {
        case RootGroup::OEM:
            return ocpp.get_iso15118_root_bundle(Ocpp::RootGroup::OEM);

        case RootGroup::MO:
            return ocpp.get_iso15118_root_bundle(Ocpp::RootGroup::MO);

        case RootGroup::V2G:
        default:
            return ocpp.get_iso15118_root_bundle(Ocpp::RootGroup::V2G);
    }
}

bool OcppIso15118CredentialProvider::is_iso20_chain_ready(uint32_t chain_id)
{
    return ocpp.is_iso20_tls_ready(chain_id);
}

bool OcppIso15118CredentialProvider::is_iso20_suite_enabled(Iso20Suite suite)
{
    return ocpp.is_iso20_suite_enabled(suite == Iso20Suite::Ed448 ? OcppCurve21::Ed448 : OcppCurve21::Secp521r1);
}

bool OcppIso15118CredentialProvider::get_ocsp_staple(uint32_t chain_id, uint8_t cert_idx, std::unique_ptr<uint8_t[]> *der_out, size_t *der_len_out)
{
    return ocpp.get_iso15118_ocsp_staple(chain_id, cert_idx, der_out, der_len_out);
}

bool OcppIso15118CredentialProvider::is_secc_ocsp_required()
{
    return ocpp.is_iso20_ocsp_required();
}

bool OcppIso15118CredentialProvider::is_vehicle_ocsp_required()
{
    return ocpp.is_iso20_ocsp_required();
}

bool OcppIso15118CredentialProvider::request_vehicle_chain_status(const CertDer *chain, size_t chain_len, const uint8_t *root_der, size_t root_len)
{
    auto ocpp_chain = heap_alloc_array<Ocpp::VehicleChainCertDer>(chain_len);
    for (size_t i = 0; i < chain_len; ++i) {
        ocpp_chain[i] = {chain[i].der, chain[i].len};
    }

    return ocpp.request_iso15118_vehicle_chain_status(ocpp_chain.get(), chain_len, root_der, root_len);
}

IIso15118CredentialProvider::VehicleChainCheck OcppIso15118CredentialProvider::get_vehicle_chain_check()
{
    switch (ocpp.get_iso15118_vehicle_chain_check()) {
        case Ocpp::VehicleChainCheck::NotRequired:
            return VehicleChainCheck::NotRequired;

        case Ocpp::VehicleChainCheck::Pending:
            return VehicleChainCheck::Pending;

        case Ocpp::VehicleChainCheck::Good:
            return VehicleChainCheck::Good;

        case Ocpp::VehicleChainCheck::Revoked:
            return VehicleChainCheck::Revoked;

        case Ocpp::VehicleChainCheck::Unknown:
        default:
            return VehicleChainCheck::Unknown;
    }
}

bool OcppIso15118CredentialProvider::is_iso15118_enabled()
{
    return ocpp.is_iso15118_enabled();
}

bool OcppIso15118CredentialProvider::get_controller_values(ControllerValues *out)
{
    Ocpp::Iso15118CtrlrValues values;
    if (!ocpp.get_iso15118_ctrlr(&values)) {
        return false;
    }

    out->enforce_tls = values.enforce_tls;
    out->pwm_charging_fallback_timeout_s = values.pwm_charging_fallback_timeout_s;
    snprintf(out->evse_id, sizeof(out->evse_id), "%s", values.evse_id);
    return true;
}

bool OcppIso15118CredentialProvider::is_pnc_available()
{
    return ocpp.is_iso15118_store_live();
}

bool OcppIso15118CredentialProvider::is_contract_install_enabled()
{
    return ocpp.is_iso15118_contract_install_enabled();
}

bool OcppIso15118CredentialProvider::request_ev_certificate(bool iso20, bool update, const uint8_t *exi, size_t exi_len, int32_t max_contract_chains)
{
    return ocpp.request_iso15118_ev_certificate(iso20, update, exi, exi_len, max_contract_chains);
}

IIso15118CredentialProvider::EvCertStatus OcppIso15118CredentialProvider::get_ev_cert_status()
{
    switch (ocpp.get_iso15118_ev_cert_status()) {
        case Ocpp::EvCertStatus::Pending:
            return EvCertStatus::Pending;

        case Ocpp::EvCertStatus::Accepted:
            return EvCertStatus::Accepted;

        case Ocpp::EvCertStatus::Failed:
            return EvCertStatus::Failed;

        case Ocpp::EvCertStatus::Idle:
        default:
            return EvCertStatus::Idle;
    }
}

bool OcppIso15118CredentialProvider::take_ev_cert_response(std::unique_ptr<uint8_t[]> *exi_out, size_t *exi_len_out, int32_t *remaining_out)
{
    return ocpp.take_iso15118_ev_cert_response(exi_out, exi_len_out, remaining_out);
}

void OcppIso15118CredentialProvider::reset_ev_cert_response()
{
    ocpp.reset_iso15118_ev_cert_response();
}

#endif
