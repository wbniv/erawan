"""Run-window grammar and zone-aware arithmetic (run-windows Verification step 2)."""

from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import windows  # noqa: E402


def at(zone, *parts):
    return datetime(*parts, tzinfo=ZoneInfo(zone)).timestamp()


def utc(*parts):
    return at('UTC', *parts)


class GrammarTests(unittest.TestCase):
    def test_forms_parse_to_a_canonical_text(self):
        for text, canonical in (
                ('22:00-07:00', '22:00-07:00'),
                ('mon-fri 22:00-07:00;  SAT-SUN 00:00-24:00',
                 'Mon-Fri 22:00-07:00; Sat-Sun 00:00-24:00'),
                ('Mon,Wed,Fri 01:00-05:30', 'Mon,Wed,Fri 01:00-05:30'),
                ('Fri-Mon 20:00-23:00', 'Mon,Fri-Sun 20:00-23:00'),
                ('Mon-Sun 00:00-24:00', '00:00-24:00')):
            with self.subTest(text=text):
                self.assertEqual(windows.parse(text, 'Asia/Bangkok').text, canonical)

    def test_errors_name_the_problem(self):
        for text, message in (
                ('', 'empty'),
                ('22:00', 'HH:MM-HH:MM'),
                ('22-07', 'HH:MM on the 24-hour clock'),
                ('10pm-7am', 'HH:MM on the 24-hour clock'),
                ('7:00-9:00', 'HH:MM on the 24-hour clock'),
                ('24:00-07:00', 'hours run 00 to 23'),
                ('22:00-24:30', 'hours run 00 to 23'),
                ('22:60-23:00', 'hours run 00 to 23'),
                ('09:00-09:00', 'is empty; for a whole day write 00:00-24:00'),
                ('Mon-Fry 22:00-07:00', "'Fry' is not a day"),
                ('Mon Tue 22:00-07:00', 'write days then one time range'),
                ('22:00-07:00;', 'empty part between semicolons')):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, message):
                windows.parse(text, 'Asia/Bangkok')

    def test_zone_must_be_an_iana_name(self):
        for zone in ('Mars/Olympus', '', '/etc/localtime', '../UTC'):
            with self.subTest(zone=zone), self.assertRaisesRegex(ValueError, 'IANA time zone'):
                windows.parse('22:00-07:00', zone)


