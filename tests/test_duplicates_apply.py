"""Version-2 marks and tags, and link apply with preflight, journal, resume and undo."""

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import duplicates  # noqa: E402
import duplicates_apply  # noqa: E402
import folder_cli  # noqa: E402
from folder_overlap import FolderError  # noqa: E402


MIB = 1024 * 1024
PACK = 'pack-' + 'ab' * 20 + '.pack'


def payload(seed: int, size: int = 2 * MIB) -> bytes:
    block = bytes((seed + index) % 251 for index in range(4096))
    return (block * (size // len(block) + 1))[:size]


def write(path: Path, data: bytes, mode: int = 0o644, mtime: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.chmod(path, mode)
    if mtime is not None:
        os.utime(path, ns=(mtime, mtime))
    return path


def git_repo(path: Path, *tracked: str) -> None:
    path.mkdir(parents=True, exist_ok=True)
    environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    subprocess.run(['git', 'init', '-q', str(path)], check=True, env=environment)
    subprocess.run(['git', '-C', str(path), 'add', '--', *tracked], check=True, env=environment)


class TempRoot(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / 'root'
        self.root.mkdir()

    def tearDown(self):
        for directory, _, names in os.walk(self.base):
            os.chmod(directory, 0o755)
            for name in names:
                path = os.path.join(directory, name)
                if not os.path.islink(path):
                    os.chmod(path, 0o644)
        self.temporary.cleanup()

    def scan(self):
        return duplicates.scan([str(self.root)], min_size=MIB)

    def group_of(self, report, path: Path) -> dict:
        return next(group for group in report['groups']
                    if any(member['path'] == str(path) for member in group['members']))


class MarkAndTagTests(TempRoot):
    def test_tags_from_path_rules_and_cached_git_ls_files(self):
        data = payload(1)
        write(self.root / 'a-keep' / 'one.bin', data, mtime=1_000_000_000_000_000_000)
        write(self.root / 'repo' / '.git' / 'objects' / 'pack' / PACK, data)
        write(self.root / 'work' / 'tracked.bin', data)
        git_repo(self.root / 'work', 'tracked.bin')
        write(self.root / 'proj' / 'build' / 'out.bin', data)
        report = self.scan()
        self.assertEqual(report['version'], 2)
        group = report['groups'][0]
        self.assertIsNone(group['action'])
        tags = {Path(member['path']).name: member['tag'] for member in group['members']}
        self.assertEqual(tags, {'one.bin': 'other', PACK: 'store', 'tracked.bin': 'tracked',
                                'out.bin': 'build'})
        # Not every path is in a store, so L must not mark it: the tracked path decides.
        self.assertEqual(group['tag'], 'tracked')
        tracked = next(m for m in group['members'] if m['tag'] == 'tracked')
        self.assertEqual(tracked['repo'], str(self.root / 'work'))
        self.assertTrue(all('ctime_ns' in member for member in group['members']))

    def test_container_groups_are_never_marked(self):
        write(self.root / 'store' / 'node_modules' / 'x.bin', payload(2))
        write(self.root / 'other' / 'node_modules' / 'x.bin', payload(2))
        write(self.root / 'a' / 'one.bin', payload(3))
        write(self.root / 'share' / 'containers' / 'storage' / 'layer.bin', payload(3))
        report = self.scan()
        stores = self.group_of(report, self.root / 'store' / 'node_modules' / 'x.bin')
        layers = self.group_of(report, self.root / 'a' / 'one.bin')
        self.assertEqual((stores['tag'], layers['tag']), ('store', 'container'))
        self.assertEqual(duplicates.mark_stores(report), 1)
        self.assertEqual((stores['action'], layers['action']), ('link', None))
        with self.assertRaisesRegex(FolderError, 'image layers'):
            duplicates.set_action(layers, 'link')
        self.assertEqual(duplicates.mark_under(report, str(self.root), 'link'), (0, 1))
        self.assertIsNone(layers['action'])
        totals = duplicates.marked_totals(report)
        self.assertEqual(totals['link']['tags'], {'store': 2 * MIB})
        self.assertEqual(totals['never'], {'bytes': 2 * MIB, 'copies': 1})

    def test_L_leaves_a_group_with_a_build_copy_of_a_store_file(self):
        write(self.root / 'p' / 'node_modules' / 'x.bin', payload(8), mtime=1_000_000_000_000_000_000)
        write(self.root / 'p' / 'build' / 'x.bin', payload(8))
        report = self.scan()
        self.assertEqual(report['groups'][0]['tag'], 'build')
        self.assertEqual(duplicates.mark_stores(report), 0)

    def test_a_cycles_none_link_delete_none(self):
        write(self.root / 'a' / 'one.bin', payload(4))
        write(self.root / 'b' / 'one.bin', payload(4))
        report = self.scan()
        group = report['groups'][0]
        self.assertEqual(duplicates.next_action(group), 'link')
        duplicates.set_action(group, duplicates.next_action(group))
        self.assertEqual(group['action'], 'link')
        self.assertEqual(duplicates.next_action(group), 'delete')
        duplicates.set_action(group, 'delete')
        self.assertIsNone(duplicates.next_action(group))

    def test_mark_under_uses_the_copies_not_the_keeper(self):
        write(self.root / 'a' / 'one.bin', payload(5), mtime=1_000_000_000_000_000_000)
        write(self.root / 'b' / 'one.bin', payload(5))
        report = self.scan()
        self.assertEqual(duplicates.mark_under(report, str(self.root / 'a'), 'link'), (0, 0))
        self.assertEqual(duplicates.mark_under(report, str(self.root / 'b'), 'link'), (1, 0))
        self.assertEqual(duplicates.mark_under(report, str(self.root / 'b'), None), (1, 0))


class ReviewLineTests(TempRoot):
    def test_group_lines_show_action_tag_and_hints(self):
        import folder_ui
        write(self.root / 'proj' / 'build' / 'o.bin', payload(6))
        write(self.root / 'q' / 'build' / 'o.bin', payload(6))
        write(self.root / 'x' / 'containerd' / 'l.bin', payload(7, 3 * MIB))
        write(self.root / 'y' / 'containerd' / 'l.bin', payload(7, 3 * MIB))
        report = self.scan()
        layers, build = report['groups']
        self.assertTrue(folder_ui._group_lines(report, build, 160)[0].startswith('  ·'))
        build['action'] = 'link'
        lines = folder_ui._group_lines(report, build, 160)
        self.assertTrue(lines[0].startswith('link'))
        self.assertIn(' build ', lines[0])
        self.assertIn('read-only after linking', lines[1])
        lines = folder_ui._group_lines(report, layers, 160)
        self.assertTrue(lines[0].startswith('never'))
        self.assertIn('neither link nor delete is offered', lines[1])
        marked = folder_ui._marked_lines(report)
        self.assertIn('Marked  link', marked[0])
        self.assertIn('build 2.0 MiB', marked[0])
        self.assertIn('container image layers', marked[1])


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Killed(BaseException):
    """Stands in for kill -9: nothing after it runs."""


class ApplyFixture(TempRoot):
    """Three groups that exercise every link rule."""

    OLD = 1_000_000_000_000_000_000

    def setUp(self):
        super().setUp()
        self.environment = mock.patch.dict(os.environ, {'XDG_STATE_HOME': str(self.base / 'state')})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        r = self.root
        one, two, three = payload(1), payload(2), payload(3)
        self.keeper = write(r / 'a' / 'keep.bin', one, mtime=self.OLD)
        self.pack = write(r / 'repo' / '.git' / 'objects' / 'pack' / PACK, one, 0o444,
                          mtime=self.OLD + 1)
        self.tracked = write(r / 'work' / 'tracked.bin', one, mtime=self.OLD + 2)
        git_repo(r / 'work', 'tracked.bin')
        self.loose = write(r / 'loose' / 'one.bin', one, mtime=self.OLD + 3)
        self.execute = write(r / 'exec' / 'one.bin', one, 0o755, mtime=self.OLD + 4)
        self.keeper2 = write(r / 'a' / 'two.bin', two, mtime=self.OLD)
        self.aliased = write(r / 'b' / 'two.bin', two, mtime=self.OLD + 5)
        self.alias = r / 'b' / 'two-alias.bin'
        os.link(self.aliased, self.alias)
        self.outside_linked = write(r / 'c' / 'two.bin', two, mtime=self.OLD + 6)
        (self.base / 'outside').mkdir()
        os.link(self.outside_linked, self.base / 'outside' / 'two.bin')
        self.changed = write(r / 'd' / 'two.bin', two, mtime=self.OLD + 7)
        self.keeper3 = write(r / 'a' / 'three.bin', three, mtime=self.OLD)
        self.layer = write(r / 'share' / 'containers' / 'storage' / 'three.bin', three,
                           mtime=self.OLD + 1)
        self.report = self.scan()
        for group in self.report['groups']:
            group['action'] = 'link'    # the container group only by hand-editing
        self.changed.write_bytes(two)   # same bytes, new mtime and ctime after the scan
        self.before = {path: os.lstat(path) for path in (
            self.pack, self.tracked, self.loose, self.aliased)}
        self.reviewed = self.base / 'reviewed.json'
        self.reviewed.write_text(json.dumps(self.report))

    def journal(self) -> Path:
        return duplicates_apply.default_journal_path(self.report['roots'])

    def events(self, kind=None) -> list[dict]:
        events = duplicates_apply.read_events(self.journal())
        return [event for event in events if kind is None or event['event'] == kind]

    def assert_linked(self):
        keeper = os.lstat(self.keeper)
        self.assertEqual(stat.S_IMODE(keeper.st_mode), 0o444)
        for path in (self.pack, self.tracked, self.loose):
            info = os.lstat(path)
            self.assertEqual((info.st_dev, info.st_ino), (keeper.st_dev, keeper.st_ino), path)
            self.assertEqual(stat.S_IMODE(info.st_mode) & 0o222, 0, path)
        keeper2 = os.lstat(self.keeper2)
        for path in (self.aliased, self.alias):
            self.assertEqual(os.lstat(path).st_ino, keeper2.st_ino, path)
        self.assertEqual(stat.S_IMODE(keeper2.st_mode), 0o444)
        for path in (self.execute, self.outside_linked, self.changed, self.layer):
            self.assertNotIn(os.lstat(path).st_ino,
                             (keeper.st_ino, keeper2.st_ino, os.lstat(self.keeper3).st_ino), path)
        self.assertEqual(stat.S_IMODE(os.lstat(self.keeper3).st_mode), 0o644)
        self.assertEqual(list(self.root.rglob(duplicates_apply.TEMP_PREFIX + '*')), [])


class ApplyTests(ApplyFixture):
    def test_preflight_refuses_with_reasons_and_changes_nothing(self):
        plan = duplicates_apply.preflight(self.report)
        reasons = {item.path: (item.reason, item.detail) for item in plan['refused']}
        self.assertEqual(reasons[str(self.execute)], ('execute bit differs', '0755 vs 0644'))
        self.assertEqual(reasons[str(self.outside_linked)],
                         ('links outside the group', 'link count 2, 1 path in the report'))
        self.assertEqual(reasons[str(self.changed)][0], 'changed since the scan')
        self.assertIn('mtime', reasons[str(self.changed)][1])
        self.assertEqual(reasons[str(self.layer)][0], 'container image layer')
        self.assertEqual(plan['link_copies'], 4)
        self.assertEqual(plan['write_keepers'], 2)
        self.assertEqual(plan['mtime_copies'], 4)
        self.assertEqual(os.lstat(self.pack).st_ino, self.before[self.pack].st_ino)
        self.assertEqual(stat.S_IMODE(os.lstat(self.keeper).st_mode), 0o644)
        self.assertFalse(self.journal().exists())

    def test_link_apply_journal_then_undo(self):
        outcome = duplicates_apply.apply(self.reviewed)
        self.assertEqual(outcome['linked'], 4)
        self.assertEqual(outcome['freed'], 4 * 2 * MIB)
        self.assert_linked()
        intents, done = self.events('intent'), self.events('done')
        self.assertEqual(len(intents), 4)
        self.assertEqual(len(done), 4)
        pack_intent = next(item for item in intents if item['paths'] == [str(self.pack)])
        self.assertEqual((pack_intent['mode'], pack_intent['mtime_ns']), (0o444, self.OLD + 1))
        self.assertEqual(stat.S_IMODE(self.journal().stat().st_mode), 0o600)
        snapshot = Path(self.events('begin')[0]['snapshot'])
        self.assertEqual(snapshot.read_bytes(), self.reviewed.read_bytes())
        keepers = self.events('keeper')
        self.assertEqual({item['mode'] for item in keepers}, {0o644})

        again = duplicates_apply.apply(self.reviewed)
        self.assertTrue(again['nothing_left'])
        self.assertEqual(again['run_id'], outcome['run_id'])

        restored = duplicates_apply.undo(self.journal(), outcome['run_id'])
        self.assertEqual(restored['restored'], 4)
        self.assertEqual(restored['errors'], [])
        digest = sha256(self.keeper)
        inodes = set()
        for path, before in self.before.items():
            info = os.lstat(path)
            self.assertEqual(stat.S_IMODE(info.st_mode), stat.S_IMODE(before.st_mode), path)
            self.assertEqual(info.st_mtime_ns, before.st_mtime_ns, path)
            self.assertEqual(sha256(path), digest if path != self.aliased else sha256(self.keeper2))
            inodes.add(info.st_ino)
        self.assertEqual(os.lstat(self.alias).st_ino, os.lstat(self.aliased).st_ino)
        self.assertEqual(os.lstat(self.aliased).st_nlink, 2)
        self.assertEqual(len(inodes | {os.lstat(self.keeper).st_ino,
                                       os.lstat(self.keeper2).st_ino}), 6)
        self.assertEqual(stat.S_IMODE(os.lstat(self.keeper).st_mode), 0o644)
        self.assertEqual(list(self.root.rglob('.erawan-*')), [])
        second = duplicates_apply.undo(self.journal(), outcome['run_id'])
        self.assertTrue(second['nothing_left'])

    def test_a_copy_that_changes_after_preflight_is_refused_at_the_change(self):
        real = duplicates_apply.check_copy
        calls = []

        def touch_loose_first(group, key, members, *rest):
            if members[0]['path'] == str(self.loose):
                calls.append(1)
                if len(calls) == 2:     # passed preflight; changes just before its link
                    os.utime(self.loose, ns=(self.OLD + 99, self.OLD + 99))
            return real(group, key, members, *rest)

        with mock.patch.object(duplicates_apply, 'check_copy', touch_loose_first):
            outcome = duplicates_apply.apply(self.reviewed)
        reasons = {item.path: item.reason for item in outcome['refused']}
        self.assertEqual(reasons[str(self.loose)], 'changed since the scan')
        self.assertNotEqual(os.lstat(self.loose).st_ino, os.lstat(self.keeper).st_ino)
        self.assertEqual(outcome['linked'], 3)
        self.assertEqual(len(calls), 2)
        self.assertEqual(outcome['plan']['link_copies'], 4)

    def test_write_bits_only_difference_is_linked_and_mode_differences_refused(self):
        os.chmod(self.loose, 0o640)
        report = self.scan()
        for group in report['groups']:
            group['action'] = 'link'
        plan = duplicates_apply.preflight(report)
        reasons = {item.path: (item.reason, item.detail) for item in plan['refused']}
        self.assertEqual(reasons[str(self.loose)], ('mode differs', '0640 vs 0644'))
        self.assertNotIn(str(self.pack), reasons)   # 0444 against 0644: write bits only

    def test_delete_rules_and_undo_preserve_metadata_and_aliases(self):
        git_repo(self.root, 'a/keep.bin')
        os.setxattr(self.loose, 'user.test', b'copy-specific\x00value')
        self.report = self.scan()
        for group in self.report['groups']:
            group['action'] = 'delete'
        self.changed.write_bytes(payload(2))
        self.reviewed.write_text(json.dumps(self.report))
        outcome = duplicates_apply.apply(self.reviewed)
        self.assertEqual(outcome['linked'], 0)
        self.assertEqual(outcome['deleted'], 3)
        self.assertEqual({item.reason for item in outcome['refused']},
                         {'git object store', 'tracked by git', 'container image layer',
                          'links outside the group', 'changed since the scan'})
        for path in (self.loose, self.execute, self.aliased, self.alias):
            self.assertFalse(path.exists())
        self.assertEqual(stat.S_IMODE(self.keeper.stat().st_mode), 0o644)
        self.assertEqual(self.events('keeper'), [])
        self.assertTrue(duplicates_apply.apply(self.reviewed)['nothing_left'])
        restored = duplicates_apply.undo(self.journal())
        self.assertEqual(restored['errors'], [])
        self.assertEqual(restored['restored'], 3)
        self.assertEqual(os.getxattr(self.loose, 'user.test'), b'copy-specific\x00value')
        self.assertEqual(self.execute.stat().st_mode & 0o777, 0o755)
        self.assertEqual(self.alias.stat().st_ino, self.aliased.stat().st_ino)
        self.assertEqual(self.aliased.stat().st_mtime_ns, self.OLD + 5)
        self.assertTrue(duplicates_apply.undo(self.journal())['nothing_left'])


class ResumeTests(ApplyFixture):
    def kill_at(self, function: str, call: int):
        """Patch os.<function> inside duplicates_apply to die on its Nth call."""
        real = getattr(os, function)
        calls = {'count': 0}

        def dying(*args, **kwargs):
            calls['count'] += 1
            if calls['count'] == call:
                raise Killed()
            return real(*args, **kwargs)

        return mock.patch.object(duplicates_apply.os, function, dying)

    def test_killed_between_intent_and_rename_resumes_cleanly(self):
        with self.kill_at('rename', 2), self.assertRaises(Killed):
            duplicates_apply.apply(self.reviewed)
        intents, done = self.events('intent'), self.events('done')
        self.assertEqual((len(intents), len(done)), (2, 1))
        strays = list(self.root.rglob(duplicates_apply.TEMP_PREFIX + '*'))
        self.assertEqual(len(strays), 1)
        # The path is untouched and still holds the same bytes.
        stray_intent = intents[-1]
        self.assertEqual(sha256(Path(stray_intent['paths'][0])), stray_intent['sha256'])
        outcome = duplicates_apply.apply(self.reviewed)
        self.assertEqual(outcome['run_id'], intents[0]['run'])
        self.assertEqual(outcome['removed_temps'], 1)
        self.assert_linked()
        done = self.events('done')
        self.assertEqual(len(done), 4)
        self.assertEqual(len({(item['group'], item['inode']) for item in done}), 4)

    def test_killed_after_rename_before_done_is_recorded_on_resume(self):
        real = duplicates_apply._fsync_dir
        calls = {'count': 0}

        def dying(path):
            if str(path) != str(self.journal().parent) and \
                    not str(path).endswith('runs'):
                calls['count'] += 1
                if calls['count'] == 1:
                    raise Killed()
            return real(path)

        with mock.patch.object(duplicates_apply, '_fsync_dir', dying), \
                self.assertRaises(Killed):
            duplicates_apply.apply(self.reviewed)
        self.assertEqual(len(self.events('done')), 0)
        outcome = duplicates_apply.apply(self.reviewed)
        self.assert_linked()
        done = self.events('done')
        self.assertEqual(len(done), 4)
        self.assertEqual(sum(bool(item.get('recorded_on_resume')) for item in done), 1)
        self.assertEqual(outcome['linked'], 3)

    def test_killed_between_alias_relinks_finishes_the_other_path(self):
        group = self.group_of(self.report, self.aliased)
        for other in self.report['groups']:
            other['action'] = 'link' if other is group else None
        self.reviewed.write_text(json.dumps(self.report))
        with self.kill_at('rename', 2), self.assertRaises(Killed):
            duplicates_apply.apply(self.reviewed)
        inodes = {os.lstat(self.aliased).st_ino, os.lstat(self.alias).st_ino}
        self.assertIn(os.lstat(self.keeper2).st_ino, inodes)
        self.assertEqual(len(inodes), 2)
        duplicates_apply.apply(self.reviewed)
        self.assertEqual({os.lstat(self.aliased).st_ino, os.lstat(self.alias).st_ino},
                         {os.lstat(self.keeper2).st_ino})
        self.assertEqual(list(self.root.rglob(duplicates_apply.TEMP_PREFIX + '*')), [])
        run = self.events('begin')[0]['run']
        restored = duplicates_apply.undo(self.journal(), run)
        self.assertEqual(restored['restored'], 1)
        self.assertEqual(os.lstat(self.aliased).st_ino, os.lstat(self.alias).st_ino)
        self.assertNotEqual(os.lstat(self.aliased).st_ino, os.lstat(self.keeper2).st_ino)

    def test_undo_refuses_when_free_space_is_short(self):
        outcome = duplicates_apply.apply(self.reviewed)
        with mock.patch.object(duplicates_apply, 'free_bytes', return_value=MIB), \
                self.assertRaisesRegex(FolderError, r'undo needs 8\.0 MiB free; 1\.0 MiB is free'
                                                    r'\.\nNothing was restored'):
            duplicates_apply.undo(self.journal(), outcome['run_id'])
        self.assert_linked()


class DeleteTests(ApplyFixture):
    kill_at = ResumeTests.kill_at
    def setUp(self):
        ApplyFixture.setUp(self)
        git_repo(self.root, 'a/keep.bin')
        for group in self.report['groups']:
            group['action'] = 'delete' if any(m['path'] == str(self.aliased)
                                             for m in group['members']) else None
        self.reviewed.write_text(json.dumps(self.report))

    def test_resume_before_first_and_between_alias_unlinks(self):
        for call in (1, 2):
            with self.subTest(call=call):
                with self.kill_at('unlink', call), self.assertRaises(Killed):
                    duplicates_apply.apply(self.reviewed)
                result = duplicates_apply.apply(self.reviewed)
                self.assertEqual(result['deleted'], 1)
                self.assertFalse(self.aliased.exists() or self.alias.exists())
                self.assertEqual(duplicates_apply.undo(self.journal())['errors'], [])
                self.report = self.scan()
                for group in self.report['groups']:
                    group['action'] = 'delete' if any(m['path'] == str(self.aliased)
                                                     for m in group['members']) else None
                self.changed.write_bytes(payload(2))
                self.reviewed.write_text(json.dumps(self.report))

    def test_resume_after_unlink_before_done(self):
        real = duplicates_apply.Journal.append
        def die(journal, event):
            if event['event'] == 'done':
                raise Killed()
            return real(journal, event)
        with mock.patch.object(duplicates_apply.Journal, 'append', die), self.assertRaises(Killed):
            duplicates_apply.apply(self.reviewed)
        outcome = duplicates_apply.apply(self.reviewed)
        self.assertEqual(outcome['deleted'], 0)
        self.assertEqual(len(self.events('done')), 1)
        self.assertTrue(self.events('done')[0]['recorded_on_resume'])
        self.assertEqual(duplicates_apply.undo(self.journal())['errors'], [])

    def test_undo_partially_deleted_alias(self):
        with self.kill_at('unlink', 2), self.assertRaises(Killed):
            duplicates_apply.apply(self.reviewed)
        outcome = duplicates_apply.undo(self.journal())
        self.assertEqual(outcome['errors'], [])
        self.assertEqual(self.alias.stat().st_ino, self.aliased.stat().st_ino)
        self.assertEqual(self.aliased.stat().st_ino, self.before[self.aliased].st_ino)

    def test_undo_refuses_occupied_path_and_can_retry(self):
        duplicates_apply.apply(self.reviewed)
        self.alias.write_bytes(b'new file')
        outcome = duplicates_apply.undo(self.journal())
        # Undo can encounter the occupied alias while checking a surviving
        # inode or while publishing a restored copy; both must refuse it.
        self.assertRegex(outcome['errors'][0][1],
                         r'refusing to overwrite|Existing copy changed')
        self.assertIn(str(self.alias), outcome['errors'][0][1])
        self.assertEqual(self.alias.read_bytes(), b'new file')
        self.assertFalse(self.aliased.exists())
        self.alias.unlink()
        self.assertEqual(duplicates_apply.undo(self.journal())['errors'], [])

    def test_undo_uses_another_member_when_keeper_changed(self):
        duplicates_apply.apply(self.reviewed)
        self.keeper2.write_bytes(b'changed')
        # The outside-linked copy was refused and still has the required bytes.
        outcome = duplicates_apply.undo(self.journal())
        self.assertEqual(outcome['errors'], [])
        self.assertEqual(self.aliased.read_bytes(), payload(2))

    def test_undo_refuses_when_no_member_has_the_digest(self):
        duplicates_apply.apply(self.reviewed)
        for path in (self.keeper2, self.changed, self.outside_linked):
            path.write_bytes(b'changed')
        outcome = duplicates_apply.undo(self.journal())
        self.assertIn('No surviving', outcome['errors'][0][1])
        self.assertFalse(self.aliased.exists())

    def test_undo_interruption_between_alias_publications(self):
        duplicates_apply.apply(self.reviewed)
        with self.kill_at('link', 2), self.assertRaises(Killed):
            duplicates_apply.undo(self.journal())
        outcome = duplicates_apply.undo(self.journal())
        self.assertEqual(outcome['errors'], [])
        self.assertEqual(self.alias.stat().st_ino, self.aliased.stat().st_ino)
        self.assertEqual(list(self.root.rglob('.erawan-*')), [])

    def test_git_query_failure_refuses_deletion(self):
        with mock.patch.object(duplicates.subprocess, 'run', side_effect=OSError('unavailable')):
            outcome = duplicates_apply.apply(self.reviewed)
        self.assertEqual(outcome['deleted'], 0)
        self.assertIn('cannot verify Git tracking', {r.reason for r in outcome['refused']})
        self.assertTrue(self.alias.exists())

    def test_mixed_link_delete_cli_summary_and_undo(self):
        group = self.group_of(self.report, self.pack)
        group['action'] = 'link'
        self.reviewed.write_text(json.dumps(self.report))
        import io
        output = io.StringIO()
        with mock.patch('sys.stdout', output):
            code = folder_cli.main('duplicates', ['--apply', str(self.reviewed)])
        self.assertEqual(code, 0)
        self.assertIn('Applied: 3 linked · 1 deleted', output.getvalue())
        self.assertFalse(self.alias.exists())
        self.assertEqual(self.pack.stat().st_ino, self.keeper.stat().st_ino)
        self.assertEqual(duplicates_apply.undo(self.journal())['errors'], [])
        self.assertTrue(self.alias.exists())
        self.assertNotEqual(self.pack.stat().st_ino, self.keeper.stat().st_ino)

    def test_report_digest_mismatch_never_deletes(self):
        self.group_of(self.report, self.aliased)['sha256'] = '0' * 64
        self.reviewed.write_text(json.dumps(self.report))
        result = duplicates_apply.apply(self.reviewed)
        self.assertEqual(result['deleted'], 0)
        self.assertIn('content differs from the report', {r.reason for r in result['refused']})
        self.assertTrue(self.alias.exists() and self.aliased.exists())

    def test_copy_changed_after_preflight_is_refused(self):
        def change(kind, **values):
            if kind == 'delete-copy':
                self.aliased.write_bytes(b'changed')
        result = duplicates_apply.apply(self.reviewed, on_event=change)
        self.assertEqual(result['deleted'], 0)
        self.assertTrue(self.alias.exists() and self.aliased.exists())

    def test_newly_tracked_alias_is_refused_even_with_stale_tags(self):
        git_repo(self.root, str(self.alias.relative_to(self.root)))
        outcome = duplicates_apply.apply(self.reviewed)
        self.assertEqual(outcome['deleted'], 0)
        self.assertIn('tracked by git', {r.reason for r in outcome['refused']})

    def test_delete_does_not_require_keeper_device_or_metadata_match(self):
        from types import SimpleNamespace
        group = self.group_of(self.report, self.aliased)
        key = (self.aliased.stat().st_dev, self.aliased.stat().st_ino)
        keeper = SimpleNamespace(st_dev=key[0] + 1, st_ino=self.keeper2.stat().st_ino,
                                 st_uid=9999, st_gid=9999, st_mode=0o400)
        result = duplicates_apply.check_copy(group, key, duplicates_apply._inodes(group)[key],
                                             str(self.keeper2), keeper, {}, None)
        self.assertIsInstance(result, duplicates_apply.Copy)

    def test_git_store_review_refusal_and_delete_totals(self):
        import folder_ui
        group = self.group_of(self.report, self.pack)
        # A group can contain both protections; member order must not decide
        # whether this test passes. Verify each refusal on its own as well.
        self.assertIn(duplicates.refusal(group, 'delete'),
                      ('git object store', 'tracked by git'))
        keeper = next(m for m in group['members'] if m['path'] == group['keeper'])
        for path, reason in ((self.pack, 'git object store'),
                             (self.tracked, 'tracked by git')):
            member = next(m for m in group['members'] if m['path'] == str(path))
            isolated = dict(group, members=[keeper, member])
            self.assertEqual(duplicates.refusal(isolated, 'delete'), reason)
        group['action'] = 'link'
        self.assertIsNone(duplicates.next_action(group))
        group['action'] = None
        self.assertEqual(duplicates.marked_totals(self.report)['delete']['copies'], 3)
        self.assertTrue(any('delete' in line for line in folder_ui._marked_lines(self.report)))

    def test_undo_partial_alias_needs_no_content_space(self):
        with self.kill_at('unlink', 2), self.assertRaises(Killed):
            duplicates_apply.apply(self.reviewed)
        with mock.patch.object(duplicates_apply, 'free_bytes', return_value=0):
            self.assertEqual(duplicates_apply.undo_preview(self.journal())['needs'], 0)
            self.assertEqual(duplicates_apply.undo(self.journal())['errors'], [])

    def test_dry_run_counts_deletes_and_does_not_write(self):
        import io
        output = io.StringIO()
        with mock.patch('sys.stdout', output):
            code = folder_cli.main('duplicates', ['--apply', str(self.reviewed), '--dry-run'])
        self.assertEqual(code, 0)
        self.assertIn('Will delete     1 copies', output.getvalue())
        self.assertFalse(self.journal().exists())
        self.assertTrue(self.alias.exists())


class ApplyCliTests(ApplyFixture):
    def run_cli(self, *argv) -> tuple[int, str, str]:
        import io
        out, err = io.StringIO(), io.StringIO()
        with mock.patch('sys.stdout', out), mock.patch('sys.stderr', err):
            code = folder_cli.main('duplicates', list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_version_1_and_unmarked_reports_are_refused(self):
        old = dict(self.report, version=1)
        path = self.base / 'old.json'
        path.write_text(json.dumps(old))
        code, _, err = self.run_cli('--apply', str(path))
        self.assertEqual(code, 1)
        self.assertIn('this report has no actions (version 1)', err)
        self.assertIn('Mark groups in the review with a or L', err)
        for group in self.report['groups']:
            group['action'] = None
        path.write_text(json.dumps(self.report))
        code, _, err = self.run_cli('--apply', str(path))
        self.assertEqual(code, 1)
        self.assertIn('Mark groups in the review', err)

    def test_dry_run_prints_the_plan_and_writes_nothing(self):
        code, out, _ = self.run_cli('--apply', str(self.reviewed), '--dry-run')
        self.assertEqual(code, 0)
        self.assertIn('Duplicate apply · dry run', out)
        self.assertIn('Will link       4 copies', out)
        self.assertIn('execute bit differs', out)
        self.assertIn('Dry run: nothing was changed.', out)
        self.assertFalse(self.journal().exists())
        self.assertEqual(os.lstat(self.loose).st_ino, self.before[self.loose].st_ino)

    def test_apply_summary_and_rerun_and_undo_commands(self):
        code, out, _ = self.run_cli('--apply', str(self.reviewed))
        self.assertEqual(code, 0)
        self.assertIn('Applied: 4 linked · 0 deleted · 4 refused', out)
        self.assertIn('Linked files are read-only.', out)
        run = self.events('begin')[0]['run']
        self.assertIn(f'--undo {self.journal()} --run {run}', out)
        code, out, _ = self.run_cli('--apply', str(self.reviewed))
        self.assertIn('Nothing left to do: all 4 applied copies are', out)
        code, out, _ = self.run_cli('--undo', str(self.journal()), '--run', run)
        self.assertEqual(code, 0)
        self.assertIn('✓ 4 copies are separate files again', out)

    def test_option_combinations_are_checked(self):
        with mock.patch('sys.stderr'):
            for argv in (['--apply', 'x', '--undo', 'y'], ['--apply', 'x', str(self.root)],
                         ['--dry-run', str(self.root)], ['--apply', 'x', '--run', 'r']):
                with self.assertRaises(SystemExit):
                    folder_cli.main('duplicates', argv)


if __name__ == '__main__':
    unittest.main()
