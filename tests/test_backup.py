"""Focused safety and CLI behavior checks for the reusable backup."""

import configparser
import contextlib
from datetime import datetime, timedelta
import fcntl
import importlib.util
import io
import json
import select
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, BIN / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BACKUP = load_module('backup', 'backup.py')
PROGRESS = load_module('progress', 'progress.py')
CONFIGURE = load_module('configure_r2', 'configure_r2.py')
PLAN = load_module('plan', 'plan.py')


class BackupSafetyTests(unittest.TestCase):
    def test_verification_count_gate_handles_empty_selection_and_rejects_omissions(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'rclone.log'
            log.write_text('2026/10/13 08:00:00 NOTICE: destination: 2 matching files\n')
            self.assertEqual(BACKUP.require_matching_count(log, 0, 2), 2)
            with self.assertRaises(BACKUP.VerificationIncomplete):
                BACKUP.require_matching_count(log, 0, 3)
            log.write_text('No selected objects\n')
            self.assertEqual(BACKUP.require_matching_count(log, 0, 0), 0)
            with self.assertRaises(BACKUP.VerificationIncomplete):
                BACKUP.require_matching_count(log, 0, 1)

    def test_selected_control_character_names_are_copied_checked_and_listed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination = root / 'source', root / 'destination'
            source.mkdir()
            destination.mkdir()
            names = ['normal.txt', 'tab\tname.txt', 'return\rname.txt']
            for name in names:
                (source / name).write_bytes(b'contents')
            manifest = root / 'include.nul'
            manifest.write_bytes(b''.join(os.fsencode(name) + b'\0' for name in names))
            copied = subprocess.run(['rclone', 'copy', '--no-traverse', '--files-from0',
                                     str(manifest), str(source), str(destination)],
                                    capture_output=True, text=True, check=False)
            self.assertEqual(copied.returncode, 0, copied.stderr)
            self.assertEqual({path.name for path in destination.iterdir()}, set(names))
            command = BACKUP.verification_command(['rclone'], source, str(destination),
                                                  manifest, mode='content')
            self.assertIn('--no-traverse', command)
            checked = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            log = root / 'check.log'
            log.write_text(checked.stderr)
            self.assertEqual(BACKUP.matching_check_count(log, 0), len(names))
            inventory = BACKUP.remote_prune_inventory(['rclone'], str(destination), manifest)
            self.assertEqual({name for name, _ in inventory}, set(names))
            special = BACKUP.special_paths_manifest(manifest)
            self.assertEqual(set(special.read_bytes().split(b'\0')) - {b''},
                             {b'tab\tname.txt', b'return\rname.txt'})
            with patch.object(BACKUP, 'run_phase', return_value='done') as phase:
                BACKUP.run_selected_phase(root, 'final_copy', ['rclone'], 'copy', [],
                                          manifest, [str(source), str(destination)],
                                          root / 'exclude.txt', b'')
            self.assertEqual(phase.call_count, 2)
            self.assertNotIn('--no-traverse', phase.call_args_list[0].args[2])
            self.assertIn('--no-traverse', phase.call_args_list[1].args[2])

    def test_verification_bars_receive_truecolor_gradients(self):
        rows = [f'✓ Verified files  {PROGRESS.progress_bar(0.435)} 43.5%',
                f'↔ Content read    {PROGRESS.progress_bar(0.25)} 25.0%']
        output = SimpleNamespace(fileno=lambda: 1)
        with patch.object(PROGRESS, 'sys', SimpleNamespace(stdout=output)), \
             patch.object(PROGRESS.os, 'write') as write:
            PROGRESS.paint_truecolor_bars(rows, 0, len(rows), 120, 0)
        painted = write.call_args.args[1]
        self.assertIn(b'\x1b[38;2;57;179;232m', painted)
        self.assertIn(b'\x1b[38;2;159;113;247m', painted)
        self.assertGreater(painted.count(b'\x1b[38;2;'), 4)

    def test_plan_is_read_only_and_lists_each_provisional_action(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            (source / 'small.txt').write_bytes(b'123')
            (source / 'large.bin').write_bytes(b'1234567890')
            excludes = root / 'exclude.txt'
            excludes.write_text('small.txt\n')
            before = set(root.rglob('*'))
            result = PLAN.preview(source, 'r2:bucket/prefix', excludes,
                                  filters={'reference_time': 0},
                                  verify=True, delete_source=True)
            self.assertEqual(result['counts']['copy_or_skip'], [1, 10])
            self.assertEqual(result['counts']['skip_source'], [1, 3])
            self.assertEqual(result['counts']['destination_delete_candidate'], [1, 3])
            self.assertEqual(result['counts']['verify'], [1, 10])
            self.assertEqual(result['counts']['source_delete_candidate'], [1, 10])
            self.assertEqual({row[1] for row in result['rows']},
                             {'COPY_OR_SKIP', 'SKIP_SOURCE', 'DEST_DELETE?',
                              'VERIFY', 'SOURCE_DELETE?'})
            self.assertEqual(set(root.rglob('*')), before)

    def test_plan_verification_overrides_match_wizard_choices(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            (source / 'one.txt').write_text('one')
            base = [sys.executable, str(BIN / 'plan.py'), '--source', str(source),
                    '--dest', 'r2:bucket/photos']
            full = subprocess.run(base + ['--verify-mode', 'content',
                                          '--delete-source-after-verify'],
                                  capture_output=True, text=True, check=False)
            self.assertEqual(full.returncode, 0, full.stderr)
            self.assertIn('VERIFICATION_MODE\tcontent', full.stderr)
            self.assertIn('SOURCE_DELETE?', full.stdout)
            none = subprocess.run(base + ['--no-verify'], capture_output=True,
                                  text=True, check=False)
            self.assertEqual(none.returncode, 0, none.stderr)
            self.assertIn('VERIFICATION_MODE\tnone', none.stderr)
            self.assertNotIn('SOURCE_DELETE?', none.stdout)
            invalid = subprocess.run(base + ['--no-verify',
                                             '--delete-source-after-verify'],
                                     capture_output=True, text=True, check=False)
            self.assertNotEqual(invalid.returncode, 0)

    def test_new_job_preview_is_named_and_ignores_other_jobs_on_the_pair(self):
        """The wizard's printed preview carries --job; other jobs on the pair never matter."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            (source / 'one.txt').write_text('one')
            excludes = root / 'exclude.txt'
            excludes.write_text('')
            dest = 'r2:bucket/photos'
            states = root / 'state' / 'erawan'
            env = {**os.environ, 'XDG_STATE_HOME': str(root / 'state'),
                   'RCLONE_CONFIG': str(root / 'rclone.conf')}
            (root / 'rclone.conf').write_text(
                '[r2]\ntype = s3\nprovider = Cloudflare\n')
            command = [sys.executable, str(BIN / 'plan.py'), '--source', str(source),
                       '--dest', dest, '--quarantine-days', '7']

            def preview(*extra):
                return subprocess.run(command + list(extra), capture_output=True,
                                      text=True, check=False, env=env)

            def bind(name):
                (states / name).mkdir(parents=True)
                BACKUP.bind_job(states / name, source, dest, excludes, False)

            def quarantine_line(result):
                return next(line for line in result.stderr.splitlines()
                            if line.startswith('QUARANTINE'))

            bind('older')
            one = preview('--job', 'brand-new')
            self.assertEqual(one.returncode, 0, one.stderr)
            self.assertIn('.erawan-quarantine/brand-new', quarantine_line(one))
            self.assertNotIn('older', quarantine_line(one))
            bind('other')
            self.assertEqual(preview().returncode, 2)
            two = preview('--job', 'brand-new')
            self.assertEqual(two.returncode, 0, two.stderr)
            self.assertIn('.erawan-quarantine/brand-new', quarantine_line(two))
            custom = preview('--state-dir', str(root / 'elsewhere' / 'mine'))
            self.assertEqual(custom.returncode, 0, custom.stderr)
            self.assertIn('.erawan-quarantine/mine', quarantine_line(custom))
            self.assertFalse((states / 'brand-new').exists())
            bad = preview('--job', 'no good')
            self.assertEqual(bad.returncode, 2)
            self.assertIn('--job must contain only', bad.stderr)

    def test_existing_job_plan_uses_saved_catalog_with_new_verify_choice(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, state = root / 'source', root / 'state'
            source.mkdir()
            state.mkdir()
            (source / 'one.txt').write_text('one')
            excludes = root / 'exclude.txt'
            excludes.write_text('')
            BACKUP.bind_job(state, source, 'r2:bucket/photos', excludes, False)
            (state / 'all.nul').write_bytes(b'one.txt\0')
            (state / 'cursor.txt').write_text('1\n')
            (state / 'status.json').write_text(json.dumps({
                'verification_mode': 'hash', 'delete_source_after_verify': False}))
            result = subprocess.run(
                [sys.executable, str(BIN / 'plan.py'), '--state-dir', str(state),
                 '--verify-mode', 'content', '--delete-source-after-verify'],
                capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('CATALOG\t1/1 cursor', result.stderr)
            self.assertIn('VERIFICATION_MODE\tcontent', result.stderr)
            self.assertIn('SOURCE_DELETE?', result.stdout)

    def test_size_age_and_filesystem_rules_match_manifest_and_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, state = root / 'source', root / 'state'
            source.mkdir()
            state.mkdir()
            (source / 'small').write_bytes(b'1')
            (source / 'large').write_bytes(b'123456')
            nested = source / 'nested'
            nested.mkdir()
            (nested / 'other').write_bytes(b'123456')
            reference = time.time()
            os.utime(source / 'large', (reference - 86400, reference - 86400))
            filters = {'reference_time': reference, 'min_size': 2, 'min_age': 3600}
            self.assertEqual(BACKUP.selection_reason('small', [], source, filters),
                             'below minimum size')
            self.assertIsNone(BACKUP.selection_reason('large', [], source, filters))
            original_stat = Path.stat
            def different_device(path, *args, **kwargs):
                details = original_stat(path, *args, **kwargs)
                return SimpleNamespace(st_dev=details.st_dev + 1) if path == nested else details
            skipped = []
            with patch.object(Path, 'stat', different_device):
                entries = list(BACKUP.source_entries(source, [], one_file_system=True,
                                                     skipped_mounts=skipped))
            self.assertEqual(skipped, ['nested'])
            self.assertEqual({item[1] for item in entries}, {'small', 'large'})
            counts = BACKUP.make_manifests(source, state, [], filters=filters)
            self.assertEqual(counts['included_files'], 1)
            self.assertEqual((state / 'include.nul').read_bytes(), b'large\0')
            self.assertEqual(PLAN.preview(source, 'r2:bucket/prefix', Path('/dev/null'),
                                          filters=filters)['counts']['copy_or_skip'], [1, 6])
            (state / 'all.nul').write_bytes(
                (state / 'include.nul').read_bytes() + (state / 'exclude.nul').read_bytes())
            exclusions = root / 'exclude.txt'
            exclusions.write_text('')
            (state / 'status.json').write_text(json.dumps({
                'source': str(source), 'destination': 'r2:bucket/prefix',
                'exclusion_file': str(exclusions), 'catalog_total': 3,
                'catalog_index': 0, 'selection_filters': filters}))
            calculated = subprocess.run(
                [sys.executable, str(BIN / 'scope.py'), '--state-dir', str(state)],
                capture_output=True, text=True, check=False)
            self.assertEqual(calculated.returncode, 0, calculated.stderr)
            scope = json.loads((state / 'scope.json').read_text())
            self.assertEqual((scope['included_files'], scope['included_bytes']), (1, 6))
            remaining = subprocess.run(
                [sys.executable, str(BIN / 'remaining.py'), '--state-dir', str(state),
                 '--paths-only'], capture_output=True, text=True, check=False)
            self.assertEqual(remaining.returncode, 0, remaining.stderr)
            self.assertEqual(remaining.stdout, 'large\n')

    def test_prune_budget_counts_remote_bytes_across_versions_and_retries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / 'destination'
            destination.mkdir()
            (destination / 'first').write_bytes(b'1234')
            (destination / 'second').write_bytes(b'12345')
            manifest = root / 'names.nul'
            manifest.write_bytes(b'first\0second\0')
            inventory = BACKUP.remote_prune_inventory(['rclone'], str(destination), manifest)
            self.assertEqual(dict(inventory), {'first': 4, 'second': 5})
            self.assertEqual(BACKUP.reserve_prune_budget(root, 'a', [('first', 4)], 1, 5)[:2],
                             (1, 4))
            self.assertEqual(BACKUP.reserve_prune_budget(root, 'a', [('first', 4)], 1, 5)[:2],
                             (1, 4))
            with self.assertRaises(BACKUP.PruneLimitExceeded):
                BACKUP.reserve_prune_budget(root, 'b', [('second', 5)], 1, 5)
            self.assertEqual(BACKUP.reserve_prune_budget(root, 'a', [], 1, 5)[:2], (1, 4))

    def test_json_log_copy_and_deletion_become_confirmed_file_events(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            (source / 'one.txt').write_bytes(b'123')
            (root / 'status.json').write_text(json.dumps({
                'source': str(source), 'destination': 'r2:bucket/prefix'}))
            now = datetime.now().astimezone().isoformat()
            (root / 'rclone.log').write_text('\n'.join(json.dumps(item) for item in (
                {'time': now, 'level': 'info', 'msg': 'Copied (new)',
                 'object': 'one.txt', 'size': 3},
                {'time': now, 'level': 'info', 'msg': 'Deleted',
                 'object': 'one.txt'},
                {'time': now, 'level': 'error', 'msg': 'Failed',
                 'object': 'other.txt'})) + '\n')
            BACKUP.journal_rclone_events(root, 'copy_batches', 0)
            events = [json.loads(line) for line in (root / 'events.jsonl').read_text().splitlines()]
            self.assertEqual([event['action'] for event in events],
                             ['copy', 'destination_delete'])
            self.assertTrue(all(event['outcome'] == 'confirmed' for event in events))
            self.assertEqual(events[0]['bytes'], 3)
            self.assertEqual(PROGRESS.recent_files(root / 'rclone.log')[1][0][1], 'one.txt')

    def test_real_local_rclone_json_copy_is_journaled_and_displayable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination = root / 'source', root / 'destination'
            source.mkdir()
            destination.mkdir()
            (source / 'sample.txt').write_bytes(b'confirmed copy')
            exclusions = root / 'exclude.txt'
            exclusions.write_bytes(b'')
            (root / 'status.json').write_text(json.dumps({
                'source': str(source), 'destination': str(destination)}))
            result = BACKUP.run_phase(
                root, 'copy_batches',
                ['rclone', '--use-json-log', '--log-level', 'INFO', 'copy',
                 str(source), str(destination)], exclusions, b'')
            self.assertEqual(result, 'done')
            self.assertEqual((destination / 'sample.txt').read_bytes(), b'confirmed copy')
            events = [json.loads(line) for line in (root / 'events.jsonl').read_text().splitlines()]
            self.assertEqual([(event['action'], event['bytes']) for event in events],
                             [('copy', 14)])
            self.assertEqual(PROGRESS.recent_files(root / 'rclone.log')[1][0][1],
                             'sample.txt')
    def test_automatic_job_name_reuses_binding_or_generates_stable_shorthand(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {'XDG_STATE_HOME': directory}):
            source = Path(directory) / 'My Models'
            source.mkdir()
            destination = '/run/media/user/CARD/qwen-models'
            generated = BACKUP.automatic_job_name(source, destination)
            self.assertRegex(generated, r'^my-models-to-qwen-models-[0-9a-f]{10}$')
            self.assertEqual(generated, BACKUP.automatic_job_name(source, destination))
            self.assertNotEqual(generated,
                                BACKUP.automatic_job_name(source, destination + '-other'))
            state = Path(directory) / 'erawan' / 'old-job'
            state.mkdir(parents=True)
            (state / 'job.json').write_text(json.dumps({
                'source': str(source), 'destination': destination}))
            self.assertEqual(BACKUP.automatic_job_name(source, destination), 'old-job')

    def test_run_requires_either_two_paths_or_both_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source'
            source.mkdir()
            command = [sys.executable, str(BIN / 'backup.py')]
            one = subprocess.run([*command, str(source)], capture_output=True,
                                 text=True, check=False)
            self.assertEqual(one.returncode, 2)
            self.assertIn('exactly two positional paths', one.stderr)
            mixed = subprocess.run([*command, str(source), 'r2:bucket/path',
                                    '--source', str(source)], capture_output=True,
                                   text=True, check=False)
            self.assertEqual(mixed.returncode, 2)
            self.assertIn('exactly two positional paths', mixed.stderr)
            parsed = subprocess.run([*command, str(source), 'r2:bucket'],
                                    capture_output=True, text=True, check=False)
            self.assertEqual(parsed.returncode, 2)
            self.assertIn('DEDICATED-PREFIX', parsed.stderr)

    def test_exclusion_file_defaults_to_job_state_and_preserves_existing_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'job'
            state.mkdir()
            self.assertEqual(BACKUP.resolve_exclusion_file(state, None),
                             state / 'exclude.txt')
            existing = root / 'existing.exclude'
            (state / 'job.json').write_text(json.dumps({'exclusion_file': str(existing)}))
            self.assertEqual(BACKUP.resolve_exclusion_file(state, None), existing)
            self.assertEqual(BACKUP.resolve_exclusion_file(state, root / 'other.exclude'),
                             root / 'other.exclude')

    def test_watch_waits_when_no_job_is_running(self):
        with tempfile.TemporaryDirectory() as directory:
            environment = dict(os.environ, XDG_STATE_HOME=directory)
            with self.assertRaises(subprocess.TimeoutExpired) as timed_out:
                subprocess.run([sys.executable, str(BIN / 'progress.py'), '--watch'],
                               env=environment, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, timeout=2, check=False)
            self.assertIn(b'Waiting for a backup job to start',
                          timed_out.exception.stdout)

    def test_quiet_window_counts_down_from_runner_deadline(self):
        status = {'quiet_started_epoch': 1_000, 'quiet_deadline_epoch': 1_120}
        self.assertIn('01:25 left', PROGRESS.quiet_window(status, now=1_035))
        self.assertIn('00:00 · reconciliation starting',
                      PROGRESS.quiet_window(status, now=1_121))
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'status.json').write_text(json.dumps({
                **status, 'source': '/source', 'destination': 'r2:bucket/archive',
                'phase': 'waiting_for_exclusion_edits', 'pid': 123,
                'catalog_total': 1, 'catalog_index': 1}))
            with patch.object(PROGRESS, 'scope_snapshot', return_value=None), \
                 patch.object(PROGRESS, 'runner_active', return_value=True), \
                 patch.object(PROGRESS, 'recent_files', return_value=([], [], [])), \
                 patch.object(PROGRESS.time, 'time', return_value=1_035):
                output = PROGRESS.display(state)
            self.assertIn('01:25 left', output)
            self.assertIn('Editing the exclusion file restarts this window', output)
            self.assertNotIn('ETA is unavailable for this phase', output)

    def test_quiet_deadline_is_cleared_on_next_phase(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            BACKUP.status(state, phase='waiting_for_exclusion_edits',
                          quiet_started_epoch=1_000, quiet_deadline_epoch=1_120)
            self.assertEqual(json.loads((state / 'status.json').read_text())[
                'quiet_deadline_epoch'], 1_120)
            BACKUP.status(state, phase='final_copy')
            saved = json.loads((state / 'status.json').read_text())
            self.assertNotIn('quiet_started_epoch', saved)
            self.assertNotIn('quiet_deadline_epoch', saved)

    def test_watch_discovers_active_legacy_state_and_deduplicates_named_jobs(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {'XDG_STATE_HOME': directory}):
            root = Path(directory)
            named = root / 'erawan' / 'photos'
            legacy = root / 'legacy-scandisk'
            for state in (named, legacy):
                state.mkdir(parents=True)
                (state / 'job.json').write_text('{}')
                (state / 'status.json').write_text('{}')
                (state / 'runner.lock').touch()
            with (named / 'runner.lock').open('r') as named_lock, \
                 (legacy / 'runner.lock').open('r') as legacy_lock:
                fcntl.flock(named_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(legacy_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                states = PROGRESS.active_watch_states([legacy, named])
                self.assertEqual(states, sorted([named, legacy]))
                message = PROGRESS.multiple_jobs_message(states)
                self.assertIn('photos', message)
                self.assertIn(str(legacy), message)
                self.assertIn('--state-dir DIR', message)
            self.assertEqual(PROGRESS.active_watch_states([legacy]), [])

    def test_progress_route_names_both_endpoints(self):
        local = PROGRESS.route_lines({'source': '/data/models',
                                      'destination': '/run/media/user/CARD/models'})
        remote = PROGRESS.route_lines({'source': '/data/photos',
                                       'destination': 'r2:bucket/photos'})
        self.assertIn('📁 SOURCE  /data/models', local[0])
        self.assertIn('💾 DEST    /run/media/user/CARD/models', local[-1])
        self.assertIn('☁ DEST    r2:bucket/photos', remote[-1])

    def test_final_copy_places_existing_checks_at_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'status.json').write_text(json.dumps({
                'source': '/source', 'destination': 'r2:bucket/archive',
                'phase': 'final_copy', 'pid': 123, 'catalog_total': 2,
                'catalog_index': 2, 'exclusion_rules': 0}))
            scope = {'included_files': 2, 'processed_files': 2,
                     'included_bytes': 20, 'processed_bytes': 20,
                     'excluded_files': 0}
            with patch.object(PROGRESS, 'scope_snapshot', return_value=scope), \
                 patch.object(PROGRESS, 'runner_active', return_value=True), \
                 patch.object(PROGRESS, 'recent_files', return_value=([], [], [])), \
                 patch.object(PROGRESS, 'recent_checking', return_value=['archive/file.txt']), \
                 patch.object(PROGRESS, 'local_check_offsets', return_value={}):
                output = PROGRESS.display(state)
            self.assertIn('Phase: Final reconciliation · checking destination', output)
            self.assertIn('╰─ ☁ DEST    r2:bucket/archive\n'
                          '   ╰─ ⌕ Checking 1 existing destination file against source', output)
            self.assertIn('      ⌕ DEST  archive/file.txt', output)
            self.assertLess(output.index('Eligible paths'),
                            output.index('╰─ ☁ DEST'))

    def test_activity_headings_name_destination_and_verification_endpoints(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            status = {'source': '/source', 'destination': '/mnt/card/archive',
                      'phase': 'copy_batches', 'pid': 123,
                      'catalog_total': 1, 'catalog_index': 0,
                      'exclusion_rules': 0}
            (state / 'status.json').write_text(json.dumps(status))
            scope = {'included_files': 1, 'processed_files': 0,
                     'included_bytes': 20, 'processed_bytes': 0,
                     'excluded_files': 0}
            active = [{'name': 'file.bin', 'percent': 50, 'rates': [1024], 'rate': 1024}]
            with patch.object(PROGRESS, 'scope_snapshot', return_value=scope), \
                 patch.object(PROGRESS, 'runner_active', return_value=True), \
                 patch.object(PROGRESS, 'recent_files', return_value=(active, [], [])), \
                 patch.object(PROGRESS, 'recent_checking', return_value=[]):
                copying = PROGRESS.display(state)
            self.assertIn('│  ╰─ Selected source paths feeding the copy', copying)
            self.assertIn('╰─ 💾 DEST    /mnt/card/archive\n'
                          '   ╰─ ↑ Copying from source to destination', copying)
            status['phase'] = 'verify_content'
            (state / 'status.json').write_text(json.dumps(status))
            with patch.object(PROGRESS, 'scope_snapshot', return_value=scope), \
                 patch.object(PROGRESS, 'runner_active', return_value=True), \
                 patch.object(PROGRESS, 'recent_files', return_value=(active, [], [])), \
                 patch.object(PROGRESS, 'recent_batch_stats', return_value=None):
                verifying = PROGRESS.display(state)
            self.assertIn('│       ╰──────────────↔  VERIFY', verifying)
            status['phase'] = 'prune_excluded'
            (state / 'status.json').write_text(json.dumps(status))
            with patch.object(PROGRESS, 'scope_snapshot', return_value=scope), \
                 patch.object(PROGRESS, 'runner_active', return_value=True), \
                 patch.object(PROGRESS, 'recent_files', return_value=([], [], [])):
                pruning = PROGRESS.display(state)
            self.assertIn('Phase: Removing excluded destination files', pruning)
            self.assertIn('│  ╰─ Ineligible source paths selected for destination cleanup',
                          pruning)
            status['phase'] = 'deleting_source'
            (state / 'status.json').write_text(json.dumps(status))
            with patch.object(PROGRESS, 'scope_snapshot', return_value=scope), \
                 patch.object(PROGRESS, 'runner_active', return_value=True), \
                 patch.object(PROGRESS, 'recent_files', return_value=([], [], [])):
                cleanup = PROGRESS.display(state)
            self.assertIn('│  ╰─ Removing files already verified at destination', cleanup)
            self.assertIn('│       ╰──────────────→  SOURCE CLEANUP', cleanup)
            self.assertIn('   ╰─ ✓ Verified destination copy retained', cleanup)

    def test_progress_recognizes_the_installed_runner_command(self):
        command = ('python3 ./erawan/bin/erawan backup run '
                   '--job loom-models-ventoy')
        with patch.object(PROGRESS.subprocess, 'run', return_value=subprocess.CompletedProcess(
                ['ps'], 0, stdout=command)):
            self.assertTrue(PROGRESS.runner_active(1234))

    def test_batch_rate_ignores_interleaved_orphan_transfer(self):
        with tempfile.TemporaryDirectory() as directory:
            now = datetime.now().replace(microsecond=0)
            current_start = now - timedelta(seconds=30)
            entries = [
                (now - timedelta(seconds=20), 1024, 70),
                (now - timedelta(seconds=19), 10, 11),
                (now - timedelta(seconds=10), 2048, 80),
                (now - timedelta(seconds=9), 20, 21),
            ]
            log = Path(directory) / 'rclone.log'
            log.write_text(''.join(
                f'{when:%Y/%m/%d %H:%M:%S} INFO  : \n'
                f'Transferred: {amount}.000 MiB / 10 GiB\n'
                f'Elapsed time: {elapsed}.0s\n'
                for when, amount, elapsed in entries))
            result = PROGRESS.recent_batch_stats(log, current_start.isoformat())
            self.assertIsNotNone(result)
            self.assertEqual(round(result['bytes'] / 1024 / 1024), 20)
            self.assertEqual(len(result['rates']), 1)
            self.assertAlmostEqual(result['rates'][0], 1024 * 1024)

    def test_path_progress_uses_successful_rclone_transfers(self):
        with tempfile.TemporaryDirectory() as directory:
            now = datetime.now().replace(microsecond=0)
            started = now - timedelta(seconds=20)
            log = Path(directory) / 'rclone.log'
            log.write_text(
                f'{now:%Y/%m/%d %H:%M:%S} INFO  : \n'
                'Transferred: 2.000 GiB / 4.000 GiB, 50%\n'
                'Errors:                 1 (retrying may help)\n'
                'Transferred:            1 / 3, 33%\n'
                'Elapsed time:       20.0s\n')
            result = PROGRESS.recent_batch_stats(log, started.isoformat())
            self.assertIsNotNone(result)
            self.assertEqual(result['completed_files'], 1)

    def test_watcher_lists_rclone_checks_before_any_copy_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'rclone.log'
            log.write_text(
                f'{datetime.now():%Y/%m/%d %H:%M:%S} INFO  : \n'
                'Transferred: 0 B / 0 B, -, 0 B/s, ETA -\n'
                'Checks: 0 / 2, 0%, Listed 2\n'
                'Elapsed time: 1m30.0s\n'
                'Checking:\n'
                ' * model 14b.gguf: checking\n'
                ' * model 7b.gguf: checking\n')
            self.assertEqual(PROGRESS.recent_checking(log),
                             ['model 14b.gguf', 'model 7b.gguf'])

    def test_local_check_bar_tracks_open_file_offset(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination = root / 'source', root / 'card'
            source.mkdir()
            destination.mkdir()
            target = destination / 'model.gguf'
            target.write_bytes(b'0123456789' * 10)
            with target.open('rb', buffering=0) as stream:
                stream.read(40)
                offsets = PROGRESS.local_check_offsets(
                    os.getpid(), source, destination, ['model.gguf'])
            self.assertAlmostEqual(offsets[('model.gguf', 'card')], 0.4)

    def test_verification_reads_local_content_and_reports_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination = root / 'source', root / 'destination'
            source.mkdir()
            destination.mkdir()
            (source / 'model.bin').write_bytes(b'correct contents')
            (destination / 'model.bin').write_bytes(b'corrupt contents')
            include = root / 'include.nul'
            include.write_bytes(b'model.bin\0')
            command = BACKUP.verification_command(['rclone', '--log-level', 'INFO'],
                                                   source, str(destination), include,
                                                   mode='content')
            self.assertIn('--download', command)
            self.assertIn('--size-only', BACKUP.verification_command(
                ['rclone'], source, str(destination), include, mode='size'))
            self.assertNotIn('--download', BACKUP.verification_command(
                ['rclone'], source, str(destination), include, mode='hash'))
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            (destination / 'model.bin').write_bytes(b'correct contents')
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)

            now = datetime.now().replace(microsecond=0)
            started = now - timedelta(seconds=20)
            log = root / 'rclone.log'
            log.write_text(
                f'{now:%Y/%m/%d %H:%M:%S} INFO  : \n'
                'Transferred: 1.000 GiB / 2.000 GiB, 50%\n'
                'Checks:                 1 / 4, 25%\n'
                'Transferred:            1 / 4, 25%\n'
                'Elapsed time:       20.0s\n')
            stats = PROGRESS.recent_batch_stats(log, started.isoformat())
            self.assertEqual(stats['checked_files'], 1)
            self.assertEqual(round(stats['bytes'] / 1024**3), 1)

            (root / 'status.json').write_text(json.dumps({
                'source': str(source), 'destination': str(destination),
                'phase': 'verify_content', 'verification_started': started.isoformat(),
                'verification_mode': 'content', 'catalog_total': 4, 'catalog_index': 4,
            }))
            scope = {'included_files': 4, 'processed_files': 4,
                     'included_bytes': 2 * 1024**3, 'processed_bytes': 2 * 1024**3,
                     'excluded_files': 0}
            with patch.object(PROGRESS, 'scope_snapshot', return_value=scope):
                display = PROGRESS.display(root)
            self.assertIn('Verified files', display)
            self.assertIn('1/4', display)
            self.assertIn('Content read', display)
            self.assertIn('1.0 GiB/4.0 GiB', display)

    def test_verified_source_deletion_resumes_and_rejects_changed_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            state = root / 'state'
            source.mkdir()
            state.mkdir()
            exclusions = state / 'exclude.txt'
            exclusions.write_text('')
            first = source / 'first.bin'
            second = source / 'second.bin'
            first.write_bytes(b'first')
            second.write_bytes(b'second')
            files = BACKUP.snapshot_source_files(source, ['first.bin', 'second.bin'])
            BACKUP.write_deletion_journal(state, source, 'remote:bucket/job',
                                          BACKUP.version(b''), files)
            first.unlink()  # Simulate an interruption after the first deletion.
            self.assertEqual(BACKUP.resume_source_deletion(
                state, source, 'remote:bucket/job', exclusions), 1)
            self.assertFalse(second.exists())
            self.assertEqual(BACKUP.resume_source_deletion(
                state, source, 'remote:bucket/job', exclusions), 0)

            second.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'Source changed'):
                BACKUP.resume_source_deletion(
                    state, source, 'remote:bucket/job', exclusions)

    def test_named_job_selection_never_guesses_among_multiple_jobs(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {'XDG_STATE_HOME': directory}):
            root = Path(directory) / 'erawan'
            photos = root / 'photos'
            photos.mkdir(parents=True)
            (photos / 'status.json').write_text('{}')
            self.assertEqual(BACKUP.resolve_state_dir(None, None, auto_select=True), photos)
            documents = root / 'documents'
            documents.mkdir()
            (documents / 'status.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'Multiple jobs found'):
                BACKUP.resolve_state_dir(None, None, auto_select=True)
            with (documents / 'runner.lock').open('w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertEqual(BACKUP.resolve_state_dir(None, None, auto_select=True),
                                 documents)
            self.assertEqual(BACKUP.resolve_state_dir(None, 'photos'), photos)
            with self.assertRaisesRegex(ValueError, 'only letters'):
                BACKUP.resolve_state_dir(None, '../photos')

    def test_rejects_bucket_root_and_state_inside_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            base = [sys.executable, str(BIN / 'backup.py'), '--source', str(source),
                    '--exclude-file', str(root / 'exclude.txt')]
            bucket_root = subprocess.run(
                [*base, '--state-dir', str(root / 'state'), '--dest', 'r2:bucket'],
                capture_output=True, text=True, check=False)
            self.assertEqual(bucket_root.returncode, 2)
            self.assertIn('DEDICATED-PREFIX', bucket_root.stderr)
            inside_source = subprocess.run(
                [*base, '--state-dir', str(source / 'state'),
                 '--dest', 'r2:bucket/job'], capture_output=True, text=True,
                check=False)
            self.assertEqual(inside_source.returncode, 2)
            self.assertIn('outside --source', inside_source.stderr)

    def test_state_directory_cannot_be_rebound(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            state = root / 'state'
            state.mkdir()
            excludes = root / 'exclude.txt'
            excludes.touch()
            BACKUP.bind_job(state, source, 'r2:bucket/first', excludes, False)
            BACKUP.bind_job(state, source, 'r2:bucket/first', excludes, False)
            with self.assertRaisesRegex(ValueError, 'different backup job'):
                BACKUP.bind_job(state, source, 'r2:bucket/second', excludes, False)
            self.assertEqual(json.loads((state / 'job.json').read_text())['source'],
                             str(source))

    def test_local_destination_requires_a_writable_mount_and_separate_prefix(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            mount = root / 'card'
            source.mkdir()
            mount.mkdir()
            state = root / 'state'
            state.mkdir()
            excludes = root / 'exclude.txt'
            target = mount / 'models'
            with patch.object(Path, 'is_mount', lambda path: path == Path('/')):
                with self.assertRaisesRegex(ValueError, 'below a mounted filesystem'):
                    BACKUP.validate_job_arguments(source, state, excludes,
                                                  str(target), False)
            with self.assertRaisesRegex(RuntimeError, 'not mounted'):
                BACKUP.validate_job_arguments(source, state, excludes,
                                              str(target), False, mount)
                BACKUP.validate_job_arguments(source, state, excludes,
                                              str(target), False)
            with patch.object(Path, 'is_mount', lambda path: path in (mount, Path('/'))):
                device = BACKUP.check_local_destination(str(target), mount)
                self.assertEqual(device, mount.stat().st_dev)
                BACKUP.validate_job_arguments(source, state, excludes,
                                              str(target), False, mount)
                BACKUP.bind_job(state, source, str(target), excludes,
                                False, mount)
                self.assertEqual(json.loads((state / 'job.json').read_text())
                                 ['destination_mount'], str(mount))
                with self.assertRaisesRegex(ValueError, 'dedicated directory'):
                    BACKUP.validate_job_arguments(source, state, excludes,
                                                  str(mount), False, mount)
                with patch.object(BACKUP.os, 'statvfs') as statvfs:
                    statvfs.return_value.f_flag = os.ST_RDONLY
                    with self.assertRaisesRegex(RuntimeError, 'read-only'):
                        BACKUP.check_local_destination(str(target), mount)

    def test_directory_and_glob_exclusions_with_spaces(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source'
            (source / 'folder with spaces').mkdir(parents=True)
            excludes = Path(directory) / 'exclude.txt'
            excludes.write_text('folder with spaces/\nglob:**/node_modules/\n#ignored.txt\n')
            _, rules = BACKUP.prepared_rules(excludes, source)
            self.assertTrue(BACKUP.excluded_path('folder with spaces/file.txt', rules))
            self.assertTrue(BACKUP.excluded_path('app/node_modules/package/a.js', rules))
            self.assertFalse(BACKUP.excluded_path('ignored.txt', rules))


class CloudflareSetupTests(unittest.TestCase):
    def test_private_config_uses_selected_bucket_jurisdiction(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / 'rclone.conf'
            calls = []

            def fake_run(argv, **_kwargs):
                calls.append(argv)
                return subprocess.CompletedProcess(argv, 0)

            argv = ['configure_r2.py', '--bucket', 'example-backup',
                    '--account-id', 'a' * 32, '--jurisdiction', 'eu',
                    '--config-file', str(config_path)]
            with patch.object(sys, 'argv', argv), \
                 patch.object(CONFIGURE.getpass, 'getpass',
                              side_effect=['FAKEKEY', 'FAKESECRET']), \
                 patch.object(CONFIGURE.subprocess, 'run', side_effect=fake_run):
                CONFIGURE.main()

            config = configparser.ConfigParser()
            config.read(config_path)
            self.assertEqual(config['r2']['endpoint'],
                             'https://' + 'a' * 32 + '.eu.r2.cloudflarestorage.com')
            self.assertEqual(os.stat(config_path).st_mode & 0o777, 0o600)
            self.assertEqual(calls[0][-3:],
                             ['r2:example-backup', '--max-depth', '1'])

    def configure_output(self, *extra):
        with tempfile.TemporaryDirectory() as directory:
            argv = ['configure_r2.py', '--bucket', 'example-backup',
                    '--account-id', 'a' * 32,
                    '--config-file', str(Path(directory) / 'rclone.conf'), *extra]
            output = io.StringIO()
            with patch.object(sys, 'argv', argv), \
                 patch.object(CONFIGURE.getpass, 'getpass',
                              side_effect=['FAKEKEY', 'FAKESECRET']) as ask, \
                 patch.object(CONFIGURE.subprocess, 'run',
                              return_value=subprocess.CompletedProcess([], 0)), \
                 contextlib.redirect_stdout(output):
                CONFIGURE.main()
            return output.getvalue(), [call.args[0] for call in ask.call_args_list]

    def test_default_instructions_name_the_bucket_scoped_token(self):
        text, prompts = self.configure_output()
        self.assertIn('Object Read & Write', text)
        self.assertIn('only example-backup', text)
        self.assertNotIn('Revoke', text)
        self.assertEqual(prompts, ['Paste the Access Key ID (hidden): ',
                                   'Paste the Secret Access Key (hidden): '])

    def test_admin_instructions_name_the_account_wide_token(self):
        text, _ = self.configure_output('--admin')
        self.assertIn('Admin Read & Write', text)
        self.assertNotIn('only example-backup', text)
        self.assertIn('Revoke this account-wide token', text)


class ProgressTests(unittest.TestCase):
    def test_active_file_percent_and_speed_history(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'rclone.log'
            lines = []
            for age, percent, speed in ((-20, 10, 1), (-10, 35, 2), (0, 60, 3)):
                when = (datetime.now() + timedelta(seconds=age)).strftime(
                    '%Y/%m/%d %H:%M:%S')
                lines.extend([f'{when} INFO  :', 'Transferring:',
                              f' * folder/file with spaces.mp4: {percent}% / 100 MiB, '
                              f'{speed}.0 MiB/s, 1m0s', ''])
            log.write_text('\n'.join(lines))
            active, _, _ = PROGRESS.recent_files(log)
            self.assertEqual(len(active), 1)
            self.assertEqual(active[0]['percent'], 60)
            self.assertEqual(len(active[0]['rates']), 3)
            self.assertEqual(active[0]['name'], 'folder/file with spaces.mp4')

    def test_status_and_watch_do_not_wait_on_a_held_scope_lock(self):
        # Regression (2026-12-03): `backup status` printed nothing for 150 s while
        # another scope calculation held scope.lock over a slow sshfs source.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state, source = root / 'state', root / 'source'
            state.mkdir()
            source.mkdir()
            (source / 'a').write_bytes(b'hello')
            (state / 'all.nul').write_bytes(b'a\0')
            exclusions = root / 'exclude.txt'
            exclusions.write_text('')
            (state / 'status.json').write_text(json.dumps({
                'source': str(source), 'destination': 'r2:bucket/prefix',
                'exclusion_file': str(exclusions), 'catalog_total': 1,
                'catalog_index': 0, 'phase': 'copy_batches'}))
            holder = subprocess.Popen(
                [sys.executable, '-c',
                 'import fcntl, sys\n'
                 'lock = open(sys.argv[1], "w")\n'
                 'fcntl.flock(lock, fcntl.LOCK_EX)\n'
                 'print("locked", flush=True)\n'
                 'sys.stdin.read()\n',
                 str(state / 'scope.lock')],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(holder.stdout.readline(), 'locked\n')
                # The timeout only guards against a hang; success is the prompt exit.
                status = subprocess.run(
                    [sys.executable, str(BIN / 'progress.py'), '--state-dir', str(state)],
                    capture_output=True, text=True, timeout=10, check=False)
                self.assertEqual(status.returncode, 0, status.stderr)
                self.assertIn('Recalculating eligible totals', status.stdout)
                self.assertFalse((state / 'scope.json').exists())

                watch = subprocess.Popen(
                    [sys.executable, str(BIN / 'progress.py'), '--watch',
                     '--state-dir', str(state)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, text=True)
                try:
                    ready, _, _ = select.select([watch.stdout], [], [], 10)
                    self.assertTrue(ready, 'watch printed nothing while scope.lock was held')
                    self.assertIn('Recalculating eligible totals', watch.stdout.readline())
                finally:
                    watch.kill()
                    watch.wait()
            finally:
                holder.stdin.close()
                holder.wait()

            # With the lock free, the writer path publishes scope.json as before,
            # and status then serves that snapshot without recalculating.
            calculated = subprocess.run(
                [sys.executable, str(BIN / 'scope.py'), '--state-dir', str(state)],
                capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual(calculated.returncode, 0, calculated.stderr)
            self.assertEqual(json.loads((state / 'scope.json').read_text())['included_files'], 1)
            with (state / 'scope.lock').open('w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                status = subprocess.run(
                    [sys.executable, str(BIN / 'progress.py'), '--state-dir', str(state)],
                    capture_output=True, text=True, timeout=10, check=False)
            self.assertEqual(status.returncode, 0, status.stderr)
            self.assertIn('Eligible paths', status.stdout)


if __name__ == '__main__':
    unittest.main()
