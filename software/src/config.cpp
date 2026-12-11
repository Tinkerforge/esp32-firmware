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

#include "config/private.h"

#include <math.h>

#include "event_log_prefix.h"
#include "main_dependencies.h"
#include "config/visitors.h"
#include "tools/malloc.h"
#include "tools/printf.h"
#include "tools/string_builder.h"

#include "gcc_warnings.h"

static ConfigRoot nullconf = Config{Config::ConfVariant{}};
static ConfigRoot confirmconf;

// Locally expand esp_system_abort() macro that contains volatile assembly and never inline that in any function that uses the assertion.
[[gnu::noinline]]
[[gnu::noreturn]]
void config_main_thread_assertion_fail()
{
    esp_system_abort("Accessing the config is only allowed in the main thread!");
}

[[gnu::noinline]]
[[gnu::noreturn]]
void config_abort_on_type_error(const char *fn_name, const Config *config_is, const char *t_name_wanted, const String *content_new)
{
#ifdef DEBUG_FS_ENABLE
    char msg[256];
#else
    char msg[88];
#endif

    size_t len = snprintf_u(msg, ARRAY_SIZE(msg), "%s: Config has wrong type. This is a %s, not a %s.", fn_name, config_is->value.getVariantName(), t_name_wanted);

#ifdef DEBUG_FS_ENABLE
    len += snprintf_u(msg + len, ARRAY_SIZE(msg) - len, " Content is %s.", config_is->to_string().c_str());

    if (content_new) {
        len += snprintf_u(msg + len, ARRAY_SIZE(msg) - len, " New value is %s.", content_new->c_str());
    }
#else
    (void)len;
#endif

    esp_system_abort(msg);
}

bool Config::slotEmpty(const Slot *slot, size_t slotIdx)
{
    (void) slotIdx;
    return slot->value.tag == ConfVariant::Tag::UNINITIALIZED;
}

void Config::slotDebugHook(const Slot *slot, size_t slotIdx)
{
    (void) slot;
    (void) slotIdx;
}

Config::Slot *Config::allocSlotBuf(size_t elements)
{
    const size_t buf_size = sizeof(Config::Slot) * elements;
    auto result = malloc_prefer(buf_size, DRAM, PSRAM);
    memset(result, to_underlying(Config::ConfVariant::Tag::UNINITIALIZED), buf_size);
    return static_cast<Config::Slot *>(result);
}

bool Config::containsNull(const ConfUpdate *update)
{
    static constexpr std::size_t nullptr_idx = ConfUpdate::find_which<std::nullptr_t>::value;

    return update->which() == nullptr_idx;
}

bool Config::is_null() const
{
    return value.tag == ConfVariant::Tag::EMPTY;
}

Config Config::Str(const char *s, uint16_t minChars, uint16_t maxChars)
{
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    return Config{ConfString{s, minChars, maxChars}};
}

Config Config::Str(const String &s, uint16_t minChars, uint16_t maxChars)
{
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    return Config{ConfString{s, minChars, maxChars}};
}

Config Config::Str(String &&s, uint16_t minChars, uint16_t maxChars)
{
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    return Config{ConfString{std::move(s), minChars, maxChars}};
}

Config Config::Float(float d)
{
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    return Config{ConfFloat{d}};
}

Config Config::Int(int32_t i, int32_t min, int32_t max)
{
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    if (min == std::numeric_limits<int32_t>::min() && max == std::numeric_limits<int32_t>::max())
        return Config{ConfInt32{static_cast<int32_t>(i)}};
    if (min == std::numeric_limits<int16_t>::min() && max == std::numeric_limits<int16_t>::max())
        return Config{ConfInt16{static_cast<int16_t>(i)}};
    if (min == std::numeric_limits<int8_t>::min() && max == std::numeric_limits<int8_t>::max())
        return Config{ConfInt8{static_cast<int8_t>(i)}};

    return Config{ConfInt{i, min, max}};
}

Config Config::Uint(uint32_t u, uint32_t min, uint32_t max)
{
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    if (min == std::numeric_limits<uint32_t>::min() && max == std::numeric_limits<uint32_t>::max())
        return Config{ConfUint32{static_cast<uint32_t>(u)}};
    if (min == std::numeric_limits<uint16_t>::min() && max == std::numeric_limits<uint16_t>::max())
        return Config{ConfUint16{static_cast<uint16_t>(u)}};
    if (min == std::numeric_limits<uint8_t>::min() && max <= std::numeric_limits<uint8_t>::max())
        return Config{ConfUint8{static_cast<uint8_t>(u), static_cast<uint8_t>(max)}};

    return Config{ConfUint{u, min, max}};
}

