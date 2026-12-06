#!/usr/bin/env python3
"""Plan and apply keeper-centered folder consolidation without overwrites."""

from __future__ import annotations

import hashlib
import errno
import json
import os
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
import stat
import subprocess
import tempfile
import unicodedata
import uuid

from folder_overlap import (CHUNK, Entry, FolderError, Inventory, full_path,
                            guard_inventory, hash_entry, inventory_local, is_remote,
                            safe_relative, scan, validate_roots)
from docker_endpoint import is_docker
from s3_conditional import ConditionalStore, MAX_SINGLE_PUT
from locations import backend_type, remote_metadata, split_remote

DRIVE_KEEP_BLOCKER = ('Google Drive cannot be a KEEP: conditional writes and version-bound '
                      'deletes exist only for AWS S3 and Cloudflare R2')
DRIVE_FROM_REMOVAL = ('Google Drive FROM is never removed: remote FROM removal needs a '
                      'versioned AWS S3 bucket. Run --apply without '
                      '--delete-sources-after-verify: {root}')


def folded(path: str) -> str:
    return unicodedata.normalize('NFC', path).casefold()


def _same_content(left_inv: Inventory, left: Entry,
                  right_inv: Inventory, right: Entry) -> bool:
    if left.kind != right.kind:
        return False
    if left.kind == 'directory':
        return True
    if left.kind == 'symlink':
        return left.target == right.target
    if left.kind == 'file':
        return left.size == right.size and hash_entry(left_inv, left) == hash_entry(right_inv, right)
    return False


def build_plan(inventories: list[Inventory]) -> dict:
    """Create a reviewable action for every FROM entry; never infer a deletion."""
    if len(inventories) < 2:
        raise FolderError('A merge needs KEEP and at least one FROM folder')
    validate_roots([inv.root for inv in inventories], for_merge=True)
    keep = inventories[0]
    all_paths = set(keep.entries)
    for source in inventories[1:]:
        all_paths.update(source.entries)
    canonical: dict[str, str] = {}
    collisions: set[str] = set()
    for path in sorted(all_paths):
        key = folded(path)
        earlier = canonical.setdefault(key, path)
        if earlier != path:
            collisions.update((earlier, path))
    for path in all_paths:
        parts = path.split('/')
        for end in range(1, len(parts)):
            parent = '/'.join(parts[:end])
            for inv in inventories:
                entry = inv.entries.get(parent)
                if entry is not None and entry.kind != 'directory':
                    collisions.add(path)
                    collisions.add(parent)
    actions = []
    summaries = []
    for index, source in enumerate(inventories[1:], 1):
        counts = {'identical': 0, 'shared': 0, 'new': 0, 'resolved': 0,
                  'conflict': 0, 'directory': 0}
        bytes_to_copy = 0
        for relative, entry in sorted(source.entries.items()):
            existing = keep.entries.get(relative)
            peers = [(other_index, other.entries[relative])
                     for other_index, other in enumerate(inventories[1:], 1)
                     if relative in other.entries]
            if relative in collisions:
                status, reason = 'conflict', 'case, normalization, or ancestor collision'
            elif entry.kind == 'special':
                status, reason = 'conflict', 'unsupported special entry'
            elif existing:
                if _same_content(source, entry, keep, existing):
                    status, reason = 'identical', 'already retained in KEEP'
                else:
                    status, reason = 'conflict', 'KEEP contains a different entry at this path'
            elif any(not _same_content(source, entry, inventories[other_index], peer)
                     for other_index, peer in peers):
                status, reason = 'conflict', 'FROM locations disagree at this missing KEEP path'
            elif entry.kind == 'directory':
                status, reason = 'directory', 'create directory in KEEP'
            elif peers[0][0] == index:
                status, reason = 'new', 'copy into a missing KEEP path'
            else:
                status, reason = 'shared', 'another FROM location supplies this same missing path'
            counts[status] += 1
            if status == 'new' and entry.kind == 'file':
                bytes_to_copy += entry.size
            actions.append({'source': index, 'path': relative, 'kind': entry.kind,
                            'status': status, 'reason': reason,
                            'size': entry.size, 'target': relative,
                            'sha256': entry.sha256})
        files = [e for e in source.entries.values() if e.kind == 'file']
        retained = [action for action in actions if action['source'] == index and
                    action['status'] == 'identical' and action['kind'] == 'file']
        covered_bytes = sum(action['size'] for action in retained)
        total_bytes = sum(e.size for e in files)
        summaries.append({'source': index, 'root': source.root, 'counts': counts,
                          'copy_bytes': bytes_to_copy,
                          'files': len(files), 'bytes': total_bytes,
                          'already_covered_files': len(retained),
                          'already_covered_bytes': covered_bytes,
                          'low_overlap': bool(files and (
                              len(retained) / len(files) < .5 or
                              (total_bytes > 0 and covered_bytes / total_bytes < .5)))})
    # Count each target once, even when several sources have identical content.
    copy_bytes = sum(action['size'] for action in actions if action['status'] == 'new'
                     and action['kind'] == 'file')
    conditional_keep = False
    keep_type = ''
    if is_remote(keep.root):
        name, tail = split_remote(keep.root)
        settings = remote_metadata(name)
        keep_type = settings.get('type', '').lower()
        conditional_keep = (keep_type == 's3' and
                            settings.get('provider', '').lower() in ('aws', 'cloudflare') and
                            '/' in tail and bool(tail.partition('/')[2]))
    return {'version': 1, 'keep': keep.root,
            'keep_entries': {path: item.kind for path, item in keep.entries.items()},
            'from': [inv.root for inv in inventories[1:]],
            'actions': actions, 'sources': summaries,
            'copy_bytes': copy_bytes,
            'conflicts': sum(a['status'] == 'conflict' for a in actions),
            'verification': 'full SHA-256 of source and retained KEEP content',
            'apply_supported': conditional_keep or not (is_remote(keep.root) or is_docker(keep.root)),
            'remote_keep_blocker': (DRIVE_KEEP_BLOCKER if keep_type == 'drive' else
                                    'Conditional publication is unavailable for this remote KEEP'
                                    if is_remote(keep.root) and not conditional_keep else
                                    'Atomic no-clobber creation is unavailable for a Docker KEEP'
                                    if is_docker(keep.root) else None)}


