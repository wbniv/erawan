#!/usr/bin/env python3
"""List Android phones on USB and over KDE Connect, the state of each, and the one
step that makes it ready.

USB: reads the user's own adb server (``adb devices -l``) and the USB bus
(sysfs). It never runs ``adb connect`` and never reaches a phone another adb
server holds. A phone the device coordinator lists (read through the
coordinator's CLI, matched by serial) shows as "managed by the coordinator" and
is never connected to. ERAWAN_COORDINATOR_CLI names that CLI; empty switches the
lookup off.

KDE Connect (Wi-Fi, no developer options): reads the paired phones from the
user's own KDE Connect daemon over D-Bus. It never mounts, pairs or starts the
daemon. When a paired phone has a known address (from its KDE Connect mount)
and no live mount, whether KDE Connect calls it unreachable or still reachable,
it probes that address and says when this host's own firewall rejects the
probe. The check stops after 10 seconds and says so if KDE Connect is slower.
ERAWAN_BUSCTL names the busctl client; empty switches this section off.
"""

import argparse
import json
import sys

import adb_endpoint
import kdeconnect_endpoint

MARKS = {'ready': '●', 'unauthorized': '✗', 'no-permissions': '✗', 'offline': '✗',
         'mtp-only': '▲', 'busy': '○', 'wifi': '○', 'managed': '◇'}
INDENT = ' ' * 17

FIXES = {
    'mtp-only': ('The phone offers file transfer (MTP) only, no adb interface.',
                 ['Fix, on the phone:',
                  '  Settings → System → Developer options → USB debugging ON',
                  '  (Wireless debugging is a different switch and does not count.)',
                  '  Then tap Allow when "Allow USB debugging?" appears.',
                  'Waiting for it?  erawan phone list --wait   (returns when ready)']),
    'unauthorized': ('USB debugging is on, but this computer is not allowed yet.',
                     ['Fix, on the phone:',
                      '  Unlock it and tap Allow on "Allow USB debugging?".',
                      '  No prompt? Unplug and replug the cable, or toggle USB debugging '
                      'off/on.']),
    'no-permissions': ('This user may not open the phone\'s USB device.',
                       ['Fix, on this computer:',
                        '  Install the Android udev rules (Debian and Ubuntu: '
                        'apt install android-sdk-platform-tools-common),',
                        '  then unplug and replug the phone.']),
    'offline': ('Your adb server sees the phone, but the phone does not answer.',
                ['Fix:', '  Unplug and replug the cable, or toggle USB debugging off/on.']),
    'busy': ('The phone offers adb, but your adb server does not list it.',
             ['Another adb server holds its USB interface (for example a device',
              'coordinator\'s). Erawan never touches a phone another server holds.']),
    'managed': ('Managed by the coordinator (hands-off): Erawan never connects to it.',
                ['The device coordinator lists this phone. The two tools stay separate,',
                 'so use another phone as a backup source.']),
    'wifi': ('Connected to your adb server over Wi-Fi.',
             ['Erawan copies from phones over USB only; plug it in with a data cable.']),
}


def size_text(value):
    return f'{value / 1e9:,.1f} GB' if value < 100e9 else f'{value / 1e9:,.0f} GB'


def phone_lines(phone):
    state = phone['state']
    mark = MARKS.get(state, '?')
    where = (f"USB {phone['port']}" if phone.get('port') else 'Wi-Fi')
    parts = [phone.get('serial') or 'no serial', where]
    if state in ('mtp-only', 'busy') and phone.get('usb_id'):
        parts.append(phone['usb_id'])
    name = phone.get('model') or ('serial' if state != 'ready' else 'Android phone')
    if state == 'managed':
        parts.append(f"coordinator id {phone['coordinator_id']}")
    lines = [f'  {mark} {state:<12} {name}  ' + ' · '.join(parts)]
    if state == 'ready':
        facts = []
        if phone.get('android'):
            facts.append(f"Android {phone['android']}")
        if phone.get('total_bytes'):
            total, free = phone['total_bytes'], phone.get('free_bytes', 0)
            full = round(100 * (total - free) / total)
            facts.append(f'{size_text(free)} free of {size_text(total)} ({full} % full)')
        if facts:
            lines.append(INDENT + ' · '.join(facts))
        lines += ['  Use it:',
                  f"    erawan backup plan adb://{phone['serial']}/storage/emulated/0/DCIM DEST"]
    elif state in FIXES:
        summary, steps = FIXES[state]
        lines.append(INDENT + summary)
        lines += ['  ' + step for step in steps]
    return lines


def report(phones):
    lines = ['📱 Android phones']
    if not phones:
        lines += ['  No phone on USB.', '  To add one:',
                  '    · Plug it in with a data cable (some cables only charge).',
                  '    · Turn on Developer options → USB debugging.']
    for phone in phones:
        lines += phone_lines(phone)
    return '\n'.join(lines)


KDE_MARKS = {'reachable': '●', 'no-sftp': '▲', 'firewall': '✗', 'unreachable': '○'}


