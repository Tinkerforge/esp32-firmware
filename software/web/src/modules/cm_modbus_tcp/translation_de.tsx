/** @jsxImportSource preact */
import { h } from "preact";
let x = {
    "cm_modbus_tcp": {
        "navbar": {
            "cm_modbus_tcp": "Fremd-Wallboxen"
        },
        "content": {
            "cm_modbus_tcp": "Fremd-Wallboxen",
            "chargers": "Wallboxen",
            "chargers_help": <>
                <p>Wallboxen anderer Hersteller, die per Modbus TCP ausgelesen werden. Unterstützt werden KEBA KeContact P30 (c- und x-Serie) und P40.</p>
                <p>Modbus TCP muss an der Wallbox aktiviert sein:</p>
                <ul>
                    <li><strong>P30 x-Serie:</strong> über das Webinterface der Wallbox (Firmware mindestens 1.11)</li>
                    <li><strong>P30 c-Serie:</strong> über den DIP-Schalter DSW1.3 (Firmware mindestens 3.10.42)</li>
                    <li><strong>P40:</strong> über die KEBA eMobility App</li>
                </ul>
                <p>Die Wallbox unterstützt zuverlässig nur einen Modbus-Client. Es darf also kein anderes System gleichzeitig per Modbus auf sie zugreifen.</p>
            </>,
            "table_host": "Host",
            "name": "Anzeigename",
            "host": "Hostname oder IP-Adresse",
            "host_exists": "Eine Wallbox mit diesem Host und Port ist bereits konfiguriert.",
            "port": "Port",
            "port_muted": "typischerweise 502",
            "device_address": "Modbus-Geräteadresse",
            "device_address_muted": "Unit-ID, typischerweise 255",
            "type": "Typ",
            "type_keba_p30": "KEBA KeContact P30 (c-/x-Serie)",
            "type_keba_p40": "KEBA KeContact P40",
            "failsafe_timeout": "Failsafe-Zeitlimit",
            "failsafe_timeout_muted": "0 = Einstellung der Wallbox nicht ändern, sonst 15 bis 600 Sekunden",
            "failsafe_current": "Failsafe-Strom",
            "failsafe_help": <>
                <p>Empfängt die Wallbox innerhalb des Zeitlimits keine Befehle mehr, begrenzt sie den Ladestrom auf den Failsafe-Strom.</p>
                <p>Die Failsafe-Einstellungen werden nur geschrieben, während die Wallbox durch das Lastmanagement gesteuert wird. Sie bleiben in der Wallbox aktiv, bis diese neu gestartet wird.</p>
                <p>Das Lastmanagement vergibt den Strom einer nicht mehr erreichbaren Wallbox neu. Ohne Failsafe (Zeitlimit 0) lädt die Wallbox dann mit ihrem letzten Limit weiter und der Anschluss kann überlastet werden.</p>
            </>,
            "add_charger_title": "Wallbox hinzufügen",
            "edit_charger_title": "Wallbox bearbeiten",
            "add_charger_message": /*SFN*/(have: number, max: number) => `${have} von ${max} Wallboxen konfiguriert`/*NF*/
        },
        "status": {
            "connected": "Verbunden",
            "not_connected": "Nicht verbunden",
            "data_outdated": "Daten veraltet",
            "no_data": "Es wurden noch keine Daten von der Wallbox empfangen.",
            "details": "Details",
            "charger_state": "Zustand",
            "charger_state_0": "Kein Fahrzeug verbunden",
            "charger_state_1": "Warte auf Ladefreigabe",
            "charger_state_2": "Ladebereit",
            "charger_state_3": "Lädt",
            "charger_state_4": "Fehler",
            "charging_state": "KEBA-Ladezustand",
            "charging_state_0": "Startet",
            "charging_state_1": "Nicht bereit (kein Fahrzeug verbunden oder gesperrt, z. B. durch Autorisierung)",
            "charging_state_2": "Ladebereit, warte auf das Fahrzeug",
            "charging_state_3": "Lädt",
            "charging_state_4": "Fehler",
            "charging_state_5": "Unterbrochen (angehalten oder Temperatur zu hoch)",
            "cable_state": "Kabelzustand",
            "cable_state_0": "Kein Kabel eingesteckt",
            "cable_state_1": "Kabel in der Wallbox eingesteckt",
            "cable_state_3": "Kabel in der Wallbox eingesteckt und verriegelt",
            "cable_state_5": "Kabel in Wallbox und Fahrzeug eingesteckt",
            "cable_state_7": "Kabel in Wallbox und Fahrzeug eingesteckt und verriegelt",
            "unknown": "Unbekannt",
            "error_code": "Fehlercode",
            "power": "Leistung",
            "energy_session": "Geladene Energie (Ladevorgang)",
            "energy_total": "Gesamtenergie",
            "currents": "Ströme L1, L2, L3",
            "voltages": "Spannungen L1, L2, L3",
            "power_factor": "Leistungsfaktor",
            "rfid": "RFID-Karte",
            "max_current": "Erlaubter Strom",
            "max_supported_current": "Maximal unterstützter Strom",
            "phases": "Phasen",
            "phase_switch_available": "Umschaltung per Modbus verfügbar",
            "phase_switch_unavailable": "keine Umschaltung per Modbus",
            "failsafe": "Failsafe in der Wallbox",
            "failsafe_inactive": "Nicht aktiv",
            "failsafe_active": /*SFN*/(current: string, timeout: number) => `${current} nach ${timeout} Sekunden`/*NF*/,
            "serial": "Seriennummer",
            "product": "Produktcode",
            "firmware": "Firmware-Version",
            "controlled": "Durch Lastmanagement gesteuert",
            "controlled_yes": /*SFN*/(current: string) => `Ja, angefordert: ${current}`/*NF*/,
            "controlled_no": "Nein",
            "read_errors": "Lesefehler",
            "write_errors": "Schreibfehler"
        },
        "script": {
            "save_failed": "Speichern der Einstellungen für Fremd-Wallboxen fehlgeschlagen.",
            "reboot_content_changed": "Einstellungen für Fremd-Wallboxen"
        }
    }
}
