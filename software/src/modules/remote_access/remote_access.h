/* esp32-firmware
 * Copyright (C) 2024 Frederic Henrichs <frederic@tinkerforge.com>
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

#include "remote_access_tunnel.h"
#include <esp_http_client.h>
#include <queue>
#include <memory>
#include <atomic>

#include <TFTools/Option.h>

#include "module.h"
#include "config.h"
#include "async_https_client.h"
#include "ping/ping_sock.h"
#include "generated/connection_state.enum.h"
#include "generated/registration_state.enum.h"
#include "language.h"
#include "modules/firmware_update/generated/signature_verify.h"
#include "modules/web_server/web_server.h"
#include "remote_access_packets.h"

#include "options.h"

struct sockaddr_in6;

struct HttpResponse {
    int status;
    char *cookie = nullptr;
    String body;
    uint64_t data_read = 0;
};

struct Connection {
    uint8_t id;
    std::unique_ptr<RemoteAccessTunnel> conn = nullptr;
    bool in_progress = false;
    uint8_t connection_uuid[16] = {};
};

struct ClosedConnect {
    uint8_t connection_uuid[16];
    micros_t closed_at;
};

struct WgKey;

class RemoteAccess final : public IModule {
public:
    void pre_setup() override;
    void setup() override;
    void register_urls() override;
    void register_events() override;

    void apply_config();

    bool is_connected_local_ip(const IPAddress &local_address, const IPAddress &remote_address);

    Config &get_ping_state();
    micros_t get_ping_start();

    void update_peer_info(uint8_t connection_idx, uint8_t peer_index, bool up, const ip_addr_t *addr, uint16_t port);

    uint16_t send_port = 0;

    // Sends a UDP packet to the discovered management server on port 12345.
    // Thread-safe: can be called without locking the inner socket.
    // Returns bytes sent on success, negative on error.
    int send_to_mgmt_server(const void *data, size_t len);

    // Copies a management address in lwIP context; peer addresses require discovery.
    bool management_socket_address(bool peer, uint16_t port, sockaddr_in6 &result) const;

    // Returns true if the management WireGuard tunnel is up and the inner socket is available.
    bool is_mgmt_connected() const;

    bool parse_uuid_string(const char *uuid_str, uint8_t *out);

#if OPTIONS_REMOTE_ACCESS_DEVICE_PROVISIONING()
    bool provisioning_active() const;
#endif

#if signature_sodium_public_key_length != 0 || defined(DEBUG_FS_ENABLE)
    // Authorization token decoded from an auth token or a verified service token.
    //
    // See https://github.com/Tinkerforge/esp32-remote-access/blob/main/data_type_definitions.md
    struct AuthorizationToken {
        uint8_t authorization[32] = {};   // 32 B authorization token
        char    user_uuid[37] = {};       // 36 B user UUID, NUL-terminated
        uint8_t user_public_key[32] = {}; // 32 B user public key
        String  user_email;               // variable-length user email
        uint8_t checksum[32] = {};        // 32 B argon2id checksum
        bool valid = false;
    } authorization_token;
#endif

private:
    void resolve_management();
    void connect_management();
    std::unique_ptr<RemoteAccessTunnel> create_tunnel(uint8_t slot, uint16_t local_port, const char *remote_host,
                                                    const char *private_key, const char *psk, const char *remote_public_key);
    uint8_t get_connection(int32_t conn_id);
    void connect_remote_access(uint8_t i, uint16_t local_port, const ip_addr_t &endpoint);
    void close_all_remote_connections();
    void run_management();
    void handle_response_chunk(const AsyncHTTPSClientEvent *event);
#if signature_sodium_public_key_length != 0 || defined(DEBUG_FS_ENABLE)
    WebServerRequestReturnProtect handle_decode_auth_token(WebServerRequest request);
    WebServerRequestReturnProtect handle_service_token_register(WebServerRequest request);
    void fetch_service_token();
    void parse_service_token(bool provisioning = false);
    bool populate_authorization_token(const uint8_t *token_bytes, size_t decoded_token_len);
#endif

#if OPTIONS_REMOTE_ACCESS_DEVICE_PROVISIONING()
    static constexpr char provisioning_email[] = "kd@tinkerforge.com";
    void register_provisioning_urls();
    void track_provisioning_user(const char *uuid);
    void clear_provisioning_user(const String &uuid);
    void expire_provisioning_user();
#elif OPTIONS_PRODUCT_ID_IS_WARP4()
    void remove_stale_provisioning_user();
#endif

    const String &get_service_token_user_uuid() const;
    Option<uint8_t> get_user_id(const String &uuid) const;
    void track_temporary_user(const char *uuid, const String &email);
    void schedule_service_token_removal(millis_t delay);
    void cancel_service_token_removal();
    void remove_service_token_user();
    void remove_user(uint8_t id);
    void close_user_connections(uint8_t user_id);
    void handle_remove_user_packet(const uint8_t user_uuid_wire[16]);
    String register_with_relay(const Config &relay_config,
                               const unsigned char *pk,
                               const String &note,
                               const char *endpoint,
                               const String *auth_user_id,
                               const String *auth_token,
                               const String &email,
                               bool is_service_token);
    void run_request_with_next_stage(const String &url,
                                     esp_http_client_method_t method,
                                     const char *body,
                                     size_t body_size,
                                     const Config &next_config,
                                     std::function<void(const Config &config)> &&next_stage,
                                     int wrong_credentials_status = 0);
    void get_login_salt(const Config &user_config);
    void parse_login_salt();
    void get_secret(const Config &user_config);
    void parse_secret();
    void parse_registration(const Config &user_config, std::queue<WgKey> &keys, const String &public_key, const String &email, bool is_service_token);
    void parse_add_user(std::queue<WgKey> &key_cache, const String &pub_key, const String &email, uint8_t next_user_id, bool is_service_token);
    String allow_user_at_relay(const unsigned char *pk,
                               const String &email,
                               const String &user_uuid,
                               const String &login_key,
                               const String &auth_token,
                               const String &note,
                               uint8_t next_user_id,
                               bool is_service_token);
    void login(const Config &user_config, const String &login_key);
    void update_registration_state(RegistrationState state, const String &message = String());
    void update_connection_state(uint8_t conn_idx, uint8_t user, uint8_t connection, ConnectionState state_value);
    void management_auth_fail();
    void request_cleanup();
    void cleanup_after();
    bool user_already_registered(const String &email);
    void setup_inner_socket();
    void start_timeout_task();
    int start_ping(bool use_mtu);
    int stop_ping();
    int poll_for_mgmt_response(uint32_t timeout_ms, uint8_t *nack_reason);
    void release_inner_socket();
    void remember_closed_connect(const uint8_t *connection_uuid);
    bool was_connect_closed(const uint8_t *connection_uuid);
    int begin_charge_log_send(const char *filename, size_t filename_len, const char *display_name, size_t display_name_len, const char *user_uuid_str, Language language);
    int end_charge_log_send(int tcp_sock);
    int send_charge_log_metadata(const char *filename, size_t filename_len, const char *display_name, size_t display_name_len, int user_id, Language language);

    std::unique_ptr<RemoteAccessTunnel> management = nullptr;
    Connection remote_connections[MAX_USER_CONNECTIONS] = {};
    // The relay may still repeat a Connect after we got the Disconnect for it.
    ClosedConnect recently_closed_connects[MAX_USER_CONNECTIONS] = {};
    uint8_t next_closed_connect = 0;

    String jwt;
    int inner_socket = -1;
    uint16_t in_seq_number = 0;
    bool in_seq_number_valid = false;
    bool management_request_done = false;
    bool management_request_failed = false;
    bool management_request_allowed = true;
    bool management_auth_failed = false;
    std::atomic<bool> charge_log_sending = false;
    micros_t last_mgmt_alive = 0_us;
    uint8_t connected_interfaces = 0;
    uint8_t route_interface = 0;
    uint64_t task_id = 0;
    uint64_t management_task_id = 0;
    uint64_t timeout_task_id = 0;
    uint64_t service_token_removal_task_id = 0;
    uint8_t service_token_removal_attempts = 0;

    esp_ping_handle_t ping = nullptr;
    micros_t ping_start = 0_us;

    std::unique_ptr<AsyncHTTPSClient> https_client;
    String response_body;
    std::unique_ptr<uint8_t[]> encrypted_secret = nullptr;
    std::unique_ptr<uint8_t[]> secret_nonce = nullptr;

    ConfigRoot config;
    ConfigRoot connection_state;
    ConfigRoot registration_state;
    Config     users_config_prototype;
    ConfigRoot registration_config;
    ConfigRoot ping_command_config;
    ConfigRoot ping_state;
};

struct PingArgs {
    uint32_t packets_sent;
    uint32_t packets_received;
};

#include "options_end.h"