def apply_resolutions(plan: dict, inventories: list[Inventory], records: list[dict]) -> None:
    """Assign fresh KEEP paths to reviewed file, link, or subtree conflicts."""
    if not isinstance(records, list):
        raise FolderError('Resolution file must contain a JSON list')
    actions = {(item['source'], item['path']): item for item in plan['actions']}
    reserved = {folded(path) for inv in inventories for path in inv.entries}
    reserved.update(folded(item['target']) for item in plan['actions']
                    if item['status'] == 'resolved')
    seen = set()
    for record in records:
        if not isinstance(record, dict) or set(record) != {'source', 'path', 'target'}:
            raise FolderError('Each resolution needs source, path, and target')
        source, path, target = record['source'], record['path'], record['target']
        if type(source) is not int or not isinstance(path, str) or not isinstance(target, str):
            raise FolderError('Resolution source must be an index; paths must be strings')
        safe_relative(path)
        safe_relative(target)
        key = (source, path)
        if key in seen:
            raise FolderError(f'Duplicate resolution for FROM {source}: {path!r}')
        seen.add(key)
        action = actions.get(key)
        if action is None or action['status'] != 'conflict':
            raise FolderError(f'Resolution does not name an unresolved conflict: FROM {source} {path!r}')
        subtree = ([item for item in plan['actions'] if item['source'] == source and
                    (item['path'] == path or item['path'].startswith(path + '/'))]
                   if action['kind'] == 'directory' else [action])
        proposed = {item['path']: target + item['path'][len(path):]
                    for item in subtree}
        if any(folded(name) in reserved for name in proposed.values()):
            raise FolderError(f'Resolution target is already used or collides: {target!r}')
        if len({folded(name) for name in proposed.values()}) != len(proposed):
            raise FolderError(f'Resolution subtree has a case or normalization collision: {target!r}')
        for end in range(1, len(target.split('/'))):
            parent = '/'.join(target.split('/')[:end])
            if folded(parent) in reserved and not any(
                    inv.entries.get(parent) is not None and
                    inv.entries[parent].kind == 'directory' for inv in inventories):
                raise FolderError(f'Resolution target has a colliding ancestor: {parent!r}')
            for inv in inventories:
                entry = inv.entries.get(parent)
                if entry is not None and entry.kind != 'directory':
                    raise FolderError(f'Resolution target has a non-directory ancestor: {parent!r}')
        summary = plan['sources'][source - 1]
        for item in subtree:
            reserved.add(folded(proposed[item['path']]))
            if item['status'] == 'conflict':
                plan['conflicts'] -= 1
            summary['counts'][item['status']] -= 1
            item['target'] = proposed[item['path']]
            item['status'] = 'directory' if item['kind'] == 'directory' else 'resolved'
            item['reason'] = 'explicit keep-both subtree resolution'
            summary['counts'][item['status']] += 1
            if item['kind'] == 'file':
                summary['copy_bytes'] += item['size']
                plan['copy_bytes'] += item['size']


def default_journal_path(roots: list[str]) -> Path:
    base = Path(os.environ.get('XDG_STATE_HOME', str(Path.home() / '.local/state')))
    digest = hashlib.sha256(json.dumps(roots, ensure_ascii=True).encode()).hexdigest()[:20]
    return base / 'erawan' / 'merges' / digest / 'journal.json'


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def _begin_run(path: Path, journal: dict, plan: dict, *, delete_sources: bool,
               accept_metadata_loss: bool) -> str:
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    snapshot_path = path.parent / 'runs' / f'{run_id}.json'
    if snapshot_path.exists():
        raise FolderError(f'Merge run snapshot already exists: {snapshot_path}')
    snapshot_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    snapshot = {'version': 1, 'run_id': run_id, 'roots': journal['roots'],
                'plan': plan, 'options': {
                    'delete_sources_after_verify': delete_sources,
                    'accept_metadata_loss': accept_metadata_loss}}
    _write_journal(snapshot_path, snapshot)
    digest = hashlib.sha256(snapshot_path.read_bytes()).hexdigest()
    journal['version'] = 2
    journal['active_run'] = run_id
    journal['events'].append({'action': 'run-start', 'run_id': run_id,
                              'at': _utc_now(), 'snapshot': f'runs/{run_id}.json',
                              'snapshot_sha256': digest})
    _write_journal(path, journal)
    return run_id


def _finish_run(path: Path, journal: dict, run_id: str, outcome: dict) -> dict:
    for source, relative, reason in outcome['blockers']:
        journal['events'].append({'action': 'blocker', 'run_id': run_id,
                                  'at': _utc_now(), 'source': source,
                                  'path': relative, 'reason': reason})
    journal['events'].append({'action': 'run-end', 'run_id': run_id,
                              'at': _utc_now(),
                              'status': 'partial' if outcome['blockers'] else 'complete'})
    journal['active_run'] = None
    _write_journal(path, journal)
    outcome['run_id'] = run_id
    return outcome


