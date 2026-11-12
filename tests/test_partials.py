"""erawan backup partials (run-windows plan slice 4, Verification step 6).

Local: a real rclone copy killed with SIGKILL. Object stores: rclone's backend
commands are faked; nothing here reaches a cloud.
"""

import fcntl
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import partials  # noqa: E402
from test_run_windows import limit_resources  # noqa: E402


DAY = 86400
REAL_RUN = subprocess.run


def make_state(root, destination):
    state = root / 'state' / 'photos'
    state.mkdir(parents=True)
    (state / 'job.json').write_text(json.dumps({'destination': destination}))
    return state


def events(state):
    path = state / 'events.jsonl'
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class LocalTests(unittest.TestCase):
    def setUp(self):
        limit_resources()
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.source, self.dest = self.root / 'source', self.root / 'dest'
        (self.source / 'vm').mkdir(parents=True)
        self.dest.mkdir()
        self.state = make_state(self.root, str(self.dest))

    def tearDown(self):
        self.directory.cleanup()

    def killed_copy(self):
        """Start a throttled copy and SIGKILL it once its temp file exists."""
        (self.source / 'vm/disk.img').write_bytes(os.urandom(8 * 2 ** 20))
        process = subprocess.Popen(['rclone', 'copy', str(self.source), str(self.dest),
                                    '--bwlimit', '1M', '--transfers', '1', '-q'],
                                   preexec_fn=limit_resources)
        deadline = time.monotonic() + 60
        while not any(path.stat().st_size for path in self.dest.rglob('*.partial')):
            self.assertLess(time.monotonic(), deadline, 'rclone made no temp file')
            self.assertIsNone(process.poll(), 'rclone finished before it could be killed')
            time.sleep(0.05)
        process.send_signal(signal.SIGKILL)
        self.assertEqual(process.wait(), -signal.SIGKILL)
        (partial,) = self.dest.rglob('*.partial')
        return partial

    def test_step_6_sigkill_leaves_a_partial_that_is_listed_and_removed(self):
        partial = self.killed_copy()
        self.assertRegex(partial.name, r'^disk\.img\.[0-9a-f]{8}\.partial$')
        self.assertFalse((self.dest / 'vm/disk.img').exists())
        size = partial.stat().st_size
        later = lambda: time.time() + 2 * DAY
        lines = partials.partials_command(self.state, clock=later)
        self.assertEqual(lines[0], f'Destination   {self.dest}          local folder')
        self.assertEqual(lines[1], 'LEFTOVER TEMP FILES (*.partial, older than 24 h)')
        self.assertRegex(lines[2], r'^  vm/disk\.img\.[0-9a-f]{8}\.partial   \d{4}-\d\d-\d\dT'
                                   r'\d\d:\d\d:\d\dZ   2 d   [\d.]+ (B|KiB|MiB)$')
        self.assertEqual(lines[3], f'  1 file · {partials.size_text(size)} · rclone never '
                                   'leaves one under the final name.')
        # --cleanup alone previews; nothing changes.
        preview = partials.partials_command(self.state, cleanup=True, clock=later)
        self.assertIn(f'Would remove 1 file ({partials.size_text(size)}). Add --apply',
                      preview[-1])
        self.assertTrue(partial.exists())
        self.assertEqual(events(self.state), [])
        done = partials.partials_command(self.state, cleanup=True, apply=True, clock=later)
        self.assertEqual(done[-1], f'Removed 1 file ({partials.size_text(size)}). Those files '
                                   'restart from the beginning on the next pass.')
        self.assertFalse(partial.exists())
        (event,) = events(self.state)
        self.assertEqual((event['action'], event['kind'], event['count'], event['bytes'],
                          event['older_than_seconds']),
                         ('partials_cleanup', 'files', 1, size, DAY))

    def test_a_fresh_partial_is_spared(self):
        fresh = self.dest / 'notes.txt.0a1b2c3d.partial'
        fresh.write_bytes(b'x' * 10)
        lines = partials.partials_command(self.state, '1h', cleanup=True, apply=True)
        self.assertIn('  none', lines)
        self.assertIn('  1 newer file not listed; a running copy may still own it.', lines)
        self.assertEqual(lines[-1], 'Nothing to remove; nothing changed.')
        self.assertTrue(fresh.exists())

    def test_other_names_are_never_taken_for_temp_files(self):
        for name in ('photo.partial', 'photo.0A1B2C3D.partial', 'photo.0a1b2c.partial',
                     'photo.0a1b2c3d.partial.txt'):
            (self.dest / name).write_bytes(b'keep')
        lines = partials.partials_command(self.state, clock=lambda: time.time() + 2 * DAY)
        self.assertIn('  none', lines)

    def test_refusals(self):
        old = self.dest / 'a.bin.0a1b2c3d.partial'
        old.write_bytes(b'x')
        later = lambda: time.time() + 2 * DAY
        with self.assertRaisesRegex(partials.Refused, 'under 1 hour; use 1h or more'):
            partials.partials_command(self.state, '30m')
        with self.assertRaisesRegex(partials.Refused, '--apply needs --cleanup'):
            partials.partials_command(self.state, apply=True)
        with (self.state / 'runner.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(partials.Refused,
                                        'A backup pass for photos is running. Cleanup waits'):
                partials.partials_command(self.state, cleanup=True, apply=True, clock=later)
        self.assertTrue(old.exists())
        # A run with no terminal and no --apply changes nothing.
        stdout = io.StringIO()
        with patch.object(sys, 'stdin', io.StringIO('yes\n')), \
             patch.object(sys, 'stdout', stdout):
            code = partials.main(['--state-dir', str(self.state), '--cleanup'], clock=later)
        self.assertEqual(code, 0)
        self.assertIn('nothing changed', stdout.getvalue())
        self.assertTrue(old.exists())
        self.assertEqual(events(self.state), [])


