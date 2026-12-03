#!/usr/bin/env python3
"""List Android phones on USB, the state of each, and the one step that makes it ready.

Reads the user's own adb server (``adb devices -l``) and the USB bus (sysfs).
It never runs ``adb connect`` and never reaches a phone another adb server
holds. A phone the device coordinator lists (read through the coordinator's CLI,
matched by serial) shows as "managed by the coordinator" and is never connected
to. ERAWAN_COORDINATOR_CLI names that CLI; empty switches the lookup off.
"""

import argparse
import json
import sys

import adb_endpoint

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
    try:
        adb = adb_endpoint.binary()
        coordinator = adb_endpoint.coordinator_lookup()
        phones = adb_endpoint.phones()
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
                          'coordinator': coordinator['cli'] if not coordinator['problem'] else None},
                         ensure_ascii=False))
    else:
        print(report(phones))
    return 0


if __name__ == '__main__':
    sys.exit(main())
