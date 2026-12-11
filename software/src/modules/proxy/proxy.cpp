/* esp32-firmware
 * Copyright (C) 2020-2021 Erik Fleckstein <erik@tinkerforge.com>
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

#include "proxy.h"

#include "event_log_prefix.h"
#include "generated/module_dependencies.h"
#include "bindings/display_names.h"
#include "bindings/errors.h"
#include "bindings/hal_common.h"

#include "gcc_warnings.h"

extern TF_HAL hal;

void Proxy::pre_setup()
{
    devices_prototype = Config::Object({
        {"uid", Config::Str("", 0, 7)},
        {"port", Config::Str("", 0, 1)},
        {"name", Config::Str("", 0, 50)},
        {"device_id", Config::Uint16(0)},
    });

    devices = Config::Array(
        {},
        &devices_prototype,
        0, 12, Config::type_id<Config::ConfObject>()
    );

    error_counters = Config::Object({
        {"A", Config::Object({
                {"SpiTfpChecksum", Config::Uint32(0)},
                {"SpiTfpFrame", Config::Uint32(0)},
                {"TfpFrame", Config::Uint32(0)},
                {"TfpUnexpected", Config::Uint32(0)},
            })
        },
        {"B", Config::Object({
                {"SpiTfpChecksum", Config::Uint32(0)},
                {"SpiTfpFrame", Config::Uint32(0)},
                {"TfpFrame", Config::Uint32(0)},
                {"TfpUnexpected", Config::Uint32(0)},
            })
        },
        {"C", Config::Object({
                {"SpiTfpChecksum", Config::Uint32(0)},
                {"SpiTfpFrame", Config::Uint32(0)},
                {"TfpFrame", Config::Uint32(0)},
                {"TfpUnexpected", Config::Uint32(0)},
            })
        },
        {"D", Config::Object({
                {"SpiTfpChecksum", Config::Uint32(0)},
                {"SpiTfpFrame", Config::Uint32(0)},
                {"TfpFrame", Config::Uint32(0)},
                {"TfpUnexpected", Config::Uint32(0)},
            })
        },
        {"E", Config::Object({
                {"SpiTfpChecksum", Config::Uint32(0)},
                {"SpiTfpFrame", Config::Uint32(0)},
                {"TfpFrame", Config::Uint32(0)},
                {"TfpUnexpected", Config::Uint32(0)},
            })
        },
        {"F", Config::Object({
                {"SpiTfpChecksum", Config::Uint32(0)},
                {"SpiTfpFrame", Config::Uint32(0)},
                {"TfpFrame", Config::Uint32(0)},
                {"TfpUnexpected", Config::Uint32(0)},
            })
        }
    });

    config = ConfigRoot{Config::Object({
         {"authentication_secret", Config::Str("", 0, 64)},
         {"listen_address", Config::Str("0.0.0.0", 7, 15)},
         {"listen_port", Config::Uint16(4223)},
         {"listen_address_v6", Config::Str("::", 2, INET6_ADDRSTRLEN - 1)},
    }),  [this](Config &cfg, ConfigSource source) -> String {
        IPAddress listen_address;
        if (!listen_address.fromString(cfg.get("listen_address")->asEphemeralCStr())) {
            return "Failed to parse \"listen_address\": Expected format is dotted decimal, i.e. 10.0.0.1";
        }

        IPAddress listen_address_v6;
        if (!listen_address_v6.fromString(cfg.get("listen_address_v6")->asEphemeralCStr())) {
            return "Failed to parse \"listen_address_v6\": Expected format is an IPv6 address, i.e. :: or fe80::1";
        }

        if (source != ConfigSource::File) {
            task_scheduler.scheduleOnce([this]() {
                this->apply_config();
            });
        }

        return "";
    }};
}

void Proxy::setup()
{
    api.restorePersistentConfig("proxy/config", &config);

    apply_config();

    uint16_t i = 0;
    char uid[7] = {0};
    char port_name;
    uint16_t device_id;

    while (tf_hal_get_device_info(&hal, i, uid, &port_name, &device_id) == TF_E_OK) {
        auto last_device = devices.add();

        last_device->get("uid")->updateString(uid);
        last_device->get("port")->updateString(String(port_name));
        last_device->get("name")->updateString(tf_get_device_display_name(device_id));
        last_device->get("device_id")->updateUint(device_id);
        ++i;
    }

    initialized = true;
}

void Proxy::apply_config()
{
    // Disconnect the net from the HAL before destroying it
    tf_hal_set_net(&hal, nullptr);

    // Destroy the old net if it was previously created
    tf_net_destroy(&net);

    // We have to hold the secret as a (owning) string here:
    // config.get("authentication_secret")->asCStr() seems to
    // still get invalidated between setup and register_urls.
    this->auth_secret = config.get("authentication_secret")->asString();
    const char *secret = this->auth_secret.length() == 0 ? nullptr : this->auth_secret.c_str();

    int ret = tf_net_create(&net, config.get("listen_address")->asEphemeralCStr(), config.get("listen_port")->asUint16(), secret);

    if (ret != TF_E_OK) {
        logger.printfln("Failed to initialize proxy: Listen address invalid?");
        return;
    }

    ret = tf_net_set_listen_addr6(&net, config.get("listen_address_v6")->asEphemeralCStr(), config.get("listen_port")->asUint16());

    if (ret != TF_E_OK) {
        logger.printfln("Failed to initialize proxy IPv6: Listen address invalid?");
    }

    tf_hal_set_net(&hal, &net);
}

void Proxy::register_urls()
{
    api.addState("proxy/error_counters", &error_counters);
    api.addState("proxy/devices", &devices);
    api.addPersistentConfig("proxy/config", &config, {"authentication_secret"});

    task_scheduler.scheduleUncancelable([this]() {
        char char_str[2];
        char_str[1] = 0;

        for(char c = 'A'; c <= 'F'; ++c) {
            uint32_t spitfp_checksum, spitfp_frame, tfp_frame, tfp_unexpected;

            tf_hal_get_error_counters(&hal, c, &spitfp_checksum, &spitfp_frame, &tfp_frame, &tfp_unexpected);

            char_str[0] = c;
            Config *port_error_counters = static_cast<Config *>(error_counters.get(char_str, 1));

            port_error_counters->get("SpiTfpChecksum")->updateUint(spitfp_checksum);
            port_error_counters->get("SpiTfpFrame"   )->updateUint(spitfp_frame);
            port_error_counters->get("TfpFrame"      )->updateUint(tfp_frame);
            port_error_counters->get("TfpUnexpected" )->updateUint(tfp_unexpected);
        }
    }, 5_s, 5_s);
}
