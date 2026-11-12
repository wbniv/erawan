"""Exact exclusion writes and saved-catalog review for the watcher."""

from array import array
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))


def load(name):
    spec = importlib.util.spec_from_file_location(name, BIN / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


BACKUP = load('backup')
REMAINING = load('remaining')
UI = load('exclusion_ui')


class ExclusionUiTests(unittest.TestCase):
    def test_folder_mark_previews_and_writes_only_exact_existing_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'status.json').write_text(json.dumps({
                'phase': 'copy_batches', 'catalog_index': 0, 'catalog_total': 3}))
            rows = [REMAINING.Row(5, 0, 'A/first', 'BATCH'),
                    REMAINING.Row(4, 1, 'A/second', 'QUEUED'),
                    REMAINING.Row(1, 2, 'B/third', 'QUEUED')]
            listing = REMAINING.Snapshot(rows, 10, 0, 3, state / 'exclude.txt', 'remaining')

            class Screen:
                def __init__(self):
                    self.lines = {}
                    self.stage = 0
                    self.deadline = time.monotonic() + 5
                def timeout(self, value):
                    pass
                def getmaxyx(self):
                    return 20, 140
                def erase(self):
                    self.lines = {}
                def addnstr(self, y, x, value, limit, attr=0):
                    self.lines[(y, x)] = value[:limit]
                def refresh(self):
                    pass
                def getch(self):
                    if time.monotonic() > self.deadline:
                        raise AssertionError('folder view did not complete')
                    if self.stage == 0 and 'A/' not in self.lines.get((4, 71), ''):
                        time.sleep(0.005)
                        return -1
                    keys = [ord('t'), ord('f'), ord('y'), ord('t'), ord('t'),
                            10, ord('q')]
                    key = keys[self.stage]
                    self.stage += 1
                    return key

            written = []
            with patch.object(UI, 'snapshot', return_value=listing), \
                 patch.object(UI, 'append_exact_exclusions',
                              side_effect=lambda _state, names: written.append(names) or len(names)):
                UI.exclusion_screen(Screen(), state, set())
            self.assertEqual(written, [['A/first', 'A/second']])

    def test_narrow_terminal_switches_to_full_width_folder_tree(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'status.json').write_text(json.dumps({
                'phase': 'copy_batches', 'catalog_index': 0, 'catalog_total': 1}))
            row = REMAINING.Row(5, 0, 'Folder/file', 'BATCH')
            listing = REMAINING.Snapshot([row], 5, 0, 1, state / 'exclude', 'remaining')

            class Screen:
                def __init__(self):
                    self.lines = {}
                    self.stage = 0
                    self.deadline = time.monotonic() + 5
                    self.tree_line = ''
                def timeout(self, value):
                    pass
                def getmaxyx(self):
                    return 15, 70
                def erase(self):
                    self.lines = {}
                def addnstr(self, y, x, value, limit, attr=0):
                    self.lines[y] = value[:limit]
                def refresh(self):
                    pass
                def getch(self):
                    if time.monotonic() > self.deadline:
                        raise AssertionError('narrow tree did not appear')
                    if self.stage == 0 and 'Folder/file' in self.lines.get(4, ''):
                        self.stage = 1
                        return ord('t')
                    if self.stage == 1 and 'Folder/' in self.lines.get(4, ''):
                        self.tree_line = self.lines[4]
                        return ord('q')
                    time.sleep(0.005)
                    return -1

            screen = Screen()
            with patch.object(UI, 'snapshot', return_value=listing):
                UI.exclusion_screen(screen, state, set())
            self.assertIn('Folder/', screen.tree_line)
            self.assertIn('5 B', screen.tree_line)

    def test_catalog_cursor_change_refreshes_folder_totals_automatically(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            status_path = state / 'status.json'
            status = {'phase': 'copy_batches', 'catalog_index': 0, 'catalog_total': 2}
            status_path.write_text(json.dumps(status))
            rows = [REMAINING.Row(7, 0, 'A/first', 'BATCH'),
                    REMAINING.Row(3, 1, 'B/second', 'QUEUED')]
            calls = []

            def saved_snapshot(_state, **_kwargs):
                cursor = json.loads(status_path.read_text())['catalog_index']
                shown = [row for row in rows if row.index >= cursor]
                calls.append(cursor)
                return REMAINING.Snapshot(shown, sum(row.size for row in shown),
                                          cursor, 2, state / 'exclude', 'remaining')

            class Screen:
                def __init__(self):
                    self.lines = {}
                    self.stage = 0
                    self.deadline = time.monotonic() + 4
                def timeout(self, value):
                    pass
                def getmaxyx(self):
                    return 15, 100
                def erase(self):
                    self.lines = {}
                def addnstr(self, y, x, value, limit, attr=0):
                    self.lines[y] = value[:limit]
                def refresh(self):
                    pass
                def getch(self):
                    if time.monotonic() > self.deadline:
                        raise AssertionError('cursor refresh did not finish')
                    if self.stage == 0 and '2 files' in self.lines.get(1, ''):
                        status['catalog_index'] = 1
                        status_path.write_text(json.dumps(status))
                        self.stage = 1
                    if self.stage == 1 and '1 files' in self.lines.get(1, ''):
                        return ord('q')
                    time.sleep(0.01)
                    return -1

            with patch.object(UI, 'snapshot', side_effect=saved_snapshot):
                UI.exclusion_screen(Screen(), state, set())
            self.assertEqual(calls[0], 0)
            self.assertIn(1, calls)

    def test_cli_and_watcher_snapshot_share_order_totals_and_stages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, state = root / 'source', root / 'state'
            source.mkdir()
            state.mkdir()
            names = ['first.bin', 'second.bin', 'third.bin']
            sizes = [5, 3, 9]
            for name, size in zip(names, sizes):
                (source / name).write_bytes(b'x' * size)
            catalog = state / 'all.nul'
            catalog.write_bytes(b''.join(name.encode() + b'\0' for name in names))
            (state / 'scope-sizes.bin').write_bytes(array('q', sizes).tobytes())
            details = catalog.stat()
            (state / 'scope.json').write_text(json.dumps({
                'catalog_total': 3, 'catalog_size': details.st_size,
                'catalog_mtime_ns': details.st_mtime_ns}))
            exclusions = root / 'exclusions.txt'
            exclusions.write_text('')
            (state / 'status.json').write_text(json.dumps({
                'source': str(source), 'exclusion_file': str(exclusions),
                'catalog_index': 0, 'catalog_total': 3}))
            with patch.object(REMAINING.BACKUP, 'BATCH_SIZE', 2):
                result = REMAINING.snapshot(state)
                output, notes = io.StringIO(), io.StringIO()
                with patch.object(sys, 'argv', ['remaining.py', '--state-dir', str(state),
                                                '--limit', '2']), \
                     redirect_stdout(output), redirect_stderr(notes):
                    REMAINING.main()
            self.assertEqual([(row.path, row.stage) for row in result.rows],
                             [('third.bin', 'QUEUED'), ('first.bin', 'BATCH'),
                              ('second.bin', 'BATCH')])
            self.assertEqual(result.total_bytes, 17)
            self.assertIn('3 eligible files', notes.getvalue())
            self.assertEqual([line.split('\t')[1].strip() for line in
                              output.getvalue().splitlines()], ['QUEUED', 'BATCH'])

    def test_appended_rules_prune_copied_files_but_keep_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination, state = (root / name for name in
                                          ('source', 'destination', 'state'))
            for folder in (source, destination, state):
                folder.mkdir()
            names = ['ordinary.txt', 'tab\tname.txt']
            for name in names:
                (source / name).write_bytes(b'source content')
                (destination / name).write_bytes(b'source content')
            (state / 'all.nul').write_bytes(b''.join(os.fsencode(name) + b'\0'
                                                for name in names))
            exclusions = root / 'exclusions.txt'
            exclusions.write_text('# existing rule stays\n')
            (state / 'status.json').write_text(json.dumps({
                'source': str(source), 'destination': str(destination),
                'exclusion_file': str(exclusions), 'phase': 'copy_batches'}))
            self.assertEqual(UI.append_exact_exclusions(state, names), 2)
            raw, rules = BACKUP.prepared_rules(exclusions, source)
            self.assertTrue(all(BACKUP.excluded_path(name, rules) for name in names))
            manifest = state / 'prune-now.nul'
            BACKUP.write_list(manifest, names)
            with patch.object(BACKUP, 'POLL_SECONDS', 0.01):
                outcome = BACKUP.run_selected_phase(
                    state, 'prune_new_exclusions', ['rclone'], 'delete', [],
                    manifest, [str(destination)], exclusions, raw)
            self.assertEqual(outcome, 'done')
            self.assertEqual(list(destination.iterdir()), [])
            self.assertTrue(all((source / name).exists() for name in names))
            self.assertTrue(exclusions.read_text().startswith('# existing rule stays\n'))

    def test_short_terminal_shows_resize_instruction_and_can_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'status.json').write_text(json.dumps({
                'phase': 'copy_batches', 'catalog_index': 0, 'catalog_total': 1}))

            class Screen:
                lines = {}
                def timeout(self, value):
                    pass
                def getmaxyx(self):
                    return 6, 40
                def erase(self):
                    self.lines = {}
                def addnstr(self, y, x, value, limit, attr=0):
                    self.lines[y] = value[:limit]
                def refresh(self):
                    pass
                def getch(self):
                    return ord('q')

            screen = Screen()
            self.assertEqual(UI.exclusion_screen(screen, state, set()), set())
            self.assertIn('Enlarge', screen.lines[1])

    def test_curses_one_key_writes_highlighted_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, state = root / 'source', root / 'state'
            source.mkdir()
            state.mkdir()
            (source / 'large file.bin').write_bytes(b'12345')
            (source / 'small.txt').write_bytes(b'1')
            catalog = state / 'all.nul'
            catalog.write_bytes(b'large file.bin\0small.txt\0')
            sizes = array('q', [5, 1])
            (state / 'scope-sizes.bin').write_bytes(sizes.tobytes())
            details = catalog.stat()
            (state / 'scope.json').write_text(json.dumps({
                'catalog_total': 2, 'catalog_size': details.st_size,
                'catalog_mtime_ns': details.st_mtime_ns}))
            exclusions = root / 'exclusions.txt'
            exclusions.write_text('')
            (state / 'status.json').write_text(json.dumps({
                'source': str(source), 'exclusion_file': str(exclusions),
                'phase': 'copy_batches', 'catalog_total': 2, 'catalog_index': 0}))

            class Screen:
                def __init__(self):
                    self.lines = {}
                    self.sent = False
                def timeout(self, value):
                    pass
                def getmaxyx(self):
                    return 15, 100
                def erase(self):
                    self.lines = {}
                def addnstr(self, y, x, value, limit, attr=0):
                    self.lines[y] = value[:limit]
                def refresh(self):
                    pass
                def getch(self):
                    if not self.sent and 'large file.bin' in self.lines.get(4, ''):
                        self.sent = True
                        return ord('1')
                    return ord('q') if self.sent else -1

            self.assertEqual(UI.exclusion_screen(Screen(), state, set()), set())
            self.assertEqual(exclusions.read_text(), 'large file.bin\n')

    def test_refresh_keeps_highlight_on_same_path_after_reorder(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, state = root / 'source', root / 'state'
            source.mkdir()
            state.mkdir()
            names, sizes = ['largest.bin', 'chosen.bin', 'smallest.bin'], [9, 5, 1]
            for name, size in zip(names, sizes):
                (source / name).write_bytes(b'x' * size)
            catalog = state / 'all.nul'
            catalog.write_bytes(b''.join(name.encode() + b'\0' for name in names))
            (state / 'scope-sizes.bin').write_bytes(array('q', sizes).tobytes())
            details = catalog.stat()
            (state / 'scope.json').write_text(json.dumps({
                'catalog_total': 3, 'catalog_size': details.st_size,
                'catalog_mtime_ns': details.st_mtime_ns}))
            exclusions = root / 'exclusions.txt'
            exclusions.write_text('')
            (state / 'status.json').write_text(json.dumps({
                'source': str(source), 'exclusion_file': str(exclusions),
                'phase': 'copy_batches', 'catalog_total': 3, 'catalog_index': 0}))

            class Screen:
                def __init__(self):
                    self.lines = {}
                    self.stage = 0
                    self.deadline = time.monotonic() + 5
                    self.highlight_after_refresh = None
                def timeout(self, value):
                    pass
                def getmaxyx(self):
                    return 15, 100
                def erase(self):
                    self.lines = {}
                def addnstr(self, y, x, value, limit, attr=0):
                    self.lines[y] = value[:limit]
                def refresh(self):
                    pass
                def getch(self):
                    if time.monotonic() > self.deadline:
                        raise AssertionError('refresh did not finish')
                    if self.stage == 0 and 'largest.bin' in self.lines.get(4, ''):
                        self.stage = 1
                        return ord('j')
                    if self.stage == 1 and self.lines.get(5, '').startswith('›'):
                        exclusions.write_text('largest.bin\n')
                        self.stage = 2
                        return ord('r')
                    if self.stage == 2 and '2 files' in self.lines.get(1, ''):
                        self.highlight_after_refresh = self.lines.get(4, '')
                        return ord('q')
                    time.sleep(0.005)
                    return -1

            screen = Screen()
            UI.exclusion_screen(screen, state, set())
            self.assertIsNotNone(screen.highlight_after_refresh)
            self.assertIn('›', screen.highlight_after_refresh)
            self.assertIn('chosen.bin', screen.highlight_after_refresh)

    def test_input_remains_responsive_during_slow_catalog_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'status.json').write_text(json.dumps({
                'phase': 'copy_batches', 'catalog_index': 0, 'catalog_total': 50000}))
            release = threading.Event()
            started = threading.Event()

            def slow_snapshot(*args, **kwargs):
                started.set()
                release.wait(2)

            class Screen:
                def timeout(self, value):
                    pass
                def getmaxyx(self):
                    return 15, 100
                def erase(self):
                    pass
                def addnstr(self, y, x, value, limit, attr=0):
                    pass
                def refresh(self):
                    pass
                def getch(self):
                    return ord('q')

            try:
                with patch.object(UI, 'snapshot', side_effect=slow_snapshot):
                    began = time.monotonic()
                    self.assertEqual(UI.exclusion_screen(Screen(), state, set()), set())
                    self.assertLess(time.monotonic() - began, 0.5)
                    self.assertTrue(started.wait(1))
            finally:
                release.set()

    def test_exact_rules_preserve_awkward_filenames_and_existing_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            state = root / 'state'
            source.mkdir()
            state.mkdir()
            names = ['ordinary space.txt', '#comment.txt', 'glob:star.txt',
                     'literal%20name.txt', 'line\nbreak.txt']
            for name in names:
                (source / name).write_bytes(b'x')
            (state / 'all.nul').write_bytes(b''.join(os.fsencode(name) + b'\0' for name in names))
            exclusion = root / 'exclusions.txt'
            exclusion.write_bytes(b'# Keep this comment\n\n')
            (state / 'status.json').write_text(json.dumps({
                'source': str(source), 'exclusion_file': str(exclusion)}))
            self.assertEqual(UI.append_exact_exclusions(state, names), 5)
            self.assertEqual(UI.append_exact_exclusions(state, names), 0)
            raw = exclusion.read_bytes()
            self.assertTrue(raw.startswith(b'# Keep this comment\n\n'))
            self.assertIn(b'ordinary space.txt\n', raw)
            self.assertIn(b'//exact-b64/', raw)
            _, rules = BACKUP.read_exclusions(exclusion, source)
            for name in names:
                self.assertTrue(BACKUP.is_excluded(name, rules, source), name)
            self.assertFalse(BACKUP.is_excluded('literal name.txt', rules, source))

    def test_saved_copied_view_works_without_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'disconnected'
            state = root / 'state'
            state.mkdir()
            names = ['small.txt', 'large file.bin', 'link.rclonelink']
            catalog = state / 'all.nul'
            catalog.write_bytes(b''.join(os.fsencode(name) + b'\0' for name in names))
            (state / 'include.nul').write_bytes(catalog.read_bytes())
            sizes = array('q', [3, 9, 5])
            (state / 'scope-sizes.bin').write_bytes(sizes.tobytes())
            details = catalog.stat()
            (state / 'scope.json').write_text(json.dumps({
                'catalog_total': 3, 'catalog_size': details.st_size,
                'catalog_mtime_ns': details.st_mtime_ns}))
            exclusion = root / 'exclusions.txt'
            exclusion.write_text('')
            (state / 'status.json').write_text(json.dumps({
                'source': str(source), 'exclusion_file': str(exclusion),
                'phase': 'complete', 'catalog_total': 3, 'catalog_index': 3,
                'require_mount': True}))
            result = REMAINING.snapshot(state, review_copied=True)
            self.assertEqual([row.path for row in result.rows],
                             ['large file.bin', 'link.rclonelink', 'small.txt'])
            self.assertEqual(result.total_bytes, 17)
            self.assertEqual(result.rows[0].stage, 'INCLUDED')
            self.assertFalse(result.rows[1].selectable)
            self.assertEqual(UI.append_exact_exclusions(state, ['large file.bin']), 1)
            refreshed = REMAINING.snapshot(state, review_copied=True)
            self.assertEqual([row.path for row in refreshed.rows],
                             ['link.rclonelink', 'small.txt'])

    def test_invalid_exact_rule_is_rejected(self):
        with self.assertRaises(ValueError):
            BACKUP.parse_exclusions(b'//exact-b64/%%%\n', Path('/tmp'))

    def test_offline_catalog_preserves_literal_percent_directory_rules(self):
        known = {'literal%20name/child.txt', 'literal name/other.txt'}
        rules = BACKUP.parse_exclusions(b'literal%20name\n',
                                        Path('/unmounted-source'), known)
        self.assertEqual(rules, [('literal%20name', True, None)])
        self.assertTrue(BACKUP.excluded_path('literal%20name/child.txt', rules))
        self.assertFalse(BACKUP.excluded_path('literal name/other.txt', rules))


if __name__ == '__main__':
    unittest.main()
