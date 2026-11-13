"""Opt-in write measurements. Every mutation stays under a unique disposable folder.

ERAWAN_TEST_DRIVE_DEST_REMOTE must name a writable My Drive remote on a test
account. Never point this at real user data. Cleanup permanently removes only
this run's UUID folder. No account-wide trash cleanup is performed.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import drive_dest
import locations

REMOTE = os.environ.get('ERAWAN_TEST_DRIVE_DEST_REMOTE', '').rstrip(':')
pytestmark = pytest.mark.skipif(not REMOTE, reason='Drive destination live tests require explicit opt-in')


@pytest.fixture
def fixture(tmp_path):
    assert locations.backend_type(REMOTE + ':') == 'drive'
    assert locations.drive_scope(REMOTE) in ('drive.file', 'drive')
    assert not locations.remote_fields(REMOTE, ('team_drive',))
    destination = REMOTE + ':erawan-write-fixture-' + uuid.uuid4().hex
    drive_dest.run('mkdir', destination)
    try:
        yield destination, tmp_path
    finally:
        drive_dest.run('purge', '--drive-use-trash=false', destination)


def test_write_bind_overwrite_move_checksum_and_quota(fixture):
    destination, local = fixture
    first = drive_dest.folder_id(destination)
    source = local / 'source'
    source.mkdir()
    file = source / 'fixture.txt'
    file.write_text('fixture version one\n')
    drive_dest.run('copy', str(source), destination)
    rows = drive_dest.inventory(destination)
    assert len(rows) == 1
    assert rows[0]['Hashes']['md5'] == hashlib.md5(file.read_bytes()).hexdigest()
    drive_dest.run('check', str(source), destination, '--one-way')
    print('W-1/W-2/W-6: folder ID, upload, listing and checksum check passed')
    file.write_text('fixture version two, changed\n')
    drive_dest.run('copy', str(source), destination, '--ignore-times')
    drive_dest.run('moveto', destination + '/fixture.txt', destination + '/held/fixture.txt')
    assert any(row['Path'] == 'held/fixture.txt' for row in drive_dest.inventory(destination))
    print('W-8: move within fixture passed; backup-dir is checked separately')
    free = drive_dest.free_bytes(destination)
    assert free is None or free >= 0
    print('W-5: free bytes reported:', free)
    drive_dest.run('deletefile', destination + '/held/fixture.txt', '--drive-use-trash=true')
    trashed = json.loads(drive_dest.run('lsjson', '--recursive', '--files-only',
                                      '--drive-trashed-only', destination))
    assert any(row['Name'] == 'fixture.txt' for row in trashed)
    # Delete only this fixture's trash, never the account's trash.
    drive_dest.run('delete', '--drive-trashed-only', '--drive-use-trash=false', destination)
    drive_dest.run('purge', '--drive-use-trash=false', destination)
    drive_dest.run('mkdir', destination)
    assert drive_dest.folder_id(destination) != first
    print('W-2/W-7: recreated folder has a different ID; fixture purge bypasses trash')


def add_same_name(file, destination, name):
    """Add one more Drive file called NAME, beside any that already exist.

    Measured with rclone 1.75.1 on 2026-11-13: an upload, a server-side copy and
    `backend copyid` each replace an existing file of the same name, with or without
    --no-check-dest. Only a server-side move with --no-check-dest leaves both.
    """
    staged = destination + '/stage-' + uuid.uuid4().hex + '/' + name
    drive_dest.run('copyto', str(file), staged)
    drive_dest.run('moveto', staged, destination + '/' + name, '--no-check-dest')


def test_duplicates_skip_preserves_different_content(fixture):
    destination, local = fixture
    file = local / 'same.txt'
    file.write_text('identical fixture\n')
    for _ in range(2):
        add_same_name(file, destination, 'same.txt')
    file.write_text('different fixture\n')
    add_same_name(file, destination, 'same.txt')
    assert len(drive_dest.duplicates(drive_dest.inventory(destination))['same.txt']) == 3
    drive_dest.run('dedupe', '--dedupe-mode', 'skip', '--drive-use-trash=true', destination)
    assert len(drive_dest.duplicates(drive_dest.inventory(destination))['same.txt']) == 2
    trash = json.loads(drive_dest.run('lsjson', '--recursive', '--files-only',
                                    '--drive-trashed-only', destination))
    assert len(trash) == 1
    drive_dest.run('delete', '--drive-trashed-only', '--drive-use-trash=false', destination)
    print('W-3/W-4: three same-name objects; identical-only cleanup trashed one and retained differing content')


def test_backup_dir_and_revision_quota_observation(fixture):
    destination, local = fixture
    current = destination + '/current'
    held = destination + '/held'
    source = local / 'source'
    source.mkdir()
    file = source / 'revision.bin'
    file.write_bytes(b'a' * 1024)
    drive_dest.run('copy', str(source), current)
    file.write_bytes(b'b' * 2048)
    drive_dest.run('copy', str(source), current, '--backup-dir', held)
    assert drive_dest.run('cat', held + '/revision.bin') == b'a' * 1024
    assert drive_dest.run('cat', current + '/revision.bin') == file.read_bytes()
    print('W-8: sibling backup-dir retains prior bytes and current folder holds new bytes')
    file.write_bytes(b'c' * 4096)
    drive_dest.run('copy', str(source), current, '--ignore-times')
    folder = drive_dest.folder_id(current)
    query = "'" + folder.replace("'", "\\'") + "' in parents and trashed = false"
    rows = json.loads(drive_dest.run('backend', 'query', REMOTE + ':', query))
    row = next(row for row in rows if row.get('name') == 'revision.bin')
    used = row.get('quotaBytesUsed')
    print('W-9: current content=4096 bytes; quotaBytesUsed after overwrite=', used)
    if used is None:
        pytest.skip('rclone backend query did not expose revision quota; manual measurement still needed')
    assert int(used) >= 4096
