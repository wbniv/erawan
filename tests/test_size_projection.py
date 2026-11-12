"""Reconciliation of catalog, compare, and merge size visualizations."""

import io
from contextlib import redirect_stdout
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))

import folder_merge  # noqa: E402
import folder_overlap  # noqa: E402
import progress  # noqa: E402
import remaining  # noqa: E402
from size_projection import (classified_rows, compare_projection, direct_children,
                             group_rows, merge_projection)  # noqa: E402


class SizeProjectionTests(unittest.TestCase):
    def test_catalog_grouping_uses_exact_paths_and_reconciles(self):
        rows = [remaining.Row(5, 0, 'A/first\nfile', 'BATCH'),
                remaining.Row(7, 1, 'A/nested/second', 'QUEUED'),
                remaining.Row(3, 2, 'root.txt', 'QUEUED')]
        projection = group_rows(rows)
        self.assertEqual((projection.files, projection.bytes), (3, 15))
        self.assertEqual([(group.path, group.bytes) for group in direct_children(projection)],
                         [('A', 12)])
        self.assertEqual([row.path for row in projection.descendants('A', rows)],
                         ['A/first\nfile', 'A/nested/second'])
        self.assertEqual(dict(direct_children(projection)[0].stages),
                         {'BATCH': 1, 'QUEUED': 1})

    def test_classified_totals_equal_completed_reports_without_more_io(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'KEEP', root / 'FROM'
            keep.mkdir()
            (source / 'nested').mkdir(parents=True)
            (keep / 'covered').write_bytes(b'12345')
            (source / 'covered').write_bytes(b'12345')
            (source / 'nested' / 'new').write_bytes(b'1234567')
            (keep / 'conflict').write_bytes(b'a')
            (source / 'conflict').write_bytes(b'b')
            inventories, report = folder_overlap.scan([str(keep), str(source)])
            plan = folder_merge.build_plan(inventories)
            with patch.object(folder_overlap, 'hash_remote',
                              side_effect=AssertionError('visualization read remote content')), \
                 patch.object(folder_overlap, 'inventory_remote',
                              side_effect=AssertionError('visualization listed remote')):
                compare = compare_projection(report, 1)
                merge = merge_projection(plan, 1)
            self.assertEqual(compare.bytes, report['coverage'][1]['bytes'])
            self.assertEqual(merge.bytes, plan['sources'][0]['bytes'])
            self.assertEqual(sum(dict(compare.parts).values()), compare.bytes)
            self.assertEqual(sum(dict(merge.parts).values()), merge.bytes)
            self.assertEqual(dict(compare.parts), {
                'conflict': 1, 'covered elsewhere': 5, 'unique/unverified': 7})
            self.assertEqual(dict(merge.parts), {
                'already in KEEP': 5, 'copy from this root': 7,
                'unresolved conflict': 1})
            self.assertEqual(direct_children(merge)[0].path, 'nested')

    def test_grouped_cli_does_not_change_default_file_output(self):
        rows = [remaining.Row(12, 0, 'Videos/a', 'BATCH'),
                remaining.Row(8, 1, 'Videos/b', 'QUEUED'),
                remaining.Row(5, 2, 'RAW/x', 'QUEUED'),
                remaining.Row(3, 3, 'catalog.dat', 'QUEUED')]
        listing = remaining.Snapshot(rows, 28, 2, 4, Path('/tmp/exclude'), 'remaining')
        output = io.StringIO()
        with patch.object(remaining, 'snapshot', return_value=listing), \
             patch.object(remaining.BACKUP, 'resolve_state_dir', return_value=Path('/tmp')), \
             patch.object(remaining.Path, 'read_text', return_value='{"source":"/tmp"}'), \
             patch.object(sys, 'argv', ['remaining.py', '--group-by-directory', '--limit', '2']), \
             redirect_stdout(output):
            remaining.main()
        lines = output.getvalue().splitlines()
        self.assertIn('28 B', lines[0])
        self.assertIn('Videos/', lines[2])
        self.assertIn('RAW/', lines[3])
        self.assertEqual(len(lines), 4)
        default = io.StringIO()
        with patch.object(remaining, 'snapshot', return_value=listing), \
             patch.object(remaining.BACKUP, 'resolve_state_dir', return_value=Path('/tmp')), \
             patch.object(remaining.Path, 'read_text', return_value='{"source":"/tmp"}'), \
             patch.object(sys, 'argv', ['remaining.py', '--limit', '2']), \
             redirect_stdout(default):
            remaining.main()
        self.assertEqual(default.getvalue(),
                         '      12 B\tBATCH \tVideos/a\n'
                         '       8 B\tQUEUED\tVideos/b\n')

    def test_zero_and_awkward_names_never_create_negative_or_duplicate_bytes(self):
        projection = classified_rows([('a\tb', 0, 'covered'),
                                      ('a/b', 3, 'new'),
                                      ('a/c', 2, 'conflict')])
        self.assertEqual(projection.bytes, 5)
        self.assertEqual(sum(dict(projection.parts).values()), 5)
        self.assertEqual(next(group.bytes for group in projection.groups
                              if group.path == 'a'), 5)

    def test_large_saved_catalog_groups_without_recursion(self):
        rows = [remaining.Row(1, index, f'Photos/{index // 1000}/{index}.jpg',
                              'QUEUED') for index in range(50_000)]
        projection = group_rows(rows)
        self.assertEqual((projection.files, projection.bytes), (50_000, 50_000))
        self.assertEqual(len(projection.groups), 52)
        self.assertEqual(direct_children(projection)[0].bytes, 50_000)

    def test_watcher_compact_summary_uses_saved_snapshot(self):
        rows = [remaining.Row(7, 0, 'A/x', 'BATCH'),
                remaining.Row(3, 1, 'B/y', 'QUEUED')]
        listing = remaining.Snapshot(rows, 10, 1, 2, Path('/tmp/exclude'), 'remaining')
        with patch.object(remaining, 'snapshot', return_value=listing):
            lines = progress.remaining_folder_summary(Path('/tmp/state'))
        self.assertIn('saved cursor 1/2', lines[0])
        self.assertTrue(any('A/' in line for line in lines))
        self.assertTrue(any('B/' in line for line in lines))

    def test_fake_metered_remote_gets_no_requests_to_draw_completed_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / 'local'
            local.mkdir()
            (local / 'same.txt').write_bytes(b'hello')
            tools = root / 'tools'
            tools.mkdir()
            fake = tools / 'rclone'
            fake.write_text('''#!/usr/bin/env python3
import json
import os
import sys
with open(os.environ['FAKE_RCLONE_LOG'], 'a') as log:
    log.write(' '.join(sys.argv[1:]) + '\\n')
record = {'Path': 'same.txt', 'Size': 5, 'IsDir': False,
          'ModTime': '2026-10-13T00:00:00Z', 'ID': 'stable'}
if sys.argv[1] == 'lsjson':
    print(json.dumps(record if '--stat' in sys.argv else [record]))
elif sys.argv[1] == 'cat':
    sys.stdout.buffer.write(b'hello')
else:
    raise SystemExit(2)
''')
            fake.chmod(0o755)
            log = root / 'requests.log'
            with patch.dict(os.environ, {'PATH': str(tools) + os.pathsep +
                                         os.environ['PATH'], 'FAKE_RCLONE_LOG': str(log)}):
                inventories, report = folder_overlap.scan(
                    [str(local), 'fake:bucket/prefix'])
                plan = folder_merge.build_plan(inventories)
                before = log.read_text()
                self.assertTrue(before)
                self.assertEqual(compare_projection(report, 1).bytes, 5)
                self.assertEqual(merge_projection(plan, 1).bytes, 5)
                self.assertEqual(log.read_text(), before)


if __name__ == '__main__':
    unittest.main()
