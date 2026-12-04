#!/usr/bin/env python3
"""Prepare a Erawan backup, directory consolidation, or duplicate-file review interactively."""

import argparse
import configparser
import curses
import json
import os
from pathlib import Path
import readline  # Enable cursor movement and history editing in input().
import re
import secrets
import shlex
import shutil
import subprocess
import sys
from datetime import date

from backup import (RootFilesystemRefused, check_local_destination, check_root_destination,
                    infer_destination_mount, infer_source_mount, parse_age,
                    parse_size, resolve_state_dir, transfer_parallelism,
                    validate_job_arguments)
from browser import pick_directory
from locations import (backend_type, destination_error, drive_read_only, drive_scope,
                       drive_shared_client, is_remote, parent as location_parent,
                       remote_metadata, shared_client_lines)
from remote_source import GoogleDriveSource, RemoteSource
from remote_source import saved_allow_managed, source_from_location
from docker_endpoint import binding as docker_binding, host_path as docker_host_path
from docker_endpoint import is_docker, normalize as docker_normalize, split as split_docker
import adb_endpoint
import windows
import endpoint_defaults
import multipart
import storage_class
import rsync_transport
from quarantine import destination_kind


PROJECT = Path(__file__).resolve().parents[1]
COLORS = {'heading': '38;2;56;189;248', 'good': '38;2;74;222;128',
          'warn': '38;2;251;191;36', 'bad': '38;2;251;113;133'}
COLOR_MODE = 'auto'
QUARANTINE_PROMPT = ('Hold replaced and excluded copies for N days, e.g. 30 '
                     '(blank = off: overwrite and delete immediately)')
WINDOW_PROMPT = ('Run window, e.g. 22:00-07:00 or Mon-Fri 22:00-07:00; Sat-Sun 00:00-24:00 '
                 '(blank = any time; off removes a saved window)')
END_PROMPT = 'When it closes: soft lets running files finish, hard stops them at once (soft/hard)'
CAP_PROMPT = ('Daily cap per local day, e.g. 50GiB (blank = none; off removes a saved cap)')
CHUNK_PROMPT = ('Multipart chunk size, 5MiB or more, e.g. 16MiB '
                '(blank = rclone\'s 5 MiB; off removes a saved value)')
STORAGE_CLASS_PROMPT = ('Storage class, STANDARD or STANDARD_IA '
                        '(blank = the remote\'s or bucket\'s default; off removes a saved value)')
STORAGE_CLASS_NOTE = ('  Infrequent Access (STANDARD_IA) suits backups: R2 charges $0.01 per GB-month '
                      'against $0.015 for Standard, but $0.01 per GB to read data back, and '
                      'bills each object for 30 days at least. Content verification reads '
                      'everything back; the plan command prints the costs for this job.')
CONCURRENCY_PROMPT = ('Parts of one file uploaded at once, e.g. 8 '
                      '(blank = rclone\'s 4; off removes a saved value)')


def memory_available():
    """MemAvailable in bytes or None; tests replace it to fake a host."""
    return multipart.mem_available()


class Back(Exception):
    pass


class Quit(Exception):
    pass


class RetryStep(Exception):
    pass


def paint(value, kind):
    if (COLOR_MODE == 'never' or
            (COLOR_MODE == 'auto' and
             (not sys.stderr.isatty() or os.environ.get('NO_COLOR') is not None or
              os.environ.get('TERM') == 'dumb'))):
        return value
    return f'\x1b[{COLORS[kind]}m{value}\x1b[0m'


def say(message='', kind=None):
    print(paint(message, kind) if kind else message, file=sys.stderr, flush=True)


def heading(step, title, total=8):
    say()
    say(f'╭─ 🧙 Erawan wizard · {step}/{total} · {title} ' + '─' * 8, 'heading')
    say('  Enter keeps a shown default. Type :back or :quit at any prompt.')


def menu_screen(screen, title, choices, selected=0):
    """Select one item using arrows; return its index after Enter."""
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    screen.keypad(True)
    colorful = curses.has_colors() and COLOR_MODE != 'never' and not (
        COLOR_MODE == 'auto' and os.environ.get('NO_COLOR') is not None)
    if colorful:
        try:
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_CYAN, -1)
        except curses.error:
            colorful = False
    while True:
        screen.erase()
        height, width = screen.getmaxyx()

        def draw(row, value, attribute=0):
            if row < height and width > 1:
                screen.addnstr(row, 0, value, width - 1, attribute)

        draw(0, f'🧙 Erawan wizard · {title}',
             curses.color_pair(1) | curses.A_BOLD if colorful else curses.A_BOLD)
        draw(2, 'Use ↑/↓ or j/k to choose; Enter confirms. q quits.')
        for index, choice in enumerate(choices):
            marker = '❯' if index == selected else ' '
            # Reverse video of the terminal's own colours, in colour mode too: a
            # palette pair such as black on cyan turns into grey on cyan when the
            # terminal draws bold black as "bright black" (Konsole, 2026-11-12).
            attribute = curses.A_REVERSE | curses.A_BOLD if index == selected else 0
            draw(4 + index, f'  {marker} {choice}', attribute)
        screen.refresh()
        key = screen.getch()
        if key in (curses.KEY_UP, ord('k')):
            selected = (selected - 1) % len(choices)
        elif key in (curses.KEY_DOWN, ord('j')):
            selected = (selected + 1) % len(choices)
        elif key in (10, 13, curses.KEY_ENTER):
            return selected
        elif key in (ord('q'), ord('Q'), 27):
            raise Quit()
        elif key in (ord('b'), ord('B'), curses.KEY_BACKSPACE):
            raise Back()
        elif ord('1') <= key < ord('1') + len(choices):
            selected = key - ord('1')


def interactive_menu(title, choices, selected=0):
    if not (sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty() and
            os.environ.get('TERM') not in (None, 'dumb')):
        return None
    try:
        return curses.wrapper(menu_screen, title, choices, selected)
    except curses.error:
        return None


def ask(label, default=None, *, required=True, prefill=False):
    while True:
        terminal = sys.stdin.isatty() and sys.stdout.isatty()
        suffix = (f' [{default}]' if not (terminal and prefill) and default is not None and
                  default != '' else '')
        print(f'  {label}{suffix}: ', end='', file=sys.stderr, flush=True)
        if terminal:
            try:
                if prefill and default:
                    readline.set_startup_hook(lambda: readline.insert_text(default))
                answer = input()
            except EOFError:
                raise Quit() from None
            finally:
                readline.set_startup_hook(None)
        else:
            answer = sys.stdin.readline()
            if not answer:
                raise Quit()
            answer = answer.rstrip('\r\n')
        if answer.lower() in (':back', ':b'):
            raise Back()
        if answer.lower() in (':quit', ':q'):
            raise Quit()
        value = answer if answer else default
        if value is None or (required and not value.strip()):
            say('  ✗ A value is required.', 'bad')
            continue
        if any(char in value for char in ('\n', '\r', '\x00')):
            say('  ✗ Use one line without control characters.', 'bad')
            continue
        return value.strip()


def yes_no(label, default=False):
    option = 'Y/n' if default else 'y/N'
    while True:
        answer = ask(f'{label} ({option})', default='yes' if default else 'no')
        if answer.lower() in ('y', 'yes'):
            return True
        if answer.lower() in ('n', 'no'):
            return False
        say('  ✗ Enter yes or no.', 'bad')


def run_command(argv, *, timeout=30, input_data=None):
    try:
        options = {'capture_output': True, 'timeout': timeout, 'check': False}
        if input_data is None:
            options['stdin'] = subprocess.DEVNULL
        else:
            options['input'] = input_data
        return subprocess.run(argv, **options)
    except (OSError, subprocess.TimeoutExpired):
        return None


def remote_names():
    result = run_command(['rclone', 'listremotes'], timeout=10)
    if result is None or result.returncode:
        return []
    return [name.removesuffix(':') for name in result.stdout.decode('utf-8', 'replace').splitlines()]


def remote_settings(remote):
    """Read only nonsecret remote metadata; never return or print credentials."""
    result = run_command(['rclone', 'config', 'show', remote], timeout=10)
    if result is None or result.returncode:
        return {}
    config = configparser.ConfigParser(interpolation=None)
    try:
        config.read_string(result.stdout.decode('utf-8'))
        section = config[remote]
        return {key: section.get(key, '') for key in
                ('type', 'provider', 'profile', 'region', 'env_auth')}
    except (UnicodeError, configparser.Error, KeyError):
        return {}


def provider_matches(provider, settings):
    return settings.get('type', '').lower() == 's3' and (
        settings.get('provider', '').lower() ==
        ('cloudflare' if provider == 'r2' else 'aws'))


def bucket_failure_reason(result, provider):
    detail = ((result.stderr if result else b'') or b'').decode('utf-8', 'replace').lower()
    if any(term in detail for term in ('nosuchbucket', 'bucket does not exist',
                                       'bucket not found', '404 not found')):
        return 'Bucket not found; check its name or create it before starting.'
    if any(term in detail for term in ('invalidaccesskeyid', 'signaturedoesnotmatch',
                                       'expiredtoken', 'invalidtoken', 'invalid token',
                                       '401 unauthorized')):
        return 'Authentication failed; check the remote credentials or AWS profile.'
    if any(term in detail for term in ('authorizationheadermalformed',
                                       'permanentredirect', 'wrong region',
                                       'incorrect region')):
        return ('Endpoint or jurisdiction may be wrong.' if provider == 'r2' else
                'Bucket region may be wrong; check the remote region.')
    if any(term in detail for term in ('accessdenied', 'access denied', '403 forbidden',
                                       'permission denied')):
        return 'Bucket listing denied; check token scope or bucket list permission.'
    return 'Bucket listing failed; check credentials, bucket name, endpoint or region, and list permission.'


def choose_mode(values):
    """A piped legacy session remains a new-job session unless a CLI selector says otherwise."""
    if values.get('mode'):
        return
    choice = interactive_menu('Choose a job',
                              ['Prepare a new backup', 'Resume an existing backup'])
    values['mode'] = 'resume' if choice == 1 else 'new'


