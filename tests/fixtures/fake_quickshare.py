#!/usr/bin/env python3
"""Stand-in for quickshare-cli-py's ``quickshare receive``, for tests only.

It prints the lines the real helper prints (read from upstream commit 891c73b:
server.py, receive.py, debug.py, color.py), asks ``Accept? [y/N]`` on stdin
the same way, and writes files into the output directory the same way:
``NAME.part``, then a rename, with names cut to their last component and
leading dots stripped. No network is touched.

FAKE_QUICKSHARE_SCENARIO names a JSON file::

    {"help": "real" | "impostor",
     "exit_at_start": null | CODE,
     "transfers": [{
        "peer": "192.168.4.35", "pin": "4821",
        "files": [{"name": "a.jpg", "size": 1000, "content": "optional text",
                   "type": "IMAGE", "payload_id": 11,
                   "actual_size": N,       # bytes really written (default: size)
                   "symlink": "/target"}], # write a symlink instead of a file
        "texts": [{"title": "a link", "type": "URL"}],
        "end": "complete" | {"drop_after": K} | {"ended_early_after": K}
             | {"crash_after": K} | {"oversend": true}}],
     "after": "wait" | {"exit": CODE}}

FAKE_QUICKSHARE_LOG names a file that gets one JSON line per answer read.
"""

import json
import os
from pathlib import Path
import signal
import sys
import unicodedata

START = 0.0


def sanitize(text):
    return ''.join(ch for ch in text if unicodedata.category(ch) not in ('Cc', 'Cf'))


def sanitize_offered_name(name):
    base = name.split('\x00', 1)[0].replace('\\', '/').rsplit('/', 1)[-1].lstrip('.')
    return base or 'unnamed_file'


def unique_destination(output_dir, name):
    candidate = output_dir / name
    stem, ext = os.path.splitext(name)
    number = 0
    while candidate.exists() or candidate.is_symlink():
        number += 1
        candidate = output_dir / f'{stem} ({number}){ext}'
    return candidate


def err(text=''):
    print(text, file=sys.stderr, flush=True)


def debug(message):
    err(f'[{0.123:7.3f}s] {"receive":<9} {message}')


def log(record):
    path = os.environ.get('FAKE_QUICKSHARE_LOG')
    if path:
        with open(path, 'a', encoding='utf-8') as stream:
            stream.write(json.dumps(record) + '\n')