class ArithmeticTests(unittest.TestCase):
    def test_midnight_crossing_belongs_to_the_day_it_starts(self):
        schedule = windows.parse('Fri 22:00-07:00', 'Asia/Bangkok')
        # 2026-10-16 is a Friday.
        self.assertFalse(schedule.is_open(at('Asia/Bangkok', 2026, 10, 16, 21, 59)))
        self.assertTrue(schedule.is_open(at('Asia/Bangkok', 2026, 10, 16, 22, 0)))
        self.assertTrue(schedule.is_open(at('Asia/Bangkok', 2026, 10, 17, 6, 59)))
        self.assertFalse(schedule.is_open(at('Asia/Bangkok', 2026, 10, 17, 7, 0)))
        # Saturday night is not a Friday window.
        self.assertFalse(schedule.is_open(at('Asia/Bangkok', 2026, 10, 17, 23, 0)))
        self.assertEqual(schedule.time_left(at('Asia/Bangkok', 2026, 10, 17, 1, 0)), 6 * 3600)

    def test_weekdays_and_next_open(self):
        schedule = windows.parse('Mon-Fri 22:00-07:00; Sat-Sun 00:00-24:00', 'Asia/Bangkok')
        friday_noon = at('Asia/Bangkok', 2026, 10, 16, 12, 0)
        self.assertFalse(schedule.is_open(friday_noon))
        self.assertEqual(schedule.next_open(friday_noon), at('Asia/Bangkok', 2026, 10, 16, 22, 0))
        # Friday night runs into the weekend as one window; Sunday night is
        # not a Mon-Fri window, so it closes at Monday 00:00.
        friday_night = at('Asia/Bangkok', 2026, 10, 16, 23, 0)
        self.assertEqual(schedule.closes_at(friday_night),
                         at('Asia/Bangkok', 2026, 10, 19, 0, 0))
        monday_noon = at('Asia/Bangkok', 2026, 10, 19, 12, 0)
        self.assertEqual(schedule.next_open(monday_noon), at('Asia/Bangkok', 2026, 10, 19, 22, 0))
        self.assertEqual(schedule.time_left(monday_noon), 0)
        self.assertEqual(schedule.next_open(friday_night), friday_night)

    def test_next_open_skips_to_the_named_day(self):
        schedule = windows.parse('Wed 01:00-02:00', 'UTC')
        thursday = utc(2026, 10, 15, 12, 0)
        self.assertEqual(schedule.next_open(thursday), utc(2026, 10, 21, 1, 0))

    def test_new_york_spring_forward_keeps_wall_clock_edges(self):
        # 2026-03-08 02:00 EST becomes 03:00 EDT.
        schedule = windows.parse('22:00-07:00', 'America/New_York')
        saturday = at('America/New_York', 2026, 3, 7, 12, 0)
        self.assertEqual(schedule.next_open(saturday), utc(2026, 3, 8, 3, 0))  # 22:00 EST
        midnight = utc(2026, 3, 8, 5, 0)  # 00:00 EST
        self.assertEqual(schedule.closes_at(midnight), utc(2026, 3, 8, 11, 0))  # 07:00 EDT
        self.assertEqual(schedule.time_left(midnight), 6 * 3600)  # one wall hour never happens
        self.assertEqual(schedule.next_open(utc(2026, 3, 8, 12, 0)), utc(2026, 3, 9, 2, 0))

    def test_new_york_fall_back_keeps_wall_clock_edges(self):
        # 2026-11-01 02:00 EDT becomes 01:00 EST.
        schedule = windows.parse('22:00-07:00', 'America/New_York')
        start = at('America/New_York', 2026, 10, 31, 22, 0)
        self.assertEqual(start, utc(2026, 11, 1, 2, 0))  # 22:00 EDT
        self.assertEqual(schedule.closes_at(start), utc(2026, 11, 1, 12, 0))  # 07:00 EST
        self.assertEqual(schedule.time_left(start), 10 * 3600)  # one wall hour happens twice

    def test_bangkok_is_unmoved_by_a_us_dst_change_or_the_host_zone(self):
        schedule = windows.parse('01:00-07:00', 'Asia/Bangkok')
        before = utc(2026, 3, 7, 12, 0)
        after = utc(2026, 3, 8, 12, 0)
        for host in ('America/New_York', 'UTC', 'Asia/Bangkok'):
            with self.subTest(host=host), patch.dict(os.environ, {'TZ': host}):
                self.assertEqual(schedule.next_open(before), utc(2026, 3, 7, 18, 0))
                self.assertEqual(schedule.next_open(after), utc(2026, 3, 8, 18, 0))
                self.assertEqual(windows.local_text(utc(2026, 3, 8, 18, 0), 'Asia/Bangkok'),
                                 '2026-03-09 01:00 +07')

    def test_texts_use_both_clocks(self):
        options = {'window': '01:00-07:00', 'zone': 'Asia/Bangkok', 'window_end': 'soft'}
        now = at('Asia/Bangkok', 2026, 10, 17, 16, 48)
        self.assertEqual(windows.state_text(options, now),
                         'closed now · next opens 2026-10-18 01:00 +07 '
                         '(2026-10-17T18:00:00Z) · in 8 h 12 min')
        self.assertEqual(windows.describe(options, now),
                         '01:00-07:00 · Asia/Bangkok (UTC+07:00) · end soft')
        self.assertEqual(windows.describe({}), 'off · transfers may run at any time')
        self.assertEqual(windows.state_text(options, at('Asia/Bangkok', 2026, 10, 18, 6, 30)),
                         'open now · closes 2026-10-18 07:00 +07 (2026-10-18T00:00:00Z) · '
                         'in 30 min')
        self.assertEqual(windows.offset_text('Asia/Kolkata', now, short=True), '+05:30')


class HostZoneTests(unittest.TestCase):
    def test_tz_variable_wins_and_must_be_a_zone(self):
        self.assertEqual(windows.host_zone({'TZ': ':Asia/Bangkok'}), 'Asia/Bangkok')
        with self.assertRaisesRegex(ValueError, 'pass --zone'):
            windows.host_zone({'TZ': 'Nowhere/Land'})

    def test_localtime_link_is_read_and_a_copy_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tree = root / 'usr/share/zoneinfo/Asia'
            tree.mkdir(parents=True)
            (tree / 'Bangkok').write_bytes(b'')
            link = root / 'localtime'
            link.symlink_to(tree / 'Bangkok')
            self.assertEqual(windows.host_zone({}, str(link)), 'Asia/Bangkok')
            copy = root / 'copied'
            copy.write_bytes(b'TZif')
            with self.assertRaisesRegex(ValueError, 'pass --zone, for example --zone Asia/Bangkok'):
                windows.host_zone({}, str(copy))
            with self.assertRaisesRegex(ValueError, 'pass --zone'):
                windows.host_zone({}, str(root / 'missing'))



