"""Quarantine slice 1: replaced-version protection, probe, purge, and wording."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
FIXTURES = Path(__file__).resolve().parent / 'fixtures'
sys.path.insert(0, str(BIN))
import backup  # noqa: E402
import progress  # noqa: E402
import quarantine  # noqa: E402


COMMON = ['rclone', '--links', '--metadata', '--use-json-log', '--stats', '10s',
          '--stats-file-name-length', '0', '--log-level', 'INFO',
          '--transfers', '16', '--checkers', '32']

# The runner's rclone command lines with --quarantine-days unset, recorded from
# the pre-quarantine runner (HEAD e43b07de) on the same fixtures. Off must stay
# byte-for-byte these lines: delete present, no move, no --backup-dir, no
# --s3-no-check-bucket.
OFF_LOCAL_SOURCE = [
    COMMON + ['lsjson', '--recursive', '--files-from0', '<ROOT>/state/prune-now.nul',
              'fixture:<ROOT>/dest'],
    COMMON + ['delete', '--max-delete', '10', '--files-from0', '<ROOT>/state/prune-now.nul',
              'fixture:<ROOT>/dest'],
    COMMON + ['copy', '--no-traverse', '--ignore-times', '--files-from0',
              '<ROOT>/state/batch.nul', '<ROOT>/source', 'fixture:<ROOT>/dest'],
    COMMON + ['copy', '--files-from0', '<ROOT>/state/include-stable.nul', '<ROOT>/source',
              'fixture:<ROOT>/dest'],
    COMMON + ['lsjson', '--recursive', '--files-from0', '<ROOT>/state/exclude.nul',
              'fixture:<ROOT>/dest'],
    COMMON + ['delete', '--max-delete', '10', '--files-from0', '<ROOT>/state/exclude.nul',
              'fixture:<ROOT>/dest'],
    COMMON + ['check', '--one-way', '--no-traverse', '--download', '--files-from0',
              '<ROOT>/state/include.nul', '<ROOT>/source', 'fixture:<ROOT>/dest'],
]
# A second local run after a content change (a.txt) and a chmod (b.txt): the
# refresh set stays one --ignore-times pass.
OFF_LOCAL_SECOND_RUN = [
    COMMON + ['copy', '--ignore-times', '--files-from0', '<ROOT>/state/include-refresh.nul',
              '<ROOT>/source', 'fixture:<ROOT>/dest'],
    OFF_LOCAL_SOURCE[4], OFF_LOCAL_SOURCE[5], OFF_LOCAL_SOURCE[6],
]
# With an excluded special name and a ceiling, each prune phase deletes the
# whole manifest in one direct invocation to keep rclone's cap in one count.
OFF_LOCAL_SPECIAL = [
    OFF_LOCAL_SOURCE[0],
    COMMON + ['lsjson', '--recursive', '--no-traverse', '--files-from0',
              '<ROOT>/state/prune-now.nul.special.nul', 'fixture:<ROOT>/dest'],
    COMMON + ['delete', '--no-traverse', '--max-delete', '10', '--files-from0',
              '<ROOT>/state/prune-now.nul', 'fixture:<ROOT>/dest'],
    OFF_LOCAL_SOURCE[2], OFF_LOCAL_SOURCE[3], OFF_LOCAL_SOURCE[4],
    COMMON + ['lsjson', '--recursive', '--no-traverse', '--files-from0',
              '<ROOT>/state/exclude.nul.special.nul', 'fixture:<ROOT>/dest'],
    COMMON + ['delete', '--no-traverse', '--max-delete', '10', '--files-from0',
              '<ROOT>/state/exclude.nul', 'fixture:<ROOT>/dest'],
    OFF_LOCAL_SOURCE[6],
]
OFF_REMOTE_SOURCE = [
    OFF_LOCAL_SOURCE[0], OFF_LOCAL_SOURCE[1],
    COMMON + ['copy', '--no-traverse', '--files-from0', '<ROOT>/state/batch.nul',
              'fixture:<ROOT>/source', 'fixture:<ROOT>/dest'],
    COMMON + ['copy', '--files-from0', '<ROOT>/state/include.nul', 'fixture:<ROOT>/source',
              'fixture:<ROOT>/dest'],
    OFF_LOCAL_SOURCE[4], OFF_LOCAL_SOURCE[5],
    COMMON + ['check', '--one-way', '--no-traverse', '--download', '--files-from0',
              '<ROOT>/state/include.nul', 'fixture:<ROOT>/source', 'fixture:<ROOT>/dest'],
]


def recorded_lines():
    """The object-store lines from the 2026-10-17 spike, grouped by section."""
    sections, current = {}, None
    for line in (FIXTURES / 'quarantine-object-store.log').read_text().splitlines():
        if line.startswith('# ['):
            current = line[3:line.index(']')]
            sections[current] = []
        elif current and (record := quarantine.parse_text_line(line)):
            sections[current].append(record)
    return sections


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

    def close(self):
        self.env.stop()

    def run(self, *extra, remote_source=False, rewrite=None, accept=True):
        """Run the real runner once; return its normalized Popen command lines.

        ``rewrite`` may replace a command before it starts (a fake rclone).
        """
        real, seen = subprocess.Popen, []

        def record(command, *args, **kwargs):
            seen.append([str(part).replace(str(self.root), '<ROOT>') for part in command])
            if rewrite is not None:
                command = rewrite(command)
            return real(command, *args, **kwargs)

        argv = ['backup.py', '--source',
                f'fixture:{self.source}' if remote_source else str(self.source),
                '--dest', f'fixture:{self.dest}', '--state-dir', str(self.state),
                '--exclude-file', str(self.excludes),
                *(['--accept-fidelity-loss'] if accept else []), *extra]
        with patch.object(backup, 'QUIET_POLLS', 0), \
             patch.object(backup, 'POLL_SECONDS', 0), \
             patch.object(backup.time, 'sleep', lambda seconds: None), \
             patch.object(sys, 'argv', argv), \
             patch.object(backup.subprocess, 'Popen', record):
            code = backup.main()
        return code, [command for command in seen if command[:4] == COMMON[:4]]

    def events(self):
        path = self.state / 'events.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class QuarantineTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def fixture(self):
        fixture = Fixture(self.root)
        self.addCleanup(fixture.close)
        return fixture

    # Off path ------------------------------------------------------------

    def test_off_path_command_lines_are_byte_for_byte_unchanged(self):
        for remote_source, special, expected in ((False, False, OFF_LOCAL_SOURCE),
                                                 (True, False, OFF_REMOTE_SOURCE),
                                                 (False, True, OFF_LOCAL_SPECIAL)):
            with self.subTest(remote_source=remote_source, special=special), \
                 tempfile.TemporaryDirectory() as d:
                fixture = Fixture(Path(d))
                try:
                    for name, data in (('a.txt', b'one'), ('b.txt', b'two'),
                                       ('c.log', b'three')):
                        (fixture.source / name).write_bytes(data)
                    (fixture.dest / 'c.log').write_bytes(b'old')
                    fixture.excludes.write_text('c.log\n')
                    if special:
                        (fixture.source / 't\tx.log').write_bytes(b'tab')
                        (fixture.dest / 't\tx.log').write_bytes(b'old')
                        fixture.excludes.write_text('c.log\nt\tx.log\n')
                    code, commands = fixture.run('--max-prune-files', '10',
                                                 remote_source=remote_source)
                    second = None
                    if not remote_source and not special:
                        (fixture.source / 'a.txt').write_bytes(b'one changed')
                        (fixture.source / 'b.txt').chmod(0o600)
                        second = fixture.run()
                finally:
                    fixture.close()
                self.assertEqual(code, 0)
                self.assertEqual(commands, expected)
                if second is not None:
                    self.assertEqual(second, (0, OFF_LOCAL_SECOND_RUN))
                    commands = commands + second[1]
                flat = [part for command in commands for part in command]
                self.assertIn('delete', flat)
                for absent in ('move', '--backup-dir', '--s3-no-check-bucket'):
                    self.assertNotIn(absent, flat)
                self.assertFalse(any('.erawan-quarantine' in part for part in flat))

    # Replaced versions ---------------------------------------------------

    def test_changed_file_is_held_under_replaced_with_the_old_bytes(self):
        fixture = self.fixture()
        (fixture.source / 'notes.txt').write_bytes(b'first version')
        (fixture.source / 'same.txt').write_bytes(b'unchanged')
        (fixture.source / 'drop.log').write_bytes(b'excluded')
        code, _ = fixture.run('--quarantine-days', '30', remote_source=True)
        self.assertEqual(code, 0)
        (fixture.source / 'notes.txt').write_bytes(b'second, longer version')
        code, commands = fixture.run(remote_source=True)  # saved option persists
        self.assertEqual(code, 0)
        self.assertEqual(json.loads((fixture.state / 'options.json').read_text())
                         ['quarantine_days'], 30)
        held_root = self.root / '.erawan-quarantine-state'
        held = [path for path in held_root.rglob('*') if path.is_file()]
        self.assertEqual([path.relative_to(held_root).parts[1:] for path in held],
                         [('replaced', 'notes.txt')])
        self.assertRegex(held[0].relative_to(held_root).parts[0],
                         quarantine.RUN_PATTERN.pattern)
        self.assertEqual(held[0].read_bytes(), b'first version')
        self.assertEqual((fixture.dest / 'notes.txt').read_bytes(),
                         b'second, longer version')
        self.assertEqual((fixture.dest / 'drop.log').read_bytes(), b'excluded')
        for command in commands:
            self.assertNotIn('delete', command)
            if 'copy' in command:
                self.assertIn('--backup-dir', command)
                folder = command[command.index('--backup-dir') + 1]
                self.assertRegex(folder, r'^fixture:<ROOT>/\.erawan-quarantine-state/'
                                         r'[0-9]{8}T[0-9]{6}Z-[0-9]{4}/replaced$')
        folders = [command[command.index('--backup-dir') + 1] for command in commands
                   if '--backup-dir' in command]
        self.assertEqual(len(folders), len(set(folders)), 'one run folder per invocation')
        events = fixture.events()
        held_events = [event for event in events if event['action'] == 'quarantine']
        self.assertEqual([(event['reason'], event['bytes']) for event in held_events],
                         [('replaced', len(b'first version'))])
        self.assertTrue(held_events[0]['destination_path'].endswith('/replaced/notes.txt'))
        copied = [event for event in events if event['action'] == 'copy'
                  and event['destination_path'].endswith('notes.txt')]
        self.assertEqual(copied[-1]['bytes'], len(b'second, longer version'))
        deleted = [event['destination_path'].rsplit('/', 1)[-1] for event in events
                   if event['action'] == 'destination_delete']
        self.assertEqual(deleted, [])
        held = quarantine.summary(fixture.state)
        self.assertEqual((held['objects'], held['bytes']), (1, len(b'first version')))
        line = progress.display(fixture.state)
        self.assertIn('Quarantine: 30 days · replaced versions held: 1 objects · 13 B · '
                      'excluded copies held: 0 objects · 0 B · oldest run ', line)

    def test_quarantined_refresh_holds_first_and_ignore_times_only_the_rest(self):
        fixture = self.fixture()
        for name in ('a.txt', 'b.txt', 'c.txt'):
            (fixture.source / name).write_bytes(name.encode())
        holder = quarantine.Quarantine(fixture.state, f'fixture:{fixture.dest}', 'job', 30)
        fixture.state.mkdir()
        selected = [(name, name) for name in ('a.txt', 'b.txt', 'c.txt')]
        calls = []

        def names_of(command):
            listed = Path(command[command.index('--files-from0') + 1]).read_bytes()
            return [item.decode() for item in listed.split(b'\0') if item]

        def pass_a_copies_b(command, *args, **kwargs):
            names = names_of(command)
            calls.append((names, '--backup-dir' in command, '--ignore-times' in command))
            if '--backup-dir' in command and 'b.txt' in names:
                holder.copied.add('b.txt')  # as journal_rclone_events records it
            return 'done'

        for function, patched, call in (
                (backup.run_attribute_batch, 'run_batch', lambda s, c, *a: pass_a_copies_b(c)),
                (backup.run_attribute_final, 'run_phase', lambda s, p, c, *a: pass_a_copies_b(c))):
            with self.subTest(function=function.__name__):
                calls.clear()
                (fixture.state / 'attribute-state.sqlite3').unlink(missing_ok=True)
                backup.attribute_state.record(
                    fixture.state, 'file',
                    backup.attribute_state.file_signatures(fixture.source, selected[:1]))
                with patch.object(backup, patched, side_effect=call):
                    function(fixture.state, ['rclone'], fixture.source,
                             f'fixture:{fixture.dest}', selected, fixture.excludes, b'',
                             quarantine=holder)
                self.assertEqual(calls, [
                    (['a.txt'], True, False),           # stable: ordinary held copy
                    (['b.txt', 'c.txt'], True, False),  # refresh pass (a): held copy
                    (['c.txt'], False, True)])          # pass (b): not what (a) copied
        # Quarantine off: the refresh set stays one --ignore-times pass.
        calls.clear()
        (fixture.state / 'attribute-state.sqlite3').unlink()
        with patch.object(backup, 'run_batch', side_effect=lambda s, c, *a: pass_a_copies_b(c)):
            backup.run_attribute_batch(fixture.state, ['rclone'], fixture.source,
                                       f'fixture:{fixture.dest}', selected,
                                       fixture.excludes, b'')
        self.assertEqual(calls, [(['a.txt', 'b.txt', 'c.txt'], False, True)])

    def test_local_source_content_change_is_held_and_metadata_change_is_sent_once(self):
        fixture = self.fixture()
        for name, data in (('notes.txt', b'first version'), ('mode.txt', b'same bytes'),
                           ('touched.txt', b'same bytes too')):
            (fixture.source / name).write_bytes(data)
        code, _ = fixture.run('--quarantine-days', '30')
        self.assertEqual(code, 0)
        events_before = len(fixture.events())
        (fixture.source / 'notes.txt').write_bytes(b'second, longer version')
        (fixture.source / 'mode.txt').chmod(0o600)
        os.utime(fixture.source / 'touched.txt', (1_700_000_000, 1_700_000_000))
        code, commands = fixture.run()
        self.assertEqual(code, 0)
        held_root = self.root / '.erawan-quarantine-state'
        held = {path.relative_to(held_root).parts[1:]: path.read_bytes()
                for path in held_root.rglob('*') if path.is_file()}
        self.assertEqual(held, {('replaced', 'notes.txt'): b'first version'})
        self.assertEqual((fixture.dest / 'notes.txt').read_bytes(), b'second, longer version')
        self.assertEqual((fixture.dest / 'mode.txt').stat().st_mode & 0o777, 0o600)
        events = fixture.events()[events_before:]
        copies = [event['destination_path'].rsplit('/', 1)[-1] for event in events
                  if event['action'] == 'copy']
        self.assertEqual(sorted(copies), ['mode.txt', 'notes.txt', 'touched.txt'])
        self.assertEqual([event['source_path'].rsplit('/', 1)[-1] for event in events
                          if event['action'] == 'quarantine'], ['notes.txt'])
        refresh = [command for command in commands if 'copy' in command and
                   any('refresh' in part for part in command)]
        held_pass, ignore_pass = refresh
        self.assertIn('--backup-dir', held_pass)
        self.assertNotIn('--ignore-times', held_pass)
        self.assertIn('--ignore-times', ignore_pass)
        self.assertNotIn('--backup-dir', ignore_pass)
        names = (self.root / 'state' / 'include-refresh.nul').read_bytes().split(b'\0')
        self.assertEqual(sorted(item for item in names if item),
                         [b'mode.txt', b'touched.txt'])  # notes.txt went in pass (a)

    def test_history_and_deletions_hide_only_the_lines_of_a_quarantine_move(self):
        fixture = self.fixture()
        fixture.state.mkdir()
        (fixture.state / 'status.json').write_text(json.dumps({
            'source': str(fixture.source), 'destination': 'r2:bucket/live'}))

        def append(*lines):
            with (fixture.state / 'rclone.log').open('a') as output:
                offset = output.tell()
                for when, name, msg in lines:
                    output.write(json.dumps({'time': f'2026-10-17T{when}+07:00',
                                             'level': 'info', 'msg': msg,
                                             'object': name}) + '\n')
            return offset

        holder = quarantine.Quarantine(fixture.state, 'r2:bucket/live', 'job', 30, kind='s3')
        offset = append(('18:02:00', 'd.txt', 'Copied (server-side copy)'),
                        ('18:02:00', 'd.txt', 'Deleted'),
                        ('18:02:00', 'd.txt', 'Copied (new)'))
        backup.journal_rclone_events(fixture.state, 'copy_batches', offset,
                                     (holder, holder.next_run()))
        offset = append(('18:05:00', 'gone.log', 'Copied (server-side copy)'),
                        ('18:05:01', 'gone.log', 'Deleted'))
        backup.journal_rclone_events(fixture.state, 'prune_excluded', offset,
                                     (holder, holder.next_run(), 'excluded', {}))
        # Later and outside quarantine, the same path is really deleted.
        offset = append(('19:00:00', 'd.txt', 'Deleted'))
        backup.journal_rclone_events(fixture.state, 'prune_excluded', offset)
        _, uploads, deletions = progress.recent_files(
            fixture.state / 'rclone.log', 5, quarantine.absorbed_lines(fixture.state))
        self.assertEqual(deletions, [('19:00', 'd.txt')])
        self.assertEqual(uploads, [('18:02', 'd.txt')])  # the real upload only
        events = [(event['action'], event['destination_path'].rsplit('/', 1)[-1])
                  for event in fixture.events()]
        self.assertEqual(events, [('copy', 'd.txt'), ('quarantine', 'd.txt'),
                                  ('quarantine', 'gone.log'),
                                  ('destination_delete', 'd.txt')])

    # Excluded copies -----------------------------------------------------

    def held_files(self, reason):
        root = self.root / '.erawan-quarantine-state'
        return {path.relative_to(root).parts[2:]: path.read_bytes()
                for path in root.rglob('*') if path.is_file() and
                path.relative_to(root).parts[1] == reason} if root.exists() else {}

    def test_excluded_copy_is_moved_not_deleted_and_unrelated_objects_stay(self):
        fixture = self.fixture()
        special = 'tab\tname.log'
        for name, data in (('keep.txt', b'kept'), ('drop.log', b'excluded bytes'),
                           (special, b'special'), ('cache/old.bin', b'cache')):
            (fixture.source / name).parent.mkdir(exist_ok=True)
            (fixture.source / name).write_bytes(data)
        code, _ = fixture.run('--quarantine-days', '30')
        self.assertEqual(code, 0)
        (fixture.dest / 'unrelated.bin').write_bytes(b'not in the catalog')
        fixture.excludes.write_text('drop.log\n' + special + '\ncache/\n')
        events_before = len(fixture.events())
        code, commands = fixture.run('--max-prune-files', '10')
        self.assertEqual(code, 0)
        self.assertEqual(self.held_files('excluded'), {
            ('drop.log',): b'excluded bytes', (special,): b'special',
            ('cache', 'old.bin'): b'cache'})
        for name in ('drop.log', special, 'cache/old.bin'):
            self.assertFalse((fixture.dest / name).exists(), name)
        self.assertEqual((fixture.dest / 'unrelated.bin').read_bytes(), b'not in the catalog')
        self.assertEqual((fixture.dest / 'keep.txt').read_bytes(), b'kept')
        moves = [command for command in commands if 'move' in command]
        self.assertTrue(moves)
        self.assertFalse([command for command in commands if 'delete' in command])
        for command in moves:
            self.assertFalse([part for part in command if part.startswith('--max-delete')])
            self.assertRegex(command[-1], r'^fixture:<ROOT>/\.erawan-quarantine-state/'
                                          r'[0-9]{8}T[0-9]{6}Z-[0-9]{4}/excluded$')
            self.assertEqual(command[-2], 'fixture:<ROOT>/dest')
        special_moves = [command for command in moves if '--no-traverse' in command]
        self.assertTrue(special_moves, 'special names get a direct invocation')
        self.assertIn('prune-now.nul.special.nul', special_moves[0][-3])
        self.assertNotEqual(special_moves[0][-1], moves[0][-1], 'one run per invocation')
        events = fixture.events()[events_before:]
        held = {event['source_path'].rsplit('/dest/', 1)[-1]: (event['reason'], event['bytes'])
                for event in events if event['action'] == 'quarantine'}
        self.assertEqual(held, {'drop.log': ('excluded', 14), special: ('excluded', 7),
                                'cache/old.bin': ('excluded', 5)})
        self.assertFalse([event for event in events
                          if event['action'] in ('destination_delete', 'copy')
                          and 'drop.log' in event['destination_path']])
        summary = quarantine.summary(fixture.state)
        self.assertEqual(summary['excluded'], (3, 26))
        line = progress.display(fixture.state)
        self.assertIn('Quarantine: 30 days · replaced versions held: 0 objects · 0 B · '
                      'excluded copies held: 3 objects · 26 B · oldest run ', line)

    def test_ceilings_pause_before_any_move(self):
        fixture = self.fixture()
        for name in ('one.log', 'two.log', 'keep.txt'):
            (fixture.source / name).write_bytes(name.encode())
        self.assertEqual(fixture.run('--quarantine-days', '30')[0], 0)
        fixture.excludes.write_text('one.log\ntwo.log\n')
        code, commands = fixture.run('--max-prune-files', '1')
        self.assertEqual(code, 3)
        self.assertEqual(json.loads((fixture.state / 'status.json').read_text())['phase'],
                         'prune_paused')
        self.assertFalse([command for command in commands if 'move' in command])
        self.assertEqual(self.held_files('excluded'), {})
        self.assertTrue((fixture.dest / 'one.log').exists())
        self.assertTrue((fixture.dest / 'two.log').exists())
        import sqlite3
        connection = sqlite3.connect(fixture.state / 'prune-budget.sqlite3')
        try:
            self.assertEqual(connection.execute(
                'SELECT COUNT(*) FROM reservations').fetchone()[0], 0)
        finally:
            connection.close()

    def test_interrupted_prune_move_converges_on_rerun_with_one_entry(self):
        fixture = self.fixture()
        (fixture.source / 'drop.log').write_bytes(b'excluded bytes')
        (fixture.source / 'keep.txt').write_bytes(b'kept')
        self.assertEqual(fixture.run('--quarantine-days', '30')[0], 0)
        fixture.excludes.write_text('drop.log\n')
        interrupted = []

        def copy_half_then_die(command):
            if 'move' in command and not interrupted and any(
                    str(part).endswith('prune-now.nul') for part in command):
                interrupted.append(True)
                copied = ['copy' if part == 'move' else part for part in command]
                return ['bash', '-c', 'set -euo pipefail; "$@"; exit 1', 'fake-rclone',
                        *copied]
            return command

        code, commands = fixture.run('--max-prune-files', '10', rewrite=copy_half_then_die)
        self.assertEqual(code, 0)
        self.assertEqual(interrupted, [True])
        runs = [command[-1] for command in commands
                if 'move' in command and any(part.endswith('prune-now.nul')
                                             for part in command)]
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[0], runs[1], 'the retry reuses the run folder')
        self.assertFalse((fixture.dest / 'drop.log').exists())
        self.assertEqual(self.held_files('excluded'), {('drop.log',): b'excluded bytes'})
        events = [event for event in fixture.events()
                  if event['action'] == 'quarantine']
        self.assertEqual([(event['reason'], event['bytes']) for event in events],
                         [('excluded', 14)])
        self.assertEqual(quarantine.summary(fixture.state)['excluded'], (1, 14))
        import sqlite3
        connection = sqlite3.connect(fixture.state / 'prune-budget.sqlite3')
        try:
            self.assertEqual(connection.execute(
                'SELECT COUNT(*), SUM(size) FROM reservations').fetchone(), (1, 14))
        finally:
            connection.close()

    def test_prune_move_never_receives_max_delete_and_s3_gets_no_check_bucket(self):
        holder = quarantine.Quarantine(self.root, 'r2:bucket/live', 'job', 30, kind='s3')
        run = holder.prune_run('prune_excluded:manifest', 'v1')
        self.assertEqual(holder.prune_run('prune_excluded:manifest', 'v1'), run)
        self.assertNotEqual(holder.prune_run('prune_excluded:manifest', 'v2'), run)
        command = holder.move_command(
            ['rclone', '--links', '--max-delete', '5', '--max-delete-size=9', '--metadata'],
            self.root / 'list.nul', run, direct=True)
        self.assertEqual(command, [
            'rclone', '--links', '--metadata', 'move', '--no-traverse', '--s3-no-check-bucket',
            '--files-from0', str(self.root / 'list.nul'), 'r2:bucket/live',
            f'r2:bucket/.erawan-quarantine/job/{run}/excluded'])
        local = quarantine.Quarantine(self.root, '/mnt/card/live', 'job', 30, kind='local')
        self.assertNotIn('--s3-no-check-bucket',
                         local.move_command(['rclone'], 'x', local.next_run()))

    def test_recorded_move_lines_journal_one_excluded_event_with_inventory_sizes(self):
        fixture = self.fixture()
        fixture.state.mkdir()
        (fixture.state / 'status.json').write_text(json.dumps({
            'source': str(fixture.source), 'destination': 'r2:bucket/live'}))
        records = recorded_lines()['s3 move --files-from0']
        (fixture.state / 'rclone.log').write_text(''.join(
            json.dumps({**record, 'time': '2026-10-17T18:03:01+07:00'}) + '\n'
            for record in records))
        holder = quarantine.Quarantine(fixture.state, 'r2:bucket/live', 'job', 30, kind='s3')
        run = holder.prune_run('prune_excluded:manifest', 'v1')
        sizes = {'a.txt': 600, 'sub/b.txt': 900, 'c.bin': 2048}  # spike sizes
        backup.journal_rclone_events(fixture.state, 'prune_excluded', 0,
                                     (holder, run, 'excluded', sizes))
        backup.journal_rclone_events(fixture.state, 'prune_excluded', 0,
                                     (holder, run, 'excluded', sizes))  # rerun: no dup
        events = fixture.events()
        self.assertEqual(sorted((event['action'], event['reason'], event['bytes'],
                                 event['destination_path']) for event in events), [
            ('quarantine', 'excluded', size,
             f'r2:bucket/.erawan-quarantine/job/{run}/excluded/{name}')
            for name, size in sorted(sizes.items(), key=lambda item: item[1])])
        self.assertEqual(quarantine.summary(fixture.state)['excluded'], (3, 3548))

    # Placement -----------------------------------------------------------

    def test_destination_at_a_root_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'r2:archive has no prefix to hold a sibling '
                                                'quarantine folder. Use a prefix such as '
                                                'r2:archive/photos, then rerun.'):
            quarantine.quarantine_root('r2:archive', 'photos')
        fixture = self.fixture()
        result = subprocess.run(
            [sys.executable, str(BIN / 'backup.py'), '--source', str(fixture.source),
             '--dest', 'r2:archive', '--job', 'photos', '--quarantine-days', '30'],
            capture_output=True, text=True, check=False,
            env={**os.environ, 'XDG_STATE_HOME': str(self.root / 'xdg')})
        self.assertEqual(result.returncode, 2)
        self.assertIn('✗ r2:archive has no prefix to hold a sibling quarantine folder',
                      result.stderr)
        self.assertFalse((self.root / 'xdg').exists())

    def test_quarantine_overlapping_the_destination_is_refused(self):
        self.assertEqual(quarantine.quarantine_root('r2:bucket/photos', 'photos'),
                         'r2:bucket/.erawan-quarantine/photos')
        self.assertEqual(quarantine.quarantine_root('/mnt/card/models', 'cards', 'local'),
                         '/mnt/card/.erawan-quarantine-cards')
        with self.assertRaisesRegex(ValueError, 'overlaps the destination'):
            quarantine.quarantine_root('r2:bucket/.erawan-quarantine', 'job')
        with self.assertRaisesRegex(ValueError, 'overlaps the destination'):
            quarantine.quarantine_root('r2:bucket/.erawan-quarantine/job/live', 'job')
        with self.assertRaisesRegex(ValueError, 'docker://'):
            quarantine.quarantine_root('docker://box/data', 'job')
        for days in ('0', '366', 'thirty'):
            result = subprocess.run(
                [sys.executable, str(BIN / 'backup.py'), '--source', str(self.root),
                 '--dest', 'r2:bucket/p', '--quarantine-days', days],
                capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 2)
            self.assertIn('1 to 365', result.stderr)

    # Journal classification ----------------------------------------------

    def test_classifier_uses_phase_on_recorded_object_store_lines(self):
        sections = recorded_lines()
        for name in ('r2 backup-dir copy', 's3 backup-dir copy, --s3-no-check-bucket'):
            records = sections[name]
            self.assertEqual(len(records), 6)
            for server_side_source in (False, True):
                with self.subTest(section=name, server_side_source=server_side_source):
                    actions = [(action, item['object']) for action, item in
                               quarantine.classify(records, quarantine=True,
                                                   server_side_source=server_side_source)]
                    self.assertEqual(sorted(actions),
                                     [('absorbed', 'd.txt'), ('absorbed', 'sub/e.txt'),
                                      ('copy', 'd.txt'), ('copy', 'sub/e.txt'),
                                      ('quarantine', 'd.txt'),
                                      ('quarantine', 'sub/e.txt')])
            # Without phase knowledge the same lines would read as 4 transfers
            # and 2 destination deletes.
            plain = [action for action, _ in quarantine.classify(records, quarantine=False)]
            self.assertEqual(sorted(plain), ['copy'] * 4 + ['destination_delete'] * 2)
        for name in ('r2 move --files-from0', 's3 move --files-from0'):
            records = sections[name]
            pairs = [(action, item['object']) for action, item in
                     quarantine.classify(records, quarantine=True, move=True)]
            self.assertEqual(sorted(pairs), sorted(
                [('quarantine', name) for name in ('a.txt', 'c.bin', 'sub/b.txt')] +
                [('absorbed', name) for name in ('a.txt', 'c.bin', 'sub/b.txt')]))
            # A rerun after an interrupted move logs only the delete half.
            rerun = [record for record in records if record['msg'] == 'Deleted']
            self.assertEqual([action for action, _ in quarantine.classify(
                rerun, quarantine=True, move=True)], ['quarantine'] * 3)

    def test_recorded_lines_journal_as_quarantine_and_never_as_transfer_bytes(self):
        fixture = self.fixture()
        fixture.state.mkdir()
        (fixture.source / 'd.txt').write_bytes(b'new d')
        (fixture.source / 'sub').mkdir()
        (fixture.source / 'sub/e.txt').write_bytes(b'new e!')
        (fixture.state / 'status.json').write_text(json.dumps({
            'source': str(fixture.source), 'destination': 'r2:bucket/live'}))
        records = recorded_lines()['r2 backup-dir copy']
        sizes = {'d.txt': 600, 'sub/e.txt': 900}
        (fixture.state / 'rclone.log').write_text(''.join(
            json.dumps({**record, 'time': '2026-10-17T18:02:00+07:00',
                        **({'size': sizes[record['object']]}
                           if record['msg'] == 'Copied (server-side copy)' else {})}) + '\n'
            for record in records))
        holder = quarantine.Quarantine(fixture.state, 'r2:bucket/live', 'job', 30, kind='s3')
        run = holder.next_run()
        backup.journal_rclone_events(fixture.state, 'copy_batches', 0, (holder, run))
        events = fixture.events()
        self.assertEqual(sorted(event['action'] for event in events),
                         ['copy', 'copy', 'quarantine', 'quarantine'])
        self.assertNotIn('destination_delete', [event['action'] for event in events])
        transferred = sum(event['bytes'] for event in events if event['action'] == 'copy')
        self.assertEqual(transferred, len(b'new d') + len(b'new e!'))
        held = {event['source_path']: (event['bytes'], event['destination_path'])
                for event in events if event['action'] == 'quarantine'}
        self.assertEqual(held['r2:bucket/live/d.txt'],
                         (600, f'r2:bucket/.erawan-quarantine/job/{run}/replaced/d.txt'))
        self.assertEqual(quarantine.summary(fixture.state)['bytes'], 1500)

    def test_s3_quarantine_calls_get_no_check_bucket_and_move_never_gets_max_delete(self):
        holder = quarantine.Quarantine(self.root, 'r2:bucket/live', 'job', 30, kind='s3')
        run = holder.next_run()
        self.assertEqual(holder.copy_flags(run),
                         ['--backup-dir', f'r2:bucket/.erawan-quarantine/job/{run}/replaced',
                          '--s3-no-check-bucket'])
        local = quarantine.Quarantine(self.root, '/mnt/card/live', 'job', 30, kind='local')
        self.assertNotIn('--s3-no-check-bucket', local.copy_flags(local.next_run()))
        calls = []

        def fake(command, **kwargs):
            calls.append(command)
            if command[1] == 'move':
                return subprocess.CompletedProcess(command, 0, '', json.dumps(
                    {'msg': 'Copied (server-side copy)', 'object': 'probe.txt'}))
            if command[1] == 'backend':
                return subprocess.CompletedProcess(command, 0, 'Suspended\n', '')
            return subprocess.CompletedProcess(command, 0, '', '')

        with patch.object(quarantine.subprocess, 'run', side_effect=fake):
            findings = holder.probe()
        self.assertTrue(findings['quarantine'].startswith('ok: server-side move'), findings)
        self.assertEqual(findings['quarantine_versioning'], 'ok: bucket versioning suspended')
        for command in calls:
            self.assertIn('--s3-no-check-bucket', command)
            self.assertNotIn('--max-delete', command)
            self.assertNotIn('--max-delete-size', command)
        self.assertIn('move', [command[1] for command in calls])

    # Probe ---------------------------------------------------------------

    def test_probe_moves_into_q_purges_it_and_recovers_from_an_interrupted_move(self):
        fixture = self.fixture()
        dest = f'fixture:{fixture.dest}'
        fixture.state.mkdir()
        holder = quarantine.Quarantine(fixture.state, dest, 'job', 30)
        held_root = self.root / '.erawan-quarantine-job'
        real = holder.rclone

        def interrupted(*arguments, **kwargs):
            if arguments[0] == 'move':  # the copy half lands, then the runner dies
                real('copy', *arguments[1:], **kwargs)
                raise subprocess.TimeoutExpired('rclone move', 1)
            return real(*arguments, **kwargs)

        with patch.object(holder, 'rclone', side_effect=interrupted):
            findings = holder.probe()
        self.assertTrue(findings['quarantine'].startswith('unverified: ✗'), findings)
        leftovers = sorted(path.relative_to(self.root).as_posix()
                           for path in self.root.rglob('probe.txt'))
        self.assertEqual(len(leftovers), 2, leftovers)  # in both places
        findings = holder.probe()
        self.assertTrue(findings['quarantine'].startswith('ok: server-side move into '
                                                          f'fixture:{held_root}'), findings)
        self.assertEqual(list(self.root.rglob('probe.txt')), [])
        self.assertEqual(list(fixture.dest.iterdir()), [])
        self.assertEqual(list(held_root.iterdir()) if held_root.exists() else [], [])
        self.assertEqual(quarantine.summary(fixture.state)['objects'], 0)

    def test_probe_reports_no_server_side_move_and_versioned_buckets(self):
        holder = quarantine.Quarantine(self.root, 'r2:bucket/live', 'job', 30, kind='s3')

        def fake(responses):
            def run(command, **kwargs):
                for verb, result in responses.items():
                    if command[1] == verb:
                        return subprocess.CompletedProcess(command, *result)
                return subprocess.CompletedProcess(command, 0, '', '')
            return run

        with patch.object(quarantine.subprocess, 'run', side_effect=fake({
                'move': (0, '', json.dumps({'msg': 'Copied (new)', 'object': 'probe.txt'})),
                'backend': (0, 'Enabled\n', '')})):
            findings = holder.probe()
        self.assertEqual(findings['quarantine'],
                         'unverified: ✗ r2:bucket/live failed the move probe (rclone exit 0: '
                         'move not supported server-side). Quarantine needs server-side move '
                         'or copy; nothing moved · nothing deleted.')
        self.assertIn('! r2:bucket has versioning enabled', findings['quarantine_versioning'])
        self.assertIn('Prefer a noncurrent-version expiry rule',
                      findings['quarantine_versioning'])
        with patch.object(quarantine.subprocess, 'run', side_effect=fake({
                'move': (1, '', json.dumps({'level': 'error', 'msg': 'move not supported'})),
                'backend': (1, '', 'AccessDenied')})), \
             patch('s3_conditional.ConditionalStore', side_effect=RuntimeError('no access')):
            findings = holder.probe()
        self.assertIn('(rclone exit 1: move not supported)', findings['quarantine'])
        self.assertEqual(findings['quarantine_versioning'],
                         'unknown: ? the token cannot read bucket versioning. Held copies may '
                         'be doubled by versions; this is not a statement that they are.')

    def recorded_versioning(self):
        rows = [json.loads(line) for line in
                (FIXTURES / 'rclone-backend-versioning.jsonl').read_text().splitlines()]
        return {row['case']: row['stdout'] for row in rows}

    def versioning_with(self, stdout, returncode=0):
        holder = quarantine.Quarantine(self.root, 'r2:bucket/live', 'job', 30, kind='s3')

        def fake(command, **kwargs):
            if command[1] == 'backend':
                return subprocess.CompletedProcess(command, returncode, stdout, '')
            raise AssertionError(command)

        with patch.object(quarantine.subprocess, 'run', side_effect=fake), \
             patch('s3_conditional.ConditionalStore', side_effect=RuntimeError('no access')):
            return holder.versioning()['quarantine_versioning']

    def test_versioning_reads_rclones_json_string_output(self):
        recorded = self.recorded_versioning()
        self.assertEqual(recorded['versioned'], '"Enabled"\n')  # verbatim from the live test
        self.assertEqual(
            self.versioning_with(recorded['versioned']),
            'unverified: ! r2:bucket has versioning enabled (rclone backend versioning: '
            'Enabled). A move leaves the old version behind as well, so holding can cost up '
            'to twice the storage. Prefer a noncurrent-version expiry rule on this bucket, or '
            'turn quarantine off for this job.')
        self.assertEqual(self.versioning_with(recorded['unversioned']),
                         'ok: bucket versioning unversioned')
        self.assertEqual(self.versioning_with('"Suspended"\n'), 'ok: bucket versioning suspended')
        self.assertEqual(self.versioning_with('Enabled\n')[:13], 'unverified: !')
        unknown = ('unknown: ? the token cannot read bucket versioning. Held copies may be '
                   'doubled by versions; this is not a statement that they are.')
        for output, code in (('', 0), ('null\n', 0), ('{"Status": "Enabled"}', 0),
                             ('garbage', 0), ('"Off"', 0), ('"Enabled"\n', 1)):
            with self.subTest(output=output, code=code):
                self.assertEqual(self.versioning_with(output, code), unknown)

    def test_aws_fallback_uses_the_same_states(self):
        holder = quarantine.Quarantine(self.root, 'aws:bucket/live', 'job', 30, kind='s3')
        for status, expected in (({'Status': 'Enabled'}, 'unverified: ! aws:bucket has '
                                  'versioning enabled (aws s3api get-bucket-versioning: '
                                  'Enabled).'),
                                 ({}, 'ok: bucket versioning unversioned'),
                                 ({'Status': 'Suspended'}, 'ok: bucket versioning suspended')):
            store = type('Store', (), {'provider': 'aws', 'call': lambda self, op: status})()
            with self.subTest(status=status), \
                 patch.object(quarantine.subprocess, 'run',
                              return_value=subprocess.CompletedProcess([], 1, '', 'denied')), \
                 patch('s3_conditional.ConditionalStore', return_value=store):
                self.assertTrue(holder.versioning()['quarantine_versioning']
                                .startswith(expected), holder.versioning())

    def test_a_versioned_bucket_pauses_until_accepted(self):
        fixture = self.fixture()
        (fixture.source / 'a.txt').write_bytes(b'a')
        enabled = self.recorded_versioning()['versioned']
        original = quarantine.Quarantine.probe

        def probe(holder, destination_guard=None):
            findings = original(holder, destination_guard)
            findings['quarantine_versioning'] = self.versioning_with(enabled)
            return findings

        with patch.object(quarantine.Quarantine, 'probe', probe):
            code, _ = fixture.run('--quarantine-days', '30', accept=False)
            self.assertEqual(code, 3)
            report = json.loads((fixture.state / 'fidelity-report.json').read_text())
            self.assertIn('has versioning enabled', report['blockers']['quarantine_versioning'])
            self.assertFalse(report['probe_error'])
            self.assertEqual(list(fixture.dest.iterdir()), [])
            code, _ = fixture.run()
            self.assertEqual(code, 0)
        report = json.loads((fixture.state / 'fidelity-report.json').read_text())
        self.assertTrue(report['accepted'])
        self.assertEqual((fixture.dest / 'a.txt').read_bytes(), b'a')

    # Purge ---------------------------------------------------------------

    def test_purge_with_a_fake_clock_removes_only_run_folders_older_than_n_days(self):
        dest = self.root / 'card' / 'live'
        dest.mkdir(parents=True)
        state = self.root / 'state'
        state.mkdir()
        now = 1_800_000_000.0
        clock = [now - 31 * 86400]
        holder = quarantine.Quarantine(state, str(dest), 'job', 30, kind='local',
                                       clock=lambda: clock[0])
        old = holder.next_run()
        clock[0] = now - 29 * 86400
        young = holder.next_run()
        for run, size in ((old, 5), (young, 7)):
            path = Path(holder.run_path(run, 'replaced')) / 'notes.txt'
            path.parent.mkdir(parents=True)
            path.write_bytes(b'x' * size)
            holder.journal(state, 'copy_batches', run, [('notes.txt', size, None)])
        excluded = Path(holder.run_path(old, 'excluded')) / 'cache' / 'drop.log'
        excluded.parent.mkdir(parents=True)
        excluded.write_bytes(b'yy')
        holder.journal(state, 'prune_excluded', old, [('cache/drop.log', 2, None)],
                       'excluded')
        stray = Path(holder.root) / 'notes'
        stray.mkdir()
        clock[0] = now
        self.assertEqual(quarantine.summary(state)['objects'], 3)
        self.assertEqual(quarantine.summary(state)['excluded'], (1, 2))
        messages = []
        self.assertEqual(holder.purge_expired(state, log=messages.append), [old])
        self.assertFalse(Path(holder.run_path(old)).exists())
        self.assertTrue((Path(holder.run_path(young, 'replaced')) / 'notes.txt').exists())
        self.assertTrue(stray.is_dir())
        self.assertIn('left unexpected folder', messages[0])
        held = quarantine.summary(state)
        self.assertEqual((held['objects'], held['bytes'], held['oldest_run']), (1, 7, young))
        purge_events = [json.loads(line) for line in (state / 'events.jsonl').read_text()
                        .splitlines() if '"quarantine_purge"' in line]
        self.assertEqual([(event['run'], event['objects'], event['bytes'])
                          for event in purge_events], [(old, 2, 7)])
        self.assertEqual(holder.purge_expired(state), [])

    def test_purge_refuses_a_root_that_is_not_exactly_the_job_quarantine(self):
        dest = self.root / 'card' / 'live'
        dest.mkdir(parents=True)
        for root in (str(dest), str(dest.parent),
                     str(dest.parent / '.erawan-quarantine-other'),
                     str(dest.parent / '.erawan-quarantine-job' / 'nested')):
            with self.subTest(root=root):
                holder = quarantine.Quarantine(self.root, str(dest), 'job', 1, kind='local',
                                               clock=lambda: 4_000_000_000.0, root=root)
                with patch.object(quarantine.subprocess, 'run') as run:
                    with self.assertRaisesRegex(ValueError, 'Refusing quarantine operation'):
                        holder.purge_expired(self.root)
                    with self.assertRaisesRegex(ValueError, 'Refusing quarantine operation'):
                        holder.purge_run('20261017T120412Z-0001')
                    self.assertEqual(holder.probe()['quarantine'][:13], 'unverified: ✗')
                run.assert_not_called()
        holder = quarantine.Quarantine(self.root, str(dest), 'job', 1, kind='local')
        for run in ('..', '20261017T120412Z-0001/..', 'notes', '*'):
            with self.assertRaisesRegex(ValueError, 'malformed run'):
                holder.purge_run(run)

    # Wording -------------------------------------------------------------

    def test_wizard_offers_quarantine_without_a_default_and_passes_it_on(self):
        import wizard
        self.assertIn('e.g. 30', wizard.QUARANTINE_PROMPT)
        self.assertIn('blank = off', wizard.QUARANTINE_PROMPT)
        values = {'job': 'photos', 'source': '/s', 'dest': 'r2:b/p', 'exclude': '/e',
                  'require_mount': False}
        self.assertIn('--quarantine-days 30', wizard.commands(
            {**values, 'options': {'quarantine_days': '30'}}))
        self.assertNotIn('--quarantine-days', wizard.commands({**values, 'options': {}}))

    def test_help_plan_and_status_say_the_default_deletes_immediately(self):
        result = subprocess.run(f'set -euo pipefail; "{BIN / "erawan"}" backup --help | '
                                'grep quarantine', shell=True, executable='/bin/bash',
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('holds replaced versions and excluded copies for N days', result.stdout)
        run_help = subprocess.run([str(BIN / 'erawan'), 'backup', 'run', '--help'],
                                  capture_output=True, text=True, check=False).stdout
        self.assertIn('--quarantine-days N', run_help)
        self.assertIn('deleted immediately', ' '.join(run_help.split()))
        self.assertEqual(quarantine.status_line(None, quarantine.summary(self.root)),
                         'Quarantine: off · excluded copies are deleted immediately · '
                         'changed files overwrite the old copy')
        (self.root / 'source').mkdir()
        base = [sys.executable, str(BIN / 'plan.py'), str(self.root / 'source'),
                'r2:bucket/photos']
        off = subprocess.run(base, capture_output=True, text=True, check=False)
        self.assertIn('QUARANTINE\toff · excluded copies are deleted immediately', off.stderr)
        on = subprocess.run(base + ['--quarantine-days', '30'], capture_output=True,
                            text=True, check=False)
        self.assertEqual(on.returncode, 0, on.stderr)
        self.assertRegex(on.stderr, r'QUARANTINE\t30 days at r2:bucket/\.erawan-quarantine/'
                                    r'source-to-photos-[0-9a-f]{10} · replaced versions and '
                                    r'excluded copies are held 30 days, then purged\n')
        self.assertIn('  excluded → quarantine\t0 files\t0 source bytes\twithout quarantine: '
                      'deleted immediately', on.stderr)
        self.assertIn('  other objects under the destination prefix\tnot touched: never '
                      'mirrored, never moved', on.stderr)
        self.assertIn('DESTINATION_QUARANTINE_CANDIDATE\t', on.stderr)
        self.assertNotIn('still deleted', on.stderr)


if __name__ == '__main__':
    unittest.main()
