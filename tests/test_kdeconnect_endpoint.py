"""KDE Connect phone endpoints: spelling, the D-Bus layer, mounting, the doctor and a job.

No phone and no KDE Connect daemon are needed: tests/fixtures/fake_busctl.py stands
in for busctl and a daemon, and the "mount" is a plain directory the test fills,
listed in a fake mount table while the fake daemon has it mounted.
"""

from contextlib import redirect_stderr, redirect_stdout
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import select
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings
from unittest.mock import call, patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
FAKE_BUSCTL = Path(__file__).resolve().parent / 'fixtures' / 'fake_busctl.py'
FAKE_ADB = Path(__file__).resolve().parent / 'fixtures' / 'fake_adb.py'
STALL_FUSE = Path(__file__).resolve().parent / 'fixtures' / 'stall_fuse.py'
ERAWAN = Path(__file__).resolve().parents[1] / 'bin' / 'erawan'
sys.path.insert(0, str(BIN))
import adb_endpoint  # noqa: E402
import adb_transport  # noqa: E402
import backup  # noqa: E402
import docker_endpoint  # noqa: E402
import kdeconnect_endpoint as kde  # noqa: E402
import kdeconnect_transport  # noqa: E402
import locations  # noqa: E402
import phone  # noqa: E402
import plan  # noqa: E402
import progress  # noqa: E402
import quarantine  # noqa: E402
from remote_source import KdeConnectSource, PhoneSource, source_from_location  # noqa: E402

DEVICE = '3c0ced8d48eb48be817773b3034137a7'
OTHER = '9f00aa11bb22cc33dd44ee55ff667788'
NAME = 'Pixel 8 Pro'
ALLOWED = set(kde.READ_METHODS + kde.MOUNT_METHODS)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class FakeKdeConnect:
    """Point ERAWAN_BUSCTL at the fake client, with a daemon state file, a mount
    table and a call log. ``devices`` maps an id to its fields; each device's
    mount point is ``root/mnt/ID``."""

    def __init__(self, root: Path, devices=None, daemon=True):
        self.root = root
        self.state = root / 'kdeconnect.json'
        self.mountinfo = root / 'mountinfo'
        self.log = root / 'busctl.log'
        self.mountinfo.write_text('')
        if devices is None:
            devices = {DEVICE: {'name': NAME}}
        for device_id, fields in devices.items():
            fields.setdefault('mount_point', str(root / 'mnt' / device_id))
            fields.setdefault('address', '192.168.4.35')
            Path(fields['mount_point']).mkdir(parents=True, exist_ok=True)
        self.write({'daemon': daemon, 'devices': devices})
        self.patches = [patch.dict(os.environ, {
            'ERAWAN_BUSCTL': str(FAKE_BUSCTL), 'FAKE_KDECONNECT_STATE': str(self.state),
            'FAKE_MOUNTINFO': str(self.mountinfo), 'FAKE_BUSCTL_LOG': str(self.log),
            'ERAWAN_ADB': str(FAKE_ADB), 'ERAWAN_COORDINATOR_CLI': ''}),
            patch.object(kde, 'MOUNTINFO', self.mountinfo)]

    def write(self, value):
        self.state.write_text(json.dumps(value))

    def read(self):
        return json.loads(self.state.read_text())

    def update(self, device_id, **fields):
        value = self.read()
        value['devices'][device_id].update(fields)
        self.write(value)

    def drop(self, device_id=DEVICE):
        """The phone leaves Wi-Fi: the sshfs mount dies and the daemon says so."""
        value = self.read()
        value['devices'][device_id]['mounted'] = False
        self.write(value)
        self.mountinfo.write_text('')

    def __enter__(self):
        os.chmod(FAKE_BUSCTL, 0o755)
        for item in self.patches:
            item.start()
        return self

    def __exit__(self, *exc):
        for item in reversed(self.patches):
            item.stop()

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def methods(self):
        found = []
        for argv in self.calls():
            rest = [item for item in argv if not item.startswith('--')]
            if rest and rest[0] == 'call':
                found.append(rest[4])
        return found


