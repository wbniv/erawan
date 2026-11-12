"""Restore preflight checks against a disposable rclone local remote."""

import json
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import backup  # noqa: E402
import fidelity  # noqa: E402
import fidelity_view  # noqa: E402


class FidelityTests(unittest.TestCase):
    def test_roundtrip_preserves_basic_metadata_and_removes_probe(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination = root / 'source', root / 'destination'
            source.mkdir()
            destination.mkdir()
            (source / 'file').write_bytes(b'example')
            (source / 'file').chmod(0o751)
            try:
                os.setxattr(source / 'file', 'user.erawan_test', b'present')
            except OSError:
                pass
            result = fidelity.report(source, ['file'], str(destination))
            self.assertEqual(result['restore']['bytes'], 'preserved')
            self.assertEqual(result['restore']['modes'], 'preserved')
            self.assertEqual(result['restore']['mtime'], 'preserved')
            self.assertEqual(result['restore']['ownership'], 'preserved')
            if result['observed']['counts'].get('xattrs'):
                self.assertEqual(result['restore']['xattrs'], 'preserved')
            self.assertEqual(result['blockers'], {})
            self.assertEqual(list(destination.iterdir()), [])
            state = root / 'state'
            state.mkdir()
            (state / 'fidelity-report.json').write_text(json.dumps(result))
            output = io.StringIO()
            with patch.object(sys, 'argv', ['fidelity_view.py', '--state-dir', str(state)]), \
                 redirect_stdout(output):
                self.assertEqual(fidelity_view.main(), 0)
            self.assertIn('Result: preflight passed', output.getvalue())
            self.assertIn('File modes:', output.getvalue())

    def test_roundtrip_cleans_probe_with_read_only_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination = root / 'source', root / 'destination'
            source.mkdir()
            destination.mkdir()
            sealed = source / 'sealed'
            sealed.mkdir()
            (sealed / 'file').write_bytes(b'example')
            sealed.chmod(0o555)
            try:
                result = fidelity.report(source, ['sealed/file'], str(destination))
                self.assertNotIn('cleanup', result['blockers'])
                self.assertEqual(list(destination.iterdir()), [])
            finally:
                sealed.chmod(0o755)

    def test_default_runner_pauses_before_copy_and_override_is_per_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination, state = (root / name for name in
                                          ('source', 'destination', 'state'))
            source.mkdir()
            destination.mkdir()
            (source / 'first').write_bytes(b'one')
            os.link(source / 'first', source / 'second')
            config = root / 'rclone.conf'
            config.write_text('[fixture]\ntype = local\n')
            argv = ['backup.py', '--source', str(source), '--dest',
                    f'fixture:{destination}', '--state-dir', str(state)]
            with patch.dict(os.environ, {'RCLONE_CONFIG': str(config)}), \
                 patch.object(backup, 'QUIET_POLLS', 0), \
                 patch.object(backup, 'POLL_SECONDS', 0), \
                 patch.object(sys, 'argv', argv):
                self.assertEqual(backup.main(), 3)
                report = json.loads((state / 'fidelity-report.json').read_text())
                self.assertEqual(report['blockers']['hardlink_groups'], 'lost')
                self.assertEqual(list(destination.iterdir()), [])
                self.assertEqual(json.loads((state / 'status.json').read_text())['phase'],
                                 'fidelity_paused')
                with patch.object(backup, 'fidelity_report', return_value={
                        'version': 1, 'source': str(source), 'destination': str(destination),
                        'restore': {'cleanup': 'unverified: probe cleanup failed'},
                        'blockers': {'cleanup': 'unverified: probe cleanup failed'},
                        'accepted': False}), \
                     patch.object(sys, 'argv', argv + ['--accept-fidelity-loss']):
                    self.assertEqual(backup.main(), 3)
                    self.assertTrue(json.loads((state / 'fidelity-report.json').read_text())
                                    ['probe_error'])
                with patch.object(sys, 'argv', argv + ['--accept-fidelity-loss']):
                    self.assertEqual(backup.main(), 0)
                self.assertEqual({p.name for p in destination.iterdir()},
                                 {'first', 'second'})
                self.assertTrue(json.loads((state / 'fidelity-report.json').read_text())
                                ['accepted'])
                self.assertEqual(backup.main(), 3)
                self.assertFalse(json.loads((state / 'fidelity-report.json').read_text())
                                 ['accepted'])

    def test_empty_directories_and_symlink_metadata_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination = root / 'source', root / 'destination'
            source.mkdir()
            destination.mkdir()
            (source / 'file').write_bytes(b'data')
            (source / 'link').symlink_to('file')
            (source / 'empty').mkdir()
            result = fidelity.report(source, ['file', 'link'], str(destination))
            self.assertEqual(result['restore']['symlinks'], 'preserved')
            self.assertEqual(result['restore']['empty_directories'], 'lost')
            self.assertIn('symlink_metadata', result['blockers'])
            self.assertEqual(list(destination.iterdir()), [])

    def test_sparse_source_is_detected_and_roundtripped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, destination = root / 'source', root / 'destination'
            source.mkdir()
            destination.mkdir()
            with (source / 'sparse').open('wb') as stream:
                stream.seek(1024 * 1024)
                stream.write(b'x')
            info = (source / 'sparse').stat()
            if info.st_blocks * 512 >= info.st_size:
                self.skipTest('fixture filesystem does not support sparse files')
            result = fidelity.report(source, ['sparse'], str(destination))
            self.assertEqual(result['observed']['counts']['sparse_files'], 1)
            self.assertIn(result['restore']['sparse_files'], ('preserved', 'lost'))
            self.assertEqual(list(destination.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