Config Config::Bool(bool b)
{
    // Allow constructing bool configs:
    // Those are not stored in slots so no static initialization order problems can emerge here.

    return Config{ConfBool{b}};
}

Config Config::Array(std::initializer_list<Config> arr, const Config *prototype, uint16_t minElements, uint16_t maxElements, int variantType)
{
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    return Config{ConfArray{arr, prototype, minElements, maxElements}};
}

Config Config::Object(std::initializer_list<std::pair<const char *, Config>> obj)
{
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    if (boot_stage >= BootStage::LOOP)
        esp_system_abort("constructing configs in the loop phase is not allowed!");

    return Config{ConfObject{obj}};
}

Config Config::Union(Config value, uint8_t tag, const ConfUnionPrototypeInternal prototypes[], uint8_t prototypes_len)
{
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    return Config{ConfUnion{value, tag, prototypes_len, prototypes}};
}

Config Config::Int52(int64_t i)
{
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    return Config{ConfInt52{i}};
}

Config Config::Uint53(uint64_t u)
{
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    return Config{ConfUint53{u}};
}

Config Config::Tuple(std::initializer_list<Config> tup) {
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    return Config{ConfTuple{tup}};
}

Config Config::Tuple(size_t length, Config &&tup) {
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    return Config{ConfTuple{length, std::move(tup)}};
}

[[gnu::const]]
ConfigRoot *Config::Null()
{
    // Allow constructing null configs:
    // Those are not stored in slots so no static initialization order problems can emerge here.

    return &nullconf;
}

ConfigRoot *Config::Confirm()
{
    if (boot_stage < BootStage::PRE_SETUP)
        esp_system_abort("constructing configs before the pre_setup is not allowed!");

    if (confirmconf.is_null()) {
        confirmconf = ConfigRoot{Config::Object({
            {Config::confirm_key, Config::Bool(false)}
        })};
    }

    return &confirmconf;
}

Config Config::Uint8(uint8_t u, uint8_t max)
{
    return Config{ConfUint8{u, max}};
}

Config Config::Uint16(uint16_t u)
{
    return Config{ConfUint16{u}};
}

Config Config::Uint32(uint32_t u)
{
    return Config{ConfUint32{u}};
}

Config Config::Int8(int8_t i)
{
    return Config{ConfInt8{i}};
}

Config Config::Int16(int16_t i)
{
    return Config{ConfInt16{i}};
}

Config Config::Int32(int32_t i)
{
    return Config{ConfInt32{i}};
}

[[gnu::noreturn]]
[[gnu::noinline]]
static void abort_on_union_get_failure()
{
    esp_system_abort("Config is not a union!");
}

Config::Wrap Config::get()
{
    // Asserts checked in ::is.
    if (!this->is<Config::ConfUnion>()) {
        abort_on_union_get_failure();
    }
    Wrap wrap(value.val.un.getVal());

    return wrap;
}

const Config::ConstWrap Config::get() const
{
    // Asserts checked in ::is.
    if (!this->is<Config::ConfUnion>()) {
        abort_on_union_get_failure();
    }
    ConstWrap wrap(value.val.un.getVal());

    return wrap;
}

[[gnu::noinline]]
[[gnu::noreturn]]
static void abort_on_object_get_failure(const Config *conf, const char *key)
{
    esp_system_abortf<64>("%s is not a ConfObject! Tried to get '%s'.", conf->value.getVariantName(), key);
}

Config::Wrap Config::get(const char *s, size_t s_len)
{
    // Asserts checked in ::is.
    if (!this->is<Config::ConfObject>()) {
        abort_on_object_get_failure(this, s);
    }
    Wrap wrap(value.val.o.get(s, s_len));

    return wrap;
}

Config::Wrap Config::get_or_null(const char *s, size_t s_len)
{
    // Asserts checked in ::is.
    if (!this->is<Config::ConfObject>()) {
        return Wrap{nullptr};
    }
    Wrap wrap(value.val.o.get_or_null(s, s_len));

    return wrap;
}

