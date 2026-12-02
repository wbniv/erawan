"""Android phone endpoints: location spelling and the adb process layer.

No phone is needed: tests/fixtures/fake_adb.py stands in for adb and treats this
host's filesystem as the phone's.
"""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
FAKE_ADB = Path(__file__).resolve().parent / 'fixtures' / 'fake_adb.py'
sys.path.insert(0, str(BIN))
import adb_endpoint as adb  # noqa: E402
import docker_endpoint  # noqa: E402
import locations  # noqa: E402

SERIAL = '3A131FDJG005WF'
READY = f'{SERIAL}       device usb:3-1 product:husky model:Pixel_8_Pro device:husky transport_id:2\n'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class FakePhone:
    """Point ERAWAN_ADB at the fake client with a devices file and a command log."""

    def __init__(self, root: Path, devices=READY):
        self.root = root
        self.devices = root / 'devices.txt'
        self.log = root / 'adb.log'
        self.devices.write_text(devices)
        self.patch = patch.dict(os.environ, {'ERAWAN_ADB': str(FAKE_ADB),
                                             'FAKE_ADB_DEVICES': str(self.devices),
                                             'FAKE_ADB_LOG': str(self.log)})

    def __enter__(self):
        os.chmod(FAKE_ADB, 0o755)
        adb._FIND_MODE.clear()
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]


class SpellingTests(unittest.TestCase):
    def test_split_normalize_join_parent(self):
        root = f'adb://{SERIAL}/storage/emulated/0/Download/torrents'
        self.assertEqual(adb.normalize(root + '/'), root)
        self.assertEqual(adb.join(root, 'Big Brother [AU] S17E01.mkv'),
                         root + '/Big Brother [AU] S17E01.mkv')
        self.assertEqual(adb.parent(root + '/x'), root)
        self.assertEqual(adb.parent(root, root), root)
        self.assertEqual(adb.parent(f'adb://{SERIAL}/storage'), f'adb://{SERIAL}/')
        self.assertEqual(adb.split('adb://usb/storage/emulated/0/DCIM'),
                         ('usb', '/storage/emulated/0/DCIM'))
        self.assertEqual(adb.bound('adb://usb/sdcard/DCIM', SERIAL),
                         f'adb://{SERIAL}/storage/emulated/0/DCIM')

    def test_sdcard_aliases_normalise_to_primary_storage(self):
        for alias in ('adb://usb/sdcard', 'adb://usb/sdcard/', 'adb://usb/storage/self/primary'):
            self.assertEqual(adb.normalize(alias), 'adb://usb/storage/emulated/0')
        self.assertEqual(adb.normalize('adb://usb/sdcard/Download'),
                         'adb://usb/storage/emulated/0/Download')
        self.assertEqual(adb.normalize('adb://usb/sdcardx'), 'adb://usb/sdcardx')

    def test_unsafe_paths_are_refused_like_docker(self):
        cases = {'adb://sdcard/../etc': 'empty, . or .. path components',
                 'adb://usb/a//b': 'empty, . or .. path components',
                 'adb://usb/a/./b': 'empty, . or .. path components',
                 'adb://usb/line\nfeed': 'control characters',
                 'adb://usb/del\x7f': 'control characters',
                 'adb://usb': 'must be adb://SERIAL/absolute/path',
                 'adb://-bad/x': 'must be adb://SERIAL/absolute/path',
                 'adb://ip:5555/x': 'must be adb://SERIAL/absolute/path'}
        for bad, message in cases.items():
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, message.replace('.', r'\.')):
                    adb.split(bad)
                docker_spelling = 'docker://' + bad[len('adb://'):]
                if 'components' in message or 'control' in message:
                    with self.assertRaisesRegex(ValueError, message.replace('.', r'\.')):
                        docker_endpoint.split(docker_spelling)
        for child in ('', '.', '..', 'a/b', 'tab\there'):
            with self.subTest(child=child), self.assertRaises(ValueError):
                adb.join('adb://usb/storage', child)

    def test_locations_treat_adb_as_its_own_kind(self):
        location = 'adb://usb/sdcard/DCIM'
        self.assertFalse(locations.is_remote(location))
        self.assertEqual(locations.normalize(location), 'adb://usb/storage/emulated/0/DCIM')
        self.assertEqual(locations.join(location, 'a.jpg'),
                         'adb://usb/storage/emulated/0/DCIM/a.jpg')
        self.assertEqual(locations.parent(location), 'adb://usb/storage/emulated/0')
        self.assertEqual(locations.backend_type(location), 'adb')
        self.assertIn('source only', locations.destination_error('adb://usb/x'))


