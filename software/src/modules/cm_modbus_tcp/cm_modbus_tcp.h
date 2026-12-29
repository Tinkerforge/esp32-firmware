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

#include <functional>
#include <memory>
#include <stdint.h>

#include "config.h"
#include "module.h"
#include "keba_client.h"
#include "modules/cm_networking/cm_networking_defs.h"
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

    // Interface for the charge manager. A charger is only ever written to after register_manager was called for it.
    typedef std::function<void(cm_state_v1 *, cm_state_v2 *, cm_state_v3 *)> ManagerUpdateCallback;

    // Returns the index of the charger configured with this host or -1.
    int find_charger(const char *host);
    void register_manager(size_t charger_index, ManagerUpdateCallback &&callback);
    void apply_allocation(size_t charger_index, bool ignore_allocation, uint16_t allocated_current, int8_t allocated_phases);

private:
    struct Charger {
        char log_prefix[16];
        std::unique_ptr<KebaClient> client;

        ManagerUpdateCallback manager_callback;

        // State that the charger does not report itself, but the charge manager expects.
        uint8_t last_charger_state = 0;
        micros_t last_state_change = 0_us;
        // Not 0 if the vehicle stopped charging on its own since it was plugged in.
        uint32_t car_stopped_charging = 0;
        // Since when the charger refuses to charge even though a current limit is set. 0 if it does not.
        micros_t not_ready_since = 0_us;
        // Latched if the charger refused for too long: Blocked by something else, for example missing authorization.
        bool blocked = false;
        micros_t blocked_since = 0_us;
        // Since when the vehicle does not take the offered current anymore. 0 if it does or nothing is offered.
        micros_t stopped_since = 0_us;
        // Since when the charger reports one phase while more than one phase carries current. 0 if it does not.
        micros_t phase_mismatch_since = 0_us;
        // Latched until reboot if that lasted too long: Phase switching has no effect, for example because
        // the contactor is missing or broken. The charger is then handled as a fixed three-phase charger.
        bool phase_switch_ineffective = false;
    };

    void update_state(size_t charger_index);
    void update_manager(size_t charger_index);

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
