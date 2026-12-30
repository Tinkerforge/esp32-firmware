/* esp32-firmware
 * Copyright (C) 2023 Mattias Schäffersmann <mattias@tinkerforge.com>
 * Copyright (C) 2024 Matthias Bolte <matthias@tinkerforge.com>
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

#include <stdint.h>

#include "config.h"
#include "modules/meters/imeter.h"
#include "modules/meters/generated/meter_value_id.h"
#include "modules/meters/generated/meter_location.enum.h"
#include "modules/modbus_tcp_client/generic_modbus_tcp_client.h"
#include "modules/modbus_tcp_client/generated/modbus_register_type.enum.h"
#include "modules/modbus_tcp_client/generated/modbus_value_type.enum.h"
#include "generated/meter_modbus_tcp_table_id.enum.h"
#include "generated/meter_modbus_tcp_variant_id.enum.h"
#include "generated/meter_modbus_tcp_virtual_meter_enums.h"
#include "generated/shelly_pro_3em_device_profile.enum.h"
#include "generated/shelly_em_monophase_channel.enum.h"
#include "generated/shelly_em_monophase_mapping.enum.h"
#include "generated/carlo_gavazzi_phase.enum.h"

#if defined(__GNUC__)
    #pragma GCC diagnostic push
    #include "gcc_warnings.h"
    #pragma GCC diagnostic ignored "-Weffc++"
#endif

#define METER_MODBUS_TCP_REGISTER_BUFFER_SIZE 32

class MeterModbusTCP final : protected GenericModbusTCPClient, public IMeter
{
public:
    struct ValueTransform {
        float offset;
        float scale_factor;
    };

    struct ValueSpec {
        size_t start_address;
        ModbusRegisterType register_type;
        ModbusValueType value_type;
        bool drop_sign;
        uint8_t transform_index;
    };

    struct ReadBlock {
        uint8_t register_count;
        uint8_t specs_length;
    };

    struct TableSpec {
        const ValueSpec *specs;
        const ValueTransform *transforms;
        const ReadBlock *blocks;
        const MeterValueID *ids;
        const uint8_t *index; // nullptr means identity mapping
        uint16_t blocks_length;
        uint16_t ids_length;
        MeterModbusTCPVariantID variant_id;
        MeterLocation fixed_location;
        bool f32_negative_max_as_nan;
    };

    MeterModbusTCP(uint32_t slot_, Config *state_, Config *errors_, TFModbusTCPClientPool *pool_) :
        GenericModbusTCPClient("meters_mbtcp", format_meter_slot(slot_), pool_), slot(slot_), state(state_), errors(errors_) {}

    [[gnu::const]] MeterClassID get_class() const override;
    void setup(Config *ephemeral_config) override;
    void register_events() override;
    void pre_reboot() override;

    bool supports_power()         override {return true;}
    bool supports_energy_import() override {return true;}
    bool supports_energy_imexsum()override {return true;}
    bool supports_energy_export() override {return true;}
    bool supports_currents()      override {return true;}

private:
    struct ParseContext {
        size_t start_address;

        union {
            uint16_t u;
            uint16_t r;
        } c16;

        union {
            uint32_t u;
            float f;
            uint16_t r[2];
        } c32;

        union {
            uint64_t u;
            double f;
            uint16_t r[4];
        } c64;

        float value;
    };

    // returns true for continue, returns false for restart
    typedef bool (MeterModbusTCP::*ParseFunction)(ParseContext *ctx);

    void connect_callback(TFGenericTCPClientConnectResult result, TFGenericTCPClientPoolShareLevel share_level) override;
    void disconnect_callback(TFGenericTCPClientDisconnectReason reason, TFGenericTCPClientPoolShareLevel share_level) override;
    void set_table(const TableSpec *new_table);
    void read_next();
    void read_done();
    bool parse();

    bool parse_sungrow_hybrid_inverter_output_type(ParseContext *ctx);
    bool parse_sungrow_string_inverter_output_type(ParseContext *ctx);
    bool parse_deye_hybrid_inverter_battery_device_type(ParseContext *ctx);
    bool parse_deye_hybrid_inverter_pv_device_type(ParseContext *ctx);
    bool parse_goodwe_inverter_grid_detect(ParseContext *ctx);
    bool parse_goodwe_inverter_battery_modes(ParseContext *ctx);
    bool parse_fronius_gen24_plus_battery_type(ParseContext *ctx);
    bool parse_huawei_sun2000_battery_product_model(ParseContext *ctx);
    bool parse_huawei_sun2000_pv_string_count(ParseContext *ctx);
    bool parse_huawei_sun2000_smart_dongle_battery_product_model(ParseContext *ctx);
    bool parse_fronius_verto_plus_battery_type(ParseContext *ctx);
    bool parse_fox_ess_h3_pro_hybrid_inverter_version_detect(ParseContext *ctx);
    bool parse_phoenix_contact_empro_detect(ParseContext *ctx);
    bool parse_sungrow_hybrid_inverter_grid(ParseContext *ctx);
    bool parse_sungrow_string_inverter_grid(ParseContext *ctx);
    bool parse_sungrow_hybrid_inverter_battery(ParseContext *ctx);
    bool parse_victron_energy_gx_load(ParseContext *ctx);
    bool parse_victron_energy_gx_pv(ParseContext *ctx);
    bool parse_goodwe_inverter_battery_1_plus_2(ParseContext *ctx);
    bool parse_goodwe_inverter_pv(ParseContext *ctx);
    bool parse_fronius_gen24_plus_battery(ParseContext *ctx);
    bool parse_solaredge_hybrid_inverter_battery_1_plus_2(ParseContext *ctx);
    bool parse_solaredge_hybrid_inverter_pv(ParseContext *ctx);
    bool parse_fox_ess_h3_smart_hybrid_inverter_battery_1(ParseContext *ctx);
    bool parse_fox_ess_h3_smart_hybrid_inverter_battery_2(ParseContext *ctx);
    bool parse_fox_ess_h3_smart_hybrid_inverter_battery_1_plus_2(ParseContext *ctx);
    bool parse_fox_ess_h3_pro_hybrid_inverter_battery_1(ParseContext *ctx);
    bool parse_fox_ess_h3_pro_hybrid_inverter_battery_2(ParseContext *ctx);
    bool parse_fox_ess_h3_pro_hybrid_inverter_battery_1_plus_2(ParseContext *ctx);
    bool parse_sma_hybrid_inverter_battery(ParseContext *ctx);
    bool parse_varta_flex_grid(ParseContext *ctx);
    bool parse_varta_flex_battery(ParseContext *ctx);
    bool parse_solis_hybrid_inverter_battery(ParseContext *ctx);
    bool parse_solis_hybrid_inverter_load(ParseContext *ctx);
    bool parse_solis_hybrid_inverter_pv(ParseContext *ctx);
    bool parse_growatt_hybrid_inverter(ParseContext *ctx);
    bool parse_growatt_hybrid_inverter_grid(ParseContext *ctx);
    bool parse_growatt_hybrid_inverter_battery(ParseContext *ctx);
    bool parse_growatt_hybrid_inverter_load(ParseContext *ctx);
    bool parse_fronius_verto_plus_battery(ParseContext *ctx);

#include "generated/meter_modbus_tcp_parse_declarations.inc"

    uint32_t slot;
    Config *state;
    Config *errors;

    const TableSpec *table = nullptr;
    ParseFunction parse_function = nullptr;
    const TableSpec *primary_table = nullptr;
    size_t spec_index = 0;
    size_t block_index = 0;
    uint16_t register_buffer[METER_MODBUS_TCP_REGISTER_BUFFER_SIZE];
    MeterModbusTCPTableID table_id;
#include "generated/meter_modbus_tcp_virtual_meter_union.inc"
    bool read_allowed = false;
    bool reset_table_on_connect = false;

    union {
        // Sungrow hybrid inverter
        struct {
            uint16_t running_state;
            int16_t battery_current;
        } sungrow_hybrid_inverter;

        // Victron Energy GX
        struct {
            float ac_consumption_l1;
            float ac_consumption_l2;
            float ac_consumption_l3;
            float ac_coupled_pv_power_on_output_l1;
            float ac_coupled_pv_power_on_output_l2;
            float ac_coupled_pv_power_on_output_l3;
            float ac_coupled_pv_power_on_input_l1;
            float ac_coupled_pv_power_on_input_l2;
            float ac_coupled_pv_power_on_input_l3;
            float ac_coupled_pv_power_on_generator_l1;
            float ac_coupled_pv_power_on_generator_l2;
            float ac_coupled_pv_power_on_generator_l3;
            float dc_coupled_pv_power;
        } victron_energy_gx;

        // Shelly Pro EM
        struct {
            ShellyEMMonophaseChannel monophase_channel;
            ShellyEMMonophaseMapping monophase_mapping;
        } shelly_pro_em;

        // Shelly Pro 3EM
        struct {
            ShellyPro3EMDeviceProfile device_profile;
            ShellyEMMonophaseChannel monophase_channel;
            ShellyEMMonophaseMapping monophase_mapping;
        } shelly_pro_3em;

        // GoodWe inverter
        struct {
            uint16_t battery_1_mode;
            uint16_t battery_2_mode;
            float battery_1_voltage;
            float battery_1_current;
            float battery_1_power;
            float bms_1_pack_temperature;
            float battery_1_capacity;
            float battery_2_voltage;
            float battery_2_current;
            float battery_2_power;
            float bms_2_pack_temperature;
            float battery_2_capacity;
            uint32_t pv_mode;
            float pv1_voltage;
            float pv1_current;
            float pv1_power;
            float pv2_voltage;
            float pv2_current;
            float pv2_power;
            float pv3_voltage;
            float pv3_current;
            float pv3_power;
            float pv4_voltage;
            float pv4_current;
            float pv4_power;
        } goodwe_inverter;

        // Fronius GEN24 Plus
        struct {
            uint16_t integer_model_id_or_float_varmaxpct;
            uint16_t integer_model_length_or_float_varavalpct;
            uint16_t integer_input1_id_or_float_model_id;
            uint16_t integer_input1_id_string_or_float_model_length;
            size_t integer_start_address_shift;
            int16_t dca_sf;
            int16_t dcv_sf;
            int16_t dcw_sf;
            int16_t dcwh_sf;
            float charge_dca;
            float charge_dcv;
            float charge_dcw;
            float charge_dcwh;
            float discharge_dca;
            float discharge_dcv;
            float discharge_dcw;
            float discharge_dcwh;
            float chastate;
            int16_t chastate_sf;
        } fronius_gen24_plus;

        // Fronius Verto Plus
        struct {
            uint16_t integer_model_id_or_float_varmaxpct;
            uint16_t integer_model_length_or_float_varavalpct;
            uint16_t integer_input1_id_or_float_model_id;
            uint16_t integer_input1_id_string_or_float_model_length;
            size_t integer_start_address_shift;
            int16_t dca_sf;
            int16_t dcv_sf;
            int16_t dcw_sf;
            int16_t dcwh_sf;
            float charge_dca;
            float charge_dcv;
            float charge_dcw;
            float charge_dcwh;
            float discharge_dca;
            float discharge_dcv;
            float discharge_dcw;
            float discharge_dcwh;
            float chastate;
            int16_t chastate_sf;
        } fronius_verto_plus;

        // Carlo Gavazzi EM100
        struct {
            CarloGavazziPhase phase;
        } carlo_gavazzi_em100;

        // Carlo Gavazzi ET100
        struct {
            CarloGavazziPhase phase;
        } carlo_gavazzi_et100;

        // Carlo Gavazzi EM510
        struct {
            CarloGavazziPhase phase;
        } carlo_gavazzi_em510;

        // SolarEdge hybrid inverter
        struct {
            float battery_1_rated_energy;
            float battery_1_temperature;
            float battery_1_voltage;
            float battery_1_current;
            float battery_1_power;
            float battery_1_export_energy;
            float battery_1_import_energy;
            float battery_1_state_of_charge;
            uint32_t battery_1_status;
            float battery_2_rated_energy;
            float battery_2_temperature;
            float battery_2_voltage;
            float battery_2_current;
            float battery_2_power;
            float battery_2_export_energy;
            float battery_2_import_energy;
            float battery_2_state_of_charge;
            uint32_t battery_2_status;
            float dc_power;
            int16_t dc_power_sf;
        } solaredge_hybrid_inverter;

        // Fox ESS H3 Smart hybrid inverter
        struct {
            uint16_t bms_1_connection_status;
            float bms_1_voltage;
            float bms_1_current;
            float bms_1_temperature;
            float bms_1_soc;
            float bms_1_design_energy;
            uint16_t bms_2_connection_status;
        } fox_ess_h3_smart_hybrid_inverter;

        // Fox ESS H3 Pro hybrid inverter
        struct {
            uint16_t bms_1_connection_status;
            float bms_1_voltage;
            float bms_1_current;
            float bms_1_temperature;
            float bms_1_soc;
            float bms_1_design_energy;
            uint16_t bms_2_connection_status;
        } fox_ess_h3_pro_hybrid_inverter;

        // SMA hybrid inverter
        struct {
            float battery_charge_power;
            float battery_discharge_power;
        } sma_hybrid_inverter;

        // VARTA flex
        struct {
            float grid_power;
            int16_t grid_power_sf;
            float battery_active_power;
            float battery_apparent_power;
            float battery_total_charge_energy;
            float battery_installed_capacity;
            int16_t battery_active_power_sf;
            int16_t battery_apparent_power_sf;
            int16_t battery_total_charge_energy_sf;
            int16_t battery_installed_capacity_sf;
        } varta_flex;

        // Solis hybrid inverter
        struct {
            float battery_current;
            uint16_t battery_current_direction;
            float battery_power;
            float house_load_power;
            float backup_load_power;
            float dc_voltage_1;
            float dc_current_1;
            float dc_voltage_2;
            float dc_current_2;
            float dc_voltage_3;
            float dc_current_3;
            float dc_voltage_4;
            float dc_current_4;
        } solis_hybrid_inverter;

        // Growatt hybrid inverter
        struct {
            float ipf_raw;
            float grid_forward_power;
            float grid_reverse_power;
            float battery_current;
            float battery_discharge_power;
            float battery_power_signed;
            float total_load_power;
        } growatt_hybrid_inverter;
    };

    union {
#include "generated/meter_modbus_tcp_parse_structs.inc"
    };
};

#if defined(__GNUC__)
    #pragma GCC diagnostic pop
#endif
