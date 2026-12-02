# Fronius GEN24 Plus abuses MPPT 3 and 4 of SunSpec model 160 to report battery information
# Fronius Verto Plus abuses MPPT 4 and 5 of SunSpec model 160 to report battery information

from copy import deepcopy

display_names = [
    ('Fronius GEN24 Plus', {
        'en': 'Fronius GEN24 Plus',
        'de': 'Fronius GEN24 Plus',
    }),
    ('Fronius Verto Plus', {
        'en': 'Fronius Verto Plus',
        'de': 'Fronius Verto Plus',
    }),
]

table_prototypes = [
    ('Fronius GEN24 Plus', ['device_address', 'virtual_meter']),
    ('Fronius Verto Plus', ['device_address', 'virtual_meter']),
]

table_lookup_extras = [
    ('Fronius GEN24 Plus', 'reset_table_on_connect = true;'),
    ('Fronius Verto Plus', 'reset_table_on_connect = true;'),
]

default_device_addresses = [
    ('Fronius GEN24 Plus', 1),
    ('Fronius Verto Plus', 1),
]

battery_values_virtual = [
    {
        'name': 'Battery Current [A]',
        'value_id': 'CurrentDCChaDisDiff',
        'start_number': 'START_NUMBER_VIRTUAL',
    },
    {
        'name': 'Battery Voltage [V]',
        'value_id': 'VoltageDC',
        'start_number': 'START_NUMBER_VIRTUAL',
    },
    {
        'name': 'Battery Power [W]',
        'value_id': 'PowerDCChaDisDiff',
        'start_number': 'START_NUMBER_VIRTUAL',
    },
    {
        'name': 'Battery State Of Charge [%]',
        'value_id': 'StateOfCharge',
        'start_number': 'START_NUMBER_VIRTUAL',
    },
    {
        'name': 'Battery Charge Energy [kWh]',
        'value_id': 'EnergyDCCharge',
        'start_number': 'START_NUMBER_VIRTUAL',
    },
    {
        'name': 'Battery Discharge Energy [kWh]',
        'value_id': 'EnergyDCDischarge',
        'start_number': 'START_NUMBER_VIRTUAL',
    },
]

battery_integer_values_gen24 = [
    {
        'name': 'DCA_SF: Current Scale Factor | DCA_SF',
        'value_id': 'VALUE_ID_META',
        'start_number': 40256,
        'value_type': 'S16',  # SunSpec: sunssf
    },
    {
        'name': 'DCV_SF: Voltage Scale Factor | DCV_SF',
        'value_id': 'VALUE_ID_META',
        'start_number': 40257,
        'value_type': 'S16',  # SunSpec: sunssf
    },
    {
        'name': 'DCW_SF: Power Scale Factor | DCW_SF',
        'value_id': 'VALUE_ID_META',
        'start_number': 40258,
        'value_type': 'S16',  # SunSpec: sunssf
    },
    {
        'name': 'DCWH_SF: Energy Scale Factor | DCWH_SF',
        'value_id': 'VALUE_ID_META',
        'start_number': 40259,
        'value_type': 'S16',  # SunSpec: sunssf
    },
    {
        'name': 'module/3/DCA: DC Charge Current [A] | Charge DCA',
        'value_id': 'VALUE_ID_META',
        'start_number': 40313,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'module/3/DCV: DC Charge Voltage [V] | Charge DCV',
        'value_id': 'VALUE_ID_META',
        'start_number': 40314,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'module/3/DCW: DC Charge Power [W] | Charge DCW',
        'value_id': 'VALUE_ID_META',
        'start_number': 40315,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'module/3/DCWH: Lifetime Charge Energy [0.001 kWh] | Charge DCWH',
        'value_id': 'VALUE_ID_META',
        'start_number': 40316,
        'value_type': 'U32BE',  # SunSpec: acc32
        'scale_factor': 0.001,
    },
    {
        'name': 'module/4/DCA: DC Discharge Current [A] | Discharge DCA',
        'value_id': 'VALUE_ID_META',
        'start_number': 40333,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'module/4/DCV: DC Discharge Voltage [V] | Discharge DCV',
        'value_id': 'VALUE_ID_META',
        'start_number': 40334,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'module/4/DCW: DC Discharge Power [W] | Discharge DCW',
        'value_id': 'VALUE_ID_META',
        'start_number': 40335,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'module/4/DCWH: Lifetime Discharge Energy [0.001 kWh] | Discharge DCWH',
        'value_id': 'VALUE_ID_META',
        'start_number': 40336,
        'value_type': 'U32BE',  # SunSpec: acc32
        'scale_factor': 0.001,
    },
    {
        'name': 'ChaState: Currently available energy as a percent of the capacity rating [%] | ChaState',
        'value_id': 'VALUE_ID_META',
        'start_number': 40352,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'ChaState_SF: Scale factor for available energy percent | ChaState_SF',
        'value_id': 'VALUE_ID_META',
        'start_number': 40366,
        'value_type': 'S16',  # SunSpec: sunssf
    },
] + battery_values_virtual

