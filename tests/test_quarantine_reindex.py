"""Quarantine reindex: rebuild and reconcile the local index from one listing."""

import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import quarantine  # noqa: E402
import quarantine_cli as cli  # noqa: E402
from test_quarantine_cli import LocalJob, NOW  # noqa: E402


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class CompareTests(unittest.TestCase):
    RUN_A, RUN_B, RUN_C = ('20260921T030055Z-0009', '20261003T081210Z-0002',
                           '20261017T120412Z-0001')

    def test_classification_and_reconcile_are_a_pure_function(self):
        listing = [
            (f'{self.RUN_A}/replaced/notes.txt', 10, 't1'),
            (f'{self.RUN_B}/excluded/a.log', 20, 't2'),
            (f'{self.RUN_B}/excluded/new.log', 5, 't3'),
            (f'{self.RUN_C}/excluded/models/big.gguf', 4_113_874_688, 't4'),
            (f'{self.RUN_C}/probe/probe.txt', 1, 't5'),
            ('stray.txt', 1, 't6'),
            ('2026-bad-run/excluded/x', 1, 't7'),
        ]
        items = [(self.RUN_A, 'replaced', 'notes.txt', 10),
                 (self.RUN_A, 'replaced', 'gone.txt', 7),
                 (self.RUN_B, 'excluded', 'a.log', 20),
                 (self.RUN_C, 'excluded', 'models/big.gguf', 4_113_874_432)]
        runs = {self.RUN_A: None, self.RUN_B: None, self.RUN_C: None,
                '20261001T000000Z-0005': None}
        result = cli.compare(listing, items, runs)
        self.assertEqual(result['adopted'], [(self.RUN_B, 'excluded', 'new.log')])
        self.assertEqual(result['expired'], [(self.RUN_A, 'replaced', 'gone.txt')])
        self.assertEqual(result['resized'], [(self.RUN_C, 'excluded', 'models/big.gguf')])
        self.assertEqual(result['unchanged'], 2)
        self.assertEqual(sorted(result['unrecognized']),
                         ['2026-bad-run/excluded/x', f'{self.RUN_C}/probe/probe.txt',
                          'stray.txt'])
        self.assertEqual(result['emptied'], ['20261001T000000Z-0005'])
        self.assertEqual(result['revived'], [])

    def test_a_purged_run_that_still_has_files_is_held_again(self):
        listing = [(f'{self.RUN_A}/excluded/a.log', 3, 't')]
        items = [(self.RUN_A, 'excluded', 'a.log', 3), (self.RUN_A, 'excluded', 'b.log', 4)]
        result = cli.compare(listing, items, {self.RUN_A: 1_790_000_000.0})
        self.assertEqual(result['adopted'], [(self.RUN_A, 'excluded', 'a.log')])
        self.assertEqual(result['revived'], [self.RUN_A])
        self.assertEqual(result['expired'], [])


class ReindexTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.job = LocalJob(self.root)
        self.old = self.job.hold(10, 'replaced', {'notes.txt': b'first version',
                                                  'docs/a.md': b'aaaa'})
        self.new = self.job.hold(1, 'excluded', {'drop.log': b'excluded bytes'})
        self.index = self.job.state / 'quarantine.sqlite3'

    def tearDown(self):
        self.directory.cleanup()

    def run_cli(self, *argv, clock=lambda: NOW):
        out, err = [], []
        with patch('builtins.print', lambda *a, file=None, **k:
                   (err if file is sys.stderr else out).append(' '.join(map(str, a)))):
            code = cli.main([*argv, '--state-dir', str(self.job.state)], clock=clock)
        return code, '\n'.join(out), '\n'.join(err)

    def held(self, run, reason):
        return Path(self.job.holder.run_path(run, reason))

    def test_rebuild_after_the_index_is_deleted_matches_the_old_list(self):
        before = self.run_cli('list')[1]
        self.index.unlink()
        code, out, err = self.run_cli('reindex')
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines()[1:], [
            f'  No readable index at {self.index} (no such file).',
            '  --apply will create a new one: adopted 3 objects (31 B) in 2 runs · '
            '0 unrecognized files left untouched',
            'Preview only: nothing was written.'])
        self.assertFalse(self.index.exists())
        code, out, err = self.run_cli('reindex', '--apply')
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), [
            '! no index found: building a new one',
            '✓ new index built: adopted 3 objects (31 B) in 2 runs · 0 unrecognized files '
            'left untouched',
            'Past move lines are not rebuilt, so backup history and deletions may show the '
            'delete half of an old quarantine move.'])
        self.assertEqual(self.run_cli('list')[1], before)
        events = [json.loads(line) for line in
                  (self.job.state / 'events.jsonl').read_text().splitlines()]
        reindex = [event for event in events if event['action'] == 'reindex']
        self.assertEqual([(event['adopted'], event['rebuilt']) for event in reindex],
                         [(3, True)])

    def test_a_garbage_index_is_moved_aside_byte_for_byte(self):
        garbage = b'not a database \x00\xff' * 10
        self.index.write_bytes(garbage)
        code, _, err = self.run_cli('list')
        self.assertEqual(code, 1)
        code, out, err = self.run_cli('reindex')
        self.assertIn('--apply will move it aside and create a new one', out)
        self.assertEqual(self.index.read_bytes(), garbage)
        code, out, err = self.run_cli('reindex', '--apply')
        self.assertEqual(code, 0, err)
        aside = self.job.state / 'quarantine.sqlite3.corrupt-20261017T120412Z'
        self.assertIn('! the index is unreadable: moved aside to '
                      'quarantine.sqlite3.corrupt-20261017T120412Z (never deleted)', out)
        self.assertEqual(aside.read_bytes(), garbage)
        self.assertEqual(quarantine.summary(self.job.state)['objects'], 3)

    def test_drift_is_previewed_then_applied(self):
        (self.held(self.old, 'replaced') / 'docs' / 'a.md').unlink()   # provider expiry
        (self.held(self.new, 'excluded') / 'extra.log').write_bytes(b'xyz')
        (self.held(self.new, 'excluded') / 'drop.log').write_bytes(b'excluded bytes, longer')
        probe = Path(self.job.holder.run_path(self.new, 'probe'))
        probe.mkdir()
        (probe / 'probe.txt').write_bytes(b'p')
        stray = Path(self.job.holder.root) / 'stray.txt'
        stray.write_bytes(b's')
        before = digest(self.index)
        code, out, err = self.run_cli('reindex')
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), [
            f'Listing {self.job.holder.root}/ (read-only: one listing, nothing moved, copied '
            'or deleted)',
            '  5 files in 2 run folders · index holds 3 objects',
            '  expired       1 objects  4 B  in the index, gone from the bucket (a lifecycle '
            'rule or a manual delete)',
            f'    {self.old}  replaced  2 → 1 objects',
            '  adopted       1 objects  3 B  in the bucket, not in the index',
            f'    {self.new}  excluded  1 → 2 objects',
            "  resized       1 objects  size differs: the index takes the bucket's size",
            f'    {self.new}  excluded  drop.log  14 → 22 B',
            '  unrecognized  2 files  not under RUN/replaced or RUN/excluded: counted, never '
            'indexed, never touched',
            '  after: 2 runs · 3 objects · 38 B',
            'Preview only: the index is unchanged. Add --apply to write it.'])
        self.assertEqual(digest(self.index), before)
        code, out, err = self.run_cli('reindex', '--apply')
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines()[-1], '✓ index updated: expired 1 · adopted 1 · '
                                               'resized 1 · unrecognized 2 (journaled as one '
                                               'reindex event)')
        listed = self.run_cli('list', 'docs/**')[1]
        self.assertIn('0 held objects match docs/**', listed)
        self.assertEqual(quarantine.summary(self.job.state)['excluded'], (2, 25))
        self.assertTrue((probe / 'probe.txt').exists())
        self.assertTrue(stray.exists())
        self.assertIn('0 objects', self.run_cli('reindex')[1].splitlines()[2])

    def test_a_purged_run_with_files_left_is_held_again(self):
        with patch.object(self.job.holder, 'purge_run'):  # the remote purge "failed"
            self.job.holder.purge_one(self.job.state, self.new, 'test')
        self.assertEqual(quarantine.summary(self.job.state)['excluded'], (0, 0))
        code, out, err = self.run_cli('reindex', '--apply')
        self.assertEqual(code, 0, err)
        self.assertIn('adopted 1', out)
        self.assertEqual(quarantine.summary(self.job.state)['excluded'], (1, 14))

    def test_only_lsjson_is_run_with_s3_flags_and_no_max_delete(self):
        real, calls = subprocess.run, []

        def record(command, *args, **kwargs):
            calls.append(command)
            return real(command, *args, **kwargs)

        original = cli.reindex_target

        def s3_target(*args, **kwargs):
            holder = original(*args, **kwargs)
            holder.kind = 's3'  # local paths, S3 flags: rclone accepts both
            return holder

        with patch.object(cli, 'reindex_target', side_effect=s3_target), \
             patch('subprocess.run', side_effect=record):
            self.assertEqual(self.run_cli('reindex')[0], 0)
            self.assertEqual(self.run_cli('reindex', '--apply')[0], 0)
        self.assertEqual([command[:2] for command in calls], [['rclone', 'lsjson']] * 2)
        for command in calls:
            self.assertIn('--s3-no-check-bucket', command)
            self.assertFalse([part for part in command if part.startswith('--max-delete')])

    def test_refuses_while_the_job_runs(self):
        before = digest(self.index)
        with (self.job.state / 'runner.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with patch('subprocess.run', side_effect=AssertionError('no listing')):
                code, _, err = self.run_cli('reindex', '--apply')
        self.assertEqual(code, 1)
        self.assertEqual(err, '✗ A backup pass for state is running. Reindex waits until it '
                              'stops; nothing changed.')
        self.assertEqual(digest(self.index), before)

    def test_messages_name_reindex(self):
        self.index.unlink()
        code, _, err = self.run_cli('list')
        self.assertEqual(code, 1)
        self.assertEqual(err.splitlines()[1:], [
            'Held objects are still under the quarantine folder on the remote. Rebuild the '
            'index with:',
            f'  erawan backup quarantine reindex --state-dir {self.job.state} --apply'])
        self.assertEqual(self.run_cli('reindex', '--apply')[0], 0)
        (self.held(self.new, 'excluded') / 'drop.log').unlink()  # expired by the provider
        code, out, err = self.run_cli('restore', 'drop.log')
        self.assertEqual(code, 1)
        self.assertIn('✗ drop.log: not at the destination with the held size after the move '
                      '(rclone exit 0); it stays indexed. A provider lifecycle rule may already '
                      'have expired it: run erawan backup quarantine reindex --state-dir '
                      f'{self.job.state} to reconcile the index', out)
        self.assertEqual(self.run_cli('reindex', '--apply')[0], 0)
        code, _, err = self.run_cli('restore', 'drop.log')
        self.assertEqual((code, err), (1, '✗ Nothing held matches drop.log; nothing changed.'))

    def test_help(self):
        result = subprocess.run([str(BIN / 'erawan'), 'backup', 'quarantine', 'reindex',
                                 '--help'], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('usage: erawan backup quarantine reindex', result.stdout)
        self.assertIn('--apply', result.stdout)


if __name__ == '__main__':
    unittest.main()
