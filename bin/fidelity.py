"""Source-aware, disposable restore preflight for backup jobs."""

from __future__ import annotations

from collections import Counter, defaultdict
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time
import uuid

from locations import join, backend_type
from remote_source import RemoteSource, DockerSource


def inventory(source, selected, *, excluded=None):
    """Inspect attributes on selected local paths and their parent directories."""
    if isinstance(source, RemoteSource) and not isinstance(source, DockerSource):
        return {'source_kind': 'remote', 'selected_files': len(selected),
                'unverified': []}
    root = Path(source.rclone_path) if isinstance(source, DockerSource) else source
    if isinstance(source, DockerSource):
        selected = [name[:-len('.rclonelink')]
                    if name.endswith('.rclonelink') and
                    (root / name[:-len('.rclonelink')]).is_symlink() else name
                    for name in selected]
    paths = set(selected)
    directories = {''}
    for relative in selected:
        parent = Path(relative).parent
        while str(parent) != '.':
            directories.add(parent.as_posix())
            parent = parent.parent
    modes = {'file': Counter(), 'directory': Counter()}
    ids = Counter()
    inodes = defaultdict(list)
    counts = Counter()
    unverified = []
    unverified_count = 0
    examples = {}

    def note_unverified(message):
        nonlocal unverified_count
        unverified_count += 1
        if len(unverified) < 20:
            unverified.append(message)

    for relative in sorted(paths | directories):
        path = root / relative
        try:
            info = path.lstat()
        except OSError as exc:
            note_unverified(f'Cannot inspect {relative or "."}: {exc}')
            continue
        kind = 'directory' if stat.S_ISDIR(info.st_mode) else 'file'
        if stat.S_ISLNK(info.st_mode):
            counts['symlinks'] += 1
            examples.setdefault('symlinks', relative)
            counts['symlink_metadata'] += 1
            continue
        modes[kind][stat.S_IMODE(info.st_mode)] += 1
        ids[(info.st_uid, info.st_gid)] += 1
        if info.st_mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX):
            counts['special_bits'] += 1
            examples.setdefault('special_bits', relative)
        if kind == 'file':
            if not stat.S_ISREG(info.st_mode):
                counts['special_files'] += 1
                examples.setdefault('special_files', relative)
                continue
            if info.st_nlink > 1:
                inodes[(info.st_dev, info.st_ino)].append(relative)
            if info.st_size >= 4096 and info.st_blocks * 512 < info.st_size:
                counts['sparse_files'] += 1
                examples.setdefault('sparse_files', relative)
        try:
            names = os.listxattr(path, follow_symlinks=False)
        except (OSError, AttributeError) as exc:
            note_unverified(f'Cannot inspect extended attributes on {relative or "."}: {exc}')
            names = []
        for name in names:
            key = 'acls' if name.startswith('system.posix_acl_') else 'xattrs'
            counts[key] += 1
            examples.setdefault(key, relative)
            if key == 'xattrs' and not name.startswith('user.'):
                counts['non_user_xattrs'] += 1
    counts['hardlink_groups'] = sum(len(group) > 1 for group in inodes.values())
    counts['external_hardlinks'] = sum(
        (root / group[0]).stat().st_nlink > len(group)
        for group in inodes.values())
    if counts['hardlink_groups']:
        examples['hardlink_groups'] = next(group[0] for group in inodes.values()
                                             if len(group) > 1)
    # Empty source directories never enter the file catalog.
    def walk_error(exc):
        note_unverified(f'Cannot inspect source directory: {exc}')

    for directory, children, files in os.walk(root, followlinks=False,
                                              onerror=walk_error):
        relative = Path(directory).relative_to(root).as_posix()
        children[:] = [child for child in children
                       if not excluded or not excluded(
                           (Path(relative) / child).as_posix())]
        if relative == '.':
            continue
        if excluded and excluded(relative):
            continue
        if not children and not files:
            counts['empty_directories'] += 1
            examples.setdefault('empty_directories', relative)
    return {'source_kind': 'docker' if isinstance(source, DockerSource) else 'local',
            'selected_files': len(selected),
            'counts': dict(counts), 'examples': examples,
            'modes': {kind: {oct(mode): count for mode, count in values.items()}
                      for kind, values in modes.items()},
            'identities': [{'uid': uid, 'gid': gid, 'count': count}
                           for (uid, gid), count in ids.items()],
            'unverified': unverified, 'unverified_count': unverified_count}