def _write_journal(path: Path, data: dict) -> None:
    if data.get('active_run') and data.get('events'):
        latest = data['events'][-1]
        if 'run_id' not in latest:
            latest['run_id'] = data['active_run']
            latest['at'] = _utc_now()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp-' + uuid.uuid4().hex)
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=True, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def recover_removed_roots(journal_path: Path) -> dict:
    """Close the journal window after a verified source root was removed."""
    journal_path = journal_path.expanduser().resolve()
    journal = json.loads(journal_path.read_text())
    roots = journal.get('roots')
    if not isinstance(roots, list) or len(roots) < 2:
        raise FolderError('Merge journal has no valid KEEP/FROM binding')
    keep = roots[0]
    if is_docker(keep) or (not is_remote(keep) and not Path(keep).is_dir()):
        raise FolderError('Root recovery requires the original KEEP folder')
    recovered = []
    for index, source in enumerate(roots[1:], 1):
        if is_remote(source):
            continue
        if os.path.lexists(source):
            continue
        if is_docker(source):
            raise FolderError('Docker source root recovery is unsupported')
        events = [event for event in journal.get('events', [])
                  if event.get('source') == index]
        if any(event.get('action') == 'deleted-root' for event in events):
            continue
        if not any(event.get('action') == 'root-removal-intent' for event in events):
            raise FolderError(f'No durable root-removal intent for FROM {index}: {source}')
        manifest = journal.get('manifests', {}).get(str(index))
        if not isinstance(manifest, dict):
            raise FolderError(f'No original source manifest for FROM {index}')
        deleted = {event.get('path') for event in events
                   if event.get('action') == 'deleted'}
        if deleted != set(manifest):
            raise FolderError(f'Not every FROM {index} entry has a recorded deletion')
        for relative, saved in manifest.items():
            safe_relative(relative)
            entry = Entry(**saved['entry'])
            target = safe_relative(saved['target'])
            if entry.kind == 'file' and not entry.sha256:
                raise FolderError(f'Missing verified digest for FROM {index}: {relative}')
            if not _verified_any_target(keep, target, None, entry):
                raise FolderError(f'Retained content changed for FROM {index}: {relative}')
        intent = next(event for event in reversed(events)
                      if event.get('action') == 'root-removal-intent')
        journal['events'].append({'action': 'deleted-root', 'source': index,
                                  'run_id': intent.get('run_id'), 'at': _utc_now(),
                                  'recovered': True})
        _write_journal(journal_path, journal)
        recovered.append(index)
    remote_recovered = _recover_remote_deletions(journal_path, journal)
    return {'recovered': recovered, 'remote_recovered': remote_recovered,
            'journal': str(journal_path)}


def _open_parent(root_fd: int, relative: str, *, create: bool) -> tuple[int, str]:
    parts = relative.split('/')
    fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            try:
                next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                  dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, dir_fd=fd)
                next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                  dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd, parts[-1]
    except BaseException:
        os.close(fd)
        raise


def _source_parent(source: Inventory, relative: str) -> tuple[int, str]:
    root_fd = os.open(source.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        root = os.fstat(root_fd)
        if (root.st_dev, root.st_ino) != (source.root_device, source.root_inode):
            raise FolderError(f'Source root changed before removal: {source.root}')
        return _open_parent(root_fd, relative, create=False)
    finally:
        os.close(root_fd)


def _copy_to_new_local(root_fd: int, target: str, source: Inventory,
                       entry: Entry) -> str:
    parent_fd, name = _open_parent(root_fd, target, create=True)
    temporary = '.folder-merge-' + uuid.uuid4().hex
    digest = hashlib.sha256()
    count = 0
    temp_fd = None
    errors = None
    try:
        try:
            os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FolderError(f'KEEP path appeared before copy: {target}')
        temp_fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                          0o600, dir_fd=parent_fd)
        path = full_path(source.root, entry.path)
        if is_remote(source.root):
            from folder_overlap import remote_stat
            before = remote_stat(path)
            if before.get('Size') != entry.size or before.get('ModTime') != entry.remote_modtime:
                raise FolderError(f'Remote source changed before copy: {path}')
            errors = tempfile.TemporaryFile()
            process = subprocess.Popen(['rclone', 'cat', path], stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=errors)
            assert process.stdout is not None
            source_stream = process.stdout
        else:
            before = os.stat(path, follow_symlinks=False)
            if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
                    before.st_ctime_ns) != (entry.device, entry.inode, entry.size,
                                            entry.mtime_ns, entry.ctime_ns):
                raise FolderError(f'Local source changed before copy: {path}')
            source_fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            opened = os.fstat(source_fd)
            if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns,
                    opened.st_ctime_ns) != (entry.device, entry.inode, entry.size,
                                            entry.mtime_ns, entry.ctime_ns):
                os.close(source_fd)
                raise FolderError(f'Local source changed while opening: {path}')
            source_stream = os.fdopen(source_fd, 'rb')
            process = None
        try:
            while block := source_stream.read(CHUNK):
                digest.update(block)
                count += len(block)
                view = memoryview(block)
                while view:
                    written = os.write(temp_fd, view)
                    view = view[written:]
            if process is None:
                read_end = os.fstat(source_stream.fileno())
                if (read_end.st_dev, read_end.st_ino, read_end.st_size,
                    read_end.st_mtime_ns, read_end.st_ctime_ns) != (
                        entry.device, entry.inode, entry.size,
                        entry.mtime_ns, entry.ctime_ns):
                    raise FolderError(f'Local source changed during copy: {path}')
        finally:
            source_stream.close()
        if process is not None:
            status = process.wait()
            assert errors is not None
            errors.seek(0)
            error = errors.read().decode('utf-8', 'replace')
            if status:
                raise FolderError(f'Remote read failed for {path}: {error.strip()}')
            from folder_overlap import remote_stat
            after = remote_stat(path)
            if (before.get('Size'), before.get('ModTime'), before.get('ID')) != (
                    after.get('Size'), after.get('ModTime'), after.get('ID')):
                raise FolderError(f'Remote source changed during copy: {path}')
        else:
            after = os.stat(path, follow_symlinks=False)
            if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
                    after.st_ctime_ns) != (entry.device, entry.inode, entry.size,
                                            entry.mtime_ns, entry.ctime_ns):
                raise FolderError(f'Local source changed during copy: {path}')
        if count != entry.size:
            raise FolderError(f'Source length changed during copy: {path}')
        if entry.sha256 and digest.hexdigest() != entry.sha256:
            raise FolderError(f'Source digest changed during copy: {path}')
        if not is_remote(source.root):
            os.fchmod(temp_fd, entry.mode or 0o600)
            os.utime(temp_fd, ns=(entry.mtime_ns, entry.mtime_ns))
        os.fsync(temp_fd)
        os.close(temp_fd)
        temp_fd = None
        # Hard-linking the completed temporary file gives atomic no-clobber
        # publication. A concurrent creator makes link() fail with EEXIST.
        os.link(temporary, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd,
                follow_symlinks=False)
        os.unlink(temporary, dir_fd=parent_fd)
        os.fsync(parent_fd)
        verify_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_fd)
        try:
            verified = hashlib.sha256()
            while block := os.read(verify_fd, CHUNK):
                verified.update(block)
        finally:
            os.close(verify_fd)
        if verified.hexdigest() != digest.hexdigest():
            raise FolderError(f'KEEP verification failed after copy: {target}')
        return digest.hexdigest()
    finally:
        if errors is not None:
            errors.close()
        if temp_fd is not None:
            os.close(temp_fd)
        try:
            os.unlink(temporary, dir_fd=parent_fd)
        except FileNotFoundError:
            pass
        os.close(parent_fd)


