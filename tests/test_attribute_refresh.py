"""Metadata-only edits must refresh existing backup objects."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import attribute_state  # noqa: E402
import backup  # noqa: E402


class AttributeRefreshTests(unittest.TestCase):
    def fixture(self, root):
        source, destination, state = (root / name for name in
                                      ('source', 'destination', 'state'))
        source.mkdir()
        destination.mkdir()
        config = root / 'rclone.conf'
        config.write_text('[fixture]\ntype = local\n')
        argv = ['backup.py', '--source', str(source), '--dest',
                f'fixture:{destination}', '--state-dir', str(state)]
        return source, destination, state, config, argv

    def run_backup(self, config, argv):
        with patch.dict(os.environ, {'RCLONE_CONFIG': str(config)}), \
             patch.object(backup, 'QUIET_POLLS', 0), \
             patch.object(backup, 'POLL_SECONDS', 0), \
             patch.object(sys, 'argv', argv), \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return backup.main()

    def test_existing_file_mode_and_xattr_changes_reupload_without_mtime_change(self):
        with tempfile.TemporaryDirectory() as directory:
            source, destination, state, config, argv = self.fixture(Path(directory))
            item = source / 'file.txt'
            item.write_bytes(b'unchanged bytes\n')
            item.chmod(0o644)
            xattrs = True
            try:
                os.setxattr(item, 'user.erawan_refresh', b'first')
            except OSError:
                xattrs = False
            self.assertEqual(self.run_backup(config, argv), 0)
            self.assertEqual((destination / 'file.txt').stat().st_mode & 0o777, 0o644)
            initial_mtime = item.stat().st_mtime_ns
            item.chmod(0o600)
            if xattrs:
                os.setxattr(item, 'user.erawan_refresh', b'second')
            self.assertEqual(item.stat().st_mtime_ns, initial_mtime)
            self.assertEqual(self.run_backup(config, argv), 0)
            restored = destination / 'file.txt'
            self.assertEqual(restored.stat().st_mode & 0o777, 0o600)
            if xattrs:
                self.assertEqual(os.getxattr(restored, 'user.erawan_refresh'), b'second')
            self.assertEqual(restored.read_bytes(), item.read_bytes())
            self.assertEqual(self.run_backup(config, argv), 0)
            status = json.loads((state / 'status.json').read_text())
            self.assertEqual(status['attribute_refresh_files'], 0)

    def test_existing_job_without_signatures_refreshes_once(self):
        with tempfile.TemporaryDirectory() as directory:
            source, destination, state, config, argv = self.fixture(Path(directory))
            item = source / 'file.txt'
            item.write_bytes(b'original bytes')
            item.chmod(0o644)
            self.assertEqual(self.run_backup(config, argv), 0)
            (state / 'attribute-state.sqlite3').unlink()
            item.chmod(0o600)
            self.assertEqual(self.run_backup(config, argv), 0)
            self.assertEqual((destination / 'file.txt').stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.run_backup(config, argv), 0)
            self.assertEqual(json.loads((state / 'status.json').read_text())
                             ['attribute_refresh_files'], 0)

    def test_resumed_job_without_signatures_refreshes_past_and_remaining_batches(self):
        with tempfile.TemporaryDirectory() as directory:
            source, destination, state, config, argv = self.fixture(Path(directory))
            for name in ('a.txt', 'b.txt'):
                item = source / name
                item.write_bytes(name.encode())
                item.chmod(0o644)
            self.assertEqual(self.run_backup(config, argv), 0)
            (state / 'attribute-state.sqlite3').unlink()
            (state / 'cursor.txt').write_text('1\n')
            for name in ('a.txt', 'b.txt'):
                (source / name).chmod(0o600)
            self.assertEqual(self.run_backup(config, argv), 0)
            for name in ('a.txt', 'b.txt'):
                self.assertEqual((destination / name).stat().st_mode & 0o777, 0o600)

    def test_changed_directory_mode_pauses_again_after_one_run_override(self):
        with tempfile.TemporaryDirectory() as directory:
            source, destination, state, config, argv = self.fixture(Path(directory))
            source.chmod(0o755)
            (source / 'file.txt').write_bytes(b'content')
            self.assertEqual(self.run_backup(config, argv), 0)
            source.chmod(0o700)
            self.assertEqual(self.run_backup(config, argv), 3)
            report = json.loads((state / 'fidelity-report.json').read_text())
            self.assertIn('directory_updates', report['blockers'])
            self.assertFalse(report['accepted'])
            self.assertEqual(self.run_backup(config, argv + ['--accept-fidelity-loss']), 0)
            self.assertEqual(self.run_backup(config, argv), 3)
            self.assertEqual((destination / 'file.txt').read_bytes(), b'content')

    def test_source_change_during_forced_copy_does_not_save_a_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination, state, _, _ = self.fixture(root)
            state.mkdir()
            item = source / 'file.txt'
            item.write_bytes(b'content')
            item.chmod(0o644)
            excludes = root / 'exclude.txt'
            excludes.touch()

            def change_source(*_args, **_kwargs):
                item.chmod(0o600)
                return 'done'

            with patch.object(backup, 'run_selected_phase', side_effect=change_source):
                result, _ = backup.run_attribute_final(
                    state, ['rclone'], source, str(destination),
                    [('file.txt', 'file.txt')], excludes, b'')
            self.assertEqual(result, 'source_changed')
            key = os.fsencode('file.txt')
            self.assertNotIn(key, attribute_state.saved(state, 'file', [key]))

    def test_source_change_during_batch_pauses_and_updates_report(self):
        with tempfile.TemporaryDirectory() as directory:
            source, _, state, config, argv = self.fixture(Path(directory))
            item = source / 'file.txt'
            item.write_bytes(b'content')
            item.chmod(0o644)

            def change_source(*_args, **_kwargs):
                item.chmod(0o600)
                return 'done'

            with patch.object(backup, 'run_batch', side_effect=change_source):
                self.assertEqual(self.run_backup(config, argv), 3)
            report = json.loads((state / 'fidelity-report.json').read_text())
            self.assertIn('source_changed', report['blockers'])
            self.assertFalse(report['accepted'])
            self.assertEqual(json.loads((state / 'status.json').read_text())
                             ['phase'], 'fidelity_paused')
            self.assertFalse((state / 'cursor.txt').exists())

    def test_control_character_name_survives_signature_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            state = root / 'state'
            source.mkdir()
            state.mkdir()
            (source / 'tab\tname.txt').write_bytes(b'content')
            signatures = attribute_state.file_signatures(
                source, [('tab\tname.txt', 'tab\tname.txt')])
            attribute_state.record(state, 'file', signatures)
            self.assertEqual(attribute_state.saved(state, 'file', signatures), signatures)


if __name__ == '__main__':
    unittest.main()
