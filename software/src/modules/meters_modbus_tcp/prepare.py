import sys
import collections
from copy import deepcopy
import re
import tinkerforge_util as tfutil

import sungrow
import solarmax
import victron_energy
import deye
import alpha_ess
import shelly
import goodwe
import solax
import fronius
import hailei
import fox_ess
import siemens
import carlo_gavazzi
import solaredge
import eastron
import tinkerforge
import sax_power
import e3dc
import huawei
import sma
import varta
import chisage_ess
import janitza
import solis
import growatt
import eltako
import qcells
import chint_power
import ecoflow
import phoenix_contact

tfutil.create_parent_module(__file__, 'software')

from software import util

INCLUDE_DEBUG_VALUES = False
START_ADDRESS_VIRTUAL_BASE = 100000

meters_max_values_per_meter = util.get_env_metadata()['options']['meters_max_values_per_meter']

modules = [
    sungrow,
    solarmax,
    victron_energy,
    deye,
    alpha_ess,
    shelly,
    goodwe,
    solax,
    fronius,
    hailei,
    fox_ess,
    siemens,
    carlo_gavazzi,
    solaredge,
    eastron,
    tinkerforge,
    sax_power,
    e3dc,
    huawei,
    sma,
    varta,
    chisage_ess,
    janitza,
    solis,
    growatt,
    eltako,
    qcells,
    chint_power,
    ecoflow,
    phoenix_contact,
]

display_names = {}
table_ids = []
table_prototypes = []
table_typedefs = []
table_typenames = []
table_news = []
table_lookup_extras = {}
table_lookup_cases = []
max_register_counts = {}
default_device_addresses = []
specs = []
virtual_meters = collections.OrderedDict()
translation_tables = {}

METER_MODBUS_TCP_REGISTER_BUFFER_SIZE = None

with open('meter_modbus_tcp.h', 'r') as f:
    for line in f.readlines():
        m = re.match(r'#define METER_MODBUS_TCP_REGISTER_BUFFER_SIZE (\d+)', line.strip())

        if m != None:
            METER_MODBUS_TCP_REGISTER_BUFFER_SIZE = int(m.group(1))
            break

# value indices are stored as uint8_t, the values 0xFD to 0xFF are reserved for special markers
VALUE_INDEX_MAX = 0xFC

# transform indices are stored as uint8_t, index 0 is reserved for the identity transform
VALUE_TRANSFORM_INDEX_MAX = 0xFF
value_transforms = {('0.0f', '1.0f'): 0}

if meters_max_values_per_meter - 1 > VALUE_INDEX_MAX:
    print(f'Error: meters_max_values_per_meter {meters_max_values_per_meter} is too big for uint8_t value indices')
    sys.exit(1)

for module in modules:
    for display_name in module.display_names:
        display_names[display_name[0]] = display_name[1]

        table_id = util.FlavoredName(display_name[0]).get()

        for lang in display_name[1]:
            translation_tables.setdefault(lang, []).append(f'"table_{table_id.under}": "{display_name[1][lang]}"')

    for table_lookup_extra in getattr(module, 'table_lookup_extras', []):
        extra = '        ' + table_lookup_extra[1].strip()

        if extra.endswith('}'):
            extra += '\n'

        table_lookup_extras[table_lookup_extra[0]] = extra

    for max_register_count in getattr(module, 'max_register_counts', []):
        max_register_counts[util.FlavoredName(max_register_count[0]).get().space] = max_register_count[1]

    for table_prototype in module.table_prototypes:
        table_id = util.FlavoredName(table_prototype[0]).get()

        table_ids.append(table_id)

        has_virtual_meter = False
        has_custom_lookup = False
        table_lookup_cases.append(f'    case MeterModbusTCPTableID::{table_id.camel}:')

        if table_prototype[1] == None:
            table_prototypes.append(f'\n    table_prototypes->push_back({{MeterModbusTCPTableID::{table_id.camel}, *Config::Null()}});')
        else:
            table_prototypes.append(f'\n    table_prototypes->push_back({{MeterModbusTCPTableID::{table_id.camel}, Config::Object({{')

            for member in table_prototype[1]:
                if member == 'virtual_meter':
                    has_virtual_meter = True

                    table_prototypes.append(f'        {{"virtual_meter", Config::Enum({table_id.camel}VirtualMeter::None)}},')
                    table_lookup_cases.append(f'        virtual_meter.{table_id.under} = ephemeral_table_config->get("virtual_meter")->asEnum<{table_id.camel}VirtualMeter>();')
                elif member == 'device_address':
                    table_prototypes.append(f'        {{"device_address", Config::Uint8(DefaultDeviceAddress::{table_id.camel})}},')
                    table_lookup_cases.append('        device_address = ephemeral_table_config->get("device_address")->asUint8();')
                elif member == 'device_address_no_default':
                    table_prototypes.append('        {"device_address", Config::Uint8(0)},')
                    table_lookup_cases.append('        device_address = ephemeral_table_config->get("device_address")->asUint8();')
                elif isinstance(member, tuple):
                    has_custom_lookup = True

                    table_prototypes.append(f'        {{"{member[0]}", {member[1]}}},')
                else:
                    print(f'Error: Table prototype {table_id.space} has unknown member {member}')
                    sys.exit(1)

            table_prototypes.append('    })});')

        try:
            table_lookup_cases.append(table_lookup_extras[table_id.space])
        except KeyError:
            pass

        if has_virtual_meter:
            table_lookup_cases.append(f'        primary_table = get_{table_id.under}_table(slot, virtual_meter.{table_id.under});')
        elif not has_custom_lookup:
            table_lookup_cases.append(f'        primary_table = &{table_id.under}_table;')

        table_lookup_cases.append('        break;\n')

        table_typedefs.append(f'type TableConfig{table_id.camel} = [\n'
                              f'    MeterModbusTCPTableID.{table_id.camel},\n    {{')

        table_new = []

        if table_prototype[1] == None:
            table_new.append('null')
        else:
            for member in table_prototype[1]:
                if isinstance(member, tuple):
                    member_name = member[0]
                else:
                    member_name = member

                if member_name == 'device_address_no_default':
                    table_typedefs.append('        device_address: number;')
                else:
                    table_typedefs.append(f'        {member_name}: number;')

                if member_name == 'device_address':
                    table_new.append(f'device_address: DefaultDeviceAddress.{table_id.camel}')
                elif member_name == 'device_address_no_default':
                    table_new.append('device_address: null')
                else:
                    table_new.append(f'{member_name}: null')

        table_typedefs.append('    },\n];\n')

        table_typenames.append(f'TableConfig{table_id.camel}')

        table_news.append(f'    case MeterModbusTCPTableID.{table_id.camel}:')
        table_news.append(f'        return [MeterModbusTCPTableID.{table_id.camel}, {{{", ".join(table_new)}}}];\n'.replace('{null}', 'null'))

    default_device_addresses += module.default_device_addresses
    specs += module.specs