def _create_directory(root_fd: int, relative: str) -> bool:
    parent_fd, name = _open_parent(root_fd, relative, create=True)
    created = False
    try:
        try:
            os.mkdir(name, dir_fd=parent_fd)
            created = True
        except FileExistsError:
            info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode):
                raise FolderError(f'KEEP path is not a directory: {relative}')
        os.fsync(parent_fd)
        return created
    finally:
        os.close(parent_fd)


def _create_symlink(root_fd: int, relative: str, target: str) -> None:
    parent_fd, name = _open_parent(root_fd, relative, create=True)
    try:
        os.symlink(target, name, dir_fd=parent_fd)
        os.fsync(parent_fd)
    finally:
        os.close(parent_fd)


def _verified_target(keep: str, relative: str, source: Inventory | None,
                     entry: Entry) -> bool:
    try:
        root_fd = os.open(keep, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except (FileNotFoundError, NotADirectoryError, OSError):
        return False
    try:
        try:
            parent_fd, name = _open_parent(root_fd, relative, create=False)
        except (FileNotFoundError, NotADirectoryError, OSError):
            return False
        try:
            try:
                info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                return False
            if entry.kind == 'directory':
                return stat.S_ISDIR(info.st_mode)
            if entry.kind == 'symlink':
                return stat.S_ISLNK(info.st_mode) and (
                    os.readlink(name, dir_fd=parent_fd) == entry.target)
            if entry.kind != 'file' or not stat.S_ISREG(info.st_mode) or info.st_size != entry.size:
                return False
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_fd)
            except (FileNotFoundError, OSError):
                return False
            try:
                opened = os.fstat(fd)
                if (opened.st_dev, opened.st_ino, opened.st_size) != (
                        info.st_dev, info.st_ino, info.st_size):
                    return False
                digest = hashlib.sha256()
                while block := os.read(fd, CHUNK):
                    digest.update(block)
                after = os.fstat(fd)
                if (after.st_dev, after.st_ino, after.st_size,
                        after.st_mtime_ns, after.st_ctime_ns) != (
                        opened.st_dev, opened.st_ino, opened.st_size,
                        opened.st_mtime_ns, opened.st_ctime_ns):
                    return False
            finally:
                os.close(fd)
            final = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            if (final.st_dev, final.st_ino, final.st_size) != (
                    info.st_dev, info.st_ino, info.st_size):
                return False
            expected = hash_entry(source, entry) if source is not None else entry.sha256
            return expected is not None and digest.hexdigest() == expected
        finally:
            os.close(parent_fd)
    finally:
        os.close(root_fd)


def _verified_any_target(keep: str, relative: str, source: Inventory | None,
                         entry: Entry) -> bool:
    if not is_remote(keep):
        return _verified_target(keep, relative, source, entry)
    if entry.kind != 'file':
        return False
    from folder_overlap import hash_remote, remote_stat
    path = full_path(keep, relative)
    try:
        current = remote_stat(path)
        if current.get('Size') != entry.size:
            return False
        expected = hash_entry(source, entry) if source is not None else entry.sha256
        return expected is not None and hash_remote(path) == expected
    except FolderError:
        return False


def _stage_source(source: Inventory, entry: Entry, directory: Path) -> tuple[Path, str]:
    """Stream one unchanged source file to private state and verify its digest."""
    if entry.kind != 'file' or entry.size > MAX_SINGLE_PUT or is_docker(source.root):
        raise FolderError('Object-store upload needs an ordinary file of at most 5 GB')
    fd, filename = tempfile.mkstemp(prefix='object-', dir=directory)
    staged = Path(filename)
    digest = hashlib.sha256()
    process = None
    errors = None
    try:
        if is_remote(source.root):
            from folder_overlap import remote_stat
            path = full_path(source.root, entry.path)
            hash_entry(source, entry)
            before = remote_stat(path)
            if (before.get('Size'), before.get('ModTime'), str(before.get('ID'))) != (
                    entry.size, entry.remote_modtime, str(entry.remote_id)):
                raise FolderError(f'Remote source changed before upload: {entry.path}')
            errors = tempfile.TemporaryFile()
            process = subprocess.Popen(['rclone', 'cat', path], stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=errors)
            stream = process.stdout
        else:
            parent, name = _source_parent(source, entry.path)
            try:
                source_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
            finally:
                os.close(parent)
            opened = os.fstat(source_fd)
            if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns,
                    opened.st_ctime_ns) != (entry.device, entry.inode, entry.size,
                                            entry.mtime_ns, entry.ctime_ns):
                os.close(source_fd)
                raise FolderError(f'Local source changed before upload: {entry.path}')
            stream = os.fdopen(source_fd, 'rb')
        assert stream is not None
        count = 0
        try:
            while block := stream.read(CHUNK):
                digest.update(block)
                count += len(block)
                view = memoryview(block)
                while view:
                    view = view[os.write(fd, view):]
            if process is None:
                after = os.fstat(stream.fileno())
                if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
                        after.st_ctime_ns) != (entry.device, entry.inode, entry.size,
                                                entry.mtime_ns, entry.ctime_ns):
                    raise FolderError(f'Local source changed during upload: {entry.path}')
        finally:
            stream.close()
        if process is not None:
            status = process.wait()
            errors.close()
            after = remote_stat(path)
            if status or (before.get('Size'), before.get('ModTime'), before.get('ID')) != (
                    after.get('Size'), after.get('ModTime'), after.get('ID')):
                raise FolderError(f'Remote source changed during upload: {entry.path}')
        else:
            parent, name = _source_parent(source, entry.path)
            try:
                after = os.stat(name, dir_fd=parent, follow_symlinks=False)
            finally:
                os.close(parent)
            if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
                    after.st_ctime_ns) != (entry.device, entry.inode, entry.size,
                                            entry.mtime_ns, entry.ctime_ns):
                raise FolderError(f'Local source changed during upload: {entry.path}')
        if count != entry.size or (entry.sha256 and entry.sha256 != digest.hexdigest()):
            raise FolderError(f'Source content changed during upload: {entry.path}')
        os.fsync(fd)
        entry.sha256 = digest.hexdigest()
        return staged, entry.sha256
    except BaseException:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        if errors is not None:
            errors.close()
        staged.unlink(missing_ok=True)
        raise
    finally:
        os.close(fd)


