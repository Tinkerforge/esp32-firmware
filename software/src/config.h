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

#pragma once

#include <vector>
#include <ArduinoJson.h>
#include <FS.h>

#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wnonnull"
#define STRICT_VARIANT_ASSUME_MOVE_NOTHROW true
#include <strict_variant/variant.hpp>
#include <strict_variant/mpl/find_with.hpp>
#pragma GCC diagnostic pop

#include "cool_string.h"
#include "tools.h"
#include "modules/api/generated/api_backends.h"

struct Config;

[[gnu::noreturn]] void config_main_thread_assertion_fail();
[[gnu::noreturn]] void config_abort_on_type_error(const char *fn_name, const Config *config_is, const char *t_name_wanted, const String *content_new = nullptr);

#ifdef DEBUG_FS_ENABLE
#define ASSERT_MAIN_THREAD() do { \
        if (!running_in_main_task()) { \
            config_main_thread_assertion_fail(); \
        } \
    } while (0)
#else
#define ASSERT_MAIN_THREAD() do {} while (0)
#endif

class StringWriter;

void config_post_setup();

struct ConfigRoot;
struct ConfStringSlot;
struct ConfFloatSlot;
struct ConfIntSlot;
struct ConfUintSlot;
struct ConfInt32Slot;
struct ConfUint32Slot;
struct ConfArraySlot;
struct ConfObjectSlot;
struct ConfUnionSlot;
struct ConfInt52Slot;
struct ConfUint53Slot;
struct ConfTupleSlot;

struct ConfUnionPrototypeInternal;

template<typename T>
struct ConfUnionPrototype;

enum class ConfigSource {
    File, // The new config was read from the ESP's flash
    API, // The new config was passed via the API
    Code // The new config was created from a ConfUpdate
};

void slotDebugHookDone();

struct Config {
    // This is the assumed maximum nesting of configs. Increase if longer paths etc. are required.
    static constexpr size_t MAX_NESTING = 8;

    using Slot = Config;

    static bool slotEmpty(const Slot *slot, size_t slotIdx);
    static void slotDebugHook(const Slot *slot, size_t slotIdx);
    static constexpr const char *variantName = "Config";
    [[gnu::malloc]] static Slot *allocSlotBuf(size_t elements);

    struct ConfString {
        friend struct api_info;
        using Slot = ConfStringSlot;

    private:
        uint16_t idx;
        Slot *getSlot();

    public:
        static bool slotEmpty(const Slot *slot, size_t slotIdx);
        static void slotDebugHook(const Slot *slot, size_t slotIdx);
        static constexpr const char *variantName = "ConfString";
        [[gnu::malloc]] static Slot *allocSlotBuf(size_t elements);

        CoolString *getVal();
        const CoolString *getVal() const;
        const Slot *getSlot() const;

        ConfString(const char *val, uint16_t min, uint16_t max);
        ConfString(const String &val, uint16_t min, uint16_t max);
        ConfString(String &&val, uint16_t min, uint16_t max);
        ConfString(const ConfString &cpy);
        ~ConfString();

        ConfString &operator=(const ConfString &cpy) = delete;

        ConfString(ConfString &&cpy);
        ConfString &operator=(ConfString &&cpy) = delete;
    };

    struct ConfFloat {
        friend struct api_info;
        using Slot = ConfFloatSlot;

    private:
        uint16_t idx;
        Slot *getSlot();
        const Slot *getSlot() const;

    public:
        static bool slotEmpty(const Slot *slot, size_t slotIdx);
        static void slotDebugHook(const Slot *slot, size_t slotIdx);
        static constexpr const char *variantName = "ConfFloat";
        static Slot *allocSlotBuf(size_t elements);

        float getVal() const;
        void setVal(float f);

        ConfFloat(float val);
        ConfFloat(const ConfFloat &cpy);
        ~ConfFloat();

        ConfFloat &operator=(const ConfFloat &cpy) = delete;

        ConfFloat(ConfFloat &&cpy);
        ConfFloat &operator=(ConfFloat &&cpy) = delete;
    };

    struct ConfInt {
        friend struct api_info;
        using Slot = ConfIntSlot;

    private:
        uint16_t idx;
        Slot *getSlot();

    public:
        static bool slotEmpty(const Slot *slot, size_t slotIdx);
        static void slotDebugHook(const Slot *slot, size_t slotIdx);
        static constexpr const char *variantName = "ConfInt";
        static Slot *allocSlotBuf(size_t elements);

        int32_t *getVal();
        const int32_t *getVal() const;
        const Slot *getSlot() const;

        ConfInt(int32_t val, int32_t min, int32_t max);
        ConfInt(const ConfInt &cpy);
        ~ConfInt();

        ConfInt &operator=(const ConfInt &cpy) = delete;

        ConfInt(ConfInt &&cpy);
        ConfInt &operator=(ConfInt &&cpy) = delete;
    };

    struct ConfUint {
        friend struct api_info;
        using Slot = ConfUintSlot;

    private:
        uint16_t idx;
        Slot *getSlot();

    public:
        static bool slotEmpty(const Slot *slot, size_t slotIdx);
        static void slotDebugHook(const Slot *slot, size_t slotIdx);
        static constexpr const char *variantName = "ConfUint";
        static Slot *allocSlotBuf(size_t elements);

