#!/usr/bin/env python3
"""Inventory and compare explicitly selected local folders or rclone prefixes."""

from __future__ import annotations

from dataclasses import dataclass, asdict
import codecs
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
from typing import BinaryIO, Callable, Iterator

from browser import is_remote, normalize_location
from locations import backend_type
from docker_endpoint import binding as docker_binding, host_path as docker_host_path
from docker_endpoint import identity as docker_identity
from docker_endpoint import is_docker, split as split_docker


CHUNK = 1024 * 1024


class FolderError(RuntimeError):
    pass


@dataclass
class Entry:
    path: str
    kind: str
    size: int = 0
    mtime_ns: int | None = None
    ctime_ns: int | None = None
    device: int | None = None
    inode: int | None = None
    mode: int | None = None
    uid: int | None = None
    gid: int | None = None
    target: str | None = None
    remote_id: str | None = None
    remote_modtime: str | None = None
    sha256: str | None = None


@dataclass
class Inventory:
    root: str
    entries: dict[str, Entry]
    root_device: int | None = None
    root_inode: int | None = None
    docker_binding: dict | None = None
    docker_pid: int | None = None


def guard_inventory(item: Inventory) -> None:
    if item.docker_binding is not None:
        docker_host_path(item.root, expected=item.docker_binding,
                         expected_pid=item.docker_pid)


def safe_relative(value: str) -> str:
    if not value or value.startswith('/') or '\0' in value:
        raise FolderError(f'Invalid relative path: {value!r}')
    if any(part in ('', '.', '..') for part in value.split('/')):
        raise FolderError(f'Unsafe relative path: {value!r}')
    return value


def overlap(a: str, b: str) -> bool:
    if is_docker(a) or is_docker(b):
        if is_docker(a) and is_docker(b):
            if docker_binding(a)['container_id'] != docker_binding(b)['container_id']:
                return False
            first, second = split_docker(a)[1], split_docker(b)[1]
            return first == second or first.startswith(second.rstrip('/') + '/') or second.startswith(first.rstrip('/') + '/')
        docker_root = docker_host_path(a if is_docker(a) else b)
        local_root = b if is_docker(a) else a
        try:
            selected = os.stat(docker_root)
            other = os.stat(local_root)
        except OSError:
            return False
        docker_key = (selected.st_dev, selected.st_ino)
        local_key = (other.st_dev, other.st_ino)
        for root, target in ((docker_root, local_key), (local_root, docker_key)):
            current = Path(root)
            boundary = Path('/proc') if root == docker_root else Path('/')
            while current != boundary and current != current.parent:
                details = current.stat()
                if (details.st_dev, details.st_ino) == target:
                    return True
                current = current.parent
        return False
    if is_remote(a) != is_remote(b):
        return False
    if is_remote(a):
        return a == b or a.startswith(b.rstrip('/') + '/') or b.startswith(a.rstrip('/') + '/')
    first, second = Path(a), Path(b)
    return first == second or first.is_relative_to(second) or second.is_relative_to(first)


def validate_roots(roots: list[str], *, for_merge: bool = False) -> list[str]:
    if len(roots) < 2:
        raise FolderError('Choose at least two folder locations')
    for root in roots:
        if not is_remote(str(root)) and not is_docker(root) and Path(root).expanduser().is_symlink():
            raise FolderError(f'A selected root cannot be a symlink: {root}')
    result = [normalize_location(root) for root in roots]
    if len(set(result)) != len(result):
        raise FolderError('The same location was selected more than once')
    for root in result:
        if is_docker(root):
            if not Path(docker_host_path(root)).is_dir():
                raise FolderError(f'Docker folder is missing or inaccessible: {root}')
        elif is_remote(root):
            kind = backend_type(root)
            tail = root.split(':', 1)[1]
            if kind in ('s3', 'smb') and (not tail or tail.startswith('/')):
                raise FolderError('This remote location needs a bucket or share')
        else:
            path = Path(root)
            if not path.is_dir():
                raise FolderError(f'Local folder is missing or inaccessible: {root}')
            if path.is_symlink():
                raise FolderError(f'A selected root cannot be a symlink: {root}')
    if for_merge:
        for index, root in enumerate(result):
            for other in result[index + 1:]:
                if overlap(root, other):
                    raise FolderError(f'Nested or overlapping merge roots are unsafe: {root} and {other}')
    return result


