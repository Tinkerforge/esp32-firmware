def u32be(name):
    return f'static_cast<uint16_t>({name} >> 16)', f'static_cast<uint16_t>({name} & 0xFFFF)'


display_names = [
    ('SMA Hybrid Inverter', {
        'en': 'SMA hybrid inverter',
        'de': 'SMA Hybrid-Wechselrichter',
    }),
]

table_prototypes = [
    ('SMA Hybrid Inverter', [
        'device_address',
        {
            'name': 'max_normal_charge_power',
            'type': 'Uint32',
            'min': 0,
            'max': 4294967294,  # 4294967295 is NaN
            'default': 5000,  # W
            'unit': 'W',
            'label': {
                'en': 'Maximum normal charge power',
                'de': 'Maximale normale Ladeleistung',
            },
        },
        {
            'name': 'max_normal_discharge_power',
            'type': 'Uint32',
            'min': 0,
            'max': 4294967294,  # 4294967295 is NaN
            'default': 5000,  # W
            'unit': 'W',
            'label': {
                'en': 'Maximum normal discharge power',
                'de': 'Maximale normale Entladeleistung',
            },
        },
        {
            'name': 'force_charge_power',
            'type': 'Uint32',
            'min': 0,
            'max': 4294967294,  # 4294967295 is NaN
            'default': 2000,  # W
            'unit': 'W',
            'label': {
                'en': 'Force charge power',
                'de': 'Erzwungene Ladeleistung',
            },
        },
        {
            'name': 'force_discharge_power',
            'type': 'Uint32',
            'min': 0,
            'max': 4294967294,  # 4294967295 is NaN
            'default': 2000,  # W
            'unit': 'W',
            'label': {
                'en': 'Force discharge power',
                'de': 'Erzwungene Entladeleistung',
            },
        },
    ]),
]

warnings = [
    ('SMA Hybrid Inverter', {
        'edit': [
            {
                'en': '<><p>These SMA inverter series are not supported: Sunny Boy Smart Energy, Sunny Tripower Storage and Sunny Island.</p>'
                      '<p>SMA\'s own <a href="https://manuals.sma.de/HM-20/en-US/8644254859.html">forecast-based charging</a> might interfere with the battery control. Please ensure that forecast-based charging is disabled in the SMA Sunny Portal.</p></>',
                'de': '<><p>Diese SMA Wechselrichterserien werden nicht unterstützt: Sunny Boy Smart Energy, Sunny Tripower Storage und Sunny Island.</p>'
                      '<p>Das SMA eigene <a href="https://manuals.sma.de/HM-20/de-DE/8644254859.html">prognosebasierte Batterieladen</a> kann die Batteriesteuerung beeinträchtigen. Bitte sicherstellen, dass das prognosebasierte Batterieladen im SMA Sunny Portal deaktiviert ist.</p></>',
            },
        ],
    }),
]

default_device_addresses = [
    ('SMA Hybrid Inverter', 3),
]

repeat_intervals = [
    ('SMA Hybrid Inverter', 60),  # SMA watchdog duration is 300 seconds
]

variants = []