class StatusTextTests(unittest.TestCase):
    """What ``backup status`` and the watcher print for a window (status-states.html)."""

    STATUS = {'window': '01:00-07:00', 'zone': 'Asia/Bangkok', 'window_end': 'soft'}

    def test_waiting_shows_next_open_in_both_clocks_and_the_last_stop(self):
        import progress
        now = at('Asia/Bangkok', 2026, 10, 17, 16, 48)
        status = {**self.STATUS, 'phase': 'waiting_for_window',
                  'next_open_epoch': at('Asia/Bangkok', 2026, 10, 18, 1, 0),
                  'waiting_phase': 'copy_batches',
                  'last_limit': {'phase': 'copy_batches', 'at': '2026-10-17T00:18:41Z',
                                 'at_epoch': utc(2026, 10, 17, 0, 18, 41),
                                 'how': 'rclone exit 10 (limit reached, not an error)'}}
        self.assertEqual(progress.window_lines(status, now), [
            'Run window: 01:00-07:00 · Asia/Bangkok (UTC+07:00) · end soft',
            '⏸ waiting_for_window · next opens 2026-10-18 01:00 +07 (2026-10-17T18:00:00Z) '
            '· in 8 h 12 min',
            '  then: Copying source files to destination',
            '  last stop: 07:18 +07 (2026-10-17T00:18:41Z) · copy_batches · rclone exit 10 '
            '(limit reached, not an error)',
            '  No rclone transfer or check starts until the window opens; pruning is not gated.'])
        self.assertEqual(progress.phase_label('waiting_for_window'), 'Waiting for the run window')

    def test_open_closing_and_off(self):
        import progress
        now = at('Asia/Bangkok', 2026, 10, 18, 6, 30)
        self.assertEqual(progress.window_lines({**self.STATUS, 'phase': 'copy_batches'}, now)[1],
                         '  open now · closes 2026-10-18 07:00 +07 (2026-10-18T00:00:00Z) · '
                         'in 30 min')
        closing = {**self.STATUS, 'phase': 'copy_batches',
                   'window_closing': '2026-10-18T00:00:00Z'}
        self.assertEqual(progress.window_lines(closing, now)[1],
                         'closing · window ended 07:00 +07 (2026-10-18T00:00:00Z) · '
                         'no new files start; running files finish (soft)')
        self.assertEqual(progress.window_lines({'phase': 'copy_batches'}, now), [])

    def test_status_screen_includes_the_window_lines(self):
        import progress
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'status.json').write_text(json.dumps(
                {**self.STATUS, 'phase': 'waiting_for_window', 'pid': None,
                 'next_open_epoch': time.time() + 3600, 'waiting_phase': 'final_copy'}))
            text = progress.display(state)
        self.assertIn('Phase: Waiting for the run window', text)
        self.assertIn('Run window: 01:00-07:00 · Asia/Bangkok (UTC+07:00) · end soft', text)
        self.assertIn('⏸ waiting_for_window · next opens', text)
        self.assertIn('■ Service stopped; a rerun waits for the same window.', text)