def _local_entry(path: str, info: os.stat_result, relative: str) -> Entry:
    if stat.S_ISDIR(info.st_mode):
        kind = 'directory'
    elif stat.S_ISREG(info.st_mode):
        kind = 'file'
    elif stat.S_ISLNK(info.st_mode):
        kind = 'symlink'
    else:
        kind = 'special'
    return Entry(relative, kind, info.st_size if kind == 'file' else 0,
                 info.st_mtime_ns, info.st_ctime_ns, info.st_dev, info.st_ino,
                 stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid,
                 os.readlink(path) if kind == 'symlink' else None)


def inventory_local(root: str) -> Inventory:
    root_info = os.stat(root, follow_symlinks=False)
    if not stat.S_ISDIR(root_info.st_mode):
        raise FolderError(f'Not a directory: {root}')
    entries: dict[str, Entry] = {}
    pending = [('', root)]
    while pending:
        prefix, directory = pending.pop()
        try:
            with os.scandir(directory) as stream:
                for child in stream:
                    relative = safe_relative(prefix + child.name)
                    try:
                        info = child.stat(follow_symlinks=False)
                        item = _local_entry(child.path, info, relative)
                    except OSError as exc:
                        raise FolderError(f'Cannot stat {child.path}: {exc}') from exc
                    entries[relative] = item
                    if item.kind == 'directory':
                        # Do not follow symlinks; explicit nested roots are
                        # reported by the compare view and blocked for merge.
                        pending.append((relative + '/', child.path))
        except OSError as exc:
            raise FolderError(f'Cannot inventory {directory}: {exc}') from exc
    after = os.stat(root, follow_symlinks=False)
    if (root_info.st_dev, root_info.st_ino) != (after.st_dev, after.st_ino):
        raise FolderError(f'Local root changed during inventory: {root}')
    return Inventory(root, entries, root_info.st_dev, root_info.st_ino)


def iter_json_array(stream: BinaryIO) -> Iterator[dict]:
    """Parse rclone's JSON array incrementally without retaining the full list."""
    utf8 = codecs.getincrementaldecoder('utf-8')('strict')
    decoder = json.JSONDecoder()
    buffer = ''
    pos = 0
    state = 'start'
    eof = False
    while True:
        while pos >= len(buffer) and not eof:
            block = stream.read(65536)
            if block:
                buffer += utf8.decode(block)
            else:
                buffer += utf8.decode(b'', final=True)
                eof = True
        while pos < len(buffer) and buffer[pos].isspace():
            pos += 1
        if state == 'start':
            if pos < len(buffer) and buffer[pos] == '[':
                pos += 1
                state = 'value'
            elif eof:
                raise FolderError('Remote listing was not a JSON array')
            else:
                raise FolderError('Remote listing was not a JSON array')
        elif state == 'value':
            if pos < len(buffer) and buffer[pos] == ']':
                pos += 1
                state = 'end'
            else:
                try:
                    value, end = decoder.raw_decode(buffer, pos)
                except json.JSONDecodeError:
                    if eof:
                        raise FolderError('Remote listing ended inside an entry') from None
                    block = stream.read(65536)
                    if block:
                        buffer += utf8.decode(block)
                    else:
                        buffer += utf8.decode(b'', final=True)
                        eof = True
                    continue
                if not isinstance(value, dict):
                    raise FolderError('Remote listing contained a non-object entry')
                yield value
                pos = end
                state = 'separator'
        elif state == 'separator':
            if pos < len(buffer) and buffer[pos] == ',':
                pos += 1
                state = 'value'
            elif pos < len(buffer) and buffer[pos] == ']':
                pos += 1
                state = 'end'
            elif eof:
                raise FolderError('Remote listing ended before closing bracket')
            else:
                block = stream.read(65536)
                if block:
                    buffer += utf8.decode(block)
                else:
                    buffer += utf8.decode(b'', final=True)
                    eof = True
        else:
            if buffer[pos:].strip():
                raise FolderError('Unexpected data after remote listing')
            if not eof:
                block = stream.read(65536)
                if block:
                    buffer += utf8.decode(block)
                    continue
            return
        if pos > 65536:
            buffer = buffer[pos:]
            pos = 0


