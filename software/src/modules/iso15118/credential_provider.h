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

#include <stddef.h>
#include <stdint.h>
#include <memory>

// Providers must call ISO15118::credentials_changed() after a policy or credential change.
class IIso15118CredentialProvider
{
public:
    // Lower values win.
    enum class Priority : uint8_t {
        Backend,
        Device,
        Development,
        _COUNT,
    };

    enum class RootGroup : uint8_t {
        V2G,
        OEM,
        MO,
    };

    enum class Iso20Suite : uint8_t {
        Secp521r1,
        Ed448,
    };

    enum class VehicleChainCheck : uint8_t {
        NotRequired,
        Pending,
        Good,
        Revoked,
        Unknown, // Unknown, missing or expired status, or a failed request
    };

    enum class EvCertStatus : uint8_t {
        Idle,
        Pending,
        Accepted,
        Failed,
    };

    // The transmitted chain excludes the root.
    struct SeccChain {
        uint32_t chain_id = 0;
        std::unique_ptr<char[]> chain_pem;
        std::unique_ptr<char[]> key_pem;
        size_t key_pem_capacity = 0;
        std::unique_ptr<char[]> root_pem;

        SeccChain() = default;
        SeccChain(SeccChain &&) = default;
        SeccChain &operator=(SeccChain &&) = default;
        SeccChain(const SeccChain &) = delete;
        SeccChain &operator=(const SeccChain &) = delete;
        ~SeccChain();
    };

    struct CertDer {
        const uint8_t *der;
        size_t len;
    };

    static constexpr size_t EVSE_ID_MAX_LEN = 37;

    struct ControllerValues {
        bool enforce_tls;
        int32_t pwm_charging_fallback_timeout_s;
        char evse_id[EVSE_ID_MAX_LEN + 1];
    };

    virtual ~IIso15118CredentialProvider() = default;

    virtual const char *get_name() const = 0;

    virtual bool is_available() = 0;
    virtual bool is_tls_ready() { return is_available(); }

    virtual bool supports_iso2_ac() const { return true; }

    // Valid chains in preference order.
    virtual size_t get_secc_chains(bool iso20, SeccChain *chains_out, size_t capacity) = 0;

    // PEM bundle or nullptr.
    virtual std::unique_ptr<char[]> get_root_bundle(RootGroup group) = 0;

    virtual bool is_iso20_chain_ready(uint32_t chain_id);
    virtual bool is_iso20_suite_enabled(Iso20Suite suite);

    // Providers requiring SECC OCSP stapling cannot serve ISO 15118-20 in this build.
    virtual bool is_secc_ocsp_required();

    // Vehicle certificates have to name an OCSP responder.
    virtual bool is_vehicle_ocsp_required();

    // Leaf first, root separate.
    virtual bool request_vehicle_chain_status(const CertDer *chain, size_t chain_len, const uint8_t *root_der, size_t root_len);
    virtual VehicleChainCheck get_vehicle_chain_check();

    virtual bool is_iso15118_enabled();
    virtual bool get_controller_values(ControllerValues *out);

    virtual bool is_pnc_available();
    virtual bool is_contract_install_enabled();
    virtual bool request_ev_certificate(bool iso20, bool update, const uint8_t *exi, size_t exi_len, int32_t max_contract_chains);
    virtual EvCertStatus get_ev_cert_status();
    virtual bool take_ev_cert_response(std::unique_ptr<uint8_t[]> *exi_out, size_t *exi_len_out, int32_t *remaining_out);
    virtual void reset_ev_cert_response();
};
