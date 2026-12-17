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

#include "credential_provider.h"
#include "modules/key_store/stored_pe_identity.h"

class PeCredentialProvider final : public IIso15118CredentialProvider
{
public:
    const char *get_name() const override;
    bool is_available() override;
    bool supports_iso2_ac() const override;
    bool is_vehicle_ocsp_required() override;
    bool is_iso20_suite_enabled(Iso20Suite suite) override;
    bool is_tls_ready() override;
    size_t get_secc_chains(bool iso20, SeccChain *out, size_t capacity) override;
    std::unique_ptr<char[]> get_root_bundle(RootGroup group) override;

    void refresh(std::unique_ptr<StoredPEIdentity> next);

private:
    std::unique_ptr<StoredPEIdentity> identity;
};
