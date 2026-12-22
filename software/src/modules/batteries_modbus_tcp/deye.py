display_names = [
    ('Deye Hybrid Inverter', {
        'en': 'Deye hybrid inverter',
        'de': 'Deye Hybrid-Wechselrichter',
    }),
]

table_prototypes = [
    ('Deye Hybrid Inverter', [
        'device_address',
        {
            'name': 'max_normal_charge_current',
            'type': 'Uint8',
            'min': 0,
            'max': 185,
            'default': 50,  # A
            'unit': 'A',
            'label': {
                'en': 'Maximum normal charge current',
                'de': 'Maximaler normaler Ladestrom',
            },
        },
        {
            'name': 'max_normal_discharge_current',
            'type': 'Uint8',
            'min': 0,
            'max': 185,
            'default': 50,  # A
            'unit': 'A',
            'label': {
                'en': 'Maximum normal discharge current',
                'de': 'Maximaler normaler Entladestrom',
            },
        },
        {
            'name': 'force_charge_current',
            'type': 'Uint8',
            'min': 0,
            'max': 185,
            'default': 25,  # A
            'unit': 'A',
            'label': {
                'en': 'Force charge current',
                'de': 'Erzwungener Ladestrom',
            },
        },
        {
            'name': 'force_discharge_current',
            'type': 'Uint8',
            'min': 0,
            'max': 185,
            'default': 25,  # A
            'unit': 'A',
            'label': {
                'en': 'Force discharge current',
                'de': 'Erzwungener Entladestrom',
            },
        },
    ]),
]

warnings = []

default_device_addresses = [
    ('Deye Hybrid Inverter', 1),
]

repeat_intervals = [
    ('Deye Hybrid Inverter', 60),  # Deye has no watchdog, but the repeat is for the robustness of the battery control
]

variants = []

specs = [
    {
        'group': 'Deye Hybrid Inverter',
        'mode': 'Block',
        'register_blocks': [
            {
                'description': 'Max charge current [A]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 108,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Max discharge current [A]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 109,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Target SOC [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 166,  # U16
                'values': [
                    10,
                    10,
                    10,
                    10,
                    10,
                    10,
                ],
            },
            {
                'description': 'Time points',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 148,  # U16
                'values': [
                    0,
                    2355,
                    2355,
                    2355,
                    2355,
                    2355,
                ],
            },
            {
                'description': 'Time points charge enable',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 172,  # U16
                'values': [
                    0,  # disable time points
                    0,
                    0,
                    0,
                    0,
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Deye Hybrid Inverter',
        'mode': 'Normal',
        'register_blocks': [
            {
                'description': 'Max charge current [A]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 108,  # U16
                'values': [
                    'max_normal_charge_current',
                ],
            },
            {
                'description': 'Max discharge current [A]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 109,  # U16
                'values': [
                    'max_normal_discharge_current',
                ],
            },
            {
                'description': 'Target SOC [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 166,  # U16
                'values': [
                    10,
                    10,
                    10,
                    10,
                    10,
                    10,
                ],
            },
            {
                'description': 'Time points',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 148,  # U16
                'values': [
                    0,
                    2355,
                    2355,
                    2355,
                    2355,
                    2355,
                ],
            },
            {
                'description': 'Time points charge enable',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 172,  # U16
                'values': [
                    0,  # disable time points
                    0,
                    0,
                    0,
                    0,
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Deye Hybrid Inverter',
        'mode': 'Block Discharge',
        'register_blocks': [
            {
                'description': 'Max charge current [A]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 108,  # U16
                'values': [
                    'max_normal_charge_current',
                ],
            },
            {
                'description': 'Max discharge current [A]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 109,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Target SOC [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 166,  # U16
                'values': [
                    10,
                    10,
                    10,
                    10,
                    10,
                    10,
                ],
            },
            {
                'description': 'Time points',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 148,  # U16
                'values': [
                    0,
                    2355,
                    2355,
                    2355,
                    2355,
                    2355,
                ],
            },
            {
                'description': 'Time points charge enable',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 172,  # U16
                'values': [
                    0,  # disable time points
                    0,
                    0,
                    0,
                    0,
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Deye Hybrid Inverter',
        'mode': 'Force Charge',
        'register_blocks': [
            {
                'description': 'Max charge current [A]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 108,  # U16
                'values': [
                    'force_charge_current',
                ],
            },
            {
                'description': 'Max discharge current [A]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 109,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Target SOC [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 166,  # U16
                'values': [
                    100,
                    100,
                    100,
                    100,
                    100,
                    100,
                ],
            },
            {
                'description': 'Time points',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 148,  # U16
                'values': [
                    0,
                    2355,
                    2355,
                    2355,
                    2355,
                    2355,
                ],
            },
            {
                'description': 'Time points charge enable',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 172,  # U16
                'values': [
                    1,  # enable time points, grid buy
                    1,
                    1,
                    1,
                    1,
                    1,
                ],
            },
        ],
    },
    {
        'group': 'Deye Hybrid Inverter',
        'mode': 'Block Charge',
        'register_blocks': [
            {
                'description': 'Max charge current [A]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 108,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Max discharge current [A]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 109,  # U16
                'values': [
                    'max_normal_discharge_current',
                ],
            },
            {
                'description': 'Target SOC [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 166,  # U16
                'values': [
                    10,
                    10,
                    10,
                    10,
                    10,
                    10,
                ],
            },
            {
                'description': 'Time points',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 148,  # U16
                'values': [
                    0,
                    2355,
                    2355,
                    2355,
                    2355,
                    2355,
                ],
            },
            {
                'description': 'Time points charge enable',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 172,  # U16
                'values': [
                    0,  # disable time points
                    0,
                    0,
                    0,
                    0,
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Deye Hybrid Inverter',
        'mode': 'Force Discharge',
        'register_blocks': [
            {
                'description': 'Max charge current [A]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 108,  # U16
                'values': [
                    0,
                ],
            },
            {
                'description': 'Max discharge current [A]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 109,  # U16
                'values': [
                    'force_discharge_current',
                ],
            },
            {
                'description': 'Target SOC [%]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 166,  # U16
                'values': [
                    10,
                    10,
                    10,
                    10,
                    10,
                    10,
                ],
            },
            {
                'description': 'Time points',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 148,  # U16
                'values': [
                    0,
                    2355,
                    2355,
                    2355,
                    2355,
                    2355,
                ],
            },
            {
                'description': 'Time points charge enable',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 172,  # U16
                'values': [
                    32,  # enable time points, grid sell
                    32,
                    32,
                    32,
                    32,
                    32,
                ],
            },
        ],
    },
]