def _apply_remote_keep(inventories: list[Inventory], plan: dict, journal_path: Path,
                       journal: dict, store: ConditionalStore, *, delete_sources: bool,
                       accept_metadata_loss: bool) -> dict:
    keep = inventories[0].root
    copied = verified = deleted = 0
    blockers = []
    with tempfile.TemporaryDirectory(prefix='stage-', dir=journal_path.parent) as staging:
        os.chmod(staging, 0o700)
        for action in plan['actions']:
            index, relative, target = action['source'], action['path'], action['target']
            source = inventories[index]
            entry = source.entries[relative]
            if action['status'] == 'conflict':
                blockers.append((index, relative, action['reason']))
                continue
            if entry.kind == 'directory':
                # Prefixes exist through their objects; empty folders have no
                # retained counterpart and cannot pass deletion preflight.
                if not any(p.startswith(relative + '/') for p in source.entries):
                    blockers.append((index, relative, 'empty directory cannot be retained in object storage'))
                else:
                    journal['events'].append({'action': 'represented-by-prefix',
                                              'source': index, 'path': relative,
                                              'target': target})
                    _write_journal(journal_path, journal)
                continue
            if entry.kind != 'file':
                blockers.append((index, relative, 'object-store KEEP cannot retain this entry type'))
                continue
            guard_inventory(source)
            try:
                if action['status'] in ('new', 'resolved'):
                    if not _verified_any_target(keep, target, source, entry):
                        staged, _ = _stage_source(source, entry, Path(staging))
                        try:
                            if store.put_new(target, staged):
                                copied += 1
                                journal['events'].append({'action': 'published',
                                                          'source': index, 'path': relative,
                                                          'target': target, 'kind': entry.kind,
                                                          'size': entry.size})
                                _write_journal(journal_path, journal)
                        finally:
                            staged.unlink(missing_ok=True)
                if not _verified_any_target(keep, target, source, entry):
                    blockers.append((index, relative, 'KEEP object appeared or failed full verification'))
                    continue
            except FolderError as exc:
                blockers.append((index, relative, str(exc)))
                continue
            verified += 1
            journal['events'].append({'action': 'verified', 'source': index,
                                      'path': relative, 'target': target,
                                      'sha256': entry.sha256})
            _write_journal(journal_path, journal)
    if delete_sources:
        for index, source in enumerate(inventories[1:], 1):
            if is_remote(source.root):
                try:
                    deleted += _delete_aws_source(inventories, plan, index, journal_path,
                                                  journal, blockers,
                                                  accept_metadata_loss=accept_metadata_loss)
                except FolderError as exc:
                    blockers.append((index, '.', str(exc)))
            else:
                blockers.append((index, '.', 'local source removal into object storage is unavailable'))
    return {'copied': copied, 'verified': verified, 'deleted': deleted,
            'blockers': blockers, 'journal': str(journal_path)}


def _check_object_store_aliases(keep_store: ConditionalStore,
                                inventories: list[Inventory]) -> None:
    for source in inventories[1:]:
        if not is_remote(source.root):
            continue
        name, _ = split_remote(source.root)
        settings = remote_metadata(name)
        if (settings.get('type', '').lower(), settings.get('provider', '').lower()) not in (
                ('s3', 'aws'), ('s3', 'cloudflare')):
            continue
        other = ConditionalStore(source.root)
        if (other.provider, other.bucket, other.endpoint) != (
                keep_store.provider, keep_store.bucket, keep_store.endpoint):
            continue
        if (other.prefix.startswith(keep_store.prefix) or
                keep_store.prefix.startswith(other.prefix)):
            raise FolderError('KEEP and FROM object-store prefixes overlap through remote aliases')


def _digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while block := stream.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def _version_bytes_match(store: ConditionalStore, relative: str, version: str,
                         expected: str, stage_dir: Path) -> bool:
    fd, name = tempfile.mkstemp(prefix='version-', dir=stage_dir)
    os.close(fd)
    path = Path(name)
    try:
        store.get_version(relative, version, path)
        return _digest_file(path) == expected
    finally:
        path.unlink(missing_ok=True)


def _delete_aws_source(inventories: list[Inventory], plan: dict, index: int,
                       journal_path: Path, journal: dict, blockers: list,
                       *, accept_metadata_loss: bool) -> int:
    source = inventories[index]
    if any(issue[0] == index for issue in blockers):
        return 0
    store = ConditionalStore(source.root)
    if store.provider != 'aws' or not store.versioning_enabled():
        raise FolderError('Remote FROM removal requires a versioned AWS S3 bucket')
    if not accept_metadata_loss:
        raise FolderError('Object-store metadata differs; add --accept-metadata-loss after review')
    if any(entry.kind != 'file' for entry in source.entries.values()):
        raise FolderError('Remote FROM removal requires file objects only')
    actions = {item['path']: item for item in plan['actions'] if item['source'] == index}
    snapshot = journal.setdefault('remote_manifests', {}).get(str(index))
    if snapshot is None:
        snapshot = {}
        with tempfile.TemporaryDirectory(prefix='versions-', dir=journal_path.parent) as directory:
            for relative, entry in source.entries.items():
                target = actions[relative]['target']
                if not _verified_any_target(inventories[0].root, target, source, entry):
                    raise FolderError(f'Retained content failed remote deletion preflight: {relative}')
                head = store.head(relative)
                version, etag = head.get('VersionId'), head.get('ETag')
                if not version or version == 'null' or not etag:
                    raise FolderError(f'No exact version identity for remote source: {relative}')
                if not _version_bytes_match(store, relative, version, entry.sha256,
                                            Path(directory)):
                    raise FolderError(f'Remote source version differs from inventory: {relative}')
                if store.head(relative).get('VersionId') != version:
                    raise FolderError(f'Remote source changed during preflight: {relative}')
                snapshot[relative] = {'entry': asdict(entry), 'target': target,
                                      'version': version, 'etag': etag}
        journal['remote_manifests'][str(index)] = snapshot
        journal.setdefault('remote_manifest_runs', {})[str(index)] = journal.get('active_run')
        _write_journal(journal_path, journal)
    elif set(snapshot) != set(source.entries):
        raise FolderError('Remote source membership differs from deletion journal; use --recover-journal')
    return _run_remote_manifest(journal_path, journal, index, store)


