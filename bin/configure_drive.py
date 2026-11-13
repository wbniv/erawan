#!/usr/bin/env python3
"""Configure a Google Drive remote for a backup source or destination.

The remote signs in with your own Google API client: rclone's shared client
stops working during 2026 and is heavily rate-limited. Without --client-file or
--client-id the command offers to reuse the client of another Drive remote, or
explains how to create one and prompts for it. --shared-client opts out
explicitly.
"""

import argparse
import configparser
import getpass
import json
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


SCOPE = 'drive.readonly'
GUIDE = 'https://rclone.org/drive/#making-your-own-client-id'
# rclone's own default when a Drive section has no scope.
DEFAULT_SCOPE = 'drive'
WHY_OWN_CLIENT = (
    'Google Drive needs your own Google API client. rclone\'s shared client',
    'stops working during 2026 (Google starts charging for it) and is already',
    'heavily rate-limited.',
)
CONSOLE = 'https://console.cloud.google.com'


def steps(scope=SCOPE, shared_allowed=True):
    """What to click and what to name things, as lines for the terminal."""
    lines = [
        'Create one in the Google Cloud console: a one-time job of seven steps, with any',
        f'Google account. Full guide: {GUIDE}',
        'Before you start:',
        '  - If someone you trust already made a client, ask for its JSON file and run',
        '    this command again with --client-file PATH instead of these steps.',
        '  - Step 5 needs a web page with a privacy policy on a website of your own.',
        '    Without one, take the short path in step 5 and sign in again every 7 days.',
        '  1. Create a project named "erawan-backup":',
        f'       {CONSOLE}/projectcreate',
        '     If the form shows a billing account, organization or parent resource,',
        '     leave them as offered and click "Create".',
        '     The console stays on its previous project: click the project name at',
        '     the top left and pick "erawan-backup" before going on.',
        '  2. With "erawan-backup" showing at the top left, enable the Google Drive API:',
        f'       {CONSOLE}/apis/library/drive.googleapis.com',
        '     Click "Enable". When the status reads "Enabled", skip the "Create',
        '     credentials" button it offers and go to step 3.',
        '  3. Set up the consent screen: click "Get started" at',
        f'       {CONSOLE}/auth/overview',
        '     App name "Erawan backup"; support email: your own; audience "External";',
        '     contact email: your own. Agree to the policy and click "Create".',
        '     A project inside an organization also offers "Internal": that only lets',
        '     accounts of that organization sign in, so keep "External" unless the',
        '     Drive belongs to one of them (with "Internal", skip step 5).',
        '  4. Add the scope: open Data Access and click "Add or remove scopes":',
        f'       {CONSOLE}/auth/scopes',
        '     Paste this line into "Manually add scopes", then click "Add to table",',
        '     "Update" and "Save":',
        f'       https://www.googleapis.com/auth/{scope}',
        '  5. Publish the app: open Audience, click "Publish app" and confirm, so the',
        '     status reads "In production":',
        f'       {CONSOLE}/auth/audience',
        '     While it stays in "Testing", every sign-in expires after 7 days.',
        '     Short path, with no website: leave it in "Testing", add your own Google',
        '     address under "Test users" on that page, and go to step 6. Each week,',
        '     run this command with --reconnect: it keeps the client and signs in again.',
        '     If the button is greyed out and the page says "you must complete your',
        '     configuration on the Branding page", open',
        f'       {CONSOLE}/auth/branding',
        '     Fill in "Application home page" and "Application privacy policy link"',
        '     with pages on a website of your own. If "Missing domain" appears under',
        '     "Authorized domains", click "Add domain" and enter that site\'s domain.',
        '     Save, then come back and publish.',
        '     Once it is "In production", go to step 6. A banner will say "Your app',
        '     requires verification"; a personal client does not need verification,',
        '     so do not submit it for review.',
        '  6. Create the client: "Create client", application type "Desktop app",',
        '     name "Erawan desktop":',
        f'       {CONSOLE}/auth/clients',
        '     Leave "Use this client for an AI-powered agent" unticked and click',
        '     "Create". Google notes that a new client can take 5 minutes to a few',
        '     hours to take effect; if sign-in is refused straight away, try later.',
        '  7. Click "Download JSON" and keep that file: Google shows the client',
        '     secret only this once. At the prompt below, give the path of the file,',
        '     or paste the Client ID and then the Client secret instead.',
        'During sign-in Google warns that it has not verified this app. That is expected',
        'for a personal client: choose "Advanced", then "Go to Erawan backup (unsafe)".',
    ]
    if shared_allowed:
        lines.append('Or press Ctrl-C and run again with --shared-client to use rclone\'s '
                     'shared client.')
    return lines


def authorize_command(client_id, scope=SCOPE):
    """The command that signs in on a machine with a browser, for --no-browser."""
    command = f'rclone authorize "drive" --drive-scope {scope}'
    if client_id:
        # The secret goes in through the environment, never as an argument.
        command = ('read -rs RCLONE_DRIVE_CLIENT_SECRET && export RCLONE_DRIVE_CLIENT_SECRET\n'
                   f'    {command} --drive-client-id {client_id}')
    return command