        uint32_t *getVal();
        const uint32_t *getVal() const;
        const Slot *getSlot() const;

        ConfUint(uint32_t val, uint32_t min, uint32_t max);
        ConfUint(const ConfUint &cpy);
        ~ConfUint();

        ConfUint &operator=(const ConfUint &cpy) = delete;

        ConfUint(ConfUint &&cpy);
        ConfUint &operator=(ConfUint &&cpy) = delete;
    };

    struct ConfInt32 {
        friend struct api_info;
        using Slot = ConfInt32Slot;

    private:
        uint16_t idx;
        Slot *getSlot();

    public:
        static bool slotEmpty(const Slot *slot, size_t slotIdx);
        static void slotDebugHook(const Slot *slot, size_t slotIdx);
        static constexpr const char *variantName = "ConfInt32";
        static Slot *allocSlotBuf(size_t elements);

        int32_t *getVal();
        const int32_t *getVal() const;
        const Slot *getSlot() const;

        ConfInt32(int32_t val);
        ConfInt32(const ConfInt32 &cpy);
        ~ConfInt32();

        ConfInt32 &operator=(const ConfInt32 &cpy) = delete;

        ConfInt32(ConfInt32 &&cpy);
        ConfInt32 &operator=(ConfInt32 &&cpy) = delete;
    };

    struct ConfUint32 {
        friend struct api_info;
        using Slot = ConfUint32Slot;

    private:
        uint16_t idx;
        Slot *getSlot();

    public:
        static bool slotEmpty(const Slot *slot, size_t slotIdx);
        static void slotDebugHook(const Slot *slot, size_t slotIdx);
        static constexpr const char *variantName = "ConfUint32";
        static Slot *allocSlotBuf(size_t elements);

        uint32_t *getVal();
        const uint32_t *getVal() const;
        const Slot *getSlot() const;

        ConfUint32(uint32_t val);
        ConfUint32(const ConfUint32 &cpy);
        ~ConfUint32();

        ConfUint32 &operator=(const ConfUint32 &cpy) = delete;

        ConfUint32(ConfUint32 &&cpy);
        ConfUint32 &operator=(ConfUint32 &&cpy) = delete;
    };

    struct ConfInt52 {
        friend struct api_info;
        using Slot = ConfInt52Slot;

    private:
        uint16_t idx;
        Slot *getSlot();

    public:
        static bool slotEmpty(const Slot *slot, size_t slotIdx);
        static void slotDebugHook(const Slot *slot, size_t slotIdx);
        static constexpr const char *variantName = "ConfInt52";
        static Slot *allocSlotBuf(size_t elements);

        int64_t *getVal();
        const int64_t *getVal() const;
        const Slot *getSlot() const;

        ConfInt52(int64_t val);
        ConfInt52(const ConfInt52 &cpy);
        ~ConfInt52();

        ConfInt52 &operator=(const ConfInt52 &cpy) = delete;

        ConfInt52(ConfInt52 &&cpy);
        ConfInt52 &operator=(ConfInt52 &&cpy) = delete;
    };

    struct ConfUint53 {
        friend struct api_info;
        using Slot = ConfUint53Slot;

    private:
        uint16_t idx;
        Slot *getSlot();

    public:
        static bool slotEmpty(const Slot *slot, size_t slotIdx);
        static void slotDebugHook(const Slot *slot, size_t slotIdx);
        static constexpr const char *variantName = "ConfUint53";
        static Slot *allocSlotBuf(size_t elements);

        uint64_t *getVal();
        const uint64_t *getVal() const;
        const Slot *getSlot() const;

        ConfUint53(uint64_t val);
        ConfUint53(const ConfUint53 &cpy);
        ~ConfUint53();

        ConfUint53 &operator=(const ConfUint53 &cpy) = delete;

        ConfUint53(ConfUint53 &&cpy);
        ConfUint53 &operator=(ConfUint53 &&cpy) = delete;
    };
    struct ConfUint16 {
        uint16_t value;
        uint16_t *getVal();
        const uint16_t *getVal() const;

        static constexpr const char *variantName = "ConfUint16";
    };
    struct ConfInt16 {
        int16_t value;
        int16_t *getVal();
        const int16_t *getVal() const;

        static constexpr const char *variantName = "ConfInt16";
    };
    struct ConfUint8 {
        uint8_t value;
        uint8_t max;
        uint8_t *getVal();
        const uint8_t *getVal() const;

        static constexpr const char *variantName = "ConfUint8";
    };
    struct ConfInt8 {
        int8_t value;
        int8_t *getVal();
        const int8_t *getVal() const;

        static constexpr const char *variantName = "ConfInt8";
    };

    struct ConfBool {
        bool value;
        bool *getVal();
        const bool *getVal() const;

        static constexpr const char *variantName = "ConfBool";
    };

    struct ConfArray {
        friend struct api_info;
        using Slot = ConfArraySlot;

    private:
        uint16_t idx;
        Slot *getSlot();

    public:
        static bool slotEmpty(const Slot *slot, size_t slotIdx);
        static void slotDebugHook(const Slot *slot, size_t slotIdx);
        static constexpr const char *variantName = "ConfArray";
        [[gnu::malloc]] static Slot *allocSlotBuf(size_t elements);