class AdbProcessTests(unittest.TestCase):
    def test_binary_override_and_environment(self):
        with patch.dict(os.environ, {'ERAWAN_ADB': str(FAKE_ADB), 'ANDROID_SERIAL': 'X'}):
            os.chmod(FAKE_ADB, 0o755)
            self.assertEqual(adb.binary(), str(FAKE_ADB))
            env = adb.environment()
            self.assertNotIn('ANDROID_SERIAL', env)
            self.assertEqual((env['ADB_MDNS'], env['ADB_MDNS_AUTO_CONNECT']), ('0', '0'))
        with patch.dict(os.environ, {'ERAWAN_ADB': '/nonexistent/adb'}):
            with self.assertRaisesRegex(RuntimeError, 'not an executable'):
                adb.binary()
        with patch.dict(os.environ, {'PATH': '/nonexistent'}, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'ERAWAN_ADB'):
                adb.binary()

    def test_parse_devices_states(self):
        rows = adb.parse_devices(
            'List of devices attached\n' + READY +
            'R5CW71XXXXX unauthorized usb:3-2 transport_id:3\n'
            'ABC no permissions (missing udev rules? user is in the plugdev group); see '
            '[http://developer.android.com/tools/device.html] usb:1-4 transport_id:4\n'
            '192.168.4.61:44355 device product:husky model:Pixel_8_Pro device:husky '
            'transport_id:5\n')
        self.assertEqual([(row['serial'], row['state'], row['usb']) for row in rows],
                         [(SERIAL, 'device', '3-1'), ('R5CW71XXXXX', 'unauthorized', '3-2'),
                          ('ABC', 'no permissions', '1-4'),
                          ('192.168.4.61:44355', 'device', None)])
        self.assertEqual(rows[0]['model'], 'Pixel 8 Pro')

    def test_resolve_usb_serial_and_change(self):
        two = READY + 'R5CW71XXXXX device usb:3-2 model:Galaxy_A54 transport_id:3\n'
        wifi = '192.168.4.61:44355 device model:Pixel_8_Pro transport_id:5\n'
        with tempfile.TemporaryDirectory() as directory:
            with FakePhone(Path(directory)) as fake:
                self.assertEqual(adb.resolve('adb://usb/sdcard'), SERIAL)
                self.assertEqual(adb.resolve(f'adb://{SERIAL}/sdcard'), SERIAL)
                fake.devices.write_text(wifi)
                with self.assertRaisesRegex(adb.PhoneUnavailable, 'ready on USB'):
                    adb.resolve('adb://usb/sdcard')
                with self.assertRaisesRegex(adb.PhoneUnavailable, 'not attached'):
                    adb.resolve(f'adb://{SERIAL}/sdcard')
                fake.devices.write_text(two)
                with self.assertRaisesRegex(ValueError, 'Several phones'):
                    adb.resolve('adb://usb/sdcard')
                fake.devices.write_text('R5CW71XXXXX device usb:3-2 model:Galaxy_A54\n')
                with self.assertRaises(adb.PhoneEndpointChanged) as caught:
                    adb.resolve('adb://usb/sdcard', expected=SERIAL)
                self.assertIn('started with  3A131FDJG005WF', str(caught.exception))
                self.assertIn('now attached  R5CW71XXXXX', str(caught.exception))
                fake.devices.write_text(f'{SERIAL} unauthorized usb:3-1\n')
                with self.assertRaisesRegex(adb.PhoneUnavailable, 'unauthorized'):
                    adb.resolve(f'adb://{SERIAL}/sdcard')
            self.assertFalse(any(call[:1] == ['connect'] or 'connect' in call
                                 for call in fake.calls()))


if __name__ == '__main__':
    unittest.main()