class SpellingTests(unittest.TestCase):
    def test_split_normalize_join_parent(self):
        root = f'kdeconnect://{NAME}/storage/emulated/0/Download'
        self.assertEqual(kde.split(root + '/'), (NAME, '/storage/emulated/0/Download'))
        self.assertEqual(kde.normalize(f'kdeconnect://{NAME}/sdcard/Download/'), root)
        self.assertEqual(kde.join(root, 'Big Brother [AU] S17E01.mkv'),
                         root + '/Big Brother [AU] S17E01.mkv')
        self.assertEqual(kde.parent(root + '/x'), root)
        self.assertEqual(kde.parent(root, root), root)
        self.assertEqual(kde.parent(f'kdeconnect://{DEVICE}/storage'), f'kdeconnect://{DEVICE}/')
        self.assertEqual(kde.bound(root, DEVICE),
                         f'kdeconnect://{DEVICE}/storage/emulated/0/Download')

    def test_unsafe_paths_are_refused_like_adb_and_docker(self):
        cases = {'kdeconnect://phone/../etc': 'empty, . or .. path components',
                 'kdeconnect://phone/a//b': 'empty, . or .. path components',
                 'kdeconnect://phone/a/./b': 'empty, . or .. path components',
                 'kdeconnect://phone/line\nfeed': 'control characters',
                 'kdeconnect://phone/del\x7f': 'control characters',
                 'kdeconnect://phone': 'must be kdeconnect://DEVICE/absolute/path',
                 'kdeconnect:///storage': 'must be kdeconnect://DEVICE/absolute/path',
                 'kdeconnect:// Pixel/storage': 'cannot start or end with a space'}
        for bad, message in cases.items():
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, message.replace('.', r'\.')):
                    kde.split(bad)
                if 'components' in message or 'control' in message:
                    rest = bad[len('kdeconnect://'):]
                    for module, scheme in ((docker_endpoint, 'docker://'),
                                           (adb_endpoint, 'adb://')):
                        with self.assertRaisesRegex(ValueError, message.replace('.', r'\.')):
                            module.split(scheme + rest)
        for child in ('', '.', '..', 'a/b', 'tab\there'):
            with self.subTest(child=child), self.assertRaises(ValueError):
                kde.join('kdeconnect://phone/storage', child)

    def test_locations_treat_kdeconnect_as_its_own_kind(self):
        location = f'kdeconnect://{NAME}/sdcard/DCIM'
        self.assertFalse(locations.is_remote(location))
        self.assertEqual(locations.normalize(location),
                         f'kdeconnect://{NAME}/storage/emulated/0/DCIM')
        self.assertEqual(locations.join(location, 'a.jpg'),
                         f'kdeconnect://{NAME}/storage/emulated/0/DCIM/a.jpg')
        self.assertEqual(locations.backend_type(location), 'kdeconnect')
        self.assertIn('backup source only', locations.destination_error(location))
        self.assertEqual(quarantine.destination_kind(location), 'kdeconnect')
        with self.assertRaisesRegex(ValueError, 'source only'):
            quarantine.quarantine_root(location, 'job')

    def test_mount_table_rows_give_the_phone_address(self):
        with tempfile.TemporaryDirectory() as directory:
            table = Path(directory) / 'mountinfo'
            table.write_text(
                '356 236 0:69 / /run/user/1000/3c0c rw,nosuid,nodev,relatime shared:610 - '
                'fuse.sshfs kdeconnect@192.168.4.35:/ rw,user_id=1000,group_id=1000\n'
                '357 236 0:70 / /run/user/1000/with\\040space rw - fuse.sshfs '
                'kdeconnect@[fe80::1]:/ rw\n'
                '358 236 0:71 / /mnt/disk rw - ext4 /dev/sda1 rw\n')
            with patch.object(kde, 'MOUNTINFO', table):
                self.assertEqual(kde.mount_entry('/run/user/1000/3c0c'),
                                 {'fstype': 'fuse.sshfs', 'source': 'kdeconnect@192.168.4.35:/',
                                  'address': '192.168.4.35'})
                self.assertEqual(kde.mount_entry('/run/user/1000/with space')['address'],
                                 'fe80::1')
                self.assertIsNone(kde.mount_entry('/mnt/disk')['address'])
                self.assertIsNone(kde.mount_entry('/nowhere'))
                self.assertFalse(kde.is_live('/nowhere'))


class ProbeTests(unittest.TestCase):
    def test_classify_names_only_this_hosts_own_rejection(self):
        self.assertEqual(kde.classify('192.168.4.35', '192.168.4.10', None, errno.EPERM), 'local')
        self.assertEqual(kde.classify('192.168.4.35', '192.168.4.10', None, errno.EACCES),
                         'local')
        self.assertEqual(kde.classify('192.168.4.35', '192.168.4.10', '192.168.4.10', None),
                         'local')
        self.assertEqual(kde.classify('192.168.4.35', '192.168.4.10', '127.0.0.1', None),
                         'local')
        self.assertEqual(kde.classify('192.168.4.35', '192.168.4.10', '192.168.4.35', None),
                         'remote')
        self.assertEqual(kde.classify('192.168.4.35', '192.168.4.10', '192.168.4.1', None),
                         'remote')
        self.assertEqual(kde.classify('192.168.4.35', '192.168.4.10', None, errno.ECONNREFUSED),
                         'none')
        self.assertEqual(kde.classify('192.168.4.35', '192.168.4.10', None, None), 'none')

    def test_offender_is_read_from_the_extended_error(self):
        error = struct.pack('=IBBBBII', errno.ECONNREFUSED, kde.SO_EE_ORIGIN_ICMP, 3, 13, 0, 0, 0)
        offender = struct.pack('=HH4s8x', socket.AF_INET, 0, socket.inet_aton('192.168.4.10'))
        message = [(socket.IPPROTO_IP, getattr(socket, 'IP_RECVERR', 11), error + offender)]
        self.assertEqual(kde._offender(message), '192.168.4.10')
        local = struct.pack('=IBBBBII', 0, 1, 0, 0, 0, 0, 0)  # SO_EE_ORIGIN_LOCAL
        self.assertIsNone(kde._offender([(socket.IPPROTO_IP, 11, local + offender)]))

    def test_real_kernel_error_queue_against_loopback(self):
        # Loopback's own port-unreachable comes from the probed address itself:
        # the kernel path works, and the verdict is "remote", not this host's firewall.
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        sock.close()
        local, offender, send_errno = kde._udp_probe('127.0.0.1', port, 2.0)
        self.assertEqual((local, offender, send_errno), ('127.0.0.1', '127.0.0.1', None))
        self.assertEqual(kde.probe('127.0.0.1', port=port, deadline=2.0)['verdict'], 'remote')


class DbusTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def test_resolve_by_id_name_and_case_and_change(self):
        devices = {DEVICE: {'name': NAME}, OTHER: {'name': 'Moto G', 'reachable': False}}
        with FakeKdeConnect(self.root, devices) as fake:
            self.assertEqual(kde.resolve(f'kdeconnect://{DEVICE}/x'), DEVICE)
            self.assertEqual(kde.resolve(f'kdeconnect://{NAME}/x'), DEVICE)
            self.assertEqual(kde.resolve('kdeconnect://pixel 8 pro/x'), DEVICE)
            self.assertEqual(kde.resolve('kdeconnect://Moto G/x'), OTHER)
            with self.assertRaisesRegex(adb_endpoint.PhoneUnavailable, 'No paired'):
                kde.resolve('kdeconnect://Galaxy/x')
            with self.assertRaisesRegex(adb_endpoint.PhoneEndpointChanged, 'started with'):
                kde.resolve(f'kdeconnect://{NAME}/x', expected=OTHER)
            fake.update(OTHER, name=NAME)
            with self.assertRaisesRegex(ValueError, 'Several paired'):
                kde.resolve(f'kdeconnect://{NAME}/x')
            fake.update(OTHER, paired=False)
            self.assertEqual(kde.resolve(f'kdeconnect://{NAME}/x'), DEVICE)
            for argv in fake.calls():
                self.assertIn('--auto-start=no', argv)
            self.assertLessEqual(set(fake.methods()), ALLOWED)

    def test_missing_daemon_and_switched_off(self):
        with FakeKdeConnect(self.root, daemon=False):
            with self.assertRaisesRegex(adb_endpoint.PhoneUnavailable, 'not running'):
                kde.resolve(f'kdeconnect://{NAME}/x')
            found = kde.phones()
            self.assertEqual((found['daemon'], found['phones']), (False, []))
            self.assertIn('not running', found['problem'])
        with patch.dict(os.environ, {'ERAWAN_BUSCTL': ''}):
            self.assertFalse(kde.phones()['enabled'])
            with self.assertRaisesRegex(RuntimeError, 'switched off'):
                kde.device_names()

    def test_unknown_methods_are_never_sent(self):
        for method in ('unpair', 'requestPairing', 'setPluginEnabled', 'shareUrl', 'startBrowsing'):
            with self.subTest(method=method), self.assertRaisesRegex(ValueError, 'never calls'):
                kde.call('/modules/kdeconnect', kde.DAEMON_INTERFACE, method)

    def test_mount_remount_and_refusals(self):
        with FakeKdeConnect(self.root) as fake:
            point = kde.mount(DEVICE)
            self.assertEqual(point, str(self.root / 'mnt' / DEVICE))
            self.assertTrue(kde.is_live(point))
            self.assertEqual(fake.methods().count('mountAndWait'), 1)
            kde.mount(DEVICE)  # live: no second mount
            self.assertEqual(fake.methods().count('mountAndWait'), 1)
            # The daemon still says mounted, but the kernel no longer lists it.
            fake.mountinfo.write_text('')
            kde.mount(DEVICE)
            self.assertEqual(fake.methods().count('unmount'), 1)
            self.assertEqual(fake.methods().count('mountAndWait'), 2)
            fake.drop()
            fake.update(DEVICE, reachable=False)
            with self.assertRaisesRegex(adb_endpoint.PhoneUnavailable, 'open KDE Connect'):
                kde.mount(DEVICE)
            fake.update(DEVICE, reachable=True, mount_fails=True,
                        mount_error='Permissions missing: filesystem access')
            with self.assertRaisesRegex(adb_endpoint.PhoneUnavailable, 'Permissions missing'):
                kde.mount(DEVICE)
            fake.update(DEVICE, mount_fails=False, sftp=False)
            with self.assertRaisesRegex(adb_endpoint.PhoneUnavailable, 'Filesystem expose'):
                kde.mount(DEVICE)
            self.assertLessEqual(set(fake.methods()), ALLOWED)

    def test_a_daemon_call_that_times_out_mid_run_is_the_phone_being_away(self):
        # Step 17 on the real Pixel: Wi-Fi off during a batch made the daemon answer
        # "Connection timed out", which escaped as a bare RuntimeError (exit 2, a usage dump).
        for method in ('isMounted', 'unmount', 'mountAndWait'):
            with self.subTest(method=method), FakeKdeConnect(self.root) as fake:
                kde.mount(DEVICE)
                fake.mountinfo.write_text('')  # stale: the kernel no longer serves it
                fake.update(DEVICE, call_fails=[method])
                with self.assertRaisesRegex(adb_endpoint.PhoneUnavailable,
                                            'lost the phone.*Connection timed out.*open KDE'):
                    kde.mount(DEVICE)


NO_REJECTION = {'port': kde.PORT, 'verdict': 'none', 'detail': 'no rejection seen'}
LOCAL_REJECTION = {'address': '192.168.4.35', 'port': kde.PORT, 'verdict': 'local',
                   'detail': 'Operation not permitted'}
PROBED = [call('192.168.4.35', deadline=kde.PROBE_DEADLINE)]  # one probe, within the deadline


def stale_mount(fake, device_id=DEVICE):
    """The kernel still lists the phone's sshfs mount (its address), but the phone is away."""
    point = fake.read()['devices'][device_id]['mount_point']
    fake.mountinfo.write_text(f'100 25 0:100 / {point} rw - fuse.sshfs '
                              'kdeconnect@192.168.4.35:/ rw\n')
    fake.update(device_id, mounted=True, reachable=False)


