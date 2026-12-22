from copy import deepcopy


def f32be(value):
    return [f'static_cast<uint16_t>(std::bit_cast<uint32_t>(static_cast<float>({value})) >> 16)', f'static_cast<uint16_t>(std::bit_cast<uint32_t>(static_cast<float>({value})) & 0xFFFF)']


def f32le(value):
    return [f'static_cast<uint16_t>(std::bit_cast<uint32_t>(static_cast<float>({value})) & 0xFFFF)', f'static_cast<uint16_t>(std::bit_cast<uint32_t>(static_cast<float>({value})) >> 16)']


display_names = [
    ('Kostal Plenticore Plus G2', {
        'en': 'KOSTAL PLENTICORE plus G2',
        'de': 'KOSTAL PLENTICORE plus G2',
    }),
    ('Kostal Plenticore G3', {
        'en': 'KOSTAL PLENTICORE G3',
        'de': 'KOSTAL PLENTICORE G3',
    }),
]

table_prototypes = [
    ('Kostal Plenticore Plus G2', [
        'device_address',
        {
            'name': 'force_charge_power',
            'type': 'Int32',
            'min': 0,
            'max': 2147483647,
            'default': 2000,  # W
            'unit': 'W',
            'label': {
                'en': 'Force charge power',
                'de': 'Erzwungene Ladeleistung',
            },
        },
        {
            'name': 'force_discharge_power',
            'type': 'Int32',
            'min': 0,
            'max': 2147483647,
            'default': 2000,  # W
            'unit': 'W',
            'label': {
                'en': 'Force discharge power',
                'de': 'Erzwungene Entladeleistung',
            },
        },
    ]),
    ('Kostal Plenticore G3', [
        'device_address',
        {
            'name': 'force_charge_power',
            'type': 'Int32',
            'min': 0,
            'max': 2147483647,
            'default': 2000,  # W
            'unit': 'W',
            'label': {
                'en': 'Force charge power',
                'de': 'Erzwungene Ladeleistung',
            },
        },
        {
            'name': 'force_discharge_power',
            'type': 'Int32',
            'min': 0,
            'max': 2147483647,
            'default': 2000,  # W
            'unit': 'W',
            'label': {
                'en': 'Force discharge power',
                'de': 'Erzwungene Entladeleistung',
            },
        },
        {
            'name': 'watchdog_timeout',
            'type': 'Uint16',
            'min': 30,
            'max': 65535,
            'default_backend': 30,  # seconds
            'default_frontend': 'null',  # force user to specify value
            'unit': 's',
            'label': {
                'en': 'KOSTAL battery control timeout',
                'de': 'KOSTAL Batteriesteuerungs-Timeout',
            },
            'help': {
                'en': '<><p>KOSTAL inverters have a setting named "Timeout for ext. battery control [s]". This is the duration for which the "force charge" and "force discharge" modes still applies after the battery control has stopped sending this mode. The battery control needs to wait for at least this duration when the modes "force charge" and "force discharge" are left, before switching to another mode.</p>'
                      '<p>It is not possible to automatically read this setting from the KOSTAL inverter. This value has to be set to the value of the "Timeout for ext. battery control [s]" setting of the KOSTAL inverter.</p></>',
                'de': '<><p>KOSTAL Wechselrichter haben eine Einstellung namens "Timeout ext. Batteriesteuerung [s]". Dies ist die Dauer für die der "Laden erzwingen" und "Entladen erzwingen" Modus weiter anliegt nachdem die Batteriesteuerung aufgehört hat diesen Modus zu senden. Die Batteriesteuerung muss mindestens diese Dauer abwarten, wenn die Modi "Laden erzwingen" und "Entladen erzwingen" verlassen werden, bevor in einen anderen Modus gewechselt werden kann.</p>'
                      '<p>Es ist nicht möglich diese Einstellung automatisch aus dem KOSTAL Wechselrichter auszulesen. Dieser Wert muss auf den Wert der "Timeout ext. Batteriesteuerung [s]" Einstellung des KOSTAL Wechselrichters eingestellt werden.</p></>',
            },
        },
    ]),
]