class PlanTextTests(unittest.TestCase):
    """``backup plan``'s WINDOW and OVERSHOOT lines; no rate means no number."""

    def test_bwlimit_rate_reads_only_a_fixed_upload_rate(self):
        import plan
        for text, rate in (('8M', 8 * 2 ** 20), ('512', 512 * 1024), ('10M:1M', 10 * 2 ** 20),
                           ('1.5MiB', 1.5 * 2 ** 20), ('100B', 100), ('off', None), (None, None),
                           ('09:00,8M 18:00,off', None)):
            with self.subTest(text=text):
                self.assertEqual(plan.bwlimit_rate(text), rate)

    def test_overshoot_is_largest_file_over_rate_or_unknown(self):
        import plan
        window = {'window': '01:00-07:00', 'zone': 'Asia/Bangkok'}
        largest = (12 * 2 ** 30, 'vm/win11.qcow2')
        self.assertEqual(plan.overshoot_text({**window, 'bwlimit': '8M'}, largest),
                         'about 26 min after the window closes (soft): largest remaining file '
                         'vm/win11.qcow2 (12.0 GiB) ÷ --bwlimit 8.0 MiB/s')
        self.assertEqual(plan.overshoot_text(window, largest),
                         'unknown (soft): no fixed --bwlimit, so plan has no transfer rate; the '
                         'largest remaining file, vm/win11.qcow2 (12.0 GiB), may finish after '
                         'the window closes')
        self.assertIn('unknown (soft): a --bwlimit timetable has no single rate',
                      plan.overshoot_text({**window, 'bwlimit': '09:00,8M 18:00,off'}, largest))
        self.assertTrue(plan.overshoot_text({**window, 'window_end': 'hard'}, largest)
                        .startswith('none (hard): running files stop at the window end'))
        self.assertEqual(plan.overshoot_text(window, None), 'none: no selected files remain')

    def test_plan_prints_window_and_overshoot(self):
        import subprocess
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source'
            source.mkdir()
            (source / 'big.bin').write_bytes(b'x' * 3 * 2 ** 20)
            base = [sys.executable, str(Path(__file__).resolve().parents[1] / 'bin/plan.py'),
                    str(source), 'r2:bucket/photos']
            off = subprocess.run(base, capture_output=True, text=True, check=True).stderr
            self.assertIn('WINDOW\toff · transfers may run at any time\n', off)
            self.assertNotIn('OVERSHOOT', off)
            on = subprocess.run(base + ['--window', '22:00-07:00', '--zone', 'UTC',
                                        '--bwlimit', '1M'],
                                capture_output=True, text=True, check=True).stderr
            self.assertRegex(on, r'WINDOW\t22:00-07:00 · UTC \(UTC\+00:00\) · end soft · '
                                 r'(open now · closes|closed now · next opens) ')
            self.assertIn('OVERSHOOT\tabout 3 s after the window closes (soft): largest '
                          'remaining file big.bin (3.0 MiB) ÷ --bwlimit 1.0 MiB/s', on)
            # An existing job reads its saved window, zone and bwlimit.
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
            import backup
            state, excludes = Path(directory) / 'state', Path(directory) / 'exclude.txt'
            state.mkdir()
            excludes.write_text('')
            backup.bind_job(state, source, 'r2:bucket/photos', excludes, False)
            (state / 'options.json').write_text(json.dumps(
                {'window': '01:00-07:00', 'zone': 'Asia/Bangkok', 'window_end': 'hard',
                 'bwlimit': '1M'}))
            saved = subprocess.run(base[:2] + ['--state-dir', str(state)], capture_output=True,
                                   text=True, check=True).stderr
            self.assertIn('WINDOW\t01:00-07:00 · Asia/Bangkok (UTC+07:00) · end hard · ', saved)
            self.assertIn('OVERSHOOT\tnone (hard)', saved)
            bad = subprocess.run(base + ['--window', '22-07'], capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2)
            self.assertIn('HH:MM on the 24-hour clock', bad.stderr)



class HelpTests(unittest.TestCase):
    def test_backup_help_names_the_window(self):
        import subprocess
        erawan = Path(__file__).resolve().parents[1] / 'bin/erawan'
        result = subprocess.run(f'set -euo pipefail; "{erawan}" backup --help | grep -E window',
                                shell=True, executable='/bin/bash', capture_output=True,
                                text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--window "22:00-07:00"', result.stdout)
        both = subprocess.run(f'set -euo pipefail; "{erawan}" backup --help | '
                              "grep -E 'window|daily-cap'", shell=True, executable='/bin/bash',
                              capture_output=True, text=True, check=True).stdout
        self.assertIn('--daily-cap 50GiB', both)
        three = subprocess.run(f'set -euo pipefail; "{erawan}" backup --help | '
                               "grep -E 'window|daily-cap|chunk-size'", shell=True,
                               executable='/bin/bash', capture_output=True, text=True,
                               check=True).stdout
        self.assertIn('--chunk-size 16MiB', three)
        run_help = ' '.join(subprocess.run([str(erawan), 'backup', 'run', '--help'],
                                           capture_output=True, text=True).stdout.split())
        for text in ('--window', '--window-end {soft,hard}', '--zone IANA', '--daily-cap SIZE',
                     '--chunk-size SIZE', '--upload-concurrency N', '--accept-memory',
                     'one file at a time (--transfers 1)',
                     'finished files are never sent again'):
            self.assertIn(text, run_help)


if __name__ == '__main__':
    unittest.main()
