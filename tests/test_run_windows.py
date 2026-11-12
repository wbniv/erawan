"""Run windows in the runner: gate, exit mapping, deadline and the off path.

Run-windows plan Verification steps 3, 4 and 8. Local-backend fixtures only;
the clock is replaced, so no test waits for a real window.
"""

import json
import os
from pathlib import Path
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import backup  # noqa: E402
import windows  # noqa: E402
from test_windows import utc  # noqa: E402


# The last runner without run windows. Its command lines are the off path.
BASELINE = '282ca236'
COMMON_PREFIX = ['rclone', '--links', '--metadata', '--use-json-log']
WINDOW = ['--window', '10:00-11:00', '--zone', 'UTC']
NEXT_OPEN = '2026-10-20T10:00:00Z'
POLL = 0.05
REAL_SLEEP = time.sleep


def limit_resources():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (2_000_000 * 1024, 2_000_000 * 1024))


class Stop(BaseException):
    """Ends a runner that is waiting for its next window."""


class Fixture:
    """A local-backend rclone remote named ``fixture`` over a temporary tree."""

    def __init__(self, root):
        self.root = root
        self.source, self.dest, self.state = (root / name for name in
                                              ('source', 'dest', 'state'))
        self.source.mkdir()
        self.dest.mkdir()
        self.excludes = root / 'exclude.txt'
        self.excludes.write_text('')
        self.config = root / 'rclone.conf'
        self.config.write_text('[fixture]\ntype = local\n')
        self.env = patch.dict(os.environ, {'RCLONE_CONFIG': str(self.config)})
        self.env.start()
        self.launches = []

    def close(self):
        self.env.stop()

    def status(self):
        path = self.state / 'status.json'
        return json.loads(path.read_text()) if path.exists() else {}

    def options(self):
        return json.loads((self.state / 'options.json').read_text())

    def log(self):
        return (self.state / 'runner.log').read_text()

    def run(self, *extra, clock, rewrite=None, waits=3, environ=None, dest=None):
        """Run the real runner; stop it after ``waits`` polls in waiting_for_window.

        Returns the exit code, or ``'waiting'`` when stopped while waiting. Any
        60-second sleep stops the run too and is recorded in ``self.long_sleeps``.
        """
        real = subprocess.Popen
        self.commands, self.long_sleeps, self.processes = [], [], []
        waited = [0]

        def record(command, *args, **kwargs):
            if command[:1] == ['rclone'] or command[:1] == [Path('rclone')]:
                self.commands.append([str(part).replace(str(self.root), '<ROOT>')
                                      for part in command])
                self.launches.append((time.monotonic(), command))
            if rewrite is not None:
                command = rewrite(command)
            process = real(command, *args, **kwargs)
            self.processes.append((command, process))
            return process

        def sleep(seconds):
            if seconds >= 60:
                self.long_sleeps.append(seconds)
                raise Stop(f'{seconds} s retry')
            if seconds == POLL and self.status().get('phase') in ('waiting_for_window',
                                                                   'cap_reached'):
                waited[0] += 1
                if waited[0] >= waits:
                    self.stopped_at = time.monotonic()
                    raise Stop('waiting')
            REAL_SLEEP(min(seconds, POLL))

        argv = ['backup.py', '--source', str(self.source),
                '--dest', dest or f'fixture:{self.dest}', '--state-dir', str(self.state),
                '--exclude-file', str(self.excludes), '--accept-fidelity-loss', *extra]
        with patch.object(backup, 'QUIET_POLLS', 0), \
             patch.object(backup, 'POLL_SECONDS', POLL), \
             patch.object(backup.time, 'sleep', sleep), \
             patch.object(backup, 'clock', clock), \
             patch.dict(os.environ, environ or {}), \
             patch.object(sys, 'argv', argv), \
             patch.object(backup.subprocess, 'Popen', record):
            try:
                return backup.main()
            except Stop:
                return 'waiting' if not self.long_sleeps else 'retried'

    def runner_commands(self, verb=None):
        return [command for command in self.commands
                if command[:4] == COMMON_PREFIX and (verb is None or verb in command)]


def flags_of(command):
    return [part for part in command if part in ('--max-duration', '--cutoff-mode')]


