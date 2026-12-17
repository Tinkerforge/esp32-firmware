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

#include "event_log_prefix.h"
#include "../generated/module_dependencies.h"
#include "tools.h"
#include "tools/malloc.h"

#include <string.h>

#include "mbedtls/asn1.h"
#include "mbedtls/oid.h"
#include "mbedtls/platform_util.h"

namespace {

size_t der_length_size(size_t len)
{
    if (len < 128) {
        return 1;
    }
    size_t bytes = 0;
    for (; len != 0; len >>= 8) {
        ++bytes;
    }
    return 1 + bytes;
}

uint8_t *write_der_length(uint8_t *p, size_t len)
{
    if (len < 128) {
        *p++ = static_cast<uint8_t>(len);
        return p;
    }
    const size_t bytes = der_length_size(len) - 1;
    *p++ = static_cast<uint8_t>(0x80 | bytes);
    for (size_t i = bytes; i > 0; --i) {
        *p++ = static_cast<uint8_t>(len >> ((i - 1) * 8));
    }
    return p;
}

struct iso20_dn_field_t {
    const char *oid;
    size_t oid_len;
    int default_tag;
    const unsigned char *value = nullptr;
    size_t value_len = 0;
    int value_tag = 0;
};

const mbedtls_x509_name *find_name_field(const mbedtls_x509_name *name, const char *oid, size_t oid_len)
{
    for (; name != nullptr; name = name->next) {
        if ((name->oid.len == oid_len) && (memcmp(name->oid.p, oid, oid_len) == 0)) {
            return name;
        }
    }
    return nullptr;
}

size_t iso20_dn_content_size(const iso20_dn_field_t *fields, size_t count)
{
    size_t result = 0;
    for (size_t i = 0; i < count; ++i) {
        const size_t oid_tlv = 1 + der_length_size(fields[i].oid_len) + fields[i].oid_len;
        const size_t value_tlv = 1 + der_length_size(fields[i].value_len) + fields[i].value_len;
        const size_t attribute = oid_tlv + value_tlv;
        const size_t attribute_tlv = 1 + der_length_size(attribute) + attribute;
        result += 1 + der_length_size(attribute_tlv) + attribute_tlv;
    }
    return result;
}

size_t iso20_dn_size(const iso20_dn_field_t *fields, size_t count)
{
    const size_t content = iso20_dn_content_size(fields, count);
    return 1 + der_length_size(content) + content;
}

uint8_t *write_iso20_dn(uint8_t *p, const iso20_dn_field_t *fields, size_t count)
{
    const size_t content_len = iso20_dn_content_size(fields, count);
    *p++ = MBEDTLS_ASN1_CONSTRUCTED | MBEDTLS_ASN1_SEQUENCE;
    p = write_der_length(p, content_len);

    for (size_t i = 0; i < count; ++i) {
        const size_t oid_tlv = 1 + der_length_size(fields[i].oid_len) + fields[i].oid_len;
        const size_t value_tlv = 1 + der_length_size(fields[i].value_len) + fields[i].value_len;
        const size_t attribute_len = oid_tlv + value_tlv;
        const size_t attribute_tlv = 1 + der_length_size(attribute_len) + attribute_len;
        *p++ = MBEDTLS_ASN1_CONSTRUCTED | MBEDTLS_ASN1_SET;
        p = write_der_length(p, attribute_tlv);
        *p++ = MBEDTLS_ASN1_CONSTRUCTED | MBEDTLS_ASN1_SEQUENCE;
        p = write_der_length(p, attribute_len);
        *p++ = MBEDTLS_ASN1_OID;
        p = write_der_length(p, fields[i].oid_len);
        memcpy(p, fields[i].oid, fields[i].oid_len);
        p += fields[i].oid_len;
        *p++ = static_cast<uint8_t>(fields[i].value_tag != 0 ? fields[i].value_tag : fields[i].default_tag);
        p = write_der_length(p, fields[i].value_len);
        if (fields[i].value_len > 0) {
            memcpy(p, fields[i].value, fields[i].value_len);
            p += fields[i].value_len;
        }
    }
    return p;
}

} // namespace

