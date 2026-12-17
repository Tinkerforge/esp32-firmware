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

#include "../isotls.h"
#include "vehicle_certificate.h"

#include "event_log_prefix.h"
#include "../generated/module_dependencies.h"
#include "tools/freertos.h"
#include "tools/certificate_time.h"
#include "tools/malloc.h"

#include <stdlib.h>
#include <string.h>

#include "mbedtls/error.h"

namespace {

// Don't inline error logger, keeps the buffer off the stack.
[[gnu::noinline]]
void log_mbedtls_error(int error, const char *msg)
{
    char error_buf[128];
    mbedtls_strerror(error, error_buf, sizeof(error_buf));
    iso15118.trace("ISOTLS: %s: -0x%04x (%s)", msg, static_cast<unsigned>(-error), error_buf);
}

bool cert_signature_is_valid(const mbedtls_x509_crt *child, mbedtls_x509_crt *parent)
{
    const int sig_result = x509_crt_check_signature(child, parent, nullptr);

    if (sig_result == 0) {
        return true;
    }

    log_mbedtls_error(sig_result, "Certificate signature check failed");
    return false;
}

bool same_certificate(const mbedtls_x509_crt *a, const mbedtls_x509_crt *b)
{
    return a->raw.len == b->raw.len && memcmp(a->raw.p, b->raw.p, a->raw.len) == 0;
}

} // namespace

void ISOTLS::hand_off_vehicle_chain()
{
    // HUB20-432-001/002: start OCSP after the handshake, before authorization.
    mbedtls_x509_crt **vehicle_certs = verification_context->certs;
    size_t count = 0;

    while (count < CERTS_MAX_VERIFY && vehicle_certs[count] != nullptr) {
        count++;
    }

    if (count == 0) {
        return;
    }

    // HUB20-432-006 excludes the trust anchor appended by Mbed TLS.
    mbedtls_x509_crt *root = verification_context->anchor_root;
    size_t chain_len = count;
    mbedtls_x509_crt *topmost = vehicle_certs[count - 1];

    if (topmost->issuer_raw.len == topmost->subject_raw.len
     && memcmp(topmost->issuer_raw.p, topmost->subject_raw.p, topmost->subject_raw.len) == 0) {
        root = topmost;
        chain_len = count - 1;
    }

    if (chain_len == 0) {
        return;
    }

    IIso15118CredentialProvider::CertDer chain[CERTS_MAX_VERIFY];

    for (size_t i = 0; i < chain_len; i++) {
        chain[i] = {vehicle_certs[i]->raw.p, vehicle_certs[i]->raw.len};
    }

    bool ok = iso15118.credentials().request_vehicle_chain_status(chain, chain_len,
                                                                  root != nullptr ? root->raw.p : nullptr,
                                                                  root != nullptr ? root->raw.len : 0);
    iso15118.trace("ISOTLS: Vehicle chain status check %s (%zu certificates)", ok ? "started" : "not started", chain_len);
}

void ISOTLS::verify_intermediate_certs()
{
    mbedtls_x509_crt **vehicle_certs = verification_context->certs;
    bool success = true;
    size_t topmost_idx = CERTS_MAX_VERIFY - 1;

    // Index 0 is the leaf, verified on the other core.
    for (size_t i = 1; i < CERTS_MAX_VERIFY - 1; i++) {
        mbedtls_x509_crt *child  = vehicle_certs[i];
        mbedtls_x509_crt *parent = vehicle_certs[i + 1];

        if (parent == nullptr) {
            topmost_idx = i;
            break;
        }

        if (!cert_signature_is_valid(child, parent)) {
            iso15118.trace("ISOTLS: Intermediate certificate %zu failed verification", i);
            success = false;
            break;
        }
    }

    // Mbed TLS may have appended the installed anchor to the chain.
    if (success) {
        mbedtls_x509_crt *topmost = vehicle_certs[topmost_idx];
        success = false;

        for (mbedtls_x509_crt *root = trusted_ca_iso20; root != nullptr; root = root->next) {
            const bool installed = same_certificate(topmost, root);
            if (!installed && (topmost->issuer_raw.len != root->subject_raw.len
             || memcmp(topmost->issuer_raw.p, root->subject_raw.p, root->subject_raw.len) != 0)) {
                continue;
            }

            if (certificate_time_flags(*root, time(nullptr)) == 0 && (installed || cert_signature_is_valid(topmost, root))) {
                verification_context->anchor_root = root;
                success = true;
                break;
            }
        }

        if (!success) {
            iso15118.trace("ISOTLS: Topmost certificate failed verification against the trust store");
        }
    }

    verification_context->intermediates_valid = success;
}

