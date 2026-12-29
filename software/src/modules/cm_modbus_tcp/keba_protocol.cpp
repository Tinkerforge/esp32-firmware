/* esp32-firmware
 * Copyright (C) 2026 Jan Knieling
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

#include "keba_protocol.h"

#include <stdio.h>

namespace keba {

size_t format_firmware(Model model, uint32_t firmware, char *buf, size_t buf_len)
{
    int written;

    if (model == Model::P40) {
        written = snprintf(buf, buf_len, "%u.%u.%u",
                           static_cast<unsigned>(firmware / 10000),
                           static_cast<unsigned>((firmware / 100) % 100),
                           static_cast<unsigned>(firmware % 100));
    }
    else {
        written = snprintf(buf, buf_len, "%u.%u.%u",
                           static_cast<unsigned>((firmware >> 24) & 0xFF),
                           static_cast<unsigned>((firmware >> 16) & 0xFF),
                           static_cast<unsigned>((firmware >>  8) & 0xFF));
    }

    if (written < 0 || buf_len == 0) {
        return 0;
    }

    return static_cast<size_t>(written) >= buf_len ? buf_len - 1 : static_cast<size_t>(written);
}

static unsigned count_digits(uint32_t value)
{
    unsigned digits = 1;

    while (value >= 10) {
        value /= 10;
        ++digits;
    }

    return digits;
}

static unsigned digit_from_left(uint32_t value, unsigned index)
{
    unsigned digits = count_digits(value);

    for (unsigned i = index + 1; i < digits; ++i) {
        value /= 10;
    }

    return value % 10;
}

bool product_matches_model(Model model, uint32_t product)
{
    // P30: six digits starting with 3. P40: seven digits starting with 4.
    if (model == Model::P40) {
        return count_digits(product) == 7 && digit_from_left(product, 0) == 4;
    }

    return count_digits(product) == 6 && digit_from_left(product, 0) == 3;
}

bool product_has_energy_meter(Model model, uint32_t product)
{
    if (!product_matches_model(model, product)) {
        return true;
    }

    // P30: type | cable/socket | current | series | meter | RFID
    // P40: family | current | connector | phases | meter | RFID | button
    return digit_from_left(product, 4) != 0;
}

} // namespace keba
