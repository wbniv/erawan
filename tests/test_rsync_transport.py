"""Safety properties of the destination-only SSH rsync route."""

from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import rsync_transport
import backup


def test_destination_requires_dedicated_absolute_path():
    parsed = rsync_transport.parse('ssh://will@example.org:2222/srv/backups/photos')
    assert (parsed.peer, parsed.port, parsed.path) == (
        'will@example.org', 2222, '/srv/backups/photos')
    for bad in ('ssh://host/', 'ssh://host/srv/../photos',
                'ssh://host/srv/photos/', 'ssh://user:password@host/srv/photos',
                'ssh://host/relative?x=1', 'ssh://host:0/srv/photos'):
        with pytest.raises(ValueError):
            rsync_transport.parse(bad)


def test_missing_argument_prune_touches_only_literal_selected_path(tmp_path):
    """The exact rsync primitive cannot expand a glob or delete a sibling."""
    source, target = tmp_path / 'empty', tmp_path / 'target'
    (source / 'a').mkdir(parents=True)
    (target / 'a').mkdir(parents=True)
    (target / 'a' / 'one*').write_text('excluded')
    (target / 'a' / 'oneX').write_text('keep')
    (target / 'a' / 'one*more').write_text('keep')
    (target / 'other').write_text('keep')
    (target / 'directory-at-file-path').mkdir()
    (target / 'directory-at-file-path' / 'sentinel').write_text('keep')
    manifest = tmp_path / 'excluded.nul'
    manifest.write_bytes(b'a/one*\0directory-at-file-path\0')
    result = subprocess.run(['rsync', '-a', '-s', '--delete-missing-args', '--from0',
                             f'--files-from={manifest}', str(source) + '/',
                             str(target) + '/'], capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in (target / 'a').iterdir()) == ['one*more', 'oneX']
    assert (target / 'other').read_text() == 'keep'
    assert (target / 'directory-at-file-path' / 'sentinel').read_text() == 'keep'


def test_checksum_dry_run_reports_difference_with_success_exit(tmp_path):
    source, target = tmp_path / 'source', tmp_path / 'target'
    source.mkdir()
    target.mkdir()
    (source / 'image').write_bytes(b'one')
    (target / 'image').write_bytes(b'two')
    stamp = (source / 'image').stat().st_mtime_ns
    import os
    os.utime(target / 'image', ns=(stamp, stamp))
    checked = subprocess.run(['rsync', '-a', '-n', '-c', '-i', str(source) + '/',
                              str(target) + '/'], capture_output=True, text=True,
                             check=False)
    assert checked.returncode == 0
    assert 'image' in checked.stdout


def test_new_directory_exclusion_still_lists_old_catalog_files_for_pruning(tmp_path):
    (tmp_path / 'photos').mkdir()
    (tmp_path / 'photos' / 'old.jpg').write_bytes(b'old')
    rules = backup.parse_exclusions(b'photos/\n', tmp_path)
    included, excluded = rsync_transport.selected(
        tmp_path, rules, None, False, backup, {'photos/old.jpg'})
    assert all(name != 'photos/old.jpg' for name, _, _ in included)
    assert [name for name, _, _ in excluded] == ['photos/old.jpg']
