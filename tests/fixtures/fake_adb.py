#!/usr/bin/env python3
"""A stand-in adb client for tests: the "phone" is this host's own filesystem.

``shell`` and ``exec-out`` run the command with the host's sh, ``pull -a``
copies with timestamps, and ``devices -l`` prints the rows in the file named
by FAKE_ADB_DEVICES. Every invocation is appended to FAKE_ADB_LOG, one JSON
argv per line, so tests can prove which commands Erawan sent.
"""

import json
import os
import shutil
import subprocess
import sys


def main():
    argv = sys.argv[1:]
    log = os.environ.get('FAKE_ADB_LOG')
    if log:
        with open(log, 'a', encoding='utf-8') as stream:
            stream.write(json.dumps(argv) + '\n')
    serial = None
    while argv and argv[0] in ('-s', '-d', '-e'):
        if argv[0] == '-s':
            serial, argv = argv[1], argv[2:]
        else:
            argv = argv[1:]
    if not argv:
        return 1
    command, rest = argv[0], argv[1:]
    if command == 'devices':
        print('List of devices attached')
        path = os.environ.get('FAKE_ADB_DEVICES')
        if path and os.path.exists(path):
            sys.stdout.write(open(path, encoding='utf-8').read())
        print()
        return 0
    if command in ('connect', 'pair', 'tcpip', 'kill-server', 'push', 'install', 'rm'):
        print(f'fake adb refuses {command}', file=sys.stderr)
        return 99
    if command == 'wait-for-usb-device':
        return 0
    if serial is None:
        print('error: more than one device/emulator', file=sys.stderr)
        return 1
    if command in ('shell', 'exec-out'):
        script = ' '.join(rest)
        return subprocess.run(['sh', '-c', script], check=False).returncode
    if command == 'pull':
        if rest and rest[0] == '-a':
            rest = rest[1:]
        source, target = rest
        if os.path.isdir(target):
            target = os.path.join(target, os.path.basename(source))
        shutil.copy2(source, target)
        return 0
    print(f'fake adb: unsupported {command}', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
