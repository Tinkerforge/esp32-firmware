/** @jsxImportSource preact */
import { h } from "preact";
let x = {
    "cm_modbus_tcp": {
        "navbar": {
            "cm_modbus_tcp": "Third-party chargers"
        },
        "content": {
            "cm_modbus_tcp": "Third-party chargers",
            "chargers": "Chargers",
            "chargers_help": <>
                <p>Chargers of other manufacturers that are read via Modbus TCP. Supported are KEBA KeContact P30 (c-series and x-series) and P40.</p>
                <p>Modbus TCP has to be enabled on the charger:</p>
                <ul>
                    <li><strong>P30 x-series:</strong> in the web interface of the charger (firmware 1.11 or newer)</li>
                    <li><strong>P30 c-series:</strong> with DIP switch DSW1.3 (firmware 3.10.42 or newer)</li>
                    <li><strong>P40:</strong> in the KEBA eMobility app</li>
                </ul>
                <p>The charger only supports one Modbus client reliably. No other system should access it via Modbus at the same time.</p>
            </>,
            "table_host": "Host",
            "name": "Display name",
            "host": "Hostname or IP address",
            "host_exists": "A charger with this host and port is already configured.",
            "port": "Port",
            "port_muted": "typically 502",
            "device_address": "Modbus device address",
            "device_address_muted": "unit ID, typically 255",
            "type": "Type",
            "type_keba_p30": "KEBA KeContact P30 (c-/x-series)",
            "type_keba_p40": "KEBA KeContact P40",
            "failsafe_timeout": "Failsafe timeout",
            "failsafe_timeout_muted": "0 = leave charger setting unchanged, otherwise 15 to 600 seconds",
            "failsafe_current": "Failsafe current",
            "failsafe_help": <>
                <p>If the charger does not receive any commands within the timeout, it limits the charging current to the failsafe current.</p>
                <p>The failsafe settings are only written while the charger is controlled by load management. They remain active in the charger until it is restarted.</p>
                <p>Load management reassigns the current of a charger that is no longer reachable. Without failsafe (timeout 0) the charger keeps charging with its last limit and the grid connection can be overloaded.</p>
            </>,
            "add_charger_title": "Add charger",
            "edit_charger_title": "Edit charger",
            "add_charger_message": /*SFN*/(have: number, max: number) => `${have} of ${max} chargers configured`/*NF*/
        },
        "status": {
            "connected": "Connected",
            "not_connected": "Not connected",
            "data_outdated": "Data outdated",
            "no_data": "No data has been received from the charger yet.",
            "details": "Details",
            "charger_state": "State",
            "charger_state_0": "No vehicle connected",
            "charger_state_1": "Waiting for charge release",
            "charger_state_2": "Ready to charge",
            "charger_state_3": "Charging",
            "charger_state_4": "Error",
            "charging_state": "KEBA charging state",
            "charging_state_0": "Start-up",
            "charging_state_1": "Not ready (no vehicle connected or locked, e.g. by authorization)",
            "charging_state_2": "Ready for charging, waiting for the vehicle",
            "charging_state_3": "Charging",
            "charging_state_4": "Error",
            "charging_state_5": "Interrupted (suspended or temperature too high)",
            "cable_state": "Cable state",
            "cable_state_0": "No cable plugged",
            "cable_state_1": "Cable plugged into the charging station",
            "cable_state_3": "Cable plugged into the charging station and locked",
            "cable_state_5": "Cable plugged into charging station and vehicle",
            "cable_state_7": "Cable plugged into charging station and vehicle and locked",
            "unknown": "Unknown",
            "error_code": "Error code",
            "power": "Power",
            "energy_session": "Charged energy (session)",
            "energy_total": "Total energy",
            "currents": "Currents L1, L2, L3",
            "voltages": "Voltages L1, L2, L3",
            "power_factor": "Power factor",
            "rfid": "RFID card",
            "max_current": "Allowed current",
            "max_supported_current": "Maximum supported current",
            "phases": "Phases",
            "phase_switch_available": "switching via Modbus available",
            "phase_switch_unavailable": "no switching via Modbus",
            "failsafe": "Failsafe active in the charger",
            "failsafe_inactive": "Not active",
            "failsafe_active": /*SFN*/(current: string, timeout: number) => `${current} after ${timeout} seconds`/*NF*/,
            "serial": "Serial number",
            "product": "Product code",
            "firmware": "Firmware version",
            "controlled": "Controlled by load management",
            "controlled_yes": /*SFN*/(current: string) => `Yes, requested: ${current}`/*NF*/,
            "controlled_no": "No",
            "read_errors": "Read errors",
            "write_errors": "Write errors"
        },
        "script": {
            "save_failed": "Failed to save the third-party charger settings.",
            "reboot_content_changed": "third-party charger settings"
        }
    }
}
