import { ConnectionState } from "./generated/connection_state.enum";
import { RegistrationState } from "./generated/registration_state.enum";

export interface config {
    enable: boolean;
    uuid: string;
    password: string;
    relay_host: string;
    relay_port: number;
    cert_id: number;
    mtu: number;
    service_token_user_uuid: string;
    service_token_timestamp_minutes: number;
    provisioning_user_uuid?: string;
    provisioning_until?: number;
    provisioning_refusal?: string;
    users: user[];
}

interface user {
    id: number;
    email: string;
    uuid: string;
    public_key: string;
}

export interface remove_user {
    id: number;
}

export interface registration_state {
    state: RegistrationState;
    message: string;
}

export interface register {
    config: registration_config;
    login_key?: string;
    auth_token?: string;
    secret_key?: string;
    public_key?: string;
    user_uuid?: string;
    note: string;
}

export interface add_user {
    secret_key?: string;
    public_key?: string;
    note: string;
    email: string;
    login_key?: string;
    auth_token?: string;
    user_uuid?: string;
}

interface registration_config {
    enable: boolean;
    relay_host: string;
    relay_port: number;
    email: string;
    cert_id: number;
    mtu: number;
}

export interface ping_state {
    packets_sent: number;
    packets_received: number;
    time_elapsed_ms: number;
}

export interface start_ping {
    use_mtu: boolean;
}
export type stop_ping = {};

interface StateUser {
    state: ConnectionState;
    user: number;
    connection: number;
    last_state_change: number; // Unix timestamp in seconds
}

export type state = StateUser[];
export type get_login_salt = registration_config;
export type get_secret_salt = registration_config;
export type config_update = registration_config;
export type login = register;
export type service_token_register = {};
export type provision = {};
