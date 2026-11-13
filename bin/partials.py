#!/usr/bin/env python3
"""List, and with --cleanup --apply remove, what interrupted uploads left behind.

Object stores (rclone type s3, R2 included): unfinished multipart uploads under
the job's destination prefix, from ``rclone backend list-multipart-uploads``.
rclone reports no part count or size for them, so none is shown or priced.
Local and SFTP destinations: rclone's ``<name>.<8 hex>.partial`` temp files.
Read-only unless --cleanup is given, and --cleanup only previews until --apply.
"""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

import backup
import quarantine
from docker_endpoint import is_docker
from locations import is_remote, remote_metadata, split_remote
from quarantine_cli import Refused, job_lock, selector
import windows


# Measured 2026-10-18 on the local backend: SIGKILL leaves
# big.bin.301c8041.partial beside the final name; SIGTERM leaves none.
PARTIAL = re.compile(r'(?P<final>.+)\.(?P<tag>[0-9a-f]{8})\.partial')
MIN_AGE = 3600
DEFAULT_AGE = '24h'
LIST_ERRORS = re.compile(r'\b(AccessDenied|Forbidden|InvalidAccessKeyId|'
                         r'SignatureDoesNotMatch|NoSuchBucket|NotImplemented)\b')
EXAMPLES = 3


def parse_older_than(text):
    seconds = backup.parse_age(text)
    if seconds < MIN_AGE:
        raise Refused(f'✗ --older-than {text} is under 1 hour; use 1h or more so a running '
                      'upload is never touched.')
    return seconds


def age_text(seconds):
    seconds = max(0, seconds)
    if seconds >= 86400:
        return f'{int(seconds // 86400)} d'
    if seconds >= 3600:
        return f'{int(seconds // 3600)} h'
    return f'{int(seconds // 60)} min'


def threshold_text(seconds):
    """``24 h`` or ``7 d`` for a threshold; the command line keeps the user's own text."""
    if seconds % 86400 == 0 and seconds >= 2 * 86400:
        return f'{int(seconds // 86400)} d'
    if seconds % 3600 == 0:
        return f'{int(seconds // 3600)} h'
    return f'{seconds / 3600:.1f} h'


def columns(rows):
    """Left-align every column but the last two spaces apart."""
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]) - 1)]
    return ['  ' + '   '.join(cell.ljust(width) for cell, width in zip(row, widths)) +
            '   ' + row[-1] for row in rows]


def size_text(size):
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if size < 1024 or unit == 'TiB':
            return f'{size:,.0f} {unit}' if unit == 'B' else f'{size:,.1f} {unit}'
        size /= 1024


def plural(count, word):
    return f'{count:,} {word}' + ('' if count == 1 else 's')


def journal(state, destination, kind, count, size, older_than):
    with (state / 'events.jsonl').open('a', encoding='utf-8') as output:
        output.write(json.dumps({
            'time': quarantine.stamp(), 'action': 'partials_cleanup', 'phase': 'partials',
            'destination_path': destination, 'kind': kind, 'count': count, 'bytes': size,
            'older_than_seconds': older_than, 'outcome': 'confirmed'},
            ensure_ascii=False) + '\n')


def command_hint(state, older_than_text, apply=False):
    return (f'erawan backup partials {selector(state)} --cleanup --older-than '
            f'{older_than_text}' + (' --apply' if apply else ''))


# Local and SFTP -----------------------------------------------------------

def local_partials(root):
    """(relative path, bytes, mtime) of rclone temp files under a local directory."""
    found = []
    for directory, _, files in os.walk(root):
        for name in files:
            if PARTIAL.fullmatch(name):
                path = Path(directory) / name
                try:
                    details = path.lstat()
                except OSError:
                    continue
                found.append((path.relative_to(root).as_posix(), details.st_size,
                              details.st_mtime))
    return sorted(found)


