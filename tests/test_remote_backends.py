"""Real rclone alias fixtures for generic source and destination workflows."""

from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import backup  # noqa: E402
import browser  # noqa: E402
import plan  # noqa: E402
import remote_source  # noqa: E402
from locations import destination_error  # noqa: E402
from remote_source import RemoteSource  # noqa: E402
from size_scan_policy import automatic, policy_path  # noqa: E402


class RemoteBackendTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.config = self.root / 'rclone.conf'
        self.source = self.root / 'source'
        self.dest = self.root / 'dest'
        self.source.mkdir()
        self.dest.mkdir()
        self.environment = patch.dict(os.environ, {'RCLONE_CONFIG': str(self.config),
                                                    'XDG_CONFIG_HOME': str(self.root / 'config')})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        for name, target in (('fixture-source', self.source), ('fixture-dest', self.dest)):
            result = subprocess.run(['rclone', 'config', 'create', name, 'alias',
                                     'remote', str(target)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_absolute_path_and_literal_percent_are_preserved(self):
        location = 'fixture-source:/srv/Photos 100%/été'
        self.assertEqual(browser.normalize_location(location), location)
        self.assertEqual(browser.location_join('fixture-source:/srv', 'Photos 100%'),
                         'fixture-source:/srv/Photos 100%')
        self.assertEqual(browser.location_parent(location, 'fixture-source:/srv'),
                         'fixture-source:/srv/Photos 100%')
        self.assertIsNone(destination_error('fixture-dest:backup-2026'))

    def test_remote_source_plan_run_resume_and_explicit_size_policy(self):
        (self.source / 'étude 100%.txt').write_text('copy me')
        (self.source / 'skip.txt').write_text('skip me')
        state = self.root / 'state'
        exclusions = self.root / 'exclude.txt'
        exclusions.write_text('skip.txt\n')
        source = RemoteSource('fixture-source:')
        result = plan.preview(source, 'fixture-dest:backup', exclusions)
        self.assertEqual(result['counts']['copy_or_skip'][0], 1)
        self.assertEqual(result['counts']['skip_source'][0], 1)

        argv = ['backup.py', '--source', 'fixture-source:', '--dest', 'fixture-dest:backup',
                '--state-dir', str(state), '--exclude-file', str(exclusions),
                '--verify-mode', 'content']
        real_sleep = time.sleep

        def fast_sleep(seconds):
            if seconds >= 60:
                raise AssertionError('Backup phase failed and entered retry')
            real_sleep(min(seconds, 0.03))

        with patch.object(sys, 'argv', argv), patch.object(backup, 'POLL_SECONDS', 0.03), \
             patch.object(backup, 'QUIET_POLLS', 1), patch.object(backup.time, 'sleep',
                                                                  side_effect=fast_sleep), \
             redirect_stderr(io.StringIO()):
            # A remote source's missing attributes are inherent to its type: the
            # run reports them and proceeds without --accept-fidelity-loss.
            first = backup.main()
            self.assertEqual(first, 0, (state / 'rclone.log').read_text())
            report = json.loads((state / 'fidelity-report.json').read_text())
            self.assertEqual(report['blockers'], {})
            self.assertTrue(report['restore']['source_attributes'].startswith('not applicable'))
            runner_log = (state / 'runner.log').read_text()
            self.assertIn('Fidelity note: a remote source lists no mode', runner_log)
            self.assertIn('for exclusion-file edits to settle before the final copy', runner_log)
            self.assertEqual(backup.main(), 0)
        self.assertEqual((self.dest / 'backup/étude 100%.txt').read_text(), 'copy me')
        self.assertFalse((self.dest / 'backup/skip.txt').exists())
        self.assertEqual(json.loads((state / 'status.json').read_text())['phase'], 'complete')
        self.assertFalse(automatic('fixture-dest'))
        path = policy_path()
        path.parent.mkdir(parents=True)
        path.write_text('{"fixture-dest": true}\n')
        self.assertTrue(automatic('fixture-dest'))

    def test_saved_job_rejects_changed_remote_endpoint(self):
        state = self.root / 'state'
        state.mkdir()
        source = RemoteSource('fixture-source:')
        exclusions = self.root / 'exclude.txt'
        backup.bind_job(state, source, 'fixture-dest:backup', exclusions, False)
        original = (state / 'job.json').read_bytes()
        moved = self.root / 'another-destination'
        moved.mkdir()
        changed = subprocess.run(['rclone', 'config', 'update', 'fixture-dest',
                                  'remote', str(moved)], capture_output=True, text=True)
        self.assertEqual(changed.returncode, 0, changed.stderr)
        with self.assertRaisesRegex(ValueError, 'different backup job'):
            backup.check_job_binding(state, source, 'fixture-dest:backup',
                                     exclusions, False)
        self.assertEqual((state / 'job.json').read_bytes(), original)

    def test_source_below_mount_stops_when_mount_disappears(self):
        mounted = self.root / 'mounted'
        source = mounted / 'photos'
        source.mkdir(parents=True)
        with patch.object(Path, 'is_mount', lambda path: path in (mounted, Path('/'))):
            expected, device = backup.check_source_mount(source)
        self.assertEqual(expected, mounted)
        with patch.object(Path, 'is_mount', lambda path: path == Path('/')):
            with self.assertRaisesRegex(RuntimeError, 'unavailable or changed'):
                backup.check_source_mount(source, expected, device)

    def test_cancelled_remote_inventory_does_not_save_partial_catalog(self):
        source = RemoteSource('fixture-source:')
        state = self.root / 'cancelled-state'
        state.mkdir()
        with patch.object(remote_source, 'json_array_items',
                          side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                source.load_inventory(state)
        self.assertFalse((state / 'source-inventory.json').exists())
        self.assertFalse(source.inventory_loaded)