void ISOTLS::verify_certs_task(void *ctx)
{
    ISOTLS *isotls = static_cast<ISOTLS *>(ctx);
    isotls->verify_intermediate_certs();

    xSemaphoreGive_nowarn(isotls->verification_context->sem_handle);
    vTaskDelete(NULL);
}

int ISOTLS::cert_verify(void *ctx, mbedtls_x509_crt *cert, int index, uint32_t *flags)
{
    if (index < 0) {
        return MBEDTLS_ERR_SSL_INTERNAL_ERROR;
    }

    if (static_cast<size_t>(index) > CERTS_MAX_VERIFY - 1) {
        iso15118.trace("Too many certificates in chain: %i/%zu", index + 1, CERTS_MAX_VERIFY);
        return MBEDTLS_ERR_SSL_INTERNAL_ERROR;
    }

    iso15118.trace("ISOTLS: EVCC certificate: %.*s -> %.*s", static_cast<int>(cert->issuer.val.len), cert->issuer.val.p, static_cast<int>(cert->subject.val.len), cert->subject.val.p);

    ISOTLS *isotls = static_cast<ISOTLS *>(ctx);
    verification_context_t *verify_ctx = isotls->verification_context;
    verify_ctx->certs[index] = cert;

    // A self-signed peer certificate is not necessarily an installed anchor.
    bool anchor = false;
    for (const mbedtls_x509_crt *root = isotls->trusted_ca_iso20; root != nullptr; root = root->next) {
        if (index > 0 && same_certificate(root, cert)) {
            anchor = true;
            break;
        }
    }
    if (!anchor) {
        *flags |= ISOVehicleCertificate::verify(*cert, index == 0, iso15118.credentials().is_vehicle_ocsp_required());
    }

    if (index > 0) {
        return 0;
    }

    mbedtls_x509_crt *leaf_cert = verify_ctx->certs[0];
    mbedtls_x509_crt *ca_cert   = verify_ctx->certs[1];

    if (ca_cert == nullptr) {
        iso15118.trace("ISOTLS: Rejecting self-signed peer certificate");
        *flags |= MBEDTLS_X509_BADCERT_NOT_TRUSTED;

        return 0;
    }

    // The worker checks the trust anchor even for chains without intermediates.
    const BaseType_t ret = xTaskCreatePinnedToCore(verify_certs_task, "verify_certs", 12288, ctx, 10, nullptr, 0); // Priority above httpd but below all other core 0 tasks.

    if (ret == pdPASS_nowarn) {
        verify_ctx->async_started = true;
    } else {
        iso15118.trace("ISOTLS: verify_certs task could not be created");

        isotls->verify_intermediate_certs();
    }

    if (!cert_signature_is_valid(leaf_cert, ca_cert)) {
        iso15118.trace("ISOTLS: Leaf certificate failed verification");
        *flags |= MBEDTLS_X509_BADCERT_NOT_TRUSTED;
    }

    // Both cores still verify signatures in parallel, but the result must be
    // known before Mbed TLS accepts Certificate.
    // Propagate failure through its normal, resumable certificate-alert path.
    if (verify_ctx->async_started) {
        xQueueSemaphoreTake(verify_ctx->sem_handle, portMAX_DELAY_nowarn);
        verify_ctx->async_started = false;
    }
    if (!verify_ctx->intermediates_valid) {
        *flags |= MBEDTLS_X509_BADCERT_NOT_TRUSTED;
    }

    // V2G20-3432: check the AKI against the authenticated issuer key.
    for (size_t i = 0; i < CERTS_MAX_VERIFY && verify_ctx->certs[i] != nullptr; ++i) {
        const mbedtls_x509_crt *child = verify_ctx->certs[i];
        const mbedtls_x509_crt *root = verify_ctx->anchor_root;
        if (root != nullptr && same_certificate(child, root)) {
            break;
        }
        const mbedtls_x509_crt *issuer = (i + 1) < CERTS_MAX_VERIFY ? verify_ctx->certs[i + 1] : nullptr;
        if (issuer == nullptr) {
            issuer = root;
        }
        // AMD1 B.2.3 permits a single CA with an unused pathLen of 1.
        const bool issuer_is_anchor = issuer != nullptr && root != nullptr && same_certificate(issuer, root);
        if ((i == 1) && (issuer != nullptr) && !issuer_is_anchor && (child->MBEDTLS_PRIVATE(max_pathlen) != 1)) {
            *flags |= ISOVehicleCertificate::POLICY_FAILURE;
        }
        if (issuer != nullptr && !ISOVehicleCertificate::issuer_key_matches(*child, *issuer)) {
            *flags |= ISOVehicleCertificate::POLICY_FAILURE;
        }
    }

    return 0;
}
