"""Copy one batch from a phone's KDE Connect mount into a staging folder.

The job itself (binding, catalog, batches, events, status, resume) is
``adb_transport``'s phone engine; this module is the ``fetch`` step for
``kdeconnect://`` sources.

The phone's SFTP server offers no shell, so the phone cannot hash its own files.
Each file is read once through the sshfs mount: the bytes are hashed while they
are written to the staging copy. The engine then hashes the staged copy again
from the destination filesystem and publishes it only when the two SHA-256
values are equal. That proves the copy holds exactly the bytes read through the
mount. It does not prove those bytes equal the file in the phone's storage,
which only a hash computed on the phone (as adb's ``sha256sum``) could. SSH's
own integrity checks protect the bytes on the way, and ``--verify-mode
content`` reads each file through the mount a second time and requires the
same SHA-256, which catches a file that changed or read differently.

A dropped mount (the phone left Wi-Fi) is remounted and the batch retried once;
a second drop stops the job, which resumes on the next run. Source files are
only ever opened for reading.
"""

from __future__ import annotations

import errno
import hashlib
import os
from pathlib import Path
import shutil

from adb_endpoint import PhoneUnavailable, local_sha256
import kdeconnect_endpoint

BLOCK = 1024 * 1024
# Errors a dropped sshfs mount gives; any other error on a live mount is the file's own.
DROPPED = {errno.ENOTCONN, errno.EIO, errno.ECONNABORTED, errno.ECONNRESET,
           errno.ESHUTDOWN, errno.ETIMEDOUT, errno.EHOSTUNREACH, errno.ENETUNREACH}


def copy_one(source: Path, target: Path, name: str) -> str:
    """Copy one file, hashing the bytes as they are read; return their SHA-256."""
    before = os.stat(source)
    digest = hashlib.sha256()
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(source, 'rb') as reader, open(target, 'xb') as writer:
        for block in iter(lambda: reader.read(BLOCK), b''):
            digest.update(block)
            writer.write(block)
        writer.flush()
        os.fsync(writer.fileno())
    after = os.stat(source)
    if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
        raise RuntimeError(f'{name} changed on the phone during the copy. Nothing was '
                           'deleted; rerun to retry')
    os.utime(target, ns=(before.st_mtime_ns, before.st_mtime_ns))
    return digest.hexdigest()


def fetch(source, batch, staging: Path, mode: str = 'hash') -> dict[str, str]:
    """Copy ``batch`` from the mount into ``staging``; the SHA-256 of each read."""
    for attempt in (1, 2):
        try:
            root = source.root()
            hashes = {}
            for name in batch:
                hashes[name] = copy_one(root / name, staging / name, name)
                if mode == 'content' and local_sha256(root / name) != hashes[name]:
                    raise RuntimeError(f'{name} read differently the second time through '
                                       'KDE Connect. Nothing was deleted; rerun to retry')
            return hashes
        except OSError as exc:
            if exc.errno not in DROPPED and kdeconnect_endpoint.is_live(source.mount_point):
                raise
            if attempt == 2:
                raise PhoneUnavailable(f'the KDE Connect mount dropped again during the batch '
                                       f'({exc.strerror or exc})') from exc
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(parents=True)
            source.remount()
    raise AssertionError('unreachable')