        Config *get(size_t i);
        Config *get_or_null(size_t i);
        const Config *get(size_t i) const;
        std::vector<Config> *getVal();
        const std::vector<Config> *getVal() const;
        const Slot *getSlot() const;
        int8_t getVariantType() const;

        ConfArray(std::initializer_list<Config> val, const Config *prototype, uint16_t minElements, uint16_t maxElements);
        ConfArray(const ConfArray &cpy);
        ~ConfArray();

        ConfArray &operator=(const ConfArray &cpy) = delete;

        ConfArray(ConfArray &&cpy);
        ConfArray &operator=(ConfArray &&cpy) = delete;
    };

    struct ConfObject {
        friend struct api_info;
        using Slot = ConfObjectSlot;

    private:
        uint16_t idx;

    public:
        static bool slotEmpty(const Slot *slot, size_t slotIdx);
        static void slotDebugHook(const Slot *slot, size_t slotIdx);
        static constexpr const char *variantName = "ConfObject";
        static Slot *allocSlotBuf(size_t elements);

        Config *get(const char *s, size_t s_len);
        Config *get_or_null(const char *s, size_t s_len);
        const Config *get(const char *s, size_t s_len) const;
        const Slot *getSlot() const;
        Slot *getSlot();

        ConfObject(std::initializer_list<std::pair<const char *, Config>> val);
        ConfObject(const ConfObject &cpy);
        ~ConfObject();

        ConfObject &operator=(const ConfObject &cpy) = delete;

        ConfObject(ConfObject &&cpy);
        ConfObject &operator=(ConfObject &&cpy) = delete;
    };

    struct ConfUnion {
        friend struct api_info;
        using Slot = ConfUnionSlot;

    private:
        uint16_t idx;
        Slot *getSlot();

    public:
        static bool slotEmpty(const Slot *slot, size_t slotIdx);
        static void slotDebugHook(const Slot *slot, size_t slotIdx);
        static constexpr const char *variantName = "ConfUnion";
        [[gnu::malloc]] static Slot *allocSlotBuf(size_t elements);

        Config *getTag() const;
        bool changeUnionVariant(uint8_t tag);

        Config *getVal();
        const Config *getVal() const;
        const Slot *getSlot() const;

        ConfUnion(const Config &val, uint8_t tag, uint8_t prototypes_len, const ConfUnionPrototypeInternal prototypes[]);
        ConfUnion(const ConfUnion &cpy);
        ~ConfUnion();

        ConfUnion &operator=(const ConfUnion &cpy) = delete;

        ConfUnion(ConfUnion &&cpy);
        ConfUnion &operator=(ConfUnion &&cpy) = delete;
    };

    struct ConfTuple {
        friend struct api_info;
        using Slot = ConfTupleSlot;

    private:
        uint16_t idx;

    public:
        static bool slotEmpty(const Slot *slot, size_t slotIdx);
        static void slotDebugHook(const Slot *slot, size_t slotIdx);
        static constexpr const char *variantName = "ConfTuple";
        [[gnu::malloc]] static Slot *allocSlotBuf(size_t elements);

        Config *get(size_t i);
        Config *get_or_null(size_t i);
        const Config *get(size_t i) const;

        size_t getSize() const;

        Slot *getSlot();
        const Slot *getSlot() const;

        ConfTuple(std::initializer_list<Config> val);
        ConfTuple(size_t length, Config &&cfg);
        ConfTuple(const ConfTuple &cpy);
        ~ConfTuple();

        ConfTuple &operator=(const ConfTuple &cpy) = delete;

        ConfTuple(ConfTuple &&cpy);
        ConfTuple &operator=(ConfTuple &&cpy) = delete;
    };

    struct ConfUpdateArray;
    struct ConfUpdateObject;
    struct ConfUpdateUnion;

    typedef strict_variant::variant<
        std::nullptr_t,
        CoolString,
        float,
        uint32_t,
        int32_t,
        bool,
        ConfUpdateArray,
        ConfUpdateObject,
        ConfUpdateUnion,
        int64_t,
        uint64_t,
        uint16_t,
        int16_t,
        uint8_t,
        int8_t
        // TODO ConfUpdateTuple? or reuse array?
    > ConfUpdate;
    // This is necessary as we can't use get to distinguish between
    // a get<std::nullptr_t>() that returned nullptr because the variant
    // had another type and the same call that returned nullptr because
    // the variant has the std::nullptr_t and thus contains a nullptr.
    static bool containsNull(const ConfUpdate *update);

    struct ConfUpdateArray {
        std::vector<ConfUpdate> elements;
    };

    struct ConfUpdateObject {
        std::vector<std::pair<String, ConfUpdate>> elements;
    };

    struct ConfUpdateUnion {
        uint8_t tag;
        ConfUpdate &value;
    };

    struct ConfVariant {
        struct Empty{uint8_t x;};
        enum class Tag: uint8_t {
            EMPTY,
            STRING,
            FLOAT,
            INT,
            UINT,
            BOOL,
            ARRAY,
            OBJECT,
            UNION,
            INT64,
            UINT64,
            UINT32,
            INT32,
            UINT16,
            INT16,
            UINT8,
            INT8,
            TUPLE,
            UNINITIALIZED = 0xFF
        };
        Tag tag;
        uint8_t updated;
        union Val {
            Val();
            Empty e;
            ConfString s;
            ConfFloat f;
            ConfInt i;
            ConfUint u;
            ConfBool b;
            ConfArray a;
            ConfObject o;
            ConfUnion un;
            ConfInt52 i64;
            ConfUint53 u64;
            ConfUint32 u32;
            ConfInt32 i32;
            ConfUint16 u16;
            ConfInt16 i16;
            ConfUint8 u8;
            ConfInt8 i8;
            ConfTuple t;
            ~Val();
        } val;

