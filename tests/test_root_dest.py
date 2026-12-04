"""--allow-root-dest: a local destination on the system disk, only when asked.

Plan: docs/plans/2026-12-04-allow-root-dest.md. Only ``/`` is a mount unless a
test says otherwise (``Path.is_mount`` is patched), HOME is a folder inside the
test's temporary directory, and /etc/fstab is a test file.
"""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import backup  # noqa: E402
import plan  # noqa: E402
import progress  # noqa: E402
import quarantine_cli  # noqa: E402
import rescan  # noqa: E402
from remote_source import source_from_location  # noqa: E402


class RootDestCase(unittest.TestCase):

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name).resolve()
        self.home = self.root / 'home'
        self.source = self.home / 'Documents'
        self.source.mkdir(parents=True)
        (self.source / 'a.txt').write_text('hello\n')
        self.dest = self.home / 'Backups' / 'documents'
        (self.home / 'Backups').mkdir()
        self.state = self.root / 'state'
        self.fstab = self.root / 'fstab'
        self.fstab.write_text('UUID=1234 / ext4 errors=remount-ro 0 1\n')
        self.mounts = {Path('/')}
        self.patches = [
            patch.dict(os.environ, {'HOME': str(self.home),
                                    'XDG_STATE_HOME': str(self.root / 'xdg')}),
            patch.object(Path, 'is_mount', lambda path: path in self.mounts),
            patch.object(backup, 'FSTAB', self.fstab),
            patch.object(backup, 'POLL_SECONDS', 0.01),
            patch.object(backup, 'QUIET_POLLS', 1),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        for path in self.root.rglob('*'):
            if path.is_dir() and not path.is_symlink():
                path.chmod(0o700)
        self.directory.cleanup()

    def run_backup(self, *extra, dest=None):
        arguments = ['backup.py', str(self.source), str(dest or self.dest),
                     '--state-dir', str(self.state), *extra]
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', arguments), redirect_stdout(output), \
             redirect_stderr(errors):
            try:
                code = backup.main()
            except SystemExit as exc:
                code = exc.code
        self.output, self.errors = output.getvalue(), errors.getvalue()
        return code

    def run_plan(self, *extra, dest=None):
        arguments = ['plan.py', str(self.source), str(dest or self.dest),
                     '--state-dir', str(self.state), *extra]
        errors = io.StringIO()
        with patch.object(sys, 'argv', arguments), redirect_stdout(io.StringIO()), \
             redirect_stderr(errors):
            try:
                code = plan.main() or 0
            except SystemExit as exc:
                code = exc.code
        lines = [line.split('\t', 1)[1] for line in errors.getvalue().splitlines()
                 if line.startswith('ALLOW_ROOT_DEST\t')]
        return code, lines, errors.getvalue()

    def binding(self):
        return json.loads((self.state / 'job.json').read_text())


class WithoutTheFlagTests(RootDestCase):

    def test_refused_as_today_with_a_hint_and_nothing_written(self):
        self.assertEqual(self.run_backup(), 2)
        self.assertIn('Local --dest must be below a mounted filesystem, not the root filesystem',
                      self.errors)
        self.assertIn('add --allow-root-dest', self.errors)
        self.assertFalse(self.dest.exists())
        self.assertFalse((self.state / 'job.json').exists())

    def test_dest_mount_root_is_still_refused(self):
        self.assertEqual(self.run_backup('--dest-mount', '/'), 2)
        self.assertIn('dedicated directory below --dest-mount', self.errors)

    def test_validation_helpers_refuse_as_before(self):
        with self.assertRaisesRegex(ValueError, 'not the root filesystem'):
            backup.infer_destination_mount(self.dest)
        with self.assertRaisesRegex(ValueError, 'dedicated directory below --dest-mount'):
            backup.check_local_destination(self.dest, Path('/'))
        with self.assertRaises(backup.RootFilesystemRefused):
            backup.validate_job_arguments(self.source, self.state, self.state / 'x.txt',
                                          str(self.dest), False)


class WithTheFlagTests(RootDestCase):

    def test_accepts_a_folder_in_home_and_records_it(self):
        self.assertEqual(self.run_backup('--allow-root-dest'), 0, self.errors)
        self.assertEqual((self.dest / 'a.txt').read_text(), 'hello\n')
        binding = self.binding()
        self.assertEqual(binding['destination_mount'], '/')
        self.assertIs(binding['allow_root_dest'], True)
        status = json.loads((self.state / 'status.json').read_text())
        self.assertIs(status['allow_root_dest'], True)
        self.assertIn('is on the system disk (--allow-root-dest)', self.output)
        self.assertIn('system disk (--allow-root-dest)', '\n'.join(progress.route_lines(status)))
        # The flag again: the same job runs; --dest-mount / names the same filesystem.
        self.assertEqual(self.run_backup('--allow-root-dest'), 0, self.errors)
        self.assertEqual(self.run_backup('--allow-root-dest', '--dest-mount', '/'), 0,
                         self.errors)
        self.assertEqual(self.binding()['allow_root_dest'], True)

    def test_a_rerun_without_the_flag_is_refused(self):
        self.assertEqual(self.run_backup('--allow-root-dest'), 0, self.errors)
        self.assertEqual(self.run_backup(), 2)
        self.assertIn(f'Job state writes to {self.dest} on the system disk (root filesystem); '
                      'add --allow-root-dest to run it', self.errors)

    def test_maintenance_commands_follow_the_record(self):
        self.assertEqual(self.run_backup('--allow-root-dest'), 0, self.errors)
        binding = self.binding()
        _, guard = quarantine_cli.destination_guard_for(self.state, binding)
        guard()
        rescan.job_context(self.state)
        excludes = Path(binding['exclusion_file'])
        checked = backup.check_job_binding(self.state, source_from_location(str(self.source)),
                                           str(self.dest), excludes, False, Path('/'))
        self.assertIs(checked['allow_root_dest'], True)

    def test_refused_folders(self):
        cases = [
            (Path('/'), 'inside your home folder'),
            (Path('/etc/erawan-backup'), r'inside /etc, a system folder'),
            (Path('/var/tmp/erawan-backup'), r'inside /var, a system folder'),
            (self.home, 'is your home folder; give a dedicated folder'),
            (self.root / 'outside', 'inside your home folder'),
            (Path('/media/erawan-test/drive/backup'), 'inside your home folder'),
        ]
        for dest, message in cases:
            with self.subTest(dest=dest):
                with self.assertRaisesRegex(ValueError, message):
                    backup.local_destination(dest, None, True, None)

    def test_symlink_in_the_parent_chain_is_judged_by_where_it_leads(self):
        (self.home / 'link').symlink_to('/usr/share')
        with self.assertRaisesRegex(ValueError, r'inside /usr, a system folder'):
            backup.local_destination(self.home / 'link' / 'backup', None, True, None)
        self.assertEqual(self.run_backup('--allow-root-dest',
                                         dest=self.home / 'link' / 'backup'), 2)
        self.assertIn('/usr/share/backup is inside /usr', self.errors)

    @unittest.skipIf(os.geteuid() == 0, 'root can write anywhere')
    def test_a_folder_the_user_cannot_write_is_refused(self):
        locked = self.home / 'locked'
        locked.mkdir()
        locked.chmod(0o500)
        with self.assertRaisesRegex(ValueError, f'you cannot write to {locked}'):
            backup.local_destination(locked / 'backup', None, True, None)

    def test_a_folder_owned_by_someone_else_is_refused(self):
        uid = os.geteuid()
        with patch.object(backup.os, 'geteuid', lambda: uid + 1):
            with self.assertRaisesRegex(ValueError, 'belongs to another user'):
                backup.local_destination(self.dest, None, True, None)

    def test_an_absent_fstab_mount_point_is_refused(self):
        drive = self.home / 'my drive'
        drive.mkdir()
        self.fstab.write_text(self.fstab.read_text() +
                              f'UUID=abcd {str(drive).replace(" ", chr(92) + "040")} ext4 '
                              'defaults,nofail 0 2\n# a comment\n/dev/sdb2 none swap sw 0 0\n')
        self.assertIn(drive, backup.fstab_mount_points())
        with self.assertRaisesRegex(ValueError, 'where /etc/fstab mounts a filesystem, and it '
                                                'is not mounted now'):
            backup.local_destination(drive / 'docs', None, True, None)
        # Mounted: the drive is its own filesystem and the flag is unused.
        self.mounts.add(drive)
        mount, _ = backup.local_destination(drive / 'docs', None, True, None)
        self.assertEqual(mount, drive)

    def test_a_new_backup_job_needs_a_new_or_empty_folder(self):
        pictures = self.home / 'Pictures'
        pictures.mkdir()
        (pictures / 'cat.jpg').write_bytes(b'cat')
        self.assertEqual(self.run_backup('--allow-root-dest', dest=pictures), 2)
        self.assertIn('already holds files; a new job on the system disk needs a new or empty '
                      'folder', self.errors)
        self.assertEqual(sorted(path.name for path in pictures.iterdir()), ['cat.jpg'])
        # A receive job never deletes, so it may use it.
        mount, _ = backup.local_destination(pictures, None, True, None, require_empty=False)
        self.assertEqual(mount, Path('/'))
        empty = self.home / 'Empty'
        empty.mkdir()
        self.assertEqual(self.run_backup('--allow-root-dest', dest=empty), 0, self.errors)

    def test_the_flag_is_refused_for_a_destination_that_is_not_local(self):
        for dest in ('remote:bucket/erawan', 'ssh://host/srv/backup'):
            with self.subTest(dest=dest):
                self.assertEqual(self.run_backup('--allow-root-dest', dest=dest), 2)
                self.assertIn('--allow-root-dest applies only to a local destination',
                              self.errors)

    def test_the_flag_is_unused_on_a_mounted_drive(self):
        card = self.root / 'card'
        card.mkdir()
        self.mounts.add(card)
        self.assertEqual(self.run_backup('--allow-root-dest', dest=card / 'backup'), 0,
                         self.errors)
        binding = self.binding()
        self.assertEqual(binding['destination_mount'], str(card))
        self.assertNotIn('allow_root_dest', binding)
        self.assertNotIn('system disk', self.output)


class SavedJobTests(RootDestCase):

    def make_drive_job(self):
        self.card = self.root / 'card'
        self.card.mkdir()
        self.mounts.add(self.card)
        self.dest = self.card / 'backup'
        self.assertEqual(self.run_backup(), 0, self.errors)
        self.mounts.discard(self.card)

    def test_a_drive_job_whose_drive_is_missing_gets_mount_it_without_the_hint(self):
        self.make_drive_job()
        self.assertEqual(self.run_backup(), 2)
        self.assertIn(f'Job state writes to {self.dest} on {self.card}, which is not mounted now; '
                      'mount it and run again', self.errors)
        self.assertNotIn('add --allow-root-dest', self.errors)

    def test_the_flag_does_not_move_a_drive_job_onto_the_system_disk(self):
        self.make_drive_job()
        files = sorted(self.dest.iterdir())
        self.assertEqual(self.run_backup('--allow-root-dest'), 2)
        self.assertIn(f'Job state was set up on {self.card}, which is not mounted now', self.errors)
        self.assertIn('does not move an existing job onto the system disk', self.errors)
        self.assertEqual(sorted(self.dest.iterdir()), files)

    def test_a_mount_that_appears_above_dest_later_is_detected(self):
        self.assertEqual(self.run_backup('--allow-root-dest'), 0, self.errors)
        self.mounts.add(self.home)
        self.assertEqual(self.run_backup('--allow-root-dest'), 2)
        self.assertIn(f'is now on {self.home}; the filesystem changed, so start a new job',
                      self.errors)

    def test_a_mount_that_appears_at_dest_later_is_detected(self):
        self.assertEqual(self.run_backup('--allow-root-dest'), 0, self.errors)
        self.mounts.add(self.dest)
        self.assertEqual(self.run_backup('--allow-root-dest'), 2)
        self.assertIn(f'{self.dest} is no longer on the system disk: {self.dest} is a mount point',
                      self.errors)
        with self.assertRaises(backup.MountChanged):
            backup.check_local_destination(self.dest, Path('/'), allow_root=True)

    def test_the_root_device_is_checked_during_a_run(self):
        self.assertEqual(self.run_backup('--allow-root-dest'), 0, self.errors)
        device = backup.check_local_destination(self.dest, Path('/'), allow_root=True)
        self.assertEqual(device, Path('/').stat().st_dev)
        with self.assertRaisesRegex(backup.MountChanged, 'Destination filesystem changed'):
            backup.check_local_destination(self.dest, Path('/'), device + 1, allow_root=True)


class PlanTests(RootDestCase):

    def test_the_four_allow_root_dest_lines(self):
        code, lines, errors = self.run_plan('--allow-root-dest')
        self.assertEqual(code, 0, errors)
        self.assertEqual(lines, [f'{self.dest} is on the system disk (root filesystem); '
                                 'this job writes there by choice'])
        code, lines, errors = self.run_plan()
        self.assertEqual(code, 0, errors)
        self.assertEqual(lines, [f'needed: {self.dest} is on the root filesystem; backup run '
                                 'refuses it without --allow-root-dest'])
        code, lines, errors = self.run_plan('--allow-root-dest', dest='/var/tmp/erawan-plan')
        self.assertEqual(code, 0, errors)
        self.assertEqual(lines, ['refused: /var/tmp/erawan-plan is inside /var, a system folder'])
        card = self.root / 'card'
        card.mkdir()
        self.mounts.add(card)
        code, lines, errors = self.run_plan('--allow-root-dest', dest=card / 'backup')
        self.assertEqual(code, 0, errors)
        self.assertEqual(lines, [f'unused: {card / "backup"} is on {card}, not the root '
                                 'filesystem'])
        code, lines, errors = self.run_plan(dest=card / 'backup')
        self.assertEqual((code, lines), (0, []), errors)

    def test_a_saved_root_job_is_named_needed_without_the_flag(self):
        self.assertEqual(self.run_backup('--allow-root-dest'), 0, self.errors)
        code, lines, errors = self.run_plan()
        self.assertEqual(code, 0, errors)
        self.assertEqual(lines, [f'needed: job state writes to {self.dest} on the system disk; '
                                 'backup run refuses it without --allow-root-dest'])
        code, lines, errors = self.run_plan('--allow-root-dest')
        self.assertEqual(lines, [f'{self.dest} is on the system disk (root filesystem); '
                                 'this job writes there by choice'])

    def test_the_flag_on_a_remote_destination_is_refused(self):
        code, lines, errors = self.run_plan('--allow-root-dest', dest='remote:bucket/erawan')
        self.assertEqual(code, 2)
        self.assertIn('--allow-root-dest applies only to a local destination', errors)


if __name__ == '__main__':
    unittest.main()
