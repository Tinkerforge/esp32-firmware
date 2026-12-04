display_names = [
    ('Carlo Gavazzi EM24 DIN', {
        'en': 'Carlo Gavazzi EM24-DIN',
        'de': 'Carlo Gavazzi EM24-DIN',
    }),
    ('Carlo Gavazzi EM24 E1', {
        'en': 'Carlo Gavazzi EM24-E1',
        'de': 'Carlo Gavazzi EM24-E1',
    }),
    ('Carlo Gavazzi EM100', {
        'en': 'Carlo Gavazzi EM100 / EM111 / EM112',
        'de': 'Carlo Gavazzi EM100 / EM111 / EM112',
    }),
    ('Carlo Gavazzi ET100', {
        'en': 'Carlo Gavazzi ET100 / ET111 / ET112',
        'de': 'Carlo Gavazzi ET100 / ET111 / ET112',
    }),
    ('Carlo Gavazzi EM210', {
        'en': 'Carlo Gavazzi EM210',
        'de': 'Carlo Gavazzi EM210',
    }),
    ('Carlo Gavazzi EM270', {
        'en': 'Carlo Gavazzi EM270',
        'de': 'Carlo Gavazzi EM270',
    }),
    ('Carlo Gavazzi EM280', {
        'en': 'Carlo Gavazzi EM280',
        'de': 'Carlo Gavazzi EM280',
    }),
    ('Carlo Gavazzi EM300', {
        'en': 'Carlo Gavazzi EM300 / EM330 / EM340',
        'de': 'Carlo Gavazzi EM300 / EM330 / EM340',
    }),
    ('Carlo Gavazzi ET300', {
        'en': 'Carlo Gavazzi ET300 / ET330 / ET340',
        'de': 'Carlo Gavazzi ET300 / ET330 / ET340',
    }),
    ('Carlo Gavazzi EM510', {
        'en': 'Carlo Gavazzi EM510 / EM511',
        'de': 'Carlo Gavazzi EM510 / EM511',
    }),
    ('Carlo Gavazzi EM530', {
        'en': 'Carlo Gavazzi EM530',
        'de': 'Carlo Gavazzi EM530',
    }),
    ('Carlo Gavazzi EM540', {
        'en': 'Carlo Gavazzi EM540',
        'de': 'Carlo Gavazzi EM540',
    }),
    ('Carlo Gavazzi EM580', {
        'en': 'Carlo Gavazzi EM580',
        'de': 'Carlo Gavazzi EM580',
    }),
]

table_prototypes = [
    ('Carlo Gavazzi EM24 DIN', ['device_address']),
    ('Carlo Gavazzi EM24 E1', ['device_address']),
    ('Carlo Gavazzi EM100', ['device_address', ('phase', 'Config::Enum(CarloGavazziPhase::None)')]),
    ('Carlo Gavazzi ET100', ['device_address', ('phase', 'Config::Enum(CarloGavazziPhase::None)')]),
    ('Carlo Gavazzi EM210', ['device_address']),
    ('Carlo Gavazzi EM270', ['device_address', 'virtual_meter']),
    ('Carlo Gavazzi EM280', ['device_address', 'virtual_meter']),
    ('Carlo Gavazzi EM300', ['device_address']),
    ('Carlo Gavazzi ET300', ['device_address']),
    ('Carlo Gavazzi EM510', ['device_address', ('phase', 'Config::Enum(CarloGavazziPhase::None)')]),
    ('Carlo Gavazzi EM530', ['device_address']),
    ('Carlo Gavazzi EM540', ['device_address']),
    ('Carlo Gavazzi EM580', ['device_address']),
]

table_lookup_extras = [
    ('Carlo Gavazzi EM24 DIN', 'max_register_count = 11;'),
    ('Carlo Gavazzi EM100', '''
        carlo_gavazzi_em100.phase = ephemeral_table_config->get("phase")->asEnum<CarloGavazziPhase>();
        max_register_count = 50;

        switch (carlo_gavazzi_em100.phase) {
        case CarloGavazziPhase::None:
            logger.printfln_meter("No Carlo Gavazzi EM100 Phase selected");
            break;

        case CarloGavazziPhase::L1:
            table = &carlo_gavazzi_em100_at_l1_table;
            break;

        case CarloGavazziPhase::L2:
            table = &carlo_gavazzi_em100_at_l2_table;
            break;

        case CarloGavazziPhase::L3:
            table = &carlo_gavazzi_em100_at_l3_table;
            break;

        default:
            logger.printfln_meter("Unknown Carlo Gavazzi EM100 Phase: %u", static_cast<uint8_t>(carlo_gavazzi_em100.phase));
            break;
        }'''
    ),
    ('Carlo Gavazzi ET100', '''
        carlo_gavazzi_et100.phase = ephemeral_table_config->get("phase")->asEnum<CarloGavazziPhase>();
        max_register_count = 50;

        switch (carlo_gavazzi_et100.phase) {
        case CarloGavazziPhase::None:
            logger.printfln_meter("No Carlo Gavazzi ET100 Phase selected");
            break;

        case CarloGavazziPhase::L1:
            table = &carlo_gavazzi_et100_at_l1_table;
            break;

        case CarloGavazziPhase::L2:
            table = &carlo_gavazzi_et100_at_l2_table;
            break;

        case CarloGavazziPhase::L3:
            table = &carlo_gavazzi_et100_at_l3_table;
            break;

        default:
            logger.printfln_meter("Unknown Carlo Gavazzi ET100 Phase: %u", static_cast<uint8_t>(carlo_gavazzi_et100.phase));
            break;
        }'''
    ),
    ('Carlo Gavazzi EM210', 'max_register_count = 61;'),
    ('Carlo Gavazzi EM270', 'max_register_count = 18;'),
    ('Carlo Gavazzi EM280', 'max_register_count = 18;'),
    ('Carlo Gavazzi EM300', 'max_register_count = 50;'),
    ('Carlo Gavazzi ET300', 'max_register_count = 50;'),
    ('Carlo Gavazzi EM510', '''
        carlo_gavazzi_em510.phase = ephemeral_table_config->get("phase")->asEnum<CarloGavazziPhase>();
        max_register_count = 50;

        switch (carlo_gavazzi_em510.phase) {
        case CarloGavazziPhase::None:
            logger.printfln_meter("No Carlo Gavazzi EM510 Phase selected");
            break;

        case CarloGavazziPhase::L1:
            table = &carlo_gavazzi_em510_at_l1_table;
            break;

        case CarloGavazziPhase::L2:
            table = &carlo_gavazzi_em510_at_l2_table;
            break;

        case CarloGavazziPhase::L3:
            table = &carlo_gavazzi_em510_at_l3_table;
            break;

        default:
            logger.printfln_meter("Unknown Carlo Gavazzi EM510 Phase: %u", static_cast<uint8_t>(carlo_gavazzi_em510.phase));
            break;
        }'''
    )
]

default_device_addresses = [
    ('Carlo Gavazzi EM24 DIN', 1),
    ('Carlo Gavazzi EM24 E1', 1),
    ('Carlo Gavazzi EM100', 1),
    ('Carlo Gavazzi ET100', 1),
    ('Carlo Gavazzi EM210', 1),
    ('Carlo Gavazzi EM270', 1),
    ('Carlo Gavazzi EM280', 1),
    ('Carlo Gavazzi EM300', 1),
    ('Carlo Gavazzi ET300', 1),
    ('Carlo Gavazzi EM510', 1),
    ('Carlo Gavazzi EM530', 1),
    ('Carlo Gavazzi EM540', 1),
    ('Carlo Gavazzi EM580', 1),
]