def choose_provider(values):
    if values.get('provider') in ('r2', 's3', 'local', 'remote', 'docker', 'ssh', 'gdrive') and values.get('provider_fixed'):
        return
    current = {'r2': '1', 's3': '2', 'local': '3', 'remote': '4', 'docker': '5', 'ssh': '6', 'gdrive': '7'}.get(values.get('provider'), '1')
    selection = interactive_menu('1/7 · Choose destination',
                                 ['Cloudflare R2', 'AWS S3', 'Mounted local drive or card',
                                  'Existing rclone remote (SFTP, SMB, WebDAV, FTP, …)',
                                  'Docker container path (running container)',
                                  'Linux machine over SSH (rsync)', 'Google Drive'],
                                 int(current) - 1)
    if selection is not None:
        chosen = ('r2', 's3', 'local', 'remote', 'docker', 'ssh', 'gdrive')[selection]
        if values.get('provider') not in (None, chosen):
            for key in ('remote', 'bucket', 'profile', 'region', 'dest', 'dest_mount', 'allow_root_dest'):
                values.pop(key, None)
        values['provider'] = chosen
        say('  ✓ Destination: ' + {'r2': 'Cloudflare R2', 's3': 'AWS S3',
                                   'local': 'mounted local storage',
                                   'remote': 'existing rclone remote',
                                   'docker': 'Docker container path',
                                   'ssh': 'Linux machine over SSH', 'gdrive': 'Google Drive'}[chosen], 'good')
        return
    heading(1, 'Choose destination')
    say('  1  ' + ('●' if current == '1' else '○') + ' Cloudflare R2',
        'heading' if current == '1' else None)
    say('  2  ' + ('●' if current == '2' else '○') + ' AWS S3',
        'heading' if current == '2' else None)
    say('  3  ' + ('●' if current == '3' else '○') + ' Mounted local drive or card',
        'heading' if current == '3' else None)
    say('  4  ' + ('●' if current == '4' else '○') + ' Existing rclone remote',
        'heading' if current == '4' else None)
    say('  5  ' + ('●' if current == '5' else '○') + ' Docker container path',
        'heading' if current == '5' else None)
    say('  6  ' + ('●' if current == '6' else '○') + ' Linux machine over SSH (rsync)',
        'heading' if current == '6' else None)
    say('  7  Google Drive')
    while True:
        choice = ask('Destination (1/2/3/4/5/6/7)', current).lower()
        if choice in ('7', 'gdrive', 'google'):
            values['provider'] = 'gdrive'
            return
        if choice in ('1', 'r2', 'cloudflare'):
            if values.get('provider') not in (None, 'r2'):
                for key in ('remote', 'bucket', 'profile', 'region', 'dest', 'dest_mount', 'allow_root_dest'):
                    values.pop(key, None)
            values['provider'] = 'r2'
            return
        if choice in ('2', 's3', 'aws'):
            if values.get('provider') not in (None, 's3'):
                for key in ('remote', 'bucket', 'profile', 'region', 'dest', 'dest_mount', 'allow_root_dest'):
                    values.pop(key, None)
            values['provider'] = 's3'
            return
        if choice in ('3', 'local', 'card', 'drive'):
            values['provider'] = 'local'
            return
        if choice in ('4', 'remote', 'rclone', 'sftp', 'smb', 'webdav', 'ftp'):
            values['provider'] = 'remote'
            return
        if choice in ('5', 'docker', 'container'):
            values['provider'] = 'docker'
            return
        if choice in ('6', 'ssh', 'rsync'):
            values['provider'] = 'ssh'
            return
        say('  ✗ Choose 1–7 for R2, S3, local, rclone, Docker, SSH, or Google Drive.', 'bad')


def valid_bucket(bucket, provider):
    if provider == 'r2':
        return bool(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{1,61})[a-z0-9]', bucket))
    return (bool(re.fullmatch(r'[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]', bucket)) and
            '..' not in bucket and not re.fullmatch(r'[0-9.]+', bucket))


def bucket_name_help(bucket, provider):
    if provider == 'r2':
        message = ('  ✗ R2 bucket names need 3–63 characters: lowercase letters, '
                   'digits, and hyphens only. Start and end with a letter or digit; '
                   'dots are not allowed.')
        suggestion = bucket_name_suggestion(bucket, provider)
        if suggestion != bucket and valid_bucket(suggestion, 'r2'):
            message += f' Try: {suggestion}'
        return message
    return ('  ✗ S3 bucket names need 3–63 characters: lowercase letters, digits, '
            'hyphens, or dots. Start and end with a letter or digit; '
            'consecutive dots and IP-address-style names are not allowed.')


def bucket_name_suggestion(bucket, provider):
    suggestion = bucket.lower().replace('.', '-') if provider == 'r2' else bucket.lower()
    return suggestion if suggestion != bucket and valid_bucket(suggestion, provider) else None


def choose_local_destination(values):
    heading(2, 'Mounted local destination')
    while True:
        picked = None
        choice = interactive_menu('2/7 · Local destination',
                                  ['Enter or edit a path', 'Browse local directories…'])
        if choice == 1:
            picked = pick_directory(values.get('dest') or str(Path.home()))
        target = Path(picked or ask('Dedicated destination directory',
                                    values.get('dest'))).expanduser().resolve()
        try:
            mount = infer_destination_mount(target)
            check_local_destination(target, mount)
        except RootFilesystemRefused:
            if offer_root_destination(values, target):
                return
            continue
        except (OSError, RuntimeError, ValueError) as exc:
            say(f'  ✗ {exc}', 'bad')
            continue
        say(f'  ✓ Mounted and writable: {mount}', 'good')
        values['dest'] = str(target)
        values.pop('allow_root_dest', None)
        if yes_no('Pin this destination mount in the run command?', True):
            while True:
                entered = Path(ask('Destination mount', str(mount))).expanduser().resolve()
                try:
                    check_local_destination(target, entered)
                except (OSError, RuntimeError, ValueError) as exc:
                    say(f'  ✗ {exc}', 'bad')
                    continue
                values['dest_mount'] = str(entered)
                break
        else:
            values.pop('dest_mount', None)
        return


def offer_root_destination(values, target):
    """A folder on the system disk: explain the guard and offer --allow-root-dest (default no)."""
    try:
        check_root_destination(target, require_empty=values.get('mode') != 'resume')
        check_local_destination(target, Path('/'), allow_root=True)
    except (OSError, RuntimeError, ValueError) as exc:
        say(f'  ✗ {exc}', 'bad')
        return False
    say(f'  ⚠ {target} is on the system disk (the root filesystem). Erawan refuses that by '
        "default, so a missing USB drive can't send the copy to the laptop's own disk. A copy "
        'here is lost if this disk fails.', 'warn')
    if not yes_no('Back up to the system disk anyway (adds --allow-root-dest)?', False):
        return False
    values['dest'] = str(target)
    values['allow_root_dest'] = True
    values.pop('dest_mount', None)
    say(f'  ✓ On the system disk by choice: {target}', 'good')
    return True


def choose_remote_destination(values):
    heading(2, 'Existing rclone remote')
    known = remote_names()
    if values.get('provider') == 'gdrive':
        known = [name for name in drive_remotes()
                 if destination_error(name + ':erawan-backup') is None]
        if not known:
            name = configure_drive_remote(access='app-files')
            known = [name] if name else []
    if not known:
        say('  ✗ No configured rclone remotes. Configure one with rclone config first.', 'bad')
        raise RetryStep()
    labels = [f'{name}:  {backend_type(name + ":").upper() or "UNKNOWN"}' +
              (f' ({drive_scope(name) or "drive"})' if backend_type(name + ':') == 'drive' else '')
              for name in known]
    selected = known.index(values['remote']) if values.get('remote') in known else 0
    choice = interactive_menu('2/7 · Configured rclone remote', labels, selected)
    remote = known[choice] if choice is not None else ask('Configured remote name', known[selected])
    if remote not in known:
        say('  ✗ Choose a configured rclone remote.', 'bad')
        raise RetryStep()
    values['remote'] = remote
    kind = backend_type(remote + ':')
    say(f'  ✓ {remote}: uses the {kind.upper()} backend.', 'good')
    say('  Listing, reading, writing, and full-content readback depend on server permissions.')
    if kind == 'drive':
        scope = drive_scope(remote) or 'drive'
        say(f'  Access: {scope}; 4 transfers, 8 checkers; checksum verification for local sources.')
        say('  The job binds its folder ID and checks free space before copying.')
        if scope != 'drive.file' and not yes_no('Full Drive access: use this remote?', False):
            raise RetryStep()
    if kind == 'ftp':
        say('  ⚠ FTP has no backend checksum; use full-content verification.', 'warn')
    root = remote + ':'
    if kind in ('s3', 'smb'):
        say('  Enter a bucket/share plus a dedicated directory below it.')
    else:
        say('  Enter a dedicated directory. A leading / keeps an absolute remote path.')
    while True:
        choice = interactive_menu('2/7 · Destination directory',
                                  ['Enter or edit a path', 'Browse remote directories…'])
        picked = pick_directory(root) if choice == 1 else None
        default = (values.get('dest', '').split(':', 1)[1]
                   if values.get('dest', '').startswith(root) else
                   f'backup-{date.today().isoformat()}')
        tail = (picked[len(root):] if picked and picked.startswith(root) else
                ask('Dedicated directory below remote root', default))
        dest = root + tail
        issue = destination_error(dest)
        if issue:
            say(f'  ✗ {issue}', 'bad')
            continue
        if kind == 'drive':
            import drive_dest
            try:
                existing = drive_dest.preview_inventory(dest)
                if existing:
                    say('  ⚠ This folder already contains files. Ownership by Erawan is not established.', 'warn')
                free = drive_dest.free_bytes(dest)
                say(f'  Drive free space: {free if free is not None else "unknown"} bytes.')
            except (OSError, RuntimeError, ValueError) as exc:
                say(f'  ✗ {exc}', 'bad')
                raise RetryStep() from exc
        values['dest'] = dest
        say(f'  ✓ Destination: {dest}', 'good')
        return


def choose_docker_destination(values):
    heading(2, 'Docker container destination')
    from browser import running_containers
    names = running_containers()
    if not names:
        say('  ✗ No running Docker containers are available.', 'bad')
        raise RetryStep()
    selected = interactive_menu('2/7 · Running container', names)
    container = names[selected] if selected is not None else ask('Container name', names[0])
    if container not in names:
        say('  ✗ Choose a running container from the list.', 'bad')
        raise RetryStep()
    default = (values.get('dest') if is_docker(values.get('dest', '')) else
               f'docker://{container}/backup-{date.today().isoformat()}')
    while True:
        entered = ask('Dedicated absolute path in container', default)
        try:
            dest = docker_normalize(entered if entered.startswith('docker://') else
                                    f'docker://{container}{entered}')
            if split_docker(dest)[0] != container:
                raise ValueError('Destination must stay in the selected container')
            issue = destination_error(dest)
            if issue:
                raise ValueError(issue)
            details = docker_binding(dest)
            docker_host_path(dest, allow_missing=True)
        except (OSError, RuntimeError, ValueError) as exc:
            say(f'  ✗ {exc}', 'bad')
            continue
        values['dest'] = dest
        say(f"  ✓ {details['context']}/{container} ({details['container_id'][:12]}) · {dest}", 'good')
        say('  ⚠ The directory may be created when the backup runs.', 'warn')
        return


