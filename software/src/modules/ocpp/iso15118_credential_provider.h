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

#include "modules/iso15118/credential_provider.h"

// Certificate store and ISO15118Ctrlr variables of the OCPP 2.1 client.
// Available while the OCPP 2.1 client runs.
class OcppIso15118CredentialProvider final : public IIso15118CredentialProvider
{
public:
    const char *get_name() const override;
    bool is_available() override;
    size_t get_secc_chains(bool iso20, SeccChain *chains_out, size_t capacity) override;
    std::unique_ptr<char[]> get_root_bundle(RootGroup group) override;
    bool is_iso20_chain_ready(uint32_t chain_id) override;
    bool is_iso20_suite_enabled(Iso20Suite suite) override;
    bool get_ocsp_staple(uint32_t chain_id, uint8_t cert_idx, std::unique_ptr<uint8_t[]> *der_out, size_t *der_len_out) override;
    bool is_secc_ocsp_required() override;
    bool is_vehicle_ocsp_required() override;
    bool request_vehicle_chain_status(const CertDer *chain, size_t chain_len, const uint8_t *root_der, size_t root_len) override;
    VehicleChainCheck get_vehicle_chain_check() override;
    bool is_iso15118_enabled() override;
    bool get_controller_values(ControllerValues *out) override;
    bool is_pnc_available() override;
    bool is_contract_install_enabled() override;
    bool request_ev_certificate(bool iso20, bool update, const uint8_t *exi, size_t exi_len, int32_t max_contract_chains) override;
    EvCertStatus get_ev_cert_status() override;
    bool take_ev_cert_response(std::unique_ptr<uint8_t[]> *exi_out, size_t *exi_len_out, int32_t *remaining_out) override;
    void reset_ev_cert_response() override;
};
