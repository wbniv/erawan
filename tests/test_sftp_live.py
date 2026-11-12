"""Opt-in integration test against a temporary rclone-served SFTP endpoint."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import redirect_stderr
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import backup  # noqa: E402
import browser  # noqa: E402


@unittest.skipUnless(os.environ.get('ERAWAN_TEST_SFTP_REMOTE'),
                     'set ERAWAN_TEST_SFTP_REMOTE to a disposable configured SFTP remote')
class SftpLiveTests(unittest.TestCase):
    def test_browser_destination_and_remote_source_with_content_readback(self):
        remote = os.environ['ERAWAN_TEST_SFTP_REMOTE'].rstrip(':')
        suffix = 'erawan-verify-' + uuid.uuid4().hex[:10]
        root = f'{remote}:{suffix}'
        source_remote = root + '/source'
        dest_remote = root + '/backup'
        self.assertEqual(browser.normalize_location(remote + ':/absolute/example'),
                         remote + ':/absolute/example')
        with tempfile.TemporaryDirectory() as directory:
            local = Path(directory)
            source = local / 'source'
            source.mkdir()
            (source / 'été 100%.txt').write_text('verified SFTP content')
            state = local / 'state'
            second_state = local / 'second-state'
            local_dest = local / 'local-backup'
            try:
                subprocess.run(['rclone', 'copy', str(source), source_remote], check=True,
                               capture_output=True)
                entries = browser.list_remote(source_remote, lambda argv: subprocess.run(
                    argv, capture_output=True, check=False))
                self.assertEqual([item.name for item in entries], ['été 100%.txt'])
                self._run(['--source', str(source), '--dest', dest_remote,
                           '--state-dir', str(state), '--verify-mode', 'content'])
                self._run(['--source', source_remote, '--dest', str(local_dest),
                           '--state-dir', str(second_state), '--verify-mode', 'content'])
                self.assertEqual((local_dest / 'été 100%.txt').read_text(),
                                 'verified SFTP content')
                for job in (state, second_state):
                    self.assertEqual(json.loads((job / 'status.json').read_text())['phase'],
                                     'complete')
            finally:
                subprocess.run(['rclone', 'purge', root], capture_output=True, check=False)

    def _run(self, options):
        argv = ['backup.py', *options]
        actual_sleep = time.sleep

        def fast_sleep(seconds):
            if seconds >= 60:
                raise AssertionError('SFTP backup entered a retry phase')
            actual_sleep(min(seconds, 0.05))

        with patch.object(sys, 'argv', argv), patch.object(backup, 'POLL_SECONDS', 0.05), \
             patch.object(backup, 'QUIET_POLLS', 1), \
             patch.object(backup.time, 'sleep', side_effect=fast_sleep), \
             redirect_stderr(io.StringIO()):
            self.assertEqual(backup.main(), 0)