        ConfVariant(ConfString s);
        ConfVariant(ConfFloat f);
        ConfVariant(ConfInt i);
        ConfVariant(ConfUint u);
        ConfVariant(ConfBool b);
        ConfVariant(ConfArray a);
        ConfVariant(ConfObject o);
        ConfVariant(ConfUnion un);
        ConfVariant(ConfInt52 i52);
        ConfVariant(ConfUint53 u53);
        ConfVariant(ConfUint32 u32);
        ConfVariant(ConfInt32 i32);
        ConfVariant(ConfUint16 u16);
        ConfVariant(ConfInt16 i16);
        ConfVariant(ConfUint8 u8);
        ConfVariant(ConfInt8 i8);
        ConfVariant(ConfTuple t);

        ConfVariant();

        ConfVariant(const ConfVariant &cpy);

        ConfVariant &operator=(const ConfVariant &cpy);

        ConfVariant(ConfVariant &&cpy);
        ConfVariant &operator=(ConfVariant &&cpy);

        void destroyUnionMember();

        ~ConfVariant();

        const char *getVariantName() const;
    };

    template<typename T>
    static auto apply_visitor(T visitor, ConfVariant &v) -> decltype(visitor(ConfVariant::Empty{})) {
        ASSERT_MAIN_THREAD();
        switch (v.tag) {
            case ConfVariant::Tag::EMPTY:
                return visitor(v.val.e);
            case ConfVariant::Tag::STRING:
                return visitor(v.val.s);
            case ConfVariant::Tag::FLOAT:
                return visitor(v.val.f);
            case ConfVariant::Tag::INT:
                return visitor(v.val.i);
            case ConfVariant::Tag::UINT:
                return visitor(v.val.u);
            case ConfVariant::Tag::BOOL:
                return visitor(v.val.b);
            case ConfVariant::Tag::ARRAY:
                return visitor(v.val.a);
            case ConfVariant::Tag::OBJECT:
                return visitor(v.val.o);
            case ConfVariant::Tag::UNION:
                return visitor(v.val.un);
            case ConfVariant::Tag::INT64:
                return visitor(v.val.i64);
            case ConfVariant::Tag::UINT64:
                return visitor(v.val.u64);
            case ConfVariant::Tag::UINT32:
                return visitor(v.val.u32);
            case ConfVariant::Tag::INT32:
                return visitor(v.val.i32);
            case ConfVariant::Tag::UINT16:
                return visitor(v.val.u16);
            case ConfVariant::Tag::INT16:
                return visitor(v.val.i16);
            case ConfVariant::Tag::UINT8:
                return visitor(v.val.u8);
            case ConfVariant::Tag::INT8:
                return visitor(v.val.i8);
            case ConfVariant::Tag::TUPLE:
                return visitor(v.val.t);
            case ConfVariant::Tag::UNINITIALIZED:
                esp_system_abort("apply_visitor: const ConfVariant not initialized!");

        }
        esp_system_abort("apply_visitor: ConfVariant has unknown type!");
    }

    template<typename T>
    static auto apply_visitor(T visitor, const ConfVariant &v) -> decltype(visitor(ConfVariant::Empty{})) {
        ASSERT_MAIN_THREAD();
        switch (v.tag) {
            case ConfVariant::Tag::EMPTY:
                return visitor(v.val.e);
            case ConfVariant::Tag::STRING:
                return visitor(v.val.s);
            case ConfVariant::Tag::FLOAT:
                return visitor(v.val.f);
            case ConfVariant::Tag::INT:
                return visitor(v.val.i);
            case ConfVariant::Tag::UINT:
                return visitor(v.val.u);
            case ConfVariant::Tag::BOOL:
                return visitor(v.val.b);
            case ConfVariant::Tag::ARRAY:
                return visitor(v.val.a);
            case ConfVariant::Tag::OBJECT:
                return visitor(v.val.o);
            case ConfVariant::Tag::UNION:
                return visitor(v.val.un);
            case ConfVariant::Tag::INT64:
                return visitor(v.val.i64);
            case ConfVariant::Tag::UINT64:
                return visitor(v.val.u64);
            case ConfVariant::Tag::UINT32:
                return visitor(v.val.u32);
            case ConfVariant::Tag::INT32:
                return visitor(v.val.i32);
            case ConfVariant::Tag::UINT16:
                return visitor(v.val.u16);
            case ConfVariant::Tag::INT16:
                return visitor(v.val.i16);
            case ConfVariant::Tag::UINT8:
                return visitor(v.val.u8);
            case ConfVariant::Tag::INT8:
                return visitor(v.val.i8);
            case ConfVariant::Tag::TUPLE:
                return visitor(v.val.t);
            case ConfVariant::Tag::UNINITIALIZED:
                esp_system_abort("apply_visitor: const ConfVariant not initialized!");
        }
        esp_system_abort("apply_visitor: const ConfVariant has unknown type!");
    }

    ConfVariant value;

