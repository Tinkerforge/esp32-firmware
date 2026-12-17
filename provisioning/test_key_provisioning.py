import hashlib
import json
import unittest
import zlib
from unittest.mock import patch

from provisioning.provision_common import key_provisioning as keys


def ota(app, *, info_version=5, protection=1):
    # Station preflight only. The charger verifies the actual OTA signature.
    body = bytearray(0xf000)
    body[0xb000:0xb008] = bytes.fromhex('e6210f21ec121701')
    body[0xb008:0xb048] = b'Tinkerforge GmbH'.ljust(64, b'\0')
    header = memoryview(body)[0xc000:0xd000]
    header[:7] = bytes.fromhex('7121ce12f0126e')
    header[7] = info_version
    header[69:77] = bytes([2, 15, 0, 1, 2, 3, 4, 255])
    header[77:83] = b'warp4\0'
    header[138:170] = hashlib.sha256(app.ljust(4096, b'\xff')).digest()
    header[170] = protection
    header[-4:] = zlib.crc32(header[:-4]).to_bytes(4, 'little')
    return bytes(body) + app


class TestKeyProvisioning(unittest.TestCase):
    def test_preflight_rejects_legacy_missing_protection_mixed_roles_and_truncated_image(self):
        release = b'warp4_signed\0/remote_access/provision\0PE key store\0/key_store/details\0'
        factory = b'warp4_provisioning\0/key_store/generate\0/key_store/details\0'
        for app, provisioning in ((release, False), (factory, True)):
            self.assertEqual(keys.check_warp4_ota(ota(app), provisioning=provisioning), [2, 15, 0, 0x04030201])
            for data in (ota(app, info_version=4, protection=255), ota(app, protection=0), ota(app)[:-1],
                         ota(app + b'/field_enrollment/generate\0'), ota(app + b'/field_enrollment/return\0'),
                         ota(app + b'field_lab/state\0'), ota(release if provisioning else factory)):
                with self.assertRaises(keys.KeyProvisioningError):
                    keys.check_warp4_ota(data, provisioning=provisioning)

    def test_wrong_label_stops_before_factory_erase_or_csr(self):
        with patch.object(keys, '_charger', return_value={'uid': 'abc1'}) as charger, \
                patch.object(keys, '_erase_other_firmware') as erase, patch.object(keys, '_server') as server:
            with self.assertRaises(keys.KeyProvisioningError):
                keys.provision_keys('test', {}, 'abc2')
            charger.assert_called_once_with('test', 'info/name')
            erase.assert_not_called()
            server.assert_not_called()

    def test_final_firmware_rejects_private_factory_and_unsigned_builds(self):
        modules = dict(key_store=True, iso15118=True, remote_access=True)
        for change in ({'field_enrollment': True}, {'field_enrollment': False}, {'field_lab': True},
                       {'remote_access': False}, {'key_store': False}, {'iso15118': False}, {}):
            publisher = 'Tinkerforge GmbH' if change else ''
            with patch.object(keys, '_charger', side_effect=[dict(modules, **change), {'publisher': publisher}]):
                with self.assertRaises(keys.KeyProvisioningError):
                    keys.verify_device_identity('test', {})

    def test_final_firmware_must_preserve_both_key_and_certificate(self):
        original = dict(key=True, certificate=True, public_key_sha256='key', fingerprint_sha256='leaf')
        modules = dict(key_store=True, iso15118=True, remote_access=True)
        for change in ({}, {'key': False}, {'certificate': False}, {'public_key_sha256': 'other'}, {'fingerprint_sha256': 'other'}):
            with patch.object(keys, '_charger', side_effect=[modules, {'publisher': 'Tinkerforge GmbH'},
                                                            {'device': dict(original, **change)}]) as charger:
                if change:
                    with self.assertRaises(keys.KeyProvisioningError):
                        keys.verify_device_identity('test', {'device': original})
                else:
                    keys.verify_device_identity('test', {'device': original})
                charger.assert_called_with('test', 'key_store/details')

    def test_only_legacy_full_state_can_replace_missing_details(self):
        full = dict(key=True, certificate=True, public_key_sha256='key', fingerprint_sha256='leaf')
        for slot in (full, dict(key=True, certificate=True)):
            body = json.dumps(dict(device=slot, pe=slot))
            with patch.object(keys, '_charger_request', side_effect=[(404, ''), (200, body)]):
                if slot == full:
                    self.assertEqual(keys._charger('test', 'key_store/details')['device'], full)
                else:
                    with self.assertRaises(keys.KeyProvisioningError):
                        keys._charger('test', 'key_store/details')


if __name__ == '__main__':
    unittest.main()
