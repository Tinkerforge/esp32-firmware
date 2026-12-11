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

// Root certificates of the vehicle manufacturers for ISO 15118-20 mutual TLS.
// The bundle comes from a server or from an upload and is stored on the data partition.

#pragma once

#include <stddef.h>
#include <stdint.h>
#include <memory>

#include <TFTools/Micros.h>

#include "async_https_client.h"
#include "config.h"
#include "generated/oem_roots_source.enum.h"
#include "generated/oem_roots_update_state.enum.h"

class OemRoots final
{
public:
    static constexpr size_t MAX_BUNDLE_SIZE = 96 * 1024;
    static constexpr size_t MAX_ROOT_COUNT = 64;

    OemRoots() {}

    void pre_setup();
    void setup();
    void register_urls();

    // The stored bundle as PEM. nullptr if there is none.
    std::unique_ptr<char[]> get_bundle();

    // Checks the server soon if the automatic update is wanted.
    void check_soon();

private:
    static constexpr size_t SHA256_HEX_LENGTH = 64;

    struct BundleInfo {
        uint32_t count;
        uint32_t names_size;
        char sha256[SHA256_HEX_LENGTH + 1];
    };

    // pem[pem_len] has to be the terminator. Returns nullptr or the reason of the refusal.
    static const char *validate_bundle(const char *pem, size_t pem_len, BundleInfo *info);

    const char *store_bundle(const char *pem, size_t pem_len, const BundleInfo &info, OEMRootsSource source, uint32_t version);
    const char *upload_bundle(const char *pem, size_t pem_len);
    void remove_bundle();
    void load_bundle();
    void set_bundle_state(const BundleInfo *info, size_t size);

    bool is_auto_update_wanted();
    void schedule_check(millis_t delay);
    bool start_update(String &errmsg);
    void request(const char *path, size_t capacity, void (OemRoots::*handler)());
    void handle_meta();
    void handle_bundle();
    void finish_update(OEMRootsUpdateState result, const char *error);

    ConfigRoot config;
    ConfigRoot state;
    ConfigRoot stored;

    AsyncHTTPSClient https_client;
    std::unique_ptr<char[]> response;
    size_t response_len = 0;
    size_t response_capacity = 0;
    bool response_overflow = false;

    uint32_t offered_version = 0;
    uint32_t offered_count = 0;
    size_t offered_size = 0;
    char offered_sha256[SHA256_HEX_LENGTH + 1] = {};

    bool bundle_usable = false;
    uint64_t check_task = 0;
    uint8_t failed_checks = 0;
};
