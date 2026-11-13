"""Opt-in full runner checks; modifies only one fresh UUID folder and its children."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import uuid
from unittest.mock import patch
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import backup
import drive_dest
import drive_duplicates
import locations
import plan

REMOTE = os.environ.get('ERAWAN_TEST_DRIVE_DEST_REMOTE', '').rstrip(':')
pytestmark = pytest.mark.skipif(not REMOTE, reason='explicit writable Drive opt-in required')


def test_real_runner_copy_prune_duplicates_and_folder_rebinding(tmp_path):
    assert locations.backend_type(REMOTE + ':') == 'drive'
    assert locations.drive_scope(REMOTE) in ('drive.file', 'drive')
    assert not locations.remote_fields(REMOTE, ('team_drive',))
    root = REMOTE + ':erawan-runner-fixture-' + uuid.uuid4().hex
    destination = root + '/backup'
    source, state = tmp_path / 'source', tmp_path / 'state'
    source.mkdir()
    (source / 'keep.txt').write_text('keep this disposable fixture\n')
    (source / 'exclude.txt').write_text('exclude this disposable fixture\n')
    drive_dest.run('mkdir', root)

    def invoke(module, arguments):
        with patch.object(sys, 'argv', [module.__name__, *arguments]), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return module.main()

    def run():
        # Only shorten the edit-settling delay. The real transfer, fidelity probe,
        # binding, quota check, duplicate guard and verification all execute.
        with patch.object(backup, 'QUIET_POLLS', 0):
            return invoke(backup, [str(source), destination, '--state-dir', str(state),
                                   '--accept-fidelity-loss'])

    def status():
        return json.loads((state / 'status.json').read_text())

    try:
        invoke(plan, [str(source), destination])
        print('RUNNER: read-only plan succeeded', flush=True)
        assert run() == 0
        assert status()['phase'] == 'complete'
        assert status()['verification_mode'] == 'hash'
        assert {row['Path'] for row in drive_dest.inventory(destination) if not row['IsDir']} == {'keep.txt', 'exclude.txt'}
        print('RUNNER: upload and real checksum verification passed', flush=True)
        exclusion_file = Path(json.loads((state / 'job.json').read_text())['exclusion_file'])
        exclusion_file.write_text('exclude.txt\n')
        assert run() == 0
        trash = json.loads(drive_dest.run('lsjson', '--recursive', '--files-only',
                                        '--drive-trashed-only', destination))
        assert any(row['Name'] == 'exclude.txt' for row in trash)
        assert status()['drive_delete'] == 'trash'
        print('RUNNER: exclusion prune moved its copy to Drive trash', flush=True)
        for index in range(2):
            staged = root + f'/stage-{index}/dup.txt'
            drive_dest.run('copyto', str(source / 'keep.txt'), staged)
            drive_dest.run('moveto', staged, destination + '/dup.txt', '--no-check-dest')
        assert run() == 3
        assert status()['phase'] == 'duplicates_paused'
        before = drive_dest.duplicates(drive_dest.inventory(destination))
        invoke(drive_duplicates, ['--state-dir', str(state)])
        assert drive_dest.duplicates(drive_dest.inventory(destination)) == before
        assert invoke(drive_duplicates, ['--state-dir', str(state), '--cleanup', '--apply']) == 0
        assert drive_dest.duplicates(drive_dest.inventory(destination)) == {}
        assert run() == 0
        print('RUNNER: duplicate pause, non-mutating preview, cleanup and resume passed', flush=True)
        drive_dest.run('delete', '--drive-trashed-only', '--drive-use-trash=false', destination)
        drive_dest.run('purge', '--drive-use-trash=false', destination)
        drive_dest.run('mkdir', destination)
        with pytest.raises(SystemExit) as stopped:
            run()
        assert stopped.value.code != 0
        assert drive_dest.inventory(destination) == []
        print('RUNNER: recreated destination folder refused before copying', flush=True)
    finally:
        # This root is unique to this test. Never clean up account-wide trash.
        drive_dest.run('delete', '--drive-trashed-only', '--drive-use-trash=false', root)
        drive_dest.run('purge', '--drive-use-trash=false', root)
        assert drive_dest.preview_inventory(root) == []
        print('RUNNER: fixture contents and trash removed; root no longer exists', flush=True)
