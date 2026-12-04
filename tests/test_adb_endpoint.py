"""Android phone endpoints: spelling, adb parsing, the phone doctor, and a phone job.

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
import types
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
FAKE_ADB = Path(__file__).resolve().parent / 'fixtures' / 'fake_adb.py'
FAKE_COORDINATOR = Path(__file__).resolve().parent / 'fixtures' / 'fake_coordinator.py'
sys.path.insert(0, str(BIN))
import adb_endpoint as adb  # noqa: E402
import adb_transport  # noqa: E402
import backup  # noqa: E402
import docker_endpoint  # noqa: E402
import locations  # noqa: E402
import phone  # noqa: E402
import plan  # noqa: E402
import wizard  # noqa: E402
from remote_source import AdbSource, source_from_location  # noqa: E402

SERIAL = '3A131FDJG005WF'
READY = f'{SERIAL}       device usb:3-1 product:husky model:Pixel_8_Pro device:husky transport_id:2\n'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class FakePhone:
    """Point ERAWAN_ADB at the fake client with a devices file and a command log.

    The device coordinator's CLI is switched off unless ``coordinator`` is a list
    of device records (or a CLI path); then ERAWAN_COORDINATOR_CLI names the fake
    coordinator, which answers in ``coordinator_mode`` (ok, fail or hang).
    """

    def __init__(self, root: Path, devices=READY, coordinator=None, coordinator_mode='ok'):
        self.root = root
        self.devices = root / 'devices.txt'
        self.log = root / 'adb.log'
        self.coordinator_log = root / 'coordinator.log'
        self.devices.write_text(devices)
        env = {'ERAWAN_ADB': str(FAKE_ADB),
               'FAKE_ADB_DEVICES': str(self.devices),
               'FAKE_ADB_LOG': str(self.log),
               'ERAWAN_COORDINATOR_CLI': '',
               'ERAWAN_BUSCTL': ''}  # KDE Connect off: tests/test_kdeconnect_endpoint.py
        if isinstance(coordinator, str):
            env['ERAWAN_COORDINATOR_CLI'] = coordinator
        elif coordinator is not None:
            records = root / 'coordinator.json'
            records.write_text(json.dumps(coordinator))
            env.update(ERAWAN_COORDINATOR_CLI=str(FAKE_COORDINATOR),
                       FAKE_COORDINATOR_DEVICES=str(records),
                       FAKE_COORDINATOR_MODE=coordinator_mode,
                       FAKE_COORDINATOR_LOG=str(self.coordinator_log))
        self.patch = patch.dict(os.environ, env)

    def __enter__(self):
        os.chmod(FAKE_ADB, 0o755)
        os.chmod(FAKE_COORDINATOR, 0o755)
        adb._FIND_MODE.clear()
        adb._COORDINATOR.clear()
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def coordinator_calls(self):
        if not self.coordinator_log.exists():
            return []
        return [json.loads(line) for line in self.coordinator_log.read_text().splitlines()]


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


def fake_sysfs(root: Path, port: str, *, adb_interface: bool, serial=SERIAL,
               usb_id=('18d1', '4ee1'), name='Pixel 8 Pro'):
    device = root / port
    device.mkdir(parents=True)
    for key, value in (('idVendor', usb_id[0]), ('idProduct', usb_id[1]),
                       ('serial', serial), ('product', name)):
        (device / key).write_text(value + '\n')
    mtp = root / port / f'{port}:1.0'
    mtp.mkdir()
    for key, value in (('bInterfaceClass', '06'), ('bInterfaceSubClass', '01'),
                       ('bInterfaceProtocol', '01'), ('interface', 'MTP')):
        (mtp / key).write_text(value + '\n')
    if adb_interface:
        interface = root / port / f'{port}:1.1'
        interface.mkdir()
        for key, value in (('bInterfaceClass', 'ff'), ('bInterfaceSubClass', '42'),
                           ('bInterfaceProtocol', '01'), ('interface', 'ADB Interface')):
            (interface / key).write_text(value + '\n')


class PhoneDoctorTests(unittest.TestCase):
    def listing(self, devices, build, *arguments):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sysfs = root / 'sysfs'
            sysfs.mkdir()
            build(sysfs)
            with FakePhone(root, devices), patch.object(adb, 'SYSFS', sysfs):
                output, errors = io.StringIO(), io.StringIO()
                with redirect_stdout(output), redirect_stderr(errors):
                    code = phone.main(list(arguments))
        return code, output.getvalue(), errors.getvalue()

    def test_none_attached(self):
        code, output, _ = self.listing('', lambda sysfs: None)
        self.assertEqual(code, 0)
        self.assertIn('No phone on USB.', output)
        code, output, _ = self.listing('', lambda sysfs: None, '--json')
        self.assertEqual(json.loads(output)['phones'], [])
        self.assertEqual(json.loads(output)['server'], 'user')

    def test_mtp_only_names_the_usb_debugging_switch(self):
        code, output, _ = self.listing('', lambda sysfs: fake_sysfs(sysfs, '3-1',
                                                                     adb_interface=False))
        self.assertEqual(code, 0)
        self.assertIn('▲ mtp-only', output)
        self.assertIn('18d1:4ee1', output)
        self.assertIn('USB debugging ON', output)
        self.assertIn('Wireless debugging is a different switch', output)

    def test_unauthorized_then_ready(self):
        build = lambda sysfs: fake_sysfs(sysfs, '3-1', adb_interface=True)
        code, output, _ = self.listing(f'{SERIAL} unauthorized usb:3-1 transport_id:2\n', build)
        self.assertIn('✗ unauthorized', output)
        self.assertIn('tap Allow', output)
        code, output, _ = self.listing(READY, build, '--json')
        phones = json.loads(output)['phones']
        self.assertEqual([(item['state'], item['serial'], item['port']) for item in phones],
                         [('ready', SERIAL, '3-1')])

    def test_adb_interface_held_elsewhere_is_busy_and_wifi_is_listed(self):
        build = lambda sysfs: fake_sysfs(sysfs, '3-1', adb_interface=True)
        code, output, _ = self.listing('192.168.4.61:44355 device model:Pixel_8_Pro\n',
                                       build)
        self.assertIn('○ busy', output)
        self.assertIn('Erawan never touches a phone another server holds', output)
        self.assertIn('○ wifi', output)

    def test_wait_uses_the_adb_event_not_a_sleep(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sysfs = root / 'sysfs'
            sysfs.mkdir()
            with FakePhone(root, '') as fake, patch.object(adb, 'SYSFS', sysfs):
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(phone.main(['--wait', '--timeout', '5']), 0)
            self.assertIn(['wait-for-usb-device'], fake.calls())


OTHER_SERIAL = '9B0000XYZ123'
OTHER = f'{OTHER_SERIAL}       device usb:3-2 product:x model:Moto_G device:x transport_id:3\n'
COORDINATED = [{'id': 'phone-pixel-8-pro', 'serial': SERIAL, 'model': 'Pixel 8 Pro'},
               {'id': 'chromecast-test-01', 'serial': '2628105GN0GT7C', 'model': 'Chromecast'}]


class CoordinatorTests(unittest.TestCase):
    """Phones the device coordinator lists are hands-off: marked, never connected to."""

    def listing(self, devices, *arguments, coordinator=COORDINATED, mode='ok', timeout=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sysfs = root / 'sysfs'
            sysfs.mkdir()
            fake_sysfs(sysfs, '3-1', adb_interface=True)
            if OTHER_SERIAL in devices:
                fake_sysfs(sysfs, '3-2', adb_interface=True, serial=OTHER_SERIAL, name='Moto G')
            with FakePhone(root, devices, coordinator, mode) as fake, \
                 patch.object(adb, 'SYSFS', sysfs), \
                 patch.object(adb, 'COORDINATOR_TIMEOUT', timeout or adb.COORDINATOR_TIMEOUT):
                output, errors = io.StringIO(), io.StringIO()
                with redirect_stdout(output), redirect_stderr(errors):
                    code = phone.main(list(arguments))
                calls = types.SimpleNamespace(adb=fake.calls(),
                                              coordinator=fake.coordinator_calls())
                return code, output.getvalue(), errors.getvalue(), calls

    def test_listed_phone_is_marked_and_never_connected_to(self):
        code, output, errors, fake = self.listing(READY)
        self.assertEqual(code, 0, errors)
        self.assertIn('◇ managed', output)
        self.assertIn('Managed by the coordinator (hands-off)', output)
        self.assertIn('phone-pixel-8-pro', output)
        self.assertNotIn('● ready', output)
        self.assertNotIn('erawan backup plan', output)
        self.assertEqual(fake.coordinator, [{'argv': ['devices'], 'json': 'true'}])
        self.assertFalse([call for call in fake.adb if SERIAL in call])
        self.assertEqual({call[0] for call in fake.adb}, {'devices'})

    def test_json_names_the_state_and_the_coordinator(self):
        code, output, _, _ = self.listing(READY, '--json')
        data = json.loads(output)
        self.assertEqual([(item['state'], item['serial'], item['coordinator_id'])
                          for item in data['phones'] if item['serial'] == SERIAL],
                         [('managed', SERIAL, 'phone-pixel-8-pro')])
        self.assertEqual(data['coordinator'], str(FAKE_COORDINATOR))

    def test_unlisted_phone_is_unaffected(self):
        code, output, errors, fake = self.listing(READY + OTHER)
        self.assertEqual(code, 0, errors)
        self.assertIn('◇ managed', output)
        self.assertIn(f'erawan backup plan adb://{OTHER_SERIAL}/', output)
        self.assertTrue([call for call in fake.adb if OTHER_SERIAL in call])
        self.assertFalse([call for call in fake.adb if SERIAL in call])
        code, output, _, _ = self.listing(READY, coordinator=COORDINATED[1:])
        self.assertNotIn('managed', output)
        self.assertIn('● ready', output)

    def test_managed_phone_that_only_the_usb_bus_shows_is_still_marked(self):
        code, output, _, fake = self.listing('')
        self.assertIn('◇ managed', output)
        self.assertNotIn('busy', output)
        self.assertEqual(fake.adb, [['devices', '-l']])

    def test_missing_cli_degrades_silently(self):
        code, output, errors, _ = self.listing(READY, coordinator='/nonexistent/chromecast')
        self.assertEqual(code, 0)
        self.assertIn('● ready', output)
        self.assertNotIn('managed', output)
        self.assertEqual(errors, '')
        code, output, _, _ = self.listing(READY, '--json', coordinator='/nonexistent/chromecast')
        self.assertIsNone(json.loads(output)['coordinator'])

    def test_failing_cli_degrades_with_a_note(self):
        code, output, errors, _ = self.listing(READY, mode='fail')
        self.assertEqual(code, 0)
        self.assertIn('● ready', output)
        self.assertIn("could not read the device coordinator's list", errors)
        self.assertIn('exit 1', errors)

    def test_hanging_cli_is_cut_off_by_the_timeout(self):
        code, output, errors, _ = self.listing(READY, mode='hang', timeout=1)
        self.assertEqual(code, 0)
        self.assertIn('● ready', output)
        self.assertIn('no answer within 1 seconds', errors)

    def test_unparseable_answer_degrades_with_a_note(self):
        with tempfile.TemporaryDirectory() as directory:
            stub = Path(directory) / 'chromecast'
            stub.write_text('#!/bin/sh\necho "not json"\n')
            stub.chmod(0o755)
            code, output, errors, _ = self.listing(READY, coordinator=str(stub))
        self.assertEqual(code, 0)
        self.assertIn('● ready', output)
        self.assertIn('unreadable answer', errors)

    def test_adb_location_for_a_managed_phone_is_refused_before_any_adb_call(self):
        with tempfile.TemporaryDirectory() as directory:
            with FakePhone(Path(directory), READY, COORDINATED) as fake:
                for location in (f'adb://{SERIAL}/sdcard', 'adb://usb/sdcard'):
                    with self.assertRaisesRegex(adb.PhoneManaged,
                                                'managed by the device coordinator'):
                        adb.resolve(location)
                with self.assertRaises(adb.PhoneManaged):
                    AdbSource(f'adb://{SERIAL}/sdcard')
                self.assertEqual(fake.calls(), [] if not fake.calls() else
                                 [call for call in fake.calls() if call == ['devices', '-l']])
                self.assertFalse([call for call in fake.calls() if SERIAL in call])

    def test_usb_alias_skips_a_managed_phone_for_the_unmanaged_one(self):
        with tempfile.TemporaryDirectory() as directory:
            with FakePhone(Path(directory), READY + OTHER, COORDINATED):
                self.assertEqual(adb.resolve('adb://usb/sdcard'), OTHER_SERIAL)

    def test_browser_offers_only_unmanaged_phones(self):
        import browser
        with tempfile.TemporaryDirectory() as directory:
            with FakePhone(Path(directory), READY + OTHER, COORDINATED), \
                 patch.object(adb, 'SYSFS', Path(directory) / 'none'):
                self.assertEqual([phone['serial'] for phone in browser.ready_phones()],
                                 [OTHER_SERIAL])

    def test_lookup_is_reused_within_the_ttl(self):
        with tempfile.TemporaryDirectory() as directory:
            with FakePhone(Path(directory), READY + OTHER, COORDINATED) as fake:
                adb.resolve('adb://usb/sdcard')
                adb.resolve(f'adb://{OTHER_SERIAL}/sdcard')
                self.assertEqual(len(fake.coordinator_calls()), 1)

    def test_allowed_serial_passes_resolve_by_name_and_by_usb(self):
        with tempfile.TemporaryDirectory() as directory:
            with FakePhone(Path(directory), READY, COORDINATED):
                self.assertEqual(adb.resolve(f'adb://{SERIAL}/sdcard', allow_managed=(SERIAL,)),
                                 SERIAL)
                self.assertEqual(adb.resolve('adb://usb/sdcard', allow_managed=[SERIAL]), SERIAL)
                self.assertEqual(adb.resolve('adb://usb/sdcard', expected=SERIAL,
                                             allow_managed=(SERIAL,)), SERIAL)

    def test_allow_matches_the_exact_serial_only(self):
        with tempfile.TemporaryDirectory() as directory:
            with FakePhone(Path(directory), READY + OTHER, COORDINATED):
                for allowed in ((OTHER_SERIAL,), ('*',), (SERIAL[:-1],), (SERIAL.lower(),),
                                (SERIAL + 'X',), ('usb',), ('all',)):
                    with self.subTest(allowed=allowed):
                        with self.assertRaises(adb.PhoneManaged):
                            adb.resolve(f'adb://{SERIAL}/sdcard', allow_managed=allowed)
                # An allowed managed phone is eligible for adb://usb, and then competes
                # with the other ready phone like any second phone does.
                with self.assertRaisesRegex(ValueError, 'Several phones are ready on USB'):
                    adb.resolve('adb://usb/sdcard', allow_managed=(SERIAL,))
                self.assertEqual(adb.resolve('adb://usb/sdcard', allow_managed=(OTHER_SERIAL,)),
                                 OTHER_SERIAL)

    def test_refusal_names_the_override(self):
        with tempfile.TemporaryDirectory() as directory:
            with FakePhone(Path(directory), READY, COORDINATED):
                with self.assertRaisesRegex(adb.PhoneManaged,
                                            f'--allow-managed {SERIAL}'):
                    adb.resolve(f'adb://{SERIAL}/sdcard')

    def test_phone_list_ignores_the_override_and_still_shows_managed(self):
        with tempfile.TemporaryDirectory() as directory:
            with FakePhone(Path(directory), READY, COORDINATED):
                adb.resolve(f'adb://{SERIAL}/sdcard', allow_managed=(SERIAL,))
                self.assertEqual([(row['state'], row['serial']) for row in adb.phones()
                                  if row['serial'] == SERIAL], [('managed', SERIAL)])
        code, output, errors, _ = self.listing(READY)
        self.assertIn('◇ managed', output)

    def test_allow_managed_values_are_validated(self):
        self.assertEqual(adb.parse_allow_managed(None), ([], False))
        self.assertEqual(adb.parse_allow_managed([SERIAL, OTHER_SERIAL, SERIAL]),
                         ([SERIAL, OTHER_SERIAL], False))
        self.assertEqual(adb.parse_allow_managed(['OFF']), ([], True))
        for bad in ('', ' ', 'a b', 'a\tb', 'a\nb', 'a\x7fb', 'a/b', '/', '*', 'abc*', 'a?',
                    '[a]', 'usb', 'USB', 'all', 'ALL'):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, '--allow-managed .* is not an adb serial'):
                    adb.parse_allow_managed([bad])
        with self.assertRaisesRegex(ValueError, 'cannot be combined'):
            adb.parse_allow_managed(['off', SERIAL])


class AllowManagedJobTests(unittest.TestCase):
    """--allow-managed through backup run and backup plan, against the fake phone and coordinator."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.phone_root = self.root / 'phone' / 'Download'
        self.phone_root.mkdir(parents=True)
        (self.phone_root / 'notes.txt').write_text('three\n')
        self.mount = self.root / 'card'
        self.mount.mkdir()
        self.dest = self.mount / 'phone-test'
        self.state = self.root / 'state'
        self.location = f'adb://{SERIAL}{self.phone_root}'
        self.fake = FakePhone(self.root, READY + OTHER, COORDINATED)
        self.fake.__enter__()

    def tearDown(self):
        self.fake.__exit__()
        self.directory.cleanup()

    def run_backup(self, *extra, source=None):
        arguments = ['backup.py', source or self.location, str(self.dest), '--state-dir',
                     str(self.state), '--dest-mount', str(self.mount), *extra]
        errors = io.StringIO()
        with patch.object(Path, 'is_mount', lambda path: path in (self.mount, Path('/'))), \
             patch.object(sys, 'argv', arguments), redirect_stdout(io.StringIO()), \
             redirect_stderr(errors):
            try:
                code = backup.main()
            except SystemExit as exc:
                code = exc.code
        return code, errors.getvalue()

    def run_plan(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', ['plan.py', *arguments]), redirect_stdout(output), \
             redirect_stderr(errors):
            try:
                code = plan.main()
            except SystemExit as exc:
                code = exc.code
        return code, output.getvalue(), errors.getvalue()

    def saved(self):
        return json.loads((self.state / 'options.json').read_text())

    def test_managed_phone_is_refused_without_the_flag(self):
        code, errors = self.run_backup()
        self.assertEqual(code, 2)
        self.assertIn('managed by the device coordinator', errors)
        self.assertIn(f'--allow-managed {SERIAL}', errors)
        self.assertFalse(self.state.exists())
        self.assertFalse(self.dest.exists())
        self.assertFalse([call for call in self.fake.calls() if SERIAL in call])

    def test_another_serial_does_not_unlock_the_phone(self):
        code, errors = self.run_backup('--allow-managed', OTHER_SERIAL)
        self.assertEqual(code, 2)
        self.assertIn('managed by the device coordinator', errors)
        self.assertFalse(self.state.exists())

    def test_flag_lets_the_phone_through_and_is_saved_and_survives_a_resume(self):
        code, errors = self.run_backup('--allow-managed', SERIAL)
        self.assertEqual(code, 0, errors)
        self.assertEqual((self.dest / 'notes.txt').read_text(), 'three\n')
        self.assertEqual(self.saved()['allow_managed'], [SERIAL])
        log = (self.state / 'runner.log').read_text()
        self.assertIn(f'Phone {SERIAL} is managed by the device coordinator; '
                      'this job overrides that', log)
        # Resume without the flag: the saved allowance still applies and is kept.
        (self.dest / 'notes.txt').unlink()
        code, errors = self.run_backup()
        self.assertEqual(code, 0, errors)
        self.assertEqual((self.dest / 'notes.txt').read_text(), 'three\n')
        self.assertEqual(self.saved()['allow_managed'], [SERIAL])
        # A different job (another state directory) does not inherit it.
        code, errors = self.run_backup(
            '--state-dir', str(self.root / 'elsewhere'))
        self.assertEqual(code, 2)
        self.assertIn('managed by the device coordinator', errors)

    def test_saved_allowance_is_found_for_an_automatic_job_name(self):
        named = self.root / 'jobs'
        base = ['backup.py', self.location, str(self.dest), '--dest-mount', str(self.mount)]

        def run(*extra):
            errors = io.StringIO()
            with patch.object(Path, 'is_mount', lambda path: path in (self.mount, Path('/'))), \
                 patch.object(sys, 'argv', base + list(extra)), \
                 redirect_stdout(io.StringIO()), redirect_stderr(errors):
                try:
                    return backup.main(), errors.getvalue()
                except SystemExit as exc:
                    return exc.code, errors.getvalue()

        with patch.object(backup, 'named_state_root', lambda: named):
            self.assertEqual(run()[0], 2)
            self.assertEqual(run('--allow-managed', SERIAL)[0], 0)
            (self.dest / 'notes.txt').unlink()
            code, errors = run()
            self.assertEqual(code, 0, errors)
        self.assertEqual((self.dest / 'notes.txt').read_text(), 'three\n')

    def test_off_removes_the_saved_serials_even_when_the_run_is_refused(self):
        self.assertEqual(self.run_backup('--allow-managed', SERIAL)[0], 0)
        self.assertEqual(self.run_backup('--allow-managed', OTHER_SERIAL)[0], 0)
        self.assertEqual(self.saved()['allow_managed'], sorted([SERIAL, OTHER_SERIAL]))
        code, errors = self.run_backup('--allow-managed', 'off')
        self.assertEqual(code, 2)
        self.assertIn('managed by the device coordinator', errors)
        self.assertNotIn('allow_managed', self.saved())
        code, errors = self.run_backup()
        self.assertEqual(code, 2)

    def test_bad_values_and_non_phone_sources_are_refused(self):
        for bad in ('', 'a b', 'a/b', '*', 'usb', 'all'):
            with self.subTest(bad=bad):
                code, errors = self.run_backup('--allow-managed', bad)
                self.assertEqual(code, 2)
                self.assertIn('is not an adb serial', errors)
                self.assertFalse(self.state.exists())
        code, errors = self.run_backup('--allow-managed', 'off', '--allow-managed', SERIAL)
        self.assertEqual(code, 2)
        self.assertIn('cannot be combined', errors)
        local = self.root / 'local'
        local.mkdir()
        code, errors = self.run_backup('--allow-managed', SERIAL, source=str(local))
        self.assertEqual(code, 2)
        self.assertIn('applies only to an Android phone', errors)

    def test_plan_prints_the_override_line_and_refuses_without_it(self):
        code, _, errors = self.run_plan(self.location, str(self.dest))
        self.assertEqual(code, 2)
        self.assertIn('managed by the device coordinator', errors)
        code, output, errors = self.run_plan(self.location, str(self.dest),
                                             '--allow-managed', SERIAL)
        self.assertIn(f'ALLOW_MANAGED\t{SERIAL} is managed by the device coordinator '
                      '(phone-pixel-8-pro); this job overrides that', errors)
        self.assertIn('COPY_OR_SKIP', output)
        self.assertNotIn('unused', errors)

    def test_plan_flags_an_allowed_serial_that_matches_nothing_as_unused(self):
        unmanaged = f'adb://{OTHER_SERIAL}{self.phone_root}'
        code, _, errors = self.run_plan(unmanaged, str(self.dest), '--allow-managed', SERIAL,
                                        '--allow-managed', 'NOSUCHPHONE')
        self.assertIn(f'ALLOW_MANAGED\t{SERIAL} unused: this job copies from {OTHER_SERIAL}',
                      errors)
        self.assertIn(f'ALLOW_MANAGED\tNOSUCHPHONE unused: this job copies from {OTHER_SERIAL}',
                      errors)
        code, _, errors = self.run_plan(unmanaged, str(self.dest), '--allow-managed',
                                        OTHER_SERIAL)
        self.assertIn(f'{OTHER_SERIAL} unused: the device coordinator does not list this phone',
                      errors)
        # The run itself accepts an unknown serial silently.
        code, errors = self.run_backup('--allow-managed', 'NOSUCHPHONE', source=unmanaged)
        self.assertEqual(code, 0, errors)
        self.assertNotIn('NOSUCHPHONE', errors)

    def test_plan_of_a_saved_job_reads_the_saved_serials(self):
        self.assertEqual(self.run_backup('--allow-managed', SERIAL)[0], 0)
        code, _, errors = self.run_plan('--state-dir', str(self.state))
        self.assertIn(f'ALLOW_MANAGED\t{SERIAL} is managed by the device coordinator', errors)
        code, _, errors = self.run_plan('--state-dir', str(self.state), '--allow-managed', 'off')
        self.assertEqual(code, 2)
        self.assertIn('managed by the device coordinator', errors)

    def test_plan_refuses_the_flag_for_a_local_source(self):
        local = self.root / 'local'
        local.mkdir()
        code, _, errors = self.run_plan(str(local), str(self.dest), '--allow-managed', SERIAL)
        self.assertEqual(code, 2)
        self.assertIn('applies only to an Android phone', errors)

    def test_job_readers_use_the_saved_serials(self):
        from remote_source import saved_allow_managed
        self.assertEqual(saved_allow_managed(self.state), ())
        self.assertEqual(self.run_backup('--allow-managed', SERIAL)[0], 0)
        self.assertEqual(saved_allow_managed(self.state), (SERIAL,))
        source = source_from_location(self.location, allow_managed=saved_allow_managed(self.state))
        self.assertEqual(source.serial, SERIAL)
        source.check()
        with self.assertRaises(adb.PhoneManaged):
            source_from_location(self.location)
        (self.state / 'options.json').write_text('not json')
        self.assertEqual(saved_allow_managed(self.state), ())
        (self.state / 'options.json').write_text('{"allow_managed": "x"}')
        self.assertEqual(saved_allow_managed(self.state), ())


class PhoneJobTests(unittest.TestCase):
    """A whole backup run against the fake phone, through backup.main."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.phone_root = self.root / 'phone' / 'Download' / 'torrents'
        (self.phone_root / 'Season 17').mkdir(parents=True)
        (self.phone_root / 'Big Brother [AU] S17E01.mkv').write_bytes(b'one' * 1000)
        (self.phone_root / 'Season 17' / 'E02 (final).mkv').write_bytes(b'two' * 2000)
        (self.phone_root / 'notes.txt').write_text('three\n')
        self.mount = self.root / 'card'
        self.mount.mkdir()
        self.dest = self.mount / 'phone-test'
        self.state = self.root / 'state'
        self.location = f'adb://usb{self.phone_root}'
        self.fake = FakePhone(self.root)
        self.fake.__enter__()

    def tearDown(self):
        self.fake.__exit__()
        self.directory.cleanup()

    def phone_snapshot(self):
        return sorted((str(path.relative_to(self.phone_root)), path.stat().st_size,
                       path.stat().st_mtime_ns, sha(path))
                      for path in self.phone_root.rglob('*') if path.is_file())

    def run_backup(self, *extra):
        arguments = ['backup.py', self.location, str(self.dest), '--state-dir',
                     str(self.state), '--dest-mount', str(self.mount), *extra]
        errors = io.StringIO()
        with patch.object(Path, 'is_mount', lambda path: path in (self.mount, Path('/'))), \
             patch.object(sys, 'argv', arguments), redirect_stdout(io.StringIO()), \
             redirect_stderr(errors):
            try:
                code = backup.main()
            except SystemExit as exc:
                code = exc.code
        return code, errors.getvalue()

    def test_run_copies_verifies_and_leaves_the_phone_unchanged(self):
        before = self.phone_snapshot()
        code, errors = self.run_backup()
        self.assertEqual(code, 0, errors)
        for name, *_ in before:
            self.assertEqual(sha(self.dest / name), sha(self.phone_root / name))
            self.assertEqual(int((self.dest / name).stat().st_mtime),
                             int((self.phone_root / name).stat().st_mtime))
        self.assertEqual(self.phone_snapshot(), before)
        status = json.loads((self.state / 'status.json').read_text())
        self.assertEqual((status['phase'], status['verified_files'], status['transport']),
                         ('complete', 3, 'adb'))
        binding = json.loads((self.state / 'job.json').read_text())
        self.assertEqual(binding['source_phone_serial'], SERIAL)
        verified = json.loads((self.state / 'phone-verified.json').read_text())
        self.assertEqual({name: record['sha256'] for name, record in verified.items()},
                         {name: digest for name, _, _, digest in before})
        self.assertFalse((self.dest / '.erawan-partial').exists())
        calls = self.fake.calls()
        for call in calls:
            if call[0] != 'devices':
                self.assertEqual(call[:2], ['-s', SERIAL], call)
            for forbidden in ('connect', 'push', 'rm', 'kill-server', 'tcpip'):
                self.assertNotIn(forbidden, call[:3])
        shell = ' '.join(' '.join(call) for call in calls)
        self.assertNotIn(' rm ', shell)

        # A rerun copies nothing again, and an exclusion prunes only the job's own copy.
        self.fake.log.unlink()
        code, errors = self.run_backup()
        self.assertEqual(code, 0, errors)
        self.assertFalse(any('pull' in call or 'exec-out' in call for call in self.fake.calls()))
        (self.state / 'exclude.txt').write_text('notes.txt\n')
        unrelated = self.dest / 'mine.txt'
        unrelated.write_text('not from the phone')
        code, errors = self.run_backup()
        self.assertEqual(code, 0, errors)
        self.assertFalse((self.dest / 'notes.txt').exists())
        self.assertTrue(unrelated.exists())
        self.assertEqual(self.phone_snapshot(), before)

    def test_large_files_use_pull_and_small_ones_tar(self):
        with patch.object(adb, 'TAR_LIMIT', 4000):
            code, errors = self.run_backup()
        self.assertEqual(code, 0, errors)
        calls = self.fake.calls()
        pulls = [call for call in calls if 'pull' in call]
        tars = [call for call in calls if 'exec-out' in call]
        self.assertEqual(len(pulls), 1)
        self.assertTrue(pulls[0][-2].endswith('E02 (final).mkv'))
        self.assertEqual(len(tars), 1)

    def test_phone_changed_mid_job_stops_without_deleting(self):
        real = adb.resolve
        seen = []

        def switching(location, expected=None, allow_managed=()):
            if expected is not None:
                seen.append(expected)
            if len(seen) > 1:
                self.fake.devices.write_text('R5CW71XXXXX device usb:3-2 model:Galaxy_A54\n')
            return real(location, expected=expected, allow_managed=allow_managed)

        with patch.object(adb_transport, 'BATCH_FILES', 1), \
             patch.object(adb, 'resolve', switching):
            code, errors = self.run_backup()
        self.assertEqual(code, 4, errors)
        self.assertIn('Stopped after batch 1 of 3', errors)
        self.assertIn('the phone behind adb://usb changed', errors)
        self.assertIn('started with  3A131FDJG005WF', errors)
        self.assertIn('Nothing was deleted. 1 files copied and verified so far.', errors)
        status = json.loads((self.state / 'status.json').read_text())
        self.assertEqual(status['phase'], 'stopped')

        # A later run with the other phone is refused before any copy.
        code, errors = self.run_backup()
        self.assertEqual(code, 2)
        self.assertIn('changed', errors)

    def test_unsupported_options_and_destinations_are_refused(self):
        for extra, message in ((['--quarantine-days', '7'], '--quarantine-days'),
                               (['--verify-mode', 'size'], 'SHA-256'),
                               (['--delete-source-after-verify'], 'unavailable'),
                               (['--transfers', '2'], '--transfers')):
            with self.subTest(extra=extra):
                code, errors = self.run_backup(*extra)
                self.assertEqual(code, 2)
                self.assertIn(message, errors)
        arguments = ['backup.py', self.location, 'r2:bucket/phone', '--state-dir',
                     str(self.root / 'other')]
        errors = io.StringIO()
        with patch.object(sys, 'argv', arguments), redirect_stderr(errors), \
             self.assertRaises(SystemExit):
            backup.main()
        self.assertIn('local or mounted directory', errors.getvalue())

    def test_plan_lists_phone_files_and_how_they_travel(self):
        arguments = ['plan.py', f'adb://usb/{self.phone_root}'.replace('//' + '/', '//'),
                     str(self.dest)]
        arguments[1] = self.location
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', arguments), redirect_stdout(output), \
             redirect_stderr(errors):
            plan.main()
        rows = [line.split('\t') for line in output.getvalue().splitlines()[1:]]
        copies = sorted(path for _, action, path, _ in rows if action == 'COPY_OR_SKIP')
        self.assertEqual(copies, sorted(str(path.relative_to(self.phone_root))
                                        for path in self.phone_root.rglob('*')
                                        if path.is_file()))
        text = errors.getvalue()
        self.assertIn(f'PHONE\t📱', text)
        self.assertIn(SERIAL, text)
        self.assertIn('PHONE_VERIFY\tSHA-256 on the phone', text)
        self.assertIn('PHONE_SOURCE\tnever modified', text)
        self.assertIn('3 files in 1 batches', text)

    def test_source_object_and_catalog(self):
        source = source_from_location(self.location)
        self.assertIsInstance(source, AdbSource)
        self.assertEqual((source.serial, source.requested), (SERIAL, 'usb'))
        self.assertTrue(source.is_dir())
        inventory = source.load_inventory()
        self.assertEqual(set(inventory), {'Big Brother [AU] S17E01.mkv',
                                          'Season 17/E02 (final).mkv', 'notes.txt'})
        self.assertEqual(inventory['notes.txt']['size'], 6)
        hashes = adb.sha256(SERIAL, str(self.phone_root), sorted(inventory))
        self.assertEqual(hashes['notes.txt'], sha(self.phone_root / 'notes.txt'))
        (self.phone_root / 'link').symlink_to('notes.txt')
        with self.assertRaisesRegex(ValueError, 'special file or link'):
            adb.catalog(SERIAL, str(self.phone_root))

    def test_stat_fallback_when_find_lacks_printf(self):
        adb._FIND_MODE[SERIAL] = 'stat'
        inventory = adb.catalog(SERIAL, str(self.phone_root))
        self.assertEqual(inventory['Season 17/E02 (final).mkv']['size'], 6000)
        entries = adb.list_dir(SERIAL, str(self.phone_root))
        self.assertEqual({entry['name']: entry['kind'] for entry in entries},
                         {'Season 17': 'directory', 'notes.txt': 'file',
                          'Big Brother [AU] S17E01.mkv': 'file'})


class PhoneRootDestTests(unittest.TestCase):
    """--allow-root-dest for a phone source: the same rules as any local destination."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name).resolve()
        self.phone_root = self.root / 'phone' / 'DCIM'
        self.phone_root.mkdir(parents=True)
        (self.phone_root / 'IMG_1.jpg').write_bytes(b'photo' * 100)
        self.home = self.root / 'home'
        self.home.mkdir()
        self.dest = self.home / 'Phone backup'
        self.state = self.root / 'state'
        self.fake = FakePhone(self.root)
        self.fake.__enter__()
        self.environment = patch.dict(os.environ, {'HOME': str(self.home)})
        self.environment.start()

    def tearDown(self):
        self.environment.stop()
        self.fake.__exit__()
        self.directory.cleanup()

    def run_backup(self, *extra):
        arguments = ['backup.py', f'adb://usb{self.phone_root}', str(self.dest),
                     '--state-dir', str(self.state), *extra]
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(Path, 'is_mount', lambda path: path == Path('/')), \
             patch.object(backup, 'FSTAB', self.root / 'no-fstab'), \
             patch.object(sys, 'argv', arguments), redirect_stdout(output), \
             redirect_stderr(errors):
            try:
                code = backup.main()
            except SystemExit as exc:
                code = exc.code
        return code, output.getvalue() + errors.getvalue()

    def test_refused_without_the_flag_accepted_with_it_and_recorded(self):
        code, text = self.run_backup()
        self.assertEqual(code, 2)
        self.assertIn('not the root filesystem; to write to the system disk on purpose, add '
                      '--allow-root-dest', text)
        self.assertFalse(self.dest.exists())
        code, text = self.run_backup('--allow-root-dest')
        self.assertEqual(code, 0, text)
        self.assertEqual(sha(self.dest / 'IMG_1.jpg'), sha(self.phone_root / 'IMG_1.jpg'))
        self.assertIn('is on the system disk (--allow-root-dest)', text)
        binding = json.loads((self.state / 'job.json').read_text())
        self.assertIs(binding['allow_root_dest'], True)
        status = json.loads((self.state / 'status.json').read_text())
        self.assertIs(status['allow_root_dest'], True)
        code, text = self.run_backup()
        self.assertEqual(code, 2)
        self.assertIn('on the system disk (root filesystem); add --allow-root-dest to run it',
                      text)
        code, text = self.run_backup('--allow-root-dest')
        self.assertEqual(code, 0, text)

    def test_a_phone_job_outside_home_is_refused_even_with_the_flag(self):
        self.dest = self.root / 'phone-backup'
        code, text = self.run_backup('--allow-root-dest')
        self.assertEqual(code, 2)
        self.assertIn('must be a folder inside your home folder', text)
        self.assertFalse(self.dest.exists())


class BrowserAndCliTests(unittest.TestCase):
    def test_browser_lists_a_phone_folder_read_only(self):
        import browser
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'DCIM'
            (folder / 'Camera').mkdir(parents=True)
            (folder / 'a b.jpg').write_bytes(b'x' * 10)
            with FakePhone(root):
                location = f'adb://usb{folder}'
                self.assertEqual(browser.location_label(location), 'PHONE')
                entries = {entry.name: (entry.is_dir, entry.size)
                           for entry in browser.list_phone(location)}
                self.assertEqual(entries, {'Camera': (True, None), 'a b.jpg': (False, 10)})
                pane = unittest.mock.Mock(current=location)
                self.assertFalse(browser.auto_size_scan(pane))
                self.assertEqual([phone['serial'] for phone in browser.ready_phones()], [SERIAL])

    def test_phone_list_is_a_public_command(self):
        import subprocess
        cli = BIN / 'erawan'
        overview = subprocess.run([str(cli), '--help'], capture_output=True, text=True,
                                  check=False)
        self.assertIn('phone list', overview.stdout)
        result = subprocess.run([str(cli), 'phone', 'list', '--help'], capture_output=True,
                                text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('usage: erawan phone list', result.stdout)
        self.assertIn('--wait', result.stdout)
        self.assertIn('--json', result.stdout)

    def test_progress_marks_a_phone_source(self):
        import progress
        lines = progress.route_lines({'source': 'adb://usb/storage/emulated/0/DCIM',
                                      'destination': '/run/media/you/card/dcim',
                                      'phone_serial': SERIAL, 'phone_model': 'Pixel 8 Pro',
                                      'phase': 'copy_batches'})
        self.assertIn('📱 SOURCE  adb://usb/storage/emulated/0/DCIM · Pixel 8 Pro', lines[0])
        self.assertIn('💾 DEST', lines[3])


class WizardPhoneTests(unittest.TestCase):
    def test_android_phone_choice_offers_ready_phones(self):
        values = {'provider': 'local', 'dest': '/run/media/will/card/phone'}
        ready = [{'state': 'ready', 'serial': SERIAL, 'model': 'Pixel 8 Pro', 'port': '3-1'}]
        source = unittest.mock.Mock(spec=AdbSource)
        source.is_dir.return_value = True
        source.__str__ = lambda self: f'adb://{SERIAL}/storage/emulated/0/DCIM'
        with patch.object(wizard, 'interactive_menu', side_effect=[5, 0]), \
             patch.object(wizard.adb_endpoint, 'phones', return_value=ready), \
             patch.object(wizard, 'ask', return_value=f'adb://{SERIAL}/sdcard/DCIM'), \
             patch.object(wizard, 'pick_directory', return_value=None), \
             patch.object(wizard, 'source_from_location', return_value=source) as opened, \
             patch.object(wizard, 'say'):
            wizard.choose_source(values)
        opened.assert_called_with(f'adb://{SERIAL}/sdcard/DCIM', drive_docs=None)
        self.assertEqual(values['source'], f'adb://{SERIAL}/storage/emulated/0/DCIM')

    def test_android_phone_choice_needs_a_local_destination(self):
        values = {'provider': 'r2', 'dest': 'r2:bucket/photos'}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(wizard, 'interactive_menu', side_effect=[5, None]), \
             patch.object(wizard.adb_endpoint, 'phones') as listed, \
             patch.object(wizard, 'ask', return_value=directory), \
             patch.object(wizard, 'say') as said:
            wizard.choose_source(values)
            self.assertEqual(values['source'], str(Path(directory).resolve()))
        listed.assert_not_called()
        self.assertTrue(any('local or mounted directory' in str(call)
                            for call in said.call_args_list))

if __name__ == '__main__':
    unittest.main()
