#!/usr/bin/env python3
"""A stand-in busctl for tests: a KDE Connect daemon held in a JSON file.

FAKE_KDECONNECT_STATE names the file: ``{"daemon": true, "devices": {ID: {"name",
"type", "paired", "reachable", "sftp", "mount_point", "mounted", "mount_error",
"mount_fails", "address"}}}``. ``mountAndWait`` marks the device mounted and
writes a fuse.sshfs row for its mount point (a plain directory the test filled
with the "phone's" files) into the mount table named by FAKE_MOUNTINFO;
``unmount`` removes the row. Answers use the shapes the real busctl prints with
``--json=short`` (seen against kdeconnectd 25.12). Every invocation is appended
to FAKE_BUSCTL_LOG as one JSON argv per line.

A top-level ``"delay": SECONDS`` makes the daemon slow: every call waits that
long before answering, and, like the real busctl, gives up with "Connection
timed out" at its own ``--timeout`` when the delay is longer.
"""

import json
import os
import sys
import time


def save(path, state):
    with open(path, 'w', encoding='utf-8') as stream:
        json.dump(state, stream)


def write_mountinfo(state):
    path = os.environ.get('FAKE_MOUNTINFO')
    if not path:
        return
    rows = []
    for number, device in enumerate(state['devices'].values(), 100):
        if device.get('mounted') and device.get('mount_point'):
            point = device['mount_point'].replace(' ', '\\040')
            rows.append(f"{number} 25 0:{number} / {point} rw,nosuid,nodev,relatime "
                        f"shared:1 - fuse.sshfs kdeconnect@{device.get('address', '192.0.2.9')}:/ "
                        'rw,user_id=1000,group_id=1000\n')
    with open(path, 'w', encoding='utf-8') as stream:
        stream.writelines(rows)


def answer(value_type, data):
    print(json.dumps({'type': value_type, 'data': data}, separators=(',', ':')))


def main():
    argv = sys.argv[1:]
    log = os.environ.get('FAKE_BUSCTL_LOG')
    if log:
        with open(log, 'a', encoding='utf-8') as stream:
            stream.write(json.dumps(argv) + '\n')
    flags = [item for item in argv if item.startswith('--')]
    rest = [item for item in argv if not item.startswith('--')]
    if '--user' not in flags or '--auto-start=no' not in flags:
        print('fake busctl: expected --user --auto-start=no', file=sys.stderr)
        return 2
    path = os.environ['FAKE_KDECONNECT_STATE']
    with open(path, encoding='utf-8') as stream:
        state = json.load(stream)
    if not state.get('daemon', True):
        print('Call failed: Name "org.kde.kdeconnect" does not exist', file=sys.stderr)
        return 1
    delay = float(state.get('delay', 0))
    if delay:
        span = next((item.split('=', 1)[1] for item in flags
                     if item.startswith('--timeout=')), None)
        limit = (None if span is None else
                 float(span[:-2]) / 1000 if span.endswith('ms') else float(span))
        if limit is not None and delay >= limit:
            time.sleep(limit)  # the slowness is the point of this switch
            print('Call failed: Connection timed out', file=sys.stderr)
            return 1
        time.sleep(delay)
    verb, service, object_path, interface, *members = rest
    if service != 'org.kde.kdeconnect':
        print(f'Call failed: Name "{service}" does not exist', file=sys.stderr)
        return 1
    devices = state['devices']
    parts = object_path.split('/')
    device_id = parts[4] if len(parts) > 4 else None
    device = devices.get(device_id) if device_id else None
    if device_id and device is None:
        print(f"Call failed: No such object path '{object_path}'", file=sys.stderr)
        return 1
    if verb == 'get-property':
        values = {'name': ('s', device['name']), 'type': ('s', device.get('type', 'phone')),
                  'isPaired': ('b', device.get('paired', True)),
                  'isReachable': ('b', device.get('reachable', True))}
        for member in members:
            answer(*values[member])
        return 0
    if verb != 'call':
        return 2
    method, args = members[0], members[1:]
    if method == 'deviceNames':
        reachable_only, paired_only = (value == 'true' for value in args[1:3])
        answer('a{ss}', [{key: value['name'] for key, value in devices.items()
                          if (not reachable_only or value.get('reachable', True)) and
                          (not paired_only or value.get('paired', True))}])
        return 0
    if method == 'hasPlugin':
        answer('b', [args[-1] == 'kdeconnect_sftp' and device.get('sftp', True)])
        return 0
    if object_path.endswith('/sftp') and not device.get('sftp', True):
        print(f"Call failed: No such object path '{object_path}'", file=sys.stderr)
        return 1
    if method in device.get('call_fails', []):
        print('Call failed: Connection timed out', file=sys.stderr)
        return 1
    if method == 'isMounted':
        answer('b', [bool(device.get('mounted'))])
    elif method == 'mountPoint':
        answer('s', [device.get('mount_point', '')])
    elif method == 'getMountError':
        answer('s', [device.get('mount_error', '')])
    elif method == 'mountAndWait':
        ok = device.get('reachable', True) and not device.get('mount_fails')
        device['mounted'] = bool(ok)
        if not ok:
            device['mount_error'] = device.get('mount_error') or 'Failed to mount filesystem'
        save(path, state)
        write_mountinfo(state)
        answer('b', [bool(ok)])
    elif method == 'unmount':
        device['mounted'] = False
        save(path, state)
        write_mountinfo(state)
    else:
        print(f'fake busctl: unsupported {method}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