const Config::ConstWrap Config::get(const char *s, size_t s_len) const
{
    // Asserts checked in ::is.
    if (!this->is<Config::ConfObject>()) {
        abort_on_object_get_failure(this, s);
    }
    ConstWrap wrap(value.val.o.get(s, s_len));

    return wrap;
}

Config::Wrap Config::get(const String &s)
{
    // Asserts checked in ::get.
    return get(s.c_str(), s.length());
}

const Config::ConstWrap Config::get(const String &s) const
{
    // Asserts checked in ::get.
    return get(s.c_str(), s.length());
}

[[gnu::noinline]]
[[gnu::noreturn]]
static void abort_on_array_get_failure(const Config *conf, size_t i)
{
    esp_system_abortf<48>("%s not a ConfArray! Tried to get %zu.", conf->value.getVariantName(), i);
}

[[gnu::noinline]]
[[gnu::noreturn]]
static void abort_on_union_out_of_range(size_t i)
{
    esp_system_abortf<48>("Tried to get %zu of ConfUnion: Out of range.", i);
}

Config::Wrap Config::get(size_t i)
{
    // Asserts checked in ::is.
    if (this->is<Config::ConfArray>()) {
        return Wrap{value.val.a.get(i)};
    }
    if (this->is<Config::ConfUnion>()) {
        if (i == 0)
            return Wrap{value.val.un.getTag()};
        if (i == 1)
            return Wrap{value.val.un.getVal()};
        abort_on_union_out_of_range(i);
    }
    if (this->is<Config::ConfTuple>()) {
        return Wrap{value.val.t.get(i)};
    }

    abort_on_array_get_failure(this, i);
}

Config::Wrap Config::get_or_null(size_t i)
{
    // Asserts checked in ::is.
    if (this->is<Config::ConfArray>()) {
        return Wrap{value.val.a.get_or_null(i)};
    }
    if (this->is<Config::ConfUnion>()) {
        if (i == 0)
            return Wrap{value.val.un.getTag()};
        if (i == 1)
            return Wrap{value.val.un.getVal()};
        return Wrap{nullptr};
    }
    if (this->is<Config::ConfTuple>()) {
        return Wrap{value.val.t.get_or_null(i)};
    }

    return Wrap{nullptr};
}

const Config::ConstWrap Config::get(size_t i) const
{
    // Asserts checked in ::is.
    if (this->is<Config::ConfArray>()) {
        return ConstWrap{value.val.a.get(i)};
    }
    if (this->is<Config::ConfUnion>()) {
        if (i == 0)
            return ConstWrap{value.val.un.getTag()};
        if (i == 1)
            return ConstWrap{value.val.un.getVal()};
        abort_on_union_out_of_range(i);
    }
    if (this->is<Config::ConfTuple>()) {
        return ConstWrap{value.val.t.get(i)};
    }

    abort_on_array_get_failure(this, i);
}

[[gnu::noinline]]
[[gnu::noreturn]]
static void abort_on_array_add_max_failure(size_t max_elements)
{
    esp_system_abortf<96>("Tried to add to an ConfArray that already has the max allowed number of elements (%zu).", max_elements);
}

Config::Wrap Config::add()
{
    // Asserts checked in ::is.
    if (!this->is<Config::ConfArray>()) {
        esp_system_abort("Tried to add to a node that is not an array!");
    }

    std::vector<Config> &children = this->asArray();

    const auto &arr = value.val.a;
    const auto *slot = arr.getSlot();

    const auto max_elements = slot->maxElements;
    if (children.size() >= max_elements) {
        abort_on_array_add_max_failure(max_elements);
    }

    auto copy = *slot->prototype;

    // Copying the prototype might invalidate the children reference
    // when ConfArray slots are moved, so asArray() must be called again.
    children = this->asArray();

    children.push_back(std::move(copy));
    this->set_updated(API_BACKEND_FLAG_ALL);
    return Wrap(&children.back());
}

bool Config::removeLast()
{
    // Asserts checked in ::is.
    if (!this->is<Config::ConfArray>()) {
        esp_system_abort("Tried to remove the last element from a node that is not an array!");
    }

    std::vector<Config> &children = this->asArray();
    if (children.size() == 0)
        return false;

    children.pop_back();
    this->set_updated(API_BACKEND_FLAG_ALL);
    return true;
}