plenticore_warning = {
    'en': '<><p>Please ensure that the KOSTAL inverter battery control is set to "External via protocol (Modbus TCP)". For optimal response time of the battery, please ensure that the "Timeout for ext. battery control [s]" of the inverter is configured as short as possible, but not less than 30 seconds.</p>'
          '<p>Due to the specific battery control behaviour of KOSTAL inverters, the switch between different modes can be delayed by "Timeout for ext. battery control [s]".</p></>',
    'de': '<><p>Bitte sicherstellen, dass die "Batteriesteuerung" im KOSTAL Wechselrichter auf "Extern über Protokoll (Modbus TCP)" konfiguriert ist. Für eine optimale Reaktionszeit der Batterie, bitte sicherstellen, dass der "Timeout ext. Batteriesteuerung [s]" des Wechselrichters so kurz wie möglich, aber nicht kürzer als 30 Sekunden, konfiguriert ist.</p>'
          '<p>Bedingt durch das Verhalten der externen Batteriesteuerung von KOSTAL Wechselrichtern kann der Wechsel zwischen den verschiedenen Modi um den "Timeout ext. Batteriesteuerung [s]" verzögert sein.</p></>',
}

plenticore_discovering_warning = {
    'en': '<><p>Discovering the Modbus/TCP byte order of the KOSTAL inverter. If this status persist longer than a few seconds then most likely there is a Modbus/TCP communication problem with the inverter.</p></>',
    'de': '<><p>Die Modbus/TCP-Byte-Reihenfolge des KOSTAL Wechselrichters wird ermittelt. Sollte dieser Zustand mehr als ein paar Sekunden anhalten, dann liegt vermutlich ein Kommunikationsproblem mit dem Wechselrichter vor.</p></>',
}

plenticore_watchdog_warning = {
    'en': '<><p>Due to the specific battery control behaviour of KOSTAL inverters, it is necessary to pause the battery control until the "Timeout for ext. battery control [s]" of the inverter has expired, when the modes "force charge" and "force discharge" are left. Only afterwards the battery control can switch to another mode.</p></>',
    'de': '<><p>Bedingt durch das Verhalten der externen Batteriesteuerung von KOSTAL Wechselrichtern, muss beim Verlassen der Modi "Laden erzwingen" und "Entladen erzwingen" die Batteriesteuerung pausiert werden bis der "Timeout ext. Batteriesteuerung [s]" des Wechselrichters abgelaufen ist. Erst danach kann die Batteriesteuerung in einen anderen Modus wechseln.</p></>',
}

warnings = [
    ('Kostal Plenticore Plus G2', {
        'edit': [
            plenticore_warning,
        ],
        'discovering': plenticore_discovering_warning,
        'checking': plenticore_watchdog_warning,
    }),
    ('Kostal Plenticore G3', {
        'edit': [
            {
                'en': '<><p>Please ensure that software version 03.05.xxxxx or newer is installed on the inverter.</p></>',
                'de': '<><p>Bitte sicherstellen, das mindestens Software Version 03.05.xxxxx auf dem Wechselrichter installiert ist.</p></>',
            },
            plenticore_warning,
        ],
        'discovering': plenticore_discovering_warning,
        'waiting': plenticore_watchdog_warning,
    }),
]

default_device_addresses = [
    ('Kostal Plenticore Plus G2', 71),
    ('Kostal Plenticore G3', 71),
]

repeat_intervals = [
    ('Kostal Plenticore Plus G2', 20),  # Kostal watchdog duration minimum is 30 seconds
    ('Kostal Plenticore G3', 20),  # Kostal watchdog duration minimum is 30 seconds
]

variants = [
    ('Kostal Plenticore Plus G2', ['Big Endian', 'Little Endian']),
    ('Kostal Plenticore G3', ['Big Endian', 'Little Endian']),
]

