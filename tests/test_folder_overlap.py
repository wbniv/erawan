"""Folder comparison and keeper merge safety checks."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import folder_overlap  # noqa: E402
import folder_merge  # noqa: E402
import folder_ui  # noqa: E402
import s3_conditional  # noqa: E402


class FolderOverlapTests(unittest.TestCase):
    def test_remote_listing_subsecond_time_matches_whole_second_stat(self):
        listed = '2026-10-14T23:36:58.873000000Z'
        stated = '2026-10-14T23:36:58.000000000Z'
        self.assertTrue(folder_overlap.same_remote_modtime(listed, stated))
        self.assertFalse(folder_overlap.same_remote_modtime(
            listed, '2026-10-14T23:36:59.000000000Z'))
        self.assertFalse(folder_overlap.same_remote_modtime(
            listed, '2026-10-14T23:36:58.500000000Z'))

    def test_conditional_object_store_uses_no_clobber_and_version_bound_delete(self):
        config = b'[archive]\ntype = s3\nprovider = AWS\nregion = us-east-2\naccess_key_id = key\nsecret_access_key = private-secret\n'
        calls = []

        def run(command, **kwargs):
            calls.append((command, kwargs))
            if command[:3] == ['rclone', 'config', 'show']:
                return subprocess.CompletedProcess(command, 0, config, b'')
            if 'put-object' in command and len([c for c, _ in calls if 'put-object' in c]) == 2:
                return subprocess.CompletedProcess(command, 255, b'', b'PreconditionFailed: 412')
            return subprocess.CompletedProcess(command, 0, b'{}', b'')

        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
                s3_conditional.subprocess, 'run', side_effect=run):
            staged = Path(directory) / 'file'
            staged.write_bytes(b'one')
            store = s3_conditional.ConditionalStore('archive:bucket/keep')
            self.assertTrue(store.put_new('folder/file', staged))
            self.assertFalse(store.put_new('folder/file', staged))
            store.delete_version('folder/file', 'version-1')
        put = next(command for command, _ in calls if 'put-object' in command)
        delete = next(command for command, _ in calls if 'delete-object' in command)
        self.assertEqual(put[put.index('--if-none-match') + 1], '*')
        self.assertEqual(delete[delete.index('--version-id') + 1], 'version-1')
        self.assertNotIn('--if-match', delete)
        self.assertNotIn('private-secret', repr([command for command, _ in calls]))
        self.assertEqual(calls[-1][1]['env']['AWS_SECRET_ACCESS_KEY'], 'private-secret')

    def test_remote_keep_upload_rehashes_and_rejects_changed_retained_object(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            (source / 'a.txt').write_bytes(b'original')
            inventory = folder_overlap.inventory_local(str(source))
            keep = folder_overlap.Inventory('archive:bucket/keep', {})
            plan = folder_merge.build_plan([keep, inventory])

            class Store:
                def __init__(self, _):
                    pass

                def put_new(self, relative, staged):
                    self.assertion = (relative, staged.read_bytes())
                    return True

            with mock.patch.object(folder_merge, 'ConditionalStore', Store), mock.patch.object(
                    folder_merge, '_verified_any_target', return_value=False):
                result = folder_merge.apply_plan([keep, inventory], plan,
                                                 journal_path=root / 'journal.json')
            self.assertEqual(result['copied'], 1)
            self.assertEqual(result['verified'], 0)
            self.assertIn('failed full verification', result['blockers'][0][2])
            self.assertEqual((source / 'a.txt').read_bytes(), b'original')

    def test_remote_keep_upload_succeeds_only_after_complete_readback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            (source / 'a.txt').write_bytes(b'original')
            inventory = folder_overlap.inventory_local(str(source))
            keep = folder_overlap.Inventory('archive:bucket/keep', {})
            plan = folder_merge.build_plan([keep, inventory])
            published = []

            class Store:
                def __init__(self, _):
                    pass

                def put_new(self, relative, staged):
                    published.append((relative, staged.read_bytes()))
                    return True

            with mock.patch.object(folder_merge, 'ConditionalStore', Store), mock.patch.object(
                    folder_merge, '_verified_any_target', side_effect=[False, True]):
                result = folder_merge.apply_plan([keep, inventory], plan,
                                                 journal_path=root / 'journal.json')
            self.assertEqual(result['blockers'], [])
            self.assertEqual((result['copied'], result['verified']), (1, 1))
            self.assertEqual(published, [('a.txt', b'original')])
            self.assertEqual(list(root.glob('stage-*')), [])

    def test_remote_keep_rejects_source_changed_after_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            path = source / 'a.txt'
            path.write_bytes(b'original')
            inventory = folder_overlap.inventory_local(str(source))
            path.write_bytes(b'changed!')
            with self.assertRaisesRegex(folder_overlap.FolderError,
                                        'Local source changed before upload'):
                folder_merge._stage_source(inventory, inventory.entries['a.txt'], root)
            self.assertEqual(list(root.glob('object-*')), [])

    def test_object_store_aliases_cannot_merge_overlapping_prefixes(self):
        class Store:
            provider = 'aws'
            bucket = 'photos'
            endpoint = ''

            def __init__(self, root):
                self.prefix = 'archive/' if root.startswith('keep:') else 'archive/old/'

        inventories = [folder_overlap.Inventory('keep:photos/archive', {}),
                       folder_overlap.Inventory('alias:photos/archive/old', {})]
        with mock.patch.object(folder_merge, 'ConditionalStore', Store), \
                mock.patch.object(folder_merge, 'remote_metadata',
                                  return_value={'type': 's3', 'provider': 'AWS'}):
            with self.assertRaisesRegex(folder_overlap.FolderError, 'overlap'):
                folder_merge._check_object_store_aliases(Store(inventories[0].root),
                                                           inventories)

    def test_remote_delete_rechecks_current_version_before_removing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep = root / 'keep'
            keep.mkdir()
            (keep / 'a.txt').write_bytes(b'bytes')
            source = folder_overlap.Inventory('archive:bucket/source', {
                'a.txt': folder_overlap.Entry('a.txt', 'file', 5,
                                              sha256=folder_merge.hashlib.sha256(b'bytes').hexdigest())})
            local = folder_overlap.inventory_local(str(keep))
            journal = {'roots': [str(keep), source.root], 'events': [],
                       'remote_manifests': {'1': {'a.txt': {
                           'entry': folder_merge.asdict(source.entries['a.txt']),
                           'target': 'a.txt', 'version': 'old', 'etag': '"etag"'}}}}

            class Store:
                def head(self, relative, version=None):
                    return {'ETag': '"etag"', 'VersionId': 'new' if version is None else 'old'}

                def delete_version(self, *args):
                    self.deleted = True

            store = Store()
            with mock.patch.object(folder_merge, '_version_bytes_match', return_value=True):
                with self.assertRaisesRegex(folder_overlap.FolderError, 'newer source version'):
                    folder_merge._run_remote_manifest(root / 'journal.json', journal, 1, store)
            self.assertFalse(hasattr(store, 'deleted'))
            self.assertEqual(journal['events'], [])

    def test_remote_delete_records_intent_and_recovers_after_interruption(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep = root / 'keep'
            keep.mkdir()
            (keep / 'a.txt').write_bytes(b'bytes')
            entry = folder_overlap.Entry('a.txt', 'file', 5,
                sha256=folder_merge.hashlib.sha256(b'bytes').hexdigest())
            journal = {'roots': [str(keep), 'archive:bucket/source'], 'events': [],
                       'remote_manifests': {'1': {'a.txt': {
                           'entry': folder_merge.asdict(entry), 'target': 'a.txt',
                           'version': 'v1', 'etag': '"etag"'}}}}
            path = root / 'journal.json'
            folder_merge._write_journal(path, journal)

            class Store:
                removed = False
                provider = 'aws'

                def __init__(self, root=None):
                    pass

                def versioning_enabled(self):
                    return True

                def head(self, relative, version=None):
                    if self.removed:
                        raise folder_overlap.FolderError('head-object: object missing')
                    return {'ETag': '"etag"', 'VersionId': 'v1'}

                def delete_version(self, relative, version):
                    self.removed = True

            store = Store()
            original = folder_merge._write_journal

            def interrupt_after_delete(filename, data):
                if data['events'][-1]['action'] == 'deleted-version':
                    raise InterruptedError('after exact version deletion')
                original(filename, data)

            with mock.patch.object(folder_merge, '_version_bytes_match', return_value=True), \
                    mock.patch.object(folder_merge, '_write_journal',
                                      side_effect=interrupt_after_delete):
                with self.assertRaises(InterruptedError):
                    folder_merge._run_remote_manifest(path, journal, 1, store)
            self.assertTrue(store.removed)
            saved = json.loads(path.read_text())
            self.assertEqual(saved['events'][-1]['action'], 'deleting-version')
            with mock.patch.object(folder_merge, 'ConditionalStore', return_value=store):
                outcome = folder_merge.recover_removed_roots(path)
            self.assertEqual(outcome['remote_recovered'], {1: 1})
            self.assertTrue(json.loads(path.read_text())['events'][-1]['recovered'])

    def test_remote_delete_reports_older_version_reappearing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep = root / 'keep'
            keep.mkdir()
            (keep / 'a.txt').write_bytes(b'bytes')
            entry = folder_overlap.Entry('a.txt', 'file', 5,
                sha256=folder_merge.hashlib.sha256(b'bytes').hexdigest())
            journal = {'roots': [str(keep), 'archive:bucket/source'], 'events': [],
                       'remote_manifests': {'1': {'a.txt': {
                           'entry': folder_merge.asdict(entry), 'target': 'a.txt',
                           'version': 'current', 'etag': '"etag"'}}}}

            class Store:
                removed = False

                def head(self, relative, version=None):
                    return {'ETag': '"etag"',
                            'VersionId': 'older' if self.removed else 'current'}

                def delete_version(self, relative, version):
                    self.removed = True

            store = Store()
            with mock.patch.object(folder_merge, '_version_bytes_match', return_value=True):
                with self.assertRaisesRegex(folder_overlap.FolderError,
                                            'source key remains'):
                    folder_merge._run_remote_manifest(root / 'journal.json', journal,
                                                      1, store)
            self.assertTrue(store.removed)
            self.assertEqual(journal['events'][-1]['action'], 'deleted-version')

    def test_streamed_json_preserves_unusual_paths(self):
        names = ['a space.txt', 'literal%20.txt', 'tab\tname', 'line\nname', 'café']
        value = [{'Path': name, 'Size': 1, 'IsDir': False} for name in names]
        payload = json.dumps(value, ensure_ascii=False).encode()

        class TinyStream(io.BytesIO):
            def read(self, amount=-1):
                return super().read(min(amount, 3))

        self.assertEqual([item['Path'] for item in folder_overlap.iter_json_array(
            TinyStream(payload))], names)

    def test_comparison_proves_equality_and_tracks_directional_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second = root / 'A', root / 'B'
            first.mkdir()
            second.mkdir()
            (first / 'same.txt').write_text('same bytes')
            (second / 'same.txt').write_text('same bytes')
            (first / 'moved.txt').write_text('moved content')
            (second / 'renamed.txt').write_text('moved content')
            (first / 'conflict.txt').write_text('AAAA')
            (second / 'conflict.txt').write_text('BBBB')
            _, report = folder_overlap.scan([str(first), str(second)])
            status = {row['path']: row['status'] for row in report['rows']}
            self.assertEqual(status['same.txt'], 'identical')
            self.assertEqual(status['conflict.txt'], 'content-conflict')
            self.assertEqual(report['coverage'][0]['covered_files'], 2)
            self.assertEqual(report['coverage'][1]['covered_files'], 2)
            self.assertEqual(report['rows'][0]['sha256'].keys(), {'0', '1'})

    def test_plan_is_read_only_and_apply_keeps_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'keep', root / 'source'
            keep.mkdir()
            source.mkdir()
            (keep / 'existing.txt').write_text('keeper')
            (source / 'existing.txt').write_text('different')
            (source / 'new').mkdir()
            (source / 'new' / 'photo.txt').write_text('new photo')
            journal = root / 'journal.json'
            inventories, plan = folder_merge.plan_from_roots(str(keep), [str(source)])
            self.assertFalse((keep / 'new').exists())
            self.assertFalse(journal.exists())
            self.assertEqual(plan['conflicts'], 1)
            outcome = folder_merge.apply_plan(inventories, plan, journal_path=journal)
            self.assertEqual((keep / 'existing.txt').read_text(), 'keeper')
            self.assertEqual((keep / 'new' / 'photo.txt').read_text(), 'new photo')
            self.assertEqual((source / 'new' / 'photo.txt').read_text(), 'new photo')
            self.assertEqual(outcome['copied'], 1)
            self.assertTrue(outcome['blockers'])
            self.assertTrue(journal.exists())

    def test_identical_sources_share_one_missing_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, a, b = [root / name for name in ('keep', 'a', 'b')]
            for path in (keep, a, b):
                path.mkdir()
            (a / 'same.txt').write_text('content')
            (b / 'same.txt').write_text('content')
            inventories, plan = folder_merge.plan_from_roots(str(keep), [str(a), str(b)])
            self.assertEqual([item['status'] for item in plan['actions']], ['new', 'shared'])
            self.assertEqual(plan['sources'][1]['already_covered_files'], 0)
            outcome = folder_merge.apply_plan(inventories, plan,
                                              journal_path=root / 'journal.json')
            self.assertEqual(outcome['copied'], 1)
            self.assertEqual(outcome['verified'], 2)
            self.assertEqual((keep / 'same.txt').read_text(), 'content')

    def test_nested_merge_roots_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'child').mkdir()
            with self.assertRaisesRegex(folder_overlap.FolderError, 'Nested'):
                folder_merge.plan_from_roots(str(root), [str(root / 'child')])

    def test_verified_nested_local_source_can_be_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'keep', root / 'source'
            keep.mkdir()
            (source / 'nested').mkdir(parents=True)
            (source / 'nested' / 'photo.txt').write_text('retained content')
            inventories, plan = folder_merge.plan_from_roots(str(keep), [str(source)])
            result = folder_merge.apply_plan(
                inventories, plan, journal_path=root / 'journal.json',
                delete_sources=True, accept_metadata_loss=True)
            self.assertEqual(result['blockers'], [])
            self.assertFalse(source.exists())
            self.assertEqual((keep / 'nested' / 'photo.txt').read_text(),
                             'retained content')

    def test_cli_and_repeatable_wizard(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'keep', root / 'source'
            keep.mkdir()
            source.mkdir()
            (source / 'file.txt').write_text('hello')
            command = BIN / 'erawan'
            compare = subprocess.run([str(command), 'directories', 'compare', str(keep), str(source),
                                      '--text', '--json', str(root / 'compare.json')],
                                     capture_output=True, text=True, check=False)
            self.assertEqual(compare.returncode, 0, compare.stderr)
            self.assertTrue((root / 'compare.json').exists())
            bad_report = keep / 'report.json'
            rejected = subprocess.run([str(command), 'directories', 'compare', str(keep), str(source),
                                       '--text', '--json', str(bad_report)],
                                      capture_output=True, text=True, check=False)
            self.assertEqual(rejected.returncode, 1)
            self.assertFalse(bad_report.exists())
            wizard = subprocess.run([str(command), 'wizard', '--workflow', 'consolidate',
                                     '--root', str(keep), '--root', str(source),
                                     '--keep', str(keep)], input='', capture_output=True,
                                    text=True, check=False)
            self.assertEqual(wizard.returncode, 0, wizard.stderr)
            self.assertIn('merge', wizard.stdout)
            self.assertIn('directories compare', wizard.stdout)
            self.assertIn('Read-only comparison and consolidation plan', wizard.stdout)
            self.assertIn('directories report', wizard.stdout)
            self.assertIn('--format html', wizard.stdout)
            self.assertIn('--format json', wizard.stdout)
            self.assertNotIn('Task equivalents', wizard.stdout)

    def test_remote_from_is_streamed_into_local_keep_and_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep = root / 'keep'
            keep.mkdir()
            tool_dir = root / 'tools'
            tool_dir.mkdir()
            fake = tool_dir / 'rclone'
            fake.write_text('''#!/usr/bin/env python3
import json
import sys
arguments = sys.argv[1:]
record = {"Path": "remote.txt", "Size": 12, "IsDir": False,
          "ModTime": "2026-10-13T00:00:00Z", "ID": "stable-version"}
if arguments[0] == "lsjson":
    print(json.dumps(record if "--stat" in arguments else [record]))
elif arguments[0] == "cat":
    sys.stdout.buffer.write(b"remote bytes")
else:
    raise SystemExit(2)
''')
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {'PATH': str(tool_dir) + os.pathsep +
                                               os.environ['PATH']}):
                inventories, plan = folder_merge.plan_from_roots(
                    str(keep), ['fake:bucket/prefix'])
                result = folder_merge.apply_plan(inventories, plan,
                                                 journal_path=root / 'journal.json')
            self.assertEqual(result['blockers'], [])
            self.assertEqual((keep / 'remote.txt').read_bytes(), b'remote bytes')

    def test_explicit_conflict_resolution_keeps_both_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'keep', root / 'source'
            keep.mkdir()
            source.mkdir()
            (keep / 'same-name.txt').write_text('keeper')
            (source / 'same-name.txt').write_text('incoming')
            records = [{'source': 1, 'path': 'same-name.txt',
                        'target': 'incoming-copy.txt'}]
            inventories, plan = folder_merge.plan_from_roots(
                str(keep), [str(source)], records)
            self.assertEqual(plan['conflicts'], 0)
            self.assertEqual(plan['sources'][0]['counts']['resolved'], 1)
            result = folder_merge.apply_plan(
                inventories, plan, journal_path=root / 'journal.json',
                delete_sources=True, accept_metadata_loss=True)
            self.assertEqual(result['blockers'], [])
            self.assertEqual((keep / 'same-name.txt').read_text(), 'keeper')
            self.assertEqual((keep / 'incoming-copy.txt').read_text(), 'incoming')
            self.assertFalse(source.exists())

    def test_directory_type_conflict_moves_entire_subtree(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'keep', root / 'source'
            (keep / 'albums').mkdir(parents=True)
            (keep / 'albums' / '2024').write_text('original file')
            (source / 'albums' / '2024').mkdir(parents=True)
            (source / 'albums' / '2024' / 'a.jpg').write_bytes(b'photo')
            resolutions = [{'source': 1, 'path': 'albums/2024',
                            'target': 'albums/2024-from-card'}]
            inventories, plan = folder_merge.plan_from_roots(
                str(keep), [str(source)], resolutions)
            self.assertEqual(plan['conflicts'], 0)
            outcome = folder_merge.apply_plan(inventories, plan,
                                              journal_path=root / 'journal.json')
            self.assertEqual(outcome['blockers'], [])
            self.assertEqual((keep / 'albums' / '2024').read_text(), 'original file')
            self.assertEqual((keep / 'albums' / '2024-from-card' / 'a.jpg').read_bytes(),
                             b'photo')

    def test_directory_resolution_rejects_casefolded_and_ancestor_collisions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'keep', root / 'source'
            (keep / 'albums').mkdir(parents=True)
            (keep / 'albums' / '2024').write_text('file')
            (keep / 'albums' / '2024-FROM-CARD').mkdir()
            (source / 'albums' / '2024').mkdir(parents=True)
            (source / 'albums' / '2024' / 'a.jpg').write_bytes(b'a')
            with self.assertRaisesRegex(folder_overlap.FolderError, 'collides'):
                folder_merge.plan_from_roots(str(keep), [str(source)], [
                    {'source': 1, 'path': 'albums/2024',
                     'target': 'albums/2024-from-card'}])
            with self.assertRaisesRegex(folder_overlap.FolderError, 'non-directory ancestor'):
                folder_merge.plan_from_roots(str(keep), [str(source)], [
                    {'source': 1, 'path': 'albums/2024',
                     'target': 'albums/2024/alternate'}])

    def test_root_recovery_rejects_changed_retained_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep = root / 'keep'
            keep.mkdir()
            (keep / 'file.txt').write_bytes(b'changed')
            journal_path = root / 'journal.json'
            entry = folder_overlap.Entry('file.txt', 'file', 8,
                sha256=folder_merge.hashlib.sha256(b'original').hexdigest())
            folder_merge._write_journal(journal_path, {
                'roots': [str(keep), str(root / 'removed')],
                'events': [{'action': 'deleted', 'source': 1, 'path': 'file.txt'},
                           {'action': 'root-removal-intent', 'source': 1}],
                'manifests': {'1': {'file.txt': {'entry': folder_merge.asdict(entry),
                                               'target': 'file.txt'}}}})
            with self.assertRaisesRegex(folder_overlap.FolderError, 'Retained content changed'):
                folder_merge.recover_removed_roots(journal_path)
            self.assertEqual(json.loads(journal_path.read_text())['events'][-1]['action'],
                             'root-removal-intent')

    def test_recover_after_root_removed_before_completion_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'keep', root / 'source'
            keep.mkdir()
            source.mkdir()
            (source / 'file.txt').write_text('verified bytes')
            journal = root / 'journal.json'
            inventories, plan = folder_merge.plan_from_roots(str(keep), [str(source)])
            original_write = folder_merge._write_journal

            def interrupt_last_record(path, data):
                if data.get('events') and data['events'][-1]['action'] == 'deleted-root':
                    raise InterruptedError('after root removal')
                return original_write(path, data)

            with mock.patch.object(folder_merge, '_write_journal',
                                   side_effect=interrupt_last_record):
                with self.assertRaises(InterruptedError):
                    folder_merge.apply_plan(inventories, plan, journal_path=journal,
                                            delete_sources=True, accept_metadata_loss=True)
            self.assertFalse(source.exists())
            recovered = subprocess.run([str(BIN / 'erawan'), 'directories', 'consolidate',
                                        '--recover-journal', str(journal)],
                                       capture_output=True, text=True)
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertIn('FROM indexes: [1]', recovered.stdout)
            self.assertEqual(folder_merge.recover_removed_roots(journal)['recovered'], [])

    def test_keeper_verification_rejects_symlinked_ancestor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source, outside = [root / name for name in ('keep', 'source', 'outside')]
            for path in (keep, source, outside):
                path.mkdir()
            (source / 'nested').mkdir()
            (source / 'nested' / 'item.txt').write_text('same')
            (outside / 'item.txt').write_text('same')
            (keep / 'nested').symlink_to(outside, target_is_directory=True)
            inv = folder_overlap.inventory_local(str(source))
            self.assertFalse(folder_merge._verified_target(
                str(keep), 'nested/item.txt', inv, inv.entries['nested/item.txt']))

    def test_local_source_deletion_resumes_from_journal_after_interruption(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'keep', root / 'source'
            keep.mkdir()
            source.mkdir()
            for name in ('a.txt', 'b.txt'):
                (source / name).write_text(name)
            journal = root / 'journal.json'
            inventories, plan = folder_merge.plan_from_roots(str(keep), [str(source)])
            folder_merge.apply_plan(inventories, plan, journal_path=journal)
            inventories, plan = folder_merge.plan_from_roots(str(keep), [str(source)])
            original_unlink = folder_merge.os.unlink

            def interrupted_unlink(path, *args, **kwargs):
                if path == 'b.txt' and kwargs.get('dir_fd') is not None:
                    raise InterruptedError('simulated interruption')
                return original_unlink(path, *args, **kwargs)

            with mock.patch.object(folder_merge.os, 'unlink', side_effect=interrupted_unlink):
                with self.assertRaises(InterruptedError):
                    folder_merge.apply_plan(inventories, plan, journal_path=journal,
                                            delete_sources=True, accept_metadata_loss=True)
            self.assertFalse((source / 'a.txt').exists())
            self.assertTrue((source / 'b.txt').exists())
            inventories, plan = folder_merge.plan_from_roots(str(keep), [str(source)])
            result = folder_merge.apply_plan(inventories, plan, journal_path=journal,
                                             delete_sources=True, accept_metadata_loss=True)
            self.assertEqual(result['blockers'], [])
            self.assertFalse(source.exists())

    def test_comparison_detail_opens_complete_hash_and_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a, b = root / 'a', root / 'b'
            a.mkdir()
            b.mkdir()
            (a / 'same.txt').write_text('verified')
            (b / 'same.txt').write_text('verified')
            _, report = folder_overlap.scan([str(a), str(b)])

            class Screen:
                keys = iter((10, 27))

                def timeout(self, _):
                    pass

                def getmaxyx(self):
                    return 24, 100

                def erase(self):
                    pass

                def refresh(self):
                    pass

                def getch(self):
                    return next(self.keys)

            shown = []
            with mock.patch.object(folder_ui, 'draw'), mock.patch.object(
                    folder_ui, '_show_rows', side_effect=lambda _, __, rows: shown.extend(rows)):
                folder_ui._show_compare_paths(Screen(), report)
            self.assertIn(str(a / 'same.txt'), '\n'.join(shown))
            self.assertIn(report['rows'][0]['sha256']['0'], '\n'.join(shown))


FAKE_DRIVE_RCLONE = '''#!/usr/bin/env python3
"""A read-only Google Drive remote: lists, stats and reads; any other verb fails."""
import json
import os
import sys
arguments = sys.argv[1:]
with open(os.environ['FAKE_LOG'], 'a') as log:
    log.write(json.dumps(arguments) + '\\n')
records = json.load(open(os.environ['FAKE_LISTING']))
if arguments[:2] == ['config', 'show']:
    print(f'[{arguments[2]}]\\ntype = drive\\nscope = drive.readonly')
elif arguments[0] == 'lsjson':
    shown = [r for r in records
             if not (r.get('shortcut') and '--drive-skip-shortcuts' in arguments)]
    if '--stat' in arguments:
        match = next(r for r in shown if arguments[-1].endswith('/' + r['Path']))
        print(json.dumps(match))
    else:
        print(json.dumps(shown))
elif arguments[0] == 'cat':
    match = next(r for r in records if arguments[-1].endswith('/' + r['Path']))
    sys.stdout.write(match['content'])
else:
    sys.stderr.write('insufficientPermissions\\n')
    raise SystemExit(3)
'''


def drive_record(path, content=None, *, size=None, shortcut=False, directory=False):
    record = {'Path': path, 'IsDir': directory, 'ModTime': '2026-12-06T00:00:00Z',
              'ID': 'id-' + path, 'Size': 0 if directory else len(content or '')}
    if size is not None:
        record['Size'] = size
    if content is not None:
        record['content'] = content
    if shortcut:
        record['shortcut'] = True
    return record


class DriveRootTests(unittest.TestCase):
    """Drive roots in directories compare and consolidate (2026-12-06 live run)."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        tools = self.root / 'tools'
        tools.mkdir()
        fake = tools / 'rclone'
        fake.write_text(FAKE_DRIVE_RCLONE)
        fake.chmod(0o755)
        self.listing = self.root / 'listing.json'
        self.log = self.root / 'rclone.log'
        self.log.write_text('')
        patcher = mock.patch.dict(os.environ, {
            'PATH': str(tools) + os.pathsep + os.environ['PATH'],
            'FAKE_LISTING': str(self.listing), 'FAKE_LOG': str(self.log)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.directory.cleanup)

    def serve(self, *records):
        self.listing.write_text(json.dumps(list(records)))

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def assert_read_only(self):
        verbs = {call[0] if call[0] != 'config' else ' '.join(call[:2]) for call in self.calls()}
        self.assertLessEqual(verbs, {'lsjson', 'cat', 'config show'})

    def test_drive_root_skips_shortcuts_so_nothing_outside_is_read(self):
        self.serve(drive_record('hello.txt', 'hello drive\n'),
                   drive_record('link-to-outside', 'outside the fixture\n', shortcut=True))
        inv = folder_overlap.inventory('drv:erawan-fixture')
        self.assertEqual(sorted(inv.entries), ['hello.txt'])
        listing = next(call for call in self.calls() if call[0] == 'lsjson')
        self.assertIn('--drive-skip-shortcuts', listing)

    def test_drive_repeated_name_is_refused_with_a_drive_message(self):
        self.serve(drive_record('dupes/same.txt', 'first copy, different content\n'),
                   drive_record('dupes/same.txt', 'second one\n'))
        with self.assertRaisesRegex(folder_overlap.FolderError,
                                    "several files named 'dupes/same.txt'; rename them"):
            folder_overlap.inventory('drv:erawan-fixture')

    def test_drive_google_document_is_refused_with_a_drive_message(self):
        self.serve(drive_record('docs/Budget.xlsx', size=-1))
        with self.assertRaisesRegex(folder_overlap.FolderError,
                                    "'docs/Budget.xlsx' is a Google document.*--drive-docs export"):
            folder_overlap.inventory('drv:erawan-fixture')

    def test_drive_from_into_local_keep_copies_and_verifies(self):
        keep = self.root / 'keep'
        keep.mkdir()
        self.serve(drive_record('hello.txt', 'hello drive\n'),
                   drive_record('link-to-outside', 'outside the fixture\n', shortcut=True))
        inventories, plan = folder_merge.plan_from_roots(str(keep), ['drv:erawan-fixture'])
        result = folder_merge.apply_plan(inventories, plan, journal_path=self.root / 'j.json')
        self.assertEqual(result['blockers'], [])
        self.assertEqual(sorted(p.name for p in keep.iterdir()), ['hello.txt'])
        self.assertEqual((keep / 'hello.txt').read_text(), 'hello drive\n')
        self.assert_read_only()

    def test_drive_from_removal_is_refused_before_any_copy(self):
        keep = self.root / 'keep'
        keep.mkdir()
        self.serve(drive_record('hello.txt', 'hello drive\n'))
        inventories, plan = folder_merge.plan_from_roots(str(keep), ['drv:erawan-fixture'])
        with self.assertRaisesRegex(folder_overlap.FolderError,
                                    'Google Drive FROM is never removed'):
            folder_merge.apply_plan(inventories, plan, journal_path=self.root / 'j.json',
                                    delete_sources=True, accept_metadata_loss=True)
        self.assertEqual(list(keep.iterdir()), [])
        self.assertFalse((self.root / 'j.json').exists())
        self.assert_read_only()

    def test_drive_keep_is_blocked_in_the_plan_and_refused_on_apply(self):
        source = self.root / 'source'
        source.mkdir()
        (source / 'new.txt').write_text('local only\n')
        self.serve(drive_record('hello.txt', 'hello drive\n'))
        inventories, plan = folder_merge.plan_from_roots('drv:erawan-fixture/keep',
                                                         [str(source)])
        self.assertFalse(plan['apply_supported'])
        self.assertEqual(plan['remote_keep_blocker'], folder_merge.DRIVE_KEEP_BLOCKER)
        with self.assertRaisesRegex(folder_overlap.FolderError, 'Google Drive cannot be a KEEP'):
            folder_merge.apply_plan(inventories, plan, journal_path=self.root / 'j.json')
        self.assertFalse((self.root / 'j.json').exists())
        self.assert_read_only()


if __name__ == '__main__':
    unittest.main()
