"""Completed size snapshots and proportional terminal layout."""

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import browser  # noqa: E402
import size_tree  # noqa: E402


class SizeTreeTests(unittest.TestCase):
    def test_local_totals_links_and_proportional_tiles(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'big').mkdir()
            (root / 'small').mkdir()
            (root / 'big' / 'data').write_bytes(b'a' * 300)
            (root / 'small' / 'data').write_bytes(b'b' * 100)
            os.link(root / 'big' / 'data', root / 'big' / 'hardlink')
            (root / 'small' / 'link').symlink_to(root / 'big')
            snapshot = size_tree.scan_local(str(root))
            self.assertEqual(snapshot.root.size, 700)
            self.assertEqual(snapshot.files, 4)
            self.assertEqual(snapshot.skipped_count, 0)
            children = {node.name: node for node in snapshot.root.children}
            self.assertEqual(children['big'].size, 600)
            self.assertEqual(children['small'].size, 100)
            self.assertEqual(next(node for node in children['small'].children
                                  if node.name == 'link').size, 0)
            self.assertLess(snapshot.physical_bytes, 3 * 4096)
            rectangles = browser.treemap_rectangles(
                sorted(snapshot.root.children, key=lambda item: -item.size), 0, 0, 70, 10)
            self.assertEqual(sum(w * h for _, _, _, w, h in rectangles), 700)
            self.assertGreater(rectangles[0][3] * rectangles[0][4],
                               rectangles[1][3] * rectangles[1][4])
            child_snapshot = browser.local_subtree_snapshot({str(root): snapshot},
                                                            str(root / 'big'))
            self.assertIsNotNone(child_snapshot)
            self.assertEqual(child_snapshot.root.size, 600)

    def test_unreadable_child_is_marked_partial_and_other_siblings_continue(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'good').mkdir()
            (root / 'bad').mkdir()
            (root / 'good' / 'file').write_bytes(b'x' * 17)
            original = size_tree.os.scandir

            def scandir(path):
                if str(path) == str(root / 'bad'):
                    raise PermissionError(13, 'Permission denied', str(path))
                return original(path)

            with patch.object(size_tree.os, 'scandir', side_effect=scandir):
                snapshot = size_tree.scan_local(str(root))
            self.assertEqual(snapshot.root.size, 17)
            self.assertEqual(snapshot.skipped_count, 1)
            self.assertTrue(snapshot.root.incomplete)
            self.assertTrue(next(node for node in snapshot.root.children
                                 if node.name == 'bad').skipped)

    def test_mount_boundary_and_empty_directory_keep_reachable_totals(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'mounted').mkdir()
            (root / 'empty').mkdir()
            (root / 'good').mkdir()
            (root / 'good' / 'file').write_bytes(b'x' * 17)
            original = size_tree.os.scandir

            class Listing(list):
                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

            class Entry:
                def __init__(self, inner):
                    self.inner = inner
                    self.name = inner.name
                    self.path = inner.path

                def stat(self, **kwargs):
                    info = self.inner.stat(**kwargs)
                    if self.name != 'mounted':
                        return info
                    return SimpleNamespace(st_mode=info.st_mode, st_dev=info.st_dev + 1,
                                           st_size=info.st_size, st_ino=info.st_ino)

            def scandir(path):
                with original(path) as entries:
                    return Listing(Entry(item) for item in entries)

            with patch.object(size_tree.os, 'scandir', side_effect=scandir):
                snapshot = size_tree.scan_local(str(root))
            children = {node.name: node for node in snapshot.root.children}
            self.assertEqual(snapshot.root.size, 17)
            self.assertEqual(children['empty'].size, 0)
            self.assertFalse(children['empty'].incomplete)
            self.assertTrue(children['mounted'].skipped)
            self.assertEqual(snapshot.skipped_count, 1)

    def test_directory_change_aborts_snapshot_and_background_scan_cancels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'first').write_bytes(b'x')
            changed = False

            def progress(_directories, _files, _current):
                nonlocal changed
                if not changed:
                    changed = True
                    (root / 'arrived').write_bytes(b'y')

            with self.assertRaisesRegex(RuntimeError, 'changed during scan'):
                size_tree.scan_local(str(root), progress=progress)

            entered = threading.Event()
            release = threading.Event()
            original = size_tree.os.scandir

            def slow_scandir(path):
                entered.set()
                release.wait(3)
                return original(path)

            with patch.object(size_tree.os, 'scandir', side_effect=slow_scandir):
                scan = size_tree.LocalScan(str(root))
                self.assertTrue(entered.wait(2))
                self.assertFalse(scan.done.is_set())
                scan.cancel()
                release.set()
                self.assertTrue(scan.done.wait(2))
            self.assertIsNone(scan.result)

    def test_remote_json_stream_preserves_awkward_names(self):
        items = [{'Path': 'dir/a%20b\nname', 'IsDir': False, 'Size': 7},
                 {'Path': 'dir/café', 'IsDir': False, 'Size': 3}]
        raw = json.dumps(items, ensure_ascii=False).encode()
        parsed = list(size_tree.json_array_items(io.BytesIO(raw), threading.Event()))
        self.assertEqual(parsed, items)

    def test_treemap_groups_items_smaller_than_one_terminal_cell(self):
        children = [size_tree.Node(str(index), str(index), False, 1)
                    for index in range(10)]
        rectangles = browser.treemap_rectangles(children, 0, 0, 1, 1)
        self.assertEqual(len(rectangles), 1)
        self.assertEqual(rectangles[0][0].size, 10)
        self.assertEqual(rectangles[0][0].name, 'Other (10)')

    def test_remote_scan_streams_sizes_and_uses_exact_prefix(self):
        items = [{'Path': 'folder/a%20b\n.txt', 'IsDir': False, 'Size': 7},
                 {'Path': 'folder/café.txt', 'IsDir': False, 'Size': 3}]
        raw = json.dumps(items, ensure_ascii=False).encode()
        calls = []

        class Process:
            stdout = io.BytesIO(raw)

            def wait(self):
                return 0

            def poll(self):
                return 0

        def popen(argv, **kwargs):
            calls.append((argv, kwargs))
            return Process()

        with patch.object(size_tree.subprocess, 'Popen', side_effect=popen):
            scan = size_tree.RemoteScan('r2:bucket/exact%20prefix')
            self.assertTrue(scan.done.wait(2))
        self.assertEqual(scan.error, '')
        self.assertEqual(scan.result.root.size, 10)
        self.assertEqual(scan.files, 2)
        self.assertEqual(scan.result.root.children[0].children[0].name,
                         'a%20b\n.txt')
        self.assertEqual(calls[0][0], [
            'rclone', 'lsjson', '--recursive', '--no-mimetype', '--no-modtime',
            'r2:bucket/exact%20prefix'])

    def test_remote_process_streams_large_listing_and_reports_access_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'rclone'
            script.write_text('''#!/usr/bin/env python3
import json
import os
import sys
with open(os.environ['SIZE_SCAN_LOG'], 'a') as log:
    log.write(json.dumps(sys.argv[1:]) + '\\n')
if os.environ.get('SIZE_SCAN_MODE') == 'denied':
    sys.stderr.write('AccessDenied\\n')
    sys.exit(1)
sys.stdout.write('[')
for index in range(20000):
    if index:
        sys.stdout.write(',')
    sys.stdout.write(json.dumps({'Path': 'folder/line\\n%20-' + str(index),
                                 'IsDir': False, 'Size': index + 1}))
sys.stdout.write(']')
''')
            script.chmod(0o755)
            log = Path(directory) / 'calls.jsonl'
            environment = {'PATH': directory + os.pathsep + os.environ['PATH'],
                           'SIZE_SCAN_LOG': str(log)}
            with patch.dict(os.environ, environment):
                scan = size_tree.RemoteScan('r2:test-bucket/exact%20prefix')
                self.assertTrue(scan.done.wait(5))
            self.assertEqual(scan.error, '')
            self.assertEqual(scan.files, 20000)
            self.assertEqual(scan.result.root.size, 20000 * 20001 // 2)
            self.assertEqual(scan.result.root.children[0].children[0].name,
                             'line\n%20-0')
            self.assertEqual(json.loads(log.read_text().splitlines()[0]), [
                'lsjson', '--recursive', '--no-mimetype', '--no-modtime',
                'r2:test-bucket/exact%20prefix'])
            with patch.dict(os.environ, {**environment, 'SIZE_SCAN_MODE': 'denied'}):
                denied = size_tree.RemoteScan('r2:test-bucket/private')
                self.assertTrue(denied.done.wait(5))
            self.assertIsNone(denied.result)
            self.assertIn('failed', denied.error)

    def test_remote_process_can_be_cancelled_while_streaming(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'rclone'
            script.write_text('''#!/usr/bin/env python3
import sys
import time
sys.stdout.write('[')
sys.stdout.flush()
time.sleep(30)
''')
            script.chmod(0o755)
            with patch.dict(os.environ, {'PATH': directory + os.pathsep + os.environ['PATH']}):
                scan = size_tree.RemoteScan('r2:test-bucket/slow')
                deadline = time.monotonic() + 5
                while scan.process is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(scan.process)
                scan.cancel()
                self.assertTrue(scan.done.wait(5))
            self.assertTrue(scan.cancelled.is_set())
            self.assertIsNone(scan.result)


if __name__ == '__main__':
    unittest.main()