# register 1034 cannot actively be cleared. it can only be cleared passively by the
# watchdog, but any write to the registers in the 1026 to 1044 range resets the watchdog,
# keeping register 1034 at its last written value, even if we stop writing it

plenticore_plus_g2_specs = [
    {
        'group': 'Kostal Plenticore Plus G2',
        'mode': 'Block',
        'register_blocks': [
            # don't write register 1034 to let the watchdog clear any previous
            # force charge/discharge to gain normal charge/discharge. no need
            # to really wait here for the watchdog, because register 1038 and
            # 1040 have higher priority than register 1034 and 1038/1040 at zero
            # will block any previous force charge/discharge that might be active
            {
                'description': 'Battery maximum charge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1038,
                'f32_values': [
                    0,
                ],
            },
            {
                'description': 'Battery maximum discharge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1040,
                'f32_values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Kostal Plenticore Plus G2',
        'mode': 'Normal',
        'register_blocks': [
            {
                # it's not possible to actively clear a previous force charge/discharge
                # to gain normal charge/discharge again, wait for watchdog to clear it
                'description': 'Battery charge power DC setpoint absolute [W]',
                'function_code': 'ReadHoldingRegisters',
                'start_address': 1034,
                'f32_values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Kostal Plenticore Plus G2',
        'mode': 'Block Discharge',
        'register_blocks': [
            {
                # it's not possible to actively clear a previous force charge
                # to gain normal charge again, wait for watchdog to clear it
                'description': 'Battery charge power DC setpoint absolute [W]',
                'function_code': 'ReadHoldingRegisters',
                'start_address': 1034,
                'f32_values': [
                    0,
                ],
            },
            {
                'description': 'Battery maximum charge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1038,
                'f32_values': [
                    2147483647,
                ],
            },
            {
                'description': 'Battery maximum discharge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1040,
                'f32_values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Kostal Plenticore Plus G2',
        'mode': 'Force Charge',
        'register_blocks': [
            {
                'description': 'Battery charge power DC setpoint absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1034,
                'f32_values': [
                    '-force_charge_power',  # positive = discharge, negative = charge
                ],
            },
            {
                'description': 'Battery maximum charge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1038,
                'f32_values': [
                    2147483647,
                ],
            },
            {
                'description': 'Battery maximum discharge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1040,
                'f32_values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Kostal Plenticore Plus G2',
        'mode': 'Block Charge',
        'register_blocks': [
            {
                # it's not possible to actively clear a previous force discharge
                # to gain normal discharge again, wait for watchdog to clear it
                'description': 'Battery charge power DC setpoint absolute [W]',
                'function_code': 'ReadHoldingRegisters',
                'start_address': 1034,
                'f32_values': [
                    0,
                ],
            },
            {
                'description': 'Battery maximum charge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1038,
                'f32_values': [
                    0,
                ],
            },
            {
                'description': 'Battery maximum discharge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1040,
                'f32_values': [
                    2147483647,
                ],
            },
        ],
    },
    {
        'group': 'Kostal Plenticore Plus G2',
        'mode': 'Force Discharge',
        'register_blocks': [
            {
                'description': 'Battery charge power DC setpoint absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1034,
                'f32_values': [
                    'force_discharge_power',  # positive = discharge, negative = charge
                ],
            },
            {
                'description': 'Battery maximum charge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1038,
                'f32_values': [
                    0,
                ],
            },
            {
                'description': 'Battery maximum discharge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1040,
                'f32_values': [
                    2147483647,
                ],
            },
        ],
    },
]

plenticore_g3_specs = [
    {
        'group': 'Kostal Plenticore G3',
        'mode': 'Block',
        'register_blocks': [
            # don't write register 1034 to let the watchdog clear any previous
            # force charge/discharge to gain normal charge/discharge. no need
            # to really wait here for the watchdog, because register 1038 and
            # 1040 have higher priority than register 1034 and 1038/1040 at zero
            # will block any previous force charge/discharge that might be active
            {
                'description': 'Battery maximum charge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1038,
                'f32_values': [
                    0,
                ],
            },
            {
                'description': 'Battery maximum discharge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1040,
                'f32_values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Kostal Plenticore G3',
        'mode': 'Normal',
        'register_blocks': [
            # it's not possible to actively clear a previous force charge/discharge
            # to gain normal charge/discharge again, wait for the watchdog to clear it.
            # but with the Plenticore G3 it seems not to be possible to monitor register
            # 1034 for it to change back to 0. the register just seems to keep the last
            # written value. instead just wait for the configured watchdog timeout duration
            {
                'description': 'Battery maximum charge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1038,
                'f32_values': [
                    2147483647,
                ],
            },
            {
                'description': 'Battery maximum discharge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1040,
                'f32_values': [
                    2147483647,
                ],
            },
        ],
    },
    {
        'group': 'Kostal Plenticore G3',
        'mode': 'Block Discharge',
        'register_blocks': [
            # it's not possible to actively clear a previous force charge
            # to gain normal charge again, wait for the watchdog to clear it.
            # but with the Plenticore G3 it seems not to be possible to monitor
            # register 1034 for it to change back to 0. the register just seems
            # to keep the last written value. instead just wait for the configured
            # watchdog timeout duration
            {
                'description': 'Battery maximum charge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1038,
                'f32_values': [
                    2147483647,
                ],
            },
            {
                'description': 'Battery maximum discharge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1040,
                'f32_values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Kostal Plenticore G3',
        'mode': 'Force Charge',
        'register_blocks': [
            {
                'description': 'Battery charge power DC setpoint absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1034,
                'f32_values': [
                    '-force_charge_power',  # positive = discharge, negative = charge
                ],
            },
            {
                'description': 'Battery maximum charge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1038,
                'f32_values': [
                    2147483647,
                ],
            },
            {
                'description': 'Battery maximum discharge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1040,
                'f32_values': [
                    0,
                ],
            },
        ],
    },
    {
        'group': 'Kostal Plenticore G3',
        'mode': 'Block Charge',
        'register_blocks': [
            # it's not possible to actively clear a previous force discharge
            # to gain normal discharge again, wait for the watchdog to clear it.
            # but with the Plenticore G3 it seems not to be possible to monitor
            # register 1034 for it to change back to 0. the register just seems
            # to keep the last written value. instead just wait for the configured
            # watchdog timeout duration
            {
                'description': 'Battery maximum charge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1038,
                'f32_values': [
                    0,
                ],
            },
            {
                'description': 'Battery maximum discharge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1040,
                'f32_values': [
                    2147483647,
                ],
            },
        ],
    },
    {
        'group': 'Kostal Plenticore G3',
        'mode': 'Force Discharge',
        'register_blocks': [
            {
                'description': 'Battery charge power DC setpoint absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1034,
                'f32_values': [
                    'force_discharge_power',  # positive = discharge, negative = charge
                ],
            },
            {
                'description': 'Battery maximum charge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1038,
                'f32_values': [
                    0,
                ],
            },
            {
                'description': 'Battery maximum discharge power limit absolute [W]',
                'function_code': 'WriteMultipleRegisters',
                'start_address': 1040,
                'f32_values': [
                    2147483647,
                ],
            },
        ],
    },
]


def make_specs_variant(specs, variant, f32_convert):
    specs = deepcopy(specs)

    for spec in specs:
        spec['variant'] = variant

        for register_block in spec['register_blocks']:
            register_block['values'] = []

            for f32_value in register_block['f32_values']:
                register_block['values'] += f32_convert(f32_value)

            del register_block['f32_values']

    return specs


specs = make_specs_variant(plenticore_plus_g2_specs, 'Big Endian', f32be) \
      + make_specs_variant(plenticore_plus_g2_specs, 'Little Endian', f32le) \
      + make_specs_variant(plenticore_g3_specs, 'Big Endian', f32be) \
      + make_specs_variant(plenticore_g3_specs, 'Little Endian', f32le)