bool Config::removeAll()
{
    // Asserts checked in ::is.
    if (!this->is<Config::ConfArray>()) {
        esp_system_abort("Tried to remove all from a node that is not an array!");
    }

    std::vector<Config> &children = this->asArray();

    children.clear();
    this->set_updated(API_BACKEND_FLAG_ALL);
    return true;
}

bool Config::remove(size_t i)
{
    // Asserts checked in ::is.
    if (!this->is<Config::ConfArray>()) {
        esp_system_abort("Tried to remove from a node that is not an array!");
    }
    std::vector<Config> &children = this->asArray();

    if (children.size() <= i)
        return false;

    children.erase(children.begin() + static_cast<int>(i));
    this->set_updated(API_BACKEND_FLAG_ALL);
    return true;
}

bool Config::setCount(size_t new_size)
{
    // Asserts checked in ::is.
    if (!this->is<Config::ConfArray>()) {
        esp_system_abort("Tried to set the count of a node that is not an array!");
    }
    std::vector<Config> &children = this->asArray();

    const size_t old_size = children.size();

    if (new_size == old_size)
        return true; // Return early because nothing will be modified.

    if (new_size < old_size) {
        children.erase(children.begin() + static_cast<int>(new_size), children.end());
    } else {
        const auto &arr = value.val.a;
        const auto *slot = arr.getSlot();

        const auto max_elements = slot->maxElements;
        if (new_size > max_elements) {
            abort_on_array_add_max_failure(max_elements);
        }

        children.reserve(new_size);

        for (size_t i = old_size; i < new_size; i++) {
            Config copy = *slot->prototype;

            // Copying the prototype might invalidate the children reference
            // when ConfArray slots are moved, so asArray() must be called again.
            children = this->asArray();

            children.push_back(std::move(copy));
        }
    }

    this->set_updated(API_BACKEND_FLAG_ALL);
    return true;
}

bool Config::reserve(size_t new_size)
{
    // Asserts checked in ::is.
    if (!this->is<Config::ConfArray>()) {
        esp_system_abort("Tried to reserve on a node that is not an array!");
    }
    std::vector<Config> &children = this->asArray();

    const size_t old_size = children.size();

    if (new_size <= old_size)
        return true; // Nothing to do.

    const auto &arr = value.val.a;
    const auto *slot = arr.getSlot();

    const auto max_elements = slot->maxElements;
    if (new_size > max_elements) {
        abort_on_array_add_max_failure(max_elements);
    }

    children.reserve(new_size);

    return true;
}

size_t Config::count() const
{
    // Asserts checked in ::is.
    if (this->is<Config::ConfArray>()) {
        return this->asArray().size();
    }
    if (this->is<Config::ConfTuple>()) {
        return this->value.val.t.getSize();
    }

    esp_system_abort("Tried to get count of a node that is not an array or tuple!");
}

Config *Config::begin()
{
    // Asserts checked in ::is.
    if (this->is<Config::ConfArray>()) {
        return &*this->asArray().begin();
    }
    if (this->is<Config::ConfTuple>()) {
        return this->value.val.t.getSlot()->values.get();
    }

    esp_system_abort("Tried to get begin iterator of a node that is not an array or tuple!");
}

Config *Config::end()
{
    // Asserts checked in ::is.
    if (this->is<Config::ConfArray>()) {
        return &*this->asArray().end();
    }
    if (this->is<Config::ConfTuple>()) {
        const auto *slot = this->value.val.t.getSlot();
        return slot->values.get() + slot->length;
    }

    esp_system_abort("Tried to get end iterator of a node that is not an array or tuple!");
}

const Config *Config::begin() const
{
    // Asserts checked in ::is.
    if (this->is<Config::ConfArray>()) {
        return &*this->asArray().cbegin();
    }
    if (this->is<Config::ConfTuple>()) {
        return this->value.val.t.getSlot()->values.get();
    }

    esp_system_abort("Tried to get begin iterator of a node that is not an array or tuple!");
}

const Config *Config::end() const
{
    // Asserts checked in ::is.
    if (this->is<Config::ConfArray>()) {
        return &*this->asArray().cend();
    }
    if (this->is<Config::ConfTuple>()) {
        const auto *slot = this->value.val.t.getSlot();
        return slot->values.get() + slot->length;
    }

    esp_system_abort("Tried to get end iterator of a node that is not an array or tuple!");
}