specs_ts = []
specs_h = []
specs_cpp = []

specs_h.append('namespace DefaultDeviceAddress {')
specs_h.append(f'enum {{\n{"\n".join(["    {0} = {1},".format(util.FlavoredName(name).get().camel, value) for name, value in default_device_addresses])}\n}};')
specs_h.append('}')

calculations = {}

start_address_virtual_next = START_ADDRESS_VIRTUAL_BASE


def repeat(c, count):
    if count <= 80:
        return c * count

    return (c * 80) + '...'


for spec in specs:
    clone = spec.get('clone')

    if clone != None:
        for other_spec in specs:
            if other_spec['name'] == clone:
                for key, value in other_spec.items():
                    if key not in spec:
                        spec[key] = deepcopy(value)

                break
        else:
            print(f'Error: {spec["name"]} tries to clone unknown spec {clone}')
            sys.exit(1)

    for variant_spec in spec.get('variants', [None]):
        spec_name = util.FlavoredName(spec['name'].format(variant=variant_spec)).get()
        table_id = util.FlavoredName(spec['table_id'].format(variant=variant_spec)).get()
        virtual_meter = None

        if 'virtual_meter' in spec:
            virtual_meter = spec['virtual_meter']

            if isinstance(virtual_meter, dict):
                if variant_spec == None:
                    print(f'Error: {spec_name.space} has virtual_meter variant without variants')
                    sys.exit(1)

                virtual_meter = virtual_meter.get(variant_spec)

            if virtual_meter != None:
                virtual_meters.setdefault(table_id, []).append((util.FlavoredName(virtual_meter).get(), spec_name, spec['fixed_location']))

        selection = spec['selection']

        if isinstance(selection, dict):
            if variant_spec == None:
                print(f'Error: {spec_name.space} has selection variant without variants')
                sys.exit(1)

            selection = selection[variant_spec]

        if selection == 'secondary' and virtual_meter != None:
            print(f'Error: {spec_name.space} has virtual_meter while having secondary selection')
            sys.exit(1)

        if selection == 'primary' and virtual_meter == None:
            for i, line in enumerate(list(table_lookup_cases)):
                table_lookup_cases[i] = line.replace(f'primary_table = &{table_id.under}_table;', f'primary_table = &{spec_name.under}_table;')

        if not INCLUDE_DEBUG_VALUES:
            spec['values'] = [value for value in spec['values'] if value['value_id'] != 'VALUE_ID_DEBUG']

        spec_values = [value for value in spec['values'] if variant_spec in value.get('variants', [variant_spec])]

        if len(spec_values) > meters_max_values_per_meter:
            print(f'Error: {spec_name.space} has {len(spec_values)} values, more than {meters_max_values_per_meter}')
            sys.exit(1)

        value_names = []
        value_addresses = []
        value_specs = []
        value_ids_raw = []
        value_ids = []
        value_index = []
        value_index_is_identity = True
        f32_negative_max_as_nan = 'true' if spec.get('f32_negative_max_as_nan', False) else 'false'
        current_index = 0
        pv_voltage_values = []
        pv_current_values = []
        pv_power_values = []
        start_addresses = set()
        last_start_address = None
        last_register_count = 0
        adjacent_register_count = 0
        unconfirmed_gap_filler_addresses = []
        max_register_count = min(METER_MODBUS_TCP_REGISTER_BUFFER_SIZE, max_register_counts.get(table_id.space, METER_MODBUS_TCP_REGISTER_BUFFER_SIZE))
        read_blocks = []

        for i, value in enumerate(spec_values):
            if value['name'] in value_names:
                print(f'Error: Value {spec_name.space} / {value["name"]} is duplicate')
                sys.exit(1)

            value_names.append(value['name'])

            spec_scale_factor = value.get('scale_factor', 1.0)

            if isinstance(spec_scale_factor, str):
                spec_scale_factor = None
            else:
                spec_scale_factor = abs(spec_scale_factor)

                if spec_scale_factor == 1.0:
                    spec_scale_factor = None

            m = re.search(r'\[(\d+(?:\.\d+)?)[^\]]*\]', value['name'])

            if m == None:
                unit_scale_factor = None
            else:
                unit_scale_factor = float(m.group(1))

            if spec_scale_factor != unit_scale_factor:
                print(f'Error: Value {spec_name.space} / {value["name"]} has scale factor to unit mismatch: {spec_scale_factor} != {unit_scale_factor}')
                sys.exit(1)

            calculate = value.get('calculate', False)

            if calculate:
                if value['value_id'] == 'VoltagePVAvg':
                    if len(pv_voltage_values) == 0:
                        print(f'Error: Value {spec_name.space} / {value["name"]} has no VoltagePV* values before it')
                        sys.exit(1)

                    calculations.setdefault(spec_name, []).append((value, pv_voltage_values))
                elif value['value_id'] == 'CurrentPVSumExport':
                    if len(pv_current_values) == 0:
                        print(f'Error: Value {spec_name.space} / {value["name"]} has no CurrentPV*Export values before it')
                        sys.exit(1)

                    calculations.setdefault(spec_name, []).append((value, pv_current_values))
                elif value['value_id'] == 'PowerPVSumExport':
                    if len(pv_power_values) == 0:
                        print(f'Error: Value {spec_name.space} / {value["name"]} has no PowerPV*Export values before it')
                        sys.exit(1)

                    calculations.setdefault(spec_name, []).append((value, pv_power_values))
                else:
                    print(f'Error: Value {spec_name.space} / {value["name"]} cannot be calculated')
                    sys.exit(1)

                start_address = 'START_ADDRESS_VIRTUAL'
            else:
                start_number = value.get('start_number')

                if start_number != None:
                    if start_number == 'START_NUMBER_VIRTUAL':
                        start_address = 'START_ADDRESS_VIRTUAL'
                    else:
                        start_address = start_number - 1
                else:
                    start_address = value['start_address']

            address_name_words = ''.join([x for x in value['name'].split('|', 1)[-1].split('[')[0] if (x >= 'A' and x <= 'Z') or (x >= 'a' and x <= 'z') or (x >= '0' and x <= '9') or x == '_' or x == ' ']).split(' ')
            address_name = ' '.join([word[0].upper() + word[1:] for word in address_name_words if len(word) > 0])

            if start_address == 'START_ADDRESS_VIRTUAL':
                address_name += '_Virtual'
                start_address = start_address_virtual_next
                start_address_virtual_next += 1
            else:
                if start_address < 0 or start_address > 65535:
                    print(f'Error: Value {spec_name.space} / {value["name"]} has invalid start address {start_address}')
                    sys.exit(1)

                duplicate = value.get('duplicate', False)

                if (start_address in start_addresses) != duplicate:
                    print(f'Error: Value {spec_name.space} / {value["name"]} has {"no " if duplicate else ""}duplicate start address {start_address}')
                    sys.exit(1)

                start_addresses.add(start_address)

                register_count = int(''.join([c for c in value.get('value_type', 'None') if c >= '0' and c <= '9'])) // 16

                if duplicate:
                    address_name += '_Duplicate'
                    start_address_gap = ''
                else:
                    if value['value_id'].startswith('VALUE_ID_GAP_FILLER'):
                        address_name += '_GapFiller'

                    if value['value_id'] == 'VALUE_ID_GAP_FILLER_UNCONFIRMED':
                        unconfirmed_gap_filler_addresses.append(f'    // [{address_name.replace(" ", "")}] = {start_address} /* {register_count} */')
                        unconfirmed_gap_filler_addresses[-1] += f'{" " * (84 - len(unconfirmed_gap_filler_addresses[-1]))} //      unconfirmed'
                        continue

                    if last_start_address == None:
                        start_address_gap = 0
                    else:
                        start_address_gap = start_address - last_start_address - last_register_count

                    if start_address_gap != 0:
                        if adjacent_register_count <= max_register_count:
                            adjacent_register_count_blocks = ''
                        else:
                            adjacent_register_count_blocks = [str(max_register_count)] * (adjacent_register_count // max_register_count)

                            if adjacent_register_count % max_register_count != 0:
                                adjacent_register_count_blocks.append(str(adjacent_register_count % max_register_count))

                            adjacent_register_count_blocks = f'\n    // {" " * 77} // ^^^^ {" + ".join(adjacent_register_count_blocks)}'

                        value_addresses[-1] += f'{" " * (84 - len(value_addresses[-1]))} // {adjacent_register_count:>4} {"adjacent register" + ("s" if adjacent_register_count > 1 else ""):<18} // {repeat("+", adjacent_register_count)}{adjacent_register_count_blocks}'
                        adjacent_register_count = 0

                        value_addresses += unconfirmed_gap_filler_addresses
                        value_addresses.append(f'    // {("=^" * 38 + "=") if len(unconfirmed_gap_filler_addresses) > 0 else ("=" * 77)} // {start_address_gap:>4} {"register" + ("s gap" if start_address_gap > 1 else " gap"):<18} // {repeat("-", start_address_gap)}')
                        unconfirmed_gap_filler_addresses = []

                adjacent_register_count += register_count

                last_start_address = start_address
                last_register_count = register_count

                register_type = value.get('register_type', spec['register_type'])
                read_block = read_blocks[-1] if len(read_blocks) > 0 else None

                is_adjacent = read_block != None \
                              and register_type == read_block['register_type'] \
                              and start_address >= read_block['start_address'] \
                              and start_address <= read_block['adjacent_end_address']

                if value['value_id'] == 'VALUE_ID_GAP_FILLER':
                    if is_adjacent:
                        read_block['adjacent_end_address'] = max(read_block['adjacent_end_address'], start_address + register_count)
                elif is_adjacent and start_address + register_count - read_block['start_address'] <= max_register_count:
                    read_block['adjacent_end_address'] = max(read_block['adjacent_end_address'], start_address + register_count)
                    read_block['register_count'] = max(read_block['register_count'], start_address + register_count - read_block['start_address'])
                else:
                    read_blocks.append({
                        'register_type': register_type,
                        'start_address': start_address,
                        'adjacent_end_address': start_address + register_count,
                        'register_count': register_count,
                        'specs_length': 0,
                    })

            value['_address_name'] = address_name

            if value['value_id'] == 'VALUE_ID_GAP_FILLER':
                value_addresses.append(f'    // [{address_name.replace(" ", "")}] = {start_address} /* {register_count} */')
                value_addresses[-1] += f'{" " * (84 - len(value_addresses[-1]))} //      confirmed'
                continue

            value_addresses.append(f'    {address_name.replace(" ", "")} = {start_address} /* {register_count} */,')

            if len(read_blocks) == 0:
                print(f'Error: Virtual value {spec_name.space} / {value["name"]} has no non-virtual value before it')
                sys.exit(1)

            read_blocks[-1]['specs_length'] += 1

            scale_factor = value.get('scale_factor', 1.0)

            if isinstance(scale_factor, float):
                scale_factor = f'{scale_factor}f'

            offset = f'{value.get("offset", 0.0)}f'
            transform_index = value_transforms.setdefault((offset, scale_factor), len(value_transforms))

            if transform_index > VALUE_TRANSFORM_INDEX_MAX:
                print('Error: Too many different offset and scale factor combinations for uint8_t transform indices')
                sys.exit(1)

            value_specs.append('    {\n'
                              f'        {spec_name.camel}Address::{address_name.replace(" ", "")},\n'
                              f'        ModbusRegisterType::{value.get("register_type", spec["register_type"])},\n'
                              f'        ModbusValueType::{value.get("value_type", "None")},\n'
                              f'        {"true" if value.get("drop_sign", False) else "false"},\n'
                              f'        {transform_index}, // offset: {offset}, scale factor: {scale_factor}\n'
                               '    },')

            if value['value_id'] == 'VALUE_ID_META':
                value_index.append('    VALUE_INDEX_META,')
                value_index_is_identity = False
            elif value['value_id'] == 'VALUE_ID_DEBUG':
                value_index.append('    VALUE_INDEX_DEBUG,')
                value_index_is_identity = False
            else:
                if value['value_id'] in value_ids_raw:
                    print(f'Error: Value {spec_name.space} / {value["name"]} has duplicate ID {value["value_id"]}')
                    sys.exit(1)

                value_ids_raw.append(value['value_id'])
                value_ids.append(f'    MeterValueID::{value["value_id"]},')
                value_index.append(f'    {current_index},')
                current_index += 1

            if re.match(r'VoltagePV\d+', value['value_id']) != None:
                pv_voltage_values.append(value)
            elif re.match(r'CurrentPV\d+Export', value['value_id']) != None:
                pv_current_values.append(value)
            elif re.match(r'PowerPV\d+Export', value['value_id']) != None:
                pv_power_values.append(value)

        if adjacent_register_count > 0:
            if adjacent_register_count <= max_register_count:
                adjacent_register_count_blocks = ''
            else:
                adjacent_register_count_blocks = [str(max_register_count)] * (adjacent_register_count // max_register_count)

                if adjacent_register_count % max_register_count != 0:
                    adjacent_register_count_blocks.append(str(adjacent_register_count % max_register_count))

                adjacent_register_count_blocks = f'\n    // {" " * 77} // ^^^^ {" + ".join(adjacent_register_count_blocks)}'

            value_addresses[-1] += f'{" " * (84 - len(value_addresses[-1]))} // {adjacent_register_count:>4} {"adjacent register" + ("s" if adjacent_register_count > 1 else ""):<18} // {repeat("+", adjacent_register_count)}{adjacent_register_count_blocks}'

        value_addresses += unconfirmed_gap_filler_addresses

        specs_h.append(f'namespace {spec_name.camel}Address {{\n\n'
                       f'enum {{\n{"\n".join(value_addresses)}\n}};\n\n'
                        '}')

        specs_h.append(f'extern const MeterModbusTCP::TableSpec {spec_name.under}_table;')

        specs_cpp.append(f'static const MeterModbusTCP::ValueSpec {spec_name.under}_specs[] = {{\n{"\n".join(value_specs)}\n}};')

        specs_cpp.append(f'static const MeterModbusTCP::ReadBlock {spec_name.under}_blocks[] = {{\n'
                         f'{"\n".join(["    {{{0}, {1}}},".format(read_block["register_count"], read_block["specs_length"]) for read_block in read_blocks])}\n}};')

        if len(value_ids) > 0:
            specs_cpp.append(f'static const MeterValueID {spec_name.under}_ids[] = {{\n{"\n".join(value_ids)}\n}};')

        if not value_index_is_identity:
            specs_cpp.append(f'static const uint8_t {spec_name.under}_index[] = {{\n{"\n".join(value_index)}\n}};')

        specs_cpp.append(f'extern const MeterModbusTCP::TableSpec {spec_name.under}_table = {{\n'
                         f'    {spec_name.under}_specs,\n'
                          '    value_transforms,\n'
                         f'    {spec_name.under}_blocks,\r')

        if len(value_ids) > 0:
            specs_cpp.append(f'    {spec_name.under}_ids,\r')
        else:
            specs_cpp.append('    nullptr, // no IDs\r')

        if value_index_is_identity:
            specs_cpp.append('    nullptr, // identity mapping\r')
        else:
            specs_cpp.append(f'    {spec_name.under}_index,\r')

        specs_cpp.append(f'    ARRAY_SIZE({spec_name.under}_blocks),\r')

        if len(value_ids) > 0:
            specs_cpp.append(f'    ARRAY_SIZE({spec_name.under}_ids),\r')
        else:
            specs_cpp.append('    0, // no IDs\r')

        specs_cpp.append(f'    MeterModbusTCPVariantID::{spec_name.camel},\n'
                         f'    MeterLocation::{spec['fixed_location']},\n'
                         f'    {f32_negative_max_as_nan},\n'
                          '};')

for table_id, value in virtual_meters.items():
    specs_h.append(f'const MeterModbusTCP::TableSpec *get_{table_id.under}_table(uint32_t slot, {table_id.camel}VirtualMeter virtual_meter);')

    specs_cpp.append(f'const MeterModbusTCP::TableSpec *get_{table_id.under}_table(uint32_t slot, {table_id.camel}VirtualMeter virtual_meter)\n'
                      '{\n'
                      '    switch (virtual_meter) {\n'
                     f'    case {table_id.camel}VirtualMeter::None:\n'
                     f'        logger.printfln_meter("No {table_id.space} Virtual Meter selected");\n'
                      '        return nullptr;')

    for virtual_meter_spec_name_fixed_location in value:
        virtual_meter, spec_name, _ = virtual_meter_spec_name_fixed_location

        specs_cpp.append(f'    case {table_id.camel}VirtualMeter::{virtual_meter.camel}:\n'
                         f'        return &{spec_name.under}_table;')

    specs_cpp.append(f'    default:\n'
                     f'        logger.printfln_meter("Unknown {table_id.space} Virtual Meter: %u", static_cast<uint8_t>(virtual_meter));\n'
                      '        return nullptr;\n'
                      '    }\n'
                      '}')

specs_ts.append('export function get_virtual_meter_items(table_id: number) {\n'
                '    let virtual_meter_items: [string, string][] = [];\n\n'
                '    switch (table_id) {\r')

for table_id, value in virtual_meters.items():
    if len(value) == 1 and value[0][0] == None:
        continue

    specs_ts.append(f'    case MeterModbusTCPTableID.{table_id.camel}:\n'
                     '        virtual_meter_items = [\r')

    for virtual_meter_spec_name_fixed_location in value:
        virtual_meter, _, _ = virtual_meter_spec_name_fixed_location

        specs_ts.append(f'            [{table_id.camel}VirtualMeter.{virtual_meter.camel}.toString(), __("meters_modbus_tcp.content.virtual_meter_{virtual_meter.under}")],\r')

    specs_ts.append('        ];\n'
                    '\n'
                    '        break;')

specs_ts[-1] += '\r'
specs_ts.append('    }\n\n'
                '    return virtual_meter_items;\n'
                '}')

specs_ts.append('export function get_fixed_location(table_id: number, virtual_meter: number) {\n'
                '    switch (table_id) {\r')

for table_id, value in virtual_meters.items():
    if len(value) > 1 or value[0][0] != None:
        specs_ts.append(f'    case MeterModbusTCPTableID.{table_id.camel}:\n'
                         '        switch (virtual_meter) {\r')

        for virtual_meter_spec_name_fixed_location in value:
            virtual_meter, _, fixed_location = virtual_meter_spec_name_fixed_location

            specs_ts.append(f'            case {table_id.camel}VirtualMeter.{virtual_meter.camel}: return MeterLocation.{fixed_location};\r')

        specs_ts.append('        }\n'
                        '\n'
                        '        return MeterLocation.Unknown;')
    else:
        specs_ts.append(f'    case MeterModbusTCPTableID.{table_id.camel}:\n'
                        f'        return MeterLocation.{value[0][2]};')

specs_ts[-1] += '\r'
specs_ts.append('    }\n\n'
                '    return undefined;\n'
                '}')

ts  = '// WARNING: This file is generated.\n\n'
ts += 'import { __ } from "../../../ts/translation";\n'
ts += 'import { MeterModbusTCPTableID } from "./meter_modbus_tcp_table_id.enum";\n'
ts += 'import { MeterLocation } from "../../meters/generated/meter_location.enum";\n'
ts += '\n'.join([f'import {{ {table_id.camel}VirtualMeter }} from "./{table_id.under}_virtual_meter.enum";' for table_id, value in virtual_meters.items() if len(value) > 1 or value[0][0] != None]) + '\n\n'
ts += 'export const enum DefaultDeviceAddress {\n'
ts += '\n'.join([f'    {util.FlavoredName(name).get().camel} = {value},' for name, value in default_device_addresses]) + '\n'
ts += '}\n\n'
ts += 'export function get_default_device_address(table_id: number)\n'
ts += '{\n'
ts += '    switch (table_id) {\n'
ts += '\n'.join([f'    case MeterModbusTCPTableID.{util.FlavoredName(name).get().camel}: return DefaultDeviceAddress.{util.FlavoredName(name).get().camel};' for name, value in default_device_addresses]) + '\n'
ts += '    default: return undefined;\n'
ts += '    }\n'
ts += '}\n\n'
ts += 'type TableConfigNone = [\n'
ts += '    MeterModbusTCPTableID.None,\n'
ts += '    {},\n'
ts += '];\n\n'
ts += 'export type Register = {\n'
ts += '    rtype: number; // ModbusRegisterType\n'
ts += '    addr: number;\n'
ts += '    vtype: number; // ModbusValueType\n'
ts += '    off: number;\n'
ts += '    scale: number;\n'
ts += '    id: number; // MeterValueID\n'
ts += '};\n\n'
ts += 'export type TableConfigCustom = [\n'
ts += '    MeterModbusTCPTableID.Custom,\n'
ts += '    {\n'
ts += '        device_address: number;\n'
ts += '        register_address_mode: number; // ModbusRegisterAddressMode\n'
ts += '        registers: Register[];\n'
ts += '    },\n'
ts += '];\n\n'
ts += '\n'.join(table_typedefs) + '\n'
ts += 'export type TableConfig = TableConfigNone |\n'
ts += '                          TableConfigCustom |\n'
ts += '                          ' + ' |\n                          '.join(table_typenames) + ';\n\n'
ts += 'export function new_table_config(table: MeterModbusTCPTableID): TableConfig {\n'
ts += '    switch (table) {\n'
ts += '    case MeterModbusTCPTableID.Custom:\n'
ts += '        return [MeterModbusTCPTableID.Custom, {device_address: 1, register_address_mode: null, registers: []}];\n\n'
ts += '\n'.join(table_news) + '\n'
ts += '    default:\n'
ts += '        return [MeterModbusTCPTableID.None, null];\n'
ts += '    }\n'
ts += '}\n\n'
ts += '\n\n'.join(specs_ts).replace('\r\n', '') + '\n'

util.write_generated_file('../../../web/src/modules/meters_modbus_tcp/generated/meter_modbus_tcp_specs.ts', ts)

h  = '// WARNING: This file is generated.\n\n'
h += '#pragma once\n\n'
h += '#include "config.h"\n'
h += '#include "../meter_modbus_tcp.h"\n'
h += '#include "meter_modbus_tcp_table_id.enum.h"\n\n'
h += '#define VALUE_INDEX_META    0xFEu\n'
h += '#define VALUE_INDEX_DEBUG   0xFDu\n'
h += '#define VALUE_INDEX_CUT_OFF VALUE_INDEX_DEBUG\n\n'
h += '#define VALUE_TRANSFORM_INDEX_IDENTITY 0u\n\n'
h += f'#define START_ADDRESS_VIRTUAL_BASE {START_ADDRESS_VIRTUAL_BASE}\n\n'
h += 'void get_meter_modbus_tcp_table_prototypes(std::vector<ConfUnionPrototype<MeterModbusTCPTableID>> *table_prototypes);\n\n'
h += '\n\n'.join(specs_h).replace('\r\n', '') + '\n'

util.write_generated_file('generated/meter_modbus_tcp_specs.h', h)

cpp  = '// WARNING: This file is generated.\n\n'
cpp += '#define EVENT_LOG_PREFIX "meters_mbtcp"\n'
cpp += '#define TRACE_LOG_PREFIX nullptr\n\n'
cpp += '#include "meter_modbus_tcp_specs.h"\n\n'
cpp += '#include "event_log_prefix.h"\n'
cpp += '#include "module_dependencies.h"\n'
cpp += '#include "meter_modbus_tcp_virtual_meter_enums.h"\n\n'
cpp += '#include "gcc_warnings.h"\n\n'
cpp += 'void get_meter_modbus_tcp_table_prototypes(std::vector<ConfUnionPrototype<MeterModbusTCPTableID>> *table_prototypes)\n'
cpp += '{'
cpp += '\n'.join(table_prototypes).rstrip() + '\n'
cpp += '}\n\n'
cpp += 'static const MeterModbusTCP::ValueTransform value_transforms[] = {\n'
cpp += '\n'.join([f'    {{{offset}, {scale_factor}}},' for offset, scale_factor in sorted(value_transforms, key=value_transforms.get)]) + '\n'
cpp += '};\n\n'
cpp += '\n\n'.join(specs_cpp).replace('\r\n', '') + '\n'

util.write_generated_file('generated/meter_modbus_tcp_specs.cpp', cpp)

virtual_meter_enum_h  = '// WARNING: This file is generated.\n\n'
virtual_meter_enum_h += '#pragma once\n\n'
virtual_meter_enum_h += '\n'.join([f'#include "{table_id.under}_virtual_meter.enum.h"' for table_id, value in virtual_meters.items() if len(value) > 1 or value[0][0] != None]) + '\n'

util.write_generated_file('generated/meter_modbus_tcp_virtual_meter_enums.h', virtual_meter_enum_h)

virtual_meter_union_inc  = '// WARNING: This file is generated.\n\n'
virtual_meter_union_inc += 'union {\n'
virtual_meter_union_inc += '\n'.join([f'    {table_id.camel}VirtualMeter {table_id.under};' for table_id, value in virtual_meters.items() if len(value) > 1 or value[0][0] != None]) + '\n'
virtual_meter_union_inc += '} virtual_meter;'

util.write_generated_file('generated/meter_modbus_tcp_virtual_meter_union.inc', virtual_meter_union_inc)

parse_structs_inc = '// WARNING: This file is generated.\n'
parse_declarations_inc = '// WARNING: This file is generated.\n\n'
parse_lookup_inc = '// WARNING: This file is generated.\n\n'
parse_lookup_width = max([len(f'{{&{spec_name.under}_table,') for spec_name in calculations])

parse_functions_cpp  = '// WARNING: This file is generated.\n\n'
parse_functions_cpp += '#include "meter_modbus_tcp_specs.h"\n\n'
parse_functions_cpp += '#include "tools/float.h"\n\n'
parse_functions_cpp += '#include "gcc_warnings.h"\n'

for spec_name, values in calculations.items():
    parse_structs_inc += '\nstruct {'

    for value in values:
        parse_structs_inc += f'\n    // {value[0]["name"]}\n'

        for input_ in value[1]:
            parse_structs_inc += f'    float {input_["_address_name"].lower().replace(" ", "_")};\n'

    parse_structs_inc += f'}} {spec_name.under};\n'

    parse_declarations_inc += f'bool parse_{spec_name.under}(ParseContext *ctx);\n'

    parse_lookup_inc += f'{{&{spec_name.under}_table,'.ljust(parse_lookup_width) + f' &MeterModbusTCP::parse_{spec_name.under}}},\n'

    parse_functions_cpp += f'\nbool MeterModbusTCP::parse_{spec_name.under}(ParseContext *ctx)\n{{\n'
    parse_functions_cpp +=  '    switch (ctx->start_address) {\n'

    for v, value in enumerate(values):
        parse_functions_cpp += f'{"" if v == 0 else "\n"}    // {value[0]["name"]}\n'

        for input_ in value[1]:
            parse_functions_cpp += f'    case {spec_name.camel}Address::{input_["_address_name"].replace(" ", "")}:\n'
            parse_functions_cpp += f'        {spec_name.under}.{input_["_address_name"].lower().replace(" ", "_")} = ctx->value;\n'
            parse_functions_cpp +=  '        break;\n\n'

        if value[0]['value_id'] == 'VoltagePVAvg':
            parse_functions_cpp += f'    case {spec_name.camel}Address::{value[0]["_address_name"].replace(" ", "")}: {{\n'
            parse_functions_cpp += '            float voltage_sum = 0.0f;\n'
            parse_functions_cpp += '            float voltage_count = 0.0f;\n'

            for input__ in value[1]:
                parse_functions_cpp += f'\n            if (!is_exactly_zero({spec_name.under}.{input__["_address_name"].lower().replace(" ", "_")})) {{\n'
                parse_functions_cpp += f'                voltage_sum += {spec_name.under}.{input__["_address_name"].lower().replace(" ", "_")};\n'
                parse_functions_cpp +=  '                ++voltage_count;\n'
                parse_functions_cpp +=  '            }\n'

            parse_functions_cpp += '\n            ctx->value = voltage_count > 0.0f ? voltage_sum / voltage_count : 0.0f;\n'
            parse_functions_cpp += '        }\n\n'
        elif value[0]['value_id'] == 'CurrentPVSumExport':
            parse_functions_cpp += f'    case {spec_name.camel}Address::{value[0]["_address_name"].replace(" ", "")}: {{\n'
            parse_functions_cpp += '            float current_sum = 0.0f;\n\n'

            for input__ in value[1]:
                parse_functions_cpp += f'            current_sum += {spec_name.under}.{input__["_address_name"].lower().replace(" ", "_")};\n'

            parse_functions_cpp += '\n            ctx->value = current_sum;\n'
            parse_functions_cpp += '        }\n\n'
        elif value[0]['value_id'] == 'PowerPVSumExport':
            parse_functions_cpp += f'    case {spec_name.camel}Address::{value[0]["_address_name"].replace(" ", "")}: {{\n'
            parse_functions_cpp += '            float power_sum = 0.0f;\n\n'

            for input__ in value[1]:
                parse_functions_cpp += f'            power_sum += {spec_name.under}.{input__["_address_name"].lower().replace(" ", "_")};\n'

            parse_functions_cpp += '\n            ctx->value = power_sum;\n'
            parse_functions_cpp += '        }\n\n'
        else:
            parse_functions_cpp += f'    case {spec_name.camel}Address::{value[0]["_address_name"].replace(" ", "")}:\n'

        parse_functions_cpp += '        break;\n'

    parse_functions_cpp += '\n    default:\n'
    parse_functions_cpp +=   '        break;\n'
    parse_functions_cpp +=   '    }\n'
    parse_functions_cpp += '\n    return true;\n'
    parse_functions_cpp += '}\n'

util.write_generated_file('generated/meter_modbus_tcp_parse_structs.inc', parse_structs_inc)
util.write_generated_file('generated/meter_modbus_tcp_parse_declarations.inc', parse_declarations_inc)
util.write_generated_file('generated/meter_modbus_tcp_parse_lookup.inc', parse_lookup_inc)
util.write_generated_file('generated/meter_modbus_tcp_parse_functions.cpp', parse_functions_cpp)

table_ids_items_rpl = ', '.join([f'[MeterModbusTCPTableID.{table_id.camel}.toString(), __("meters_modbus_tcp.content.table_{table_id.under}")]' for table_id in table_ids])

util.write_generated_file('../../../web/src/modules/meters_modbus_tcp/generated/meter_modbus_tcp_specific_table_ids_items.rpl', table_ids_items_rpl)

table_ids_condition_rpl = ' || '.join([f'config[1].table[0] == MeterModbusTCPTableID.{table_id.camel}' for table_id in table_ids])

util.write_generated_file('../../../web/src/modules/meters_modbus_tcp/generated/meter_modbus_tcp_specific_table_ids_condition.rpl', table_ids_condition_rpl)

for lang in translation_tables:
    tfutil.specialize_template(f'../../../web/src/modules/meters_modbus_tcp/translation_{lang}.tsx.template', f'../../../web/src/modules/meters_modbus_tcp/translation_{lang}.tsx', {
        '{{{tables}}}': ',\n            '.join(translation_tables[lang]),
    })

table_lookup_cases_inc  = '// WARNING: This file is generated.\n\n'
table_lookup_cases_inc +='\n'.join(table_lookup_cases)

util.write_generated_file('generated/meter_modbus_tcp_table_lookup_cases.inc', table_lookup_cases_inc)