def choose_ssh_destination(values):
    heading(2, 'Linux machine over SSH (rsync)')
    say('  A local source is copied to a dedicated absolute directory on the peer.')
    say('  SSH uses a key or agent. Verify the host-key fingerprint independently.')
    while True:
        entered = ask('SSH destination URL', values.get('dest') or
                      'ssh://user@host/srv/backups/photos')
        try:
            dest = rsync_transport.parse(entered)
        except ValueError as exc:
            say(f'  ✗ {exc}', 'bad')
            continue
        values['dest'] = entered
        say(f'  ✓ {dest.peer}:{dest.path} · rsync delta transfer', 'good')
        return


def choose_destination(values):
    provider = values['provider']
    if provider == 'local':
        return choose_local_destination(values)
    if provider in ('remote', 'gdrive'):
        return choose_remote_destination(values)
    if provider == 'docker':
        return choose_docker_destination(values)
    if provider == 'ssh':
        return choose_ssh_destination(values)
    heading(2, 'Cloudflare R2' if provider == 'r2' else 'AWS S3')
    known = remote_names()
    matching = [name for name in known if provider_matches(provider, remote_settings(name))]
    if matching:
        say('  ✓ Configured matching remotes: ' + ', '.join(matching), 'good')
    else:
        say('  ⚠ No configured remote for this provider was found.', 'warn')
    default_remote = values.get('remote') or (matching[0] if matching else
                                               ('r2' if provider == 'r2' else 'aws-s3'))
    remote = None
    if matching:
        choices = [*matching, 'Enter another remote name…']
        selected = choices.index(default_remote) if default_remote in matching else len(matching)
        selection = interactive_menu('2/7 · Rclone remote', choices, selected)
        if selection is not None and selection < len(matching):
            remote = matching[selection]
            say(f'  ✓ Rclone remote: {remote}', 'good')
    if remote is None:
        while True:
            remote = ask('Rclone remote name', default_remote)
            if re.fullmatch(r'[A-Za-z0-9_-]+', remote):
                break
            say('  ✗ Use letters, digits, underscores, or hyphens.', 'bad')
    values['remote'] = remote
    settings = remote_settings(remote) if remote in known else {}
    if remote in known and not provider_matches(provider, settings):
        say('  ✗ That remote is not configured for the selected provider.', 'bad')
        raise RetryStep()

    bucket_default = values.get('bucket')
    prefill_suggestion = False
    while True:
        bucket = ask('Bucket name', bucket_default, prefill=prefill_suggestion)
        if valid_bucket(bucket, provider):
            break
        say(bucket_name_help(bucket, provider), 'bad')
        bucket_default = bucket_name_suggestion(bucket, provider)
        prefill_suggestion = bucket_default is not None
    values['bucket'] = bucket
    if remote in known:
        choice = interactive_menu('2/7 · Destination prefix',
                                  ['Enter or edit a prefix', 'Browse existing prefixes…'])
        if choice == 1:
            root = f'{remote}:{bucket}'
            picked = pick_directory(root)
            if picked and picked.startswith(root + '/'):
                values['prefix'] = picked[len(root) + 1:]
                say(f'  ✓ Selected existing prefix: {values["prefix"]}', 'good')
            elif picked:
                say('  ⚠ Choose a dedicated prefix below the bucket root.', 'warn')
    while True:
        prefix = ask('Dedicated object prefix', values.get('prefix') or
                     f'backup-{date.today().isoformat()}')
        parts = prefix.split('/')
        if (not prefix.startswith('/') and not prefix.endswith('/') and
                '\\' not in prefix and all(part not in ('', '.', '..') for part in parts)):
            values['prefix'] = prefix
            break
        say('  ✗ Use a relative prefix with no empty or dot components.', 'bad')

    if provider == 's3':
        profile = ask('AWS named profile (empty if remote uses another credential source)',
                      values.get('profile', settings.get('profile', '')), required=False)
        region = ask('AWS region', values.get('region', settings.get('region') or 'us-east-1'))
        values.update(profile=profile, region=region)
    if remote not in known:
        if provider == 'r2':
            say('  Create the bucket first: https://dash.cloudflare.com/?to=/:account/r2/overview')
            say(f'  Or run: erawan r2 create-bucket {shlex.quote(bucket)}')
            say('  The bucket command prompts for a separate account-scoped management token.')
            say('  Create a bucket-scoped Object Read & Write token:')
            say('  https://dash.cloudflare.com/?to=/:account/r2/api-tokens')
            if yes_no('Configure the R2 remote now?', False):
                command = [sys.executable, str(PROJECT / 'bin/configure_r2.py'),
                           '--remote', remote, '--bucket', bucket]
                say('  Credential prompts are hidden; their values will not appear in the command.')
                result = subprocess.run(command, check=False)
                say('  ✓ R2 remote configured.' if result.returncode == 0 else
                    '  ✗ R2 setup did not complete; you can retry later.',
                    'good' if result.returncode == 0 else 'bad')
        else:
            say('  AWS profile setup: https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-files.html')
            if profile and yes_no('Create an S3 rclone remote using this profile?', False):
                command = ['rclone', 'config', 'create', remote, 's3',
                           'provider', 'AWS', 'env_auth', 'true', 'profile', profile,
                           'region', region, 'location_constraint', region,
                           'no_check_bucket', 'true']
                result = run_command(command)
                say('  ✓ S3 remote configured.' if result and result.returncode == 0 else
                    '  ✗ S3 setup did not complete; you can retry later.',
                    'good' if result and result.returncode == 0 else 'bad')
    if provider == 's3':
        say('  New bucket command, if needed: aws s3 mb ' +
            shlex.quote(f's3://{bucket}') + ' --region ' + shlex.quote(values['region']) +
            ((' --profile ' + shlex.quote(values['profile'])) if values['profile'] else ''))


def drive_remotes():
    """Configured rclone remotes whose backend is Google Drive."""
    return [name for name in remote_names() if backend_type(name + ':') == 'drive']


def configure_drive_remote(access='read-only'):
    """Ask the setup questions and run ``erawan drive configure``; the new name or None."""
    say('  No Google Drive remote is configured.')
    if access == 'read-only':
        say('  This source remote asks Google for read-only access (drive.readonly).')
    else:
        say('  This destination uses drive.file: files authorized for this Google API client.')
    existing = remote_names()
    while True:
        name = ask('Remote name', 'gdrive')
        if not re.fullmatch(r'[A-Za-z0-9_-]+', name):
            say('  ✗ Use letters, digits, underscores, or hyphens.', 'bad')
        elif name in existing:
            say(f'  ✗ An rclone remote named {name} already exists; choose another name.', 'bad')
        else:
            break
    command = [sys.executable, str(PROJECT / 'bin/configure_drive.py'), '--name', name]
    if access != 'read-only':
        command += ['--access', access]
    while True:
        kind = ('my-drive' if access == 'app-files' else
                ask('Which Drive? (my-drive/shared-drive)', 'my-drive').lower())
        if kind in ('my-drive', 'shared-drive'):
            break
        say('  ✗ Enter my-drive or shared-drive.', 'bad')
    if kind == 'shared-drive':
        command += ['--shared-drive', ask('Shared drive ID')]
    # Own client by default: rclone's shared one stops working during 2026.
    say("  Drive signs in through your own Google API client: rclone's shared")
    say('  client stops working during 2026 and is heavily rate-limited.')
    while True:
        client = ask('Google API client (own/shared)', 'own').lower()
        if client in ('own', 'shared'):
            break
        say('  ✗ Enter own or shared.', 'bad')
    if client == 'shared':
        command.append('--shared-client')
    else:
        say('  Next: reuse the client of another Drive remote, or follow the printed')
        say('  steps to create one; the client secret is asked for with hidden input.')
    if not yes_no('Open a browser on this machine to sign in?', True):
        command.append('--no-browser')
    result = subprocess.run(command, check=False)
    if result.returncode:
        say('  ✗ Drive setup did not complete; you can retry later.', 'bad')
        return None
    return name


def choose_drive_remote():
    """The Drive remote to browse: an existing one, or a freshly configured one."""
    names = drive_remotes()
    if not names:
        return configure_drive_remote()
    labels = ', '.join(
        f'{name} ({"read-only" if drive_read_only(drive_scope(name)) else "can write"}'
        f'{", shared client" if drive_shared_client(name) else ""})'
        for name in names)
    say(f'  Google Drive remotes: {labels}')
    remote = ask('Configured source remote', names[0])
    if remote not in names:
        say('  ✗ Choose a configured Google Drive remote.', 'bad')
        return None
    return remote


def confirm_drive_source(values, source):
    """Drive-only questions after the folder is chosen; False sends the step back."""
    name = source.remote_name
    scope = drive_scope(name)
    if drive_read_only(scope):
        say(f'  ✓ Google Drive access is read-only ({scope}).', 'good')
    else:
        say(f'  ⚠ {name} is authorized with scope "{scope or "drive"}" (read and write).', 'warn')
        say('    Erawan only reads a source, but this token could change or')
        say('    delete Drive files if another tool used it.')
        say('    Create a read-only remote for backups instead:')
        say(f'      erawan drive configure --name {name}-ro')
        if not yes_no(f'Continue with {name} anyway?', False):
            return False
    if drive_shared_client(name):
        warning, fix = shared_client_lines(name)
        say(f'  ⚠ {warning}', 'warn')
        say(f'    {fix}')
    # Drive calls can take half a minute each; say so instead of sitting silent.
    say('  … Reading the folder ID from Google Drive (this can take a minute)')
    identifier = source.folder_id()
    shown = identifier if len(identifier) <= 12 else f'{identifier[:5]}…{identifier[-3:]}'
    say(f'  ✓ Bound to Drive folder ID {shown}; a different account or', 'good')
    say('    folder under the same remote name will stop a resumed job.')
    # No question here (Will, 2026-11-12: "seems weird it asks about google docs").
    # The wizard states the default and names the flag that changes it; a job that
    # already exports keeps doing so.
    docs = values.get('drive_docs') if values.get('drive_docs') in GoogleDriveSource.DOCS_MODES \
        else 'skip'
    say('  Shortcuts are not followed. Trashed files are not listed.')
    if docs == 'export':
        say('  Google Docs, Sheets and Slides are copied as docx/xlsx/pptx exports;')
        say('  they cannot be verified against Drive and are reported separately.')
    else:
        say('  Google Docs, Sheets and Slides are listed in the plan but not copied.')
        say('  To copy them as docx/xlsx/pptx, add --drive-docs export to the run command.')
    values['drive_docs'] = source.docs = docs
    return True


