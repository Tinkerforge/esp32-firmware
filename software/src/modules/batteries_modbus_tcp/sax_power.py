# The SAX Power Modbus/TCP interface comes in there user configurable modes:
#
# 1: basic mode: smart meter
# 2: basic mode: power setpoint
# 3: extended mode
#
# In mode 1 the smart meter is used to automatically set the charge/discharge
# power to result in 0 W of grid power. In this mode register 43 and 44 can be used
# to limit the maximum charge/discharge power. These registers are only available
# in this mode and have to be unlocked by the user first. The charge/discharge
# power cannot be forced, but only limited.
#
# In mode 2 the smart meter is not used at all. Fully manual control of the
# charge/discharge power is required using register 41, that is only available
# in this mode.
#
# In mode 3 the smart meter is used to automatically set the charge/discharge
# power to result in 0 W grid power. This mode offers no registers to limit the
# maximum charge/discharge power. The manual mentions register 348 that could be
# used to force the charge/discharge power in percent with fallback after 5 minutes
# to automatically letting the smart meter be used to set the charge/discharge
# power to result in 0 W of grid power. But the manual says that this register is
# not supported yet as of March 2025.
#
# Overall (assuming register 348 would be available) all the parts necessary for
# full battery control are available. But due to the different exclusive modes
# it is not possible to realize full battery control. Therefore, the best that can
# be done right now it normal and block and to degrade force to normal.

display_names = [
    ('SAX Power Home Basic Mode', {
        'en': 'SAX Power Home (basic mode)',
        'de': 'SAX Power Home (Basic Mode)',
    }),
]

table_prototypes = [
    ('SAX Power Home Basic Mode', [
        'device_address',
        {
            'name': 'max_normal_charge_power',
            'type': 'Uint16',
            'min': 0,
            'max': 4600,
            'default': 4600,
            'unit': 'W',
            'label': {
                'en': 'Maximum normal charge power',
                'de': 'Maximale normale Ladeleistung',
            },
        },
        {
            'name': 'max_normal_discharge_power',
            'type': 'Uint16',
            'min': 0,
            'max': 4600,
            'default': 3500,  # W, default to 3500, as this is the upper limit in certain countries
            'unit': 'W',
            'label': {
                'en': 'Maximum normal discharge power',
                'de': 'Maximale normale Entladeleistung',
            },
        },
    ]),
]

degraded_warning = {
    'en': '<><p>Due to limited controllability of the SAX Power Home battery storage, it is not possible to force charge and force discharge. Instead charge and discharge are left at normal in this cases.</p></>',
    'de': '<><p>Bedingt durch die limitierte Steuerbarkeit des SAX Power Home Batteriespeichers, können das Laden und Entladen nicht erzwungen werden. Stattdessen wird in diesen Fällen das Laden bzw. Entladen auf normal belassen und das Entladen bzw. Laden blockiert.</p></>',
}

warnings = [
    ('SAX Power Home Basic Mode', {
        'edit': [
            {
                'en': '<><p>Please ensure that the Modbus/TCP registers 40044/40045 (43/44) of the SAX Power Home battery storage are enabled.</p></>',
                'de': '<><p>Bitte sicherstellen, dass die Modbus/TCP-Register 40044/40045 (43/44) beim SAX Power Home Batteriespeicher freigeschaltet sind.</p></>',
            },
            degraded_warning,
        ],
        'degraded': degraded_warning,
    }),
]

default_device_addresses = [
    ('SAX Power Home Basic Mode', 64),
]

repeat_intervals = [
    ('SAX Power Home Basic Mode', 60),  # SAX Power has no watchdog, but the repeat is for the robustness of the battery control
]

variants = []

specs = [
    {
        'group': 'SAX Power Home Basic Mode',
        'mode': 'Block',
        'register_blocks': [
            {
                'description': 'Leistungsgrenzwert für Ladung [W]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 44,
                'values': [
                    0,
                ],
            },
            {
                'description': 'Leistungsgrenzwert für Entladung [W]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 43,
                'values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'SAX Power Home Basic Mode',
        'mode': 'Normal',
        'register_blocks': [
            {
                'description': 'Leistungsgrenzwert für Ladung [W]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 44,
                'values': [
                    'max_normal_charge_power',
                ],
            },
            {
                'description': 'Leistungsgrenzwert für Entladung [W]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 43,
                'values': [
                    'max_normal_discharge_power',
                ],
            },
        ],
    },
    {
        'group': 'SAX Power Home Basic Mode',
        'mode': 'Block Discharge',
        'register_blocks': [
            {
                'description': 'Leistungsgrenzwert für Ladung [W]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 44,
                'values': [
                    'max_normal_charge_power',
                ],
            },
            {
                'description': 'Leistungsgrenzwert für Entladung [W]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 43,
                'values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'SAX Power Home Basic Mode',
        'mode': 'Force Charge',
        'effective_mode': 'Block Discharge',  # it's not possible to force charge, so charge normally and block discharge
        'register_blocks': [
            {
                'description': 'Leistungsgrenzwert für Ladung [W]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 44,
                'values': [
                    'max_normal_charge_power',
                ],
            },
            {
                'description': 'Leistungsgrenzwert für Entladung [W]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 43,
                'values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'SAX Power Home Basic Mode',
        'mode': 'Block Charge',
        'register_blocks': [
            {
                'description': 'Leistungsgrenzwert für Ladung [W]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 44,
                'values': [
                    0,
                ],
            },
            {
                'description': 'Leistungsgrenzwert für Entladung [W]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 43,
                'values': [
                    'max_normal_discharge_power',
                ],
            },
        ],
    },
    {
        'group': 'SAX Power Home Basic Mode',
        'mode': 'Force Discharge',
        'effective_mode': 'Block Charge',  # it's not possible to force discharge, so block charge and discharge normally
        'register_blocks': [
            {
                'description': 'Leistungsgrenzwert für Ladung [W]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 44,
                'values': [
                    0,
                ],
            },
            {
                'description': 'Leistungsgrenzwert für Entladung [W]',
                'function_code': 'IfDifferentWriteMultipleRegisters',
                'start_address': 43,
                'values': [
                    'max_normal_discharge_power',
                ],
            },
        ],
    },
]
