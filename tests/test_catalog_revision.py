"""Reviewed catalog revisions preserve old state and survive interrupted adoption."""

import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))

import backup  # noqa: E402
import catalog_revision as revision  # noqa: E402
import rescan  # noqa: E402
from remote_source import source_from_location  # noqa: E402


class CatalogRevisionTests(unittest.TestCase):
    def make_job(self, root):
        source, destination, state = root / 'source', root / 'destination', root / 'state'
        source.mkdir()
        destination.mkdir()
        state.mkdir()
        excludes = state / 'exclude.txt'
        excludes.write_text('skip.txt\n')
        (source / 'keep.txt').write_text('old')
        (source / 'gone.txt').write_text('gone')
        (source / 'skip.txt').write_text('skip')
        backup.bind_job(state, source, str(destination), excludes, False)
        backup.status(state, source=str(source), destination=str(destination),
                      exclusion_file=str(excludes), phase='complete',
                      catalog_index=3, catalog_total=3,
                      delete_source_after_verify=False)
        (state / 'options.json').write_text(json.dumps({'reference_time': 1}) + '\n')
        catalog = backup.load_catalog(source, state, excludes,
                                      filters={'reference_time': 1})
        self.assertEqual(set(catalog), {'keep.txt', 'gone.txt', 'skip.txt'})
        backup.save_cursor(state, len(catalog))
        return source, destination, state

    def test_review_and_adopt_added_changed_missing_and_excluded(self):
        with tempfile.TemporaryDirectory() as directory:
            source, destination, state = self.make_job(Path(directory))
            old_catalog = (state / 'all.nul').read_bytes()
            (source / 'keep.txt').write_text('changed contents')
            (source / 'gone.txt').unlink()
            (source / 'new.txt').write_text('new')
            proposal = rescan.make_proposal(state)
            self.assertEqual(proposal['diff'], {
                'added': ['new.txt'], 'changed': ['keep.txt'],
                'missing': ['gone.txt'], 'unknown': []})
            self.assertEqual(proposal['eligible_files'], 2)
            self.assertEqual(proposal['excluded_files'], 1)
            self.assertEqual(proposal['destination_delete_candidates'], ['skip.txt'])
            revision.atomic_json(state / 'catalog-proposal.json', proposal)
            self.assertEqual(revision.adopt(state, proposal), 2)
            self.assertEqual((state / 'catalog-revisions/000001/all.nul').read_bytes(),
                             old_catalog)
            self.assertEqual((state / 'cursor.txt').read_text(), '0\n')
            self.assertEqual(set(revision.catalog_names((state / 'all.nul').read_bytes())),
                             {'keep.txt', 'new.txt', 'skip.txt'})
            self.assertEqual(json.loads((state / 'status.json').read_text())['catalog_revision'], 2)
            self.assertEqual(json.loads((state / 'catalog-revisions/000002/proposal.json')
                                        .read_text())['diff'], proposal['diff'])
            self.assertEqual(list(destination.iterdir()), [])
            self.assertFalse((state / 'catalog-adoption.json').exists())
            self.assertEqual(backup.load_catalog(source, state, state / 'exclude.txt'),
                             proposal['catalog'])

    def test_stale_proposal_rejected_without_mutating_active_catalog(self):
        with tempfile.TemporaryDirectory() as directory:
            source, _, state = self.make_job(Path(directory))
            (source / 'new.txt').write_text('first')
            old_catalog = (state / 'all.nul').read_bytes()
            with patch.object(sys, 'argv', ['rescan.py', '--state-dir', str(state)]):
                self.assertEqual(rescan.main(), 0)
            (source / 'new.txt').write_text('second')
            with patch.object(sys, 'argv', ['rescan.py', '--state-dir', str(state), '--adopt']):
                self.assertEqual(rescan.main(), 2)
            self.assertEqual((state / 'all.nul').read_bytes(), old_catalog)
            self.assertEqual((state / 'cursor.txt').read_text(), '3\n')

    def test_exclusion_change_rejects_adoption_and_legacy_paths_are_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            _, _, state = self.make_job(Path(directory))
            (state / 'catalog-metadata.json').unlink()
            proposal = rescan.make_proposal(state)
            self.assertEqual(set(proposal['diff']['unknown']),
                             {'keep.txt', 'gone.txt', 'skip.txt'})
            revision.atomic_json(state / 'catalog-proposal.json', proposal)
            (state / 'exclude.txt').write_text('skip.txt\nkeep.txt\n')
            with patch.object(sys, 'argv', ['rescan.py', '--state-dir', str(state),
                                          '--adopt']):
                self.assertEqual(rescan.main(), 2)
            self.assertEqual(revision.active_revision(state), 1)
            self.assertEqual((state / 'cursor.txt').read_text(), '3\n')

    def test_recovery_finishes_catalog_and_cursor_together(self):
        with tempfile.TemporaryDirectory() as directory:
            source, _, state = self.make_job(Path(directory))
            (source / 'new.txt').write_text('new')
            proposal = rescan.make_proposal(state)
            revision.atomic_json(state / 'catalog-proposal.json', proposal)
            revision.archive_current(state, 1)
            revision.atomic_json(state / 'catalog-adoption.json', {
                'revision': 2,
                'adopted_at_utc': '2026-10-15T00:00:00+00:00',
                'proposal_sha256': revision.digest((state / 'catalog-proposal.json').read_bytes())})
            (state / 'all.nul').write_bytes(revision.catalog_bytes(proposal['catalog']))
            self.assertEqual((state / 'cursor.txt').read_text(), '3\n')
            self.assertTrue(revision.recover_adoption(state))
            self.assertFalse(revision.recover_adoption(state))
            self.assertEqual((state / 'cursor.txt').read_text(), '0\n')
            self.assertEqual(revision.active_revision(state), 2)

    def test_committed_revision_cleans_leftover_proposal(self):
        with tempfile.TemporaryDirectory() as directory:
            source, _, state = self.make_job(Path(directory))
            (source / 'new.txt').write_text('new')
            proposal = rescan.make_proposal(state)
            revision.atomic_json(state / 'catalog-proposal.json', proposal)
            revision.adopt(state, proposal)
            saved = (state / 'catalog-revisions/000002/proposal.json').read_bytes()
            (state / 'catalog-proposal.json').write_bytes(saved)
            self.assertTrue(revision.clean_committed_proposal(state))
            self.assertFalse((state / 'catalog-proposal.json').exists())

    def test_runner_lock_prevents_rescan_while_active(self):
        with tempfile.TemporaryDirectory() as directory:
            _, _, state = self.make_job(Path(directory))
            with (state / 'runner.lock').open('w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with patch.object(sys, 'argv', ['rescan.py', '--state-dir', str(state)]):
                    self.assertEqual(rescan.main(), 2)

    def test_remote_source_rescan_replaces_saved_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, state = root / 'source', root / 'state'
            source.mkdir()
            state.mkdir()
            (source / 'first.txt').write_text('first')
            config = root / 'rclone.conf'
            config.write_text('[fixture]\ntype = local\n')
            location = 'fixture:' + str(source)
            destination = 'fixture:' + str(root / 'destination')
            excludes = state / 'exclude.txt'
            excludes.touch()
            with patch.dict(os.environ, {'RCLONE_CONFIG': str(config)}):
                remote = source_from_location(location)
                backup.bind_job(state, remote, destination, excludes, False)
                backup.status(state, source=location, destination=destination,
                              exclusion_file=str(excludes), phase='complete',
                              delete_source_after_verify=False)
                (state / 'options.json').write_text(json.dumps({'reference_time': 1}) + '\n')
                self.assertEqual(backup.load_catalog(remote, state, excludes), ['first.txt'])
                (source / 'second.txt').write_text('second')
                proposal = rescan.make_proposal(state)
                self.assertEqual(proposal['diff']['added'], ['second.txt'])
                revision.atomic_json(state / 'catalog-proposal.json', proposal)
                revision.adopt(state, proposal)
                fresh = source_from_location(location)
                self.assertEqual(set(fresh.load_inventory(state)), {'first.txt', 'second.txt'})

    def test_age_filter_uses_reviewed_revision_time(self):
        with tempfile.TemporaryDirectory() as directory:
            source, _, state = self.make_job(Path(directory))
            now = time.time()
            (state / 'options.json').write_text(json.dumps({
                'min_age': 7 * 86400, 'reference_time': now - 30 * 86400}) + '\n')
            candidate = source / 'later.txt'
            candidate.write_text('later')
            os.utime(candidate, (now - 10 * 86400, now - 10 * 86400))
            self.assertEqual(backup.selection_reason('later.txt', [], source, {
                'min_age': 7 * 86400, 'reference_time': now - 30 * 86400}),
                'newer than minimum age')
            with patch.object(rescan.time, 'time', return_value=now):
                proposal = rescan.make_proposal(state)
            self.assertEqual(proposal['eligible_files'], 1)
            self.assertIn('later.txt', proposal['catalog'])
            self.assertEqual(proposal['filters']['reference_time'], now)
            revision.atomic_json(state / 'catalog-proposal.json', proposal)
            revision.adopt(state, proposal)
            self.assertEqual(json.loads((state / 'options.json').read_text())['reference_time'],
                             now)
            self.assertEqual(json.loads((state / 'catalog-revisions/000001/options.json')
                                        .read_text())['reference_time'], now - 30 * 86400)

    def test_revision_round_trips_unicode_and_control_character_names(self):
        with tempfile.TemporaryDirectory() as directory:
            source, _, state = self.make_job(Path(directory))
            names = ['café.txt', 'line\nbreak.txt']
            for name in names:
                (source / name).write_text('contents')
            proposal = rescan.make_proposal(state)
            self.assertEqual(set(proposal['diff']['added']), set(names))
            revision.atomic_json(state / 'catalog-proposal.json', proposal)
            revision.adopt(state, proposal)
            self.assertEqual(set(names) - set(revision.catalog_names(
                (state / 'all.nul').read_bytes())), set())

    def test_adopted_revision_runs_against_same_destination_without_deleting_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, mount, state = root / 'source', root / 'card', root / 'state'
            destination = mount / 'backup'
            source.mkdir()
            mount.mkdir()
            (source / 'old.txt').write_text('old')
            (source / 'changed.txt').write_text('first')
            arguments = ['backup.py', '--source', str(source), '--dest', str(destination),
                         '--state-dir', str(state), '--dest-mount', str(mount)]
            def is_mount(path):
                return path in (mount, Path('/'))
            with patch.object(Path, 'is_mount', is_mount), \
                 patch.object(backup, 'POLL_SECONDS', 0.01), \
                 patch.object(backup, 'QUIET_POLLS', 1):
                with patch.object(sys, 'argv', arguments):
                    self.assertEqual(backup.main(), 0)
                self.assertEqual((destination / 'old.txt').read_text(), 'old')
                (source / 'old.txt').unlink()
                (source / 'changed.txt').write_text('second')
                (source / 'new.txt').write_text('new')
                with patch.object(sys, 'argv', ['rescan.py', '--state-dir', str(state)]):
                    self.assertEqual(rescan.main(), 0)
                with patch.object(sys, 'argv', ['rescan.py', '--state-dir', str(state),
                                              '--adopt']):
                    self.assertEqual(rescan.main(), 0)
                with patch.object(sys, 'argv', arguments):
                    self.assertEqual(backup.main(), 0)
            self.assertEqual((destination / 'old.txt').read_text(), 'old')
            self.assertEqual((destination / 'changed.txt').read_text(), 'second')
            self.assertEqual((destination / 'new.txt').read_text(), 'new')
            saved = json.loads((state / 'status.json').read_text())
            self.assertEqual(saved['catalog_revision'], 2)
            self.assertEqual(saved['phase'], 'complete')


if __name__ == '__main__':
    unittest.main()