def _run_remote_manifest(journal_path: Path, journal: dict, index: int,
                         store: ConditionalStore) -> int:
    snapshot = journal['remote_manifests'][str(index)]
    run_id = journal.get('active_run') or journal.get('remote_manifest_runs', {}).get(str(index))
    completed = {event['path'] for event in journal['events']
                 if event.get('source') == index and event.get('action') == 'deleted-version'}
    count = 0
    with tempfile.TemporaryDirectory(prefix='versions-', dir=journal_path.parent) as directory:
        for relative, saved in sorted(snapshot.items()):
            entry = Entry(**saved['entry'])
            if not entry.sha256 or not _verified_any_target(journal['roots'][0],
                                                             saved['target'], None, entry):
                raise FolderError(f'Retained content changed before remote deletion: {relative}')
            if relative in completed:
                _require_source_key_absent(store, relative)
                continue
            version = saved['version']
            try:
                head = store.head(relative, version)
            except FolderError as exc:
                if str(exc) != 'head-object: object missing':
                    raise
                if not any(event.get('source') == index and event.get('path') == relative and
                           event.get('action') == 'deleting-version' for event in journal['events']):
                    raise FolderError(f'Source version disappeared without a deletion intent: {relative}')
                journal['events'].append({'action': 'deleted-version', 'source': index,
                                          'path': relative, 'version': version,
                                          'run_id': run_id, 'at': _utc_now(),
                                          'recovered': True})
                _write_journal(journal_path, journal)
                _require_source_key_absent(store, relative)
                count += 1
                continue
            if head.get('ETag') != saved['etag'] or not _version_bytes_match(
                    store, relative, version, entry.sha256, Path(directory)):
                raise FolderError(f'Source version changed before deletion: {relative}')
            # Never remove a newly published current version. Deleting the
            # recorded version leaves all other versions untouched.
            if store.head(relative).get('VersionId') != version:
                raise FolderError(f'A newer source version is current: {relative}')
            journal['events'].append({'action': 'deleting-version', 'source': index,
                                      'path': relative, 'version': version,
                                      'run_id': run_id, 'at': _utc_now()})
            _write_journal(journal_path, journal)
            store.delete_version(relative, version)
            journal['events'].append({'action': 'deleted-version', 'source': index,
                                      'path': relative, 'version': version,
                                      'run_id': run_id, 'at': _utc_now()})
            _write_journal(journal_path, journal)
            _require_source_key_absent(store, relative)
            count += 1
    return count


def _require_source_key_absent(store: ConditionalStore, relative: str) -> None:
    try:
        store.head(relative)
    except FolderError as exc:
        if str(exc) == 'head-object: object missing':
            return
        raise
    raise FolderError(f'Remote source key remains after exact version deletion: {relative}')


def _recover_remote_deletions(journal_path: Path, journal: dict) -> dict[int, int]:
    recovered = {}
    for key in journal.get('remote_manifests', {}):
        index = int(key)
        source = journal['roots'][index]
        store = ConditionalStore(source)
        if store.provider != 'aws' or not store.versioning_enabled():
            raise FolderError('Remote deletion recovery requires versioned AWS S3')
        recovered[index] = _run_remote_manifest(journal_path, journal, index, store)
    return recovered


def _metadata_preserved(source: Inventory, entry: Entry, keep: str,
                        target: str) -> bool:
    if is_remote(source.root):
        return False
    original = os.stat(full_path(source.root, entry.path), follow_symlinks=False)
    retained = os.stat(full_path(keep, target), follow_symlinks=False)
    if (stat.S_IMODE(original.st_mode), original.st_uid, original.st_gid,
        original.st_mtime_ns) != (stat.S_IMODE(retained.st_mode), retained.st_uid,
                                 retained.st_gid, retained.st_mtime_ns):
        return False
    if hasattr(os, 'listxattr'):
        original_path = full_path(source.root, entry.path)
        retained_path = full_path(keep, target)
        try:
            names = set(os.listxattr(original_path, follow_symlinks=False)) | set(
                os.listxattr(retained_path, follow_symlinks=False))
            if any(os.getxattr(original_path, name, follow_symlinks=False) !=
                   os.getxattr(retained_path, name, follow_symlinks=False)
                   for name in names):
                return False
        except OSError:
            return False
    return True


def _check_keep_publication(root_fd: int) -> None:
    """Probe the exact primitives used for no-clobber publication on this mount."""
    base = '.erawan-capability-' + uuid.uuid4().hex
    linked = base + '-linked'
    symlink = base + '-symlink'
    created = []
    try:
        descriptor = os.open(base, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=root_fd)
        created.append(base)
        try:
            os.write(descriptor, b'capability probe')
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        try:
            duplicate = os.open(base, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                                0o600, dir_fd=root_fd)
        except FileExistsError:
            pass
        else:
            os.close(duplicate)
            raise FolderError('KEEP filesystem did not honor O_EXCL')
        os.link(base, linked, src_dir_fd=root_fd, dst_dir_fd=root_fd,
                follow_symlinks=False)
        created.append(linked)
        try:
            os.link(base, linked, src_dir_fd=root_fd, dst_dir_fd=root_fd,
                    follow_symlinks=False)
        except FileExistsError:
            pass
        else:
            raise FolderError('KEEP filesystem did not prevent hard-link overwrite')
        os.symlink(base, symlink, dir_fd=root_fd)
        created.append(symlink)
        try:
            descriptor = os.open(symlink, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=root_fd)
        except OSError as exc:
            if exc.errno != errno.ELOOP:
                raise
        else:
            os.close(descriptor)
            raise FolderError('KEEP filesystem did not honor O_NOFOLLOW')
        os.fsync(root_fd)
    except OSError as exc:
        raise FolderError(f'KEEP filesystem lacks safe no-clobber operations: {exc}') from exc
    finally:
        for name in reversed(created):
            try:
                os.unlink(name, dir_fd=root_fd)
            except FileNotFoundError:
                pass
        os.fsync(root_fd)