def _rclone(argv: list[str], *, capture: bool = True) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(['rclone', *argv], stdin=subprocess.DEVNULL,
                              capture_output=capture, check=False)
    except OSError as exc:
        raise FolderError(f'Could not run rclone: {exc}') from exc


DRIVE_DUPLICATE = ('Google Drive folder holds several files named {path!r}; rename them in '
                   'Drive and run again (Erawan never writes to a Drive root)')
DRIVE_DOCUMENT = ('{path!r} is a Google document (Docs, Sheets or Slides): it has no fixed '
                  'size or checksum, so it cannot be compared or consolidated. Choose a '
                  'folder without Google documents, or copy it with erawan backup run '
                  '--drive-docs export')


def inventory_remote(root: str) -> Inventory:
    from remote_source import GoogleDriveSource
    drive = backend_type(root) == 'drive'
    command = ['rclone', 'lsjson', '--recursive', '--no-mimetype', root]
    if drive:
        # A shortcut can point outside the chosen folder; the Drive source plan skips
        # them everywhere, and so does a directories root.
        command[2:2] = GoogleDriveSource.SKIP_SHORTCUTS
    with tempfile.TemporaryFile() as errors:
        try:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=errors)
        except OSError as exc:
            raise FolderError(f'Could not run rclone: {exc}') from exc
        entries: dict[str, Entry] = {}
        try:
            assert process.stdout is not None
            for record in iter_json_array(process.stdout):
                relative = safe_relative(record.get('Path', ''))
                if relative in entries:
                    raise FolderError(DRIVE_DUPLICATE.format(path=relative) if drive else
                                      f'Remote returned a repeated path: {relative!r}')
                kind = 'directory' if record.get('IsDir') else 'file'
                size = record.get('Size', 0)
                if (drive and kind == 'file' and isinstance(size, int) and
                        GoogleDriveSource.is_document(size)):
                    raise FolderError(DRIVE_DOCUMENT.format(path=relative))
                if kind == 'file' and (not isinstance(size, int) or size < 0):
                    raise FolderError(f'Remote object has no valid size: {relative!r}')
                entries[relative] = Entry(relative, kind, size if kind == 'file' else 0,
                                          remote_id=str(record.get('ID')) if record.get('ID') else None,
                                          remote_modtime=record.get('ModTime'))
            process.stdout.close()
            if process.wait():
                errors.seek(0)
                stderr = errors.read().decode('utf-8', 'replace')
                raise FolderError(f'Cannot inventory {root}: {stderr.strip() or "rclone failed"}')
        except BaseException:
            if process.stdout is not None:
                process.stdout.close()
            if process.poll() is None:
                process.kill()
            process.wait()
            raise
    if not entries:
        raise FolderError(f'Remote prefix is empty or missing; cannot establish its identity: {root}')
    return Inventory(root, entries)


def inventory(root: str) -> Inventory:
    if is_docker(root):
        details = docker_identity(root)
        bound = {key: details[key] for key in ('context', 'daemon', 'endpoint', 'container_id')}
        physical = docker_host_path(root, expected=bound, expected_pid=details['pid'])
        result = inventory_local(physical)
        result.root = root
        result.docker_binding = bound
        result.docker_pid = details['pid']
        guard_inventory(result)
        return result
    return inventory_remote(root) if is_remote(root) else inventory_local(root)