class RunWindowTests(unittest.TestCase):
    def setUp(self):
        limit_resources()
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def fixture(self, name='job'):
        (self.root / name).mkdir()
        fixture = Fixture(self.root / name)
        self.addCleanup(fixture.close)
        return fixture

    def assert_no_inplace(self, fixture):
        self.assertFalse(any('--inplace' in command for command in fixture.commands))

    # Step 3 --------------------------------------------------------------

    def test_window_closing_mid_batch_waits_without_a_relaunch_loop(self):
        for mode in ('soft', 'hard'):
            with self.subTest(mode=mode):
                fixture = self.fixture(mode)
                payload = os.urandom(4 * 1024 * 1024)
                (fixture.source / 'big.bin').write_bytes(payload)
                launched = {}

                def clock():
                    # One second of window left when the copy starts, then real time.
                    base = utc(2026, 10, 19, 10, 59, 59)
                    return base + (time.monotonic() - launched['copy']
                                   if 'copy' in launched else 0)

                def note(command):
                    if command[:4] == COMMON_PREFIX and 'copy' in command:
                        launched.setdefault('copy', time.monotonic())
                    return command

                code = fixture.run(*WINDOW, '--window-end', mode, '--bwlimit', '1M',
                                   clock=clock, rewrite=note)
                self.assertEqual(code, 'waiting', fixture.log())
                copies = fixture.runner_commands('copy')
                self.assertEqual(len(copies), 1, copies)  # launched once, not every 60 s
                self.assertEqual(flags_of(copies[0]), ['--max-duration', '--cutoff-mode'])
                at = copies[0].index('--max-duration')
                self.assertEqual(copies[0][at:at + 4],
                                 ['--max-duration', '1s', '--cutoff-mode', mode])
                self.assertEqual(fixture.long_sleeps, [])
                status = fixture.status()
                self.assertEqual(status['phase'], 'waiting_for_window')
                self.assertEqual(status['next_open'], NEXT_OPEN)
                self.assertEqual(status['last_limit']['how'],
                                 'rclone exit 10 (limit reached, not an error)')
                log = fixture.log()
                self.assertIn('copy_batches: limit reached (--max-duration), rclone exit 10; '
                              'not a failure', log)
                self.assertIn(f'relaunch suppressed until {NEXT_OPEN}', log)
                self.assertNotIn('failed', log)
                self.assertNotIn('retrying', log)
                self.assertFalse((fixture.state / 'cursor.txt').exists())
                landed = fixture.dest / 'big.bin'
                if mode == 'soft':  # the running file finished after the limit
                    self.assertEqual(landed.read_bytes(), payload)
                else:  # cut at once; rclone removed its partial file
                    self.assertFalse(landed.exists())
                    self.assertEqual(list(fixture.dest.rglob('*.partial')), [])
                self.assert_no_inplace(fixture)

    # Step 4 --------------------------------------------------------------

    def test_content_check_outliving_the_window_is_stopped_by_the_runner(self):
        fixture = self.fixture()
        (fixture.source / 'a.txt').write_bytes(b'one')
        started = {}

        def clock():
            # The window is wide open until the check starts; then 0.5 s are left.
            if 'check' not in started:
                return utc(2026, 10, 19, 10, 0)
            return utc(2026, 10, 19, 10, 59, 59) + 0.5 + time.monotonic() - started['check']

        def slow_check(command):
            if 'check' in command:
                started['check'] = time.monotonic()
                return ['bash', '-c', 'set -euo pipefail; exec sleep 30']
            return command

        code = fixture.run(*WINDOW, '--delete-source-after-verify', clock=clock,
                           rewrite=slow_check)
        self.assertEqual(code, 'waiting', fixture.log())
        checks = fixture.runner_commands('check')
        self.assertEqual(len(checks), 1)
        self.assertEqual(flags_of(checks[0]), [])  # the runner owns this deadline
        stopped = [process for command, process in fixture.processes
                   if command[:2] == ['bash', '-c']]
        self.assertIsNotNone(stopped[0].poll())
        deadline = started['check'] + 0.5
        elapsed = fixture.stopped_at - deadline
        self.assertLess(elapsed, POLL + 30)  # POLL_SECONDS plus the SIGINT grace
        self.assertLess(elapsed, 5, 'SIGINT alone ends a check')
        status = fixture.status()
        self.assertEqual(status['phase'], 'waiting_for_window')
        self.assertEqual((status['last_limit']['phase'], status['last_limit']['how']),
                         ('verify_content', 'stopped by the runner at the window end'))
        # The next window repeats the final stage: final copy, then verification.
        self.assertEqual(status['waiting_phase'], 'final_copy')
        self.assertEqual(status['next_open'], NEXT_OPEN)
        self.assertIn('verify_content: run window closed; the runner stopped rclone at the '
                      'deadline', fixture.log())
        self.assertIn('the source is untouched', fixture.log())
        self.assertTrue((fixture.source / 'a.txt').exists())
        self.assertFalse((fixture.state / 'source-deletion.json').exists())
        self.assertEqual(fixture.long_sleeps, [])
        self.assert_no_inplace(fixture)

    # Gate and restart ----------------------------------------------------

    def test_outside_the_window_no_rclone_transfer_starts(self):
        fixture = self.fixture()
        (fixture.source / 'a.txt').write_bytes(b'one')
        code = fixture.run(*WINDOW, clock=lambda: utc(2026, 10, 19, 12, 0), waits=5)
        self.assertEqual(code, 'waiting')
        self.assertEqual(fixture.runner_commands(), [])
        self.assertEqual(fixture.long_sleeps, [])
        status = fixture.status()
        self.assertEqual((status['phase'], status['waiting_phase'], status['next_open']),
                         ('waiting_for_window', 'copy_batches', NEXT_OPEN))
        self.assertEqual(fixture.log().count('outside the run window'), 1)
        self.assertEqual(list(fixture.dest.iterdir()), [])

    def test_restart_recomputes_next_open_from_saved_options(self):
        fixture = self.fixture()
        (fixture.source / 'a.txt').write_bytes(b'one')
        noon = utc(2026, 10, 19, 12, 0)
        # No --zone: the host's zone at creation is saved with the job.
        code = fixture.run('--window', '01:00-07:00', clock=lambda: noon,
                           environ={'TZ': 'Asia/Bangkok'})
        self.assertEqual(code, 'waiting')
        self.assertEqual(fixture.options()['zone'], 'Asia/Bangkok')
        self.assertEqual(fixture.status()['next_open'], '2026-10-19T18:00:00Z')
        # A restart with no window options, on a host now in another zone.
        (fixture.state / 'status.json').unlink()
        code = fixture.run(clock=lambda: noon, environ={'TZ': 'America/New_York'})
        self.assertEqual(code, 'waiting')
        self.assertEqual(fixture.status()['next_open'], '2026-10-19T18:00:00Z')
        self.assertEqual({key: fixture.options()[key] for key in backup.WINDOW_KEYS},
                         {'window': '01:00-07:00', 'zone': 'Asia/Bangkok',
                          'window_end': 'soft'})
        self.assertEqual(fixture.runner_commands(), [])
        # --window off removes the window; the job then runs to completion.
        (fixture.state / 'status.json').unlink()
        code = fixture.run('--window', 'off', clock=lambda: noon)
        self.assertEqual(code, 0, fixture.log())
        self.assertFalse(set(backup.WINDOW_KEYS) & set(fixture.options()))
        self.assertTrue(all(flags_of(command) == [] for command in fixture.commands))

    def test_window_arguments_are_validated_at_parse(self):
        fixture = self.fixture()
        for extra, message in ((['--window', '22:00-7:00'], 'HH:MM on the 24-hour clock'),
                               (['--window', '22:00-07:00', '--zone', 'Mars/Base'],
                                'IANA time zone'),
                               (['--zone', 'UTC'], 'applies only with --window or --daily-cap'),
                               (['--window-end', 'hard'], 'applies only with --window')):
            with self.subTest(extra=extra), \
                 patch.object(sys, 'stderr', open(os.devnull, 'w')) as quiet:
                self.addCleanup(quiet.close)
                with self.assertRaises(SystemExit):
                    fixture.run(*extra, clock=lambda: 0)
        with patch.object(sys, 'stderr', open(os.devnull, 'w')) as quiet:
            self.addCleanup(quiet.close)
            with patch.dict(os.environ, {'TZ': 'Nowhere/Land'}), \
                 self.assertRaises(SystemExit):
                fixture.run('--window', '22:00-07:00', clock=lambda: 0)
        self.assertFalse((fixture.state / 'options.json').exists())

    # Quarantine ----------------------------------------------------------

    def test_quarantine_copies_get_the_limit_and_its_server_side_calls_do_not(self):
        fixture = self.fixture()
        for name, data in (('a.txt', b'one'), ('c.log', b'three')):
            (fixture.source / name).write_bytes(data)
        (fixture.dest / 'c.log').write_bytes(b'old')
        fixture.excludes.write_text('c.log\n')
        code = fixture.run(*WINDOW, '--quarantine-days', '30',
                           clock=lambda: utc(2026, 10, 19, 10, 0))
        self.assertEqual(code, 0, fixture.log())
        verbs = set()
        for command in fixture.commands:
            limited = flags_of(command)
            if 'copy' in command and command[:4] == COMMON_PREFIX:
                at = command.index('--max-duration')
                self.assertEqual(command[at:at + 4],
                                 ['--max-duration', '3600s', '--cutoff-mode', 'soft'])
                verbs.add('copy')
            else:
                self.assertEqual(limited, [], command)
                verbs.update(verb for verb in ('move', 'check', 'purge', 'lsjson')
                             if verb in command)
        self.assertEqual(verbs, {'copy', 'move', 'check', 'purge', 'lsjson'})
        self.assertTrue(any('--backup-dir' in command for command in fixture.commands))
        self.assert_no_inplace(fixture)


