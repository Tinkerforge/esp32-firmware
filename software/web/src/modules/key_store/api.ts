import { PERequestState } from "./generated/pe_request_state.enum";

interface slot {
    key: boolean,
    public_key_sha256: string,
    csr_subject: string,
    certificate: boolean,
    common_name: string,
    issuer_common_name: string,
    serial: string,
    not_before: string,
    not_after: string,
    fingerprint_sha256: string,
    root_fingerprint_sha256: string,
}

export interface state {
    device: slot,
    pe: slot,
}

export interface config {
    server_url: string,
    cert_id: number,
}

export interface pe_request_state {
    state: PERequestState,
    message: string,
    contact_support: boolean,
}