class PhoneDoctorTests(unittest.TestCase):
    def listing(self, devices=None, *arguments, daemon=True, adb=True, prepare=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'devices.txt').write_text('')
            with FakeKdeConnect(root, devices, daemon) as fake, \
                 patch.object(adb_endpoint, 'SYSFS', root / 'no-sysfs'), \
                 patch.dict(os.environ, {'FAKE_ADB_DEVICES': str(root / 'devices.txt')}), \
                 patch.object(kde, 'probe', side_effect=lambda address, **_: {
                     'address': address, **NO_REJECTION}):
                if not adb:
                    os.environ['ERAWAN_ADB'] = str(root / 'missing-adb')
                if prepare:
                    prepare(fake)
                os.chmod(FAKE_ADB, 0o755)
                output, errors = io.StringIO(), io.StringIO()
                with redirect_stdout(output), redirect_stderr(errors):
                    code = phone.main(list(arguments))
                methods = fake.methods()
        self.assertNotIn('mountAndWait', methods)  # the doctor never mounts
        self.assertNotIn('unmount', methods)
        self.assertNotIn('getMountError', methods)  # stale after a good mount: never read
        return code, output.getvalue(), errors.getvalue()

    def test_reachable_phone_with_the_use_it_line(self):
        code, output, _ = self.listing()
        self.assertEqual(code, 0)
        self.assertIn('📱 Android phones', output)
        self.assertIn('📶 KDE Connect phones', output)
        self.assertIn(f'● reachable    {NAME}  {DEVICE}', output)
        self.assertIn('not mounted (a backup job mounts it)', output)
        self.assertIn(f"erawan backup plan 'kdeconnect://{NAME}/storage/emulated/0/DCIM' DEST",
                      output)

    def test_unreachable_without_an_address_gets_both_pieces_of_advice(self):
        code, output, _ = self.listing({DEVICE: {'name': NAME, 'reachable': False}})
        self.assertEqual(code, 0)
        self.assertIn('○ unreachable', output)
        self.assertIn('Open KDE Connect, on the same Wi-Fi as this computer.', output)
        self.assertIn('kdeconnect-cli --refresh', output)
        self.assertIn('TCP and UDP 1714–1764', output)

    def test_unreachable_with_a_known_address_reports_the_probe(self):
        code, output, _ = self.listing(prepare=stale_mount)
        self.assertIn('○ unreachable', output)
        self.assertIn('(probe to 192.168.4.35: no rejection seen)', output)

    def test_firewall_rejection_is_named(self):
        with tempfile.TemporaryDirectory() as directory:
            with FakeKdeConnect(Path(directory)) as fake, \
                 patch.object(kde, 'probe', return_value={
                     'address': '192.168.4.35', 'port': 1716, 'verdict': 'local',
                     'detail': 'Operation not permitted'}) as probed:
                stale_mount(fake)
                found = kde.phones()
                self.assertEqual(probed.call_args_list, PROBED)
        self.assertEqual(found['phones'][0]['state'], 'firewall')
        text = phone.kdeconnect_report(found)
        self.assertIn('✗ firewall', text)
        self.assertIn("Blocked by this host's firewall: a probe to 192.168.4.35 port 1716\n",
                      text)
        self.assertIn('was rejected here (Operation not permitted).', text)
        self.assertIn('Allow TCP and UDP 1714–1764 to and from 192.168.4.35', text)

    def test_a_reachable_phone_is_never_probed(self):
        with tempfile.TemporaryDirectory() as directory:
            with FakeKdeConnect(Path(directory)), patch.object(kde, 'probe') as probed:
                kde.phones()
        probed.assert_not_called()

    def test_a_live_mount_is_never_probed(self):
        with tempfile.TemporaryDirectory() as directory:
            with FakeKdeConnect(Path(directory)) as fake, patch.object(kde, 'probe') as probed:
                kde.mount(DEVICE)
                found = kde.phones()
        probed.assert_not_called()
        self.assertTrue(found['phones'][0]['mounted'])

    def test_a_reachable_phone_with_a_dead_mount_is_probed_and_the_firewall_named(self):
        # Step 18 on the real Pixel, after the first call: a reject rule for the phone's
        # address, the daemon still says reachable and mounted, the kernel still lists the
        # sshfs row (so the address is known), but its root no longer answers.
        def dead_mount(fake):
            point = fake.read()['devices'][DEVICE]['mount_point']
            stale_mount(fake)
            fake.update(DEVICE, reachable=True)
            os.rmdir(point)  # stat of the mount root fails, as on a dead sshfs
        with tempfile.TemporaryDirectory() as directory:
            with FakeKdeConnect(Path(directory)) as fake, \
                 patch.object(kde, 'probe', return_value=LOCAL_REJECTION) as probed:
                dead_mount(fake)
                found = kde.phones()
                self.assertEqual(probed.call_args_list, PROBED)
        item = found['phones'][0]
        self.assertEqual((item['state'], item['reachable'], item['mounted']),
                         ('firewall', True, False))
        text = phone.kdeconnect_report(found)
        self.assertIn('✗ firewall', text)
        self.assertIn("Blocked by this host's firewall: a probe to 192.168.4.35 port 1716", text)
        self.assertIn('Allow TCP and UDP 1714–1764 to and from 192.168.4.35', text)
        self.assertNotIn('Use it:', text)
        # No rejection seen: still reachable, and the advice stays the plain one.
        code, output, _ = self.listing(prepare=dead_mount)
        self.assertIn('● reachable', output)
        self.assertIn('not mounted (a backup job mounts it)', output)

    def test_a_stale_mount_error_is_never_shown_under_a_phone_that_is_not_mounted(self):
        # Step 14 on the real Pixel: getMountError still said "Permissions missing" after
        # mountAndWait had succeeded, so phone list gave a false "Fix, on the phone" hint.
        code, output, _ = self.listing(
            {DEVICE: {'name': NAME, 'mount_error': 'Permissions missing: filesystem access'}})
        self.assertIn('not mounted (a backup job mounts it)', output)
        self.assertNotIn('Permissions missing', output)
        self.assertNotIn('Fix, on the phone', output)
        code, output, _ = self.listing(
            {DEVICE: {'name': NAME, 'mount_error': 'Permissions missing: filesystem access'}},
            '--json')
        self.assertNotIn('mount_error', json.loads(output)['kdeconnect']['phones'][0])

    def test_no_sftp_no_daemon_no_pairing_and_other_device_types(self):
        code, output, _ = self.listing({DEVICE: {'name': NAME, 'sftp': False}})
        self.assertIn('▲ no-sftp', output)
        self.assertIn('Filesystem expose ON', output)
        code, output, _ = self.listing(daemon=False)
        self.assertEqual(code, 0)
        self.assertIn('KDE Connect daemon is not running', output)
        self.assertIn('apt install kdeconnect', output)
        code, output, _ = self.listing({DEVICE: {'name': NAME, 'paired': False},
                                        OTHER: {'name': 'Desk', 'type': 'desktop'}})
        self.assertIn('No phone paired with KDE Connect.', output)

    def test_json_and_a_missing_adb(self):
        code, output, _ = self.listing(None, '--json')
        found = json.loads(output)
        self.assertEqual(found['kdeconnect']['phones'][0]['id'], DEVICE)
        self.assertEqual(found['kdeconnect']['phones'][0]['state'], 'reachable')
        code, output, errors = self.listing(adb=False)
        self.assertEqual(code, 0, errors)
        self.assertIn('adb is not installed', output)
        self.assertIn('● reachable', output)

    def test_switched_off_section_is_omitted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'devices.txt').write_text('')
            with patch.dict(os.environ, {'ERAWAN_BUSCTL': '', 'ERAWAN_ADB': str(FAKE_ADB),
                                         'FAKE_ADB_DEVICES': str(root / 'devices.txt'),
                                         'ERAWAN_COORDINATOR_CLI': ''}), \
                 patch.object(adb_endpoint, 'SYSFS', root), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(phone.main([]), 0)
        self.assertNotIn('KDE Connect', out.getvalue())


