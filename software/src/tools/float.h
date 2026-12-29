/* esp32-firmware
 * Copyright (C) 2025 Matthias Bolte <matthias@tinkerforge.com>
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

#if defined(__GNUC__)
    #pragma GCC diagnostic push
    #pragma GCC diagnostic ignored "-Wfloat-equal"
#endif

inline bool is_exactly_equal(float a, float b) { return a == b; }
inline bool is_exactly_zero(float f) { return is_exactly_equal(f, 0.0f); }
float nan_safe_sum(float a, float b);
float nan_safe_avg(float a, float b);
float zero_safe_negation(float f);

inline bool is_exactly_equal(double a, double b) { return a == b; }
inline bool is_exactly_zero(double f) { return is_exactly_equal(f, 0.0); }
double nan_safe_sum(double a, double b);
double nan_safe_avg(double a, double b);
double zero_safe_negation(double f);

#if defined(__GNUC__)
    #pragma GCC diagnostic pop
#endif
