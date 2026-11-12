#!/usr/bin/env python3
"""Configure an rclone remote with bucket-scoped Cloudflare R2 credentials."""

import argparse
import configparser
import getpass
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


TOKEN_URL = 'https://dash.cloudflare.com/?to=/:account/r2/api-tokens'


def print_instructions(bucket, admin):
    print(f'Create the private R2 bucket {bucket} first.')
    if admin:
        print('This remote needs an account-wide token that can edit bucket settings.')
        print('Use it only for the check you are running, then revoke it.')
        name = 'erawan-r2-admin'
        scope = ('Admin Read & Write', 'leave it unrestricted; do not pick a bucket')
    else:
        name = f'erawan-{bucket}'
        scope = ('Object Read & Write', f'Specify bucket: only {bucket}')
    print('Create the token (the secret appears once):')
    print(f'  1. {TOKEN_URL} > Create API token')
    print(f'  2. Token name: {name}')
    print(f'  3. Permissions: {scope[0]}; {scope[1]}')
    print('  4. Create. The confirmation page shows three values:')
    print('       Token value        starts cfat_; not used here')
    print('       Access Key ID      paste at the first prompt')
    print('       Secret Access Key  the long one; paste at the second prompt')
    print('Skip the prompts by exporting R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY.')
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(prog='erawan r2 configure', description=__doc__)
    parser.add_argument('--bucket', required=True, help='existing private R2 bucket')
    parser.add_argument('--admin', action='store_true',
                        help='use an account-wide Admin Read & Write token instead of a bucket-scoped one')
    parser.add_argument('--remote', default='r2', help='rclone remote name (default: r2)')
    parser.add_argument('--account-id', help='32-character Cloudflare account ID; prompted if omitted')
    parser.add_argument('--jurisdiction', choices=('default', 'eu', 'us', 'fedramp'),
                        default='default', help='bucket jurisdiction endpoint (default: default)')
    parser.add_argument('--config-file', type=Path,
                        default=Path(os.environ.get('RCLONE_CONFIG',
                                                 Path.home() / '.config/rclone/rclone.conf')))
    parser.add_argument('--service', help='optional systemd user service to restart after setup')
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{1,61})[a-z0-9]', args.bucket):
        parser.error('--bucket must be 3–63 lowercase letters, digits, or hyphens')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', args.remote):
        parser.error('--remote must contain only letters, digits, underscores, or hyphens')

    print_instructions(args.bucket, args.admin)
    account = (args.account_id or input('Cloudflare account ID (32 hex characters): ')).strip()
    if not re.fullmatch(r'[0-9a-fA-F]{32}', account):
        raise SystemExit('Invalid account ID')
    access = (os.environ.get('R2_ACCESS_KEY_ID')
              or getpass.getpass('Paste the Access Key ID (hidden): ')).strip()
    secret = (os.environ.get('R2_SECRET_ACCESS_KEY')
              or getpass.getpass('Paste the Secret Access Key (hidden): ')).strip()
    if not access or not secret or '\n' in access or '\n' in secret:
        raise SystemExit('Access key and secret are required on one line each')
    if access.startswith('cfat_') or secret.startswith('cfat_'):
        raise SystemExit('A cfat_ Token value is not the Access Key ID or Secret Access Key')
    config_path = args.config_file.expanduser().resolve()
    config = configparser.ConfigParser(interpolation=None)
    config.read(config_path)
    if config.has_section(args.remote):
        if input(f'Replace existing [{args.remote}] settings in {config_path}? [y/N] ').strip().lower() != 'y':
            raise SystemExit(f'Existing {args.remote} settings left untouched')
    jurisdiction = '' if args.jurisdiction == 'default' else f'.{args.jurisdiction}'
    config[args.remote] = {
        'type': 's3',
        'provider': 'Cloudflare',
        'access_key_id': access,
        'secret_access_key': secret,
        'region': 'auto',
        'endpoint': f'https://{account}{jurisdiction}.r2.cloudflarestorage.com',
        'acl': 'private',
        'no_check_bucket': 'true',
    }
    config_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.rclone-', dir=config_path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w') as output:
            config.write(output)
        os.replace(temporary, config_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    print(f'Saved private rclone configuration to {config_path}')
    result = subprocess.run(['rclone', '--config', str(config_path), 'lsf',
                             f'{args.remote}:{args.bucket}', '--max-depth', '1'])
    if result.returncode:
        raise SystemExit('Bucket access check failed; inspect credentials and token scope')
    print(f'Bucket access verified: {args.remote}:{args.bucket}')
    if args.admin:
        print(f'Revoke this account-wide token at {TOKEN_URL} when you are finished.')
    if args.service:
        subprocess.run(['systemctl', '--user', 'daemon-reload'], check=True)
        subprocess.run(['systemctl', '--user', 'restart', args.service], check=True)
        if subprocess.run(['systemctl', '--user', 'is-active', '--quiet', args.service]).returncode:
            raise SystemExit('Bucket works, but the requested backup service did not become active')
        print(f'Restarted {args.service}')


if __name__ == '__main__':
    main()