def remote_partials(destination):
    """The same from an rclone remote such as SFTP, through one lsjson listing."""
    result = subprocess.run(['rclone', 'lsjson', '--recursive', '--files-only',
                             '--include', '*.partial', destination],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        reason = LIST_ERRORS.search(result.stderr or '')
        raise Refused(f'✗ Cannot list {destination} (rclone exit {result.returncode}'
                      + (f', {reason.group(1)}' if reason else '') + '); nothing changed.')
    found = []
    for entry in json.loads(result.stdout or '[]'):
        if PARTIAL.fullmatch(entry.get('Name', '')):
            moment = datetime.fromisoformat(entry['ModTime'].replace('Z', '+00:00'))
            found.append((entry['Path'], int(entry.get('Size') or 0), moment.timestamp()))
    return sorted(found)


def files_report(state, destination, label, found, older_than, older_text, cleanup, apply,
                 clock, remove):
    now = clock()
    old = [item for item in found if now - item[2] > older_than]
    newer = len(found) - len(old)
    size = sum(item[1] for item in old)
    shown = threshold_text(older_than)
    lines = [f'Destination   {destination}          {label}',
             f'LEFTOVER TEMP FILES (*.partial, older than {shown})']
    if old:
        lines += columns([(path, windows.utc_iso(mtime), age_text(now - mtime),
                           size_text(bytes_)) for path, bytes_, mtime in old])
    else:
        lines.append('  none')
    lines.append(f'  {plural(len(old), "file")} · {size_text(size)} · rclone never leaves '
                 'one under the final name.')
    if newer:
        lines.append(f'  {plural(newer, "newer file")} not listed; a running copy may '
                     'still own it.')
    if not cleanup:
        if old:
            lines.append(f'  Preview removing them: {command_hint(state, older_text)}')
        return lines
    if not old:
        return lines + ['Nothing to remove; nothing changed.']
    if not apply:
        return lines + [f'Would remove {plural(len(old), "file")} ({size_text(size)}). '
                        f'Add --apply to remove them: {command_hint(state, older_text, True)}'
                        '; nothing changed.']
    with job_lock(state, 'Cleanup waits'):
        removed, removed_bytes = remove(old)
        journal(state, destination, 'files', removed, removed_bytes, older_than)
    return lines + [f'Removed {plural(removed, "file")} ({size_text(removed_bytes)}). '
                    'Those files restart from the beginning on the next pass.']


def remove_local(root):
    def remove(items):
        count = size = 0
        for path, bytes_, _ in items:
            target = Path(root) / path
            if not PARTIAL.fullmatch(target.name):
                continue
            try:
                target.unlink()
            except FileNotFoundError:
                continue
            count += 1
            size += bytes_
        return count, size
    return remove


def remove_remote(destination):
    def remove(items):
        with tempfile.TemporaryDirectory() as directory:
            listing = Path(directory) / 'partials.nul'
            listing.write_bytes(b''.join(os.fsencode(path) + b'\0' for path, _, _ in items))
            result = subprocess.run(['rclone', 'delete', '--files-from0', str(listing),
                                     destination], capture_output=True, text=True,
                                    check=False)
        if result.returncode:
            raise Refused(f'✗ rclone delete exited {result.returncode}; some temp files may '
                          'remain. Run partials again to see them.')
        return len(items), sum(item[1] for item in items)
    return remove


# Object stores ------------------------------------------------------------

def store_label(name):
    provider = (remote_metadata(name).get('provider') or '').lower()
    if provider == 'cloudflare':
        return 'Cloudflare R2 · default abort after 7 days; bucket lifecycle can override'
    if provider == 'aws':
        return 'AWS S3 · unfinished uploads persist unless completed, aborted or expired by a rule'
    return 'S3-compatible store · whether it aborts unfinished uploads on its own is unknown'


def list_uploads(name, bucket):
    """Every unfinished upload in the bucket, or the reason it cannot be listed."""
    result = subprocess.run(['rclone', 'backend', 'list-multipart-uploads',
                             *quarantine.s3_flags('s3'), f'{name}:{bucket}'],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        reason = LIST_ERRORS.search(result.stderr or '')
        return None, reason.group(1) if reason else f'rclone exit {result.returncode}'
    try:
        listing = json.loads(result.stdout or '{}')
    except ValueError:
        return None, 'unreadable listing'
    uploads = []
    for upload in listing.get(bucket) or []:
        moment = datetime.fromisoformat(str(upload['Initiated']).replace('Z', '+00:00'))
        uploads.append((upload['Key'], moment.timestamp()))
    return sorted(uploads), None


def store_report(state, destination, older_than, older_text, cleanup, apply, clock):
    name, tail = split_remote(destination)
    bucket, _, prefix = tail.strip('/').partition('/')
    lines = [f'Destination   {destination}          {store_label(name)}']
    uploads, problem = list_uploads(name, bucket)
    if uploads is None:
        return lines + ['INCOMPLETE MULTIPART UPLOADS',
                        '  unknown',
                        f'  the credentials cannot list multipart uploads ({problem}). '
                        'Nothing was removed.',
                        '  This is not a statement that none exist.']

    def inside(key):
        return not prefix or key == prefix or key.startswith(prefix + '/')

    now = clock()
    mine = [(key, started) for key, started in uploads if inside(key)]
    lines.append(f'INCOMPLETE MULTIPART UPLOADS ({len(mine)})')
    shown = threshold_text(older_than)
    if mine:
        lines += columns([('KEY', 'STARTED (UTC)', 'AGE')] + [
            (key[len(prefix) + 1:] if prefix and key != prefix else key,
             windows.utc_iso(started), age_text(now - started)) for key, started in mine])
        lines.append('  parts and held bytes: not reported by rclone, so not priced. '
                     'Held parts are billed as stored.')
    else:
        lines.append('  none under this destination')
    due = [key for key, started in mine if now - started > older_than]
    if not cleanup:
        if due:
            lines += [f'  Remove uploads older than {shown}:',
                      f'    {command_hint(state, older_text)}',
                      f'  → aborts {plural(len(due), "upload")}. Those files restart from '
                      'the beginning on the next pass.']
        return lines
    outside = [key for key, started in uploads
               if not inside(key) and now - started > older_than]
    if outside:
        raise Refused('\n'.join(lines + [
            f'✗ cleanup not run: {plural(len(outside), "upload")} older than {shown} '
            f'lie outside {destination} (for example {", ".join(outside[:EXAMPLES])}) '
            "and rclone's cleanup may abort them too. Nothing was removed."]))
    lines.append(f'  checked first: no upload older than {shown} lies outside '
                 f'{destination}')
    if not due:
        return lines + ['Nothing to remove; nothing changed.']
    if not apply:
        return lines + [f'Would abort {plural(len(due), "upload")}. Add --apply to abort '
                        f'them: {command_hint(state, older_text, True)}; nothing changed.']
    with job_lock(state, 'Cleanup waits'):
        result = subprocess.run(['rclone', 'backend', 'cleanup', *quarantine.s3_flags('s3'),
                                 '-o', f'max-age={int(older_than)}s', destination],
                                capture_output=True, text=True, check=False)
        if result.returncode:
            raise Refused('\n'.join(lines + [
                f'✗ rclone backend cleanup exited {result.returncode}; run partials again '
                'to see what remains.']))
        after, _ = list_uploads(name, bucket)
        if after is None:
            raise Refused('\n'.join(lines + [
                '✗ Cleanup was requested, but the follow-up listing failed; '
                'removal is unverified. Run partials again.']))
        remaining = len([key for key, started in after if key in due])
        # A new upload of the same key may appear concurrently. Without upload
        # IDs in this report, remain conservative and never journal a negative.
        removed = max(0, len(due) - remaining)
        if removed:
            journal(state, destination, 'uploads', removed, None, older_than)
        if remaining:
            raise Refused('\n'.join(lines + [
                f'✗ Cleanup incomplete: {plural(remaining, "upload")} still listed; '
                f'{removed} confirmed absent. Run partials again.']))
    return lines + [f'Aborted {plural(len(due), "upload")} older than {shown}; '
                    'follow-up listing confirms none remain. '
                    'Those files restart from the beginning on the next pass.']


# Command ------------------------------------------------------------------

def partials_command(state, older_text=DEFAULT_AGE, cleanup=False, apply=False,
                     clock=time.time):
    if apply and not cleanup:
        raise Refused('✗ --apply needs --cleanup; nothing changed.')
    older_than = parse_older_than(older_text)
    binding = json.loads((state / 'job.json').read_text())
    destination = binding['destination']
    kind = quarantine.destination_kind(destination)
    if kind == 'drive':
        return ['Google Drive keeps no visible partial files; there is nothing to clean up.']
    if kind == 's3':
        return store_report(state, destination, older_than, older_text, cleanup, apply, clock)
    if not is_remote(destination) or is_docker(destination):
        root = backup.transfer_path(destination)
        label = 'local folder' if not is_docker(destination) else 'Docker folder'
        found = local_partials(root) if Path(root).is_dir() else []
        return files_report(state, destination, label, found, older_than, older_text,
                            cleanup, apply, clock, remove_local(root))
    found = remote_partials(destination)
    return files_report(state, destination, f'rclone {kind or "unknown"} remote', found,
                        older_than, older_text, cleanup, apply, clock,
                        remove_remote(destination))


def main(argv=None, clock=time.time):
    parser = argparse.ArgumentParser(prog='erawan backup partials', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--job', help='saved job name')
    parser.add_argument('--state-dir', type=Path, help='saved job state directory')
    parser.add_argument('--cleanup', action='store_true',
                        help='preview removing what is older than --older-than')
    parser.add_argument('--apply', action='store_true',
                        help='with --cleanup, remove them; without it nothing changes')
    parser.add_argument('--older-than', default=DEFAULT_AGE, metavar='DURATION',
                        help='only uploads and temp files older than this, 1h or more '
                             f'(default {DEFAULT_AGE})')
    args = parser.parse_args(argv)
    try:
        state = backup.resolve_state_dir(args.state_dir, args.job, auto_select=True)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        print('\n'.join(partials_command(state, args.older_than, args.cleanup, args.apply,
                                         clock)))
    except Refused as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f'✗ {exc}', file=sys.stderr)
        return 1
    print('Read-only unless --cleanup --apply is given.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