def wizard_source(values):
    """The job's source object, carrying the Drive document mode when it has one."""
    return source_from_location(values['source'], drive_docs=values.get('drive_docs'),
                                allow_managed=saved_allow_managed(values['state'])
                                if values.get('state') else ())


def phone_destination_ok(values):
    """Phase 1 copies a phone folder to a local or mounted directory only."""
    if Path(values.get('dest') or '').is_absolute():
        return True
    say('  ✗ An Android phone source copies to a local or mounted directory for now; '
        'go back (:back) and choose that destination first.', 'bad')
    return False


def choose_phone_folder(values):
    """Pick a phone that is ready on USB, then a folder on it."""
    if not phone_destination_ok(values):
        return None
    try:
        ready = [phone for phone in adb_endpoint.phones(details=False)
                 if phone['state'] == 'ready']
    except RuntimeError as exc:
        say(f'  ✗ {exc}', 'bad')
        return None
    if not ready:
        say('  ✗ No Android phone is ready on USB. Run erawan phone list for the one step '
            'that fixes it.', 'bad')
        return None
    labels = [f"📱 {phone.get('model') or 'Android phone'}  {phone['serial']} · USB "
              f"{phone.get('port') or '?'}" for phone in ready]
    selected = interactive_menu('3/7 · Android phone', labels)
    chosen = ready[selected if selected is not None else 0]
    start = f"adb://{chosen['serial']}{adb_endpoint.PRIMARY}"
    say(f"  ✓ {labels[ready.index(chosen)]} is ready.", 'good')
    return pick_directory(start) or ask('Folder on the phone', start + '/DCIM')


def choose_source(values):
    heading(3, 'Source directory')
    while True:
        picked = None
        choice = interactive_menu('3/7 · Source directory',
                                  ['Enter or edit a local path', 'Browse directories…',
                                   'Existing rclone remote directory',
                                   'Google Drive…',
                                   'Docker container path…',
                                   'Android phone (USB)…'])
        if choice == 1:
            picked = pick_directory(values.get('source') or str(Path.home()))
            if picked:
                say(f'  ✓ Selected source directory: {picked}', 'good')
        if choice == 2:
            names = remote_names()
            if not names:
                say('  ✗ Configure an rclone remote first.', 'bad')
                continue
            remote = ask('Configured source remote', names[0])
            if remote not in names:
                say('  ✗ Choose a configured rclone remote.', 'bad')
                continue
            picked = pick_directory(remote + ':')
            if not picked:
                picked = ask('Remote source directory', remote + ':')
        if choice == 3:
            remote = choose_drive_remote()
            if remote is None:
                continue
            picked = pick_directory(remote + ':')
            if not picked:
                picked = ask('Remote source directory', remote + ':')
        if choice == 4:
            from browser import running_containers
            names = running_containers()
            if not names:
                say('  ✗ No running Docker containers are available.', 'bad')
                continue
            selected = interactive_menu('3/7 · Running container', names)
            container = names[selected] if selected is not None else ask('Container name', names[0])
            if container not in names:
                say('  ✗ Choose a running container from the list.', 'bad')
                continue
            picked = pick_directory(f'docker://{container}/')
            if not picked:
                picked = ask('Absolute source path in container', f'docker://{container}/')
        if choice == 5:
            picked = choose_phone_folder(values)
            if not picked:
                continue
        entered = picked or ask('Source directory', values.get('source'))
        try:
            source = source_from_location(entered, drive_docs=values.get('drive_docs'))
        except (OSError, RuntimeError, ValueError) as exc:
            say(f'  ✗ {exc}', 'bad')
            continue
        try:
            exists = source.is_dir()
        except (OSError, RuntimeError, ValueError) as exc:
            say(f'  ✗ {exc}', 'bad')
            continue
        if not exists:
            say(f'  ✗ Directory not found: {source}', 'bad')
            continue
        if not isinstance(source, RemoteSource) and not os.access(source, os.R_OK | os.X_OK):
            say(f'  ✗ Directory is not readable: {source}', 'bad')
            continue
        values['source'] = str(source)
        say(f'  ✓ Readable directory: {source}', 'good')
        say('  ✓ Source is an Android phone over USB; it is read, never changed.'
            if adb_endpoint.is_adb(source) else
            '  ✓ Source is a Docker container path.' if is_docker(source) else
            '  ✓ Source is a configured remote.' if isinstance(source, RemoteSource) else
            '  ✓ Source is a mount point.' if source.is_mount() else
            '  ⚠ Source is not itself a mount point.',
            'good' if isinstance(source, RemoteSource) or source.is_mount() else 'warn')
        if isinstance(source, GoogleDriveSource):
            try:
                accepted = confirm_drive_source(values, source)
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
                say(f'  ✗ {exc}', 'bad')
                continue
            if not accepted:
                continue
        else:
            values.pop('drive_docs', None)
        return


def choose_job(values):
    heading(4, 'Job and copy settings')
    source = wizard_source(values)
    suggested = re.sub(r'[^A-Za-z0-9_-]+', '-', source.name).strip('-') or 'backup'
    while True:
        job = ask('Job name', values.get('job') or suggested)
        try:
            default_state = resolve_state_dir(None, job)
        except ValueError as exc:
            say(f'  ✗ {exc}', 'bad')
            continue
        values['job'] = job
        break
    state = Path(ask('State directory', values.get('state') or
                     str(default_state))).expanduser().resolve()
    values['state_dir'] = str(state) if state != default_state else None
    exclude = Path(ask('Exclusion file', values.get('exclude') or
                       str(Path.home() / f'{job}.exclude'))).expanduser().resolve()
    values['exclude'] = str(exclude)
    mounted = infer_source_mount(source) if not isinstance(source, RemoteSource) else None
    values['require_mount'] = (yes_no('Require this source to stay mounted?',
                                      values.get('require_mount', bool(mounted))) if mounted else False)
    if not mounted:
        say('  ⚠ No non-root source mount was found.', 'warn')
    elif mounted != source:
        say(f'  ✓ Source is inside mounted filesystem: {mounted}', 'good')
    if yes_no('Customize filesystem, selection, prune, or transfer limits?',
              values.get('advanced', False)):
        values['advanced'] = True
        options = dict(values.get('options', {}))
        options['one_file_system'] = (False if isinstance(source, RemoteSource) else yes_no(
            'Stay on the source filesystem?', options.get('one_file_system', False)))
        prompts = (
            ('min_size', 'Minimum source size (blank = any)', parse_size),
            ('max_size', 'Maximum source size (blank = any)', parse_size),
            ('min_age', 'Minimum file age, e.g. 7d (blank = any)', parse_age),
            ('max_age', 'Maximum file age, e.g. 12w (blank = any)', parse_age),
            ('max_prune_files', 'Maximum destination deletions (blank = no limit)', int),
            ('max_prune_bytes', 'Maximum destination bytes deleted (blank = no limit)', parse_size),
            ('transfers', 'Parallel transfers (blank = provider default)', int),
            ('checkers', 'Parallel checkers (blank = provider default)', int),
            ('bwlimit', 'Bandwidth limit or timetable (blank = unlimited)', str),
            ('quarantine_days', QUARANTINE_PROMPT, int),
        )
        if values['provider'] == 'ssh':
            prompts = tuple(item for item in prompts if item[0] not in
                            ('max_prune_files', 'max_prune_bytes', 'transfers',
                             'checkers', 'quarantine_days'))
        if adb_endpoint.is_adb(values.get('source', '')):
            prompts = tuple(item for item in prompts if item[0] in
                            ('min_size', 'max_size', 'min_age', 'max_age'))
        for key, label, parse in prompts:
            while True:
                answer = ask(label, options.get(key, ''), required=False)
                if not answer:
                    options.pop(key, None)
                    break
                try:
                    parsed = parse(answer)
                    if key in ('transfers', 'checkers') and parsed < 1:
                        raise ValueError('must be positive')
                    if key == 'max_prune_files' and parsed < 0:
                        raise ValueError('must be zero or greater')
                    if key == 'quarantine_days' and not 1 <= parsed <= 365:
                        raise ValueError('must be 1 to 365 days')
                    if key == 'bwlimit':
                        probe = run_command(['rclone', '--bwlimit', answer, 'version'], timeout=10)
                        if probe is None or probe.returncode:
                            raise ValueError('rclone rejected this bandwidth limit')
                    options[key] = answer
                    break
                except ValueError as exc:
                    say(f'  ✗ {label}: {exc}', 'bad')
        try:
            for lower, upper in (('min_size', 'max_size'), ('min_age', 'max_age')):
                if lower in options and upper in options:
                    parse = parse_size if lower.endswith('size') else parse_age
                    if parse(options[lower]) > parse(options[upper]):
                        raise ValueError(f'--{lower.replace("_", "-")} exceeds '
                                         f'--{upper.replace("_", "-")}')
        except ValueError as exc:
            say(f'  ✗ {exc}', 'bad')
            raise RetryStep() from exc
        values['options'] = options
    else:
        values['advanced'] = False
        values['options'] = {}
    dest = (values['dest'] if values['provider'] in ('local', 'remote', 'docker', 'ssh', 'gdrive') else
            f"{values['remote']}:{values['bucket']}/{values['prefix']}")
    try:
        if values['provider'] == 'ssh':
            rsync_transport.parse(dest)
            if not isinstance(source, Path):
                raise ValueError('SSH destination requires a local source')
            if state.is_relative_to(source) or exclude.is_relative_to(source):
                raise ValueError('State and exclusion file must be outside the source')
            if any(values['options'].get(key) for key in
                   ('max_prune_files', 'max_prune_bytes', 'quarantine_days')):
                raise ValueError('SSH destination does not support prune limits or quarantine')
        else:
            validate_job_arguments(source, state, exclude, dest, values['require_mount'],
                                   destination_mount=(Path(values['dest_mount']) if
                                                      values.get('dest_mount') else None),
                                   one_file_system=values['options'].get('one_file_system', False),
                                   allow_root=bool(values.get('allow_root_dest')))
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        say(f'  ✗ {exc}', 'bad')
        say('  Type :back for an earlier step, or press Enter to edit this step.')
        ask('Edit job settings?', 'yes')
        raise RetryStep()
    values['state'] = str(state)
    values['dest'] = dest
    say(f'  ✓ Job configuration is valid. State: {state}', 'good')
    say('  ⚠ A missing exclusion file will be created empty when the backup starts.', 'warn')