const CoolString &Config::asString() const
{
    // Asserts checked in ::get.
    return *this->get<ConfString>()->getVal();
}

const char *Config::asEphemeralCStr() const
{
    // Asserts checked in ::get.
    return this->get<ConfString>()->getVal()->c_str();
}

const char *Config::asUnsafeCStr() const
{
    // Asserts checked in ::get.
    return this->get<ConfString>()->getVal()->c_str();
}

float Config::asFloat() const
{
    // Asserts checked in ::get.
    return this->get<ConfFloat>()->getVal();
}

uint32_t Config::asUint() const
{
    // Asserts checked in ::get.
    if (this->is<ConfUint32>())
        return *this->get<ConfUint32>()->getVal();
    if (this->is<ConfUint16>())
        return *this->get<ConfUint16>()->getVal();
    if (this->is<ConfUint8>())
        return *this->get<ConfUint8>()->getVal();

    return *this->get<ConfUint>()->getVal();
}

int32_t Config::asInt() const
{
    // Asserts checked in ::get.
    if (this->is<ConfInt32>())
        return *this->get<ConfInt32>()->getVal();
    if (this->is<ConfInt16>())
        return *this->get<ConfInt16>()->getVal();
    if (this->is<ConfInt8>())
        return *this->get<ConfInt8>()->getVal();

    return *this->get<ConfInt>()->getVal();
}

uint8_t Config::asUint8() const
{
    // Asserts checked in ::get.
    return *this->get<ConfUint8>()->getVal();
}

int8_t Config::asInt8() const
{
    // Asserts checked in ::get.
    return *this->get<ConfInt8>()->getVal();
}

uint16_t Config::asUint16() const
{
    // Asserts checked in ::get.
    return *this->get<ConfUint16>()->getVal();
}

int16_t Config::asInt16() const
{
    // Asserts checked in ::get.
    return *this->get<ConfInt16>()->getVal();
}

uint32_t Config::asUint32() const
{
    // Asserts checked in ::get.
    return *this->get<ConfUint32>()->getVal();
}

int32_t Config::asInt32() const
{
    // Asserts checked in ::get.
    return *this->get<ConfInt32>()->getVal();
}

bool Config::asBool() const
{
    // Asserts checked in ::get.
    return *this->get<ConfBool>()->getVal();
}

std::vector<Config> &Config::asArray()
{
    // Asserts checked in ::get.
    return *this->get<ConfArray>()->getVal();
}

const std::vector<Config> &Config::asArray() const
{
    // Asserts checked in ::get.
    return *this->get<ConfArray>()->getVal();
}

uint64_t Config::asUint53() const
{
    // Asserts checked in ::get.
    return *this->get<ConfUint53>()->getVal();
}

int64_t Config::asInt52() const
{
    // Asserts checked in ::get.
    return *this->get<ConfInt52>()->getVal();
}


bool Config::clearString()
{
    // Asserts checked in ::is.
    if (!this->is<ConfString>()) {
        esp_system_abort("Config is not a string!");
    }
    CoolString *val = this->get<ConfString>()->getVal();
    val->clear();
    val->shrinkToFit();
    return true;
}

// Specialize update_value and fillArray:
// ConfFloat::getVal does not return a pointer to the value
// because it is stored as uint32_t in the IRAM.
template<>
inline bool Config::update_value<float, Config::ConfFloat>(float val, const char *value_type) {
    // Asserts checked in ::is.
    if (!this->is<ConfFloat>()) {
        String value_string(val);
        config_abort_on_type_error("update_value", this, value_type, &value_string);
    }
    ConfFloat *conf = get<ConfFloat>();

    // Value unchanged?
    if (is_exactly_equal(conf->getVal(), val)) {
        return false;
    }

    conf->setVal(val);
    this->value.updated = API_BACKEND_FLAG_ALL;
    return true;
}