em100_and_et100_single_phase_values = [
    {
        'name': 'V L-N [0.1 V]',
        'value_id': 'VoltageL1N',
        'start_address': 0x00,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'A [0.001 A]',
        'value_id': 'CurrentL1ImExDiff',  # FIXME: direction?
        'start_address': 0x02,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'W [0.1 W]',
        'value_id': 'PowerActiveL1ImExDiff',  # FIXME: direction?
        'start_address': 0x04,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'W L1 plus L2 plus L3 [0.1 W]',
        'value_id': 'PowerActiveLSumImExDiff',  # FIXME: direction?
        'start_address': 0x04,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
        'duplicate': True,
    },
    {
        'name': 'VA [0.1 VA]',
        'value_id': 'PowerApparentL1ImExDiff',  # FIXME: direction?
        'start_address': 0x06,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'var [0.1 var]',
        'value_id': 'PowerReactiveL1IndCapDiff',  # FIXME: direction?
        'start_address': 0x08,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'W Demand [0.1 W]',
        'value_id': 'VALUE_ID_GAP_FILLER',
        'start_address': 0x0A,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'W Demand Peak [0.1 W]',
        'value_id': 'VALUE_ID_GAP_FILLER',
        'start_address': 0x0C,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'PF [0.001]',
        'value_id': 'PowerFactorL1',
        'start_address': 0x0E,
        'value_type': 'S16',
        'drop_sign': True,  # negative values correspond to capacitive load, positive value correspond to inductive load
        'scale_factor': 0.001,
    },
    {
        'name': 'Hz [0.1 Hz]',
        'value_id': 'FrequencyL1',
        'start_address': 0x0F,
        'value_type': 'U16',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive Total [0.1 kWh]',
        'value_id': 'EnergyActiveL1Import',  # FIXME: direction?
        'start_address': 0x10,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive Total L1 plus L2 plus L3 [0.1 kWh]',
        'value_id': 'EnergyActiveLSumImport',  # FIXME: direction?
        'start_address': 0x10,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
        'duplicate': True,
    },
    {
        'name': 'kvarh Positive Total [0.1 kvarh]',
        'value_id': 'EnergyReactiveL1Inductive',  # FIXME: direction?
        'start_address': 0x12,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Negative Total [0.1 kWh]',
        'value_id': 'EnergyActiveL1Export',  # FIXME: direction?
        'start_address': 0x20,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Negative Total L1 plus L2 plus L3 [0.1 kWh]',
        'value_id': 'EnergyActiveLSumExport',  # FIXME: direction?
        'start_address': 0x20,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
        'duplicate': True,
    },
    {
        'name': 'kvarh Negative Total [0.1 kvarh]',
        'value_id': 'EnergyReactiveL1Capacitive',  # FIXME: direction?
        'start_address': 0x22,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
]

def make_em100_and_et100_single_phase_values(phase):
    values = []

    for value in em100_and_et100_single_phase_values:
        new_value = dict(value)
        new_value['value_id'] = new_value['value_id'].replace('L1', phase)
        values.append(new_value)

    return values

em270_and_em280_meter_values = [
    {
        'name': 'V L1-N [0.1 V]',
        'value_id': 'VoltageL1N',
        'start_address': 0x00,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'V L2-N [0.1 V]',
        'value_id': 'VoltageL2N',
        'start_address': 0x02,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'V L3-N [0.1 V]',
        'value_id': 'VoltageL3N',
        'start_address': 0x04,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'V L1-L2 [0.1 V]',
        'value_id': 'VoltageL1L2',
        'start_address': 0x06,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'V L2-L3 [0.1 V]',
        'value_id': 'VoltageL2L3',
        'start_address': 0x08,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'V L3-L1 [0.1 V]',
        'value_id': 'VoltageL3L1',
        'start_address': 0x0A,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'A L1 [0.001 A]',
        'value_id': 'CurrentL1ImExDiff',  # FIXME: direction?
        'start_address': 0x0C,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'A L2 [0.001 A]',
        'value_id': 'CurrentL2ImExDiff',  # FIXME: direction?
        'start_address': 0x0E,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'A L3 [0.001 A]',
        'value_id': 'CurrentL3ImExDiff',  # FIXME: direction?
        'start_address': 0x10,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'W Sum [0.1 W]',
        'value_id': 'PowerActiveLSumImExDiff',  # FIXME: direction?
        'start_address': 0x12,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'VA Sum [0.1 VA]',
        'value_id': 'PowerApparentLSumImExDiff',  # FIXME: direction?
        'start_address': 0x14,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'var Sum [0.1 var]',
        'value_id': 'PowerReactiveLSumIndCapDiff',  # FIXME: direction?
        'start_address': 0x16,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive Total [0.1 kWh]',
        'value_id': 'EnergyActiveLSumImport',  # FIXME: direction?
        'start_address': 0x18,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kvarh Positive Total [0.1 kvarh]',
        'value_id': 'EnergyReactiveLSumInductive',  # FIXME: direction?
        'start_address': 0x1A,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'PF Sum [0.001]',
        'value_id': 'PowerFactorLSumDirectional',
        'start_address': 0x24,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
]

em270_and_em280_current_transformer_1_values = [
    {
        'name': 'A L1 [0.001 A]',
        'value_id': 'CurrentL1ImExDiff',  # FIXME: direction?
        'start_address': 0x010C,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'A L2 [0.001 A]',
        'value_id': 'CurrentL2ImExDiff',  # FIXME: direction?
        'start_address': 0x010E,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'A L3 [0.001 A]',
        'value_id': 'CurrentL3ImExDiff',  # FIXME: direction?
        'start_address': 0x0110,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'W L1 [0.1 W]',
        'value_id': 'PowerActiveL1ImExDiff',  # FIXME: direction?
        'start_address': 0x0112,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'W L2 [0.1 W]',
        'value_id': 'PowerActiveL2ImExDiff',  # FIXME: direction?
        'start_address': 0x0114,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'W L3 [0.1 W]',
        'value_id': 'PowerActiveL3ImExDiff',  # FIXME: direction?
        'start_address': 0x0116,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'W Sum [0.1 W]',
        'value_id': 'PowerActiveLSumImExDiff',  # FIXME: direction?
        'start_address': 0x0118,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'VA Sum [0.1 VA]',
        'value_id': 'PowerApparentLSumImExDiff',  # FIXME: direction?
        'start_address': 0x011A,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'var Sum [0.1 var]',
        'value_id': 'PowerReactiveLSumIndCapDiff',  # FIXME: direction?
        'start_address': 0x011C,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive Total [0.1 kWh]',
        'value_id': 'EnergyActiveLSumImport',  # FIXME: direction?
        'start_address': 0x011E,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kvarh Positive Total [0.1 kvarh]',
        'value_id': 'EnergyReactiveLSumInductive',  # FIXME: direction?
        'start_address': 0x0120,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive L1 [0.1 kWh]',
        'value_id': 'EnergyActiveL1Import',  # FIXME: direction?
        'start_address': 0x012A,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive L2 [0.1 kWh]',
        'value_id': 'EnergyActiveL2Import',  # FIXME: direction?
        'start_address': 0x012C,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive L3 [0.1 kWh]',
        'value_id': 'EnergyActiveL3Import',  # FIXME: direction?
        'start_address': 0x012E,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'var L1 [0.1 var]',
        'value_id': 'PowerReactiveL1IndCapDiff',  # FIXME: direction?
        'start_address': 0x013C,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'var L2 [0.1 var]',
        'value_id': 'PowerReactiveL2IndCapDiff',  # FIXME: direction?
        'start_address': 0x013E,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'var L3 [0.1 var]',
        'value_id': 'PowerReactiveL3IndCapDiff',  # FIXME: direction?
        'start_address': 0x0140,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'PF L1 [0.001]',
        'value_id': 'PowerFactorL1Directional',
        'start_address': 0x0142,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'PF L2 [0.001]',
        'value_id': 'PowerFactorL2Directional',
        'start_address': 0x0144,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'PF L3 [0.001]',
        'value_id': 'PowerFactorL3Directional',
        'start_address': 0x0146,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'PF Sum [0.001]',
        'value_id': 'PowerFactorLSumDirectional',
        'start_address': 0x0148,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
]

em270_and_em280_current_transformer_2_values = [
    {
        'name': 'A L1 [0.001 A]',
        'value_id': 'CurrentL1ImExDiff',  # FIXME: direction?
        'start_address': 0x020C,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'A L2 [0.001 A]',
        'value_id': 'CurrentL2ImExDiff',  # FIXME: direction?
        'start_address': 0x020E,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'A L3 [0.001 A]',
        'value_id': 'CurrentL3ImExDiff',  # FIXME: direction?
        'start_address': 0x0210,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'W L1 [0.1 W]',
        'value_id': 'PowerActiveL1ImExDiff',  # FIXME: direction?
        'start_address': 0x0212,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'W L2 [0.1 W]',
        'value_id': 'PowerActiveL2ImExDiff',  # FIXME: direction?
        'start_address': 0x0214,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'W L3 [0.1 W]',
        'value_id': 'PowerActiveL3ImExDiff',  # FIXME: direction?
        'start_address': 0x0216,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'W Sum [0.1 W]',
        'value_id': 'PowerActiveLSumImExDiff',  # FIXME: direction?
        'start_address': 0x0218,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'VA Sum [0.1 VA]',
        'value_id': 'PowerApparentLSumImExDiff',  # FIXME: direction?
        'start_address': 0x021A,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'var Sum [0.1 var]',
        'value_id': 'PowerReactiveLSumIndCapDiff',  # FIXME: direction?
        'start_address': 0x021C,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive Total [0.1 kWh]',
        'value_id': 'EnergyActiveLSumImport',  # FIXME: direction?
        'start_address': 0x021E,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kvarh Positive Total [0.1 kvarh]',
        'value_id': 'EnergyReactiveLSumInductive',  # FIXME: direction?
        'start_address': 0x0220,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive L1 [0.1 kWh]',
        'value_id': 'EnergyActiveL1Import',  # FIXME: direction?
        'start_address': 0x022A,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive L2 [0.1 kWh]',
        'value_id': 'EnergyActiveL2Import',  # FIXME: direction?
        'start_address': 0x022C,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive L3 [0.1 kWh]',
        'value_id': 'EnergyActiveL3Import',  # FIXME: direction?
        'start_address': 0x022E,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'var L1 [0.1 var]',
        'value_id': 'PowerReactiveL1IndCapDiff',  # FIXME: direction?
        'start_address': 0x023C,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'var L2 [0.1 var]',
        'value_id': 'PowerReactiveL2IndCapDiff',  # FIXME: direction?
        'start_address': 0x023E,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'var L3 [0.1 var]',
        'value_id': 'PowerReactiveL3IndCapDiff',  # FIXME: direction?
        'start_address': 0x0240,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'PF L1 [0.001]',
        'value_id': 'PowerFactorL1Directional',
        'start_address': 0x0242,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'PF L2 [0.001]',
        'value_id': 'PowerFactorL2Directional',
        'start_address': 0x0244,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'PF L3 [0.001]',
        'value_id': 'PowerFactorL3Directional',
        'start_address': 0x0246,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'PF Sum [0.001]',
        'value_id': 'PowerFactorLSumDirectional',
        'start_address': 0x0248,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
]

em510_single_phase_values = [
    {
        'name': 'V L-N [0.1 V]',
        'value_id': 'VoltageL1N',
        'start_address': 0x00,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'A [0.001 A]',
        'value_id': 'CurrentL1ImExDiff',  # FIXME: direction?
        'start_address': 0x02,
        'value_type': 'S32LE',
        'scale_factor': 0.001,
    },
    {
        'name': 'W [0.1 W]',
        'value_id': 'PowerActiveL1ImExDiff',  # FIXME: direction?
        'start_address': 0x04,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'W L1 plus L2 plus L3 [0.1 W]',
        'value_id': 'PowerActiveLSumImExDiff',  # FIXME: direction?
        'start_address': 0x04,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
        'duplicate': True,
    },
    {
        'name': 'VA [0.1 VA]',
        'value_id': 'PowerApparentL1ImExDiff',  # FIXME: direction?
        'start_address': 0x06,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'var [0.1 var]',
        'value_id': 'PowerReactiveL1IndCapDiff',  # FIXME: direction?
        'start_address': 0x08,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'W Demand [0.1 W]',
        'value_id': 'VALUE_ID_GAP_FILLER',
        'start_address': 0x0A,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'W Demand Peak [0.1 W]',
        'value_id': 'VALUE_ID_GAP_FILLER',
        'start_address': 0x0C,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'PF [0.001]',
        'value_id': 'PowerFactorL1Directional',
        'start_address': 0x0E,
        'value_type': 'S16',
        'scale_factor': 0.001,
    },
    {
        'name': 'Hz [0.1 Hz]',
        'value_id': 'FrequencyL1',
        'start_address': 0x0F,
        'value_type': 'U16',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive Total [0.1 kWh]',
        'value_id': 'EnergyActiveL1Import',  # FIXME: direction?
        'start_address': 0x10,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Positive Total L1 plus L2 plus L3 [0.1 kWh]',
        'value_id': 'EnergyActiveLSumImport',  # FIXME: direction?
        'start_address': 0x10,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
        'duplicate': True,
    },
    {
        'name': 'kvarh Positive Total [0.1 kvarh]',
        'value_id': 'EnergyReactiveL1Inductive',  # FIXME: direction?
        'start_address': 0x12,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Negative Total [0.1 kWh]',
        'value_id': 'EnergyActiveL1Export',  # FIXME: direction?
        'start_address': 0x20,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Negative Total L1 plus L2 plus L3 [0.1 kWh]',
        'value_id': 'EnergyActiveLSumExport',  # FIXME: direction?
        'start_address': 0x20,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
        'duplicate': True,
    },
    {
        'name': 'kvarh Negative Total [0.1 kvarh]',
        'value_id': 'EnergyReactiveL1Capacitive',  # FIXME: direction?
        'start_address': 0x22,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kWh Negative Partial [0.1 kWh]',
        'value_id': 'VALUE_ID_GAP_FILLER',
        'start_address': 0x24,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kvarh Negative Partial [0.1 kvarh]',
        'value_id': 'VALUE_ID_GAP_FILLER',
        'start_address': 0x26,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'kVAh Total [0.1 kVAh]',
        'value_id': 'EnergyApparentL1ImExSum',  # FIXME: sum?
        'start_address': 0x28,
        'value_type': 'S32LE',
        'scale_factor': 0.1,
    },
    {
        'name': 'THD A [0.01 %]',
        'value_id': 'CurrentTHDL1',
        'start_address': 0x32,
        'value_type': 'S32LE',
        'scale_factor': 0.01,
    },
    {
        'name': 'THD V L-N [0.01 %]',
        'value_id': 'VoltageTHDL1N',
        'start_address': 0x34,
        'value_type': 'S32LE',
        'scale_factor': 0.01,
    },
]

def make_em510_single_phase_values(phase):
    values = []

    for value in em510_single_phase_values:
        new_value = dict(value)
        new_value['value_id'] = new_value['value_id'].replace('L1', phase)
        values.append(new_value)

    return values

specs = [
    {
        'name': 'Carlo Gavazzi EM24 DIN',
        'table_id': 'Carlo Gavazzi EM24 DIN',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': [
            {
                'name': 'V L1-N [0.1 V]',
                'value_id': 'VoltageL1N',
                'start_address': 0x00,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-N [0.1 V]',
                'value_id': 'VoltageL2N',
                'start_address': 0x02,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-N [0.1 V]',
                'value_id': 'VoltageL3N',
                'start_address': 0x04,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L1-L2 [0.1 V]',
                'value_id': 'VoltageL1L2',
                'start_address': 0x06,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-L3 [0.1 V]',
                'value_id': 'VoltageL2L3',
                'start_address': 0x08,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-L1 [0.1 V]',
                'value_id': 'VoltageL3L1',
                'start_address': 0x0A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'A L1 [0.001 A]',
                'value_id': 'CurrentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x0C,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L2 [0.001 A]',
                'value_id': 'CurrentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x0E,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L3 [0.001 A]',
                'value_id': 'CurrentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x10,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'W L1 [0.1 W]',
                'value_id': 'PowerActiveL1ImExDiff',  # FIXME: direction?
                'start_address': 0x12,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L2 [0.1 W]',
                'value_id': 'PowerActiveL2ImExDiff',  # FIXME: direction?
                'start_address': 0x14,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L3 [0.1 W]',
                'value_id': 'PowerActiveL3ImExDiff',  # FIXME: direction?
                'start_address': 0x16,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L1 [0.1 VA]',
                'value_id': 'PowerApparentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x18,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L2 [0.1 VA]',
                'value_id': 'PowerApparentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x1A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L3 [0.1 VA]',
                'value_id': 'PowerApparentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x1C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L1 [0.1 var]',
                'value_id': 'PowerReactiveL1IndCapDiff',  # FIXME: direction?
                'start_address': 0x1E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L2 [0.1 var]',
                'value_id': 'PowerReactiveL2IndCapDiff',  # FIXME: direction?
                'start_address': 0x20,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L3 [0.1 var]',
                'value_id': 'PowerReactiveL3IndCapDiff',  # FIXME: direction?
                'start_address': 0x22,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-N Sum [0.1 V]',
                'value_id': 'VoltageLNAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x24,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-L Sum [0.1 V]',
                'value_id': 'VoltageLLAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x26,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W Sum [0.1 W]',
                'value_id': 'PowerActiveLSumImExDiff',  # FIXME: direction?
                'start_address': 0x28,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA Sum [0.1 VA]',
                'value_id': 'PowerApparentLSumImExDiff',  # FIXME: direction?
                'start_address': 0x2A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var Sum [0.1 var]',
                'value_id': 'PowerReactiveLSumIndCapDiff',  # FIXME: direction?
                'start_address': 0x2C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W Demand Sum [0.1 W]',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x2E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA Demand Sum [0.1 VA]',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x30,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'PF L1 [0.001]',
                'value_id': 'PowerFactorL1',
                'start_address': 0x32,
                'value_type': 'S16',
                'drop_sign': True,  # negative values correspond to capacitive load, positive value correspond to inductive load
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L2 [0.001]',
                'value_id': 'PowerFactorL2',
                'start_address': 0x33,
                'value_type': 'S16',
                'drop_sign': True,  # negative values correspond to capacitive load, positive value correspond to inductive load
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L3 [0.001]',
                'value_id': 'PowerFactorL3',
                'start_address': 0x34,
                'value_type': 'S16',
                'drop_sign': True,  # negative values correspond to capacitive load, positive value correspond to inductive load
                'scale_factor': 0.001,
            },
            {
                'name': 'PF Sum [0.001]',
                'value_id': 'PowerFactorLSum',
                'start_address': 0x35,
                'value_type': 'S16',
                'drop_sign': True,  # negative values correspond to capacitive load, positive value correspond to inductive load
                'scale_factor': 0.001,
            },
            {
                'name': 'Phase Sequence',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x36,
                'value_type': 'S16',
            },
            {
                'name': 'Hz [0.1 Hz]',
                'value_id': 'FrequencyLAvg',
                'start_address': 0x37,
                'value_type': 'U16',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumImport',  # FIXME: direction?
                'start_address': 0x3E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Positive Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumInductive',  # FIXME: direction?
                'start_address': 0x40,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive Partial [0.1 kWh]',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x42,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Positive Partial [0.1 kvarh]',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x44,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L1 [0.1 kWh]',
                'value_id': 'EnergyActiveL1Import',  # FIXME: direction?
                'start_address': 0x46,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L2 [0.1 kWh]',
                'value_id': 'EnergyActiveL2Import',  # FIXME: direction?
                'start_address': 0x48,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L3 [0.1 kWh]',
                'value_id': 'EnergyActiveL3Import',  # FIXME: direction?
                'start_address': 0x4A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Negative Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumExport',  # FIXME: direction?
                'start_address': 0x5C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Negative Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumCapacitive',  # FIXME: direction?
                'start_address': 0x5E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
        ],
    },
    {
        'name': 'Carlo Gavazzi EM24 E1',
        'table_id': 'Carlo Gavazzi EM24 E1',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': [
            {
                'name': 'V L1-N [0.1 V]',
                'value_id': 'VoltageL1N',
                'start_address': 0x00,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-N [0.1 V]',
                'value_id': 'VoltageL2N',
                'start_address': 0x02,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-N [0.1 V]',
                'value_id': 'VoltageL3N',
                'start_address': 0x04,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L1-L2 [0.1 V]',
                'value_id': 'VoltageL1L2',
                'start_address': 0x06,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-L3 [0.1 V]',
                'value_id': 'VoltageL2L3',
                'start_address': 0x08,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-L1 [0.1 V]',
                'value_id': 'VoltageL3L1',
                'start_address': 0x0A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'A L1 [0.001 A]',
                'value_id': 'CurrentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x0C,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L2 [0.001 A]',
                'value_id': 'CurrentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x0E,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L3 [0.001 A]',
                'value_id': 'CurrentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x10,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'W L1 [0.1 W]',
                'value_id': 'PowerActiveL1ImExDiff',  # FIXME: direction?
                'start_address': 0x12,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L2 [0.1 W]',
                'value_id': 'PowerActiveL2ImExDiff',  # FIXME: direction?
                'start_address': 0x14,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L3 [0.1 W]',
                'value_id': 'PowerActiveL3ImExDiff',  # FIXME: direction?
                'start_address': 0x16,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L1 [0.1 VA]',
                'value_id': 'PowerApparentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x18,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L2 [0.1 VA]',
                'value_id': 'PowerApparentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x1A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L3 [0.1 VA]',
                'value_id': 'PowerApparentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x1C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L1 [0.1 var]',
                'value_id': 'PowerReactiveL1IndCapDiff',  # FIXME: direction?
                'start_address': 0x1E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L2 [0.1 var]',
                'value_id': 'PowerReactiveL2IndCapDiff',  # FIXME: direction?
                'start_address': 0x20,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L3 [0.1 var]',
                'value_id': 'PowerReactiveL3IndCapDiff',  # FIXME: direction?
                'start_address': 0x22,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-N Sum [0.1 V]',
                'value_id': 'VoltageLNAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x24,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-L Sum [0.1 V]',
                'value_id': 'VoltageLLAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x26,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W Sum [0.1 W]',
                'value_id': 'PowerActiveLSumImExDiff',  # FIXME: direction?
                'start_address': 0x28,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA Sum [0.1 VA]',
                'value_id': 'PowerApparentLSumImExDiff',  # FIXME: direction?
                'start_address': 0x2A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var Sum [0.1 var]',
                'value_id': 'PowerReactiveLSumIndCapDiff',  # FIXME: direction?
                'start_address': 0x2C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'PF L1 [0.001]',
                'value_id': 'PowerFactorL1',
                'start_address': 0x2E,
                'value_type': 'S16',
                'drop_sign': True,  # negative values correspond to capacitive load, positive value correspond to inductive load
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L2 [0.001]',
                'value_id': 'PowerFactorL2',
                'start_address': 0x2F,
                'value_type': 'S16',
                'drop_sign': True,  # negative values correspond to capacitive load, positive value correspond to inductive load
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L3 [0.001]',
                'value_id': 'PowerFactorL3',
                'start_address': 0x30,
                'value_type': 'S16',
                'drop_sign': True,  # negative values correspond to capacitive load, positive value correspond to inductive load
                'scale_factor': 0.001,
            },
            {
                'name': 'PF Sum [0.001]',
                'value_id': 'PowerFactorLSum',
                'start_address': 0x31,
                'value_type': 'S16',
                'drop_sign': True,  # negative values correspond to capacitive load, positive value correspond to inductive load
                'scale_factor': 0.001,
            },
            {
                'name': 'Phase Sequence',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x32,
                'value_type': 'S16',
            },
            {
                'name': 'Hz [0.1 Hz]',
                'value_id': 'FrequencyLAvg',
                'start_address': 0x33,
                'value_type': 'U16',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumImport',  # FIXME: direction?
                'start_address': 0x34,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Positive Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumInductive',  # FIXME: direction?
                'start_address': 0x36,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L1 [0.1 kWh]',
                'value_id': 'EnergyActiveL1Import',  # FIXME: direction?
                'start_address': 0x40,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L2 [0.1 kWh]',
                'value_id': 'EnergyActiveL2Import',  # FIXME: direction?
                'start_address': 0x42,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L3 [0.1 kWh]',
                'value_id': 'EnergyActiveL3Import',  # FIXME: direction?
                'start_address': 0x44,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Negative Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumExport',  # FIXME: direction?
                'start_address': 0x4E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Negative Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumCapacitive',  # FIXME: direction?
                'start_address': 0x50,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
        ],
    },
    {
        'name': 'Carlo Gavazzi EM100 At L1',
        'table_id': 'Carlo Gavazzi EM100',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': make_em100_and_et100_single_phase_values('L1')
    },
    {
        'name': 'Carlo Gavazzi EM100 At L2',
        'table_id': 'Carlo Gavazzi EM100',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': make_em100_and_et100_single_phase_values('L2')
    },
    {
        'name': 'Carlo Gavazzi EM100 At L3',
        'table_id': 'Carlo Gavazzi EM100',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': make_em100_and_et100_single_phase_values('L3')
    },
    {
        'clone': 'Carlo Gavazzi EM100 At L1',
        'name': 'Carlo Gavazzi ET100 At L1',
        'table_id': 'Carlo Gavazzi ET100',
    },
    {
        'clone': 'Carlo Gavazzi EM100 At L2',
        'name': 'Carlo Gavazzi ET100 At L2',
        'table_id': 'Carlo Gavazzi ET100',
    },
    {
        'clone': 'Carlo Gavazzi EM100 At L3',
        'name': 'Carlo Gavazzi ET100 At L3',
        'table_id': 'Carlo Gavazzi ET100',
    },
    {
        'name': 'Carlo Gavazzi EM210',
        'table_id': 'Carlo Gavazzi EM210',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': [
            {
                'name': 'V L1-N [0.1 V]',
                'value_id': 'VoltageL1N',
                'start_address': 0x00,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-N [0.1 V]',
                'value_id': 'VoltageL2N',
                'start_address': 0x02,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-N [0.1 V]',
                'value_id': 'VoltageL3N',
                'start_address': 0x04,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L1-L2 [0.1 V]',
                'value_id': 'VoltageL1L2',
                'start_address': 0x06,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-L3 [0.1 V]',
                'value_id': 'VoltageL2L3',
                'start_address': 0x08,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-L1 [0.1 V]',
                'value_id': 'VoltageL3L1',
                'start_address': 0x0A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'A L1 [0.001 A]',
                'value_id': 'CurrentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x0C,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L2 [0.001 A]',
                'value_id': 'CurrentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x0E,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L3 [0.001 A]',
                'value_id': 'CurrentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x10,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'W L1 [0.1 W]',
                'value_id': 'PowerActiveL1ImExDiff',  # FIXME: direction?
                'start_address': 0x12,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L2 [0.1 W]',
                'value_id': 'PowerActiveL2ImExDiff',  # FIXME: direction?
                'start_address': 0x14,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L3 [0.1 W]',
                'value_id': 'PowerActiveL3ImExDiff',  # FIXME: direction?
                'start_address': 0x16,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L1 [0.1 VA]',
                'value_id': 'PowerApparentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x18,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L2 [0.1 VA]',
                'value_id': 'PowerApparentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x1A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L3 [0.1 VA]',
                'value_id': 'PowerApparentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x1C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L1 [0.1 var]',
                'value_id': 'PowerReactiveL1IndCapDiff',  # FIXME: direction?
                'start_address': 0x1E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L2 [0.1 var]',
                'value_id': 'PowerReactiveL2IndCapDiff',  # FIXME: direction?
                'start_address': 0x20,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L3 [0.1 var]',
                'value_id': 'PowerReactiveL3IndCapDiff',  # FIXME: direction?
                'start_address': 0x22,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-N Sum [0.1 V]',
                'value_id': 'VoltageLNAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x24,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-L Sum [0.1 V]',
                'value_id': 'VoltageLLAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x26,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W Sum [0.1 W]',
                'value_id': 'PowerActiveLSumImExDiff',  # FIXME: direction?
                'start_address': 0x28,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA Sum [0.1 VA]',
                'value_id': 'PowerApparentLSumImExDiff',  # FIXME: direction?
                'start_address': 0x2A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var Sum [0.1 var]',
                'value_id': 'PowerReactiveLSumIndCapDiff',  # FIXME: direction?
                'start_address': 0x2C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'PF L1 [0.001]',
                'value_id': 'PowerFactorL1Directional',
                'start_address': 0x2E,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L2 [0.001]',
                'value_id': 'PowerFactorL2Directional',
                'start_address': 0x2F,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L3 [0.001]',
                'value_id': 'PowerFactorL3Directional',
                'start_address': 0x30,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF Sum [0.001]',
                'value_id': 'PowerFactorLSumDirectional',
                'start_address': 0x31,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'Phase Sequence',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x32,
                'value_type': 'S16',
            },
            {
                'name': 'Hz [0.1 Hz]',
                'value_id': 'FrequencyLAvg',
                'start_address': 0x33,
                'value_type': 'U16',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumImport',  # FIXME: direction?
                'start_address': 0x34,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Positive Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumInductive',  # FIXME: direction?
                'start_address': 0x36,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Negative Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumExport',  # FIXME: direction?
                'start_address': 0x4E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
        ],
    },
    {
        'name': 'Carlo Gavazzi EM270 Meter',
        'table_id': 'Carlo Gavazzi EM270',
        'selection': 'primary',
        'virtual_meter': 'Meter',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': em270_and_em280_meter_values,
    },
    {
        'name': 'Carlo Gavazzi EM270 Current Transformer 1',
        'table_id': 'Carlo Gavazzi EM270',
        'selection': 'primary',
        'virtual_meter': 'Current Transformer 1',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': em270_and_em280_current_transformer_1_values,
    },
    {
        'name': 'Carlo Gavazzi EM270 Current Transformer 2',
        'table_id': 'Carlo Gavazzi EM270',
        'selection': 'primary',
        'virtual_meter': 'Current Transformer 2',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': em270_and_em280_current_transformer_2_values,
    },
    {
        'clone': 'Carlo Gavazzi EM270 Meter',
        'name': 'Carlo Gavazzi EM280 Meter',
        'table_id': 'Carlo Gavazzi EM280',
    },
    {
        'clone': 'Carlo Gavazzi EM270 Current Transformer 1',
        'name': 'Carlo Gavazzi EM280 Current Transformer 1',
        'table_id': 'Carlo Gavazzi EM280',
        'virtual_meter': 'Current Transformer 1',
    },
    {
        'clone': 'Carlo Gavazzi EM270 Current Transformer 2',
        'name': 'Carlo Gavazzi EM280 Current Transformer 2',
        'table_id': 'Carlo Gavazzi EM280',
        'virtual_meter': 'Current Transformer 2',
    },
    {
        'name': 'Carlo Gavazzi EM300',
        'table_id': 'Carlo Gavazzi EM300',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': [
            {
                'name': 'V L1-N [0.1 V]',
                'value_id': 'VoltageL1N',
                'start_address': 0x00,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-N [0.1 V]',
                'value_id': 'VoltageL2N',
                'start_address': 0x02,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-N [0.1 V]',
                'value_id': 'VoltageL3N',
                'start_address': 0x04,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L1-L2 [0.1 V]',
                'value_id': 'VoltageL1L2',
                'start_address': 0x06,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-L3 [0.1 V]',
                'value_id': 'VoltageL2L3',
                'start_address': 0x08,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-L1 [0.1 V]',
                'value_id': 'VoltageL3L1',
                'start_address': 0x0A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'A L1 [0.001 A]',
                'value_id': 'CurrentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x0C,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L2 [0.001 A]',
                'value_id': 'CurrentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x0E,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L3 [0.001 A]',
                'value_id': 'CurrentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x10,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'W L1 [0.1 W]',
                'value_id': 'PowerActiveL1ImExDiff',  # FIXME: direction?
                'start_address': 0x12,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L2 [0.1 W]',
                'value_id': 'PowerActiveL2ImExDiff',  # FIXME: direction?
                'start_address': 0x14,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L3 [0.1 W]',
                'value_id': 'PowerActiveL3ImExDiff',  # FIXME: direction?
                'start_address': 0x16,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L1 [0.1 VA]',
                'value_id': 'PowerApparentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x18,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L2 [0.1 VA]',
                'value_id': 'PowerApparentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x1A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L3 [0.1 VA]',
                'value_id': 'PowerApparentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x1C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L1 [0.1 var]',
                'value_id': 'PowerReactiveL1IndCapDiff',  # FIXME: direction?
                'start_address': 0x1E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L2 [0.1 var]',
                'value_id': 'PowerReactiveL2IndCapDiff',  # FIXME: direction?
                'start_address': 0x20,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L3 [0.1 var]',
                'value_id': 'PowerReactiveL3IndCapDiff',  # FIXME: direction?
                'start_address': 0x22,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-N Sum [0.1 V]',
                'value_id': 'VoltageLNAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x24,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-L Sum [0.1 V]',
                'value_id': 'VoltageLLAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x26,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W Sum [0.1 W]',
                'value_id': 'PowerActiveLSumImExDiff',  # FIXME: direction?
                'start_address': 0x28,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA Sum [0.1 VA]',
                'value_id': 'PowerApparentLSumImExDiff',  # FIXME: direction?
                'start_address': 0x2A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var Sum [0.1 var]',
                'value_id': 'PowerReactiveLSumIndCapDiff',  # FIXME: direction?
                'start_address': 0x2C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'PF L1 [0.001]',
                'value_id': 'PowerFactorL1Directional',
                'start_address': 0x2E,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L2 [0.001]',
                'value_id': 'PowerFactorL2Directional',
                'start_address': 0x2F,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L3 [0.001]',
                'value_id': 'PowerFactorL3Directional',
                'start_address': 0x30,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF Sum [0.001]',
                'value_id': 'PowerFactorLSumDirectional',
                'start_address': 0x31,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'Phase Sequence',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x32,
                'value_type': 'S16',
            },
            {
                'name': 'Hz [0.1 Hz]',
                'value_id': 'FrequencyLAvg',
                'start_address': 0x33,
                'value_type': 'U16',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumImport',  # FIXME: direction?
                'start_address': 0x34,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Positive Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumInductive',  # FIXME: direction?
                'start_address': 0x36,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L1 [0.1 kWh]',
                'value_id': 'EnergyActiveL1Import',  # FIXME: direction?
                'start_address': 0x40,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L2 [0.1 kWh]',
                'value_id': 'EnergyActiveL2Import',  # FIXME: direction?
                'start_address': 0x42,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L3 [0.1 kWh]',
                'value_id': 'EnergyActiveL3Import',  # FIXME: direction?
                'start_address': 0x44,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Negative Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumExport',  # FIXME: direction?
                'start_address': 0x4E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Negative Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumCapacitive',  # FIXME: direction?
                'start_address': 0x50,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
        ],
    },
    {
        'name': 'Carlo Gavazzi ET300',
        'table_id': 'Carlo Gavazzi ET300',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': [
            {
                'name': 'V L1-N [0.1 V]',
                'value_id': 'VoltageL1N',
                'start_address': 0x00,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-N [0.1 V]',
                'value_id': 'VoltageL2N',
                'start_address': 0x02,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-N [0.1 V]',
                'value_id': 'VoltageL3N',
                'start_address': 0x04,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L1-L2 [0.1 V]',
                'value_id': 'VoltageL1L2',
                'start_address': 0x06,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-L3 [0.1 V]',
                'value_id': 'VoltageL2L3',
                'start_address': 0x08,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-L1 [0.1 V]',
                'value_id': 'VoltageL3L1',
                'start_address': 0x0A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'A L1 [0.001 A]',
                'value_id': 'CurrentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x0C,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L2 [0.001 A]',
                'value_id': 'CurrentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x0E,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L3 [0.001 A]',
                'value_id': 'CurrentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x10,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'W L1 [0.1 W]',
                'value_id': 'PowerActiveL1ImExDiff',  # FIXME: direction?
                'start_address': 0x12,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L2 [0.1 W]',
                'value_id': 'PowerActiveL2ImExDiff',  # FIXME: direction?
                'start_address': 0x14,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L3 [0.1 W]',
                'value_id': 'PowerActiveL3ImExDiff',  # FIXME: direction?
                'start_address': 0x16,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L1 [0.1 VA]',
                'value_id': 'PowerApparentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x18,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L2 [0.1 VA]',
                'value_id': 'PowerApparentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x1A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L3 [0.1 VA]',
                'value_id': 'PowerApparentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x1C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L1 [0.1 var]',
                'value_id': 'PowerReactiveL1IndCapDiff',  # FIXME: direction?
                'start_address': 0x1E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L2 [0.1 var]',
                'value_id': 'PowerReactiveL2IndCapDiff',  # FIXME: direction?
                'start_address': 0x20,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L3 [0.1 var]',
                'value_id': 'PowerReactiveL3IndCapDiff',  # FIXME: direction?
                'start_address': 0x22,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-N Sum [0.1 V]',
                'value_id': 'VoltageLNAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x24,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-L Sum [0.1 V]',
                'value_id': 'VoltageLLAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x26,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W Sum [0.1 W]',
                'value_id': 'PowerActiveLSumImExDiff',  # FIXME: direction?
                'start_address': 0x28,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA Sum [0.1 VA]',
                'value_id': 'PowerApparentLSumImExDiff',  # FIXME: direction?
                'start_address': 0x2A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var Sum [0.1 var]',
                'value_id': 'PowerReactiveLSumIndCapDiff',  # FIXME: direction?
                'start_address': 0x2C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'PF L1 [0.001]',
                'value_id': 'PowerFactorL1Directional',
                'start_address': 0x2E,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L2 [0.001]',
                'value_id': 'PowerFactorL2Directional',
                'start_address': 0x2F,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L3 [0.001]',
                'value_id': 'PowerFactorL3Directional',
                'start_address': 0x30,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF Sum [0.001]',
                'value_id': 'PowerFactorLSumDirectional',
                'start_address': 0x31,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'Phase Sequence',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x32,
                'value_type': 'S16',
            },
            {
                'name': 'Hz [0.1 Hz]',
                'value_id': 'FrequencyLAvg',
                'start_address': 0x33,
                'value_type': 'U16',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumImport',  # FIXME: direction?
                'start_address': 0x34,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Positive Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumInductive',  # FIXME: direction?
                'start_address': 0x36,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L1 [0.1 kWh]',
                'value_id': 'EnergyActiveL1Import',  # FIXME: direction?
                'start_address': 0x40,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L2 [0.1 kWh]',
                'value_id': 'EnergyActiveL2Import',  # FIXME: direction?
                'start_address': 0x42,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L3 [0.1 kWh]',
                'value_id': 'EnergyActiveL3Import',  # FIXME: direction?
                'start_address': 0x44,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Negative Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumExport',  # FIXME: direction?
                'start_address': 0x4E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Negative Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumCapacitive',  # FIXME: direction?
                'start_address': 0x50,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Negative L1 [0.1 kWh]',
                'value_id': 'EnergyActiveL1Export',  # FIXME: direction?
                'start_address': 0x60,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Negative L2 [0.1 kWh]',
                'value_id': 'EnergyActiveL2Export',  # FIXME: direction?
                'start_address': 0x62,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Negative L3 [0.1 kWh]',
                'value_id': 'EnergyActiveL3Export',  # FIXME: direction?
                'start_address': 0x64,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
        ],
    },
    {
        'name': 'Carlo Gavazzi EM510 At L1',
        'table_id': 'Carlo Gavazzi EM510',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': make_em510_single_phase_values('L1')
    },
    {
        'name': 'Carlo Gavazzi EM510 At L2',
        'table_id': 'Carlo Gavazzi EM510',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': make_em510_single_phase_values('L2')
    },
    {
        'name': 'Carlo Gavazzi EM510 At L3',
        'table_id': 'Carlo Gavazzi EM510',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': make_em510_single_phase_values('L3')
    },
    {
        'name': 'Carlo Gavazzi EM530',
        'table_id': 'Carlo Gavazzi EM530',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': [
            {
                'name': 'V L1-N [0.1 V]',
                'value_id': 'VoltageL1N',
                'start_address': 0x00,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-N [0.1 V]',
                'value_id': 'VoltageL2N',
                'start_address': 0x02,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-N [0.1 V]',
                'value_id': 'VoltageL3N',
                'start_address': 0x04,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L1-L2 [0.1 V]',
                'value_id': 'VoltageL1L2',
                'start_address': 0x06,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-L3 [0.1 V]',
                'value_id': 'VoltageL2L3',
                'start_address': 0x08,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-L1 [0.1 V]',
                'value_id': 'VoltageL3L1',
                'start_address': 0x0A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'A L1 [0.001 A]',
                'value_id': 'CurrentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x0C,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L2 [0.001 A]',
                'value_id': 'CurrentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x0E,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L3 [0.001 A]',
                'value_id': 'CurrentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x10,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'W L1 [0.1 W]',
                'value_id': 'PowerActiveL1ImExDiff',  # FIXME: direction?
                'start_address': 0x12,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L2 [0.1 W]',
                'value_id': 'PowerActiveL2ImExDiff',  # FIXME: direction?
                'start_address': 0x14,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L3 [0.1 W]',
                'value_id': 'PowerActiveL3ImExDiff',  # FIXME: direction?
                'start_address': 0x16,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L1 [0.1 VA]',
                'value_id': 'PowerApparentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x18,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L2 [0.1 VA]',
                'value_id': 'PowerApparentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x1A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L3 [0.1 VA]',
                'value_id': 'PowerApparentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x1C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L1 [0.1 var]',
                'value_id': 'PowerReactiveL1IndCapDiff',  # FIXME: direction?
                'start_address': 0x1E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L2 [0.1 var]',
                'value_id': 'PowerReactiveL2IndCapDiff',  # FIXME: direction?
                'start_address': 0x20,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L3 [0.1 var]',
                'value_id': 'PowerReactiveL3IndCapDiff',  # FIXME: direction?
                'start_address': 0x22,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-N Sum [0.1 V]',
                'value_id': 'VoltageLNAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x24,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-L Sum [0.1 V]',
                'value_id': 'VoltageLLAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x26,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W Sum [0.1 W]',
                'value_id': 'PowerActiveLSumImExDiff',  # FIXME: direction?
                'start_address': 0x28,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA Sum [0.1 VA]',
                'value_id': 'PowerApparentLSumImExDiff',  # FIXME: direction?
                'start_address': 0x2A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var Sum [0.1 var]',
                'value_id': 'PowerReactiveLSumIndCapDiff',  # FIXME: direction?
                'start_address': 0x2C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'PF L1 [0.001]',
                'value_id': 'PowerFactorL1Directional',
                'start_address': 0x2E,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L2 [0.001]',
                'value_id': 'PowerFactorL2Directional',
                'start_address': 0x2F,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L3 [0.001]',
                'value_id': 'PowerFactorL3Directional',
                'start_address': 0x30,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF Sum [0.001]',
                'value_id': 'PowerFactorLSumDirectional',
                'start_address': 0x31,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'Phase Sequence',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x32,
                'value_type': 'S16',
            },
            {
                'name': 'Hz [0.1 Hz]',
                'value_id': 'FrequencyLAvg',
                'start_address': 0x33,
                'value_type': 'U16',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumImport',  # FIXME: direction?
                'start_address': 0x34,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Positive Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumInductive',  # FIXME: direction?
                'start_address': 0x36,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L1 [0.1 kWh]',
                'value_id': 'EnergyActiveL1Import',  # FIXME: direction?
                'start_address': 0x40,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L2 [0.1 kWh]',
                'value_id': 'EnergyActiveL2Import',  # FIXME: direction?
                'start_address': 0x42,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive L3 [0.1 kWh]',
                'value_id': 'EnergyActiveL3Import',  # FIXME: direction?
                'start_address': 0x44,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Negative Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumExport',  # FIXME: direction?
                'start_address': 0x4E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Negative Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumCapacitive',  # FIXME: direction?
                'start_address': 0x50,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Negative Partial [0.1 kWh]',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x52,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Negative Partial [0.1 kvarh]',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x54,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kVAh Total [0.1 kVAh]',
                'value_id': 'EnergyApparentLSumImExSum',  # FIXME: sum?
                'start_address': 0x56,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'THD A L1 [0.01 %]',
                'value_id': 'CurrentTHDL1',
                'start_address': 0x82,
                'value_type': 'S32LE',
                'scale_factor': 0.01,
            },
            {
                'name': 'THD A L2 [0.01 %]',
                'value_id': 'CurrentTHDL2',
                'start_address': 0x84,
                'value_type': 'S32LE',
                'scale_factor': 0.01,
            },
            {
                'name': 'THD A L3 [0.01 %]',
                'value_id': 'CurrentTHDL3',
                'start_address': 0x86,
                'value_type': 'S32LE',
                'scale_factor': 0.01,
            },
            {
                'name': 'Not available 1',  # these registers are documented as "not available" with value 0
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x88,
                'value_type': 'S32LE',
            },
            {
                'name': 'THD V L1-N [0.01 %]',
                'value_id': 'VoltageTHDL1N',
                'start_address': 0x8A,
                'value_type': 'S32LE',
                'scale_factor': 0.01,
            },
            {
                'name': 'THD V L2-N [0.01 %]',
                'value_id': 'VoltageTHDL2N',
                'start_address': 0x8C,
                'value_type': 'S32LE',
                'scale_factor': 0.01,
            },
            {
                'name': 'THD V L3-N [0.01 %]',
                'value_id': 'VoltageTHDL3N',
                'start_address': 0x8E,
                'value_type': 'S32LE',
                'scale_factor': 0.01,
            },
            {
                'name': 'Not available 2',  # these registers are documented as "not available" with value 0
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x90,
                'value_type': 'S32LE',
            },
            {
                'name': 'THD V L1-L2 [0.01 %]',
                'value_id': 'VoltageTHDL1L2',
                'start_address': 0x92,
                'value_type': 'S32LE',
                'scale_factor': 0.01,
            },
            {
                'name': 'THD V L2-L3 [0.01 %]',
                'value_id': 'VoltageTHDL2L3',
                'start_address': 0x94,
                'value_type': 'S32LE',
                'scale_factor': 0.01,
            },
            {
                'name': 'THD V L3-L1 [0.01 %]',
                'value_id': 'VoltageTHDL3L1',
                'start_address': 0x96,
                'value_type': 'S32LE',
                'scale_factor': 0.01,
            },
        ],
    },
    {
        'clone': 'Carlo Gavazzi EM530',
        'name': 'Carlo Gavazzi EM540',
        'table_id': 'Carlo Gavazzi EM540',
    },
    {
        'name': 'Carlo Gavazzi EM580',
        'table_id': 'Carlo Gavazzi EM580',
        'selection': 'primary',
        'fixed_location': 'Unknown',
        'register_type': 'InputRegister',
        'values': [
            {
                'name': 'V L1-N [0.1 V]',
                'value_id': 'VoltageL1N',
                'start_address': 0x00,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-N [0.1 V]',
                'value_id': 'VoltageL2N',
                'start_address': 0x02,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-N [0.1 V]',
                'value_id': 'VoltageL3N',
                'start_address': 0x04,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L1-L2 [0.1 V]',
                'value_id': 'VoltageL1L2',
                'start_address': 0x06,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L2-L3 [0.1 V]',
                'value_id': 'VoltageL2L3',
                'start_address': 0x08,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L3-L1 [0.1 V]',
                'value_id': 'VoltageL3L1',
                'start_address': 0x0A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'A L1 [0.001 A]',
                'value_id': 'CurrentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x0C,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L2 [0.001 A]',
                'value_id': 'CurrentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x0E,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'A L3 [0.001 A]',
                'value_id': 'CurrentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x10,
                'value_type': 'S32LE',
                'scale_factor': 0.001,
            },
            {
                'name': 'W L1 [0.1 W]',
                'value_id': 'PowerActiveL1ImExDiff',  # FIXME: direction?
                'start_address': 0x12,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L2 [0.1 W]',
                'value_id': 'PowerActiveL2ImExDiff',  # FIXME: direction?
                'start_address': 0x14,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W L3 [0.1 W]',
                'value_id': 'PowerActiveL3ImExDiff',  # FIXME: direction?
                'start_address': 0x16,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L1 [0.1 VA]',
                'value_id': 'PowerApparentL1ImExDiff',  # FIXME: direction?
                'start_address': 0x18,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L2 [0.1 VA]',
                'value_id': 'PowerApparentL2ImExDiff',  # FIXME: direction?
                'start_address': 0x1A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA L3 [0.1 VA]',
                'value_id': 'PowerApparentL3ImExDiff',  # FIXME: direction?
                'start_address': 0x1C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L1 [0.1 var]',
                'value_id': 'PowerReactiveL1IndCapDiff',  # FIXME: direction?
                'start_address': 0x1E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L2 [0.1 var]',
                'value_id': 'PowerReactiveL2IndCapDiff',  # FIXME: direction?
                'start_address': 0x20,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var L3 [0.1 var]',
                'value_id': 'PowerReactiveL3IndCapDiff',  # FIXME: direction?
                'start_address': 0x22,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-N Sum [0.1 V]',
                'value_id': 'VoltageLNAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x24,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'V L-L Sum [0.1 V]',
                'value_id': 'VoltageLLAvg',  # FIXME: datasheet says sum, but average would make more sense
                'start_address': 0x26,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'W Sum [0.1 W]',
                'value_id': 'PowerActiveLSumImExDiff',  # FIXME: direction?
                'start_address': 0x28,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'VA Sum [0.1 VA]',
                'value_id': 'PowerApparentLSumImExDiff',  # FIXME: direction?
                'start_address': 0x2A,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'var Sum [0.1 var]',
                'value_id': 'PowerReactiveLSumIndCapDiff',  # FIXME: direction?
                'start_address': 0x2C,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'PF L1 [0.001]',
                'value_id': 'PowerFactorL1Directional',
                'start_address': 0x2E,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L2 [0.001]',
                'value_id': 'PowerFactorL2Directional',
                'start_address': 0x2F,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF L3 [0.001]',
                'value_id': 'PowerFactorL3Directional',
                'start_address': 0x30,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'PF Sum [0.001]',
                'value_id': 'PowerFactorLSumDirectional',
                'start_address': 0x31,
                'value_type': 'S16',
                'scale_factor': 0.001,
            },
            {
                'name': 'Phase Sequence',
                'value_id': 'VALUE_ID_GAP_FILLER',
                'start_address': 0x32,
                'value_type': 'S16',
            },
            {
                'name': 'Hz [0.1 Hz]',
                'value_id': 'FrequencyLAvg',
                'start_address': 0x33,
                'value_type': 'U16',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Positive Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumImport',  # FIXME: direction?
                'start_address': 0x34,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Positive Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumInductive',  # FIXME: direction?
                'start_address': 0x36,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kWh Negative Total [0.1 kWh]',
                'value_id': 'EnergyActiveLSumExport',  # FIXME: direction?
                'start_address': 0x4E,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'kvarh Negative Total [0.1 kvarh]',
                'value_id': 'EnergyReactiveLSumCapacitive',  # FIXME: direction?
                'start_address': 0x50,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
            {
                'name': 'Undocumented 1',  # FIXME: this value is undocumented, no testing has been done yet, if it could be read without error
                'value_id': 'VALUE_ID_GAP_FILLER_UNCONFIRMED',
                'start_address': 0x52,
                'value_type': 'S32LE',
            },
            {
                'name': 'Undocumented 2',  # FIXME: this value is undocumented, no testing has been done yet, if it could be read without error
                'value_id': 'VALUE_ID_GAP_FILLER_UNCONFIRMED',
                'start_address': 0x54,
                'value_type': 'S32LE',
            },
            {
                'name': 'kVAh Total [0.1 kVAh]',
                'value_id': 'EnergyApparentLSumImExSum',  # FIXME: sum?
                'start_address': 0x56,
                'value_type': 'S32LE',
                'scale_factor': 0.1,
            },
        ],
    },
]
