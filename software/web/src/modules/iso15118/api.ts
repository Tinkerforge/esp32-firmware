//#include "../../options.inc"

import { ModemUpdateState } from "./generated/modem_update_state.enum";
import { OEMRootsSource } from "./generated/oem_roots_source.enum";
import { OEMRootsUpdateState } from "./generated/oem_roots_update_state.enum";
import { PERequestState } from "./generated/pe_request_state.enum";

export interface config {
    autocharge: boolean;
    read_soc: boolean;
    charge_via_iso15118: boolean;
    min_charge_current: number;
    fast_timeout: boolean;
}

//#if OPTIONS_ISO15118_ENABLE_TESTING_OPTIONS
export interface config_experimental {
    ef_teardown: boolean;
    nonegotiation_autocharge: boolean;
    nonegotiation_after_soc: boolean;
    ignore_soc_compatibility: boolean;
    prefer_din: boolean;
    shutdown_omit_schedule: boolean;
    shutdown_nonzero_pmax: boolean;
}
//#endif

export interface state_slac {
    state: number;
    modem_found: boolean;
    modem_initialization_tries: number;
    atten_char_indication_tries: number;
    attenuation_profile: number[];
    received_aag_lists: number;
    received_sounds: number;
    nmk: number[];
    nid: number[];
    evse_mac: number[];
    evse_mac_modem: number[];
    pev_mac: number[];
    pev_mac_modem: number[];
    pev_run_id: number[];
}

export interface state_sdp {
    state: number;
    evse_ip_address: number[];
    evse_port: number;
    evse_security: number;
    evse_transport_protocol: number;
    ev_security: number;
    ev_transport_protocol: number;
}

export interface state_common {
    state: number;
    supported_protocols: string[];
    protocol: string;
    encryption: number;
    tls_ready: boolean;
}

export interface oem_roots_state {
    state: OEMRootsUpdateState;
    error: string;
    source: OEMRootsSource;
    version: number;
    count: number;
    last_update: number;
}

export interface state_din70121 {
    state: number;
    session_id: number[];
    evcc_id: number[];
    soc: number;
}

export interface state_iso2 {
    state: number;
    session_id: number[];
    evcc_id: number[];
    soc: number;
    energy_capacity: number;
}

export interface state_iso20 {
    state: number;
    session_id: string;
    evcc_id: string;
    soc: number;
    active_power: number;
    energy_capacity: number;
}

export interface modem_firmware {
    available: boolean;
    embedded_version: string;
    modem_version: string;
    state: ModemUpdateState;
    progress: number; // [0..100]
    error: string;
}

export interface modem_firmware_update {
    force: boolean;
}

//APIPath:key_store/
export interface config___key_store {
    server_url: string;
    cert_id: number;
}

export interface pe_request_state {
    state: PERequestState;
    message: string;
    contact_support: boolean;
    pe_id: string;
    not_after: number; // UTC minutes since the Unix epoch, 0 if not installed
}
