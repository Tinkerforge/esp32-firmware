display_names = [
    ('Growatt Hybrid Inverter', {
        'en': 'Growatt hybrid inverter',
        'de': 'Growatt Hybrid-Wechselrichter',
    }),
]

table_prototypes = [
    ('Growatt Hybrid Inverter', [
        'device_address',
        {
            'name': 'force_charge_rate',
            'type': 'Uint8',
            'min': 1,
            'max': 100,
            'default': 100,  # %
            'unit': '%',
            'label': {
                'en': 'Force charge rate',
                'de': 'Erzwungene Laderate',
            },
        },
        {
            'name': 'force_discharge_rate',
            'type': 'Uint8',
            'min': 1,
            'max': 100,
            'default': 100,  # %
            'unit': '%',
            'label': {
                'en': 'Force discharge rate',
                'de': 'Erzwungene Entladerate',
            },
        },
    ]),
]

warnings = []

default_device_addresses = [
    ('Growatt Hybrid Inverter', 1),
]

repeat_intervals = [
    ('Growatt Hybrid Inverter', 60),  # Growatt has no watchdog, but the repeat is for the robustness of the battery control
]

variants = []

specs = [
    {
        'group': 'Growatt Hybrid Inverter',
        'mode': 'Block',
        'register_blocks': [
            {
                'description': 'Discharge Power Rate [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3036,
                'values': [
                    1,  # minimum
                ],
            },
            {
                'description': 'Charge/Discharge Mode, Start/End Time',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3038,
                'values': [
                    32768, 5947,  # load first
                ],
            },
            {
                'description': 'Charge Power Rate [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3047,
                'values': [
                    1,  # minimum
                ],
            },
            {
                'description': 'AC charge',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3049,
                'values': [
                    0,  # disable
                ],
            },
        ],
    },
    {
        'group': 'Growatt Hybrid Inverter',
        'mode': 'Normal',
        'register_blocks': [
            {
                'description': 'Discharge Power Rate [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3036,
                'values': [
                    100,  # maximum
                ],
            },
            {
                'description': 'Charge/Discharge Mode, Start/End Time',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3038,
                'values': [
                    32768, 5947,  # load first
                ],
            },
            {
                'description': 'Charge Power Rate [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3047,
                'values': [
                    100,  # maximum
                ],
            },
            {
                'description': 'AC Charge',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3049,
                'values': [
                    0,  # disable
                ],
            },
        ],
    },
    {
        'group': 'Growatt Hybrid Inverter',
        'mode': 'Block Discharge',
        'register_blocks': [
            {
                'description': 'Discharge Power Rate [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3036,
                'values': [
                    1,  # minimum
                ],
            },
            {
                'description': 'Charge/Discharge Mode, Start/End Time',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3038,
                'values': [
                    32768, 5947,  # load first
                ],
            },
            {
                'description': 'Charge Power Rate [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3047,
                'values': [
                    100,  # maximum
                ],
            },
            {
                'description': 'AC Charge',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3049,
                'values': [
                    0,  # disable
                ],
            },
        ],
    },
    {
        'group': 'Growatt Hybrid Inverter',
        'mode': 'Force Charge',
        'register_blocks': [
            {
                'description': 'Discharge Power Rate [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3036,
                'values': [
                    1,  # minimum
                ],
            },
            {
                'description': 'Charge/Discharge Mode, Start/End Time',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3038,
                'values': [
                    40960, 5947,  # battery first
                ],
            },
            {
                'description': 'Charge Power Rate [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3047,
                'values': [
                    'force_charge_rate',
                ],
            },
            {
                'description': 'AC Charge',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3049,
                'values': [
                    1,  # enable
                ],
            },
        ],
    },
    {
        'group': 'Growatt Hybrid Inverter',
        'mode': 'Block Charge',
        'register_blocks': [
            {
                'description': 'Discharge Power Rate [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3036,
                'values': [
                    100,  # maximum
                ],
            },
            {
                'description': 'Charge/Discharge Mode, Start/End Time',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3038,
                'values': [
                    32768, 5947,  # load first
                ],
            },
            {
                'description': 'Charge Power Rate [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3047,
                'values': [
                    1,  # minimum
                ],
            },
            {
                'description': 'AC Charge',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3049,
                'values': [
                    0,  # disable
                ],
            },
        ],
    },
    {
        'group': 'Growatt Hybrid Inverter',
        'mode': 'Force Discharge',
        'register_blocks': [
            {
                'description': 'Discharge Power Rate [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3036,
                'values': [
                    'force_discharge_rate',
                ],
            },
            {
                'description': 'Charge/Discharge Mode, Start/End Time',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3038,
                'values': [
                    49152, 5947,  # grid first
                ],
            },
            {
                'description': 'Charge Power Rate [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3047,
                'values': [
                    1,  # minimum
                ],
            },
            {
                'description': 'AC Charge',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 3049,
                'values': [
                    0,  # disable
                ],
            },
        ],
    },
]