    uint8_t was_updated(uint8_t api_backend_flag) const;
    void clear_updated(uint8_t api_backend_flag);
    void set_updated(uint8_t api_backend_flag);

    template<typename T>
    static int type_id()
    {
        if (std::is_same<T, ConfVariant::Empty>())
            return (int)ConfVariant::Tag::EMPTY;
        if (std::is_same<T, ConfString>())
            return (int)ConfVariant::Tag::STRING;
        if (std::is_same<T, ConfFloat>())
            return (int)ConfVariant::Tag::FLOAT;
        if (std::is_same<T, ConfInt>())
            return (int)ConfVariant::Tag::INT;
        if (std::is_same<T, ConfUint>())
            return (int)ConfVariant::Tag::UINT;
        if (std::is_same<T, ConfBool>())
            return (int)ConfVariant::Tag::BOOL;
        if (std::is_same<T, ConfArray>())
            return (int)ConfVariant::Tag::ARRAY;
        if (std::is_same<T, ConfObject>())
            return (int)ConfVariant::Tag::OBJECT;
        if (std::is_same<T, ConfUnion>())
            return (int)ConfVariant::Tag::UNION;
        if (std::is_same<T, ConfInt52>())
            return (int)ConfVariant::Tag::INT64;
        if (std::is_same<T, ConfUint53>())
            return (int)ConfVariant::Tag::UINT64;
        if (std::is_same<T, ConfUint32>())
            return (int)ConfVariant::Tag::UINT32;
        if (std::is_same<T, ConfInt32>())
            return (int)ConfVariant::Tag::INT32;
        if (std::is_same<T, ConfUint16>())
            return (int)ConfVariant::Tag::UINT16;
        if (std::is_same<T, ConfInt16>())
            return (int)ConfVariant::Tag::INT16;
        if (std::is_same<T, ConfUint8>())
            return (int)ConfVariant::Tag::UINT8;
        if (std::is_same<T, ConfInt8>())
            return (int)ConfVariant::Tag::INT8;
        if (std::is_same<T, ConfTuple>())
            return (int)ConfVariant::Tag::TUPLE;
        return -1;
    }

    template<typename T>
    bool is() const
    {
        ASSERT_MAIN_THREAD();
        return (int)value.tag == Config::type_id<T>();
    }

    bool is_null() const;

    static Config Str(const char *s,
                      uint16_t minChars,
                      uint16_t maxChars);

    static Config Str(const String &s,
                      uint16_t minChars,
                      uint16_t maxChars);

    static Config Str(String &&s,
                      uint16_t minChars,
                      uint16_t maxChars);

    static Config Float(float d);

    static Config Int(int32_t i,
                      int32_t min,
                      int32_t max);

    static Config Uint(uint32_t u,
                       uint32_t min,
                       uint32_t max);

    static Config Bool(bool b);

    static Config Array(std::initializer_list<Config> arr,
                        const Config *prototype,
                        uint16_t minElements,
                        uint16_t maxElements,
                        int variantType=-1);

    static Config Object(std::initializer_list<std::pair<const char *, Config>> obj);

    static Config Int52(int64_t i);

    static Config Uint53(uint64_t u);

    static Config Tuple(std::initializer_list<Config> tup);
    static Config Tuple(size_t length, Config &&cfg);

    static Config Uptime(millis_t ts = 0_ms) { return Config::Int52(ts.as<int64_t>()); }

    template<typename T>
    static Config Enum(T i, T min, T max) {
        if (min >= static_cast<T>(0) && max >= static_cast<T>(0))
            return Uint(static_cast<uint32_t>(i), static_cast<uint32_t>(min), static_cast<uint32_t>(max));

        return Int(static_cast<int32_t>(i), static_cast<int32_t>(min), static_cast<int32_t>(max));
    }
    template<typename T>
    static Config Enum(T i) {
        if (T::_min >= static_cast<T>(0) && T::_max >= static_cast<T>(0))
            return Uint(static_cast<uint32_t>(i), static_cast<uint32_t>(T::_min), static_cast<uint32_t>(T::_max));

        return Int(static_cast<int32_t>(i), static_cast<int32_t>(T::_min), static_cast<int32_t>(T::_max));
    }

    template<typename T>
    static void check_enum_template_type() {
        static_assert(std::is_enum<T>::value, "ConfUnion tag type must be enum");

        // This is a complicated way to express
        // static_assert(std::is_same<std::underlying_type<T>::type, uint8_t>::value, "Underlying type of ConfUnion tag type must be uint8_t");
        // but I don't get the simpler assert to compile.
        // So check for the alignment properties, because those are what we care about.
        struct foobar{T foo; uint8_t bar;};
        static_assert(offsetof(foobar, bar) == 1, "Underlying type of ConfUnion tag type must be uint8_t");

        static_assert(offsetof(ConfUnionPrototype<T>, tag) == offsetof(ConfUnionPrototypeInternal, tag), "Tag offset mismatch between ConfUnionPrototype<T> and ConfUnionPrototypeInternal");
        static_assert(offsetof(ConfUnionPrototype<T>, config) == offsetof(ConfUnionPrototypeInternal, config), "Config offset mismatch between ConfUnionPrototype<T> and ConfUnionPrototypeInternal");
    }

