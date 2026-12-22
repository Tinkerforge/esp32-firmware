# FIXME: it would be better to use 43130/43131 instead of 43117/43118 to block
# charge/discharge because they have a dedicated "no limit" value so that the
# user would not need to specify the max_normal_dis/charge_current values. but
# during testing 43130/43131 did not have an effect.

display_names = [
    ('Solis Hybrid Inverter', {
        'en': 'Solis hybrid inverter',
        'de': 'Solis Hybrid-Wechselrichter',
    }),
]

table_prototypes = [
    ('Solis Hybrid Inverter', [
        'device_address',
        {
            'name': 'max_normal_charge_current',
            'type': 'Uint16',
            'default': 500,  # 0.1 A
            'unit': 'A',
            'digits': 1,
            'label': {
                'en': 'Maximum normal charge current',
                'de': 'Maximaler normaler Ladestrom',
            },
        },
        {
            'name': 'max_normal_discharge_current',
            'type': 'Uint16',
            'default': 500,  # 0.1 A
            'unit': 'A',
            'digits': 1,
            'label': {
                'en': 'Maximum normal discharge current',
                'de': 'Maximaler normaler Entladestrom',
            },
        },
        {
            'name': 'force_charge_power',
            'type': 'Uint16',
            'min': 0,
            'max': 30000,
            'default': 200,  # 0.01 kW
            'unit': 'kW',
            'digits': 2,
            'label': {
                'en': 'Force charge power',
                'de': 'Erzwungene Ladeleistung',
            },
        },
        {
            'name': 'force_discharge_power',
            'type': 'Uint16',
            'min': 0,
            'max': 30000,
            'default': 200,  # 0.01 kW
            'unit': 'kW',
            'digits': 2,
            'label': {
                'en': 'Force discharge power',
                'de': 'Erzwungene Entladeleistung',
            },
        },
    ]),
]

warnings = []

default_device_addresses = [
    ('Solis Hybrid Inverter', 1),
]

repeat_intervals = [
    ('Solis Hybrid Inverter', 60),  # Solis watchdog duration is 300 seconds
]

variants = []

specs = [
    {
        'group': 'Solis Hybrid Inverter',
        'mode': 'Block',
        'register_blocks': [
            {
                'description': 'Battery max charge current [0.1 A]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43117,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Battery max discharge current [0.1 A]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43118,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Remote control force battery charge/discharge',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43135,  # U16
                'values': [
                    0,  # off
                ],
            },
            {
                'description': 'Remote control force battery charge power [0.01 kW]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43136,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Remote control force battery discharge power [0.01 kW]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43129,  # U16
                'values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Solis Hybrid Inverter',
        'mode': 'Normal',
        'register_blocks': [
            {
                'description': 'Battery max charge current [0.1 A]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43117,  # U16
                'values': [
                    'max_normal_charge_current',
                ],
            },
            {
                'description': 'Battery max discharge current [0.1 A]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43118,  # U16
                'values': [
                    'max_normal_discharge_current',
                ],
            },
            {
                'description': 'Remote control force battery charge/discharge',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43135,  # U16
                'values': [
                    0,  # off
                ],
            },
            {
                'description': 'Remote control force battery charge power [0.01 kW]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43136,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Remote control force battery discharge power [0.01 kW]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43129,  # U16
                'values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Solis Hybrid Inverter',
        'mode': 'Block Discharge',
        'register_blocks': [
            {
                'description': 'Battery max charge current [0.1 A]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43117,  # U16
                'values': [
                    'max_normal_charge_current',
                ],
            },
            {
                'description': 'Battery max discharge current [0.1 A]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43118,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Remote control force battery charge/discharge',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43135,  # U16
                'values': [
                    0,  # off
                ],
            },
            {
                'description': 'Remote control force battery charge power [0.01 kW]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43136,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Remote control force battery discharge power [0.01 kW]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43129,  # U16
                'values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Solis Hybrid Inverter',
        'mode': 'Force Charge',
        'register_blocks': [
            {
                'description': 'Battery max charge current [0.1 A]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43117,  # U16
                'values': [
                    65535,  # don't limit force charge
                ],
            },
            {
                'description': 'Battery max discharge current [0.1 A]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43118,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Remote control force battery charge/discharge',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43135,  # U16
                'values': [
                    1,  # force charge
                ],
            },
            {
                'description': 'Remote control force battery charge power [0.01 kW]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43136,  # U16
                'values': [
                    'force_charge_power',
                ],
            },
            {
                'description': 'Remote control force battery discharge power [0.01 kW]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43129,  # U16
                'values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Solis Hybrid Inverter',
        'mode': 'Block Charge',
        'register_blocks': [
            {
                'description': 'Battery max charge current [0.1 A]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43117,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Battery max discharge current [0.1 A]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43118,  # U16
                'values': [
                    'max_normal_discharge_current',
                ],
            },
            {
                'description': 'Remote control force battery charge/discharge',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43135,  # U16
                'values': [
                    0,  # off
                ],
            },
            {
                'description': 'Remote control force battery charge power [0.01 kW]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43136,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Remote control force battery discharge power [0.01 kW]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43129,  # U16
                'values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Solis Hybrid Inverter',
        'mode': 'Force Discharge',
        'register_blocks': [
            {
                'description': 'Battery max charge current [0.1 A]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43117,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Battery max discharge current [0.1 A]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43118,  # U16
                'values': [
                    65535,  # don't limit force discharge
                ],
            },
            {
                'description': 'Remote control force battery charge/discharge',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43135,  # U16
                'values': [
                    2,  # force discharge
                ],
            },
            {
                'description': 'Remote control force battery charge power [0.01 kW]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43136,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Remote control force battery discharge power [0.01 kW]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 43129,  # U16
                'values': [
                    'force_discharge_power',
                ],
            },
        ],
    },
]