specs = [
    {
        'group': 'SMA Hybrid Inverter',
        'mode': 'Block',
        'register_blocks': [
            {
                'description': 'CmpBMS.OpMod - Operating Mode of the battery management system',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 40236,
                'values': [
                    0, 2424,  # Default setting, U32BE
                ],
            },
            {
                'description': 'CmpBMS.XYZ',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 40793,
                'values': [
                    0, 0,  # CmpBMS.BatChaMinW - Minimum battery charging power    [W], U32BE
                    0, 0,  # CmpBMS.BatChaMaxW - Maximum battery charging power    [W], U32BE
                    0, 0,  # CmpBMS.BatChaMinW - Minimum battery discharging power [W], U32BE
                    0, 0,  # CmpBMS.BatChaMaxW - Maximum battery discharging power [W], U32BE
                    0, 0,  # CmpBMS.GridWSpt   - Gird transfer power setpoint      [W], U32BE
                ],
            },
        ],
    },
    {
        'group': 'SMA Hybrid Inverter',
        'mode': 'Normal',
        'register_blocks': [
            {
                'description': 'CmpBMS.OpMod - Operating Mode of the battery management system',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 40236,
                'values': [
                    0, 2424,  # Default setting, U32BE
                ],
            },
            {
                'description': 'CmpBMS.XYZ',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 40793,
                'values': [
                    0, 0,                                  # CmpBMS.BatChaMinW - Minimum battery charging power    [W], U32BE
                    *u32be('max_normal_charge_power'),     # CmpBMS.BatChaMaxW - Maximum battery charging power    [W], U32BE
                    0, 0,                                  # CmpBMS.BatChaMinW - Minimum battery discharging power [W], U32BE
                    *u32be('max_normal_discharge_power'),  # CmpBMS.BatChaMaxW - Maximum battery discharging power [W], U32BE
                    0, 0,                                  # CmpBMS.GridWSpt   - Gird transfer power setpoint      [W], U32BE
                ],
            },
        ],
    },
    {
        'group': 'SMA Hybrid Inverter',
        'mode': 'Block Discharge',
        'register_blocks': [
            {
                'description': 'CmpBMS.OpMod - Operating Mode of the battery management system',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 40236,
                'values': [
                    0, 2424,  # Default setting, U32BE
                ],
            },
            {
                'description': 'CmpBMS.XYZ',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 40793,
                'values': [
                    0, 0,                               # CmpBMS.BatChaMinW - Minimum battery charging power    [W], U32BE
                    *u32be('max_normal_charge_power'),  # CmpBMS.BatChaMaxW - Maximum battery charging power    [W], U32BE
                    0, 0,                               # CmpBMS.BatChaMinW - Minimum battery discharging power [W], U32BE
                    0, 0,                               # CmpBMS.BatChaMaxW - Maximum battery discharging power [W], U32BE
                    0, 0,                               # CmpBMS.GridWSpt   - Gird transfer power setpoint      [W], U32BE
                ],
            },
        ],
    },
    {
        'group': 'SMA Hybrid Inverter',
        'mode': 'Force Charge',
        'register_blocks': [
            {
                'description': 'CmpBMS.OpMod - Operating Mode of the battery management system',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 40236,
                'values': [
                    0, 2289,  # Battery charging, U32BE
                ],
            },
            {
                'description': 'CmpBMS.XYZ',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 40793,
                'values': [
                    *u32be('force_charge_power'),  # CmpBMS.BatChaMinW - Minimum battery charging power    [W], U32BE
                    *u32be('force_charge_power'),  # CmpBMS.BatChaMaxW - Maximum battery charging power    [W], U32BE
                    0, 0,                          # CmpBMS.BatChaMinW - Minimum battery discharging power [W], U32BE
                    0, 0,                          # CmpBMS.BatChaMaxW - Maximum battery discharging power [W], U32BE
                    0, 0,                          # CmpBMS.GridWSpt   - Gird transfer power setpoint      [W], U32BE
                ],
            },
        ],
    },
    {
        'group': 'SMA Hybrid Inverter',
        'mode': 'Block Charge',
        'register_blocks': [
            {
                'description': 'CmpBMS.OpMod - Operating Mode of the battery management system',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 40236,
                'values': [
                    0, 2424,  # Default setting, U32BE
                ],
            },
            {
                'description': 'CmpBMS.XYZ',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 40793,
                'values': [
                    0, 0,                                  # CmpBMS.BatChaMinW - Minimum battery charging power    [W], U32BE
                    0, 0,                                  # CmpBMS.BatChaMaxW - Maximum battery charging power    [W], U32BE
                    0, 0,                                  # CmpBMS.BatChaMinW - Minimum battery discharging power [W], U32BE
                    *u32be('max_normal_discharge_power'),  # CmpBMS.BatChaMaxW - Maximum battery discharging power [W], U32BE
                    0, 0,                                  # CmpBMS.GridWSpt   - Gird transfer power setpoint      [W], U32BE
                ],
            },
        ],
    },
    {
        'group': 'SMA Hybrid Inverter',
        'mode': 'Force Discharge',
        'register_blocks': [
            {
                'description': 'CmpBMS.OpMod - Operating Mode of the battery management system',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 40236,
                'values': [
                    0, 2290,  # Battery discharging, U32BE
                ],
            },
            {
                'description': 'CmpBMS.XYZ',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 40793,
                'values': [
                    0, 0,                             # CmpBMS.BatChaMinW - Minimum battery charging power    [W], U32BE
                    0, 0,                             # CmpBMS.BatChaMaxW - Maximum battery charging power    [W], U32BE
                    *u32be('force_discharge_power'),  # CmpBMS.BatChaMinW - Minimum battery discharging power [W], U32BE
                    *u32be('force_discharge_power'),  # CmpBMS.BatChaMaxW - Maximum battery discharging power [W], U32BE
                    0, 0,                             # CmpBMS.GridWSpt   - Gird transfer power setpoint      [W], U32BE
                ],
            },
        ],
    },
]