const char *ISOTLS::encode_iso20_certificate_authorities(const mbedtls_x509_crt *roots, uint8_t *out, size_t capacity, size_t *used_out)
{
    if (capacity < 2) {
        return "No room for the root DN list";
    }

    size_t used = 2;
    for (const mbedtls_x509_crt *root = roots;
         root != nullptr && root->raw.p != nullptr; root = root->next) {
        unsigned char serial[40];
        size_t serial_offset = 0;
        while (serial_offset + 1 < root->serial.len && root->serial.p[serial_offset] == 0) {
            ++serial_offset;
        }
        const size_t serial_len = root->serial.len - serial_offset;
        if (serial_len == 0 || serial_len > sizeof(serial) / 2) {
            return "Root serial is too large for V2G20-2403 DN";
        }
        static constexpr char hex[] = "0123456789ABCDEF";
        for (size_t i = 0; i < serial_len; ++i) {
            serial[2 * i] = hex[root->serial.p[serial_offset + i] >> 4];
            serial[2 * i + 1] = hex[root->serial.p[serial_offset + i] & 0x0F];
        }

        iso20_dn_field_t fields[] = {
            {MBEDTLS_OID_AT_COUNTRY, MBEDTLS_OID_SIZE(MBEDTLS_OID_AT_COUNTRY), MBEDTLS_ASN1_PRINTABLE_STRING},
            {MBEDTLS_OID_AT_ORGANIZATION, MBEDTLS_OID_SIZE(MBEDTLS_OID_AT_ORGANIZATION), MBEDTLS_ASN1_UTF8_STRING},
            {MBEDTLS_OID_AT_ORG_UNIT, MBEDTLS_OID_SIZE(MBEDTLS_OID_AT_ORG_UNIT), MBEDTLS_ASN1_UTF8_STRING},
            {MBEDTLS_OID_AT_CN, MBEDTLS_OID_SIZE(MBEDTLS_OID_AT_CN), MBEDTLS_ASN1_UTF8_STRING},
            {MBEDTLS_OID_AT_SERIAL_NUMBER, MBEDTLS_OID_SIZE(MBEDTLS_OID_AT_SERIAL_NUMBER), MBEDTLS_ASN1_PRINTABLE_STRING,
             serial, serial_len * 2, MBEDTLS_ASN1_PRINTABLE_STRING},
        };
        for (size_t i = 0; i < ARRAY_SIZE(fields) - 1; ++i) {
            const mbedtls_x509_name *source = find_name_field(&root->issuer, fields[i].oid, fields[i].oid_len);
            if (source != nullptr) {
                fields[i].value = source->val.p;
                fields[i].value_len = source->val.len;
                fields[i].value_tag = source->val.tag;
            }
        }

        uint8_t encoded[512];
        const size_t dn_len = iso20_dn_size(fields, ARRAY_SIZE(fields));
        if (dn_len > sizeof(encoded)) {
            return "V2G20-2403 root DN is too large";
        }
        write_iso20_dn(encoded, fields, ARRAY_SIZE(fields));

        bool duplicate = false;
        const uint8_t *existing = out + 2;
        const uint8_t *existing_end = out + used;
        while (existing < existing_end) {
            const size_t existing_len = (static_cast<size_t>(existing[0]) << 8) | existing[1];
            existing += 2;
            if (existing_len == dn_len && memcmp(existing, encoded, dn_len) == 0) {
                duplicate = true;
                break;
            }
            existing += existing_len;
        }
        if (duplicate) {
            continue;
        }
        if ((capacity < (2 + dn_len)) || (used > (capacity - 2 - dn_len)) || ((used - 2) > (UINT16_MAX - 2 - dn_len))) {
            return "All V2G/OEM root DNs do not fit in CertificateRequest [V2G20-2401]";
        }
        out[used++] = static_cast<uint8_t>(dn_len >> 8);
        out[used++] = static_cast<uint8_t>(dn_len);
        memcpy(out + used, encoded, dn_len);
        used += dn_len;
    }

    out[0] = static_cast<uint8_t>((used - 2) >> 8);
    out[1] = static_cast<uint8_t>(used - 2);
    *used_out = used;
    return nullptr;
}
