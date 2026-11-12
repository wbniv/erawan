#!/usr/bin/env python3
"""Create one Cloudflare R2 bucket with curl and a prompted management token."""

import argparse
import getpass
import json
import re
import subprocess


BUCKET_PATTERN = r'[a-z0-9](?:[a-z0-9-]{1,61})[a-z0-9]'
ACCOUNT_PATTERN = r'[0-9a-fA-F]{32}'
TOKEN_PATTERN = r'[A-Za-z0-9_.-]+'


def create_bucket(account, bucket, token, jurisdiction='default'):
    """Pass the credential on curl's stdin, never as a process argument."""
    command = ['curl', '--silent', '--show-error', '--fail-with-body',
               '--connect-timeout', '10', '--max-time', '30', '--request', 'POST',
               f'https://api.cloudflare.com/client/v4/accounts/{account}/r2/buckets',
               '--header', 'Content-Type: application/json',
               '--data', json.dumps({'name': bucket}), '--config', '-']
    if jurisdiction != 'default':
        command += ['--header', f'cf-r2-jurisdiction: {jurisdiction}']
    result = subprocess.run(command, input=f'header = "Authorization: Bearer {token}"\n',
                            text=True, capture_output=True, timeout=35, check=False)
    try:
        response = json.loads(result.stdout)
    except json.JSONDecodeError:
        response = {}
    if result.returncode or response.get('success') is not True:
        errors = response.get('errors', [])
        reason = '; '.join(str(item.get('message', 'API error')) for item in errors
                           if isinstance(item, dict))
        raise RuntimeError(reason or 'Cloudflare did not confirm bucket creation.')
    return response.get('result', {})


def main():
    parser = argparse.ArgumentParser(prog='erawan r2 create-bucket', description=__doc__)
    parser.add_argument('bucket', help='new private R2 bucket name')
    parser.add_argument('--account-id', help='Cloudflare account ID; prompted if omitted')
    parser.add_argument('--jurisdiction', choices=('default', 'eu', 'us', 'fedramp',
                                                    'fedramp-high'), default='default')
    args = parser.parse_args()
    if not re.fullmatch(BUCKET_PATTERN, args.bucket):
        parser.error('bucket must be 3–63 lowercase letters, digits, or hyphens')
    account = (args.account_id or input('Cloudflare account ID (32 hex characters): ')).strip()
    if not re.fullmatch(ACCOUNT_PATTERN, account):
        parser.error('invalid Cloudflare account ID')
    print('Use an account-scoped Cloudflare API token with Workers R2 Storage Write.')
    print('A bucket-scoped Object Read & Write token cannot create buckets.')
    token = getpass.getpass('Cloudflare bucket-management API token: ').strip()
    if not re.fullmatch(TOKEN_PATTERN, token):
        parser.error('invalid or empty API token')
    try:
        result = create_bucket(account, args.bucket, token, args.jurisdiction)
    except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
        raise SystemExit(f'Bucket creation failed: {exc}') from None
    print(f"✓ Created R2 bucket {result.get('name', args.bucket)} "
          f"({result.get('jurisdiction', args.jurisdiction)} jurisdiction).")


if __name__ == '__main__':
    main()
