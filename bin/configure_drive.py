#!/usr/bin/env python3
"""Configure a read-only rclone remote for a Google Drive backup source."""

import argparse
import configparser
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


SCOPE = 'drive.readonly'


def authorize_command(client_id):
    """The command that signs in on a machine with a browser, for --no-browser."""
    command = f'rclone authorize "drive" --drive-scope {SCOPE}'
    if client_id:
        # The secret goes in through the environment, never as an argument.
        command = ('read -rs RCLONE_DRIVE_CLIENT_SECRET && export RCLONE_DRIVE_CLIENT_SECRET\n'
                   f'    {command} --drive-client-id {client_id}')
    return command


def write_scratch(config, name, args, token=None, secret=None):
    """Write the remote's section, secrets included, into a private scratch config.

    The client secret and the token are written to this mode 0600 file and never
    passed to rclone as arguments, where ``ps`` would show them to other local
    users. With a token the section is already complete and rclone's sign-in is
    not run at all.
    """
    section = {'type': 'drive', 'scope': SCOPE}
    if args.shared_drive:
        section['team_drive'] = args.shared_drive
    if args.root_folder_id:
        section['root_folder_id'] = args.root_folder_id
    if args.client_id:
        section['client_id'] = args.client_id
        section['client_secret'] = secret
    if token:
        section['token'] = token
    parser = configparser.ConfigParser(interpolation=None)
    parser[name] = section
    fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as output:
        parser.write(output)


def sign_in_command(config, name):
    """``rclone config update`` on the scratch remote, which runs the browser sign-in.

    Measured offline on rclone 1.75.1: for a section that has no token, this
    enters the same sign-in steps as ``config create`` and keeps the section's
    client_id and client_secret. Plan M-5 (unmeasured): the sign-in itself. The
    only arguments are the nonsecret remote name and scope.
    """
    return ['rclone', '--config', str(config), 'config', 'update', name, 'scope', SCOPE]


def run_rclone(command):
    """Run rclone with its progress and sign-in prompts on this terminal.

    Returns (exit code, the last stderr line) so a failure can be explained.
    """
    process = subprocess.Popen(command, stderr=subprocess.PIPE, text=True)
    last = ''
    for line in process.stderr:
        sys.stderr.write(line)
        if line.strip():
            last = line.strip()
    return process.wait(), last


def has_token(config_path, name):
    config = configparser.ConfigParser(interpolation=None)
    config.read(config_path)
    return config.has_section(name) and bool(config[name].get('token', '').strip())


def merge_remote(source_path, target_path, name):
    """Copy one finished remote section into the real config, mode 0600."""
    produced = configparser.ConfigParser(interpolation=None)
    produced.read(source_path)
    config = configparser.ConfigParser(interpolation=None)
    config.read(target_path)
    config[name] = dict(produced[name])
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.rclone-', dir=target_path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w') as output:
            config.write(output)
        os.replace(temporary, target_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(prog='erawan drive configure', description=__doc__)
    parser.add_argument('--name', default='gdrive',
                        help='rclone remote name; an existing name is refused (default: gdrive)')
    parser.add_argument('--shared-drive', metavar='ID',
                        help='use this shared drive (rclone team_drive) instead of My Drive')
    parser.add_argument('--root-folder-id', metavar='ID',
                        help='limit the remote to this one folder')
    parser.add_argument('--client-id', metavar='ID',
                        help='your own Google API client ID; the client secret is prompted '
                             'for with hidden input (default: rclone\'s shared client)')
    parser.add_argument('--no-browser', action='store_true',
                        help='sign in on another machine: print the rclone authorize command '
                             'and read the token it prints with hidden input')
    parser.add_argument('--config-file', type=Path,
                        default=Path(os.environ.get('RCLONE_CONFIG',
                                                    Path.home() / '.config/rclone/rclone.conf')),
                        help='rclone configuration file (default: $RCLONE_CONFIG or '
                             '~/.config/rclone/rclone.conf)')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_-]+', args.name):
        parser.error('--name must contain only letters, digits, underscores, or hyphens')
    if not shutil.which('rclone'):
        raise SystemExit('rclone is missing from PATH')
    config_path = args.config_file.expanduser().resolve()
    existing = configparser.ConfigParser(interpolation=None)
    existing.read(config_path)
    if existing.has_section(args.name):
        print(f'  ✗ An rclone remote named {args.name} already exists; choose another --name.',
              file=sys.stderr)
        return 1
    secret = token = None
    if args.client_id:
        secret = getpass.getpass('Paste the Google API client secret (hidden): ').strip()
        if not secret or '\n' in secret:
            raise SystemExit('A client secret is required with --client-id')
    if args.no_browser:
        print('On a machine that has a browser and rclone, run:')
        print(f'    {authorize_command(args.client_id)}')
        token = getpass.getpass('  Paste the token it prints (input hidden): ').strip()
        try:
            parsed = json.loads(token)
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict) or 'access_token' not in parsed:
            raise SystemExit('That is not the token JSON rclone authorize prints')
    else:
        print('Opening a browser to sign in to Google (read-only access)…')
    sys.stdout.flush()

    # Sign in against a scratch config so a failed attempt leaves the real one untouched.
    with tempfile.TemporaryDirectory(prefix='erawan-drive-') as scratch:
        scratch_config = Path(scratch) / 'rclone.conf'
        write_scratch(scratch_config, args.name, args, token, secret)
        code, detail = (0, '') if token else run_rclone(
            sign_in_command(scratch_config, args.name))
        if code or not scratch_config.exists() or not has_token(scratch_config, args.name):
            print('  ✗ Google sign-in did not finish: no token was saved.', file=sys.stderr)
            if detail:
                print(f'    rclone: {detail}', file=sys.stderr)
            print(f'    Nothing was written to {config_path}.', file=sys.stderr)
            print('    Run the command again to retry.', file=sys.stderr)
            return 1
        listing = subprocess.run(['rclone', '--config', str(scratch_config), 'lsf',
                                  f'{args.name}:', '--max-depth', '1'],
                                 stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                 check=False)
        if listing.returncode:
            print('  ✗ The token was issued but listing the Drive failed; nothing was saved.',
                  file=sys.stderr)
            print(f'    rclone: {listing.stderr.strip()[-300:]}', file=sys.stderr)
            print(f'    Nothing was written to {config_path}.', file=sys.stderr)
            return 1
        merge_remote(scratch_config, config_path, args.name)
    print(f'  ✓ Saved private rclone configuration to {config_path}')
    print(f'  ✓ Drive listing works: {args.name}: (read-only)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