def full_path(root: str, relative: str) -> str:
    safe_relative(relative)
    if is_docker(root):
        return docker_host_path(root.rstrip('/') + '/' + relative)
    return root.rstrip('/') + '/' + relative if is_remote(root) else str(Path(root) / relative)


def _identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def hash_local(path: str, expected: Entry | None = None,
               progress: Callable[[int], None] | None = None) -> str:
    before = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode):
        raise FolderError(f'File changed type: {path}')
    if expected and (before.st_dev, before.st_ino, before.st_size,
                     before.st_mtime_ns, before.st_ctime_ns) != (
                         expected.device, expected.inode, expected.size,
                         expected.mtime_ns, expected.ctime_ns):
        raise FolderError(f'File changed since inventory: {path}')
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    digest = hashlib.sha256()
    try:
        opened = os.fstat(fd)
        if _identity(opened) != _identity(before):
            raise FolderError(f'File changed while opening: {path}')
        while block := os.read(fd, CHUNK):
            digest.update(block)
            if progress is not None:
                progress(len(block))
        if _identity(os.fstat(fd)) != _identity(opened):
            raise FolderError(f'File changed while hashing: {path}')
    finally:
        os.close(fd)
    if _identity(os.stat(path, follow_symlinks=False)) != _identity(before):
        raise FolderError(f'File changed while hashing: {path}')
    return digest.hexdigest()


def remote_stat(path: str) -> dict:
    result = _rclone(['lsjson', '--stat', '--no-mimetype', path])
    if result.returncode:
        raise FolderError(f'Cannot stat remote object {path}: '
                          f'{result.stderr.decode("utf-8", "replace").strip()}')
    try:
        value = json.loads(result.stdout)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise FolderError(f'Invalid remote stat for {path}') from exc
    if not isinstance(value, dict) or value.get('IsDir'):
        raise FolderError(f'Remote object changed type: {path}')
    return value


def same_remote_modtime(listed: str | None, stated: str | None) -> bool:
    """Accept a whole-second stat for a subsecond listing of that second."""
    if listed == stated:
        return True
    if not isinstance(listed, str) or not isinstance(stated, str):
        return False
    try:
        left = datetime.fromisoformat(listed.replace('Z', '+00:00'))
        right = datetime.fromisoformat(stated.replace('Z', '+00:00'))
    except ValueError:
        return False
    if left == right:
        return True
    return (right.microsecond == 0 and
            int(left.timestamp()) == int(right.timestamp()))


def hash_remote(path: str, expected: Entry | None = None) -> str:
    before = remote_stat(path)
    if expected and (before.get('Size') != expected.size or
                     not same_remote_modtime(expected.remote_modtime,
                                             before.get('ModTime')) or
                     (expected.remote_id and str(before.get('ID')) != expected.remote_id)):
        raise FolderError(f'Remote object changed since inventory: {path}')
    with tempfile.TemporaryFile() as errors:
        try:
            process = subprocess.Popen(['rclone', 'cat', path], stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=errors)
        except OSError as exc:
            raise FolderError(f'Could not read remote object {path}: {exc}') from exc
        digest = hashlib.sha256()
        count = 0
        assert process.stdout is not None
        while block := process.stdout.read(CHUNK):
            digest.update(block)
            count += len(block)
        process.stdout.close()
        status = process.wait()
        errors.seek(0)
        error = errors.read().decode('utf-8', 'replace')
        if status or count != before.get('Size'):
            raise FolderError(f'Could not read complete remote object {path}: {error.strip()}')
    after = remote_stat(path)
    if (before.get('Size'), before.get('ModTime'), before.get('ID')) != (
            after.get('Size'), after.get('ModTime'), after.get('ID')):
        raise FolderError(f'Remote object changed while hashing: {path}')
    return digest.hexdigest()


def hash_entry(inv: Inventory, entry: Entry) -> str:
    if entry.kind != 'file':
        raise FolderError('Only regular files can be content-hashed')
    if entry.sha256 is None:
        guard_inventory(inv)
        path = full_path(inv.root, entry.path)
        entry.sha256 = (hash_remote(path, entry) if is_remote(inv.root) else
                        hash_local(path, entry))
        guard_inventory(inv)
    return entry.sha256


