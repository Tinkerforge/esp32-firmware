from dataclasses import dataclass

from .testbox import TestBox
from .warp2 import WARP2TestBox
from .warp3 import WARP3TestBox
from .warp4 import WARP4TestBox

METER_WM3M4 = 1
METER_SDM630 = 2


@dataclass(frozen=True)
class Bricklet:
    port: str
    firmware: str     # Prefix of the .zbin and .wasm in src/modules
    variant: int = 0  # Hardware version, only needed if the Bricklet supports more than one


@dataclass(frozen=True)
class Product:
    env: str
    bricklets: dict[str, Bricklet]
    meter_bricklet: str
    meter: int
    brick: str = 'esp32_ethernet'
    testbox: type[TestBox] | None = None # Real testbox with the same GPIOs
    sku: str | None = None


EVSE = 'evse/bricklet_evse_firmware_'
EVSE_V2 = 'evse_v2/bricklet_evse_v2_firmware_'
RTC = 'rtc_bricklet/bricklet_real_time_clock_v2_firmware_'
RS485 = 'meters_rs485_bricklet/bricklet_rs485_firmware_'
NFC = 'nfc_bricklet/bricklet_nfc_firmware_'
EM_V1 = 'em_v1/bricklet_warp_energy_manager_firmware_'
EM_V2 = 'em_v2/bricklet_warp_energy_manager_v2_firmware_'
FRONT_PANEL = 'front_panel/bricklet_warp_front_panel_firmware_'
CO = 'esp32_ethernet_v2_co_bricklet/bricklet_warp_esp32_ethernet_v2_co_firmware_'

# See PORT_PINS in emulator.py for the supported ports.
PRODUCTS = {
    'warp1': Product(
        env='warp',
        brick='esp32',
        bricklets={
            'evse': Bricklet('A', EVSE),
            'rs485': Bricklet('C', RS485),
            'nfc': Bricklet('D', NFC),
            'rtc': Bricklet('B', RTC),
        },
        meter_bricklet='rs485',
        meter=METER_SDM630,
    ),
    'warp2': Product(
        env='warp2',
        bricklets={
            'evse': Bricklet('C', EVSE_V2, variant=2),
            'rtc': Bricklet('F', RTC),
            'nfc': Bricklet('A', NFC),
        },
        meter_bricklet='evse',
        meter=METER_SDM630,
        testbox=WARP2TestBox,
    ),
    'warp3': Product(
        env='warp3',
        bricklets={
            'evse': Bricklet('C', EVSE_V2, variant=3),
            'nfc': Bricklet('F', NFC),
        },
        meter_bricklet='evse',
        meter=METER_SDM630,
        testbox=WARP3TestBox,
    ),
    'warp4': Product(
        env='warp4',
        bricklets={
            'evse': Bricklet('C', EVSE_V2, variant=4),
            'co': Bricklet('F', CO),
            'nfc': Bricklet('A', NFC),
        },
        meter_bricklet='evse',
        meter=METER_WM3M4,
        testbox=WARP4TestBox,
        sku='WARP4-CP-SS-1150-W',
    ),
    'wem1': Product(
        env='energy_manager',
        bricklets={
            'em': Bricklet('C', EM_V1),
            'rtc': Bricklet('F', RTC),
        },
        meter_bricklet='em',
        meter=METER_SDM630,
    ),
    'wem2': Product(
        env='energy_manager_v2',
        bricklets={
            'em': Bricklet('C', EM_V2),
            'front_panel': Bricklet('F', FRONT_PANEL),
        },
        meter_bricklet='em',
        meter=METER_SDM630,
    ),
}
