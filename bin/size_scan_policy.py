"""Explicit per-remote preference for automatic metadata size scans."""

import argparse
import json
import os
from pathlib import Path
import sys

from locations import remote_metadata


def policy_path():
    return Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'erawan' / 'size-scans.json'


def preferences():
    path = policy_path()
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or any(not isinstance(k, str) or not isinstance(v, bool)
                                         for k, v in data.items()):
        raise ValueError(f'Invalid size-scan preferences: {path}')
    return data


def automatic(remote):
    kind = remote_metadata(remote).get('type', '').lower()
    if not kind or kind == 's3':
        return False
    named = {name.strip().rstrip(':') for name in
             os.environ.get('ERAWAN_AUTO_SIZE_REMOTES', '').split(',') if name.strip()}
    return preferences().get(remote, remote in named)


def main():
    parser = argparse.ArgumentParser(prog='erawan settings size-scan', description=__doc__)
    parser.add_argument('remote', help='configured rclone remote name, without colon')
    parser.add_argument('mode', choices=('on', 'off', 'show'))
    args = parser.parse_args()
    if ':' in args.remote or '/' in args.remote or not remote_metadata(args.remote):
        parser.error('Choose a configured rclone remote name without a colon')
    if args.mode == 'show':
        print(f'{args.remote}: {"on" if automatic(args.remote) else "off"}')
        return 0
    if remote_metadata(args.remote).get('type', '').lower() == 's3' and args.mode == 'on':
        parser.error('S3/R2 scans require an explicit per-scan choice in the browser')
    data = preferences()
    data[args.remote] = args.mode == 'on'
    path = policy_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    temporary.replace(path)
    print(f'{args.remote}: {args.mode}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