battery_integer_values_verto = [
    {
        'name': 'DCA_SF: Current Scale Factor | DCA_SF',
        'value_id': 'VALUE_ID_META',
        'start_number': 40256,
        'value_type': 'S16',  # SunSpec: sunssf
    },
    {
        'name': 'DCV_SF: Voltage Scale Factor | DCV_SF',
        'value_id': 'VALUE_ID_META',
        'start_number': 40257,
        'value_type': 'S16',  # SunSpec: sunssf
    },
    {
        'name': 'DCW_SF: Power Scale Factor | DCW_SF',
        'value_id': 'VALUE_ID_META',
        'start_number': 40258,
        'value_type': 'S16',  # SunSpec: sunssf
    },
    {
        'name': 'DCWH_SF: Energy Scale Factor | DCWH_SF',
        'value_id': 'VALUE_ID_META',
        'start_number': 40259,
        'value_type': 'S16',  # SunSpec: sunssf
    },
    {
        'name': 'module/4/DCA: DC Charge Current [A] | Charge DCA',
        'value_id': 'VALUE_ID_META',
        'start_number': 40333,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'module/4/DCV: DC Charge Voltage [V] | Charge DCV',
        'value_id': 'VALUE_ID_META',
        'start_number': 40334,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'module/4/DCW: DC Charge Power [W] | Charge DCW',
        'value_id': 'VALUE_ID_META',
        'start_number': 40335,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'module/4/DCWH: Lifetime Charge Energy [0.001 kWh] | Charge DCWH',
        'value_id': 'VALUE_ID_META',
        'start_number': 40336,
        'value_type': 'U32BE',  # SunSpec: acc32
        'scale_factor': 0.001,
    },
    {
        'name': 'module/5/DCA: DC Discharge Current [A] | Discharge DCA',
        'value_id': 'VALUE_ID_META',
        'start_number': 40353,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'module/5/DCV: DC Discharge Voltage [V] | Discharge DCV',
        'value_id': 'VALUE_ID_META',
        'start_number': 40354,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'module/5/DCW: DC Discharge Power [W] | Discharge DCW',
        'value_id': 'VALUE_ID_META',
        'start_number': 40355,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'module/5/DCWH: Lifetime Discharge Energy [0.001 kWh] | Discharge DCWH',
        'value_id': 'VALUE_ID_META',
        'start_number': 40356,
        'value_type': 'U32BE',  # SunSpec: acc32
        'scale_factor': 0.001,
    },
    {
        'name': 'ChaState: Currently available energy as a percent of the capacity rating [%] | ChaState',
        'value_id': 'VALUE_ID_META',
        'start_number': 40372,
        'value_type': 'U16',  # SunSpec: uint16
    },
    {
        'name': 'ChaState_SF: Scale factor for available energy percent | ChaState_SF',
        'value_id': 'VALUE_ID_META',
        'start_number': 40386,
        'value_type': 'S16',  # SunSpec: sunssf
    },
] + battery_values_virtual


def make_battery_values(battery_integer_values, start_number_offset):
    battery_values = deepcopy(battery_integer_values)

    for battery_value in battery_values:
        if battery_value['start_number'] != 'START_NUMBER_VIRTUAL':
            battery_value['start_number'] += start_number_offset

    return battery_values