def write_scratch(config, name, section):
    """Write the remote's section, secrets included, into a private scratch config.

    The client secret and the token are written to this mode 0600 file and never
    passed to rclone as arguments, where ``ps`` would show them to other local
    users. With a token the section is already complete and rclone's sign-in is
    not run at all.
    """
    parser = configparser.ConfigParser(interpolation=None)
    parser[name] = section
    fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as output:
        parser.write(output)


def sign_in_command(config, name, scope=SCOPE):
    """``rclone config update`` on the scratch remote, which runs the browser sign-in.

    Measured offline on rclone 1.75.1: for a section that has no token, this
    enters the same sign-in steps as ``config create`` and keeps the section's
    client_id and client_secret. Plan M-5 (unmeasured): the sign-in itself. The
    only arguments are the nonsecret remote name and scope.
    """
    return ['rclone', '--config', str(config), 'config', 'update', name, 'scope', scope]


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


def reusable_client(config, exclude):
    """(remote name, client ID, client secret) of the first Drive remote with its own client.

    rclone's author: one client can serve all of a user's Drive remotes. The
    secret stays in memory and goes only into the scratch config.
    """
    for name in config.sections():
        section = config[name]
        if name == exclude or section.get('type', '') != 'drive':
            continue
        client_id = section.get('client_id', '').strip()
        secret = section.get('client_secret', '').strip()
        if client_id and secret:
            return name, client_id, secret
    return None


def agreed(question):
    """A yes/no question on the terminal whose Enter answer is yes."""
    while True:
        answer = input(f'{question} [yes] ').strip().lower()
        if answer in ('', 'y', 'yes'):
            return True
        if answer in ('n', 'no'):
            return False
        print('  Answer yes or no.')


def read_secret():
    secret = getpass.getpass('Paste the Google API client secret (hidden): ').strip()
    if not secret or '\n' in secret:
        raise SystemExit('A client secret is required with a client ID')
    return secret


def load_client_file(path):
    """(client ID, client secret) from the JSON file the Google console downloads."""
    path = Path(path).expanduser()
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise SystemExit(f'Cannot read a Google API client from {path}: {error}')
    entry = data.get('installed') or data.get('web') if isinstance(data, dict) else None
    client_id = (entry or {}).get('client_id', '')
    secret = (entry or {}).get('client_secret', '')
    if not (isinstance(client_id, str) and client_id.strip()
            and isinstance(secret, str) and secret.strip()):
        raise SystemExit(f'{path} is not a Google API client file: it holds no client_id '
                         'and client_secret (use "Download JSON" on the client)')
    return client_id.strip(), secret.strip()


def ask_client(config, exclude, scope=SCOPE, shared_allowed=True):
    """(client ID, client secret) from another remote or the terminal; never printed."""
    for line in WHY_OWN_CLIENT:
        print(line)
    found = reusable_client(config, exclude)
    if found and agreed(f'Reuse the Google API client from remote {found[0]}?'):
        print(f'  ✓ Using the Google API client of {found[0]}.')
        return found[1], found[2]
    for line in steps(scope, shared_allowed):
        print(line)
    # A path dragged into a terminal arrives quoted.
    answer = input('Downloaded client JSON file, or Google API client ID: ').strip().strip('\'"')
    if answer.lower().endswith('.json') or (answer and Path(answer).expanduser().is_file()):
        client_id, secret = load_client_file(answer)
        print(f'  ✓ Read the Google API client from {answer}.')
        return client_id, secret
    if not answer or any(char.isspace() for char in answer):
        raise SystemExit('A Google API client ID is required')
    return answer, read_secret()


def main():
    try:
        return configure()
    except (KeyboardInterrupt, EOFError):
        # Ctrl-C or Ctrl-D at a prompt: the real configuration is only written at the end.
        print('\nCancelled; your rclone configuration was not changed.', file=sys.stderr)
        return 130


