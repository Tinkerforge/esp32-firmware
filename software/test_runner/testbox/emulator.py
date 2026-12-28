import socket

from tinkerforge.bricklet_nfc import BrickletNFC

from .emulated_products import PRODUCTS, Product
from .testbox import TestBox, CP, Meter, Aux, Input

CONTROL_PORT = 5556


def create_emulated_testbox(product_name: str) -> 'EmulatedTestBox':
    product = PRODUCTS[product_name]

    if 'evse' in product.bricklets:
        return EmulatedCharger(product)

    return EmulatedEnergyManager(product)


class EmulatedTestBox(TestBox):
    """
    Controls the virtual Bricklets of emulator.py. See software/emulator in the repositories of the Bricklets.

    The state of a Bricklet contains all of its inputs. Tests are skipped if they need one that does not exist.
    """

    def __init__(self, product: Product):
        self.product = product

    ## API

    def connect_meter(self, m: Meter):
        if m == 'fake':
            self.tc.skip("The simulated energy meter can't be faked")

        self._set(self.product.meter_bricklet, 'meter', self.product.meter if m == 'real' else 0)

    def get_meter_connected(self) -> str:
        return 'real' if self._get(self.product.meter_bricklet, 'meter') != 0 else 'none'

    def is_secure_boot_enabled(self) -> bool:
        return False

    def reset(self):
        self.connect_meter('real')

    def start(self, host, port):
        self.socket = socket.create_connection((host, port), timeout=10)
        self.file = self.socket.makefile('rw')

        self.reset()

    def stop(self):
        self.file.close()
        self.socket.close()

    ## Internals

    def _command(self, bricklet: str, command: str) -> str:
        if bricklet not in self.product.bricklets:
            self.tc.skip(f"The emulated {self.product.env} has no {bricklet.upper()} Bricklet")

        self.file.write(f'part {bricklet} {command}\n')
        self.file.flush()

        status, _, result = self.file.readline().strip().partition(' ')
        if status != 'ok':
            raise Exception(f"Emulator failed to run command '{command}': {status} {result}")

        return result

    def _get_state(self, bricklet: str) -> dict[str, str]:
        return dict(x.split('=', 1) for x in self._command(bricklet, 'state').split())

    def _get(self, bricklet: str, name: str) -> int:
        state = self._get_state(bricklet)
        if name not in state:
            self.tc.skip(f"The emulated {self.product.env} does not support {name}")

        return int(state[name])

    def _set(self, bricklet: str, name: str, value: int, after_s: float = 0):
        self._get(bricklet, name)
        self._command(bricklet, f'input set:{name}={int(value)}' + (f' after {int(after_s * 1000)}' if after_s != 0 else ''))