def body(item):
    if 'content' in item:
        return item['content'].encode()
    size = item.get('actual_size', item['size'])
    pattern = (item['name'].encode('utf-8', 'replace') + b'|') * 8
    return (pattern * (size // len(pattern) + 1))[:size]


def write_file(output, item):
    """Write like IncomingFile: NAME.part in chunks, then rename. Returns the path."""
    dest = unique_destination(output, sanitize_offered_name(item['name']))
    if item.get('symlink'):
        os.symlink(item['symlink'], dest)
        return dest
    data = body(item)
    partial = dest.with_name(dest.name + '.part')
    with open(partial, 'wb') as stream:
        for start in range(0, max(len(data), 1), 65536):
            stream.write(data[start:start + 65536])
            stream.flush()
            err(f'\r{sanitize(dest.name)}: {min(100, 100 * (start + 65536) // max(len(data), 1))}%|')
    partial.rename(dest)
    return dest


def partial_write(output, item, fraction=2):
    dest = unique_destination(output, sanitize_offered_name(item['name']))
    partial = dest.with_name(dest.name + '.part')
    partial.write_bytes(body(item)[:item['size'] // fraction])
    return dest, partial


def transfer(output, scenario_transfer, number):
    files = scenario_transfer.get('files', [])
    texts = scenario_transfer.get('texts', [])
    for index, item in enumerate(files):
        item.setdefault('payload_id', 1000 * number + index + 1)
        item.setdefault('type', 'UNKNOWN')
        item.setdefault('size', len(item['content'].encode()) if 'content' in item else 1000)
    err(f"Connection from {scenario_transfer.get('peer', '192.168.4.35')} "
        '(Ctrl+C cancels this transfer)')
    for item in files:
        debug(f"offered {sanitize(item['name'])!r} ({item['size']} bytes, "
              f"payload_id={item['payload_id']}, type={item['type']})")
    for item in texts:
        debug(f"offered text {sanitize(item.get('title', ''))!r} (12 bytes, payload_id=9, "
              f"type={item.get('type', 'TEXT')})")
    pin = scenario_transfer.get('pin', '4821')
    err(f'\nIncoming transfer, confirmation code: {pin}')
    err('Confirm this code matches what your phone shows before accepting.')
    for item in files:
        err(f"  {sanitize(item['name'])}  ({item['size'] / 1024:.1f} KiB)")
    try:
        answer = input('Accept? [y/N] ').strip().lower()
    except EOFError:
        err('(no input available -- declining)')
        answer = ''
    log({'transfer': number, 'pin': pin, 'answer': answer})
    accepted = answer in ('y', 'yes')
    err('Accepted.' if accepted else 'Declined.')
    if not accepted:
        err()
        err('Transfer declined.')
        return
    end = scenario_transfer.get('end', 'complete')
    written, partials = [], []
    try:
        for index, item in enumerate(files):
            if isinstance(end, dict) and end.get('oversend') and index == 0:
                dest = unique_destination(output, sanitize_offered_name(item['name']))
                partial = dest.with_name(dest.name + '.part')
                with open(partial, 'wb') as stream:
                    for _ in range(1024):  # at most 64 MiB, if nothing stops it
                        stream.write(b'x' * 65536)
                        stream.flush()
                        err(f'\r{sanitize(dest.name)}: 100%|')
                err('Transfer finished. Saved:')
                return
            if isinstance(end, dict) and index == end.get('drop_after', -1):
                _, partial = partial_write(output, item)
                debug('connection ended while reading: peer closed the connection')
                partial.unlink()
                err()
                err('Sender stopped the transfer before it finished.')
                return
            if isinstance(end, dict) and index == end.get('ended_early_after', -1):
                _, partial = partial_write(output, item)
                debug(f"payload_id={item['payload_id']} ended early at "
                      f"{item['size'] // 2}/{item['size']} bytes")
                continue
            if isinstance(end, dict) and index == end.get('crash_after', -1):
                partial_write(output, item)
                os._exit(1)
            dest = write_file(output, item)
            debug(f"payload_id={item['payload_id']} complete, finalized {dest}")
            written.append(dest)
    except KeyboardInterrupt:
        err('\nCanceling transfer...')
        for path in output.iterdir():
            if path.name.endswith('.part'):
                path.unlink()
        err()
        err('Transfer canceled.')
        return
    err()
    if written:
        err('Transfer finished. Saved:')
        for path in written:
            err(f'  {path}')
    else:
        err('Transfer finished.')


def main(argv):
    scenario = json.loads(Path(os.environ['FAKE_QUICKSHARE_SCENARIO']).read_text()) \
        if os.environ.get('FAKE_QUICKSHARE_SCENARIO') else {}
    if argv[1:3] == ['receive', '--help']:
        if scenario.get('help') == 'impostor':
            print('usage: quickshare receive [-h] [--share-link URL]')
        else:
            print('usage: quickshare receive [-h] [-o OUTPUT_DIR] [-n NAME] [-i IFACE] [--yes] '
                  '[--no-color] [--debug] [--debug-trace]\n  -o, --output-dir ...')
        return 0
    if argv[1:2] != ['receive']:
        return 2
    args = argv[2:]
    output = Path(args[args.index('--output-dir') + 1]).resolve()
    name = args[args.index('--name') + 1]
    log({'argv': args, 'debug_env': os.environ.get('QUICKSHARE_DEBUG'),
         'session_leader': os.getsid(0) == os.getpid()})
    if scenario.get('exit_at_start') is not None:
        err('Error: no usable network interface')
        return scenario['exit_at_start']
    output.mkdir(parents=True, exist_ok=True)
    err('Minimal Quick Share CLI client for Linux\n')
    err(f'Advertising as {name!r} on 192.168.4.20:41237, saving to {output}')
    err('Waiting for an incoming transfer (Ctrl+C to stop)...')
    try:
        for number, item in enumerate(scenario.get('transfers', []), 1):
            transfer(output, item, number)
            err('\nWaiting for the next incoming transfer (Ctrl+C to stop)...')
        after = scenario.get('after', 'wait')
        if isinstance(after, dict):
            return after['exit']
        while True:
            signal.pause()
    except KeyboardInterrupt:
        err('\nStopping.')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
