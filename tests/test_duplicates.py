"""Duplicate-file funnel, keeper policy and directory attribution."""

import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import duplicates  # noqa: E402
import folder_cli  # noqa: E402
from folder_overlap import FolderError  # noqa: E402


MIB = 1024 * 1024


def payload(seed: int, size: int = 2 * MIB) -> bytes:
    block = bytes((seed + index) % 251 for index in range(4096))
    return (block * (size // len(block) + 1))[:size]


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / 'root'
        for name in ('a', 'b', 'c', 'd', 'e'):
            (self.root / name).mkdir(parents=True)
        same = payload(1)
        self.one = self.root / 'a' / 'one.bin'
        self.two = self.root / 'b' / 'deeper' / 'two.bin'
        self.two.parent.mkdir()
        self.one.write_bytes(same)
        self.two.write_bytes(same)
        os.utime(self.one, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
        os.utime(self.two, ns=(1_100_000_000_000_000_000, 1_100_000_000_000_000_000))
        self.link = self.root / 'a' / 'link.bin'
        os.link(self.one, self.link)
        # Same size, same first and last 64 KiB, different middle: reaches
        # the complete hash and is dropped there.
        different = bytearray(same)
        different[MIB] ^= 0xFF
        (self.root / 'c' / 'diff.bin').write_bytes(bytes(different))
        (self.root / 'c' / 'symlink.bin').symlink_to(self.one)
        small = payload(2, 4096)
        (self.root / 'd' / 'small-1.bin').write_bytes(small)
        (self.root / 'd' / 'small-2.bin').write_bytes(small)
        self.changing = self.root / 'e' / 'changing.bin'
        self.changing.write_bytes(same)

    def tearDown(self):
        self.temporary.cleanup()

    def scan_with_change(self, **options):
        real = duplicates.sample_digest

        def sample_then_replace(record):
            digest = real(record)
            if record.paths[0] == str(self.changing):
                self.changing.write_bytes(payload(9))
                os.utime(self.changing, ns=(1_200_000_000_000_000_000,
                                            1_200_000_000_000_000_000))
            return digest

        with mock.patch.object(duplicates, 'sample_digest', sample_then_replace):
            return duplicates.scan([str(self.root)], min_size=MIB, **options)


class DuplicateFunnelTests(Fixture):
    def test_funnel_verifies_one_group_and_attributes_its_bytes(self):
        report = self.scan_with_change()
        self.assertEqual(len(report['groups']), 1)
        group = report['groups'][0]
        self.assertEqual(group['size'], 2 * MIB)
        self.assertEqual(group['reclaimable'], 2 * MIB)
        self.assertEqual(report['reclaimable'], 2 * MIB)
        paths = {member['path']: member for member in group['members']}
        self.assertEqual(set(paths), {str(self.one), str(self.link), str(self.two)})
        # The hard link is an alias of one inode: listed, never counted.
        self.assertEqual(sum(member['alias'] for member in group['members']), 1)
        self.assertEqual(len({member['inode'] for member in group['members']}), 2)
        # Symlink ignored, small pair absent, changed file skipped.
        every = json.dumps(report)
        self.assertNotIn('symlink.bin', every)
        self.assertNotIn('small-', every)
        self.assertEqual([item['path'] for item in report['skipped']], [str(self.changing)])
        self.assertEqual(report['skipped'][0]['stage'], 'full')
        self.assertNotIn('diff.bin', json.dumps(report['groups']))
        # Oldest modification time wins under one root and no --prefer; the
        # two paths of that inode tie on age and depth, so lexical order picks.
        self.assertEqual(group['keeper'], str(self.link))
        tops = duplicates.top_level(report)
        self.assertEqual(sum(item['reclaimable'] for item in tops), report['reclaimable'])
        self.assertEqual([item['path'] for item in tops], [str(self.root / 'b')])
        self.assertEqual(report['stages']['size']['groups'], 1)
        self.assertEqual(report['stages']['sample']['inodes'], 4)
        self.assertEqual(report['stages']['full']['inodes'], 2)

    def test_prefer_prefix_overrides_age_and_review_keeps_manual_choice(self):
        report = self.scan_with_change(prefer=[str(self.root / 'b')])
        group = report['groups'][0]
        self.assertEqual(group['keeper'], str(self.two))
        self.assertEqual([item['path'] for item in duplicates.top_level(report)],
                         [str(self.root / 'a')])
        duplicates.set_keeper(report, group, str(self.link))
        duplicates.apply_policy(report, [])
        self.assertEqual(group['keeper'], str(self.link))
        self.assertEqual(report['policy']['reviewed'], 1)
        self.assertEqual(sum(item['reclaimable'] for item in duplicates.top_level(report)),
                         report['reclaimable'])
        with self.assertRaises(FolderError):
            duplicates.set_keeper(report, group, str(self.changing))

    def test_loose_root_file_is_its_own_top_level_entry(self):
        (self.root / 'loose.bin').write_bytes(payload(1))
        os.utime(self.root / 'loose.bin', ns=(1_300_000_000_000_000_000,
                                               1_300_000_000_000_000_000))
        report = duplicates.scan([str(self.root)], min_size=MIB)
        tops = duplicates.top_level(report)
        self.assertEqual(sum(item['reclaimable'] for item in tops), report['reclaimable'])
        self.assertIn(('file', str(self.root / 'loose.bin')),
                      [(item['kind'], item['path']) for item in tops])

    def test_sibling_pair_names_consolidate_command(self):
        report = self.scan_with_change()
        pair = report['pairs'][0]
        self.assertEqual({pair['a'], pair['b']}, {str(self.root / 'a'), str(self.root / 'b')})
        self.assertEqual(pair['keep'], str(self.root / 'a'))
        self.assertEqual(duplicates.consolidate_argv(pair)[-4:],
                         ['--keep', str(self.root / 'a'), '--from', str(self.root / 'b')])

    def test_text_report_states_policy_inputs_and_read_only(self):
        report = self.scan_with_change()
        for width in (100, 80):
            text = '\n'.join(duplicates.render_text(report, limit=5, width=width))
            self.assertIn('★ a/link.bin', text)
            self.assertIn('No files were changed.', text)
            # Roots and the consolidate command stay whole so they can be copied.
            self.assertTrue(all(len(line) <= width for line in text.splitlines()
                                if not line.startswith(('A  ', '   erawan '))), text)
            self.assertIn('a/ ⇄ b/', text)
        empty = duplicates.scan([str(self.root / 'd')], min_size=MIB)
        text = '\n'.join(duplicates.render_text(empty))
        self.assertIn('No duplicate files of 1.0 MiB or more under this root.', text)
        self.assertIn('--min-size 64K', text)

    def test_overlapping_and_remote_roots_are_refused(self):
        with self.assertRaises(FolderError):
            duplicates.validate([str(self.root), str(self.root / 'a')])
        with self.assertRaises(FolderError):
            duplicates.validate(['archive:bucket/prefix'])

    def test_parse_size_uses_binary_units(self):
        self.assertEqual(duplicates.parse_size('1M'), MIB)
        self.assertEqual(duplicates.parse_size('64K'), 64 * 1024)
        self.assertEqual(duplicates.parse_size('1MiB'), MIB)
        self.assertEqual(duplicates.parse_size('4096'), 4096)
        with self.assertRaises(ValueError):
            duplicates.parse_size('lots')

    def test_progress_file_reports_four_stages(self):
        target = Path(self.temporary.name) / 'progress.json'
        duplicates.scan([str(self.root)], min_size=MIB, progress_path=target)
        state = json.loads(target.read_text())
        self.assertEqual([item['state'] for item in state['stages']], ['done'] * 4)
        self.assertTrue(all(item['seconds'] >= 0 for item in state['stages']), state)


class DuplicateCliTests(Fixture):
    def test_json_is_private_outside_roots_and_never_overwritten(self):
        output = Path(self.temporary.name) / 'out' / 'dups.json'
        with mock.patch('sys.stdout'):
            self.assertEqual(folder_cli.main('duplicates', [
                str(self.root), '--json', str(output), '--text']), 0)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        report = json.loads(output.read_text())
        self.assertEqual(report['version'], 2)
        before = output.read_bytes()
        with mock.patch('sys.stdout'), mock.patch('sys.stderr'):
            self.assertEqual(folder_cli.main('duplicates', [
                str(self.root), '--json', str(output), '--text']), 1)
            self.assertEqual(folder_cli.main('duplicates', [
                str(self.root), '--json', str(self.root / 'inside.json'), '--text']), 1)
        self.assertEqual(output.read_bytes(), before)
        self.assertFalse((self.root / 'inside.json').exists())


class DuplicateReviewTests(Fixture):
    def test_projection_reconciles_with_directory_totals(self):
        import size_projection
        report = self.scan_with_change()
        projection = size_projection.duplicates_projection(report, 0)
        self.assertEqual(projection.bytes, report['reclaimable'])
        self.assertEqual(projection.by_path['b'].bytes, 2 * MIB)
        self.assertEqual(dict(projection.parts), {'reclaimable copy': 2 * MIB})
        duplicates.set_keeper(report, report['groups'][0], str(self.two))
        projection = size_projection.duplicates_projection(report, 0)
        self.assertEqual(projection.by_path['a'].bytes, 2 * MIB)
        self.assertNotIn('b', projection.by_path)

    def test_wizard_route_prints_read_only_command_without_terminal(self):
        import subprocess
        result = subprocess.run(
            [str(BIN / 'erawan'), 'wizard', '--workflow', 'duplicates',
             '--root', str(self.root), '--min-size', '2M'],
            input='\n', capture_output=True, text=True, check=False, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('directories duplicates', result.stdout)
        self.assertIn('--min-size 2M --text', result.stdout)


if __name__ == '__main__':
    unittest.main()