class EmulatedCharger(EmulatedTestBox):
    CP_RESISTANCES: dict[CP, int] = {
        'A': 0xFFFFFFFF,
        'B': 2700,
        'C': 880,
        'D': 240,
    }

    AUX_VALUES: list[Aux] = ['real', 'open', 'closed']

    IDLE_INPUTS = {
        'cp-resistance': CP_RESISTANCES['A'],
        'diode-fault': 0,
        'dc-fault': 0,
        'button': 0,
        'shutdown-input': 0,
        'gp-input': 0,
        'contactor-aux-0': 0,
        'contactor-aux-1': 0,
    }

    ## API

    def set_cp(self, cp: CP):
        self._set('evse', 'cp-resistance', self.CP_RESISTANCES[cp])

    def get_cp(self) -> CP:
        resistance = self._get('evse', 'cp-resistance')
        return next(k for k, v in self.CP_RESISTANCES.items() if v == resistance)

    def set_diode_faulted(self, fault: bool, clear_after_s: int = 0):
        self._set_fault('diode-fault', fault, clear_after_s)

    def is_diode_faulted(self) -> bool:
        return self._get('evse', 'diode-fault') != 0

    def connect_contactor_aux(self, contactor: int, aux: Aux):
        self._set('evse', f'contactor-aux-{contactor}', self.AUX_VALUES.index(aux))

    def get_contactor_aux_state(self, contactor: int) -> Aux:
        return self.AUX_VALUES[self._get('evse', f'contactor-aux-{contactor}')]

    def set_button_pressed(self, pressed: bool):
        self._set('evse', 'button', pressed)

    def is_button_pressed(self) -> bool:
        return self._get('evse', 'button') != 0

    def set_dc_faulted(self, fault: bool, clear_after_s: int = 0):
        self._set_fault('dc-fault', fault, clear_after_s)

    def is_dc_fauled(self) -> bool:
        return self._get('evse', 'dc-fault') != 0

    def set_gpio_shutdown_closed(self, val: bool):
        self._set('evse', 'shutdown-input', val)

    def is_gpio_shutdown_closed(self) -> bool:
        return self._get('evse', 'shutdown-input') != 0

    def set_gpio_input_closed(self, val: bool):
        self._set('evse', 'gp-input', val)

    def is_gpio_input_closed(self) -> bool:
        return self._get('evse', 'gp-input') != 0

    def is_gpio_output_closed(self) -> bool:
        # Same as WARP2TestBox: False if the output is connected to ground
        return self._get('evse', 'gp-output') == 0

    def is_contactor_closed(self, contactor: int = 0) -> bool:
        return self._get('evse', 'contactor') != 0 and (contactor == 0 or self._get('evse', 'phases') == 3)

    def get_gpio_index(self, gpio: TestBox.GPIO) -> int:
        if self.product.testbox is None:
            self.tc.skip(f"The GPIOs of the emulated {self.product.env} are unknown")

        return self.product.testbox.get_gpio_index(self, gpio)

    def set_emulated_card_id(self, tag_id: list[int] | None) -> None:
        tag = 'none' if tag_id is None else f'{BrickletNFC.TAG_TYPE_TYPE4}:{bytes(tag_id).ljust(7, bytes(1)).hex()}'
        self._command('nfc', f'input tag={tag}')

    def wait_for_emulated_card_contact(self, timeout: float) -> None:
        self.tc.wait_for(lambda: self.tc.assert_eq(1, self._get('nfc', 'tag-detected')), timeout=timeout)

    def reset(self):
        super().reset()

        state = self._get_state('evse')
        for name, value in self.IDLE_INPUTS.items():
            if name in state:
                self._set('evse', name, value)

        if 'nfc' in self.product.bricklets:
            self.set_emulated_card_id(None)

    ## Internals

    def _set_fault(self, name: str, fault: bool, clear_after_s: float):
        self._set('evse', name, fault)

        if clear_after_s != 0:
            self._set('evse', name, not fault, clear_after_s)


class EmulatedEnergyManager(EmulatedTestBox):
    INPUT_VALUES: list[Input] = ['open', 'closed', 'contactor']

    ## API

    def set_input_3(self, i: Input):
        self._set_input('input-3', i)

    def get_input_3(self) -> Input:
        return self.INPUT_VALUES[self._get('em', 'input-3')]

    def set_input_4(self, i: Input):
        self._set_input('input-4', i)

    def get_input_4(self) -> Input:
        return self.INPUT_VALUES[self._get('em', 'input-4')]

    def is_relay_closed(self) -> bool:
        return self._get('em', 'relay-1') != 0

    def is_contactor_closed(self, contactor: int = 0) -> bool:
        return self._get('em', 'contactor') != 0

    def reset(self):
        super().reset()

        self.set_input_3('open')
        self.set_input_4('contactor' if self._has_contactor() else 'open')

    ## Internals

    def _has_contactor(self) -> bool:
        return 'contactor' in self._get_state('em')

    def _set_input(self, name: str, i: Input):
        if i == 'contactor' and not self._has_contactor():
            self.tc.skip(f"The emulated {self.product.env} has no contactor")

        self._set('em', name, self.INPUT_VALUES.index(i))