template<>
inline size_t Config::fillArray<float, Config::ConfFloat>(float *arr, size_t elements) {
    // Asserts checked in ::is.
    if (this->is<ConfArray>()) {
        const ConfArray &confArr = this->value.val.a;
        const size_t toWrite = std::min(confArr.getVal()->size(), elements);

        for (size_t i = 0; i < toWrite; ++i) {
            const Config *entry = confArr.get(i);
            if (!entry->is<Config::ConfFloat>()) {
                esp_system_abort("Config entry has wrong type.");
            }
            arr[i] = entry->get<Config::ConfFloat>()->getVal();
        }

        return toWrite;
    }

    if (this->is<ConfTuple>()) {
        const ConfTuple &confTuple = this->value.val.t;
        const size_t toWrite = std::min(confTuple.getSize(), elements);

        for (size_t i = 0; i < toWrite; ++i) {
            const Config *entry = confTuple.get(i);
            if (!entry->is<Config::ConfFloat>()) {
                esp_system_abort("Config entry has wrong type.");
            }
            arr[i] = entry->get<Config::ConfFloat>()->getVal();
        }

        return toWrite;
    }

    esp_system_abort("Can't fill array, Config is not an array or tuple");
}

bool Config::updateString(const String &val)
{
    // Asserts checked in ::update_value.
    if (!val) {
        esp_system_abort("Can't update string, val is invalid string!");
    }
    return update_value<String, ConfString>(val, "String");
}

bool Config::updateInt(int32_t val)
{
    // Asserts checked in ::update_value.
    if (this->is<ConfInt32>())
        return update_value<int32_t, ConfInt32>(static_cast<int32_t>(val), "int32_t");
    if (this->is<ConfInt16>())
        return update_value<int16_t, ConfInt16>(static_cast<int16_t>(val), "int16_t");
    if (this->is<ConfInt8>())
        return update_value<int8_t, ConfInt8>(static_cast<int8_t>(val), "int8_t");

    return update_value<int32_t, ConfInt>(val, "int32_t");
}

bool Config::updateUint(uint32_t val)
{
    // Asserts checked in ::update_value.
    if (this->is<ConfUint32>())
        return update_value<uint32_t, ConfUint32>(static_cast<uint32_t>(val), "uint32_t");
    if (this->is<ConfUint16>())
        return update_value<uint16_t, ConfUint16>(static_cast<uint16_t>(val), "uint16_t");
    if (this->is<ConfUint8>())
        return update_value<uint8_t, ConfUint8>(static_cast<uint8_t>(val), "uint8_t");

    return update_value<uint32_t, ConfUint>(val, "uint32_t");
}

bool Config::updateFloat(float val)
{
    // Asserts checked in ::update_value.
    return update_value<float, ConfFloat>(val, "float");
}

bool Config::updateBool(bool val)
{
    // Asserts checked in ::update_value.
    return update_value<bool, ConfBool>(val, "bool");
}

bool Config::updateInt52(int64_t val)
{
    // Asserts checked in ::update_value.
    return update_value<int64_t, ConfInt52>(val, "int64_t");
}

bool Config::updateUint53(uint64_t val)
{
    // Asserts checked in ::update_value.
    return update_value<uint64_t, ConfUint53>(val, "uint64_t");
}

void Config::replace(std::initializer_list<Config> tup) {
    if (!this->is<ConfTuple>())
        esp_system_abort("Can't replace tuple: Config is not a tuple");

    this->value = ConfTuple{tup};
}

void Config::replace(size_t length, Config &&cfg) {
    if (!this->is<ConfTuple>())
        esp_system_abort("Can't replace tuple: Config is not a tuple");

    this->value = ConfTuple{length, std::move(cfg)};
}


size_t Config::fillFloatArray(float *arr, size_t elements)
{
    // Asserts checked in ::fillArray.
    return fillArray<float, Config::ConfFloat>(arr, elements);
}

size_t Config::fillUint8Array(uint8_t *arr, size_t elements)
{
    // Asserts checked in ::fillArray.
    return fillArray<uint8_t, Config::ConfUint8>(arr, elements);
}

size_t Config::fillInt8Array(int8_t *arr, size_t elements)
{
    // Asserts checked in ::fillArray.
    return fillArray<int8_t, Config::ConfInt8>(arr, elements);
}

size_t Config::fillUint16Array(uint16_t *arr, size_t elements)
{
    // Asserts checked in ::fillArray.
    return fillArray<uint16_t, Config::ConfUint16>(arr, elements);
}

size_t Config::fillInt16Array(int16_t *arr, size_t elements)
{
    // Asserts checked in ::fillArray.
    return fillArray<int16_t, Config::ConfInt16>(arr, elements);
}

