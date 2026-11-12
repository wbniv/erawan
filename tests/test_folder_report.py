"""Outcome report evidence and presentation checks for directory consolidation."""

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
import folder_merge  # noqa: E402
import folder_report  # noqa: E402
from folder_overlap import FolderError, Inventory, inventory_local  # noqa: E402


class DirectoryReportTests(unittest.TestCase):
    def test_multi_source_partial_report_has_auditable_counts_and_escaped_html(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, first, second = (root / name for name in ('keep', 'first', 'second'))
            for path in (keep, first, second):
                path.mkdir()
            (keep / 'old.txt').write_text('old')
            (first / 'old.txt').write_text('old')
            (first / 'new.txt').write_text('new')
            (second / 'new.txt').write_text('new')
            dangerous = 'evil<svg onload=alert(1)>.txt'
            (keep / dangerous).write_text('retained')
            (second / dangerous).write_text('incoming')
            journal = root / 'journal.json'
            inventories, plan = folder_merge.plan_from_roots(str(keep),
                                                               [str(first), str(second)])
            outcome = folder_merge.apply_plan(inventories, plan, journal_path=journal)
            self.assertEqual(len(outcome['blockers']), 1)
            report = folder_report.load_report(journal)
            self.assertEqual(report['status'], 'partial')
            self.assertEqual(report['run_id'], outcome['run_id'])
            self.assertEqual(report['summary']['planned_entries'], 4)
            self.assertEqual(report['summary']['copied_entries'], 1)
            self.assertEqual(report['summary']['verified_entries'], 3)
            self.assertEqual(report['summary']['blocked_entries'], 1)
            self.assertEqual(report['summary']['shared_entries'], 1)
            self.assertEqual(report['sources'][1]['removal'], 'retained_by_choice')
            self.assertEqual({entry['outcome'] for entry in report['entries']},
                             {'copied_and_verified', 'preexisting_and_verified',
                              'shared_and_verified', 'blocked'})
            html_path, _ = folder_report.write_report(journal, format='html')
            json_path, _ = folder_report.write_report(journal, format='json')
            self.assertEqual(os.stat(html_path).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(json_path).st_mode & 0o777, 0o600)
            html = html_path.read_text()
            self.assertIn(f'FROM 1: <code>{first}</code></th></tr><tr><td>2</td>', html)
            self.assertIn(f'FROM 2: <code>{second}</code></th></tr><tr><td>2</td>', html)
            self.assertIn('evil&lt;svg onload=alert(1)&gt;.txt', html)
            self.assertNotIn('evil<svg onload=alert(1)>.txt', html)
            self.assertEqual(json.loads(json_path.read_text())['summary']['verified_entries'], 3)
            with self.assertRaisesRegex(FolderError, 'already exists'):
                folder_report.write_report(journal, output=json_path, format='json')
            with self.assertRaisesRegex(FolderError, 'outside selected roots'):
                folder_report.write_report(journal, output=keep / 'report.json', format='json')

    def test_report_after_sources_removed_and_selected_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, first, second = (root / name for name in ('keep', 'first', 'second'))
            for path in (keep, first, second):
                path.mkdir()
            (first / 'one.txt').write_text('one')
            (second / 'one.txt').write_text('one')
            (second / 'two.txt').write_text('two')
            journal = root / 'journal.json'
            inventories, plan = folder_merge.plan_from_roots(str(keep),
                                                               [str(first), str(second)])
            result = folder_merge.apply_plan(inventories, plan, journal_path=journal,
                                             delete_sources=True, accept_metadata_loss=True)
            self.assertEqual(result['blockers'], [])
            self.assertFalse(first.exists())
            self.assertFalse(second.exists())
            report = folder_report.load_report(journal, run_id=result['run_id'])
            self.assertEqual(report['status'], 'complete')
            self.assertEqual(report['summary']['copied_entries'], 2)
            self.assertEqual(report['summary']['shared_entries'], 1)
            self.assertEqual(report['summary']['removed_source_roots'], 2)
            self.assertEqual(report['summary']['removed_entries'], 3)
            self.assertEqual([s['removal'] for s in report['sources']], ['removed', 'removed'])

    def test_interrupted_run_reports_only_durable_events(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'keep', root / 'source'
            keep.mkdir()
            source.mkdir()
            (source / 'new.txt').write_text('new')
            journal = root / 'journal.json'
            inventories, plan = folder_merge.plan_from_roots(str(keep), [str(source)])
            original = folder_merge._write_journal

            def interrupt_on_verify(path, data):
                if data.get('events') and data['events'][-1]['action'] == 'verified':
                    raise InterruptedError('simulated interruption')
                return original(path, data)

            with mock.patch.object(folder_merge, '_write_journal', side_effect=interrupt_on_verify):
                with self.assertRaises(InterruptedError):
                    folder_merge.apply_plan(inventories, plan, journal_path=journal)
            report = folder_report.load_report(journal)
            self.assertEqual(report['status'], 'interrupted')
            self.assertEqual(report['summary']['copied_entries'], 1)
            self.assertEqual(report['summary']['verified_entries'], 0)
            self.assertEqual(report['entries'][0]['outcome'], 'copied_unverified')

    def test_recovered_root_removal_is_visible_in_interrupted_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'keep', root / 'source'
            keep.mkdir()
            source.mkdir()
            (source / 'file.txt').write_text('verified bytes')
            journal = root / 'journal.json'
            inventories, plan = folder_merge.plan_from_roots(str(keep), [str(source)])
            original = folder_merge._write_journal

            def interrupt_root_record(path, data):
                if data.get('events') and data['events'][-1]['action'] == 'deleted-root':
                    raise InterruptedError('after root removal')
                return original(path, data)

            with mock.patch.object(folder_merge, '_write_journal',
                                   side_effect=interrupt_root_record):
                with self.assertRaises(InterruptedError):
                    folder_merge.apply_plan(inventories, plan, journal_path=journal,
                                            delete_sources=True, accept_metadata_loss=True)
            self.assertFalse(source.exists())
            self.assertEqual(folder_merge.recover_removed_roots(journal)['recovered'], [1])
            report = folder_report.load_report(journal)
            self.assertEqual(report['status'], 'interrupted')
            self.assertEqual(report['summary']['removed_source_roots'], 1)
            self.assertEqual(report['sources'][0]['removal'], 'removed')
            self.assertTrue(report['sources'][0]['removal_recovered'])
            self.assertIn('removed (recovered)', folder_report.render_html(report))

    def test_later_verification_does_not_claim_unrecorded_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'keep', root / 'source'
            keep.mkdir()
            source.mkdir()
            (source / 'new.txt').write_text('new')
            journal = root / 'journal.json'
            inventories, plan = folder_merge.plan_from_roots(str(keep), [str(source)])
            original = folder_merge._write_journal

            def interrupt_publication_record(path, data):
                if data.get('events') and data['events'][-1]['action'] == 'published':
                    raise InterruptedError('after publication')
                return original(path, data)

            with mock.patch.object(folder_merge, '_write_journal',
                                   side_effect=interrupt_publication_record):
                with self.assertRaises(InterruptedError):
                    folder_merge.apply_plan(inventories, plan, journal_path=journal)
            first_run = folder_report.load_report(journal)['run_id']
            inventories, plan = folder_merge.plan_from_roots(str(keep), [str(source)])
            folder_merge.apply_plan(inventories, plan, journal_path=journal)
            earlier = folder_report.load_report(journal, first_run)
            self.assertEqual(earlier['status'], 'interrupted')
            self.assertEqual(earlier['summary']['copied_entries'], 0)
            self.assertEqual(earlier['entries'][0]['outcome'], 'publication_origin_unknown')

    def test_remote_keep_publication_is_recorded_for_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            (source / 'file.txt').write_text('bytes')
            keep = Inventory('archive:bucket/keep', {})
            inventories = [keep, inventory_local(str(source))]
            plan = folder_merge.build_plan(inventories)

            class Store:
                def __init__(self, _root):
                    pass

                def put_new(self, _relative, _staged):
                    return True

            with mock.patch.object(folder_merge, 'ConditionalStore', Store), \
                    mock.patch.object(folder_merge, '_verified_any_target',
                                      side_effect=[False, True]):
                result = folder_merge.apply_plan(inventories, plan,
                                                 journal_path=root / 'journal.json')
            report = folder_report.load_report(Path(result['journal']))
            self.assertEqual(report['status'], 'complete')
            self.assertEqual(report['summary']['copied_entries'], 1)
            self.assertEqual(report['summary']['verified_entries'], 1)
            self.assertEqual(report['entries'][0]['outcome'], 'copied_and_verified')

    def test_old_journal_is_explicitly_unsupported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keep, source = root / 'keep', root / 'source'
            keep.mkdir()
            source.mkdir()
            (source / 'file.txt').write_text('content')
            journal = root / 'journal.json'
            journal.write_text(json.dumps({'version': 1, 'roots': [str(keep), str(source)],
                                           'events': []}))
            with self.assertRaisesRegex(FolderError, 'no reportable run'):
                folder_report.load_report(journal)
            inventories, plan = folder_merge.plan_from_roots(str(keep), [str(source)])
            with self.assertRaisesRegex(FolderError, 'Older merge journal'):
                folder_merge.apply_plan(inventories, plan, journal_path=journal)

    def test_public_command_uses_directories(self):
        command = BIN / 'erawan'
        overview = subprocess.run([str(command), '--help'], capture_output=True, text=True)
        self.assertIn('directories report', overview.stdout)
        self.assertNotIn('folders report', overview.stdout)
        obsolete = subprocess.run([str(command), 'folders', 'report'],
                                  capture_output=True, text=True)
        self.assertEqual(obsolete.returncode, 2)


if __name__ == '__main__':
    unittest.main()