def apply_plan(inventories: list[Inventory], plan: dict, *,
               journal_path: Path | None = None,
               delete_sources: bool = False,
               accept_metadata_loss: bool = False) -> dict:
    keep = inventories[0].root
    if is_docker(keep):
        raise FolderError('Applying to this KEEP is disabled: atomic no-clobber creation is unavailable')
    # Refuse Drive before any copy, journal or rclone write, not after the copies.
    if is_remote(keep) and backend_type(keep) == 'drive':
        raise FolderError(DRIVE_KEEP_BLOCKER)
    if delete_sources:
        for source in inventories[1:]:
            if is_remote(source.root) and backend_type(source.root) == 'drive':
                raise FolderError(DRIVE_FROM_REMOVAL.format(root=source.root))
    remote_store = ConditionalStore(keep) if is_remote(keep) else None
    if remote_store is not None:
        _check_object_store_aliases(remote_store, inventories)
    if not is_remote(keep):
        probe_root = os.open(keep, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            details = os.fstat(probe_root)
            if (details.st_dev, details.st_ino) != (inventories[0].root_device,
                                                    inventories[0].root_inode):
                raise FolderError('KEEP root changed since comparison')
            _check_keep_publication(probe_root)
        finally:
            os.close(probe_root)
    journal_path = journal_path or default_journal_path([inv.root for inv in inventories])
    resolved_journal = journal_path.expanduser().resolve()
    for inv in inventories:
        if not is_remote(inv.root) and not is_docker(inv.root) and resolved_journal.is_relative_to(Path(inv.root)):
            raise FolderError(f'Merge journal must be outside every selected root: {resolved_journal}')
    journal_path = resolved_journal
    if journal_path.exists():
        journal = json.loads(journal_path.read_text())
        if journal.get('roots') != [inv.root for inv in inventories]:
            raise FolderError(f'Merge journal belongs to different roots: {journal_path}')
        if journal.get('version') != 2:
            raise FolderError('Older merge journal format is unsupported; choose a new --journal path')
    else:
        journal = {'version': 2, 'roots': [inv.root for inv in inventories], 'events': []}
        _write_journal(journal_path, journal)
    run_id = _begin_run(journal_path, journal, plan, delete_sources=delete_sources,
                        accept_metadata_loss=accept_metadata_loss)
    if is_remote(keep):
        assert remote_store is not None
        outcome = _apply_remote_keep(inventories, plan, journal_path, journal, remote_store,
                                     delete_sources=delete_sources,
                                     accept_metadata_loss=accept_metadata_loss)
        return _finish_run(journal_path, journal, run_id, outcome)
    root_fd = os.open(keep, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    copied = verified = deleted = 0
    blockers = []
    try:
        # Directories before files, with parents before children.
        actions = sorted(plan['actions'], key=lambda a: (a['kind'] != 'directory',
                       a['path'].count('/'), a['path'], a['source']))
        for action in actions:
            if action['status'] == 'conflict':
                blockers.append((action['source'], action['path'], action['reason']))
                continue
            source = inventories[action['source']]
            guard_inventory(source)
            entry = source.entries[action['path']]
            if action['status'] == 'directory':
                if _create_directory(root_fd, action['target']):
                    journal['events'].append({'action': 'created-directory',
                                              'source': action['source'],
                                              'path': action['path'],
                                              'target': action['target']})
                    _write_journal(journal_path, journal)
            elif action['status'] in ('new', 'resolved'):
                target_path = full_path(keep, action['target'])
                if os.path.lexists(target_path):
                    if not _verified_target(keep, action['target'], source, entry):
                        blockers.append((action['source'], action['path'], 'KEEP path appeared'))
                        continue
                elif entry.kind == 'file':
                    entry.sha256 = _copy_to_new_local(root_fd, action['target'], source, entry)
                    copied += 1
                    journal['events'].append({'action': 'published',
                                              'source': action['source'], 'path': action['path'],
                                              'target': action['target'], 'kind': entry.kind,
                                              'size': entry.size})
                    _write_journal(journal_path, journal)
                elif entry.kind == 'symlink':
                    _create_symlink(root_fd, action['target'], entry.target or '')
                    copied += 1
                    journal['events'].append({'action': 'published',
                                              'source': action['source'], 'path': action['path'],
                                              'target': action['target'], 'kind': entry.kind,
                                              'size': entry.size})
                    _write_journal(journal_path, journal)
            if not _verified_target(keep, action['target'], source, entry):
                blockers.append((action['source'], action['path'], 'full verification failed'))
                continue
            verified += 1
            journal['events'].append({'action': 'verified', 'source': action['source'],
                                      'path': action['path'], 'target': action['target'],
                                      'sha256': entry.sha256})
            _write_journal(journal_path, journal)
        if delete_sources:
            for index, source in enumerate(inventories[1:], 1):
                if is_remote(source.root):
                    try:
                        deleted += _delete_aws_source(inventories, plan, index,
                                                      journal_path, journal, blockers,
                                                      accept_metadata_loss=accept_metadata_loss)
                    except FolderError as exc:
                        blockers.append((index, '.', str(exc)))
                    continue
                if is_docker(source.root):
                    blockers.append((index, '.', 'Docker FROM deletion is unavailable'))
                    continue
                source_blockers = [issue for issue in blockers if issue[0] == index]
                if source_blockers:
                    continue
                if os.path.ismount(source.root):
                    blockers.append((index, '.', 'source root is a mount point'))
                    continue
                action_targets = {item['path']: item['target'] for item in plan['actions']
                                  if item['source'] == index}
                manifests = journal.setdefault('manifests', {})
                snapshot = manifests.get(str(index))
                if snapshot is None:
                    if any(event.get('source') == index and event.get('action') in
                           ('deleting', 'deleted') for event in journal['events']):
                        blockers.append((index, '.', 'deletion journal lacks its original manifest'))
                        continue
                    snapshot = {relative: {'entry': asdict(entry),
                                           'target': action_targets[relative]}
                                for relative, entry in source.entries.items()}
                    manifests[str(index)] = snapshot
                    _write_journal(journal_path, journal)
                else:
                    current_paths = set(source.entries)
                    expected_paths = set(snapshot)
                    intents = {event['path'] for event in journal['events']
                               if event.get('source') == index and
                               event.get('action') in ('deleting', 'deleted')}
                    if (current_paths - expected_paths or
                            (expected_paths - current_paths) - intents):
                        blockers.append((index, '.', 'source membership differs from deletion journal'))
                        continue
                    mismatch = None
                    for relative, entry in source.entries.items():
                        original = Entry(**snapshot[relative]['entry'])
                        if (action_targets.get(relative) != snapshot[relative]['target'] or
                                (entry.device, entry.inode, entry.kind) !=
                                (original.device, original.inode, original.kind) or
                                (entry.kind != 'directory' and
                                 (entry.size, entry.mtime_ns, entry.ctime_ns) !=
                                 (original.size, original.mtime_ns, original.ctime_ns)) or
                                (entry.kind == 'file' and original.sha256 is not None and
                                 hash_entry(source, entry) != original.sha256)):
                            mismatch = relative
                            break
                    if mismatch:
                        blockers.append((index, mismatch, 'source changed since deletion journal'))
                        continue
                    completed = {event['path'] for event in journal['events']
                                 if event.get('source') == index and
                                 event.get('action') == 'deleted'}
                    for relative in expected_paths - current_paths:
                        original = Entry(**snapshot[relative]['entry'])
                        if not _verified_target(keep, snapshot[relative]['target'],
                                                None, original):
                            mismatch = relative
                            break
                        if relative not in completed:
                            journal['events'].append({'action': 'deleted',
                                                      'source': index, 'path': relative,
                                                      'recovered': True})
                            _write_journal(journal_path, journal)
                    if mismatch:
                        blockers.append((index, mismatch, 'retained copy changed during deletion recovery'))
                        continue
                # A source is eligible only when every one of its entries has
                # passed the full content and metadata gates. Preflight the
                # entire folder before the first unlink.
                preflight_issue = None
                current_root = os.stat(source.root, follow_symlinks=False)
                if (current_root.st_dev, current_root.st_ino) != (
                        source.root_device, source.root_inode):
                    preflight_issue = (index, '.', 'source mount changed before removal')
                else:
                    current_paths = set(inventory_local(source.root).entries)
                    if current_paths != set(source.entries):
                        preflight_issue = (index, '.', 'source membership changed before removal')
                if preflight_issue is None:
                    for relative, entry in source.entries.items():
                        path = full_path(source.root, relative)
                        action = next((item for item in plan['actions'] if
                                       item['source'] == index and item['path'] == relative), None)
                        target = action['target'] if action else relative
                        if not _verified_target(keep, target, source, entry):
                            preflight_issue = (index, relative, 'retained copy failed pre-removal verification')
                            break
                        parent_fd, name = _source_parent(source, relative)
                        try:
                            current = os.stat(name, dir_fd=parent_fd,
                                              follow_symlinks=False)
                        finally:
                            os.close(parent_fd)
                        if (current.st_dev, current.st_ino, current.st_mtime_ns,
                            current.st_ctime_ns) != (entry.device, entry.inode,
                                                     entry.mtime_ns, entry.ctime_ns):
                            preflight_issue = (index, relative, 'source changed before removal')
                            break
                        if not accept_metadata_loss and not _metadata_preserved(
                                source, entry, keep, target):
                            preflight_issue = (index, relative, 'metadata differs; use --accept-metadata-loss after review')
                            break
                if preflight_issue:
                    blockers.append(preflight_issue)
                    continue
                for relative, entry in sorted(source.entries.items(),
                                              key=lambda pair: (-pair[0].count('/'), pair[0])):
                    target = action_targets[relative]
                    if not _verified_target(keep, target, source, entry):
                        blockers.append((index, relative, 'retained copy changed before removal'))
                        break
                    parent_fd, name = _source_parent(source, relative)
                    try:
                        current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
                        # Removing children updates their parent directory's
                        # times. Check its inode and device, but compare times
                        # only for files and links.
                        changed = ((current.st_dev, current.st_ino) !=
                                   (entry.device, entry.inode) or
                                   (entry.kind != 'directory' and
                                    (current.st_mtime_ns, current.st_ctime_ns) !=
                                    (entry.mtime_ns, entry.ctime_ns)))
                        if changed:
                            blockers.append((index, relative, 'source changed before removal'))
                            break
                        if (entry.kind != 'directory' and not accept_metadata_loss and
                                not _metadata_preserved(source, entry, keep, target)):
                            blockers.append((index, relative, 'metadata differs; use --accept-metadata-loss after review'))
                            break
                        journal['events'].append({'action': 'deleting', 'source': index,
                                                  'path': relative})
                        _write_journal(journal_path, journal)
                        if entry.kind == 'directory':
                            os.rmdir(name, dir_fd=parent_fd)
                        else:
                            os.unlink(name, dir_fd=parent_fd)
                    finally:
                        os.close(parent_fd)
                    deleted += 1
                    journal['events'].append({'action': 'deleted', 'source': index,
                                              'path': relative})
                    _write_journal(journal_path, journal)
                else:
                    journal['events'].append({'action': 'root-removal-intent',
                                              'source': index})
                    _write_journal(journal_path, journal)
                    os.rmdir(source.root)
                    journal['events'].append({'action': 'deleted-root', 'source': index})
                    _write_journal(journal_path, journal)
    finally:
        os.close(root_fd)
    return _finish_run(journal_path, journal, run_id,
                       {'copied': copied, 'verified': verified, 'deleted': deleted,
                        'blockers': blockers, 'journal': str(journal_path)})


def plan_from_roots(keep: str, sources: list[str],
                    resolutions: list[dict] | None = None) -> tuple[list[Inventory], dict]:
    roots = validate_roots([keep, *sources], for_merge=True)
    inventories, _ = scan(roots, content_matches=False)
    plan = build_plan(inventories)
    if resolutions is not None:
        apply_resolutions(plan, inventories, resolutions)
    return inventories, plan
