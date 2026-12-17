/* esp32-firmware
 * Copyright (C) 2025-2026 Olaf Lüke <olaf@tinkerforge.com>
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

#include "module.h"
#include "config.h"

#include "cbv2g/common/exi_bitstream.h"
#include "cbv2g/iso_20/iso20_CommonMessages_Datatypes.h"
#include "cbv2g/iso_20/iso20_CommonMessages_Decoder.h"
#include "cbv2g/iso_20/iso20_CommonMessages_Encoder.h"
#include "cbv2g/iso_20/iso20_AC_Datatypes.h"
#include "cbv2g/iso_20/iso20_AC_Decoder.h"
#include "cbv2g/iso_20/iso20_AC_Encoder.h"

#include "common.h"
#include "sdp.h"  // For V2GTPPayloadType
#include "generated/iso20_state.enum.h"

#include "options.h"

#if OPTIONS_ISO15118_PNC_ENABLED()
#include "pnc.h"
#endif

#define ISO20_SESSION_ID_LENGTH 8

// ISO 15118-20 Table 205: ServiceDetail ParameterSet values
static constexpr int ISO20_CONNECTOR_SINGLE_PHASE = 1;
static constexpr int ISO20_CONNECTOR_THREE_PHASE  = 2;
static constexpr int ISO20_CONTROL_MODE_DYNAMIC   = 2;
static constexpr int ISO20_MOBILITY_NEEDS_PROVIDED_BY_EVCC = 1;
static constexpr int ISO20_PRICING_NONE = 0;

// Application-defined ParameterSetIDs (matching our ServiceDetail response)
static constexpr uint16_t ISO20_PARAM_SET_THREE_PHASE  = 1;
static constexpr uint16_t ISO20_PARAM_SET_SINGLE_PHASE = 2;

inline float physical_value_to_float(const iso20_RationalNumberType *value)
{
    return physical_value_to_float(value->Value, value->Exponent);
}

inline float physical_value_to_float(const iso20_ac_RationalNumberType *value)
{
    return physical_value_to_float(value->Value, value->Exponent);
}

class ISO20 final
{
public:
    ISO20(){}
    void pre_setup();
    void handle_bitstream(exi_bitstream *exi, V2GTPPayloadType payload_type);
    void reset_session();

    ConfigRoot api_state;

    // EXI document structures for common messages (allocated on first use)
    struct iso20_exiDocument *iso20DocDec = nullptr;
    struct iso20_exiDocument *iso20DocEnc = nullptr;

    // EXI document structures for AC-specific messages (allocated on first use)
    struct iso20_ac_exiDocument *iso20AcDocDec = nullptr;
    struct iso20_ac_exiDocument *iso20AcDocEnc = nullptr;

    // Session ID (8 bytes for ISO 20)
    uint8_t session_id[ISO20_SESSION_ID_LENGTH];
    uint64_t next_timeout = 0;

private:
    void dispatch_common_messages();
    void dispatch_ac_messages();
    void send_failed_response(iso20_responseCodeType rc);
    static void fill_cert_installation_dummy(struct iso20_CertificateInstallationResType *res, iso20_responseCodeType code, iso20_processingType processing);
    void send_ac_failed_unknown_session();

    // Common message handlers
    void handle_session_setup_req();
    void handle_authorization_setup_req();
    void handle_authorization_req();
    void handle_service_discovery_req();
    void handle_service_detail_req();
    void handle_service_selection_req();
    void handle_schedule_exchange_req();
    void handle_power_delivery_req();
    void handle_session_stop_req();
    void prepare_header(struct iso20_MessageHeaderType *header);

    // AC-specific message handlers
    void handle_ac_bitstream(exi_bitstream *exi);
    void handle_ac_charge_parameter_discovery_req();
    void handle_ac_charge_loop_req();
    void prepare_ac_header(struct iso20_ac_MessageHeaderType *header);

    void trace_header(const struct iso20_MessageHeaderType *header, const char *name);
    void trace_request_response();
    void trace_ac_request_response();

    ISO20State state = ISO20State::Idle;
    bool soc_read = false;  // Set after first SoC reading in read_soc_only mode

    // [V2G20-1821] EV declares asymmetric capability by sending _L2/_L3 in AC_ChargeParameterDiscoveryReq.
    // [V2G20-1822] SECC shall not send _L2/_L3 unless the EV declared this capability.
    // When true, the SECC can use per-phase EVSETargetActivePower to switch between
    // 1-phase and 3-phase without ServiceRenegotiation.
    bool ev_supports_asymmetric = false;

    // Selected service from ServiceSelectionReq
    uint16_t selected_service_id = 0;
    uint16_t selected_parameter_set_id = 0;
    bool is_selected_three_phase() const { return selected_parameter_set_id == ISO20_PARAM_SET_THREE_PHASE; }

#if OPTIONS_ISO15118_PNC_ENABLED()
    bool pnc_offered = false;
    bool pnc_verified = false;
    bool cert_install_offered = false;
    uint8_t gen_challenge[PNC_CHALLENGE_LEN];
    PncVerifyJob *pnc_job = nullptr;

    void reset_pnc_session();
    void offer_pnc(struct iso20_AuthorizationSetupResType *res);
    void authorize_pnc(const struct iso20_AuthorizationReqType *req, struct iso20_AuthorizationResType *res);
    bool start_pnc_verify(const struct iso20_AuthorizationReqType *req);
    void handle_certificate_installation_req();
#endif
};

#include "options_end.h"
