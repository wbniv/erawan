"""The daily cap: counting, exit 8, one transfer at a time, and the window together.

Run-windows plan slice 2 and Verification step 5. Local-backend fixtures only.
rclone journals real times, so these runs use the real clock, shifted by whole
days to stand for a later day, in a zone whose local time is far from midnight.
"""

from datetime import datetime, timezone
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
from zoneinfo import ZoneInfo


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import backup  # noqa: E402
import windows  # noqa: E402
from test_run_windows import COMMON_PREFIX, Fixture, limit_resources  # noqa: E402
from test_windows import at, utc  # noqa: E402


MIB = 2 ** 20
CAP = 2 * MIB + MIB // 2  # room for two 1 MiB files, not three


def quiet_zone():
    """A zone where it is now between 02:00 and 21:59, so no test day ends mid-run."""
    for zone in ('UTC', 'Asia/Bangkok', 'America/New_York', 'Asia/Tokyo'):
        if 2 <= datetime.now(ZoneInfo(zone)).hour <= 21:
            return zone
    raise AssertionError('no quiet zone')


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def copies(fixture):
    return [command for command in fixture.runner_commands() if 'copy' in command]


def has(command, *parts):
    text = '\0'.join(command)
    return '\0'.join(parts) in text


class LedgerTests(unittest.TestCase):
    def test_counts_confirmed_transfer_copies_of_the_local_day_only(self):
        zone = 'Asia/Bangkok'
        now = at(zone, 2026, 10, 18, 12, 0)
        events = [
            {'time': iso(at(zone, 2026, 10, 18, 0, 5)), 'action': 'copy',
             'phase': 'copy_batches', 'bytes': 100, 'outcome': 'confirmed'},
            {'time': '2026-10-18 09:00:00 +07', 'action': 'copy', 'phase': 'final_copy',
             'bytes': 20, 'outcome': 'confirmed'},
            # Yesterday in Bangkok, though the same UTC date.
            {'time': iso(at(zone, 2026, 10, 17, 23, 59)), 'action': 'copy',
             'phase': 'copy_batches', 'bytes': 1000, 'outcome': 'confirmed'},
            {'time': iso(now - 60), 'action': 'quarantine', 'phase': 'copy_batches',
             'bytes': 5000, 'outcome': 'confirmed'},
            {'time': iso(now - 60), 'action': 'verify', 'phase': 'verify_content',
             'bytes': 7000, 'outcome': 'confirmed'},
            {'time': iso(now - 60), 'action': 'copy', 'phase': 'prune_excluded',
             'bytes': 9000, 'outcome': 'confirmed'},
            {'time': iso(now - 60), 'action': 'copy', 'phase': 'copy_batches',
             'bytes': None, 'outcome': 'confirmed'},
        ]
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            journal = state / 'events.jsonl'
            journal.write_text(''.join(json.dumps(event) + '\n' for event in events))
            ledger = backup.CapLedger(state, zone)
            self.assertEqual(ledger.used(now), 120)
            with journal.open('a') as stream:
                stream.write(json.dumps({'time': iso(now), 'action': 'copy',
                                         'phase': 'copy_batches', 'bytes': 3,
                                         'outcome': 'confirmed'}) + '\n')
                stream.write('{"time": "partial line')
            self.assertEqual(ledger.used(now), 123)
            # A restart reads the same answer; the next local day starts at zero.
            self.assertEqual(backup.CapLedger(state, zone).used(now), 123)
            self.assertEqual(ledger.used(at(zone, 2026, 10, 19, 0, 1)), 0)

    def test_resume_after_cap_is_a_new_day_inside_the_window(self):
        zone = 'Asia/Bangkok'
        night = windows.parse('01:00-07:00', zone)
        self.assertEqual(windows.resume_after_cap(at(zone, 2026, 10, 18, 4, 30), zone, night),
                         at(zone, 2026, 10, 19, 1, 0))
        late = windows.parse('22:00-07:00', zone)
        self.assertEqual(windows.resume_after_cap(at(zone, 2026, 10, 18, 22, 30), zone, late),
                         at(zone, 2026, 10, 19, 0, 0))
        self.assertEqual(windows.resume_after_cap(at(zone, 2026, 10, 18, 12, 0), zone),
                         at(zone, 2026, 10, 19, 0, 0))

    def test_cap_limit_flags(self):
        cap_only = backup.RunLimit(None, cap_left=1234)
        self.assertEqual(cap_only.flags(), ['--max-transfer', '1234B', '--transfers', '1',
                                            '--cutoff-mode', 'cautious'])
        with patch.object(backup, 'clock', lambda: 0):
            soft = backup.RunLimit(60, 'soft', cap_left=5)
            self.assertEqual(soft.flags(), ['--max-duration', '60s', '--max-transfer', '5B',
                                            '--transfers', '1', '--cutoff-mode', 'cautious'])
            hard = backup.RunLimit(60, 'hard', cap_left=5)
            self.assertEqual(hard.owner, 'runner')
            self.assertEqual(hard.flags(), ['--max-transfer', '5B', '--transfers', '1',
                                            '--cutoff-mode', 'cautious'])
            self.assertEqual(backup.RunLimit(60, 'hard').flags(),
                             ['--max-duration', '60s', '--cutoff-mode', 'hard'])
            self.assertIsNone(cap_only.by_runner())
            self.assertIsNone(soft.by_runner().cap_left)