def kdeconnect_lines(phone):
    state = phone['state']
    lines = [f"  {KDE_MARKS.get(state, '?')} {state:<12} {phone['name']}  {phone['id']}"]
    if state == 'reachable':
        if phone['mounted']:
            lines.append(INDENT + f"mounted at {phone['mount_point']}")
        elif phone.get('mount_stalled'):
            lines += [INDENT + f"mounted at {phone['mount_point']},",
                      INDENT + 'but the mount does not answer (a backup job remounts it)']
        else:
            lines.append(INDENT + 'not mounted (a backup job mounts it)')
        lines += ['  Use it:',
                  f"    erawan backup plan 'kdeconnect://{phone['name']}/storage/emulated/0/DCIM'"
                  ' DEST']
    elif state == 'no-sftp':
        lines += [INDENT + 'Paired and reachable, but it does not offer file browsing.',
                  '  Fix, on the phone:',
                  '    In KDE Connect, open this computer\'s page → Plugin settings →',
                  '    Filesystem expose ON, then allow All files access.']
    elif state == 'firewall':
        probe = phone['probe']
        lines += [INDENT + "Blocked by this host's firewall: a probe to "
                           f"{probe['address']} port {probe['port']}",
                  INDENT + f"was rejected here ({probe['detail']}).",
                  '  Fix, on this computer:',
                  f"    Allow TCP and UDP {kdeconnect_endpoint.PORTS} to and from "
                  f"{probe['address']} in its firewall."]
    else:
        lines += [INDENT + 'Paired, but not reachable now.',
                  '  Fix, on the phone:',
                  '    Open KDE Connect, on the same Wi-Fi as this computer.',
                  '  Phone on the same Wi-Fi but still unreachable? On this computer, ask KDE '
                  'Connect to look again:',
                  '    kdeconnect-cli --refresh',
                  '  Still unreachable? This host\'s firewall must let TCP and UDP '
                  f'{kdeconnect_endpoint.PORTS} through, both ways.']
        if phone.get('probe'):
            lines.append(f"  (probe to {phone['probe']['address']}: {phone['probe']['detail']})")
    return lines


def kdeconnect_report(found):
    lines = ['📶 KDE Connect phones (Wi-Fi, no developer options)']
    timed_out = found.get('timed_out')
    if found['problem'] and not found['daemon'] and not timed_out:
        lines += [f"  {found['problem']}",
                  '  To copy over Wi-Fi without a cable: install KDE Connect on this computer',
                  '  (Debian and Ubuntu: apt install kdeconnect) and on the phone, and pair them.']
        return '\n'.join(lines)
    if not found['phones'] and not timed_out:
        lines += ['  No phone paired with KDE Connect.',
                  '  Install KDE Connect on the phone (Play Store or F-Droid) and pair it with '
                  'this computer.']
    for item in found['phones']:
        lines += kdeconnect_lines(item)
    if found['problem']:
        lines.append(f"  note: {found['problem']}")
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='erawan phone list', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--wait', action='store_true',
                        help='if no phone is ready, wait until one is ready on USB '
                             '(adb wait-for-usb-device), then list')
    parser.add_argument('--timeout', type=float, metavar='SECONDS',
                        help='with --wait, give up after SECONDS and exit 1 (default: wait '
                             'until a phone is ready or Ctrl-C)')
    parser.add_argument('--json', action='store_true', help='machine-readable output')
    args = parser.parse_args(argv)
    if args.timeout is not None and not args.wait:
        parser.error('--timeout applies only with --wait')
    wireless = kdeconnect_endpoint.phones()
    try:
        try:
            adb = adb_endpoint.binary()
        except RuntimeError:
            if args.wait or not wireless['enabled'] or not wireless['daemon']:
                raise
            adb = None
        coordinator = (adb_endpoint.coordinator_lookup() if adb else
                       {'cli': None, 'devices': {}, 'problem': None})
        phones = adb_endpoint.phones() if adb else []
        if args.wait and not any(phone['state'] == 'ready' for phone in phones):
            if not args.json:
                print(report(phones), flush=True)
                print('\nWaiting for a phone to be ready on USB…', flush=True)
            try:
                adb_endpoint.run(['wait-for-usb-device'], timeout=args.timeout)
            except RuntimeError as exc:
                if 'did not finish' in str(exc):
                    print(f'✗ No phone became ready within {args.timeout:g} seconds.',
                          file=sys.stderr)
                    return 1
                raise
            phones = adb_endpoint.phones()
    except RuntimeError as exc:
        print(f'✗ {exc}', file=sys.stderr)
        return 2
    if coordinator['problem']:
        print(f"note: could not read the device coordinator's list ({coordinator['problem']}); "
              'its phones are not marked.', file=sys.stderr)
    if args.json:
        print(json.dumps({'phones': phones, 'adb': adb, 'server': 'user',
                          'coordinator': coordinator['cli'] if not coordinator['problem'] else None,
                          **({'kdeconnect': wireless} if wireless['enabled'] else {})},
                         ensure_ascii=False))
    else:
        print(report(phones) if adb else
              '📱 Android phones on USB\n  adb is not installed: it is needed only for phones '
              'on a USB cable.')
        if wireless['enabled']:
            print()
            print(kdeconnect_report(wireless))
    return 0


if __name__ == '__main__':
    sys.exit(main())
