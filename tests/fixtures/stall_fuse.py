#!/usr/bin/env python3
"""A FUSE filesystem that stalls like a half-dead sshfs mount, without root.

Usage: stall_fuse.py MOUNTPOINT HOLD_SECONDS [FSNAME]

Mounts MOUNTPOINT through the setuid ``fusermount3`` (the way sshfs does), answers
the kernel's INIT, then holds every later request unanswered for HOLD_SECONDS, as
sshfs does while its ssh link is dead. After that it answers every request, held
or new, with EIO, as sshfs does once ssh has given up. FSNAME (default
``kdeconnect@127.0.0.1:/``) becomes the mount table's source field, so the row
reads like KDE Connect's own.

A process that stats the mount while it is held waits in the kernel. Once the
request has been read by this server, even SIGKILL cannot end that wait
(fs/fuse/dev.c, request_wait_answer). That is the behaviour under test.

Prints ``ready`` once the mount is initialised, ``held OPCODE`` for each request it
holds and ``released`` when the hold ends. Runs until SIGTERM; the caller unmounts
with ``fusermount3 -u -z MOUNTPOINT``.
"""

import errno
import os
import select
import signal
import socket
import struct
import subprocess
import sys
import time

FUSE_INIT = 26
FUSE_INTERRUPT = 36
FUSE_FORGET, FUSE_BATCH_FORGET = 2, 42  # never answered, by the protocol
HEADER = struct.Struct('=IIQQIIIHH')  # fuse_in_header
REPLY = struct.Struct('=IiQ')  # fuse_out_header


def mount(point: str, fsname: str) -> int:
    """Mount through fusermount3 and return the /dev/fuse descriptor it passes back."""
    ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    env = dict(os.environ, _FUSE_COMMFD=str(theirs.fileno()))
    helper = subprocess.run(
        ['fusermount3', '-o', f'fsname={fsname},subtype=stall,ro', '--', point],
        env=env, pass_fds=(theirs.fileno(),), stdin=subprocess.DEVNULL, check=False)
    theirs.close()
    if helper.returncode:
        raise SystemExit(f'fusermount3 failed with exit {helper.returncode}')
    _, ancillary, _, _ = ours.recvmsg(1, socket.CMSG_LEN(4))
    ours.close()
    for level, kind, data in ancillary:
        if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
            return struct.unpack('=i', data[:4])[0]
    raise SystemExit('fusermount3 passed no descriptor')


def reply(fd: int, unique: int, error: int = 0, body: bytes = b'') -> None:
    try:
        os.write(fd, REPLY.pack(REPLY.size + len(body), error, unique) + body)
    except OSError as exc:
        if exc.errno != errno.ENOENT:  # the kernel already dropped that request
            raise


def main() -> int:
    point, hold = sys.argv[1], float(sys.argv[2])
    fsname = sys.argv[3] if len(sys.argv) > 3 else 'kdeconnect@127.0.0.1:/'
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    fd = mount(point, fsname)
    held, release_at = [], None
    waiter = select.poll()
    waiter.register(fd, select.POLLIN)
    while True:
        timeout = None if release_at is None else max(0, release_at - time.monotonic()) * 1000
        if held and release_at is not None and time.monotonic() >= release_at:
            for unique in held:
                reply(fd, unique, -errno.EIO)
            held.clear()
            release_at = float('inf')
            print('released', flush=True)
            continue
        if not waiter.poll(None if timeout in (None, float('inf')) else timeout):
            continue
        try:
            data = os.read(fd, 1 << 18)
        except OSError as exc:
            if exc.errno in (errno.ENODEV, errno.EBADF):  # unmounted
                return 0
            if exc.errno in (errno.EINTR, errno.ENOENT, errno.EAGAIN):
                continue
            raise
        _, opcode, unique, *_ = HEADER.unpack_from(data)
        if opcode == FUSE_INIT:
            init = struct.pack('=IIIIHHIIHHII', 7, 26, 0, 0, 0, 0, 4096, 1, 0, 0, 0, 0)
            reply(fd, unique, 0, init + bytes(64 - len(init)))
            print('ready', flush=True)
        elif opcode in (FUSE_INTERRUPT, FUSE_FORGET, FUSE_BATCH_FORGET):
            continue
        elif release_at == float('inf'):
            reply(fd, unique, -errno.EIO)  # ssh has given up: fail at once
        else:
            held.append(unique)
            if release_at is None:
                release_at = time.monotonic() + hold
            print(f'held {opcode}', flush=True)


if __name__ == '__main__':
    sys.exit(main())