def compare(inventories: list[Inventory], *, content_matches: bool = True) -> dict:
    if len(inventories) < 2:
        raise FolderError('Choose at least two folders')
    by_path: dict[str, list[tuple[int, Entry]]] = {}
    by_size: dict[int, list[tuple[int, Entry]]] = {}
    for index, inv in enumerate(inventories):
        for relative, entry in inv.entries.items():
            by_path.setdefault(relative, []).append((index, entry))
            if entry.kind == 'file':
                by_size.setdefault(entry.size, []).append((index, entry))
    needed: set[tuple[int, str]] = set()
    for group in by_path.values():
        files = [(idx, item) for idx, item in group if item.kind == 'file']
        if len(files) > 1 and len({item.size for _, item in files}) == 1:
            needed.update((idx, item.path) for idx, item in files)
    if content_matches:
        for group in by_size.values():
            if len({idx for idx, _ in group}) > 1:
                needed.update((idx, item.path) for idx, item in group)
    for index, relative in sorted(needed):
        hash_entry(inventories[index], inventories[index].entries[relative])
    rows = []
    for relative, group in sorted(by_path.items()):
        kinds = {entry.kind for _, entry in group}
        if len(group) == 1:
            status = 'only'
        elif len(kinds) > 1:
            status = 'type-conflict'
        elif kinds == {'directory'}:
            status = 'directory'
        elif kinds == {'symlink'}:
            status = 'identical-link' if len({e.target for _, e in group}) == 1 else 'link-conflict'
        elif kinds == {'file'}:
            sizes = {e.size for _, e in group}
            status = ('identical' if len(sizes) == 1 and
                      len({e.sha256 for _, e in group}) == 1 else 'content-conflict')
        else:
            status = 'unsupported'
        rows.append({'path': relative, 'status': status,
                     'locations': [index for index, _ in group],
                     'sizes': {str(index): entry.size for index, entry in group},
                     'sha256': {str(index): entry.sha256 for index, entry in group
                                if entry.sha256}})
    coverage = []
    for index, inv in enumerate(inventories):
        files = [entry for entry in inv.entries.values() if entry.kind == 'file']
        total_bytes = sum(entry.size for entry in files)
        pairwise = []
        for other_index, other in enumerate(inventories):
            if index == other_index:
                continue
            digests = {entry.sha256 for entry in other.entries.values()
                       if entry.kind == 'file' and entry.sha256}
            matched = [entry for entry in files if entry.sha256 and entry.sha256 in digests]
            pairwise.append({'root': other_index, 'files': len(matched),
                             'bytes': sum(entry.size for entry in matched)})
        other_digests = {entry.sha256 for other_index, other in enumerate(inventories)
                         if index != other_index for entry in other.entries.values()
                         if entry.kind == 'file' and entry.sha256}
        union = [entry for entry in files if entry.sha256 and entry.sha256 in other_digests]
        coverage.append({'root': index, 'files': len(files), 'bytes': total_bytes,
                         'covered_files': len(union),
                         'covered_bytes': sum(entry.size for entry in union),
                         'pairwise': pairwise})
    return {'version': 1, 'roots': [inv.root for inv in inventories],
            'inventories': [{key: asdict(value) for key, value in inv.entries.items()}
                            for inv in inventories],
            'rows': rows, 'coverage': coverage,
            'content_matches': content_matches,
            'nested_roots': [[i, j] for i, first in enumerate(inventories)
                             for j, second in enumerate(inventories) if i < j and
                             overlap(first.root, second.root)]}


def scan(roots: list[str], *, content_matches: bool = True) -> tuple[list[Inventory], dict]:
    normalized = validate_roots(roots)
    inventories = [inventory(root) for root in normalized]
    return inventories, compare(inventories, content_matches=content_matches)