class CapRunTests(unittest.TestCase):
    def setUp(self):
        limit_resources()
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.zone = quiet_zone()

    def tearDown(self):
        self.directory.cleanup()

    def fixture(self, files=4, size=MIB, name='job'):
        (self.root / name).mkdir()
        fixture = Fixture(self.root / name)
        self.addCleanup(fixture.close)
        for number in range(files):
            (fixture.source / f'f{number}.bin').write_bytes(os.urandom(size))
        return fixture

    def journaled(self, fixture, day_epoch):
        start, end = windows.local_day(day_epoch, self.zone)
        return sum(event['bytes'] for event in map(json.loads, (
            fixture.state / 'events.jsonl').read_text().splitlines())
            if event['action'] == 'copy' and
            start <= backup.event_epoch(event['time']) < end)

    # Step 5 --------------------------------------------------------------

    def test_capped_run_ends_cap_reached_on_exit_8_and_resumes_next_day(self):
        fixture = self.fixture()
        cap = ['--daily-cap', f'{CAP}B', '--zone', self.zone]
        code = fixture.run(*cap, clock=time.time)
        self.assertEqual(code, 'waiting', fixture.log())
        (copy,) = copies(fixture)
        self.assertTrue(has(copy, '--max-transfer', f'{CAP}B', '--transfers', '1',
                            '--cutoff-mode', 'cautious'), copy)
        self.assertNotIn('--max-duration', copy)
        self.assertEqual(fixture.options()['transfers'], 16)  # the saved value is kept
        status = fixture.status()
        self.assertEqual(status['phase'], 'cap_reached')
        midnight = windows.local_day(time.time(), self.zone)[1]
        self.assertEqual(status['next_open_epoch'], midnight)
        self.assertEqual(status['last_limit']['how'],
                         'rclone exit 8 (daily cap reached, not an error)')
        self.assertIsNone(status['cap_note'])
        self.assertIn('daily cap reached (--max-transfer), rclone exit 8; not a failure',
                      fixture.log())
        self.assertEqual(fixture.long_sleeps, [])
        self.assertNotIn('retrying', fixture.log())
        landed = sorted(path.name for path in fixture.dest.iterdir())
        self.assertEqual(len(landed), 2)  # two of the four 1 MiB files fit
        today = self.journaled(fixture, time.time())
        self.assertEqual(today, 2 * MIB)
        self.assertLessEqual(today, CAP)
        # The next local day: the cap is free again and the job finishes.
        tomorrow = lambda: time.time() + 86400
        code = fixture.run(clock=tomorrow)
        self.assertEqual(code, 0, fixture.log())
        # The two files copied yesterday are not forced and re-sent.
        self.assertIn('forcing 2 changed or unknown source paths in this batch', fixture.log())
        self.assertEqual(len(list(fixture.dest.iterdir())), 4)
        self.assertLessEqual(self.journaled(fixture, tomorrow()), CAP)

    def test_one_transfer_holds_the_cap(self):
        """The ruling's premise, on the measured fixture: 4 x 4 MiB, 6 MiB cap.

        With four transfers rclone overshoots, but only when all four files start
        before the cap trips, which depends on timing; that contrast is recorded
        in cutoff-results.txt, not asserted here.
        """
        fixture = self.fixture(size=4 * MIB)
        target = fixture.root / 'dest-1'
        target.mkdir()
        subprocess.run(['rclone', 'copy', str(fixture.source), str(target), '--transfers',
                        '1', '--bwlimit', '2M', '--max-transfer', '6MiB',
                        '--cutoff-mode', 'cautious'],
                       capture_output=True, preexec_fn=limit_resources)
        landed = sum(path.stat().st_size for path in target.iterdir())
        self.assertEqual(landed, 4 * MIB)  # held: the second file would not fit

    def test_restart_with_the_cap_used_starts_no_rclone_copy(self):
        fixture = self.fixture()
        fixture.state.mkdir()
        (fixture.state / 'events.jsonl').write_text(json.dumps(
            {'time': iso(time.time() - 5), 'action': 'copy', 'phase': 'copy_batches',
             'bytes': CAP, 'outcome': 'confirmed'}) + '\n')
        code = fixture.run('--daily-cap', f'{CAP}B', '--zone', self.zone, clock=time.time)
        self.assertEqual(code, 'waiting')
        self.assertEqual(copies(fixture), [])
        status = fixture.status()
        self.assertEqual((status['phase'], status['cap_used_today']), ('cap_reached', CAP))
        self.assertIn('the daily cap is used; no rclone process starts', fixture.log())

    def test_status_text_for_room_left_and_cap_reached(self):
        import progress
        zone = 'Asia/Bangkok'
        now = at(zone, 2026, 10, 18, 4, 30)
        day = windows.local_day(now, zone)
        base = {'daily_cap': 50 * 2 ** 30, 'zone': zone, 'cap_day_start_epoch': day[0],
                'cap_used_today': int(41.8 * 2 ** 30), 'phase': 'copy_batches'}
        self.assertEqual(progress.cap_lines(base, now), [
            'Daily cap: 41.8 GiB of 50.0 GiB today · 8.2 GiB left · resets 2026-10-19 00:00 '
            '+07 (2026-10-18T17:00:00Z) · completed files only'])
        reached = {**base, 'phase': 'cap_reached', 'cap_used_today': 50 * 2 ** 30,
                   'window': '01:00-07:00', 'waiting_phase': 'copy_batches',
                   'next_open_epoch': at(zone, 2026, 10, 19, 1, 0)}
        self.assertEqual(progress.cap_lines(reached, now), [
            'Daily cap: 50.0 GiB of 50.0 GiB today · 0 B left · resets 2026-10-19 00:00 +07 '
            '(2026-10-18T17:00:00Z) · completed files only',
            '⏸ cap_reached · 50.0 GiB of 50.0 GiB · resumes 2026-10-19 01:00 +07 '
            '(2026-10-18T18:00:00Z) · in 20 h 30 min',
            '  the cap resets at 00:00 +07 · next window opens 2026-10-19 01:00 +07',
            '  then: Copying source files to destination'])
        # Yesterday's count is not today's.
        self.assertIn('0 B of 50.0 GiB today',
                      progress.cap_lines({**base, 'cap_day_start_epoch': day[0] - 86400},
                                         now)[0])
        self.assertEqual(progress.phase_label('cap_reached'), 'Daily cap reached')

    def test_a_changed_cap_applies_at_once_and_an_unchanged_one_stays_spent(self):
        fixture = self.fixture(files=1, size=3 * MIB)
        cap = ['--zone', self.zone]
        self.assertEqual(fixture.run('--daily-cap', '1MiB', *cap, clock=time.time), 'waiting')
        self.assertEqual(fixture.status()['cap_note'], 'the next file does not fit the daily cap')
        self.assertEqual(fixture.status()['cap_reached_cap'], MIB)
        # An unchanged cap after a restart, the same local day: no relaunch.
        self.assertEqual(fixture.run(clock=time.time), 'waiting')
        self.assertEqual(copies(fixture), [])
        self.assertEqual(fixture.status()['phase'], 'cap_reached')
        # A raised cap, the same local day: copying starts and completes now.
        self.assertEqual(fixture.run('--daily-cap', '10MiB', clock=time.time), 0, fixture.log())
        self.assertEqual(len(copies(fixture)), 2)  # batch and final copy
        self.assertEqual(len(list(fixture.dest.iterdir())), 1)
        self.assertIsNone(fixture.status()['cap_note'])

    def test_cap_off_clears_a_spent_day(self):
        fixture = self.fixture(files=1, size=3 * MIB)
        self.assertEqual(fixture.run('--daily-cap', '1MiB', '--zone', self.zone,
                                     clock=time.time), 'waiting')
        self.assertEqual(fixture.run('--daily-cap', 'off', clock=time.time), 0, fixture.log())
        status = fixture.status()
        self.assertEqual((status['cap_reached_day'], status['cap_reached_cap'],
                          status['cap_note']), (None, None, None))
        self.assertEqual(len(list(fixture.dest.iterdir())), 1)

    def test_a_file_larger_than_the_cap_says_it_does_not_fit(self):
        fixture = self.fixture(files=1, size=3 * MIB)
        code = fixture.run('--daily-cap', '1MiB', '--zone', self.zone, clock=time.time)
        self.assertEqual(code, 'waiting')
        self.assertEqual(len(copies(fixture)), 1)
        status = fixture.status()
        self.assertEqual(status['phase'], 'cap_reached')
        self.assertEqual(status['cap_note'], 'the next file does not fit the daily cap')
        import progress
        self.assertIn('the next file does not fit the daily cap', progress.display(fixture.state))

    # Window and cap together ---------------------------------------------

    def window_now(self, hours=2):
        hour = datetime.now(ZoneInfo(self.zone)).hour
        return f'{hour:02d}:00-{(hour + hours) % 24:02d}:00'

    def test_soft_window_and_cap_share_cautious_and_keep_max_duration(self):
        fixture = self.fixture(files=1)
        code = fixture.run('--daily-cap', '1GiB', '--window', self.window_now(),
                           '--zone', self.zone, clock=time.time)
        self.assertEqual(code, 0, fixture.log())
        for copy in copies(fixture):
            self.assertIn('--max-duration', copy)
            self.assertTrue(has(copy, '--transfers', '1', '--cutoff-mode', 'cautious'))
            self.assertEqual(copy.count('--cutoff-mode'), 1)

    def test_hard_window_and_cap_runner_stops_at_the_deadline(self):
        fixture = self.fixture(files=1)
        window = self.window_now()
        deadline = windows.parse(window, self.zone).closes_at(time.time())
        started = {}

        def clock():
            if 'copy' not in started:
                return time.time()
            return deadline - 0.5 + time.monotonic() - started['copy']

        def slow_copy(command):
            if command[:4] == COMMON_PREFIX and 'copy' in command:
                started['copy'] = time.monotonic()
                return ['bash', '-c', 'set -euo pipefail; exec sleep 30']
            return command

        code = fixture.run('--daily-cap', '1GiB', '--window', window, '--window-end', 'hard',
                           '--zone', self.zone, clock=clock, rewrite=slow_copy)
        self.assertEqual(code, 'waiting', fixture.log())
        (copy,) = copies(fixture)
        self.assertNotIn('--max-duration', copy)
        self.assertTrue(has(copy, '--transfers', '1', '--cutoff-mode', 'cautious'))
        self.assertLess(fixture.stopped_at - (started['copy'] + 0.5), 5)
        self.assertIn('copy_batches: run window closed; the runner stopped rclone at the '
                      'deadline', fixture.log())
        self.assertEqual(fixture.status()['phase'], 'waiting_for_window')

    def test_cap_flags_only_on_copies_with_quarantine(self):
        fixture = self.fixture(files=1)
        (fixture.source / 'c.log').write_bytes(b'three')
        (fixture.dest / 'c.log').write_bytes(b'old')
        fixture.excludes.write_text('c.log\n')
        code = fixture.run('--daily-cap', '1GiB', '--zone', self.zone,
                           '--quarantine-days', '30', clock=time.time)
        self.assertEqual(code, 0, fixture.log())
        seen = set()
        for command in fixture.commands:
            if command[:4] == COMMON_PREFIX and 'copy' in command:
                self.assertIn('--max-transfer', command)
                seen.add('copy')
            else:
                for flag in ('--max-transfer', '--max-duration', '--cutoff-mode'):
                    self.assertNotIn(flag, command)
                seen.update(verb for verb in ('move', 'check', 'purge', 'lsjson')
                            if verb in command)
        self.assertEqual(seen, {'copy', 'move', 'check', 'purge', 'lsjson'})
        # Quarantine's held copies are journaled, but not as transfer bytes.
        events = [json.loads(line) for line in
                  (fixture.state / 'events.jsonl').read_text().splitlines()]
        self.assertTrue(any(event['action'] == 'quarantine' for event in events))
        self.assertEqual(backup.CapLedger(fixture.state, self.zone).used(time.time()),
                         sum(event['bytes'] for event in events
                             if event['action'] == 'copy' and
                             event['phase'] in backup.TRANSFER_PHASES))

    # Arguments -----------------------------------------------------------

    def test_cap_arguments(self):
        fixture = self.fixture(files=1)
        for extra, message in ((['--daily-cap', 'lots'], 'Invalid size'),
                               (['--daily-cap', '0'], 'at least 1 byte')):
            stderr = io.StringIO()
            with self.subTest(extra=extra), patch.object(sys, 'stderr', stderr), \
                 self.assertRaises(SystemExit):
                fixture.run(*extra, '--zone', 'UTC', clock=time.time)
            self.assertIn(message, stderr.getvalue())
        code = fixture.run('--daily-cap', '1GiB', '--zone', 'UTC', clock=time.time)
        self.assertEqual(code, 0, fixture.log())
        self.assertEqual(fixture.options()['daily_cap'], 2 ** 30)
        code = fixture.run('--daily-cap', 'off', clock=time.time)
        self.assertEqual(code, 0)
        self.assertNotIn('daily_cap', fixture.options())
        self.assertNotIn('zone', fixture.options())
        self.assertTrue(all('--max-transfer' not in command for command in fixture.commands))

    def test_ssh_destination_refuses_the_cap(self):
        source = self.root / 'source'
        source.mkdir()
        stderr = io.StringIO()
        argv = ['backup.py', str(source), 'ssh://host/backup', '--state-dir',
                str(self.root / 'state'), '--daily-cap', '1GiB', '--zone', 'UTC']
        with patch.object(sys, 'argv', argv), patch.object(sys, 'stderr', stderr), \
             self.assertRaises(SystemExit):
            backup.main()
        self.assertIn("--daily-cap needs rclone's --max-transfer; an ssh:// destination "
                      'cannot enforce it', stderr.getvalue())