def blocking_stat(point):
    """A stat command for kde.STAT_COMMAND that answers for every path but ``point``,
    whose stat blocks for 30 s, as on a half-dead sshfs."""
    return (sys.executable, '-c',
            'import os, stat, sys, time\n'
            'blocked, path = sys.argv[1:]\n'
            'if path == blocked:\n'
            '    time.sleep(30)\n'
            'sys.exit(0 if stat.S_ISDIR(os.stat(path).st_mode) else 3)', str(point))


class DoctorDeadlineTests(unittest.TestCase):
    """Step 18's hang: the first phone list with a reject rule ran past 60 s.

    Two ways it could block, each reproduced here with fakes: a stat of the mount
    root that never returns (a half-dead sshfs), and a daemon that answers every
    call slowly. Each runs ``phones()`` in a worker thread so that a regression
    shows as a failed bound, not as a test run that never ends.
    """

    GUARD = 8.0  # seconds; a failure guard only

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def timed_phones(self):
        result, started = {}, time.monotonic()

        def work():
            result['found'] = kde.phones()
            result['took'] = time.monotonic() - started
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(self.GUARD)
        self.assertFalse(worker.is_alive(),
                         f'phones() still running after {self.GUARD:g} s: it is not bounded')
        return result['found'], result['took']

    def test_a_stat_that_never_returns_is_abandoned_and_the_firewall_named(self):
        with FakeKdeConnect(self.root) as fake, \
             patch.object(kde, 'STAT_TIMEOUT', 0.3), \
             patch.object(kde, 'probe', return_value=LOCAL_REJECTION) as probed:
            point = fake.read()['devices'][DEVICE]['mount_point']
            stale_mount(fake)
            fake.update(DEVICE, reachable=True)  # the daemon has not noticed
            with patch.object(kde, 'STAT_COMMAND', blocking_stat(point)):
                found, took = self.timed_phones()
        self.assertLess(took, 0.3 + 3.0)
        self.assertEqual(probed.call_args_list, PROBED)
        item = found['phones'][0]
        self.assertEqual((item['state'], item['mounted'], item['mount_stalled']),
                         ('firewall', False, True))
        self.assertIsNone(found['problem'])

    def test_a_stalled_mount_without_a_rejection_says_it_does_not_answer(self):
        with FakeKdeConnect(self.root) as fake, \
             patch.object(kde, 'STAT_TIMEOUT', 0.3), \
             patch.object(kde, 'probe', side_effect=lambda address, **_: {
                 'address': address, **NO_REJECTION}):
            point = fake.read()['devices'][DEVICE]['mount_point']
            stale_mount(fake)
            fake.update(DEVICE, reachable=True)
            with patch.object(kde, 'STAT_COMMAND', blocking_stat(point)):
                found, _ = self.timed_phones()
        text = phone.kdeconnect_report(found)
        self.assertIn('● reachable', text)
        self.assertIn(f'mounted at {point},\n' + phone.INDENT +
                      'but the mount does not answer (a backup job remounts it)', text)
        self.assertTrue(found['phones'][0]['mount_stalled'])
        self.assertFalse(found['phones'][0]['mounted'])

    def test_mount_does_not_hang_on_a_stat_that_never_returns(self):
        with FakeKdeConnect(self.root) as fake, patch.object(kde, 'STAT_TIMEOUT', 0.3):
            point = kde.mount(DEVICE)
            outcome, started = {}, time.monotonic()

            def work():
                try:
                    kde.mount(DEVICE)
                except Exception as exc:  # noqa: BLE001 - the test checks which
                    outcome['error'] = exc
                outcome['took'] = time.monotonic() - started
            with patch.object(kde, 'STAT_COMMAND', blocking_stat(point)):
                worker = threading.Thread(target=work, daemon=True)
                worker.start()
                worker.join(self.GUARD)
                self.assertFalse(worker.is_alive(),
                                 f'mount() still running after {self.GUARD:g} s')
            self.assertIsInstance(outcome.get('error'), adb_endpoint.PhoneUnavailable)
            self.assertLess(outcome['took'], 2 * 0.3 + 3.0)
            self.assertEqual(fake.methods().count('unmount'), 1)

    def test_a_slow_daemon_cannot_stretch_the_listing_past_the_deadline(self):
        # Three phones and a daemon that takes 0.6 s per answer: 13 calls, about 8 s
        # unbounded. The deadline stops the listing and says so.
        devices = {f'{index:032x}': {'name': f'Phone {index}'} for index in (1, 2, 3)}
        with FakeKdeConnect(self.root, devices) as fake, \
             patch.object(kde, 'DOCTOR_DEADLINE', 1.5):
            value = fake.read()
            value['delay'] = 0.6
            fake.write(value)
            found, took = self.timed_phones()
        self.assertLess(took, 1.5 + 2.0)
        self.assertIn('stopped after 1.5 seconds', found['problem'])
        text = phone.kdeconnect_report(found)
        self.assertIn('note: KDE Connect was too slow', text)
        self.assertNotIn('No phone paired', text)
        self.assertNotIn('apt install kdeconnect', text)