def choose_resume(values):
    heading(1, 'Resume an existing job', 6)
    state = values.get('resume_state')
    if not state:
        base = Path(os.environ.get('XDG_STATE_HOME', str(Path.home() / '.local/state')))
        base /= 'erawan'
        names = sorted(path.name for path in base.iterdir() if (path / 'job.json').is_file()) \
            if base.is_dir() else []
        choice = (interactive_menu('Existing job', [*names, 'Enter a state directory…'])
                  if names and len(names) < 12 else None)
        if choice is not None and choice < len(names):
            state = str(base / names[choice])
        else:
            entered = ask('Job name or state directory', required=True)
            state = (str(resolve_state_dir(None, entered)) if '/' not in entered
                     else str(Path(entered).expanduser().resolve()))
    state = Path(state).expanduser().resolve()
    try:
        from catalog_revision import assert_ready
        assert_ready(state)
        binding = json.loads((state / 'job.json').read_text())
        source = source_from_location(binding['source'], drive_docs=binding.get('drive_docs'),
                                      allow_managed=saved_allow_managed(state))
        dest = binding['destination']
        excludes = Path(binding['exclusion_file'])
        named = (bool(re.fullmatch(r'[A-Za-z0-9_-]+', state.name)) and
                 resolve_state_dir(None, state.name) == state)
        options_path = state / 'options.json'
        saved_options = json.loads(options_path.read_text()) if options_path.exists() else {}
        status_path = state / 'status.json'
        saved_status = json.loads(status_path.read_text()) if status_path.exists() else {}
    except (OSError, ValueError, KeyError, RuntimeError, json.JSONDecodeError) as exc:
        say(f'  ✗ Cannot load this job: {exc}', 'bad')
        raise RetryStep() from exc
    values.update(mode='resume', job=state.name if named else None,
                  state=str(state), state_dir=None if named else str(state),
                  source=str(source), dest=dest, exclude=str(excludes),
                  drive_docs=binding.get('drive_docs'),
                  remote=None if Path(dest).is_absolute() or is_docker(dest) or dest.startswith('ssh://') else dest.split(':', 1)[0],
                  bucket=None if Path(dest).is_absolute() or is_docker(dest) or dest.startswith('ssh://') else
                  dest.split(':', 1)[1].split('/', 1)[0],
                  require_mount=bool(binding.get('require_mount')),
                  dest_mount=(None if binding.get('allow_root_dest') else
                              binding.get('destination_mount')),
                  allow_root_dest=bool(binding.get('allow_root_dest')),
                  provider='local' if Path(dest).is_absolute() else 'docker' if is_docker(dest) else
                  'ssh' if dest.startswith('ssh://') else
                  ('r2' if remote_settings(dest.split(':', 1)[0]).get('provider', '').lower()
                   == 'cloudflare' else 's3'
                   if remote_settings(dest.split(':', 1)[0]).get('provider', '').lower()
                   == 'aws' else 'remote'),
                  options={key: str(saved_options[key]) for key in
                           ('min_size', 'max_size', 'min_age', 'max_age',
                            'max_prune_files', 'max_prune_bytes', 'transfers',
                            'checkers', 'bwlimit', 'quarantine_days',
                            'window', 'window_end', 'zone', 'daily_cap',
                            'chunk_size', 'upload_concurrency', 'storage_class')
                           if saved_options.get(key) is not None},
                  verify_mode=saved_status.get('verification_mode', 'auto'),
                  delete_source=bool(saved_status.get('delete_source_after_verify')))
    if binding.get('one_file_system'):
        values['options']['one_file_system'] = True
    if values['provider'] == 'ssh':
        values['options']['rsync_inplace'] = saved_options.get('rsync_inplace', False)
        values['options']['ssh_compress'] = saved_options.get('ssh_compress', 'off')
    values['saved_binding'] = binding
    values['resume_state'] = str(state)
    catalog_path = state / 'all.nul'
    if catalog_path.exists():
        try:
            values['catalog_count'] = catalog_path.read_bytes().count(b'\0')
            values['catalog_cursor'] = int((state / 'cursor.txt').read_text()) \
                if (state / 'cursor.txt').exists() else 0
        except (OSError, ValueError):
            values.pop('catalog_count', None)
            values.pop('catalog_cursor', None)
    say(f'  SOURCE  {source}')
    say(f'  DEST    {dest}')
    say(f'  STATE   {state}')
    if 'catalog_count' in values:
        say(f'  CATALOG {values["catalog_count"]:,} paths; '
            f'cursor {values["catalog_cursor"]:,}')
    say('  ✓ Saved source, destination, exclusion file, and mount guards are fixed.', 'good')


def choose_resume_settings(values):
    heading(2, 'Resume settings', 6)
    options = values['options']
    if not yes_no('Change prune or transfer limits?', False):
        return
    prompts = (
        ('max_prune_files', 'Maximum destination deletions (blank = no limit)', int),
        ('max_prune_bytes', 'Maximum destination bytes deleted (blank = no limit)', parse_size),
        ('transfers', 'Parallel transfers (blank = provider default)', int),
        ('checkers', 'Parallel checkers (blank = provider default)', int),
        ('bwlimit', 'Bandwidth limit or timetable (blank = unlimited)', str),
        ('quarantine_days', QUARANTINE_PROMPT, int),
    )
    if values['provider'] == 'ssh':
        prompts = tuple(item for item in prompts if item[0] not in
                        ('max_prune_files', 'max_prune_bytes', 'transfers',
                         'checkers', 'quarantine_days'))
    for key, label, parse in prompts:
        while True:
            answer = ask(label, options.get(key, ''), required=False)
            if not answer:
                options.pop(key, None)
                break
            try:
                parsed = parse(answer)
                if key in ('transfers', 'checkers') and parsed < 1:
                    raise ValueError('must be positive')
                if key == 'max_prune_files' and parsed < 0:
                    raise ValueError('must be zero or greater')
                if key == 'quarantine_days' and not 1 <= parsed <= 365:
                    raise ValueError('must be 1 to 365 days')
                if key == 'bwlimit':
                    probe = run_command(['rclone', '--bwlimit', answer, 'version'], timeout=10)
                    if probe is None or probe.returncode:
                        raise ValueError('rclone rejected this bandwidth limit')
                options[key] = answer
                break
            except ValueError as exc:
                say(f'  ✗ {label}: {exc}', 'bad')


def choose_ssh_controls(values):
    options = values.setdefault('options', {})
    say('  SSH write mode: temporary-file publication is the default.')
    say('  In-place updates can leave incomplete files after a stop. Use an exclusive')
    say('  destination and quiescent sources; existing destination hard links and')
    say('  symlink paths are refused. The peer needs python3 for this check.', 'warn')
    options['rsync_inplace'] = yes_no('Update destination files in place?',
                                    options.get('rsync_inplace', False))
    while True:
        compression = ask('Transfer compression (rsync over SSH): off, zstd, lz4',
                          options.get('ssh_compress', 'off')).lower()
        if compression in ('off', 'zstd', 'lz4'):
            options['ssh_compress'] = compression
            break
        say('  Choose off, zstd or lz4.', 'bad')


def choose_schedule(values):
    """When may this job transfer: the run window, how it ends, and the daily cap."""
    resume = values.get('mode') == 'resume'
    heading(3 if resume else 5, 'When may this job transfer?', 6 if resume else 8)
    options = values.setdefault('options', {})
    if values.get('provider') == 'ssh':
        choose_ssh_controls(values)
    if adb_endpoint.is_adb(values.get('source', '')):
        for key in ('window', 'window_end', 'daily_cap', 'zone', 'bwlimit'):
            options.pop(key, None)
        say('  ✓ A phone job copies whenever it runs; run windows and the daily cap are '
            'not available for phones yet.', 'good')
        return
    say(f'  {"Bandwidth":15} {options.get("bwlimit") or "unlimited"} '
        '(set with the transfer limits)')
    zone = None
    while True:
        answer = ask(WINDOW_PROMPT, options.get('window', ''), required=False)
        if not answer or answer.lower() == 'off':
            for key in ('window', 'window_end'):
                options.pop(key, None)
            if answer.lower() == 'off' and resume:
                options['window'] = 'off'
            schedule = None
            break
        zone = ask_zone(options)
        try:
            schedule = windows.parse(answer, zone)
        except ValueError as exc:
            say(f'  ✗ {exc}', 'bad')
            continue
        break
    if schedule is not None:
        while True:
            end = ask(END_PROMPT, options.get('window_end') or
                      ('hard' if values.get('provider') == 'ssh' else 'soft')).lower()
            if end in windows.END_MODES:
                if values.get('provider') == 'ssh' and end != 'hard':
                    say('  ✗ SSH rsync windows currently require a hard end.', 'bad')
                    continue
                break
            say('  ✗ Enter soft or hard.', 'bad')
        options.update(window=schedule.text, zone=zone, window_end=end)
    while values.get('provider') != 'ssh':
        cap = ask(CAP_PROMPT, str(options.get('daily_cap', '')), required=False)
        if not cap or cap.lower() == 'off':
            options.pop('daily_cap', None)
            if cap.lower() == 'off' and resume:
                options['daily_cap'] = 'off'
            break
        try:
            if parse_size(cap) < 1:
                raise ValueError('must be at least 1 byte')
        except ValueError as exc:
            say(f'  ✗ Daily cap: {exc}', 'bad')
            continue
        options['daily_cap'] = cap
        if zone is None:
            zone = ask_zone(options)
            options['zone'] = zone
        break
    if values.get('provider') == 'ssh':
        options.pop('daily_cap', None)
        say('  Daily cap is unavailable for SSH rsync jobs.', 'warn')
    if schedule is None and options.get('daily_cap') in (None, 'off'):
        options.pop('zone', None)
    if schedule is None:
        say('  Run window: any time · copying and verification are not gated by time.')
    else:
        say(f'  ✓ Run window: {windows.describe(options)}', 'good')
        say(f'    {windows.state_text(options)}')
    if options.get('daily_cap') not in (None, 'off'):
        say(f'  ✓ Daily cap: {options["daily_cap"]} per local day ({options["zone"]}) · '
            'copies run one file at a time (transfers 1) so the cap holds', 'good')
        say('    The cap counts completed files only: bytes of a file cut off are not '
            'counted. With a metered link prefer the soft end.')
        say('    A file larger than the cap never transfers; the plan command names any.')
    say('  ! Stopping ends the running files. They restart from the beginning; finished '
        'files are never sent again.', 'warn')
    say('    Whether a cloud upload can resume has not been verified, so nothing here '
        'promises it.')
    say('  The window gates copying and verification; the cap limits copying only. '
        'Pruning and journaling are not gated.')
    if schedule is not None:
        say('  The plan command printed at the end shows the expected overshoot of a soft '
            'close.')
    if is_s3(values):
        choose_multipart(values)