class StoreTests(unittest.TestCase):
    NOW = 1792300000.0  # 2026-10-18T05:06:40Z

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        config = self.root / 'rclone.conf'
        config.write_text('[r2]\ntype = s3\nprovider = Cloudflare\n')
        environment = patch.dict(os.environ, {'RCLONE_CONFIG': str(config)})
        environment.start()
        self.addCleanup(environment.stop)
        self.state = make_state(self.root, 'r2:will-backup/photos')
        self.calls = []

    def tearDown(self):
        self.directory.cleanup()

    def iso(self, days_ago):
        return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(self.NOW - days_ago * DAY))

    def fake(self, uploads=None, error=None, cleanup_code=0, after=None, after_error=None):
        cleaned = False
        def run(command, *args, **kwargs):
            nonlocal cleaned
            if command[:2] != ['rclone', 'backend']:
                return REAL_RUN(command, *args, **kwargs)  # config reads stay real and local
            self.calls.append(command)
            if command[2] == 'list-multipart-uploads':
                if cleaned and after_error:
                    return subprocess.CompletedProcess(command, 1, '', after_error)
                if error:
                    return subprocess.CompletedProcess(command, 1, '', error)
                listing = {'will-backup': [{'Initiated': self.iso(age), 'Key': key,
                                            'UploadId': 'X', 'StorageClass': 'STANDARD'}
                                           for key, age in (after if cleaned and after is not None
                                                            else uploads or [])]}
                return subprocess.CompletedProcess(command, 0, json.dumps(listing), '')
            cleaned = True
            return subprocess.CompletedProcess(command, cleanup_code, '', '')
        return patch.object(partials.subprocess, 'run', run)

    def report(self, **kwargs):
        return partials.partials_command(self.state, clock=lambda: self.NOW, **kwargs)

    def test_listing_shows_key_start_and_age_and_no_size(self):
        with self.fake([('photos/vm/win11.qcow2', 2), ('photos/models/q.gguf', 5),
                        ('other/vm.img', 9)]):
            lines = self.report()
        self.assertEqual(lines, [
            'Destination   r2:will-backup/photos          Cloudflare R2 · default abort '
            'after 7 days; bucket lifecycle can override',
            'INCOMPLETE MULTIPART UPLOADS (2)',
            '  KEY              STARTED (UTC)          AGE',
            f'  models/q.gguf    {self.iso(5)}   5 d',
            f'  vm/win11.qcow2   {self.iso(2)}   2 d',
            '  parts and held bytes: not reported by rclone, so not priced. Held parts are '
            'billed as stored.',
            '  Remove uploads older than 24 h:',
            '    erawan backup partials --state-dir ' + str(self.state) +
            ' --cleanup --older-than 24h',
            '  → aborts 2 uploads. Those files restart from the beginning on the next pass.'])
        (call,) = self.calls
        self.assertEqual(call, ['rclone', 'backend', 'list-multipart-uploads',
                                '--s3-no-check-bucket', 'r2:will-backup'])

    def test_access_denied_is_unknown_not_zero(self):
        with self.fake(error='ERROR : AccessDenied: Access Denied\n'):
            lines = self.report()
        self.assertEqual(lines[1:], [
            'INCOMPLETE MULTIPART UPLOADS', '  unknown',
            '  the credentials cannot list multipart uploads (AccessDenied). Nothing was '
            'removed.', '  This is not a statement that none exist.'])
        self.assertNotIn('(0)', '\n'.join(lines))
        with self.fake(error='ERROR : AccessDenied\n'):
            lines = self.report(cleanup=True, apply=True)
        self.assertIn('  unknown', lines)
        self.assertEqual(len(self.calls), 2)  # two listings, never a cleanup

    def test_guard_refuses_when_an_old_upload_lies_outside_the_prefix(self):
        with self.fake([('photos/vm/win11.qcow2', 2), ('other/vm.img', 3), ('other/a', 4),
                        ('photosynth/b', 5)]):
            with self.assertRaises(partials.Refused) as refused:
                self.report(cleanup=True, apply=True)
        self.assertIn('✗ cleanup not run: 3 uploads older than 24 h lie outside '
                      'r2:will-backup/photos (for example other/a, other/vm.img, '
                      "photosynth/b) and rclone's cleanup may abort them too. Nothing was "
                      'removed.', str(refused.exception))
        self.assertFalse(any(call[2] == 'cleanup' for call in self.calls))
        self.assertEqual(events(self.state), [])

    def test_cleanup_runs_when_nothing_old_lies_outside(self):
        uploads = [('photos/vm/win11.qcow2', 2), ('other/fresh.img', 0.1)]
        with self.fake(uploads):
            preview = self.report(cleanup=True)
        self.assertIn('  checked first: no upload older than 24 h lies outside '
                      'r2:will-backup/photos', preview)
        self.assertTrue(preview[-1].startswith('Would abort 1 upload. Add --apply'))
        self.assertFalse(any(call[2] == 'cleanup' for call in self.calls))
        with self.fake(uploads, after=[('other/fresh.img', 0.1)]):
            done = self.report(cleanup=True, apply=True)
        (cleanup,) = [call for call in self.calls if call[2] == 'cleanup']
        self.assertEqual(cleanup, ['rclone', 'backend', 'cleanup', '--s3-no-check-bucket',
                                   '-o', 'max-age=86400s', 'r2:will-backup/photos'])
        self.assertFalse(any('--max-delete' in part for call in self.calls for part in call))
        self.assertTrue(done[-1].startswith('Aborted 1 upload older than 24 h'))
        (event,) = events(self.state)
        self.assertEqual((event['action'], event['kind'], event['count']),
                         ('partials_cleanup', 'uploads', 1))

    def test_failed_followup_cannot_claim_aborted(self):
        with self.fake([('photos/a', 2)], after_error='AccessDenied'):
            with self.assertRaisesRegex(partials.Refused, 'removal is unverified'):
                self.report(cleanup=True, apply=True)
        self.assertEqual(events(self.state), [])

    def test_remaining_uploads_report_incomplete_and_journal_only_confirmed_removals(self):
        with self.fake([('photos/a', 2), ('photos/b', 2)], after=[('photos/b', 2)]):
            with self.assertRaisesRegex(partials.Refused, '1 upload still listed; 1 confirmed absent'):
                self.report(cleanup=True, apply=True)
        self.assertEqual(events(self.state)[0]['count'], 1)

    def test_concurrent_same_key_uploads_never_make_negative_removal_count(self):
        with self.fake([('photos/a', 2)], after=[('photos/a', 2), ('photos/a', 0.1)]):
            with self.assertRaisesRegex(partials.Refused, '2 uploads still listed; 0 confirmed absent'):
                self.report(cleanup=True, apply=True)
        self.assertEqual(events(self.state), [])

    def test_cleanup_takes_the_job_lock(self):
        with (self.state / 'runner.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.fake([('photos/a', 2)]), \
                 self.assertRaisesRegex(partials.Refused, 'is running. Cleanup waits'):
                self.report(cleanup=True, apply=True)
        self.assertFalse(any(call[2] == 'cleanup' for call in self.calls))


class HelpTests(unittest.TestCase):
    def test_backup_help_lists_partials(self):
        erawan = BIN / 'erawan'
        result = subprocess.run(f'set -euo pipefail; "{erawan}" backup --help | grep partials',
                                shell=True, executable='/bin/bash', capture_output=True,
                                text=True, check=True).stdout
        self.assertIn('partials', result)
        help_text = subprocess.run([str(erawan), 'backup', 'partials', '--help'],
                                   capture_output=True, text=True, check=True).stdout
        for text in ('--cleanup', '--apply', '--older-than DURATION', '<name>.<8 hex>.partial'):
            self.assertIn(text, help_text)
        self.assertIsNone(re.search(r'resum', help_text, re.I))


if __name__ == '__main__':
    unittest.main()
