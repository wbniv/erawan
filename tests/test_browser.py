"""Read-only browser path handling, bounded previews, and remote listings."""

import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import browser  # noqa: E402


class BrowserTests(unittest.TestCase):
    def test_only_configured_unmetered_remote_autoscans(self):
        with patch.dict('os.environ', {'ERAWAN_AUTO_SIZE_REMOTES':
                                    'nas, r2 :'}, clear=False), \
             patch('size_scan_policy.remote_metadata', side_effect=lambda name:
                   {'type': 's3' if name in ('r2', 'aws-s3') else
                    'smb' if name == 'nas' else ''}):
            self.assertTrue(browser.auto_size_scan(browser.Pane('/tmp', '/tmp', label='LOCAL')))
            self.assertTrue(browser.auto_size_scan(browser.Pane('nas:share', 'nas:share',
                                                               label='SMB')))
            self.assertFalse(browser.auto_size_scan(browser.Pane('r2:bucket', 'r2:bucket',
                                                                label='R2')))
            self.assertFalse(browser.auto_size_scan(browser.Pane('aws-s3:bucket',
                                                                'aws-s3:bucket', label='S3')))
            self.assertFalse(browser.auto_size_scan(browser.Pane('other:bucket',
                                                                'other:bucket', label='REMOTE')))

    def test_remote_recursive_scan_requires_z_and_exact_prefix_confirmation(self):
        class Screen:
            def __init__(self, keys):
                self.keys = iter(keys)

            def getmaxyx(self):
                return 24, 100

            def addnstr(self, *_args):
                pass

            def erase(self):
                pass

            def refresh(self):
                pass

            def keypad(self, _value):
                pass

            def timeout(self, _value):
                pass

            def getch(self):
                return next(self.keys)

        class Operation:
            def __init__(self, _mode, location):
                self.location = location
                self.mode = 'list'
                self.done = threading.Event()
                self.done.set()
                self.cancelled = threading.Event()
                self.result = []
                self.error = ''

            def cancel(self):
                self.cancelled.set()

        class Scan:
            def __init__(self, location):
                self.location = location
                self.done = threading.Event()
                self.cancelled = threading.Event()
                self.directories = 0
                self.files = 0
                self.current = location
                self.started = 0

            def cancel(self):
                self.cancelled.set()

        scans = []

        def start_scan(location):
            scans.append(location)
            return Scan(location)

        with patch.object(browser, 'location_label', return_value='R2'), \
             patch.object(browser, 'AsyncOperation', Operation), \
             patch.object(browser, 'RemoteScan', side_effect=start_scan):
            browser.browser_screen(Screen([ord('q')]), location='r2:bucket/exact%20prefix')
            self.assertEqual(scans, [])
            browser.browser_screen(Screen([ord('z'), 27, ord('q')]),
                                   location='r2:bucket/exact%20prefix')
            self.assertEqual(scans, [])
            browser.browser_screen(Screen([ord('z'), 10, ord('q')]),
                                   location='r2:bucket/exact%20prefix')
        self.assertEqual(scans, ['r2:bucket/exact%20prefix'])

    def test_loading_card_shows_target_activity_and_elapsed_time(self):
        class Screen:
            def __init__(self, height, width):
                self.height, self.width = height, width
                self.lines = []

            def getmaxyx(self):
                return self.height, self.width

            def addnstr(self, row, column, value, limit, _attribute):
                self.lines.append((row, column, value[:limit]))

        pane = browser.Pane('r2:bucket/photos', 'r2:bucket/photos', label='R2')
        large = Screen(30, 100)
        browser.draw_loading(large, pane, 12.5, False)
        shown = '\n'.join(value for _, _, value in large.lines)
        self.assertIn('OPENING R2 DIRECTORY', shown)
        self.assertIn('r2:bucket/photos', shown)
        self.assertIn('00:12 elapsed', shown)
        self.assertIn('█', shown)
        self.assertIn('╭', shown)
        self.assertNotEqual(browser.loading_frame(0, 20), browser.loading_frame(1, 20))

        narrow = Screen(12, 32)
        browser.draw_loading(narrow, pane, 2, False)
        self.assertTrue(narrow.lines)
        self.assertTrue(all(row < narrow.height - 4 for row, _, _ in narrow.lines))

    def test_local_names_and_job_boundaries_keep_exact_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            names = ['space name.txt', 'literal%20name.txt', 'café.txt',
                     'tab\tname.txt', 'line\nname.txt']
            for name in names:
                (root / name).write_text('test')
            (root / 'folder').mkdir()
            entries = browser.list_local(str(root))
            self.assertEqual({entry.name for entry in entries}, set(names + ['folder']))
            for name in names:
                self.assertEqual(browser.location_join(str(root), name), str(root / name))
            self.assertEqual(browser.location_parent(str(root / 'folder'), str(root)), str(root))
            self.assertEqual(browser.location_parent(str(root), str(root)), str(root))
            self.assertEqual(browser.safe_display('line\nname.txt'), 'line\\nname.txt')
            self.assertEqual(browser.safe_display('tab\tname.txt'), 'tab\\tname.txt')
            self.assertEqual(browser.normalize_location('r2:bucket/a%20b'), 'r2:bucket/a%20b')
            self.assertEqual(browser.location_parent('r2:bucket/one/two', 'r2:bucket/one'),
                             'r2:bucket/one')

    def test_remote_listing_preserves_names_and_reports_access_failure(self):
        class Result:
            def __init__(self, stdout=b'', stderr=b'', returncode=0):
                self.stdout, self.stderr, self.returncode = stdout, stderr, returncode

        raw = json.dumps([
            {'Name': 'a%20b.txt', 'IsDir': False, 'Size': 37,
             'ModTime': '2026-10-12T14:00:00Z'},
            {'Name': 'folder name', 'IsDir': True, 'Size': -1},
        ]).encode()
        calls = []

        def run(argv):
            calls.append(argv)
            return Result(stdout=raw)

        entries = browser.list_remote('aws-s3:bucket/prefix', run)
        self.assertEqual([item.name for item in entries], ['a%20b.txt', 'folder name'])
        self.assertEqual(entries[0].size, 37)
        self.assertTrue(entries[1].is_dir)
        self.assertEqual(calls, [['rclone', 'lsjson', '--no-mimetype',
                                  'aws-s3:bucket/prefix']])
        with self.assertRaisesRegex(RuntimeError, 'Access denied'):
            browser.list_remote('r2:bucket/private',
                                lambda _: Result(stderr=b'AccessDenied: secret stuff',
                                                 returncode=1))

    def test_preview_is_explicit_bounded_and_rejects_binary(self):
        def completed(operation):
            self.assertTrue(operation.done.wait(2))
            return operation

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            text = root / 'text.txt'
            text.write_bytes(b'a' * (browser.PREVIEW_BYTES + 100))
            with patch.object(browser, 'PREVIEW_BYTES', 128):
                operation = completed(browser.AsyncOperation('preview', str(text)))
                self.assertEqual(operation.result, 'a' * 128)
            binary = root / 'binary.dat'
            binary.write_bytes(b'abc\0def')
            operation = completed(browser.AsyncOperation('preview', str(binary)))
            self.assertIsNone(operation.result)
            self.assertIn('Binary file', operation.error)

    def test_remote_preview_passes_bounded_head_to_rclone(self):
        class Result:
            returncode = 0
            stderr = b''
            stdout = b'x' * (browser.PREVIEW_BYTES + 20)

        calls = []

        def run(_self, argv):
            calls.append(argv)
            return Result()

        with patch.object(browser.AsyncOperation, '_run', run):
            operation = browser.AsyncOperation('preview', 'r2:bucket/folder/note.txt')
            self.assertTrue(operation.done.wait(2))
        self.assertEqual(calls, [['rclone', 'cat', '--head',
                                  str(browser.PREVIEW_BYTES),
                                  'r2:bucket/folder/note.txt']])
        self.assertEqual(len(operation.result), browser.PREVIEW_BYTES)

    def test_cancel_stops_remote_listing_process(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'rclone'
            script.write_text('#!/bin/sh\n/bin/sleep 5\n')
            script.chmod(0o755)
            with patch.dict('os.environ', {'PATH': directory}, clear=False):
                operation = browser.AsyncOperation('list', 'fake:bucket')
                operation.cancel()
                self.assertTrue(operation.done.wait(2))
                self.assertTrue(operation.cancelled.is_set())

    def test_job_tabs_use_bound_source_and_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'state'
            state.mkdir()
            source = root / 'source'
            source.mkdir()
            (state / 'job.json').write_text(json.dumps({
                'source': str(source), 'destination': 'r2:example-backup/one',
            }))
            panes, selected = browser.job_panes(state, 'dest')
            self.assertEqual(selected, 1)
            self.assertEqual([pane.role for pane in panes], ['SOURCE', 'DEST'])
            self.assertEqual(panes[0].root, str(source))
            self.assertEqual(panes[1].root, 'r2:example-backup/one')

    def test_wizard_can_take_exact_local_directory_from_browser(self):
        import wizard

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'photo folder'
            source.mkdir()
            values = {}
            with patch.object(wizard, 'interactive_menu', return_value=1), \
                 patch.object(wizard, 'pick_directory', return_value=str(source)), \
                 patch.object(wizard, 'ask', side_effect=AssertionError('typed path requested')), \
                 patch.object(wizard, 'heading'), patch.object(wizard, 'say'):
                wizard.choose_source(values)
            self.assertEqual(values['source'], str(source))


if __name__ == '__main__':
    unittest.main()
