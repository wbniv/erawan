"""Durable source-attribute signatures for selective metadata refreshes."""

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat

from remote_source import DockerSource, RemoteSource


def local_root(source):
    if isinstance(source, DockerSource):
        return Path(source.rclone_path)
    if isinstance(source, RemoteSource):
        return None
    return Path(source)


def _xattrs(path):
    try:
        names = os.listxattr(path, follow_symlinks=False)
    except OSError as exc:
        return [['unreadable', exc.errno]]
    result = []
    for name in sorted(names):
        try:
            value = os.getxattr(path, name, follow_symlinks=False)
            result.append([os.fsencode(name).hex(), hashlib.sha256(value).hexdigest()])
        except OSError as exc:
            result.append([os.fsencode(name).hex(), 'unreadable', exc.errno])
    return result


def signature(path, *, directory=False):
    """Hash source attributes without storing xattr values in the job state."""
    info = path.lstat()
    fields = [stat.S_IFMT(info.st_mode), stat.S_IMODE(info.st_mode),
              info.st_uid, info.st_gid, _xattrs(path)]
    if not directory:
        fields.extend([info.st_size, info.st_mtime_ns, info.st_ctime_ns])
        if stat.S_ISLNK(info.st_mode):
            fields.append(os.fsencode(os.readlink(path)).hex())
        elif not stat.S_ISREG(info.st_mode):
            raise ValueError(f'Unsupported source file: {path}')
    return hashlib.sha256(json.dumps(fields, separators=(',', ':')).encode()).hexdigest()


def file_signatures(source, selected):
    """Return BLOB-safe virtual-name keys for (virtual, original) pairs."""
    root = local_root(source)
    if root is None:
        return {}
    return {os.fsencode(virtual): signature(root / original)
            for virtual, original in selected}


def directory_signatures(source, originals):
    root = local_root(source)
    if root is None:
        return {}
    directories = {Path('.')}
    for original in originals:
        parent = Path(original).parent
        while parent != Path('.'):
            directories.add(parent)
            parent = parent.parent
    return {os.fsencode(path.as_posix()): signature(root / path, directory=True)
            for path in directories}


def _connect(state):
    connection = sqlite3.connect(state / 'attribute-state.sqlite3')
    connection.execute('CREATE TABLE IF NOT EXISTS file_signatures '
                       '(path BLOB PRIMARY KEY, signature TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS directory_signatures '
                       '(path BLOB PRIMARY KEY, signature TEXT NOT NULL)')
    return connection


def saved(state, kind, keys):
    if kind not in ('file', 'directory'):
        raise ValueError(f'Unknown attribute signature kind: {kind}')
    if not keys:
        return {}
    connection = _connect(state)
    try:
        result = {}
        cursor = connection.cursor()
        for key in keys:
            row = cursor.execute(
                f'SELECT signature FROM {kind}_signatures WHERE path=?',
                (key,)).fetchone()
            if row is not None:
                result[key] = row[0]
        return result
    finally:
        connection.close()


def record(state, kind, signatures):
    if kind not in ('file', 'directory'):
        raise ValueError(f'Unknown attribute signature kind: {kind}')
    if not signatures:
        return
    connection = _connect(state)
    try:
        with connection:
            connection.executemany(
                f'INSERT OR REPLACE INTO {kind}_signatures VALUES (?, ?)',
                signatures.items())
    finally:
        connection.close()