def _run(command):
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, timeout=120, check=False)
    if result.returncode:
        raise RuntimeError(f'{" ".join(command[:3])} failed: {result.stderr.strip()[:300]}')


def roundtrip(destination, source_inventory, *, destination_guard=None):
    """Copy a tiny representative tree to the actual destination and restore it."""
    token = uuid.uuid4().hex
    probe_location = join(destination, f'.erawan-fidelity-probe-{token}')
    outcomes = {}
    cleanup_error = None
    with tempfile.TemporaryDirectory(prefix='erawan-fidelity-') as temporary:
        root = Path(temporary)
        original, restored = root / 'original', root / 'restored'
        original.mkdir()
        restored.mkdir()
        file_modes = [int(value, 8) for value in source_inventory.get('modes', {}).get('file', {})]
        dir_modes = [int(value, 8) for value in source_inventory.get('modes', {}).get('directory', {})]
        if len(file_modes) > 16 or len(dir_modes) > 16:
            outcomes['modes'] = 'unverified: more than 16 distinct source modes'
            file_modes, dir_modes = file_modes[:16], dir_modes[:16]
        file_modes = file_modes or [0o644]
        for index, mode in enumerate(file_modes):
            path = original / f'mode-{index}'
            path.write_bytes(b'Erawan fidelity probe\n')
            path.chmod(mode & 0o777)
        reference = original / 'mode-0'
        mtime = int(time.time()) - 86400
        os.utime(reference, (mtime, mtime))
        for index, mode in enumerate(dir_modes):
            path = original / f'dir-{index}'
            path.mkdir()
            (path / 'child').write_bytes(b'directory probe')
            path.chmod(mode & 0o777)
            os.utime(path, (mtime, mtime))
        counts = source_inventory.get('counts', {})
        if counts.get('empty_directories'):
            (original / 'empty').mkdir()
        if counts.get('symlinks'):
            (original / 'link').symlink_to('mode-0')
        if counts.get('hardlink_groups'):
            os.link(reference, original / 'hardlink')
        if counts.get('sparse_files'):
            with (original / 'sparse').open('wb') as stream:
                stream.seek(1024 * 1024)
                stream.write(b'x')
        if counts.get('xattrs'):
            try:
                os.setxattr(reference, 'user.erawan_fidelity', b'probe')
            except OSError as exc:
                outcomes['xattrs'] = f'unverified: cannot set source probe xattr: {exc}'
        try:
            if destination_guard:
                destination_guard()
            _run(['rclone', '--links', '--metadata', 'copy', str(original), probe_location])
            if destination_guard:
                destination_guard()
            _run(['rclone', '--links', '--metadata', 'copy', probe_location, str(restored)])
            outcomes['bytes'] = ('preserved' if (restored / 'mode-0').read_bytes() ==
                                 reference.read_bytes() else 'lost')
            copied_identity = (restored / 'mode-0').stat()
            original_identity = reference.stat()
            outcomes['ownership'] = ('preserved' if
                (copied_identity.st_uid, copied_identity.st_gid) ==
                (original_identity.st_uid, original_identity.st_gid) else 'lost')
            outcomes['mtime'] = ('preserved' if abs((restored / 'mode-0').stat().st_mtime -
                                                  reference.stat().st_mtime) < 2 else 'lost')
            if 'modes' not in outcomes:
                outcomes['modes'] = ('preserved' if all(
                    (restored / f'mode-{i}').exists() and
                    stat.S_IMODE((restored / f'mode-{i}').stat().st_mode) == mode & 0o777
                    for i, mode in enumerate(file_modes)) and all(
                    (restored / f'dir-{i}').is_dir() and
                    stat.S_IMODE((restored / f'dir-{i}').stat().st_mode) == mode & 0o777
                    for i, mode in enumerate(dir_modes)) else 'lost')
            if dir_modes:
                outcomes['directory_mtime'] = ('preserved' if all(
                    abs((restored / f'dir-{i}').stat().st_mtime - mtime) < 2
                    for i in range(len(dir_modes))) else 'lost')
            for key, name in (('symlinks', 'link'), ('empty_directories', 'empty')):
                if counts.get(key):
                    path = restored / name
                    survived = ((path.is_symlink() and os.readlink(path) == 'mode-0')
                                if key == 'symlinks' else path.is_dir())
                    outcomes[key] = 'preserved' if survived else 'lost'
            if counts.get('hardlink_groups'):
                one, two = (restored / 'mode-0').stat(), (restored / 'hardlink').stat()
                outcomes['hardlink_groups'] = ('preserved' if one.st_dev == two.st_dev and
                                               one.st_ino == two.st_ino else 'lost')
            if counts.get('sparse_files'):
                info = (restored / 'sparse').stat()
                outcomes['sparse_files'] = ('preserved' if info.st_blocks * 512 < info.st_size
                                            else 'lost')
            if counts.get('xattrs') and 'xattrs' not in outcomes:
                try:
                    value = os.getxattr(restored / 'mode-0', 'user.erawan_fidelity')
                    outcomes['xattrs'] = 'preserved' if value == b'probe' else 'lost'
                except OSError:
                    outcomes['xattrs'] = 'lost'
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            outcomes['roundtrip'] = f'unverified: {exc}'
        finally:
            try:
                if destination_guard:
                    destination_guard()
                # A local probe can reproduce a read-only source directory.
                # Restore owner write/search before rclone purges the disposable
                # tree, otherwise its own mode test strands the probe.
                local_probe = Path(probe_location)
                if local_probe.is_dir() and not local_probe.is_symlink():
                    for directory, _children, _files in os.walk(local_probe, topdown=False):
                        current = Path(directory)
                        current.chmod(stat.S_IMODE(current.stat().st_mode) |
                                      stat.S_IWUSR | stat.S_IXUSR)
                _run(['rclone', '--links', 'purge', probe_location] +
                     (['--drive-use-trash=false'] if backend_type(probe_location) == 'drive' else []))
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                cleanup_error = str(exc)
    if cleanup_error:
        outcomes['cleanup'] = (f'unverified: probe cleanup failed at {probe_location}: '
                               f'{cleanup_error}')
    return outcomes