def baseline_bin(root):
    """Extract the baseline runner's bin/ with git archive, or None outside its repo."""
    try:
        top = subprocess.run(['git', '-C', str(BIN), 'rev-parse', '--show-toplevel'],
                             capture_output=True, text=True, check=True).stdout.strip()
        prefix = subprocess.run(['git', '-C', str(BIN), 'rev-parse', '--show-prefix'],
                                capture_output=True, text=True, check=True).stdout.strip()
        archive = subprocess.run(['git', '-C', top, 'archive', BASELINE, prefix],
                                 capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    root.mkdir(parents=True)
    subprocess.run(["tar", "-x", "-C", str(root)], input=archive, check=True)
    return root / prefix


DRIVER = r'''
import json, subprocess, sys
from unittest.mock import patch
bin_dir, root, remote, out, *extra = sys.argv[1:]
sys.path.insert(0, bin_dir)
import backup
real, seen = subprocess.Popen, []
def record(command, *args, **kwargs):
    seen.append([str(part).replace(root, '<ROOT>') for part in command])
    return real(command, *args, **kwargs)
source = f'fixture:{root}/source' if remote == '1' else f'{root}/source'
argv = ['backup.py', '--source', source, '--dest', f'fixture:{root}/dest',
        '--state-dir', f'{root}/state', '--exclude-file', f'{root}/exclude.txt',
        '--accept-fidelity-loss', *extra]
with patch.object(backup, 'QUIET_POLLS', 0), patch.object(backup, 'POLL_SECONDS', 0), \
     patch.object(backup.time, 'sleep', lambda seconds: None), \
     patch.object(sys, 'argv', argv), patch.object(backup.subprocess, 'Popen', record):
    code = backup.main()
with open(out, 'w') as stream:
    json.dump({'code': code, 'commands': seen}, stream)
'''


@unittest.skipUnless(shutil.which('git'), 'git is needed to extract the baseline runner')
class OffPathTests(unittest.TestCase):
    """Step 8: with no window option, every command line is the baseline's."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.baseline = baseline_bin(self.root / 'baseline')
        if self.baseline is None:
            self.skipTest(f'baseline {BASELINE} is not in this repository')
        (self.root / 'driver.py').write_text(DRIVER)

    def tearDown(self):
        self.directory.cleanup()

    def scenario(self, bin_dir, name, *, remote=False, special=False, second=False,
                 extra=()):
        root = self.root / name
        for part in ('source', 'dest'):
            (root / part).mkdir(parents=True)
        for file, data in (('a.txt', b'one'), ('b.txt', b'two'), ('c.log', b'three')):
            (root / 'source' / file).write_bytes(data)
        (root / 'dest/c.log').write_bytes(b'old')
        (root / 'exclude.txt').write_text('c.log\n')
        if special:
            (root / 'source/t\tx.log').write_bytes(b'tab')
            (root / 'dest/t\tx.log').write_bytes(b'old')
            (root / 'exclude.txt').write_text('c.log\nt\tx.log\n')
        (root / 'rclone.conf').write_text('[fixture]\ntype = local\n')
        env = {**os.environ, 'RCLONE_CONFIG': str(root / 'rclone.conf')}

        def once(*options):
            out = root / 'commands.json'
            subprocess.run([sys.executable, str(self.root / 'driver.py'), str(bin_dir),
                            str(root), '1' if remote else '0', str(out), *options],
                           env=env, capture_output=True, check=True,
                           preexec_fn=limit_resources)
            result = json.loads(out.read_text())
            # Quarantine run folders carry the time they were made.
            text = re.sub(r'\d{8}T\d{6}Z-\d{4}', '<RUN>', json.dumps(result['commands']))
            return result['code'], [command for command in json.loads(text)
                                    if command[:4] == COMMON_PREFIX]

        runs = [once('--max-prune-files', '10', *extra)]
        if second:
            (root / 'source/a.txt').write_bytes(b'one changed')
            (root / 'source/b.txt').chmod(0o600)
            runs.append(once(*extra))
        return runs

    def test_command_lines_equal_the_baseline_runner_byte_for_byte(self):
        cases = {'local': {'second': True}, 'remote': {'remote': True},
                 'special': {'special': True},
                 'quarantine': {'second': True, 'extra': ('--quarantine-days', '30')}}
        for name, settings in cases.items():
            with self.subTest(case=name):
                old = self.scenario(self.baseline, f'old-{name}', **settings)
                new = self.scenario(BIN, f'new-{name}', **settings)
                normalized = [(code, json.loads(json.dumps(commands).replace(
                    f'new-{name}', f'old-{name}'))) for code, commands in new]
                self.assertEqual(normalized, old)
                self.assertTrue(all(code == 0 for code, _ in new))
                flat = [part for _, commands in new for command in commands
                        for part in command]
                for absent in ('--inplace', '--max-duration', '--cutoff-mode', '--max-transfer',
                               '--s3-chunk-size', '--s3-upload-concurrency'):
                    self.assertNotIn(absent, flat)


if __name__ == '__main__':
    unittest.main()