    template<typename T>
    static Config Union(Config value, T tag, const ConfUnionPrototype<T> prototypes[], uint8_t prototypes_len) {
        Config::check_enum_template_type<T>();
        return Union(value, (uint8_t) tag, (ConfUnionPrototypeInternal*) prototypes, prototypes_len);
    }

private:
    static Config Union(Config value, uint8_t tag, const ConfUnionPrototypeInternal prototypes[], uint8_t prototypes_len);

public:
    static ConfigRoot *Null();

    static ConfigRoot *Confirm();
    // Just for convenience.
    static const char *ConfirmKey() {return Config::confirm_key;}
    static constexpr const char *confirm_key = "do_i_know_what_i_am_doing";

    static Config Uint8(uint8_t u, uint8_t max=255);

    static Config Uint16(uint16_t u);

    static Config Uint32(uint32_t u);

    static Config Int8(int8_t i);

    static Config Int16(int16_t i);

    static Config Int32(int32_t i);

    class Wrap
    {
        public:
            inline Wrap(Config *_conf) {conf = _conf;}

            inline Config *operator->() {return conf;}

            inline explicit operator Config*() {return conf;}

            // Allowing to call begin and end directly on
            // the wrapper makes it easier to use
            // range-based for loops.
            inline Config *begin() {return &*conf->begin();}
            inline Config *end()   {return &*conf->end();  }

        private:
            Config *conf;

    };

    class ConstWrap
    {
        public:
            inline ConstWrap(const Config *_conf) {conf = _conf;}

            inline const Config *operator->() const {return conf;}

            inline explicit operator const Config*() const {return conf;}

            inline const Config *begin() const {return &*conf->begin();}
            inline const Config *end()   const {return &*conf->end();  }

        private:
            const Config *conf;
    };

    // for ConfUnion
    Wrap get();
    const ConstWrap get() const;

    // for ConfObject
    Wrap get(const char *s, size_t s_len = 0);
    Wrap get_or_null(const char *s, size_t s_len = 0);
    const ConstWrap get(const char *s, size_t s_len = 0) const;
    Wrap get(const String &s);
    const ConstWrap get(const String &s) const;

    // for ConfArray, ConfTuple and ConfUnion (0 returns union tag, 1 returns union value)
               Wrap get(int8_t )       = delete;
    const ConstWrap get(int8_t ) const = delete;
               Wrap get(int16_t)       = delete;
    const ConstWrap get(int16_t) const = delete;
    // int32_t is long, not int on Xtensa since ESP-IDF 5.0.
               Wrap get(int32_t)       = delete;
    const ConstWrap get(int32_t) const = delete;

    // Passing negative indices to get() should not be allowed.
    // However get() with a literal (for example foo.get(2)) should work.
    // -> We have to allow int but not any other signed type.
    inline            Wrap get(int      i)       {return get(static_cast<size_t>(i));} // These casts should be safe, as negative values become huge positive values,
    inline const ConstWrap get(int      i) const {return get(static_cast<size_t>(i));} // and the nested get() performs an array bounds check.
    inline            Wrap get(uint8_t  i)       {return get(static_cast<size_t>(i));}
    inline const ConstWrap get(uint8_t  i) const {return get(static_cast<size_t>(i));}
    inline            Wrap get(uint16_t i)       {return get(static_cast<size_t>(i));}
    inline const ConstWrap get(uint16_t i) const {return get(static_cast<size_t>(i));}
    inline            Wrap get(uint32_t i)       {return get(static_cast<size_t>(i));}
    inline const ConstWrap get(uint32_t i) const {return get(static_cast<size_t>(i));}

    Wrap get(size_t i);
    Wrap get_or_null(size_t i);
    const ConstWrap get(size_t i) const;
    Wrap add();
    bool removeLast();
    bool removeAll();
    bool remove(size_t i);
    bool setCount(size_t count);
    bool reserve(size_t count);
    size_t count() const;
    Config *begin();
    Config *end();
    const Config *begin() const;
    const Config *end() const;

    template<typename T>
    T getTag() const {
        Config::check_enum_template_type<T>();
        if (!this->is<Config::ConfUnion>()) {
            esp_system_abort("Tried to get tag of a node that is not a union!");
        }
        return (T) this->get<ConfUnion>()->getTag()->asUint8();
    }

private:
    template<typename ConfigT>
    ConfigT *get() {
        // Asserts checked in ::is.
        if (!this->is<ConfigT>()) {
            config_abort_on_type_error("get", this, ConfigT::variantName);
        }

        return reinterpret_cast<ConfigT *>(&value.val);
    }

    template<typename ConfigT>
    const ConfigT *get() const {
        // Asserts checked in ::is.
        if (!this->is<ConfigT>()) {
            config_abort_on_type_error("get (const)", this, ConfigT::variantName);
        }

        return reinterpret_cast<const ConfigT *>(&value.val);
    }

public:
    const CoolString &asString() const;

    const char *asEphemeralCStr() const;
    const char *asUnsafeCStr() const;

    float asFloat() const;

    uint32_t asUint() const;

    int32_t asInt() const;

    uint64_t asUint53() const;

    int64_t asInt52() const;

    uint8_t asUint8() const;
    int8_t asInt8() const;
    uint16_t asUint16() const;
    int16_t asInt16() const;
    uint32_t asUint32() const;
    int32_t asInt32() const;

    millis_t asUptime() const { return millis_t{this->asInt52()}; }