def effective_verification(values, mode):
    """The level the runner will use for ``mode``; same rule as ``backup run``."""
    source = values.get('source', '')
    provider = values['provider']
    # The provider fixes the type for these; other choices are read from the destination.
    known = {'r2': 's3', 's3': 's3', 'ssh': '', 'docker': 'docker', 'local': 'local', 'gdrive': 'drive'}.get(provider)
    return endpoint_defaults.verification_mode(
        mode, dest=values.get('dest', ''), dest_type=known,
        source_remote=(is_remote(source) or (is_docker(source) and
                       (known or backend_type(values.get('dest', ''))) != 'drive')),
        local_mount=provider == 'local')


def is_s3(values):
    """R2, S3, or an existing remote of rclone type s3."""
    if values.get('provider') in ('r2', 's3'):
        return True
    return bool(values.get('dest')) and destination_kind(values['dest']) == 's3'


def choose_multipart(values):
    """Chunk size and parts at once for S3-type destinations, with the memory line."""
    options = values['options']
    for key, label, parse in (
            ('chunk_size', CHUNK_PROMPT, lambda text: multipart.parse_chunk(text, parse_size)),
            ('upload_concurrency', CONCURRENCY_PROMPT, multipart.parse_concurrency)):
        while True:
            answer = ask(label, str(options.get(key, '')), required=False)
            if not answer or answer.lower() == 'off':
                options.pop(key, None)
                if answer.lower() == 'off' and values.get('mode') == 'resume':
                    options[key] = 'off'
                break
            try:
                parse(answer)
            except ValueError as exc:
                say(f'  ✗ {exc}', 'bad')
                continue
            options[key] = answer
            break
    say(STORAGE_CLASS_NOTE)
    while True:
        answer = ask(STORAGE_CLASS_PROMPT, str(options.get('storage_class', '')), required=False)
        if not answer or answer.lower() == 'off':
            options.pop('storage_class', None)
            if answer.lower() == 'off' and values.get('mode') == 'resume':
                options['storage_class'] = 'off'
            break
        try:
            options['storage_class'] = storage_class.parse(answer)
        except ValueError as exc:
            say(f'  ✗ {exc}', 'bad')
            continue
        break
    memory_lines(values)


def memory_lines(values):
    """The memory the multipart settings imply, as plan and the run judge it."""
    options = values.get('options', {})
    numbers = {}
    for key, parse in (('chunk_size', parse_size), ('upload_concurrency', int)):
        if options.get(key) not in (None, 'off'):
            numbers[key] = parse(str(options[key]))
    capped = options.get('daily_cap') not in (None, 'off')
    transfers = (1 if capped else int(options['transfers']) if options.get('transfers')
                 else transfer_parallelism(values.get('dest', ''))[0])
    verdict, line, notes = multipart.assess(transfers, numbers, memory_available())
    mark = {'ok': '✓', 'warn': '⚠', 'refuse': '✗'}[verdict]
    say(f'  {"Multipart":15} {line} {mark}',
        {'ok': 'good', 'warn': 'warn', 'refuse': 'bad'}[verdict])
    for note in notes:
        say(f'    {note}', 'bad' if verdict == 'refuse' else 'warn')
    if verdict == 'refuse':
        say('    The run command refuses this; add --accept-memory to that run to override it.')
    return verdict


def ask_zone(options):
    try:
        default = options.get('zone') or windows.host_zone()
    except ValueError as exc:
        say(f'  ⚠ {exc}', 'warn')
        default = None
    while True:
        zone = ask('Time zone (IANA name)', default)
        try:
            windows.zone_info(zone)
            return zone
        except ValueError as exc:
            say(f'  ✗ {exc}', 'bad')


def choose_verification(values):
    heading(4 if values.get('mode') == 'resume' else 6,
            'Verification and source retention',
            6 if values.get('mode') == 'resume' else 8)
    if adb_endpoint.is_adb(values.get('source', '')):
        values['verify_mode'] = 'hash'
        values['delete_source'] = False
        say('  ✓ SHA-256 on the phone compared with SHA-256 of each copy.', 'good')
        say('  The phone is never changed; source deletion is unavailable for phones.', 'warn')
        return
    if values.get('provider') == 'ssh':
        values['verify_mode'] = 'hash'
        values['delete_source'] = False
        say('  ✓ rsync checksum comparison on both peers after copy.', 'good')
        say('  Source files stay in place; SSH source deletion is unavailable.', 'warn')
        say('  A disposable restore probe checks attributes on the SSH peer.', 'good')
        return
    labels = ['Auto (content for local/generic remote; hashes for S3/R2)',
              'Size only', 'Available hashes', 'Full content', 'Skip verification']
    modes = ['auto', 'size', 'hash', 'content', 'none']
    current = values.get('verify_mode', 'auto')
    while True:
        selected = interactive_menu('Verify and retain', labels,
                                    modes.index(current) if current in modes else 0)
        if selected is None:
            while True:
                answer = ask('Verification (auto/size/hash/content/none)', current).lower()
                if answer in modes:
                    selected = modes.index(answer)
                    break
                say('  ✗ Choose auto, size, hash, content, or none.', 'bad')
        mode = modes[selected]
        if mode != 'hash' or (backend_type(values.get('dest', '')) != 'ftp' and
                              backend_type(values.get('source', '')) != 'ftp'):
            break
        say('  ✗ FTP has no backend hashes; choose Full content or Size only.', 'bad')
        current = 'content'
    effective = effective_verification(values, mode)
    if effective == 'hash' and values['provider'] in ('remote', 'gdrive') and backend_type(values.get('dest', '')) != 'drive':
        say('  ⚠ This backend may have no common hash; choose content for a full readback.', 'warn')
    say(f'  Effective verification: {effective}', 'good' if effective == 'content' else 'warn')
    if effective in ('none', 'size', 'hash') or is_remote(values.get('source', '')) or is_docker(values.get('source', '')):
        values['delete_source'] = False
        say('  Source deletion is unavailable for remote sources or without full-content verification.', 'warn')
    else:
        values['delete_source'] = yes_no('Delete source files after full verification?',
                                         values.get('delete_source', False))
    if values['delete_source'] and mode == 'auto':
        mode = 'content'
        say('  ✓ Full-content verification will be explicit in the run command.', 'good')
    values['verify_mode'] = mode


def probe_write(dest):
    key = f'{dest}/.erawan-wizard-probe-{secrets.token_hex(8)}'
    payload = secrets.token_bytes(64)
    issue = None
    try:
        result = run_command(['rclone', 'rcat', key], timeout=45, input_data=payload)
        if result is None or result.returncode:
            issue = 'Test upload failed; check object-write permission and destination.'
        else:
            result = run_command(['rclone', 'cat', key], timeout=45)
            if result is None or result.returncode or result.stdout != payload:
                issue = 'Test readback failed or differed from the uploaded bytes.'
    finally:
        result = run_command(['rclone', 'deletefile', key] +
                             (['--drive-use-trash=false'] if backend_type(key) == 'drive' else []), timeout=45)
        if result is None or result.returncode:
            issue = f'{issue or "Test object cleanup failed."} Could not confirm cleanup of {key}'
    return issue