specs = [
    {
        'name': 'Fronius GEN24 Plus Battery Type',
        'table_id': 'Fronius GEN24 Plus',
        'selection': 'primary',
        'virtual_meter': 'Battery',
        'fixed_location': 'Battery',
        'register_type': 'HoldingRegister',
        'values': [
            {
                'name': 'Md: Device | Device Model',
                'value_id': 'VALUE_ID_META',
                'start_number': 40021,
                'value_type': 'U16',
            },
            {
                'name': 'ID: SunSpec Model ID or VArMaxPct: Reactive power in percent of VArMax | Integer Model ID or Float VArMaxPct',
                'value_id': 'VALUE_ID_META',
                'start_number': 40254,
                'value_type': 'U16',
            },
            {
                'name': 'L: SunSpec Model Length or VArAvalPct: Reactive power in percent of VArAval | Integer Model Length or Float VArAvalPct',
                'value_id': 'VALUE_ID_META',
                'start_number': 40255,
                'value_type': 'U16',
            },
            {
                'name': 'module/1/ID: Input ID or ID: SunSpec Model ID | Integer Input1 ID or Float Model ID',
                'value_id': 'VALUE_ID_META',
                'start_number': 40264,
                'value_type': 'U16',
            },
            {
                'name': 'module/1/IDStr: Input ID String or L: SunSpec Model Length | Integer Input1 ID String or Float Model Length',
                'value_id': 'VALUE_ID_META',
                'start_number': 40265,
                'value_type': 'U16',
            },
        ],
    },
    {
        'name': 'Fronius GEN24 Plus Battery Integer',
        'table_id': 'Fronius GEN24 Plus',
        'selection': 'secondary',
        'fixed_location': 'Battery',
        'register_type': 'HoldingRegister',
        'values': make_battery_values(battery_integer_values_gen24, 0),
    },
    {
        'name': 'Fronius GEN24 Plus Battery Float',
        'table_id': 'Fronius GEN24 Plus',
        'selection': 'secondary',
        'fixed_location': 'Battery',
        'register_type': 'HoldingRegister',
        'values': make_battery_values(battery_integer_values_gen24, 10),
    },
    {
        'name': 'Fronius Verto Plus Battery Type',
        'table_id': 'Fronius Verto Plus',
        'selection': 'primary',
        'virtual_meter': 'Battery',
        'fixed_location': 'Battery',
        'register_type': 'HoldingRegister',
        'values': [
            {
                'name': 'Md: Device | Device Model',
                'value_id': 'VALUE_ID_META',
                'start_number': 40021,
                'value_type': 'U16',
            },
            {
                'name': 'ID: SunSpec Model ID or VArMaxPct: Reactive power in percent of VArMax | Integer Model ID or Float VArMaxPct',
                'value_id': 'VALUE_ID_META',
                'start_number': 40254,
                'value_type': 'U16',
            },
            {
                'name': 'L: SunSpec Model Length or VArAvalPct: Reactive power in percent of VArAval | Integer Model Length or Float VArAvalPct',
                'value_id': 'VALUE_ID_META',
                'start_number': 40255,
                'value_type': 'U16',
            },
            {
                'name': 'module/1/ID: Input ID or ID: SunSpec Model ID | Integer Input1 ID or Float Model ID',
                'value_id': 'VALUE_ID_META',
                'start_number': 40264,
                'value_type': 'U16',
            },
            {
                'name': 'module/1/IDStr: Input ID String or L: SunSpec Model Length | Integer Input1 ID String or Float Model Length',
                'value_id': 'VALUE_ID_META',
                'start_number': 40265,
                'value_type': 'U16',
            },
        ],
    },
    {
        'name': 'Fronius Verto Plus Battery Integer',
        'table_id': 'Fronius Verto Plus',
        'selection': 'secondary',
        'fixed_location': 'Battery',
        'register_type': 'HoldingRegister',
        'values': make_battery_values(battery_integer_values_verto, 0),
    },
    {
        'name': 'Fronius Verto Plus Battery Float',
        'table_id': 'Fronius Verto Plus',
        'selection': 'secondary',
        'fixed_location': 'Battery',
        'register_type': 'HoldingRegister',
        'values': make_battery_values(battery_integer_values_verto, 10),
    },
]