class PlanCapTests(unittest.TestCase):
    def run_plan(self, *args):
        return subprocess.run([sys.executable, str(BIN / 'plan.py'), *args],
                              capture_output=True, text=True, check=True).stderr

    def test_plan_prints_the_cap_used_today_and_an_oversize_warning(self):
        zone = quiet_zone()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            (source / 'vm.qcow2').write_bytes(b'x' * 3 * MIB)
            off = self.run_plan(str(source), 'r2:bucket/photos')
            self.assertIn('DAILY_CAP\toff\n', off)
            new = self.run_plan(str(source), 'r2:bucket/photos', '--daily-cap', '2MiB',
                                '--zone', zone)
            self.assertRegex(new, rf'DAILY_CAP\t2.0 MiB per local day \({zone}\) · used today '
                                  r'0.0 MiB · 2.0 MiB left · resets \d{4}-\d\d-\d\d 00:00 '
                                  r'[+-]\d\d \(\S+Z\) · transfers 1 \(daily cap; saved 16\)\n')
            self.assertIn('  ⚠ vm.qcow2 (3.0 MiB) is larger than the daily cap and will not '
                          'transfer', new)
            self.assertIn('completed files only', new)
            # An existing job counts today's confirmed copies from its journal.
            state, excludes = root / 'state', root / 'exclude.txt'
            state.mkdir()
            excludes.write_text('')
            backup.bind_job(state, source, 'r2:bucket/photos', excludes, False)
            (state / 'options.json').write_text(json.dumps(
                {'daily_cap': 50 * 2 ** 30, 'zone': zone, 'transfers': 8}))
            (state / 'events.jsonl').write_text(json.dumps(
                {'time': iso(time.time() - 5), 'action': 'copy', 'phase': 'copy_batches',
                 'bytes': int(1.5 * 2 ** 30), 'outcome': 'confirmed'}) + '\n')
            saved = self.run_plan('--state-dir', str(state))
            self.assertIn(f'DAILY_CAP\t50.0 GiB per local day ({zone}) · used today 1.5 GiB · '
                          '48.5 GiB left · resets ', saved)
            self.assertIn('transfers 1 (daily cap; saved 8)', saved)
            self.assertNotIn('larger than the daily cap', saved)


if __name__ == '__main__':
    unittest.main()