    template<typename T>
    T asEnum() const {
        if (this->is<ConfUint>()) {
            return (T) this->asUint();
        }
        if (this->is<ConfInt>()) {
            return (T) this->asInt();
        }
        if (this->is<ConfUint32>()) {
            return (T) this->asUint();
        }
        if (this->is<ConfInt32>()) {
            return (T) this->asInt();
        }
        if (this->is<ConfUint16>()) {
            return (T) this->asUint();
        }
        if (this->is<ConfInt16>()) {
            return (T) this->asInt();
        }
        if (this->is<ConfUint8>()) {
            return (T) this->asUint();
        }
        if (this->is<ConfInt8>()) {
            return (T) this->asInt();
        }

        config_abort_on_type_error("asEnum", this, "ConfInt or ConfUint");
    }

    template<typename T>
    std::underlying_type_t<T> asEnumUnderlyingType() const {
        if (this->is<ConfUint>()) {
            return (std::underlying_type_t<T>) this->asUint();
        }
        if (this->is<ConfInt>()) {
            return (std::underlying_type_t<T>) this->asInt();
        }
        if (this->is<ConfUint32>()) {
            return (std::underlying_type_t<T>) this->asUint();
        }
        if (this->is<ConfInt32>()) {
            return (std::underlying_type_t<T>) this->asInt();
        }
        if (this->is<ConfUint16>()) {
            return (std::underlying_type_t<T>) this->asUint();
        }
        if (this->is<ConfInt16>()) {
            return (std::underlying_type_t<T>) this->asInt();
        }
        if (this->is<ConfUint8>()) {
            return (std::underlying_type_t<T>) this->asUint();
        }
        if (this->is<ConfInt8>()) {
            return (std::underlying_type_t<T>) this->asInt();
        }

        config_abort_on_type_error("asEnum", this, "ConfInt or ConfUint");
    }

    bool asBool() const;

private:
    // This is a gigantic footgun: The reference is invalidated after the module setup,
    // and after every ConfArray::Slot buffer reallocation!
    std::vector<Config> &asArray();
    const std::vector<Config> &asArray() const;

    template<typename T, typename ConfigT>
    bool update_value(T value, const char *value_type) {
        // Asserts checked in ::is.
        if (!this->is<ConfigT>()) {
            String value_string(value);
            config_abort_on_type_error("update_value", this, value_type, &value_string);
        }
        T *target = get<ConfigT>()->getVal();

        // Value unchanged?
        if (*target == value) {
            return false;
        }

        *target = value;
        this->value.updated = API_BACKEND_FLAG_ALL;
        return true;
    }

public:
    bool clearString();
    bool updateString(const String &value);
    bool updateInt(int32_t value);
    bool updateUint(uint32_t value);
    bool updateFloat(float value);
    bool updateBool(bool value);
    bool updateInt52(int64_t value);
    bool updateUint53(uint64_t value);

    bool updateUptime(millis_t value) { return this->updateInt52(value.as<int64_t>()); }
    bool updateUptime(micros_t value) { return this->updateInt52(value.to<millis_t>().as<int64_t>()); }

    template<typename T>
    bool updateEnum(T value) {
        if (this->is<ConfUint>()) {
            return updateUint(static_cast<uint32_t>(value));
        }
        if (this->is<ConfInt>()) {
            return updateInt(static_cast<int32_t>(value));
        }
        if (this->is<ConfUint32>()) {
            return updateUint(static_cast<uint32_t>(value));
        }
        if (this->is<ConfInt32>()) {
            return updateInt(static_cast<int32_t>(value));
        }
        if (this->is<ConfUint16>()) {
            return updateUint(static_cast<uint16_t>(value));
        }
        if (this->is<ConfInt16>()) {
            return updateInt(static_cast<int16_t>(value));
        }
        if (this->is<ConfUint8>()) {
            return updateUint(static_cast<uint8_t>(value));
        }
        if (this->is<ConfInt8>()) {
            return updateInt(static_cast<int8_t>(value));
        }

        String value_string(static_cast<uint32_t>(value));
        config_abort_on_type_error("updateEnum", this, "ConfInt or ConfUint", &value_string);
    }

    template<typename T>
    bool changeUnionVariant(T tag) {
        // Asserts checked in ::is.
        if (!this->is<ConfUnion>()) {
            String tag_string(static_cast<int32_t>(tag));
            config_abort_on_type_error("changeUnionVariant", this, "ConfUnion", &tag_string);
        }

        return get<ConfUnion>()->changeUnionVariant(static_cast<uint8_t>(tag));
    }

    // For tuple.
    // Technically
    // foo.get("bar").replace(3, ConfUint8(0));
    // is the same as
    // *(Config *)foo.get("bar") = Config::Tuple(3, ConfUint8(0));
    // but we (I) don't want to establish the pattern of constructing new configs in the loop phase.
    // Also we only allow replacing tuples with tuples.
    void replace(std::initializer_list<Config> tup);
    void replace(size_t length, Config &&cfg);

private:
    template<typename T, typename ConfigT>
    size_t fillArray(T *arr, size_t elements) {
        // Asserts checked in ::is.
        if (this->is<ConfArray>()) {
            const ConfArray &confArr = this->value.val.a;
            const size_t toWrite = std::min(confArr.getVal()->size(), elements);

            for (size_t i = 0; i < toWrite; ++i) {
                arr[i] = *confArr.get(i)->get<ConfigT>()->getVal();
            }

            return toWrite;
        }

        if (this->is<ConfTuple>()) {
            const ConfTuple &confTuple = this->value.val.t;
            const size_t toWrite = std::min(confTuple.getSize(), elements);

            for (size_t i = 0; i < toWrite; ++i) {
                arr[i] = *confTuple.get(i)->get<ConfigT>()->getVal();
            }

            return toWrite;
        }

        esp_system_abort("Can't fill array, Config is not an array or tuple");
    }