def fuse_available() -> bool:
    return (sys.platform.startswith('linux') and shutil.which('fusermount3') is not None
            and os.access('/dev/fuse', os.R_OK | os.W_OK))


class StalledFuse:
    """A real FUSE mount that holds every request for ``hold`` seconds, like a
    half-dead sshfs (tests/fixtures/stall_fuse.py), unmounted on exit."""

    def __init__(self, root: Path, hold: float, fsname='kdeconnect@phone.invalid:/'):
        self.point = root / 'stalled'
        self.point.mkdir()
        self.hold, self.fsname = hold, fsname

    def __enter__(self):
        self.server = subprocess.Popen(
            [sys.executable, str(STALL_FUSE), str(self.point), str(self.hold), self.fsname],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
        if self.server.stdout.readline().strip() != 'ready':
            self.server.kill()
            self.server.wait()
            raise unittest.SkipTest('could not mount the stand-in FUSE filesystem')
        return self

    def __exit__(self, *exc):
        # Ending the server aborts the connection, which releases anything still held.
        self.server.terminate()
        self.server.wait()
        self.server.stdout.close()
        subprocess.run(['fusermount3', '-u', '-z', str(self.point)], check=False,
                       stdin=subprocess.DEVNULL, capture_output=True)


@unittest.skipUnless(fuse_available(), 'needs /dev/fuse and fusermount3 (no root)')
class StalledMountExitTests(unittest.TestCase):
    """Step 28, second cycle, on the Pixel: phone list printed at 5.18 s but the
    process lived until about 38 s, and SIGABRT did not end it.

    The stand-in is a real FUSE mount whose server reads each request and never
    answers, as sshfs does while its ssh link is dead. A thread that stats it waits
    in the kernel, where not even SIGKILL ends the wait, and the process cannot
    finish exiting until it does.
    """

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def test_the_stand_in_holds_a_process_with_a_stat_thread_open(self):
        # Guards the stand-in itself: if this stops lingering, the test below proves nothing.
        child = ('import os, sys, threading\n'
                 't = threading.Thread(target=os.stat, args=(sys.argv[1],), daemon=True)\n'
                 't.start(); t.join(0.3)\n'
                 'print("printed", t.is_alive(), flush=True)\n')
        with StalledFuse(self.root, hold=4) as fuse:
            started = time.monotonic()
            result = subprocess.run([sys.executable, '-c', child, str(fuse.point)],
                                    capture_output=True, text=True, timeout=30)
            took = time.monotonic() - started
        self.assertEqual(result.stdout.strip(), 'printed True')
        self.assertGreater(took, 3.0, 'the stand-in did not stall a stat thread')

    def test_phone_list_exits_at_once_on_a_mount_that_does_not_answer(self):
        with StalledFuse(self.root, hold=30) as fuse:
            state = self.root / 'kdeconnect.json'
            state.write_text(json.dumps({'daemon': True, 'devices': {DEVICE: {
                'name': NAME, 'mount_point': str(fuse.point), 'mounted': True}}}))
            os.chmod(FAKE_BUSCTL, 0o755)
            env = dict(os.environ, ERAWAN_BUSCTL=str(FAKE_BUSCTL),
                       FAKE_KDECONNECT_STATE=str(state), ERAWAN_ADB=str(self.root / 'no-adb'),
                       ERAWAN_COORDINATOR_CLI='')
            started = time.monotonic()
            result = subprocess.run([str(ERAWAN), 'phone', 'list'], capture_output=True,
                                    text=True, env=env, timeout=60, stdin=subprocess.DEVNULL)
            took = time.monotonic() - started
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('but the mount does not answer (a backup job remounts it)', result.stdout)
        self.assertLess(took, kde.STAT_TIMEOUT + 3.0,
                        f'phone list took {took:.1f} s against a 30 s stall: something '
                        'waited for the stalled stat after printing')


class StatChildTests(unittest.TestCase):
    """The mount's root is stat'ed in a child process that is abandoned on timeout."""

    def test_answers_for_a_folder_a_file_and_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'file').write_text('x')
            self.assertIs(kde._is_dir_within(folder, 5.0), True)
            self.assertIs(kde._is_dir_within(folder / 'file', 5.0), False)
            self.assertIs(kde._is_dir_within(folder / 'missing', 5.0), False)

    def test_a_stat_that_blocks_30_s_is_killed_abandoned_and_reaped_later(self):
        sleeper = (sys.executable, '-c', 'import time; time.sleep(30)')
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(kde, 'STAT_COMMAND', sleeper), \
             warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            started = time.monotonic()
            self.assertIsNone(kde._is_dir_within(directory, 0.3))
            self.assertLess(time.monotonic() - started, 0.3 + 2.0)
            self.assertEqual(len(kde._abandoned), 1)
            pid = kde._abandoned[0]
        self.assertEqual([str(item.message) for item in caught], [])
        # The kill ends this stand-in at once (on a dead sshfs, when sshfs gives up).
        # Wait for that without reaping it, then the next stat must reap it.
        handle = os.pidfd_open(pid)
        try:
            waiter = select.poll()
            waiter.register(handle, select.POLLIN)
            self.assertTrue(waiter.poll(5000), 'the killed stat child did not end')
        finally:
            os.close(handle)
        self.assertEqual(Path(f'/proc/{pid}/stat').read_text().split(') ')[1][0], 'Z')
        with tempfile.TemporaryDirectory() as directory:
            self.assertIs(kde._is_dir_within(directory, 5.0), True)
        self.assertEqual(kde._abandoned, [])
        self.assertFalse(Path(f'/proc/{pid}').exists())