def verify(values):
    heading(5 if values.get('mode') == 'resume' else 7, 'Verify setup',
            6 if values.get('mode') == 'resume' else 8)
    failures = []
    if values['provider'] == 'ssh':
        for executable in ('rsync', 'ssh', 'ssh-keyscan', 'ssh-keygen'):
            if not shutil.which(executable):
                failures.append(f'{executable} is missing from PATH.')
        try:
            dest = rsync_transport.parse(values['dest'])
            if not isinstance(source_from_location(values['source']), Path):
                raise ValueError('SSH destination requires a local source')
            state = Path(values['state'])
            if (state / 'known_hosts').exists():
                rsync_transport.check_peer(dest, state,
                    compression=values.get('options', {}).get('ssh_compress', 'off'))
                say('  ✓ Pinned SSH host key and peer rsync are available.', 'good')
            else:
                scan = subprocess.run(['ssh-keyscan', '-T', '8', '-p', str(dest.port),
                                       dest.host], capture_output=True, timeout=15,
                                      check=False)
                fingerprints = rsync_transport._fingerprints(scan.stdout)
                say('  Host-key fingerprint offered: ' + ', '.join(sorted(fingerprints)))
                answer = ask('Independently verified fingerprint (SHA256:...)',
                             required=False)
                if answer not in fingerprints:
                    raise ValueError('Host-key fingerprint was not independently confirmed')
                values['ssh_host_key'] = answer
                say('  ✓ The run command will pin that host key before copying.', 'good')
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            failures.append(str(exc))
        for failure in failures:
            say(f'  ✗ {failure}', 'bad')
        values['failures'] = failures
        return
    if not shutil.which('rclone'):
        failures.append('rclone is missing from PATH.')
    if all(key in values for key in ('source', 'state', 'exclude', 'dest')):
        try:
            validate_job_arguments(wizard_source(values), Path(values['state']),
                                   Path(values['exclude']), values['dest'],
                                   values.get('require_mount', False),
                                   destination_mount=(Path(values['dest_mount']) if
                                                      values.get('dest_mount') else None),
                                   one_file_system=bool(values.get('options', {}).get(
                                       'one_file_system')),
                                   allow_root=bool(values.get('allow_root_dest')))
        except (OSError, RuntimeError, ValueError) as exc:
            failures.append(str(exc))
            say(f'  ✗ {exc}', 'bad')
    if values['provider'] == 'local':
        try:
            allow_root = bool(values.get('allow_root_dest'))
            mount = (Path(values['dest_mount']) if values.get('dest_mount') else
                     infer_destination_mount(values['dest'], allow_root=allow_root))
            check_local_destination(values['dest'], mount, allow_root=allow_root)
            say('  ✓ Destination is on the system disk by choice (--allow-root-dest)'
                if mount == Path('/') else f'  ✓ Destination mount is writable: {mount}', 'good')
        except (OSError, RuntimeError, ValueError) as exc:
            failures.append(str(exc))
            say(f'  ✗ {exc}', 'bad')
        values['failures'] = failures
        return
    if values['provider'] == 'docker':
        try:
            details = docker_binding(values['dest'])
            docker_host_path(values['dest'], allow_missing=True)
            say(f"  ✓ Docker context {details['context']} · container {details['container_id'][:12]}", 'good')
            say('  ⚠ Creation permission is untested until the job runs.', 'warn')
            if not failures and yes_no('Run optional write/read/delete probe?', False):
                issue = probe_write(docker_host_path(values['dest'], allow_missing=True))
                if issue:
                    failures.append(issue)
                    say(f'  ✗ {issue}', 'bad')
                else:
                    say('  ✓ Write, readback, and delete succeeded.', 'good')
        except (OSError, RuntimeError, ValueError) as exc:
            failures.append(str(exc))
            say(f'  ✗ {exc}', 'bad')
        values['failures'] = failures
        return
    settings = remote_settings(values['remote'])
    if (values['provider'] not in ('remote', 'gdrive') and
            not provider_matches(values['provider'], settings)) or not settings:
        failures.append('The selected rclone remote is missing or uses a different provider.')
    for failure in failures:
        say(f'  ✗ {failure}', 'bad')
    if settings and values['provider'] in ('remote', 'gdrive'):
        say(f"  ✓ {values['remote']} is configured as {settings.get('type', 'remote').upper()}.", 'good')
    elif settings and provider_matches(values['provider'], settings):
        say(f"  ✓ {values['remote']} is configured for " +
            ('Cloudflare R2.' if values['provider'] == 'r2' else 'AWS S3.'), 'good')
    if values['provider'] == 's3' and values.get('profile'):
        if shutil.which('aws'):
            sts = run_command(['aws', 'sts', 'get-caller-identity',
                               '--profile', values['profile']], timeout=20)
            say('  ✓ AWS profile identity check succeeded.' if sts and sts.returncode == 0
                else '  ⚠ AWS profile identity check failed; bucket access is checked separately.',
                'good' if sts and sts.returncode == 0 else 'warn')
        else:
            say('  ⚠ AWS CLI is unavailable; named-profile identity check skipped.', 'warn')
    if not failures and values['provider'] in ('remote', 'gdrive'):
        # A new job may name a directory that has not been created yet. Find a
        # listable ancestor without writing to the selected destination.
        candidate = values['dest']
        listed_at = None
        while True:
            listed = run_command(['rclone', 'lsf', candidate, '--max-depth', '1'], timeout=30)
            if listed is not None and listed.returncode == 0:
                listed_at = candidate
                break
            ancestor = location_parent(candidate)
            if ancestor == candidate:
                break
            candidate = ancestor
        if listed_at is None:
            failures.append('Cannot list the destination or an ancestor; check remote path and read permission.')
            say(f'  ✗ {failures[-1]}', 'bad')
        else:
            say(f'  ✓ Remote listing works: {listed_at}', 'good')
            if listed_at != values['dest']:
                say('  ⚠ The destination does not exist yet; creation permission is untested.', 'warn')
            say('  Optional probe writes, reads back, and deletes 64 bytes here.')
            if yes_no('Run optional write probe?', False):
                issue = probe_write(values['dest'])
                if issue:
                    failures.append(issue)
                    say(f'  ✗ {issue}', 'bad')
                else:
                    say('  ✓ Write, readback, and delete succeeded.', 'good')
    if not failures and values['provider'] in ('r2', 's3'):
        bucket = f"{values['remote']}:{values['bucket']}"
        listed = run_command(['rclone', 'lsf', bucket, '--max-depth', '1'], timeout=30)
        if listed is None or listed.returncode:
            failures.append(bucket_failure_reason(listed, values['provider']))
            say(f'  ✗ {failures[-1]}', 'bad')
        else:
            say(f'  ✓ Bucket listing works: {bucket}', 'good')
            say('  ⚠ Upload and delete permission remain unverified.', 'warn')
            say('  Optional probe uploads, reads, and deletes 64 bytes under the selected prefix.')
            say('  Versioned buckets may retain versions/delete markers; requests can incur charges.')
            if yes_no('Run optional write probe?', False):
                issue = probe_write(values['dest'])
                if issue:
                    failures.append(issue)
                    say(f'  ✗ {issue}', 'bad')
                else:
                    say('  ✓ Upload, readback, and delete request succeeded.', 'good')
                    say('  ⚠ Versioned buckets may retain object versions or delete markers.', 'warn')
    values['failures'] = failures


def commands(values):
    selector = (['--state-dir', values['state_dir']] if values.get('state_dir') else
                ['--job', values['job']])
    options = [selector, ['--source', values['source']],
               ['--dest', values['dest']], ['--exclude-file', values['exclude']]]
    if values['require_mount']:
        options.append(['--require-mount'])
    if values.get('dest_mount'):
        options.append(['--dest-mount', values['dest_mount']])
    if values.get('allow_root_dest'):
        options.append(['--allow-root-dest'])
    if values.get('drive_docs'):
        options.append(['--drive-docs', values['drive_docs']])
    for key in ('one_file_system', 'min_size', 'max_size', 'min_age', 'max_age',
                'max_prune_files', 'max_prune_bytes', 'transfers', 'checkers', 'bwlimit',
                'quarantine_days', 'chunk_size', 'upload_concurrency', 'storage_class'):
        value = values.get('options', {}).get(key)
        if value is True:
            options.append(['--' + key.replace('_', '-')])
        elif value is not None and value is not False:
            options.append(['--' + key.replace('_', '-'), str(value)])
    options.extend(window_options(values))
    options.extend(ssh_control_options(values))
    verify_mode = values.get('verify_mode', 'auto')
    if verify_mode == 'none':
        options.append(['--no-verify'])
    elif verify_mode != 'auto':
        options.append(['--verify-mode', verify_mode])
    if values.get('delete_source'):
        options.append(['--delete-source-after-verify'])
    if values.get('provider') == 'ssh' and values.get('ssh_host_key'):
        options.append(['--accept-ssh-host-key', values['ssh_host_key']])

    def format_command(prefix):
        separator = f' {chr(92)}' + os.linesep + '  '
        return separator.join(
            [shlex.join([*prefix, *options[0]])] +
            [shlex.join(option) for option in options[1:]])

    return format_command(direct_prefix('run'))


def ssh_control_options(values):
    if values.get('provider') != 'ssh':
        return []
    chosen = values.get('options', {})
    return [['--rsync-inplace' if chosen.get('rsync_inplace', False)
             else '--no-rsync-inplace'],
            ['--ssh-compress', chosen.get('ssh_compress', 'off')]]


def window_options(values):
    """--window, --zone, --window-end and --daily-cap as option groups; off removes one."""
    chosen = values.get('options', {})
    window, cap = chosen.get('window'), chosen.get('daily_cap')
    groups = []
    if window:
        groups.append(['--window', window])
    if (window and window != 'off') or (cap and cap != 'off'):
        groups.append(['--zone', chosen['zone']])
    if window and window != 'off':
        groups.append(['--window-end', chosen.get('window_end') or 'soft'])
    if cap:
        groups.append(['--daily-cap', str(cap)])
    return groups


DIRECT_COMMANDS = {
    'run': ('backup', 'run'),
    'plan': ('backup', 'plan'),
    'compare': ('directories', 'compare'),
    'duplicates': ('directories', 'duplicates'),
    'merge': ('directories', 'consolidate'),
    'report': ('directories', 'report'),
}


def direct_prefix(command):
    cwd = Path.cwd().resolve()
    script = str(PROJECT / 'bin/erawan')
    installed = shutil.which('erawan')
    if installed and Path(installed).resolve() == (PROJECT / 'bin/erawan').resolve():
        script = 'erawan'
    elif cwd == PROJECT:
        script = './bin/erawan'
    return [script, *DIRECT_COMMANDS[command]]


def plan_command(values):
    options = direct_prefix('plan')
    if values.get('mode') == 'resume':
        options += (['--state-dir', values['state_dir']] if values.get('state_dir') else
                    ['--job', values['job']])
    else:
        # Name the new job, as the run command does: without it the preview
        # looks up jobs by source and destination and fails when several match.
        options += (['--state-dir', values['state_dir']] if values.get('state_dir') else
                    ['--job', values['job']])
        options += ['--source', values['source'], '--dest', values['dest'],
                    '--exclude-file', values['exclude']]
        if values.get('drive_docs'):
            options += ['--drive-docs', values['drive_docs']]
        for key in ('one_file_system', 'min_size', 'max_size', 'min_age', 'max_age'):
            value = values.get('options', {}).get(key)
            if value is True:
                options.append('--one-file-system')
            elif value is not None and value is not False:
                options += ['--' + key.replace('_', '-'), str(value)]
    if values.get('allow_root_dest'):
        options.append('--allow-root-dest')
    options += [part for group in window_options(values) for part in group]
    options += [part for group in ssh_control_options(values) for part in group]
    for key in ('chunk_size', 'upload_concurrency', 'storage_class'):
        if values.get('options', {}).get(key):
            options += ['--' + key.replace('_', '-'), str(values['options'][key])]
    verify_mode = values.get('verify_mode', 'auto')
    if verify_mode == 'none':
        options.append('--no-verify')
    elif verify_mode != 'auto':
        options += ['--verify-mode', verify_mode]
    if values.get('delete_source'):
        options.append('--delete-source-after-verify')
    elif values.get('mode') == 'resume':
        options.append('--no-delete-source-after-verify')
    return shlex.join(options)