    struct to_json_result {
        DynamicJsonDocument doc;
        size_t failed_allocation_size;
    };

    to_json_result to_json(const char *const *keys_to_censor, size_t keys_to_censor_len) const;

public:
    size_t fillFloatArray(float *arr, size_t elements);

    size_t fillUint8Array(uint8_t *arr, size_t elements);
    size_t fillUint16Array(uint16_t *arr, size_t elements);
    size_t fillUint32Array(uint32_t *arr, size_t elements);

    size_t fillInt8Array(int8_t *arr, size_t elements);
    size_t fillInt16Array(int16_t *arr, size_t elements);
    size_t fillInt32Array(int32_t *arr, size_t elements);

    size_t json_size(bool zero_copy) const;
    size_t max_string_length(const char *const *keys_to_censor, size_t keys_to_censor_len) const;
    size_t string_length(const char *const *keys_to_censor, size_t keys_to_censor_len) const;

    void save_to_file(File &file, const char *const *keys_to_censor, size_t keys_to_censor_len) const;

    void write_to_stream(Print &output);
    void write_to_stream_except(Print &output, const char *const *keys_to_censor, size_t keys_to_censor_len);

    String to_string() const;

    String to_string_except(const char *const *keys_to_censor, size_t keys_to_censor_len) const;
    void to_string_except(const char *const *keys_to_censor, size_t keys_to_censor_len, StringWriter *sw) const;

    [[gnu::const]] static const Config *get_prototype_float_nan();
    [[gnu::const]] static const Config *get_prototype_int16_0();
    [[gnu::const]] static const Config *get_prototype_int32_0();
    [[gnu::const]] static const Config *get_prototype_int52_0();
    [[gnu::const]] static const Config *get_prototype_timestamp_0() { return Config::get_prototype_int52_0(); }
    [[gnu::const]] static const Config *get_prototype_uint8_0();
    [[gnu::const]] static const Config *get_prototype_uint16_0();
    [[gnu::const]] static const Config *get_prototype_uint32_0();
    [[gnu::const]] static const Config *get_prototype_uint53_0();
    [[gnu::const]] static const Config *get_prototype_bool_false();

    typedef strict_variant::variant<
        const char *,
        size_t
    > Key;

    Config *walk(const Key *path, size_t path_len);
};

static_assert(sizeof(Config) == 4, "Config size unexpected!");

struct ConfigRoot final : public Config {
public:
    using Validator = std::function<String(Config &, ConfigSource)>;

    ConfigRoot();

    ConfigRoot(Config cfg);

    ConfigRoot(Config cfg, Validator &&validator);

private:
    Validator *validator;

    // Require alignment of validator to be at least two:
    // We want to store permit_null_updates in the lowest bit of the pointer
    // (yes, this is cursed!)
    // to save 4 bytes of memory per ConfigRoot.
    static_assert(alignof(Validator) > 1, "Validator not at least 2 byte aligned!");

public:
    void set_permit_null_updates(bool permit_null_updates);
    bool get_permit_null_updates();

    String update_from_file(File &&file);

    // Intentionally take a non-const char * here:
    // This allows ArduinoJson to deserialize in zero-copy mode
    String update_from_cstr(char *payload, size_t payload_len, const Config::Key *config_path = nullptr, size_t config_path_len = 0);
    String get_updated_copy(char *payload, size_t payload_len, Config *out_config, ConfigSource source,const Config::Key *config_path = nullptr, size_t config_path_len = 0);

    String update_from_json(JsonVariant root, bool force_same_keys, ConfigSource source,const Config::Key *config_path = nullptr, size_t config_path_len = 0);
    String get_updated_copy(JsonVariant root, bool force_same_keys, Config *out_config, ConfigSource source,const Config::Key *config_path = nullptr, size_t config_path_len = 0);
    String update(const Config::ConfUpdate *val);

    String validate(ConfigSource source);

#ifdef DEBUG_FS_ENABLE
    void print_api_info(StringWriter &sw);
#endif

private:
    template<typename T>
    String update_from_visitor(T visitor, ConfigSource source,const Config::Key *config_path = nullptr, size_t config_path_len = 0);

    template<typename T>
    String get_updated_copy(T visitor, Config *out_config, ConfigSource source,const Config::Key *config_path = nullptr, size_t config_path_len = 0);
};

template<typename T>
struct ConfUnionPrototype {
    T tag;
    Config config;

    ConfUnionPrototype() : tag(static_cast<T>(0)), config(*Config::Null()) {
    }

    ConfUnionPrototype(T tag, Config config) : tag(tag), config(config) {
        Config::check_enum_template_type<T>();
    }
};

static_assert(sizeof(ConfigRoot) == 8, "Config size unexpected!");

struct ConfUnionPrototypeInternal {
    uint8_t tag;
    Config config;
};