class KdeConnectJobTests(unittest.TestCase):
    """A whole backup run through the fake daemon and mount, through backup.main."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.fake = FakeKdeConnect(self.root)
        self.fake.__enter__()
        self.mount_point = self.root / 'mnt' / DEVICE
        self.phone_root = self.mount_point / 'storage' / 'emulated' / '0' / 'Download' / 'torrents'
        (self.phone_root / 'Season 17').mkdir(parents=True)
        (self.phone_root / 'Big Brother [AU] S17E01.mkv').write_bytes(b'one' * 1000)
        (self.phone_root / 'Season 17' / 'E02 (final).mkv').write_bytes(b'two' * 2000)
        (self.phone_root / 'notes.txt').write_text('three\n')
        for path in self.phone_root.rglob('*'):
            os.utime(path, (1_700_000_000, 1_700_000_000))
        self.lock_phone(True)
        self.card = self.root / 'card'
        self.card.mkdir()
        self.dest = self.card / 'phone-test'
        self.state = self.root / 'state'
        self.location = f'kdeconnect://{NAME}/storage/emulated/0/Download/torrents'

    def lock_phone(self, locked):
        """Make the phone's files read-only, so any write would fail the test."""
        for path in sorted(self.phone_root.rglob('*'), reverse=True) + [self.phone_root]:
            mode = path.stat().st_mode
            path.chmod(mode & ~0o222 if locked else mode | 0o200)

    def tearDown(self):
        self.lock_phone(False)
        self.fake.__exit__()
        self.directory.cleanup()

    def snapshot(self):
        return sorted((str(path.relative_to(self.phone_root)), path.stat().st_size,
                       path.stat().st_mtime_ns, sha(path))
                      for path in self.phone_root.rglob('*') if path.is_file())

    def run_backup(self, *extra):
        arguments = ['backup.py', self.location, str(self.dest), '--state-dir',
                     str(self.state), '--dest-mount', str(self.card), *extra]
        errors = io.StringIO()
        with patch.object(Path, 'is_mount', lambda path: path in (self.card, Path('/'))), \
             patch.object(sys, 'argv', arguments), redirect_stdout(io.StringIO()) as output, \
             redirect_stderr(errors):
            try:
                code = backup.main()
            except SystemExit as exc:
                code = exc.code
        self.output = output.getvalue()
        return code, errors.getvalue()

    def test_run_mounts_copies_verifies_and_leaves_the_phone_unchanged(self):
        before = self.snapshot()
        code, errors = self.run_backup()
        self.assertEqual(code, 0, errors)
        self.assertIn('SHA-256 of each copy equals the SHA-256 of the bytes read through KDE '
                      'Connect', self.output)
        for name, *_ in before:
            self.assertEqual(sha(self.dest / name), sha(self.phone_root / name))
            self.assertEqual((self.dest / name).stat().st_mtime_ns,
                             (self.phone_root / name).stat().st_mtime_ns)
        self.assertEqual(self.snapshot(), before)
        status = json.loads((self.state / 'status.json').read_text())
        self.assertEqual((status['phase'], status['verified_files'], status['transport'],
                          status['phone_id'], status['verification_mode']),
                         ('complete', 3, 'kdeconnect', DEVICE, 'hash'))
        binding = json.loads((self.state / 'job.json').read_text())
        self.assertEqual((binding['transport'], binding['source_phone_id']), ('kdeconnect', DEVICE))
        verified = json.loads((self.state / 'phone-verified.json').read_text())
        self.assertEqual({name: record['sha256'] for name, record in verified.items()},
                         {name: digest for name, _, _, digest in before})
        self.assertFalse((self.dest / '.erawan-partial').exists())
        self.assertEqual(self.fake.methods().count('mountAndWait'), 1)
        self.assertLessEqual(set(self.fake.methods()), ALLOWED)
        lines = progress.route_lines(status)
        self.assertIn(f'📱 SOURCE  {self.location} · {NAME} over KDE Connect', lines[0])

        # A rerun copies nothing again, and an exclusion prunes only the job's own copy.
        with patch.object(kdeconnect_transport, 'copy_one') as copied:
            code, errors = self.run_backup()
        self.assertEqual(code, 0, errors)
        copied.assert_not_called()
        (self.state / 'exclude.txt').write_text('notes.txt\n')
        unrelated = self.dest / 'mine.txt'
        unrelated.write_text('not from the phone')
        code, errors = self.run_backup()
        self.assertEqual(code, 0, errors)
        self.assertFalse((self.dest / 'notes.txt').exists())
        self.assertTrue(unrelated.exists())
        self.assertEqual(self.snapshot(), before)

    def test_content_mode_reads_each_file_twice(self):
        reads = []
        real = adb_endpoint.local_sha256

        def counting(path):
            reads.append(Path(path))
            return real(path)

        with patch.object(kdeconnect_transport, 'local_sha256', counting):
            code, errors = self.run_backup('--verify-mode', 'content')
        self.assertEqual(code, 0, errors)
        self.assertEqual(sorted(path.name for path in reads if self.phone_root in path.parents),
                         sorted(['Big Brother [AU] S17E01.mkv', 'E02 (final).mkv', 'notes.txt']))
        status = json.loads((self.state / 'status.json').read_text())
        self.assertEqual(status['verification_mode'], 'content')

    def test_a_copy_that_differs_is_never_published(self):
        with patch.object(adb_transport.adb_endpoint, 'local_sha256', return_value='0' * 64):
            code, errors = self.run_backup()
        self.assertEqual(code, 2)
        self.assertIn('differs from the phone', errors)
        self.assertFalse((self.dest / 'Big Brother [AU] S17E01.mkv').exists())
        self.assertFalse((self.dest / 'Season 17' / 'E02 (final).mkv').exists())
        self.assertFalse((self.state / 'phone-verified.json').exists())

    def test_dropped_mount_is_remounted_and_the_batch_retried(self):
        real = kdeconnect_transport.copy_one
        dropped = []

        def flaky(source, target, name):
            if not dropped:
                dropped.append(name)
                self.fake.drop()
                raise OSError(errno.ENOTCONN, 'Transport endpoint is not connected')
            return real(source, target, name)

        with patch.object(kdeconnect_transport, 'copy_one', flaky):
            code, errors = self.run_backup()
        self.assertEqual(code, 0, errors)
        self.assertEqual(len(dropped), 1)
        self.assertEqual(self.fake.methods().count('mountAndWait'), 2)
        self.assertEqual(len(list(self.dest.rglob('*.mkv'))), 2)

    def test_phone_gone_stops_the_job_and_a_rerun_resumes(self):
        def gone(source, target, name):
            self.fake.drop()
            self.fake.update(DEVICE, reachable=False)
            raise OSError(errno.ENOTCONN, 'Transport endpoint is not connected')

        with patch.object(kdeconnect_transport, 'copy_one', gone):
            code, errors = self.run_backup()
        self.assertEqual(code, 4, errors)
        self.assertIn('Stopped after batch 0 of 1', errors)
        self.assertIn('Open KDE Connect on the phone, on the same Wi-Fi', errors)
        self.assertIn('Nothing was deleted.', errors)
        self.fake.update(DEVICE, reachable=True)
        code, errors = self.run_backup()
        self.assertEqual(code, 0, errors)

    def test_another_phone_answering_for_the_name_stops_the_job(self):
        real = kde.resolve
        seen = []

        def switching(location, expected=None):
            if expected is not None:
                seen.append(expected)
            if len(seen) > 1:
                value = self.fake.read()
                value['devices'][DEVICE]['paired'] = False
                value['devices'][OTHER] = {'name': NAME, 'mount_point': str(self.root / 'o')}
                self.fake.write(value)
            return real(location, expected=expected)

        with patch.object(adb_transport, 'BATCH_FILES', 1), patch.object(kde, 'resolve', switching):
            code, errors = self.run_backup()
        self.assertEqual(code, 4, errors)
        self.assertIn('Stopped after batch 1 of 3', errors)
        self.assertIn(f'the phone behind kdeconnect://{NAME} changed', errors)
        self.assertIn('Use kdeconnect://ID/... to bind a job to one phone.', errors)
        code, errors = self.run_backup()
        self.assertEqual(code, 2)
        self.assertIn('changed', errors)

    def test_unsupported_options_are_refused(self):
        for extra, message in ((['--delete-source-after-verify'], 'unavailable'),
                               (['--verify-mode', 'size'], 'SHA-256'),
                               (['--require-mount'], '--require-mount'),
                               (['--allow-managed', 'X1'], 'adb://'),
                               (['--quarantine-days', '7'], '--quarantine-days')):
            with self.subTest(extra=extra):
                code, errors = self.run_backup(*extra)
                self.assertEqual(code, 2)
                self.assertIn(message, errors)
        self.assertEqual(self.fake.methods().count('mountAndWait'), 0)

    def test_plan_lists_files_and_how_they_are_verified(self):
        arguments = ['plan.py', self.location, str(self.dest)]
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', arguments), redirect_stdout(output), \
             redirect_stderr(errors):
            plan.main()
        rows = [line.split('\t') for line in output.getvalue().splitlines()[1:]]
        copies = sorted(path for _, action, path, _ in rows if action == 'COPY_OR_SKIP')
        self.assertEqual(copies, ['Big Brother [AU] S17E01.mkv', 'Season 17/E02 (final).mkv',
                                  'notes.txt'])
        text = errors.getvalue()
        self.assertIn(f'PHONE\t📱 {NAME} {DEVICE} · KDE Connect over Wi-Fi · mounted at '
                      f'{self.mount_point}', text)
        self.assertIn('3 files in 1 batches', text)
        self.assertIn('PHONE_VERIFY\tSHA-256 of the bytes read through the mount', text)
        self.assertIn('PHONE_SOURCE\tnever modified', text)

    def test_source_object_and_catalog(self):
        source = source_from_location(self.location)
        self.assertIsInstance(source, KdeConnectSource)
        self.assertIsInstance(source, PhoneSource)
        self.assertEqual((source.device_id, source.requested), (DEVICE, NAME))
        self.assertTrue(source.is_dir())
        inventory = source.load_inventory()
        self.assertEqual(set(inventory), {'Big Brother [AU] S17E01.mkv',
                                          'Season 17/E02 (final).mkv', 'notes.txt'})
        self.assertEqual(inventory['notes.txt']['size'], 6)
        self.lock_phone(False)
        (self.phone_root / 'link').symlink_to('notes.txt')
        with self.assertRaisesRegex(ValueError, 'special file or link'):
            kde.catalog(self.phone_root)
        (self.phone_root / 'link').unlink()
        with self.assertRaisesRegex(ValueError, 'Not a folder'):
            kde.catalog(self.phone_root / 'missing')


class CliTests(unittest.TestCase):
    def test_help_names_the_kdeconnect_source(self):
        import subprocess
        cli = BIN / 'erawan'
        for command in (['backup', 'run', '--help'], ['backup', 'plan', '--help']):
            result = subprocess.run([str(cli), *command], capture_output=True, text=True,
                                    check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('kdeconnect://DEVICE/path', ' '.join(result.stdout.split()))
        result = subprocess.run([str(cli), 'phone', 'list', '--help'], capture_output=True,
                                text=True, check=False)
        self.assertIn('KDE Connect', result.stdout)
        self.assertIn('ERAWAN_BUSCTL', result.stdout)


if __name__ == '__main__':
    unittest.main()