size_t Config::fillUint32Array(uint32_t *arr, size_t elements)
{
    // Asserts checked in ::fillArray.
    return fillArray<uint32_t, Config::ConfUint32>(arr, elements);
}

size_t Config::fillInt32Array(int32_t *arr, size_t elements)
{
    // Asserts checked in ::fillArray.
    return fillArray<int32_t, Config::ConfInt32>(arr, elements);
}

size_t Config::json_size(bool zero_copy) const
{
    // Asserts checked in ::apply_visitor.
    return Config::apply_visitor(json_length_visitor{zero_copy}, this->value);
}

size_t Config::max_string_length(const char *const *keys_to_censor, size_t keys_to_censor_len) const
{
    // Asserts checked in ::apply_visitor.
    return Config::apply_visitor(max_string_length_visitor{keys_to_censor, keys_to_censor_len}, this->value);
}

size_t Config::string_length(const char *const *keys_to_censor, size_t keys_to_censor_len) const
{
    // Asserts checked in ::apply_visitor.
    return Config::apply_visitor(string_length_visitor{keys_to_censor, keys_to_censor_len}, this->value);
}

Config::to_json_result Config::to_json(const char *const *keys_to_censor, size_t keys_to_censor_len) const
{
    // Asserts checked in ::json_size.
    const auto capacity_needed = json_size(true);

    to_json_result result = {
        .doc                    = DynamicJsonDocument{capacity_needed},
        .failed_allocation_size = 0,
    };

    // Check for allocation failure
    if (result.doc.capacity() < capacity_needed) {
        result.failed_allocation_size = capacity_needed;
        return result;
    }

    JsonVariant var;
    if (is<Config::ConfObject>()) {
        var = result.doc.to<JsonObject>();
    } else if (is<Config::ConfArray>() || is<Config::ConfUnion>() || is<Config::ConfTuple>()) {
        var = result.doc.to<JsonArray>();
    } else {
        var = result.doc.as<JsonVariant>();
    }
    Config::apply_visitor(::to_json{var, keys_to_censor, keys_to_censor_len}, this->value);
    return result;
}

void Config::save_to_file(File &file, const char *const *keys_to_censor, size_t keys_to_censor_len) const
{
    // Asserts checked in ::to_json.
    to_json_result result = this->to_json(keys_to_censor, keys_to_censor_len);

    if (result.failed_allocation_size > 0) {
        logger.printfln("JSON doc allocation failure while writing file %s; needed %u.", file.name(), result.failed_allocation_size);
        return; // Don't wipe existing file.
    }

    if (result.doc.overflowed()) {
        logger.printfln("JSON doc overflow while writing file %s! Doc capacity is %u. Truncated doc follows.", file.name(), result.doc.capacity());

        String str;
        serializeJson(result.doc, str);
        char *wbuffer = str.begin();
        size_t len = str.length();

        // Overwrite zero-termination with newline. This is safe because print_plain doen't require termination and the container String is discarded afterwards.
        wbuffer[len] = '\n';
        logger.print_plain(wbuffer, len + 1);
    }
    serializeJson(result.doc, file);
}

void Config::write_to_stream(Print &output)
{
    write_to_stream_except(output, nullptr, 0);
}

void Config::write_to_stream_except(Print &output, const char *const *keys_to_censor, size_t keys_to_censor_len)
{
    // Asserts checked in ::to_json.
    to_json_result result = this->to_json(keys_to_censor, keys_to_censor_len);

    if (result.failed_allocation_size > 0) {
        logger.printfln("JSON doc allocation failure while writing to stream; needed %u.", result.failed_allocation_size);
        return; // Nothing to output.
    }

    if (result.doc.overflowed()) {
        logger.printfln("JSON doc overflow while writing to stream! Doc capacity is %u. Truncated doc follows.", result.doc.capacity());

        String str;
        serializeJson(result.doc, str);
        char *wbuffer = str.begin();
        size_t len = str.length();

        // Overwrite zero-termination with newline. This is safe because print_plain doen't require termination and the container String is discarded afterwards.
        wbuffer[len] = '\n';
        logger.print_plain(wbuffer, len + 1);
    }
    serializeJson(result.doc, output);
}

String Config::to_string() const
{
    return this->to_string_except(nullptr, 0);
}