def review(values):
    heading(6 if values.get('mode') == 'resume' else 8,
            'Review and print command',
            6 if values.get('mode') == 'resume' else 8)
    for label, value in (('Source', values['source']), ('Destination', values['dest']),
                         ('Job', values['job']), ('Exclusions', values['exclude']),
                         ('State', values['state']),
                         ('Require mount', 'yes' if values['require_mount'] else 'no')):
        say(f'  {label:15} {value}')
    if values.get('dest_mount'):
        say(f'  {"Dest mount":15} {values["dest_mount"]}')
    if values.get('allow_root_dest'):
        say(f'  {"Root dest":15} yes (--allow-root-dest)', 'warn')
    mode = values.get('verify_mode', 'auto')
    effective = effective_verification(values, mode)
    say(f'  {"Verification":15} {effective}' + (' (auto)' if mode == 'auto' else ''))
    if is_s3(values):
        memory_lines(values)
        chosen = values.get('options', {}).get('storage_class')
        if chosen and chosen != 'off':
            say(f'  {"Storage class":15} {chosen}')
    if values['provider'] == 'ssh':
        say(f'  {"Fidelity":15} rsync -aHAXsS with a peer restore probe')
        controls = values.get('options', {})
        say(f'  {"SSH writes":15} ' + ('in place; interrupted files remain unverified'
             if controls.get('rsync_inplace') else 'temporary file, then publish'))
        say(f'  {"Compression":15} {controls.get("ssh_compress", "off")} (rsync); '
            'SSH stream compression off')
    else:
        say(f'  {"Fidelity":15} restore probe before copy/prune (default on)')
        say('  A lost or unverified attribute pauses the backup; review its report before a per-run override.')
    say(f'  {"Source after":15} ' +
        ('delete only after full-content verification' if values.get('delete_source') else 'retain'))
    if values.get('mode') == 'resume':
        say('  Preview uses this job’s saved catalog and cursor.')
    ready = not values['failures']
    say(('  ✓ Ready to run after the local mount check.' if values['provider'] == 'local'
         else '  ✓ Ready to run after the Docker identity check.' if values['provider'] == 'docker'
         else '  ✓ Ready to run after the read-only endpoint check.') if ready else
        '  ✗ NOT READY: fix the checks above before starting a backup.',
        'good' if ready else 'bad')
    say('  :back edits the previous step; :retry repeats verification; :quit exits.')
    answer = ask('Print command? (Enter/:retry)', 'yes')
    if answer.lower() == ':retry':
        return 'retry'
    if answer.lower() not in ('y', 'yes'):
        say('  ✗ Enter yes, :back, :retry, or :quit.', 'bad')
        return 'review'
    run_command_text = commands(values)
    say(f'  Run from this directory: {Path.cwd().resolve()}')
    if values.get('options'):
        selected = ', '.join('--no-rsync-inplace' if key == 'rsync_inplace' and value is False
                             else '--' + key.replace('_', '-') +
                             ('' if value is True else f' {value}')
                             for key, value in values['options'].items())
        say(f'  Selected controls: {selected}')
    if not ready:
        say('  ✗ Draft command only; destination verification failed.', 'bad')
    print('# Read-only action preview')
    print(plan_command(values))
    if values['provider'] == 'ssh':
        print('# SSH rsync uses the verified host-key pin and final checksum comparison.')
    else:
        print('# Backup starts with a destination restore probe. If it reports a gap the run pauses;\n# review the report, then rerun with --accept-fidelity-loss to accept it for one run.')
    print('# Run command' if ready else '# DRAFT — verification failed')
    print(run_command_text if ready else '# ' + run_command_text.replace('\n', '\n# '))
    return 'done' if ready else 'blocked'


def consolidate_wizard(args):
    """Compare chosen directories and print a keeper-centered, read-only merge route."""
    from folder_overlap import FolderError, normalize_location, scan, validate_roots
    from folder_merge import build_plan, default_journal_path
    from folder_cli import show_compare, show_merge

    heading(1, 'Compare and consolidate directories', 3)
    say('  Choose at least two directories. Local paths and rclone prefixes are accepted.')
    roots = list(args.root or [])
    try:
        while len(roots) < 2 or (not args.root and yes_no('Add another directory?', False)):
            choice = interactive_menu('Add a comparison location',
                                      ['Enter an exact path or remote prefix',
                                       'Browse for a directory…'])
            picked = pick_directory(str(Path.home())) if choice == 1 else None
            root = picked or ask(f'Directory {len(roots) + 1}')
            roots.append(root)
            say(f'  + {root}')
        roots = validate_roots(roots)
        heading(2, 'Read-only comparison', 3)
        say('  Reading selected directories and checking complete SHA-256 digests…')
        inventories, report = scan(roots)
        show_compare(report, limit=10)
        if args.keep:
            keep = normalize_location(args.keep)
            if keep not in roots:
                raise FolderError('--keep must be one of the selected --root locations')
            selected = roots.index(keep)
        else:
            choice = interactive_menu('Choose the KEEP directory', roots)
            if choice is None:
                say('  Choose a KEEP letter from the list shown below.')
                for index, root in enumerate(roots):
                    say(f'  {chr(65 + index)}  {root}')
                while True:
                    answer = ask('KEEP letter', 'A').upper()
                    if len(answer) == 1 and 'A' <= answer < chr(65 + len(roots)):
                        selected = ord(answer) - 65
                        break
                    say('  Choose one of the displayed letters.', 'bad')
            else:
                selected = choice
        ordered = [inventories[selected]] + [inv for index, inv in enumerate(inventories)
                                               if index != selected]
        plan = build_plan(ordered)
        heading(3, 'Review KEEP and FROM', 3)
        show_merge(plan, limit=15)
        delete = (yes_no('Include an optional source-removal command after full verification?', False)
                  if sys.stdin.isatty() else False)
        roots_for_compare = report['roots']
        keep = plan['keep']
        sources = plan['from']
        compare_args = roots_for_compare
        merge_args = ['--keep', keep]
        for source in sources:
            merge_args += ['--from', source]
        print('# Read-only comparison and consolidation plan')
        print(shlex.join([*direct_prefix('compare'), *compare_args]))
        print(shlex.join([*direct_prefix('merge'), *merge_args]))
        print('# Separate copy and full-content verification command')
        print(shlex.join([*direct_prefix('merge'), *merge_args, '--apply']))
        if delete:
            print('# Optional source removal after all entries are verified')
            print(shlex.join([*direct_prefix('merge'), *merge_args, '--apply',
                              '--delete-sources-after-verify']))
        journal = default_journal_path([keep, *sources])
        print('# After apply, use its printed journal path to generate an outcome report')
        for output_format in ('html', 'json'):
            print(shlex.join([*direct_prefix('report'), '--journal', str(journal),
                              '--format', output_format]))
        print('# Add --run ID to select an older attempt; use the apply command\'s journal path if customized.')
        return 0
    except FolderError as exc:
        say(f'  ✗ {exc}', 'bad')
        return 1


def duplicates_wizard(args):
    """Ask for roots and a minimum size, then open the read-only duplicate review."""
    from duplicates import parse_size, validate
    from folder_overlap import FolderError

    heading(1, 'Find duplicate files', 2)
    say('  Choose one or more local directories. Nothing is deleted, moved, or linked.')
    roots = list(args.root or [])
    try:
        while not roots or (not args.root and yes_no('Add another directory?', False)):
            choice = interactive_menu('Add a directory to scan',
                                      ['Enter an exact path', 'Browse for a directory…'])
            picked = pick_directory(str(Path.home())) if choice == 1 else None
            root = picked or ask(f'Directory {len(roots) + 1}')
            roots.append(root)
            say(f'  + {root}')
        roots = validate(roots)
        heading(2, 'Minimum file size', 2)
        say('  Smaller files are counted but not compared. 64K, 1M and 1G use binary units.')
        while True:
            min_size = ask('Minimum size', args.min_size or '1M')
            try:
                parse_size(min_size)
                break
            except ValueError as exc:
                say(f'  ✗ {exc}', 'bad')
        command = [*direct_prefix('duplicates'), *roots, '--min-size', min_size]
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            print('# Read-only duplicate scan')
            print(shlex.join([*command, '--text']))
            return 0
        from folder_ui import launch_duplicates
        launch_duplicates(roots, min_size)
        print('# Repeat this review later with')
        print(shlex.join(command))
        return 0
    except FolderError as exc:
        say(f'  ✗ {exc}', 'bad')
        return 1


def main():
    parser = argparse.ArgumentParser(prog='erawan wizard', description=__doc__)
    parser.add_argument('--color', choices=('auto', 'always', 'never'), default='auto',
                        help='terminal color (default: auto, respecting NO_COLOR)')
    parser.add_argument('--destination', choices=('r2', 's3', 'local', 'remote', 'docker', 'ssh', 'gdrive'),
                        help='choose a destination without the first menu')
    parser.add_argument('--workflow', choices=('backup', 'consolidate', 'duplicates'),
                        help='choose backup setup, directory comparison and consolidation, '
                             'or a duplicate-file review')
    parser.add_argument('--root', action='append',
                        help='directory to compare or scan in the consolidation or duplicates '
                             'workflow; repeat')
    parser.add_argument('--min-size',
                        help='smallest file the duplicates workflow compares (default 1M)')
    parser.add_argument('--keep',
                        help='one selected --root to keep in the consolidation workflow')
    resume = parser.add_mutually_exclusive_group()
    resume.add_argument('--resume-job', help='resume a named job')
    resume.add_argument('--resume-state-dir', type=Path,
                        help='resume a job from an explicit state directory')
    args = parser.parse_args()
    global COLOR_MODE
    COLOR_MODE = args.color
    if args.keep and args.workflow != 'consolidate':
        parser.error('--keep requires --workflow consolidate')
    if args.root and args.workflow not in ('consolidate', 'duplicates'):
        parser.error('--root requires --workflow consolidate or duplicates')
    if args.min_size and args.workflow != 'duplicates':
        parser.error('--min-size requires --workflow duplicates')
    if args.workflow in ('consolidate', 'duplicates') and (
            args.destination or args.resume_job or args.resume_state_dir):
        parser.error('backup destination and resume options cannot be used with '
                     'consolidation or duplicate review')
    if args.workflow is None and sys.stdin.isatty() and not (
            args.destination or args.resume_job or args.resume_state_dir):
        choice = interactive_menu('Choose a task',
                                  ['Back up one source', 'Compare and consolidate directories',
                                   'Find duplicate files'])
        args.workflow = {1: 'consolidate', 2: 'duplicates'}.get(choice, 'backup')
    if args.workflow == 'duplicates':
        try:
            return duplicates_wizard(args)
        except (Quit, KeyboardInterrupt):
            say('\n  Wizard closed; nothing scanned.')
            return 0
    if args.workflow == 'consolidate':
        try:
            return consolidate_wizard(args)
        except (Quit, KeyboardInterrupt):
            say('\n  Wizard closed; no merge started.')
            return 0
    if not sys.stdin.isatty():
        say('  ⚠ Reading wizard answers from standard input.', 'warn')
    values = {'provider': args.destination, 'provider_fixed': bool(args.destination)} \
        if args.destination else {}
    if args.resume_job or args.resume_state_dir:
        values['mode'] = 'resume'
        try:
            values['resume_state'] = (str(resolve_state_dir(None, args.resume_job))
                                      if args.resume_job else str(args.resume_state_dir))
        except ValueError as exc:
            parser.error(str(exc))
    try:
        choose_mode(values)
    except (Quit, KeyboardInterrupt):
        say('\n  Wizard closed; no backup started.')
        return 0
    stages = ([choose_resume, choose_resume_settings, choose_schedule, choose_verification,
               verify, review]
              if values['mode'] == 'resume' else
              [choose_provider, choose_destination, choose_source, choose_job,
               choose_schedule, choose_verification, verify, review])
    stage = 0
    try:
        while stage < len(stages):
            try:
                result = stages[stage](values)
            except Back:
                stage = max(0, stage - 1)
                continue
            except RetryStep:
                continue
            if result == 'retry':
                stage = stages.index(verify)
            elif result == 'review':
                continue
            elif result == 'done':
                return 0
            elif result == 'blocked':
                return 1
            else:
                stage += 1
    except (Quit, KeyboardInterrupt):
        say('\n  Wizard closed; no backup started.')
        return 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
