"""Quarantine slice 3: list, restore and purge held copies."""

import fcntl
import json
import os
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
from test_quarantine import Fixture  # noqa: E402

DAY = 86400
NOW = 1_792_238_652.0  # 2026-10-17T12:04:12Z


def no_rclone(*args, **kwargs):
    raise AssertionError(f'unexpected subprocess call: {args[0] if args else kwargs}')


class LocalJob:
    """A saved job whose destination is a plain local directory."""

    def __init__(self, root, days=30):
        self.root = root
        self.source, self.dest, self.state = (root / 'source', root / 'card' / 'dest',
                                              root / 'state')
        for path in (self.source, self.dest, self.state):
            path.mkdir(parents=True)
        self.excludes = root / 'exclude.txt'
        self.excludes.write_text('')
        (self.state / 'job.json').write_text(json.dumps({
            'source': str(self.source), 'destination': str(self.dest),
            'exclusion_file': str(self.excludes), 'require_mount': False}))
        (self.state / 'options.json').write_text(json.dumps({'quarantine_days': days}))
        self.clock = [NOW]
        self.holder = quarantine.Quarantine(self.state, str(self.dest), 'state', days,
                                            kind='local', clock=lambda: self.clock[0])

    def hold(self, age_days, reason, files):
        """Place FILES in a new run folder AGE_DAYS old and index them."""
        self.clock[0] = NOW - age_days * DAY
        run = self.holder.next_run()
        for relative, data in files.items():
            path = Path(self.holder.run_path(run, reason)) / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.holder.journal(self.state, 'fixture', run,
                            [(relative, len(data), None) for relative, data in files.items()],
                            reason)
        self.clock[0] = NOW
        return run

    def events(self, action):
        path = self.state / 'events.jsonl'
        return [event for event in map(json.loads, path.read_text().splitlines())
                if event['action'] == action] if path.exists() else []


class QuarantineCliTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def run_cli(self, *argv, clock=lambda: NOW):
        out, err = [], []
        with patch('builtins.print', lambda *a, file=None, **k:
                   (err if file is sys.stderr else out).append(' '.join(map(str, a)))):
            code = cli.main(list(argv), clock=clock)
        return code, '\n'.join(out), '\n'.join(err)

    # list ------------------------------------------------------------------

    def test_list_reads_only_the_local_index(self):
        job = LocalJob(self.root)
        old = job.hold(26, 'replaced', {'notes.txt': b'x' * 1500})
        new = job.hold(0, 'excluded', {'models/a.gguf': b'y' * 2000, 'models/b.gguf': b'z'})
        with patch('subprocess.run', no_rclone), patch('subprocess.Popen', no_rclone):
            code, out, err = self.run_cli('list', '--state-dir', str(job.state))
            self.assertEqual(code, 0, err)
            self.assertEqual(out.splitlines(), [
                'RUN                    REASON       OBJECTS      BYTES   HELD  EXPIRES (UTC)',
                f'{new}  excluded           2     2.0 KB    0 d  2026-11-16',
                f'{old}  replaced           1     1.5 KB   26 d  2026-10-21',
                '2 runs · 3 objects · 3.5 KB · next purge 2026-10-21 (1 objects)'])
            code, out, _ = self.run_cli('list', '--state-dir', str(job.state), 'models/**')
            self.assertEqual(code, 0)
            self.assertIn(f'{new}  excluded       2.0 KB   models/a.gguf', out)
            self.assertIn('2 held objects match models/**', out)

    def test_a_missing_index_fails_clearly(self):
        job = LocalJob(self.root)
        for argv in (['list'], ['restore', 'x'], ['purge', '--all', '--apply']):
            with patch('subprocess.run', no_rclone):
                code, _, err = self.run_cli(*argv, '--state-dir', str(job.state))
            self.assertEqual(code, 1)
            self.assertIn(f'✗ The quarantine index {job.state / "quarantine.sqlite3"} is '
                          'missing or unreadable', err)
            self.assertIn('Held objects are still under the quarantine folder on the remote. '
                          'Rebuild the index with:\n  erawan backup quarantine reindex '
                          f'--state-dir {job.state} --apply', err)

    # restore -----------------------------------------------------------------

    def test_restore_excluded_refusals_force_and_counts(self):
        job = LocalJob(self.root)
        run = job.hold(3, 'excluded', {'drop.log': b'held bytes', 'notes/a.txt': b'note'})
        job.excludes.write_text('# comment\nnotes/\ndrop.log\n')
        code, _, err = self.run_cli('restore', '--state-dir', str(job.state), '--run', run,
                                    'drop.log')
        self.assertEqual(code, 1)
        self.assertEqual(err.splitlines(), [
            '✗ drop.log still excluded by rule exclude.txt:3 drop.log',
            'The next pass would move it straight back into quarantine. Edit the rule, '
            'then rerun.',
            'restored 0 of 1 objects · nothing changed'])
        code, _, err = self.run_cli('restore', '--state-dir', str(job.state), 'notes/**')
        self.assertIn('✗ notes/a.txt still excluded by rule exclude.txt:2 notes/', err)
        self.assertTrue((Path(job.holder.run_path(run, 'excluded')) / 'drop.log').exists())
        job.excludes.write_text('')
        (job.dest / 'drop.log').write_bytes(b'live copy')
        code, out, err = self.run_cli('restore', '--state-dir', str(job.state), 'drop.log')
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines()[:2], [
            f'✓ 0 objects (0 B) moved back to {job.dest}/ · checked by size',
            '! 1 skipped: a live object already exists there. --force quarantines the live '
            'copy first'])
        self.assertEqual((job.dest / 'drop.log').read_bytes(), b'live copy')
        code, out, err = self.run_cli('restore', '--state-dir', str(job.state), '--force',
                                      'drop.log')
        self.assertEqual(code, 0, err)
        self.assertEqual((job.dest / 'drop.log').read_bytes(), b'held bytes')
        self.assertIn(f'✓ 1 objects (10 B) moved back to {job.dest}/ · checked by size', out)
        self.assertIn('! 1 live objects quarantined first in run ', out)
        held = quarantine.summary(job.state)
        self.assertEqual(held['excluded'], (1, 4))
        self.assertEqual(held['replaced'], (1, 9))  # the live copy, held as replaced
        live = [path for path in Path(job.holder.root).rglob('drop.log')]
        self.assertEqual([path.read_bytes() for path in live], [b'live copy'])
        code, out, err = self.run_cli('restore', '--state-dir', str(job.state), 'notes/**')
        self.assertEqual(code, 0, err)
        self.assertEqual((job.dest / 'notes' / 'a.txt').read_bytes(), b'note')
        self.assertEqual(quarantine.summary(job.state)['excluded'], (0, 0))
        self.assertEqual([(event['run'], event['mode'], event['bytes'])
                          for event in job.events('restore')],
                         [(run, 'move_back', 10), (run, 'move_back', 4)])
        self.assertFalse(list(Path(job.holder.run_path(run, 'excluded')).rglob('*.*')))

    def test_a_nested_occupied_target_is_skipped_not_overwritten(self):
        job = LocalJob(self.root)
        job.hold(3, 'excluded', {'notes/deep/a.txt': b'held'})
        (job.dest / 'notes' / 'deep').mkdir(parents=True)
        (job.dest / 'notes' / 'deep' / 'a.txt').write_bytes(b'live')
        code, out, err = self.run_cli('restore', '--state-dir', str(job.state), 'notes/**')
        self.assertEqual(code, 0, err)
        self.assertIn('! 1 skipped: a live object already exists there.', out)
        self.assertEqual((job.dest / 'notes' / 'deep' / 'a.txt').read_bytes(), b'live')
        self.assertEqual(quarantine.summary(job.state)['excluded'], (1, 4))

    def test_every_call_on_s3_types_gets_no_check_bucket_and_no_max_delete(self):
        job = LocalJob(self.root)
        job.hold(3, 'excluded', {'drop.log': b'held'})
        job.hold(2, 'replaced', {'old.txt': b'old'})
        (job.dest / 'drop.log').write_bytes(b'live')
        real, calls = subprocess.run, []

        def record(command, *args, **kwargs):
            if command[0] == 'rclone':
                calls.append(command)
            return real(command, *args, **kwargs)

        original = cli.holder_for

        def s3_holder(*args, **kwargs):
            holder = original(*args, **kwargs)
            holder.kind = 's3'  # local paths, S3 flags: rclone accepts both
            return holder

        with patch.object(cli, 'holder_for', side_effect=s3_holder), \
             patch.object(quarantine.subprocess, 'run', side_effect=record):
            self.assertEqual(self.run_cli('restore', '--state-dir', str(job.state),
                                          '--force', 'drop.log')[0], 0)
            self.assertEqual(self.run_cli('restore', '--state-dir', str(job.state),
                                          '--to', str(self.root / 'out'), 'old.txt')[0], 0)
        # purge_run's S3 flag is covered by the slice-1 probe test; check_root
        # cannot run against a local path posing as S3.
        self.assertEqual({command[1] for command in calls}, {'lsjson', 'move', 'copyto'})
        for command in calls:
            self.assertIn('--s3-no-check-bucket', command)
            self.assertFalse([part for part in command if part.startswith('--max-delete')])

    def test_restore_refuses_size_and_age_limits_too(self):
        job = LocalJob(self.root)
        options = json.loads((job.state / 'options.json').read_text())
        (job.state / 'options.json').write_text(json.dumps({**options, 'min_size': 100,
                                                            'reference_time': NOW}))
        (job.source / 'tiny.txt').write_bytes(b'small')
        job.hold(1, 'excluded', {'tiny.txt': b'small'})
        code, _, err = self.run_cli('restore', '--state-dir', str(job.state), 'tiny.txt')
        self.assertEqual(code, 1)
        self.assertIn("✗ tiny.txt still excluded by the job's below minimum size limit", err)

    def test_replaced_versions_copy_out_and_never_move_back(self):
        job = LocalJob(self.root)
        run = job.hold(2, 'replaced', {'notes.txt': b'first version'})
        (job.dest / 'notes.txt').write_bytes(b'current')
        with patch('subprocess.run', no_rclone):
            code, _, err = self.run_cli('restore', '--state-dir', str(job.state), 'notes.txt')
        self.assertEqual(code, 1)
        self.assertEqual(err, '✗ 1 replaced versions match. Replaced versions are never moved '
                              'back in place: the next pass would overwrite them with the '
                              'current source file. Add --to DIR to copy them out; nothing '
                              'changed.')
        target = self.root / 'old-versions'
        code, out, err = self.run_cli('restore', '--state-dir', str(job.state), '--run', run,
                                      '--to', str(target))
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), [
            f'✓ 1 previous versions (13 B) copied out to {target}',
            '  The quarantine copies stay until 2026-11-14. Replaced versions are never moved '
            'back in place: the next pass would overwrite them with the current source file.'])
        self.assertEqual((target / 'notes.txt').read_bytes(), b'first version')
        self.assertEqual((job.dest / 'notes.txt').read_bytes(), b'current')
        self.assertTrue((Path(job.holder.run_path(run, 'replaced')) / 'notes.txt').exists())
        self.assertEqual(quarantine.summary(job.state)['replaced'], (1, 13))

    def test_a_path_held_in_several_runs_needs_run(self):
        job = LocalJob(self.root)
        first = job.hold(5, 'excluded', {'drop.log': b'one'})
        second = job.hold(1, 'excluded', {'drop.log': b'two'})
        with patch('subprocess.run', no_rclone):
            code, _, err = self.run_cli('restore', '--state-dir', str(job.state), 'drop.log')
        self.assertEqual(code, 1)
        self.assertEqual(err.splitlines(), [
            f'✗ drop.log is held in 2 runs: {first} (excluded), {second} (excluded)',
            'Choose one with --run RUN; erawan backup quarantine list GLOB shows every '
            'copy. Nothing changed.'])
        code, _, err = self.run_cli('restore', '--state-dir', str(job.state), '--run', second,
                                    'drop.log')
        self.assertEqual(code, 0, err)
        self.assertEqual((job.dest / 'drop.log').read_bytes(), b'two')

    def test_restore_and_purge_refuse_while_the_job_runs(self):
        job = LocalJob(self.root)
        job.hold(40, 'excluded', {'drop.log': b'one'})
        with (job.state / 'runner.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for argv in (['restore', 'drop.log'], ['purge', '--all', '--apply']):
                with patch('subprocess.run', no_rclone):
                    code, _, err = self.run_cli(*argv, '--state-dir', str(job.state))
                self.assertEqual(code, 1)
                self.assertEqual(err, '✗ A backup pass for state is running. Restore and '
                                      'purge wait until it stops; nothing changed.')
        self.assertFalse((job.dest / 'drop.log').exists())
        self.assertEqual(quarantine.summary(job.state)['objects'], 1)

    # purge -------------------------------------------------------------------

    def test_purge_previews_then_applies_older_than_with_a_fake_clock(self):
        job = LocalJob(self.root)
        old = job.hold(40, 'excluded', {'drop.log': b'old'})
        mixed = job.hold(35, 'replaced', {'a.txt': b'aa'})
        Path(job.holder.run_path(mixed, 'excluded')).mkdir(parents=True)
        (Path(job.holder.run_path(mixed, 'excluded')) / 'b.txt').write_bytes(b'bbb')
        young = job.hold(5, 'excluded', {'keep.log': b'young'})
        code, out, err = self.run_cli('purge', '--state-dir', str(job.state),
                                      '--older-than', '30')
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines()[-1], 'Would purge 2 run folders · 2 objects · 5 B. '
                                               'Add --apply to delete them permanently; '
                                               'nothing changed.')
        self.assertTrue(Path(job.holder.run_path(old)).exists())
        code, out, err = self.run_cli('purge', '--state-dir', str(job.state),
                                      '--older-than', '30', '--apply')
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines()[-1], '✓ Purged 2 run folders · 2 objects · 5 B.')
        self.assertFalse(Path(job.holder.run_path(old)).exists())
        self.assertFalse(Path(job.holder.run_path(mixed)).exists())
        self.assertTrue((Path(job.holder.run_path(young, 'excluded')) / 'keep.log').exists())
        self.assertEqual([event['run'] for event in job.events('quarantine_purge')],
                         [old, mixed])
        self.assertEqual(quarantine.summary(job.state)['objects'], 1)

    def test_purge_path_guard_refuses_before_any_rclone_call(self):
        job = LocalJob(self.root)
        job.hold(40, 'excluded', {'drop.log': b'old'})
        code, _, err = self.run_cli('purge', '--state-dir', str(job.state), '--run', '../x',
                                    '--apply')
        self.assertEqual((code, err), (1, "✗ '../x' is not a run name such as "
                                          "20261017T120412Z-0001."))
        bad = quarantine.Quarantine(job.state, str(job.dest), 'state', 30, kind='local',
                                    root=str(job.dest.parent))
        with patch.object(cli, 'holder_for', return_value=bad), \
             patch('subprocess.run', no_rclone):
            code, _, err = self.run_cli('purge', '--state-dir', str(job.state), '--all',
                                        '--apply')
        self.assertEqual(code, 1)
        self.assertIn('Refusing quarantine operation', err)
        self.assertTrue(job.dest.parent.exists())
        self.assertEqual(quarantine.summary(job.state)['objects'], 1)

    # end to end through the runner and the CLI -------------------------------

    def test_runner_held_exclusion_restores_through_erawan(self):
        fixture = Fixture(self.root)
        self.addCleanup(fixture.close)
        (fixture.source / 'drop.log').write_bytes(b'excluded bytes')
        self.assertEqual(fixture.run('--quarantine-days', '30')[0], 0)
        fixture.excludes.write_text('drop.log\n')
        self.assertEqual(fixture.run()[0], 0)
        self.assertFalse((fixture.dest / 'drop.log').exists())
        fixture.excludes.write_text('')
        erawan = [str(BIN / 'erawan'), 'backup', 'quarantine']
        env = {**os.environ}
        result = subprocess.run([*erawan, 'restore', '--state-dir', str(fixture.state),
                                 'drop.log'], capture_output=True, text=True, env=env,
                                check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('✓ 1 objects (14 B) moved back to fixture:', result.stdout)
        self.assertEqual((fixture.dest / 'drop.log').read_bytes(), b'excluded bytes')
        self.assertEqual(quarantine.summary(fixture.state)['excluded'], (0, 0))
        for argv in (['--help'], ['list', '--help'], ['restore', '--help'],
                     ['purge', '--help']):
            help_text = subprocess.run([*erawan, *argv], capture_output=True, text=True,
                                       check=False)
            self.assertEqual(help_text.returncode, 0, help_text.stderr)
            self.assertIn('usage: erawan backup quarantine', help_text.stdout)


if __name__ == '__main__':
    unittest.main()