REMOTE_SOURCE_NOTE = ('not applicable: a remote source lists no mode, owner, extended '
                      'attributes or links; content and modification time are backed up')


def report(source, selected, destination, *, excluded=None, destination_guard=None):
    observed = inventory(source, selected, excluded=excluded)
    outcomes = roundtrip(destination, observed, destination_guard=destination_guard)
    if observed['source_kind'] == 'remote':
        # Inherent to the source type, so it is reported but does not pause the run:
        # no flag could make a remote listing carry attributes (Will, 2026-11-12).
        outcomes['source_attributes'] = REMOTE_SOURCE_NOTE
    counts = observed.get('counts', {})
    if counts.get('acls'):
        outcomes['acls'] = 'unverified: ACL round-trip is not supported by this probe'
    if counts.get('non_user_xattrs'):
        outcomes['non_user_xattrs'] = 'unverified: non-user xattrs are not sampled'
    if counts.get('symlink_metadata'):
        outcomes['symlink_metadata'] = 'unverified: link owner, mode and times are not sampled'
    if counts.get('external_hardlinks'):
        outcomes['external_hardlinks'] = 'lost: selected files also link to paths outside the selection'
    if counts.get('special_bits'):
        outcomes['special_bits'] = 'lost: rclone restore strips setuid, setgid and sticky bits'
    if counts.get('special_files'):
        outcomes['special_files'] = 'lost: device nodes, sockets and FIFOs are not copied'
    identities = observed.get('identities', [])
    if any(item['uid'] != os.geteuid() or item['gid'] != os.getegid()
           for item in identities):
        outcomes['ownership'] = 'unverified: probe cannot create source UID/GID as current user'
    for issue in observed['unverified']:
        outcomes.setdefault('source_inspection', f'unverified: {issue}')
    blockers = {key: value for key, value in outcomes.items()
                if value.startswith(('lost', 'unverified'))}
    return {'version': 1, 'source': str(source), 'destination': destination,
            'observed': observed, 'restore': outcomes, 'blockers': blockers,
            'accepted': False}