def configure():
    parser = argparse.ArgumentParser(prog='erawan drive configure', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--access', choices=('read-only', 'app-files', 'full'),
                        help='new remote access (default: read-only); reconnect keeps its scope')
    parser.add_argument('--name', default='gdrive',
                        help='rclone remote name; an existing name is refused unless '
                             '--reconnect is given (default: gdrive)')
    parser.add_argument('--shared-drive', metavar='ID',
                        help='use this shared drive (rclone team_drive) instead of My Drive')
    parser.add_argument('--root-folder-id', metavar='ID',
                        help='limit the remote to this one folder')
    client = parser.add_mutually_exclusive_group()
    client.add_argument('--client-id', metavar='ID',
                        help='your own Google API client ID; the client secret is prompted '
                             'for with hidden input (default: reuse another Drive remote\'s '
                             'client, or prompt for one)')
    client.add_argument('--client-file', metavar='PATH',
                        help='the JSON file the Google console offers as "Download JSON" for '
                             'your client; nothing is prompted for')
    client.add_argument('--shared-client', action='store_true',
                        help='use rclone\'s shared client ID, which stops working during 2026 '
                             'and is heavily rate-limited')
    parser.add_argument('--reconnect', action='store_true',
                        help='switch the existing Drive remote --name to your own Google API '
                             'client and sign in again; its other settings and scope are kept, '
                             'and a remote already on its own client keeps it')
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
    if args.reconnect and args.access:
        parser.error('--reconnect preserves access; create a separate remote to change scope')
    if args.access == 'app-files' and (args.root_folder_id or args.shared_drive):
        parser.error('app-files requires My Drive without --root-folder-id or --shared-drive')
    if args.reconnect and args.shared_client:
        parser.error('--reconnect switches a remote to your own client; drop --shared-client')
    if args.reconnect and (args.shared_drive or args.root_folder_id):
        parser.error('--reconnect keeps the remote\'s own --shared-drive and --root-folder-id')
    if not shutil.which('rclone'):
        raise SystemExit('rclone is missing from PATH')
    config_path = args.config_file.expanduser().resolve()
    existing = configparser.ConfigParser(interpolation=None)
    existing.read(config_path)
    if args.reconnect:
        if not existing.has_section(args.name) or \
                existing[args.name].get('type', '') != 'drive':
            print(f'  ✗ No Google Drive remote named {args.name} in {config_path}.',
                  file=sys.stderr)
            return 1
        section = {key: value for key, value in existing[args.name].items() if key != 'token'}
        scope = section.get('scope', '').strip() or DEFAULT_SCOPE
    else:
        if existing.has_section(args.name):
            print(f'  ✗ An rclone remote named {args.name} already exists; choose another '
                  f'--name, or add --reconnect to switch it to your own Google API client.',
                  file=sys.stderr)
            return 1
        section = {'type': 'drive', 'scope': {'read-only': SCOPE, 'app-files': 'drive.file',
                                           'full': 'drive'}[args.access or 'read-only']}
        if args.shared_drive:
            section['team_drive'] = args.shared_drive
        if args.root_folder_id:
            section['root_folder_id'] = args.root_folder_id
        scope = section['scope']

    if args.client_file:
        client_id, secret = load_client_file(args.client_file)
    elif args.client_id:
        client_id, secret = args.client_id, read_secret()
    elif args.reconnect and section.get('client_id', '').strip() \
            and section.get('client_secret', '').strip():
        # Already on an own client: sign in again with it (the weekly case in "Testing").
        client_id, secret = section['client_id'].strip(), section['client_secret'].strip()
        print(f'Keeping the Google API client {args.name} already uses; signing in again.')
    elif args.shared_client:
        client_id = secret = None
        print('  ⚠ Using rclone\'s shared Google client: it stops working during 2026 and is',
              file=sys.stderr)
        print('    heavily rate-limited. Switch to your own client later with:',
              file=sys.stderr)
        print(f'      erawan drive configure --name {args.name} --reconnect', file=sys.stderr)
    elif not sys.stdin.isatty():
        print('  ✗ Google Drive needs a Google API client, and there is no terminal to ask '
              'for one.', file=sys.stderr)
        print(f'    Pass --client-file PATH or --client-id ID for your own client ({GUIDE}),',
              file=sys.stderr)
        print('    or --shared-client for rclone\'s shared one, which stops working during '
              '2026.', file=sys.stderr)
        return 2
    else:
        client_id, secret = ask_client(existing, args.name, scope, not args.reconnect)
    if client_id:
        section['client_id'] = client_id
        section['client_secret'] = secret

    token = None
    if args.no_browser:
        print('On a machine that has a browser and rclone, run:')
        print(f'    {authorize_command(client_id, scope)}')
        if client_id:
            print('  It waits for the client secret first; type or paste it there (hidden).')
        token = getpass.getpass('  Paste the token it prints (input hidden): ').strip()
        try:
            parsed = json.loads(token)
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict) or 'access_token' not in parsed:
            raise SystemExit('That is not the token JSON rclone authorize prints')
        section['token'] = token
    else:
        print('Opening a browser to sign in to Google ' +
              ('(read-only access)…' if scope == SCOPE else f'(scope {scope})…'))
        print('When the browser page says "Success! All done. Please go back to rclone.",')
        print('come back to this terminal: rclone is the tool Erawan signs in with.')
    sys.stdout.flush()

    # Sign in against a scratch config so a failed attempt leaves the real one untouched.
    with tempfile.TemporaryDirectory(prefix='erawan-drive-') as scratch:
        scratch_config = Path(scratch) / 'rclone.conf'
        write_scratch(scratch_config, args.name, section)
        code, detail = (0, '') if token else run_rclone(
            sign_in_command(scratch_config, args.name, scope))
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
    print(f'  ✓ Drive listing works: {args.name}: ' +
          ('(read-only)' if scope == SCOPE else f'(scope {scope})'))
    if args.reconnect:
        print(f'  ✓ {args.name} now signs in with your own Google API client')
    return 0


if __name__ == '__main__':
    sys.exit(main())
