/* esp32-firmware
 * Copyright (C) 2026 Jan Knieling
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
#include <stdint.h>

#include "config.h"
#include "module.h"
#include "keba_client.h"
#include "generated/cm_modbus_tcp_charger_type.enum.h"

#if defined(__GNUC__)
    #pragma GCC diagnostic push
    #pragma GCC diagnostic ignored "-Weffc++"
#endif

// Third-party chargers that are read (and optionally controlled) via Modbus TCP.
// Currently supported: KEBA KeContact P30 (c-series, x-series) and P40.
class CMModbusTCP final : public IModule
{
public:
    void pre_setup() override;
    void setup() override;
    void register_urls() override;
    void pre_reboot() override;

    size_t get_charger_count() const {return charger_count;}
    KebaClient *get_client(size_t charger_index);

private:
    struct Charger {
        char log_prefix[16];
        std::unique_ptr<KebaClient> client;
    };

    void update_state(size_t charger_index);

    ConfigRoot config;
    Config config_chargers_prototype;
    ConfigRoot state;
    Config state_chargers_prototype;

    size_t charger_count = 0;
    std::unique_ptr<Charger[]> chargers;
};

#if defined(__GNUC__)
    #pragma GCC diagnostic pop
#endif