String Config::to_string_except(const char *const *keys_to_censor, size_t keys_to_censor_len) const
{
    // Asserts checked in ::to_json.
    to_json_result result = this->to_json(keys_to_censor, keys_to_censor_len);

    String str;

    if (result.failed_allocation_size > 0) {
        logger.printfln("JSON doc allocation failure while converting to string; needed %u.", result.failed_allocation_size);
        return str; // Nothing to convert.
    }

    serializeJson(result.doc, str);

    // Check for overflow after serializing: Allows to print truncated doc.
    if (result.doc.overflowed()) {
        logger.printfln("JSON doc overflow while converting to string! Doc capacity is %u. Truncated doc follows.", result.doc.capacity());

        char *wbuffer = str.begin();
        const size_t len = str.length();

        // Temporarily overwrite zero-termination with newline, to avoid copying the whole string to add the newline. This is safe because print_plain doesn't require termination.
        wbuffer[len] = '\n';
        logger.print_plain(wbuffer, len + 1);
        wbuffer[len] = 0;
    }
    return str;
}

void Config::to_string_except(const char *const *keys_to_censor, size_t keys_to_censor_len, StringWriter *sw) const
{
    // Asserts checked in ::to_json.
    to_json_result result = this->to_json(keys_to_censor, keys_to_censor_len);

    if (result.failed_allocation_size > 0) {
        logger.printfln("JSON doc allocation failure while converting into StringWriter; needed %u.", result.failed_allocation_size);
        return; // Nothing to convert.
    }

    char *ptr = sw->getRemainingPtr();

    // serializeJson only adds the null terminator if there is enough room in the buffer.
    // To detect truncation, allow writing one byte more than what is still remaining.
    // StringWriter always keeps one byte extra to be able to null-terminate, so writing one byte extra is safe.
    auto remaining_before = sw->getRemainingLength();
    size_t written = serializeJson(result.doc, ptr, sw->getRemainingLength() + 1);

    // If serializeJson has written the extra byte from above, the output is truncated.
    bool truncated = written == remaining_before + 1;

    sw->setLength(sw->getLength() + written);

    if (result.doc.overflowed()) {
        logger.printfln("JSON doc overflow while converting into StringWriter! Doc capacity is %u. Truncated doc follows.", result.doc.capacity());
        logger.print_plain(ptr, written);
        logger.print_plain("\n", 1);
    }

    if (truncated) {
        logger.printfln("StringBuilder overflow while converting JSON to string! Capacity %zu, remaining before serialize %zu. Truncated string follows.", sw->getCapacity(), remaining_before);
        logger.print_plain(ptr, written);
        logger.print_plain("\n", 1);
    }
}

uint8_t Config::was_updated(uint8_t api_backend_flag) const
{
    ASSERT_MAIN_THREAD();

    uint8_t result = value.updated & api_backend_flag;

    // Short-circuit: Recurse only if the the maximum possible amount of bits is not already set.
    if (result != api_backend_flag) {
        result |= Config::apply_visitor(is_updated{api_backend_flag}, value);
    }

    return result;
}

void Config::clear_updated(uint8_t api_backend_flag)
{
    ASSERT_MAIN_THREAD();
    value.updated &= ~api_backend_flag;
    Config::apply_visitor(set_updated_false{api_backend_flag}, value);
}

void Config::set_updated(uint8_t api_backend_flag)
{
    ASSERT_MAIN_THREAD();
    value.updated |= api_backend_flag;
}

Config *Config::walk(const Config::Key *path, size_t path_len) {
    Config *ptr = this;

    for (size_t i = 0; i < path_len; ++i) {
        const auto *key = &path[i];

        const char *const *obj_variant = strict_variant::get<const char *>(key);
        const size_t *arr_variant = strict_variant::get<size_t>(key);
        if (obj_variant != nullptr)
            ptr = static_cast<Config *>(ptr->get_or_null(*obj_variant));
        else if (arr_variant != nullptr)
            ptr = static_cast<Config *>(ptr->get_or_null(*arr_variant));
        // This triggers potential null pointer dereference [-Werror=null-dereference] static_cast<Config *>(ptr->get_or_null(*arr_variant));
        /*else
            __builtin_unreachable();*/

        if (ptr == nullptr) {
            return nullptr;
        }
    }

    return ptr;
}

void slotDebugHookDone() {

}
