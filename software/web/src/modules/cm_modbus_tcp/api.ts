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

import { CMModbusTCPChargerType } from "./generated/cm_modbus_tcp_charger_type.enum";

interface ChargerConfig {
    name: string;
    host: string;
    port: number;
    device_address: number;
    type: CMModbusTCPChargerType;
    /** seconds, 0: don't change the charger's failsafe settings */
    failsafe_timeout: number;
    /** mA */
    failsafe_current: number;
}

export interface config {
    chargers: ChargerConfig[];
}

interface ChargerState {
    name: string;
    connected: boolean;
    valid: boolean;
    last_update: number;
    charging_state: number;
    cable_state: number;
    error_code: number;
    charger_state: number;
    power: number;
    currents: number[];
    voltages: number[];
    power_factor: number;
    energy_total: number;
    energy_session: number;
    rfid: string;
    max_current: number;
    max_supported_current: number;
    phases: number;
    phase_switch_supported: boolean;
    phase_switch_source: number;
    failsafe_current: number;
    failsafe_timeout: number;
    fast_charging: boolean;
    serial: number;
    product: number;
    firmware: string;
    controlled: boolean;
    requested_current: number;
    read_errors: number;
    write_errors: number;
}

export interface state {
    chargers: ChargerState[];
}
