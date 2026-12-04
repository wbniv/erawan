#!/usr/bin/env python3
"""Back up a directory to a dedicated rclone destination.

Edit the exclusion file while this runs. Short copy batches apply new rules
without scanning the source again. Already copied exclusions are pruned later.
"""

import argparse
import base64
import binascii
from datetime import datetime
from bisect import bisect_left
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import sqlite3
import stat
import subprocess
import sys
import time
from urllib.parse import unquote

import adb_endpoint
import attribute_state
import endpoint_defaults
import drive_dest
from locations import backend_type, destination_error, is_remote, remote_metadata, split_remote
from docker_endpoint import DockerEndpointChanged
from docker_endpoint import binding as docker_binding, host_path as docker_host_path
from docker_endpoint import identity as docker_identity, is_docker, split as split_docker
from remote_source import DockerSource, GoogleDriveSource, PhoneSource, RemoteSource
from remote_source import saved_allow_managed, source_from_location
from catalog_revision import (active_revision, atomic_json, catalog_names,
                              clean_committed_proposal, recover_adoption,
                              snapshot_metadata)
from fidelity import report as fidelity_report
from quarantine import (Quarantine, classify, destination_kind, overlaps, parse_days,
                        quarantine_root)
import multipart
import storage_class
import windows
import rsync_transport
import adb_transport


POLL_SECONDS = 3
QUIET_POLLS = 40
BATCH_SIZE = 1000


WINDOW_KEYS = ('window', 'window_end', 'zone')


def clock():
    """Wall-clock epoch seconds; tests replace it to move through a run window."""
    return time.time()


def memory_available():
    """MemAvailable in bytes or None; tests replace it to fake a host."""
    return multipart.mem_available()


# Phases whose confirmed copy events count against the daily cap.
TRANSFER_PHASES = ('copy_batches', 'final_copy')
STAMP = re.compile(r'(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d) ([+-]\d\d)(?::?(\d\d))?$')


def rclone_engine(dest):
    """False for a destination reached without rclone (ssh://, rsync://)."""
    return not str(dest).startswith(('ssh://', 'rsync://'))


def event_epoch(text):
    """Epoch of an events.jsonl time: rclone's ISO 8601, or the runner's stamp()."""
    if not isinstance(text, str):
        return None
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()
    except ValueError:
        pass
    match = STAMP.match(text)
    if match:
        offset = f'{match.group(3)}:{match.group(4) or "00"}'
        return datetime.fromisoformat(f'{match.group(1)}T{match.group(2)}{offset}').timestamp()
    try:  # a zone name such as UTC: read as this host's local time
        return time.mktime(time.strptime(text[:19], '%Y-%m-%d %H:%M:%S'))
    except ValueError:
        return None


class CapLedger:
    """Confirmed copy bytes of the transfer phases on one local day, from events.jsonl.

    Only completed files are journaled, so bytes of a file cut off are not
    counted. Quarantine's server-side copies are ``quarantine`` events and
    verification is ``verify``; neither counts. The file is read once per day,
    then only its new lines.
    """

    def __init__(self, state, zone):
        self.path, self.zone = state / 'events.jsonl', zone
        self.day, self.offset, self.total = None, 0, 0

    def used(self, now):
        day = windows.local_day(now, self.zone)
        if day != self.day:
            self.day, self.offset, self.total = day, 0, 0
        if not self.path.exists():
            return self.total
        with self.path.open('rb') as stream:
            stream.seek(self.offset)
            data = stream.read()
        complete = data[:data.rfind(b'\n') + 1]
        self.offset += len(complete)
        for line in complete.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if (not isinstance(event, dict) or event.get('action') != 'copy' or
                    event.get('outcome') != 'confirmed' or
                    event.get('phase') not in TRANSFER_PHASES or
                    not isinstance(event.get('bytes'), int)):
                continue
            moment = event_epoch(event.get('time'))
            if moment is not None and day[0] <= moment < day[1]:
                self.total += event['bytes']
        return self.total


class PruneLimitExceeded(RuntimeError):
    """A configured job-wide destination deletion budget was exhausted."""


class VerificationIncomplete(RuntimeError):
    """Rclone returned success without checking every selected catalog path."""


class EndpointChanged(ValueError):
    """A bound remote resolved to a different endpoint."""


class MountChanged(RuntimeError):
    """A guarded filesystem mount disappeared or changed identity."""


def parse_size(value):
    match = re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)([KMGTPE]?i?B?)?', value, re.I)
    if not match:
        raise ValueError(f'Invalid size {value!r}; use bytes or a suffix such as 10GiB')
    suffix = (match.group(2) or '').upper().replace('IB', 'I').replace('B', '')
    power = 'KMGTPE'.find(suffix[:1]) + 1 if suffix else 0
    base = 1024 if 'I' in suffix else 1000
    result = float(match.group(1)) * base ** power
    if result != int(result):
        raise ValueError(f'Size must resolve to whole bytes: {value!r}')
    return int(result)


def parse_age(value):
    match = re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)(s|m|h|d|w)', value, re.I)
    if not match:
        raise ValueError(f'Invalid age {value!r}; use a duration such as 30d or 12h')
    return float(match.group(1)) * {'s': 1, 'm': 60, 'h': 3600,
                                    'd': 86400, 'w': 604800}[match.group(2).lower()]


def selection_reason(relative, rules, source, filters=None):
    """Return the first exclusion reason, or None when this path is eligible."""
    if is_excluded(relative, rules, source):
        return 'exclusion file'
    if not filters or not any(filters.get(key) is not None for key in
                              ('min_size', 'max_size', 'min_age', 'max_age')):
        return None
    path = source / relative
    details = path.lstat()
    if isinstance(source, RemoteSource) and details.st_mtime == 0 and any(
            filters.get(key) is not None for key in ('min_age', 'max_age')):
        raise ValueError(f'Remote source has no usable modification time: {relative}')
    size = len(os.fsencode(os.readlink(path))) if stat.S_ISLNK(details.st_mode) else details.st_size
    age = filters['reference_time'] - details.st_mtime
    for key, predicate, label in (
            ('min_size', lambda value: size < value, 'below minimum size'),
            ('max_size', lambda value: size > value, 'above maximum size'),
            ('min_age', lambda value: age < value, 'newer than minimum age'),
            ('max_age', lambda value: age > value, 'older than maximum age')):
        value = filters.get(key)
        if value is not None and predicate(value):
            return label
    return None


def phone_job_state(location, dest, state_dir, job):
    """The state directory of the job this run will use, found before the phone is
    opened (the saved --allow-managed list decides whether the phone may be); None
    when it is a new job or several jobs match."""
    if state_dir is not None or job is not None:
        return resolve_state_dir(state_dir, job)
    target = str(Path(dest).resolve()) if Path(dest).is_absolute() else dest
    matches = matching_job_names(adb_endpoint.normalize(location), target)
    return named_state_root() / matches[0] if len(matches) == 1 else None


def drop_saved_allowance(state):
    """``--allow-managed off``: remove the saved serials now, so a refused run still clears them."""
    path = state / 'options.json'
    if path.exists():
        saved = json.loads(path.read_text())
        if saved.pop('allow_managed', None) is not None:
            atomic_json(path, saved)


def job_options(state, requested, dest, remove=()):
    """Persist selection and resource settings while allowing prune caps to rise."""
    path = state / 'options.json'
    previous = json.loads(path.read_text()) if path.exists() else {}
    options = {key: value for key, value in previous.items() if key not in remove}
    for key, value in requested.items():
        if value is not None:
            if key in ('min_size', 'max_size', 'min_age', 'max_age', 'reference_time') and key in previous and previous[key] != value:
                raise ValueError(f'{key.replace("_", "-")} is fixed for this catalog; use a new job')
            options[key] = value
    options.setdefault('reference_time', time.time())
    default_transfers, default_checkers = transfer_parallelism(dest)
    options.setdefault('transfers', default_transfers)
    options.setdefault('checkers', default_checkers)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(options, indent=2) + '\n')
    temporary.replace(path)
    return options


def remote_prune_inventory(common, destination, manifest):
    special = special_paths_manifest(manifest)
    inventories = {}
    for selected, direct in ((manifest, False), (special, True)):
        if selected is None:
            continue
        command = common + ['lsjson', '--recursive']
        if direct:
            command.append('--no-traverse')
        command += ['--files-from0', str(selected), destination]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            raise RuntimeError(f'Cannot inspect destination before pruning: {result.stderr.strip()}')
        for entry in json.loads(result.stdout):
            if not entry.get('IsDir'):
                inventories[entry['Path']] = int(entry['Size'])
    return list(inventories.items())


def reserve_prune_budget(state, version_id, inventory, max_files, max_bytes):
    """Reserve remote objects durably before deletion; retries reuse reservations."""
    database = state / 'prune-budget.sqlite3'
    connection = sqlite3.connect(database)
    try:
        connection.execute('CREATE TABLE IF NOT EXISTS reservations '
                           '(version TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL, '
                           'PRIMARY KEY (version, path))')
        connection.execute('BEGIN IMMEDIATE')
        for path, size in inventory:
            connection.execute('INSERT OR IGNORE INTO reservations VALUES (?, ?, ?)',
                               (version_id, path, size))
        count, size = connection.execute(
            'SELECT COUNT(*), COALESCE(SUM(size), 0) FROM reservations').fetchone()
        if ((max_files is not None and count > max_files) or
                (max_bytes is not None and size > max_bytes)):
            connection.rollback()
            raise PruneLimitExceeded(
                f'Destination prune paused: {count:,} files / {size:,} bytes would exceed '
                f'job limit {max_files if max_files is not None else "∞"} files / '
                f'{max_bytes if max_bytes is not None else "∞"} bytes. '
                'Review with plan, then raise --max-prune-files or --max-prune-bytes.')
        current_count, current_size = connection.execute(
            'SELECT COUNT(*), COALESCE(SUM(size), 0) FROM reservations WHERE version=?',
            (version_id,)).fetchone()
        connection.commit()
        return count, size, current_count, current_size
    finally:
        connection.close()


def prune_options(state, common, destination, manifest, version_id, options,
                  inventory=None):
    max_files = options.get('max_prune_files')
    max_bytes = options.get('max_prune_bytes')
    if max_files is None and max_bytes is None:
        return []
    if inventory is None:
        inventory = remote_prune_inventory(common, destination, manifest)
    proposed_bytes = sum(size for _, size in inventory)
    log(state, f'Destination prune preview: {len(inventory):,} existing objects / '
        f'{proposed_bytes:,} bytes in this pass')
    count, size, same_count, same_size = reserve_prune_budget(
        state, version_id, inventory, max_files, max_bytes)
    status(state, prune_reserved_files=count, prune_reserved_bytes=size,
           prune_proposed_files=len(inventory), prune_proposed_bytes=proposed_bytes)
    flags = []
    if max_files is not None:
        flags += ['--max-delete', str(max_files - (count - same_count))]
    if max_bytes is not None:
        flags += ['--max-delete-size', str(max_bytes - (size - same_size))]
    return flags


def run_prune(state, phase, common, destination, manifest, version_id, options,
              excludes, raw, destination_guard, quarantine):
    """Delete excluded copies, or with quarantine move them to Q/RUN/excluded.

    Both reserve the same durable budget first and pause before any removal.
    The move never receives the rclone deletion caps.
    """
    if drive_dest.is_drive(destination):
        drive_dest.guard_duplicates(destination)
    if quarantine is None:
        prune_flags = prune_options(state, common, destination, manifest, version_id, options)
        if drive_dest.is_drive(destination):
            prune_flags += drive_dest.delete_flags(options.get('drive_delete', 'trash'))
        return run_selected_phase(state, phase, common, 'delete', prune_flags, manifest,
                                  [destination], excludes, raw, destination_guard)
    inventory = remote_prune_inventory(common, destination, manifest)
    prune_options(state, common, destination, manifest, version_id, options, inventory)
    return run_selected_phase(state, phase, common, 'move', [], manifest, [destination],
                              excludes, raw, destination_guard, quarantine,
                              prune_version=version_id, prune_sizes=dict(inventory))


def named_state_root():
    return Path(os.environ.get('XDG_STATE_HOME', Path.home() / '.local/state')) / 'erawan'


def matching_job_names(source_text, dest):
    """Names of the named jobs bound to exactly this source and destination."""
    root = named_state_root()
    matches = []
    if root.is_dir():
        for state in root.iterdir():
            binding = state / 'job.json'
            if not state.is_dir() or not binding.is_file():
                continue
            try:
                saved = json.loads(binding.read_text())
            except (OSError, ValueError):
                continue
            if saved.get('source') == source_text and saved.get('destination') == dest:
                matches.append(state.name)
    return matches


def automatic_job_name(source, dest):
    """Reuse a matching job, or derive a stable, readable name from both paths."""
    matches = matching_job_names(str(source), dest)
    if len(matches) > 1:
        raise ValueError('Several jobs use this source and destination; pass --job NAME')
    if matches:
        return matches[0]

    def label(value):
        return re.sub(r'[^a-z0-9]+', '-', value.lower()).strip('-')[:20] or 'root'

    source_label = label(source.name)
    destination_label = label(dest.rstrip('/').rsplit('/', 1)[-1])
    identity = hashlib.sha256(f'{source}\0{dest}'.encode()).hexdigest()[:10]
    return f'{source_label}-to-{destination_label}-{identity}'


def verification_command(common, source, dest, include_file, *, mode):
    """Build the final one-way check for a selected verification level."""
    flags = {'size': ['--size-only'], 'hash': [], 'content': ['--download']}[mode]
    return common + ['check', '--one-way', '--no-traverse'] + flags + [
        '--files-from0', str(include_file), transfer_path(source), transfer_path(dest)]


def source_flags(source):
    """Backend flags every rclone command of the job needs for this source."""
    return source.source_flags() if isinstance(source, RemoteSource) else []


EXPORT_NOTE = 'not verified against Drive (each export differs byte for byte)'  # plan M-6


def confirm_exports(state, destination, names):
    """Names among ``names`` that are missing or empty at the destination.

    Google document exports have no checksum to compare, so the most Erawan can
    state is that each one exists and has bytes.
    """
    write_list(state / 'exports.nul', names)
    # --recursive: without it lsjson lists only the top level and every export in
    # a subfolder reads as missing (measured against a real Drive, 2026-11-12).
    result = subprocess.run(['rclone', 'lsjson', '--recursive', '--files-only', '--no-modtime',
                             '--no-mimetype', '--files-from0', str(state / 'exports.nul'),
                             destination], stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=600, check=False)
    if result.returncode:
        raise RuntimeError('Cannot list the exported documents at the destination: ' +
                           result.stderr.decode('utf-8', 'replace').strip()[:300])
    try:
        sizes = {item['Path']: item.get('Size', 0) for item in json.loads(result.stdout)}
    except (UnicodeError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError('Cannot read the destination listing of exported documents') from exc
    return [name for name in names if not sizes.get(name, 0) > 0]


def transfer_path(value):
    if isinstance(value, DockerSource):
        return value.rclone_path
    if is_docker(value):
        return docker_host_path(value, allow_missing=True)
    return str(value)


def matching_check_count(log_path, offset):
    """Read rclone's final matching count for the just-completed check."""
    with log_path.open('rb') as stream:
        stream.seek(offset)
        output = stream.read().decode('utf-8', errors='replace')
    matches = []
    for line in output.splitlines():
        try:
            message = json.loads(line).get('msg', '')
        except (ValueError, AttributeError):
            message = line
        match = re.search(r'([\d,]+) matching files\s*$', message)
        if match:
            matches.append(int(match.group(1).replace(',', '')))
    return matches[-1] if matches else None


def require_matching_count(log_path, offset, expected):
    matched = matching_check_count(log_path, offset)
    if expected == 0 and matched is None:
        return 0  # Rclone omits its matching-file notice for an empty selection.
    if matched != expected:
        raise VerificationIncomplete(
            f'Verification covered {matched if matched is not None else "unknown"} '
            f'of {expected} selected paths; refusing to mark the job complete')
    return matched


def transfer_parallelism(dest, transfers=None, checkers=None):
    """Use gentler defaults for mounted local storage than object storage."""
    defaults = (4, 8) if Path(dest).is_absolute() or drive_dest.is_drive(dest) else (16, 32)
    return (transfers if transfers is not None else defaults[0],
            checkers if checkers is not None else defaults[1])


def source_identity(path):
    details = path.lstat()
    return [details.st_dev, details.st_ino, details.st_mode,
            details.st_size, details.st_mtime_ns]


def snapshot_source_files(source, names):
    return [{'path': original_path(name, source),
             'identity': source_identity(source / original_path(name, source))}
            for name in names]


def write_deletion_journal(state, source, dest, exclusion_version, files):
    journal = state / 'source-deletion.json'
    temporary = journal.with_suffix('.json.tmp')
    temporary.write_text(json.dumps({'source': str(source), 'destination': dest,
                                     'exclusion_version': exclusion_version,
                                     'files': files}, indent=2) + '\n')
    with temporary.open('rb') as stream:
        os.fsync(stream.fileno())
    temporary.replace(journal)
    return journal


def resume_source_deletion(state, source, dest, excludes, destination_guard=None):
    """Finish a verified deletion journal, including after an interrupted run."""
    journal = json.loads((state / 'source-deletion.json').read_text())
    if (journal['source'] != str(source) or journal['destination'] != dest or
        journal['exclusion_version'] != version(excludes.read_bytes())):
        raise ValueError('Verified deletion journal no longer matches this job')
    if destination_guard:
        destination_guard()
    removed = 0
    for entry in journal['files']:
        relative = entry['path']
        if (not relative or Path(relative).is_absolute() or
            any(part in ('.', '..') for part in Path(relative).parts)):
            raise ValueError(f'Unsafe deletion journal path: {relative!r}')
        path = source / relative
        try:
            actual = source_identity(path)
        except FileNotFoundError:
            continue
        if actual != entry['identity']:
            raise ValueError(f'Source changed after verification; refusing to delete {path}')
        path.unlink()
        removed += 1
        log(state, f'Deleted verified source file: {relative}')
        append_event(state, action='source_delete', phase='deleting_source',
                     relative=relative, source=source, destination=dest,
                     byte_count=entry['identity'][3])
    status(state, phase='complete', completed=stamp(),
           source_deletion_completed=True)
    return removed


def resolve_state_dir(state_dir, job, *, auto_select=False):
    """Select a named job or the sole configured job without guessing among many."""
    if state_dir is not None and job is not None:
        raise ValueError('Choose either --state-dir or --job, not both')
    if state_dir is not None:
        return state_dir.expanduser().resolve()
    root = named_state_root()
    if job is not None:
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', job):
            raise ValueError('--job must contain only letters, digits, underscores, or hyphens')
        return (root / job).resolve()
    if auto_select:
        choices = sorted(path for path in root.iterdir()
                         if path.is_dir() and (path / 'status.json').exists()) if root.is_dir() else []
        active = [path for path in choices if job_is_active(path)]
        if len(active) == 1:
            return active[0].resolve()
        if len(active) > 1:
            names = ', '.join(path.name for path in active)
            raise ValueError(f'Multiple running jobs found ({names}); choose one with --job NAME')
        if len(choices) == 1:
            return choices[0].resolve()
        if choices:
            names = ', '.join(path.name for path in choices)
            raise ValueError(f'Multiple jobs found ({names}); choose one with --job NAME or --state-dir DIR')
        raise ValueError('No named jobs found; pass --job NAME or --state-dir DIR')
    raise ValueError('Pass --job NAME or --state-dir DIR')


def job_is_active(state):
    """The runner holds an exclusive flock throughout a job."""
    lock_path = state / 'runner.lock'
    if not lock_path.is_file():
        return False
    with lock_path.open('r') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(lock, fcntl.LOCK_UN)
    return False


def active_job_paths():
    root = named_state_root()
    if not root.is_dir():
        return []
    return sorted(path for path in root.iterdir()
                  if path.is_dir() and (path / 'status.json').exists() and job_is_active(path))


def resolve_exclusion_file(state, requested):
    """Use an existing job's file or a private default for a new job."""
    if requested is not None:
        return requested.expanduser().resolve()
    binding = state / 'job.json'
    if binding.exists():
        return Path(json.loads(binding.read_text())['exclusion_file']).resolve()
    return state / 'exclude.txt'


def stamp():
    return time.strftime('%Y-%m-%d %H:%M:%S %Z')


def status(state, **values):
    target = state / 'status.json'
    previous = {}
    if target.exists():
        try:
            previous = json.loads(target.read_text())
        except (OSError, ValueError):
            pass
    if values.get('phase') != 'error':
        previous.pop('error', None)
    if values.get('phase') not in (None, 'waiting_for_exclusion_edits'):
        previous.pop('quiet_started_epoch', None)
        previous.pop('quiet_deadline_epoch', None)
    previous.update(values, updated=stamp())
    temp = state / 'status.json.tmp'
    temp.write_text(json.dumps(previous, indent=2) + '\n')
    temp.replace(target)


def log(state, message):
    line = f'[{stamp()}] {message}'
    print(line, flush=True)
    with (state / 'runner.log').open('a') as out:
        print(line, file=out)


def append_event(state, *, action, phase, relative, source, destination,
                 byte_count, outcome='confirmed', timestamp=None):
    event = {'time': timestamp or stamp(), 'action': action, 'phase': phase,
             'source_path': str(source / original_path(relative, source)),
             'destination_path': destination.rstrip('/') + '/' + relative,
             'bytes': byte_count, 'outcome': outcome}
    with (state / 'events.jsonl').open('a', encoding='utf-8') as output:
        output.write(json.dumps(event, ensure_ascii=False) + '\n')


def journal_verified_files(state, source, destination, manifest, phase):
    """A successful whole-manifest check confirms every selected source path."""
    with (state / 'events.jsonl').open('a', encoding='utf-8') as output:
        for item in manifest.read_bytes().split(b'\0'):
            if not item:
                continue
            virtual = os.fsdecode(item)
            relative = original_path(virtual, source)
            path = source / relative
            size = len(os.fsencode(os.readlink(path))) if path.is_symlink() else path.stat().st_size
            event = {'time': stamp(), 'action': 'verify', 'phase': phase,
                     'source_path': str(path),
                     'destination_path': destination.rstrip('/') + '/' + virtual,
                     'bytes': size, 'outcome': 'confirmed'}
            output.write(json.dumps(event, ensure_ascii=False) + '\n')


def journal_rclone_events(state, phase, start_offset, quarantine_run=None):
    """Record only rclone's completed JSON object operations, including partial runs.

    With ``quarantine_run`` (a Quarantine, its run folder and optionally the
    reason ``excluded`` with the prune inventory's sizes) a move is classified
    by phase: one quarantine event, never a copy or a destination delete.
    """
    metadata = json.loads((state / 'status.json').read_text())
    source = source_from_location(metadata['source'], allow_managed=saved_allow_managed(state))
    if isinstance(source, RemoteSource):
        source.load_inventory(state)
    destination = metadata['destination']
    with (state / 'rclone.log').open('rb') as stream:
        stream.seek(start_offset)
        lines = stream.read().decode('utf-8', errors='replace').splitlines()
    records = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            records.append(item)
    held, copied, absorbed = [], [], []
    reason = quarantine_run[2] if quarantine_run and len(quarantine_run) > 2 else 'replaced'
    for action, item in classify(records, quarantine=quarantine_run is not None,
                                 server_side_source=isinstance(source, RemoteSource),
                                 move=reason == 'excluded'):
        relative = item['object']
        if action in ('quarantine', 'absorbed'):
            absorbed.append((relative, item.get('time'), item.get('msg', '')))
            if action == 'quarantine':
                size = item.get('size')
                if reason == 'excluded' and item.get('msg', '').startswith('Deleted'):
                    size = None  # a delete line's size, if any, is not the held copy's
                held.append((relative, size, item.get('time')))
            continue
        if action == 'copy':
            copied.append(relative)
        size = item.get('size')
        if size is None:
            try:
                path = source / original_path(relative, source)
                size = (len(os.fsencode(os.readlink(path))) if path.is_symlink() else
                        path.stat().st_size)
            except OSError:
                size = None
        append_event(state, action=action, phase=phase, relative=relative,
                     source=source, destination=destination,
                     byte_count=size, timestamp=item.get('time'))
    if quarantine_run is not None:
        holder, run = quarantine_run[:2]
        holder.journal(state, phase, run, held, reason, absorbed,
                       quarantine_run[3] if len(quarantine_run) > 3 else None)
        holder.copied.update(copied)


def compile_glob(name, directory):
    """Compile slash-aware glob syntax; ** is a whole path component."""
    pieces = name.split('/')
    expression = []
    for index, piece in enumerate(pieces):
        if '**' in piece and piece != '**':
            raise ValueError(f'Invalid glob component: {piece!r}; use ** as a whole component')
        if piece == '**':
            expression.append('.*' if index == len(pieces) - 1 else '(?:[^/]+/)*')
            continue
        expression.append(''.join('[^/]*' if char == '*' else '[^/]' if char == '?'
                                  else re.escape(char) for char in piece))
        if index != len(pieces) - 1:
            expression.append('/')
    if directory:
        expression.append('(?:/.*)?')
    return re.compile(''.join(expression))


EXACT_B64_PREFIX = '//exact-b64/'


def exact_rule(relative):
    """Encode a source-relative name as one unambiguous exclusion-file line."""
    parts = relative.split('/')
    if not relative or any(part in ('', '.', '..') for part in parts) or '\x00' in relative:
        raise ValueError(f'Invalid source-relative path: {relative!r}')
    try:
        relative.encode('utf-8')
        plain = True
    except UnicodeEncodeError:
        plain = False
    if (plain and relative.isprintable() and
        not relative.startswith(('#', 'glob:', EXACT_B64_PREFIX, '/')) and
        not any(char in relative for char in ('%', '\\', '\n', '\r', '\t'))):
        return relative
    encoded = base64.urlsafe_b64encode(os.fsencode(relative)).decode('ascii').rstrip('=')
    return EXACT_B64_PREFIX + encoded


def parse_exclusions(raw, source, known_paths=None):
    """Parse rules; known paths preserve literal %HH names if the drive is absent."""
    rules = []
    if isinstance(source, RemoteSource) and known_paths is None:
        known_paths = source.inventory.keys()
    known_ordered = sorted(known_paths) if known_paths is not None else []

    def known_directory(name):
        prefix = name + '/'
        index = bisect_left(known_ordered, prefix)
        return index < len(known_ordered) and known_ordered[index].startswith(prefix)

    for number, line in enumerate(raw.decode('utf-8').splitlines(), 1):
        if not line or line.startswith('#'):
            continue
        if line.startswith(EXACT_B64_PREFIX):
            token = line[len(EXACT_B64_PREFIX):]
            try:
                encoded = token.encode('ascii')
                decoded = base64.b64decode(encoded + b'=' * (-len(encoded) % 4),
                                           altchars=b'-_', validate=True)
                name = os.fsdecode(decoded)
            except (UnicodeEncodeError, ValueError, binascii.Error) as exc:
                raise ValueError(f'Invalid exact rule on line {number}') from exc
            if (exact_rule(name) != line or name.startswith('/') or
                any(piece in ('', '.', '..') for piece in name.split('/'))):
                raise ValueError(f'Invalid exact rule on line {number}')
            rules.append((name, False, None))
            continue
        glob = line.startswith('glob:')
        path_text = line[5:] if glob else line
        if path_text.startswith('/') or '\\' in path_text or '\x00' in path_text:
            raise ValueError(f'Invalid path on line {number}: use a relative path with / separators')
        directory = path_text.endswith('/')
        name = path_text.rstrip('/') if directory else path_text
        # Accept URL-escaped names copied from listings, while preferring an
        # actual literal %HH filename if one exists on the source.
        literal_exists = ((source / name).exists() or
                          (known_paths is not None and
                           (name in known_paths or
                            ('%' in name and known_directory(name)))))
        if '%' in name and (glob or not literal_exists):
            name = unquote(name, errors='strict')
        if not name or any(piece in ('', '.', '..') for piece in name.split('/')):
            raise ValueError(f'Invalid path on line {number}: {line!r}')
        if name.startswith('/') or '\\' in name or '\x00' in name:
            raise ValueError(f'Invalid path on line {number}: {line!r}')
        try:
            matcher = compile_glob(name, directory) if glob else None
        except ValueError as exc:
            raise ValueError(f'Invalid glob on line {number}: {exc}') from exc
        if not glob and known_paths is not None:
            directory = directory or known_directory(name)
        rules.append((name, directory, matcher))
    return rules


def read_exclusions(path, source, known_paths=None):
    raw = path.read_bytes()
    rules = parse_exclusions(raw, source, known_paths)
    return raw, rules


def is_excluded(relative, rules, source):
    for name, directory, matcher in rules:
        if matcher is not None:
            if matcher.fullmatch(relative):
                return True
            continue
        if relative == name:
            return True
        if (directory or (source / name).is_dir()) and relative.startswith(name + '/'):
            return True
    return False


def source_entries(source, rules, *, one_file_system=False, skipped_mounts=None):
    """Yield (virtual path, source path, size, excluded) for one source scan."""
    if isinstance(source, RemoteSource):
        if one_file_system:
            raise ValueError('--one-file-system applies only to local sources')
        if not source.inventory_loaded:
            source.load_inventory()
        for relative, record in sorted(source.inventory.items()):
            yield relative, relative, record['size'], is_excluded(relative, rules, source)
        return
    source_device = source.stat().st_dev

    def walk_error(exc):
        try:
            relative = Path(exc.filename).relative_to(source).as_posix()
        except (TypeError, ValueError):
            raise exc
        if not is_excluded(relative, rules, source):
            raise exc

    for root, dirs, files in os.walk(source, followlinks=False, onerror=walk_error):
        dirs.sort()
        files.sort()
        # Directory symlinks are represented as .rclonelink objects.
        links = [name for name in dirs if (Path(root) / name).is_symlink()]
        dirs[:] = [name for name in dirs if name not in links]
        if one_file_system:
            kept = []
            for name in dirs:
                path = Path(root) / name
                relative = path.relative_to(source).as_posix()
                try:
                    same_device = path.stat().st_dev == source_device
                except OSError as exc:
                    if is_excluded(relative, rules, source):
                        continue
                    raise RuntimeError(f'Cannot inspect {path}: {exc}') from exc
                if same_device:
                    kept.append(name)
                elif skipped_mounts is not None:
                    skipped_mounts.append(relative)
            dirs[:] = kept
        for name in files + links:
            path = Path(root) / name
            relative = path.relative_to(source).as_posix()
            linked = path.is_symlink()
            virtual_name = relative + '.rclonelink' if linked else relative
            if linked:
                size = len(os.fsencode(os.readlink(path)))
            else:
                try:
                    details = path.stat()
                except OSError as exc:
                    raise RuntimeError(f'Cannot read {path}: {exc}') from exc
                if one_file_system and details.st_dev != source_device:
                    if skipped_mounts is not None:
                        skipped_mounts.append(relative)
                    continue
                if not stat.S_ISREG(details.st_mode):
                    raise RuntimeError(f'Unsupported special file: {path}')
                size = details.st_size
            yield virtual_name, relative, size, is_excluded(relative, rules, source)


def make_manifests(source, state, rules, *, one_file_system=False, filters=None):
    include_tmp = state / 'include.nul.tmp'
    exclude_tmp = state / 'exclude.nul.tmp'
    counts = {'included_files': 0, 'included_bytes': 0, 'excluded_files': 0,
              'excluded_bytes': 0, 'symlinks': 0}
    skipped_mounts = []
    with include_tmp.open('wb') as included, exclude_tmp.open('wb') as excluded:
        for virtual_name, relative, size, is_skipped in source_entries(
                source, rules, one_file_system=one_file_system,
                skipped_mounts=skipped_mounts):
            if virtual_name.endswith('.rclonelink') and (source / relative).is_symlink():
                counts['symlinks'] += 1
            if is_skipped or selection_reason(relative, rules, source, filters):
                excluded.write(os.fsencode(virtual_name) + b'\0')
                counts['excluded_files'] += 1
                counts['excluded_bytes'] += size
            else:
                included.write(os.fsencode(virtual_name) + b'\0')
                counts['included_files'] += 1
                counts['included_bytes'] += size
    include_tmp.replace(state / 'include.nul')
    exclude_tmp.replace(state / 'exclude.nul')
    if one_file_system:
        temporary = state / 'skipped-mounts.json.tmp'
        temporary.write_text(json.dumps(skipped_mounts, indent=2) + '\n')
        temporary.replace(state / 'skipped-mounts.json')
    return counts


def stop_process(process, state, reason='exclusion change'):
    if process.poll() is not None:
        return
    log(state, f'Stopping rclone PID {process.pid} after {reason}')
    try:
        os.killpg(process.pid, signal.SIGINT)
    except ProcessLookupError:
        process.wait()
        return
    try:
        process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


class RunLimit:
    """The run-window deadline and daily-cap room of one gated phase.

    Window: ``owner`` rclone gives a copy ``--max-duration`` and rclone's exit
    10 is the limit; ``owner`` runner stops the process at the deadline itself,
    for verification and for a hard window end under a cap. Cap: a copy gets
    ``--max-transfer`` for the room left, ``--cutoff-mode cautious`` and
    ``--transfers 1`` (measured: cautious holds the cap only one file at a
    time); rclone's exit 8 is the cap. rclone has one cutoff mode, and cautious
    acts as soft for --max-duration, so a hard end under a cap is the runner's.
    """

    def __init__(self, deadline=None, end_mode='soft', owner='rclone', cap_left=None,
                 extra=()):
        self.deadline, self.end_mode, self.owner = deadline, end_mode, owner
        self.cap_left = cap_left
        self.extra = list(extra)  # per-copy flags that are not limits (multipart shape)
        if deadline is not None and cap_left is not None and end_mode == 'hard':
            self.owner = 'runner'

    def left(self):
        return self.deadline - clock()

    def flags(self):
        flags = []
        if self.deadline is not None and self.owner == 'rclone':
            # Rounded up, so rclone's limit never falls before the window's end.
            flags += ['--max-duration', f'{max(1, math.ceil(self.left()))}s']
        if self.cap_left is not None:
            flags += ['--max-transfer', f'{self.cap_left}B', '--transfers', '1']
        if flags:
            flags += ['--cutoff-mode', 'cautious' if self.cap_left is not None
                      else self.end_mode]
        return flags + self.extra

    def by_runner(self):
        """Verification's limit: the window only, enforced by the runner; never capped."""
        return (RunLimit(self.deadline, self.end_mode, 'runner')
                if self.deadline is not None else None)


class LimitWatch:
    """Watch one rclone process against its RunLimit; never a failure on its own.

    Results: ``limit`` (the window closed) and ``cap`` (the daily cap is used).
    """

    def __init__(self, state, phase, limit):
        self.state, self.phase, self.limit = state, phase, limit
        self.stopped = self.closing = False

    def expired_before_launch(self):
        if self.limit is None:
            return None
        if self.limit.deadline is not None and self.limit.left() <= 0:
            self.record('the window closed before launch; no rclone process started',
                        'window closed before launch')
            return 'limit'
        if self.limit.cap_left is not None and self.limit.cap_left <= 0:
            self.record('the daily cap is used; no rclone process started',
                        'daily cap used before launch')
            return 'cap'
        return None

    def poll(self, process):
        if (self.limit is None or self.limit.deadline is None or
                clock() < self.limit.deadline):
            return
        if self.limit.owner == 'runner':
            if not self.stopped:
                stop_process(process, self.state, 'the run window closed')
                self.stopped = True
        elif self.limit.end_mode == 'soft' and not self.closing:
            self.closing = True
            status(self.state, window_closing=windows.utc_iso(self.limit.deadline))
            log(self.state, f'{self.phase}: run window closed; no new files start, '
                'running files finish (soft)')

    def result(self, returncode):
        """``limit`` for exit 10 under --max-duration or a deadline stop, ``cap`` for
        exit 8 under --max-transfer, else None."""
        if self.closing:
            status(self.state, window_closing=None)
        if self.limit is None:
            return None
        if self.stopped:
            self.record('run window closed; the runner stopped rclone at the deadline',
                        'stopped by the runner at the window end')
            return 'limit'
        if self.limit.owner == 'rclone' and self.limit.deadline is not None and returncode == 10:
            self.record('limit reached (--max-duration), rclone exit 10; not a failure',
                        'rclone exit 10 (limit reached, not an error)')
            return 'limit'
        if self.limit.cap_left is not None and returncode == 8:
            self.record('daily cap reached (--max-transfer), rclone exit 8; not a failure',
                        'rclone exit 8 (daily cap reached, not an error)')
            return 'cap'
        return None

    def record(self, message, how):
        log(self.state, f'{self.phase}: {message}')
        status(self.state, last_limit={'phase': self.phase, 'how': how,
                                       'at': windows.utc_iso(clock()), 'at_epoch': clock()})


def run_phase(state, phase, command, excludes, expected, destination_guard=None,
              quarantine_run=None, limit=None):
    if destination_guard:
        destination_guard()
    watch = LimitWatch(state, phase, limit)
    expired = watch.expired_before_launch()
    if expired:
        return expired
    status(state, phase=phase, command=' '.join(command[:2]))
    log(state, f'{phase}: starting')
    with (state / 'rclone.log').open('a') as output:
        start_offset = output.tell()
        process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        try:
            while process.poll() is None:
                time.sleep(POLL_SECONDS)
                watch.poll(process)
                if process.poll() is not None:
                    break
                if destination_guard:
                    try:
                        destination_guard()
                    except (RuntimeError, ValueError, OSError):
                        stop_process(process, state, 'endpoint change')
                        raise
                try:
                    current = excludes.read_bytes()
                except OSError as exc:
                    stop_process(process, state)
                    raise RuntimeError(f'Cannot read exclusion file: {exc}') from exc
                if current != expected:
                    stop_process(process, state)
                    return 'changed'
        except BaseException:
            stop_process(process, state, 'runner interruption')
            raise
        finally:
            if process.poll() is not None:
                journal_rclone_events(state, phase, start_offset, quarantine_run)
    log(state, f'{phase}: rclone exited {process.returncode}')
    limited = watch.result(process.returncode)
    if excludes.read_bytes() != expected:
        return 'changed'
    if limited:
        return limited
    if '--drive-stop-on-upload-limit' in command:
        limit_line = drive_dest.upload_limit(state / 'rclone.log', start_offset, process.returncode)
        if limit_line:
            log(state, 'Drive upload-limit response: ' + limit_line)
            return 'upload_limit'
    return 'done' if process.returncode == 0 else 'failed'


def special_paths_manifest(manifest):
    """Select names rclone's traversing files-from filter can silently omit."""
    selected = [item for item in manifest.read_bytes().split(b'\0') if item and
                any(not char.isprintable() for char in os.fsdecode(item))]
    if not selected:
        return None
    target = manifest.with_name(manifest.name + '.special.nul')
    target.write_bytes(b'\0'.join(selected) + b'\0')
    return target


def run_selected_phase(state, phase, common, verb, flags, manifest, endpoints,
                       excludes, raw, destination_guard=None, quarantine=None,
                       prune_version=None, prune_sizes=None, limit=None):
    """Keep ordinary traversal fast, then address exceptional paths directly.

    A quarantine gives each copy invocation its own run folder. ``move`` is
    the quarantined prune: no rclone deletion cap exists to keep in one
    invocation, so it splits like a copy, and each selection keeps its run
    folder across retries of the same exclusion version. ``limit`` (a copy's
    run window) adds --max-duration and --cutoff-mode to each copy invocation.
    """
    special = special_paths_manifest(manifest)
    if verb == 'delete' and flags and special is not None:
        selections = [(manifest, True)]  # Keep rclone's deletion cap in one invocation.
    else:
        selections = [(manifest, False)]
        if special is not None:
            selections.append((special, True))
    for selected, direct in selections:
        if verb == 'move':
            key = f'{phase}:{"special" if direct else "manifest"}'
            run = quarantine.prune_run(key, prune_version)
            command = quarantine.move_command(common, selected, run, direct)
            result = run_phase(state, phase, command, excludes, raw, destination_guard,
                               (quarantine, run, 'excluded', prune_sizes))
            if result != 'done':
                return result
            quarantine.finish_run(key)
            continue
        command = common + [verb]
        if direct:
            command.append('--no-traverse')
        command += flags
        if limit is not None and verb == 'copy':
            command += limit.flags()
        quarantine_run = None
        if quarantine is not None and verb == 'copy':
            run = quarantine.next_run()
            command += quarantine.copy_flags(run)
            quarantine_run = (quarantine, run)
        command += ['--files-from0', str(selected), *endpoints]
        result = run_phase(state, phase, command, excludes, raw, destination_guard,
                           quarantine_run, limit if verb == 'copy' else None)
        if result != 'done':
            return result
    return 'done'


def load_catalog(source, state, excludes, *, one_file_system=False, filters=None):
    catalog_path = state / 'all.nul'
    if isinstance(source, RemoteSource):
        source.load_inventory(state)
    if not catalog_path.exists():
        _, rules = read_exclusions(excludes, source)
        make_manifests(source, state, rules, one_file_system=one_file_system,
                       filters=filters)
        seen = set()
        with (state / 'all.nul.tmp').open('wb') as out:
            for name in ('include.nul', 'exclude.nul'):
                for item in (state / name).read_bytes().split(b'\0'):
                    if item and item not in seen:
                        seen.add(item)
                        out.write(item + b'\0')
        (state / 'all.nul.tmp').replace(catalog_path)
        names = catalog_names(catalog_path.read_bytes())
        atomic_json(state / 'catalog-metadata.json',
                    snapshot_metadata(source, names, original_path))
        return names
    return catalog_names(catalog_path.read_bytes())


def prepared_rules(excludes, source):
    if isinstance(source, RemoteSource) and not source.inventory_loaded:
        source.load_inventory()
    raw, rules = read_exclusions(excludes, source)
    return raw, [(name, directory or (matcher is None and (source / name).is_dir()), matcher)
                 for name, directory, matcher in rules]


def original_path(virtual, source):
    suffix = '.rclonelink'
    if not virtual.endswith(suffix):
        return virtual
    candidate = virtual[:-len(suffix)]
    path = (Path(source.rclone_path) / candidate if isinstance(source, DockerSource)
            else source / candidate)
    if path.is_symlink():
        return candidate
    return virtual


def excluded_path(relative, rules):
    return any(matcher.fullmatch(relative) if matcher is not None else
               relative == name or (directory and relative.startswith(name + '/'))
               for name, directory, matcher in rules)


def version(raw):
    return hashlib.sha256(raw).hexdigest()[:12]


def selection_version(raw, filters=None):
    """Invalidate progress totals when size or age eligibility changes."""
    if not filters or not any(filters.get(key) is not None for key in
                              ('min_size', 'max_size', 'min_age', 'max_age')):
        return version(raw)
    encoded = json.dumps(filters, sort_keys=True).encode()
    return hashlib.sha256(raw + b'\0' + encoded).hexdigest()[:12]


def write_list(path, names):
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('wb') as output:
        for name in names:
            output.write(os.fsencode(name) + b'\0')
    temporary.replace(path)


def save_cursor(state, index):
    temporary = state / 'cursor.txt.tmp'
    temporary.write_text(str(index) + '\n')
    temporary.replace(state / 'cursor.txt')


def save_pruned_version(state, value):
    temporary = state / 'pruned-exclusion-version.txt.tmp'
    temporary.write_text(value + '\n')
    temporary.replace(state / 'pruned-exclusion-version.txt')


def bind_job(state, source, dest, excludes, require_mount,
             destination_mount=None, one_file_system=False):
    """Prevent a catalog or cursor from being reused for a different job."""
    binding = check_job_binding(state, source, dest, excludes, require_mount,
                                destination_mount, one_file_system)
    path = state / 'job.json'
    if path.exists():
        return
    if drive_dest.is_drive(dest):
        binding['destination_drive_folder_id'] = drive_dest.create_folder(dest)
    temporary = state / 'job.json.tmp'
    temporary.write_text(json.dumps(binding, indent=2) + '\n')
    temporary.replace(path)


def check_job_binding(state, source, dest, excludes, require_mount,
                      destination_mount=None, one_file_system=False):
    """Validate an existing job binding without writing to its state directory."""
    binding = {'source': str(source), 'destination': dest,
               'exclusion_file': str(excludes), 'require_mount': require_mount}
    if require_mount and not isinstance(source, RemoteSource):
        mount, device = check_source_mount(source)
        binding['source_mount'] = str(mount)
        binding['source_mount_device'] = device
    if destination_mount is not None:
        binding['destination_mount'] = str(destination_mount)
        if Path(destination_mount).resolve() == ROOT:
            # Only --allow-root-dest gets a job here; the key is absent otherwise,
            # so jobs that never used the flag keep their bindings unchanged.
            binding['allow_root_dest'] = True
    if one_file_system:
        binding['one_file_system'] = True
    if isinstance(source, RemoteSource):
        if isinstance(source, DockerSource):
            binding['source_docker_identity'] = docker_binding(source.location)
        elif isinstance(source, PhoneSource):
            binding[source.identity_key] = source.identity
        else:
            name, _ = split_remote(source)
            identity = remote_metadata(name)
            if not identity:
                raise ValueError(f'Configured rclone source remote not found: {name}')
            binding['source_remote_identity'] = identity
        if isinstance(source, GoogleDriveSource):
            binding['source_drive_folder_id'] = source.folder_id()
            binding['drive_docs'] = source.docs
    if is_docker(dest):
        binding['destination_docker_identity'] = docker_binding(dest)
    if is_remote(dest):
        name, _ = split_remote(dest)
        identity = remote_metadata(name)
        if identity:
            binding['destination_remote_identity'] = identity
    path = state / 'job.json'
    if drive_dest.is_drive(dest) and path.exists():
        try:
            binding['destination_drive_folder_id'] = drive_dest.folder_id(dest)
        except RuntimeError as exc:
            raise EndpointChanged(f'Cannot resolve bound Destination Drive folder; run stopped: {exc}') from exc
    if path.exists():
        previous = json.loads(path.read_text())
        if previous != binding:
            saved_dest = previous.get('destination_drive_folder_id')
            if saved_dest != binding.get('destination_drive_folder_id'):
                raise EndpointChanged(f'Destination Drive folder changed: saved {saved_dest}; '
                                      f'current {binding.get("destination_drive_folder_id")}')
            saved_folder = previous.get('source_drive_folder_id')
            if (saved_folder is not None and
                    saved_folder != binding.get('source_drive_folder_id')):
                raise EndpointChanged(
                    f'Source Drive folder changed; {state} belongs to a different backup job.\n'
                    f'  Saved folder ID   {saved_folder}\n'
                    f'  Current folder ID {binding.get("source_drive_folder_id")}  ({source})\n'
                    '  The remote now points at another account, shared drive or folder.\n'
                    '  Restore the original sign-in, or create a new job for this one.')
            if previous.get('source_remote_identity') != binding.get('source_remote_identity'):
                raise EndpointChanged(
                    f'Source remote endpoint changed; {state} belongs to a different backup job')
            if previous.get('destination_remote_identity') != binding.get('destination_remote_identity'):
                raise EndpointChanged(
                    f'Destination remote endpoint changed; {state} belongs to a different backup job')
            if previous.get('source_docker_identity') != binding.get('source_docker_identity'):
                raise EndpointChanged(f'Docker source identity changed; run stopped for {state}')
            if previous.get('destination_docker_identity') != binding.get('destination_docker_identity'):
                raise EndpointChanged(f'Docker destination identity changed; run stopped for {state}')
            raise ValueError(f'{state} belongs to a different backup job; use a new --state-dir')
        return binding
    previous_status = state / 'status.json'
    if previous_status.exists():
        previous = json.loads(previous_status.read_text())
        for key in ('source', 'destination', 'exclusion_file'):
            if previous.get(key) != binding[key]:
                raise ValueError(f'{state} belongs to a different backup job; use a new --state-dir')
    elif (state / 'all.nul').exists() or (state / 'cursor.txt').exists():
        raise ValueError(f'{state} contains unbound backup state; use a new --state-dir')
    return binding


ROOT = Path('/')
# Never a backup destination, even with --allow-root-dest. A second guard: the
# home-folder rule in check_root_destination() already excludes all of them.
SYSTEM_TREES = tuple(Path(path) for path in (
    '/bin', '/boot', '/dev', '/etc', '/lib', '/lib32', '/lib64', '/libx32', '/opt', '/proc',
    '/run', '/sbin', '/snap', '/srv', '/sys', '/usr', '/var'))
FSTAB = Path('/etc/fstab')
ROOT_REFUSAL = ('Local --dest must be below a mounted filesystem, not the root filesystem; '
                'to write to the system disk on purpose, add --allow-root-dest')


class RootFilesystemRefused(ValueError):
    """A local destination is on the root filesystem and --allow-root-dest was not given."""


def nearest_mount(dest):
    """The mount holding a destination's parent directory (``/`` at worst)."""
    target = Path(dest).resolve()
    for parent in target.parents:
        if parent.is_mount():
            return parent
    raise RuntimeError(f'Cannot find a mount for local destination: {target}')


def infer_destination_mount(dest, allow_root=False):
    """Find the filesystem containing a local destination's parent directory."""
    mount = nearest_mount(dest)
    if mount == ROOT and not allow_root:
        raise RootFilesystemRefused(ROOT_REFUSAL)
    return mount


def fstab_mount_points(path=None):
    """Mount points /etc/fstab declares (swap and none skipped, octal escapes decoded)."""
    try:
        lines = (FSTAB if path is None else path).read_text(errors='replace').splitlines()
    except OSError:
        return []
    points = []
    for line in lines:
        fields = line.split()
        if len(fields) < 2 or fields[0].startswith('#') or not fields[1].startswith('/'):
            continue
        points.append(Path(re.sub(r'\\([0-7]{3})', lambda match: chr(int(match[1], 8)),
                                  fields[1])))
    return points


def check_root_destination(dest, require_empty=False):
    """Refuse a root-filesystem destination that --allow-root-dest still must not reach.

    Accepted: a dedicated folder strictly inside the home folder, outside every
    system tree, not at or below an fstab mount point that is not mounted now
    (a missing drive), whose nearest existing folder the user owns and can
    write. ``require_empty`` (a new backup job, which prunes) also needs the
    folder to be new or empty.
    """
    target = Path(dest).resolve()
    home = Path.home().resolve()
    prefix = '--allow-root-dest: '
    for tree in SYSTEM_TREES:
        if target.is_relative_to(tree):
            raise ValueError(f'{prefix}{target} is inside {tree}, a system folder')
    if home == ROOT or any(home.is_relative_to(tree) for tree in SYSTEM_TREES):
        raise ValueError(f'{prefix}your home folder {home} is a system folder; '
                         'nothing on the system disk can be used')
    if target == home:
        raise ValueError(f'{prefix}{target} is your home folder; give a dedicated folder '
                         f'inside it, such as {home / "Backups"}')
    if not target.is_relative_to(home):
        raise ValueError(f'{prefix}on the system disk, DEST must be a folder inside your '
                         f'home folder ({home}); {target} is not')
    for point in fstab_mount_points():
        if point != ROOT and target.is_relative_to(point) and not point.is_mount():
            raise ValueError(f'{prefix}{point} is where /etc/fstab mounts a filesystem, and it '
                             'is not mounted now; mount it, or choose another folder')
    existing = target
    while not existing.exists() and not existing.is_symlink():
        existing = existing.parent
    if not existing.is_dir():
        raise ValueError(f'{prefix}{existing} is not a folder')
    owner = existing.stat().st_uid
    if owner != os.geteuid():
        raise ValueError(f'{prefix}{existing} belongs to another user; choose a folder you own')
    if not os.access(existing, os.W_OK | os.X_OK):
        raise ValueError(f'{prefix}you cannot write to {existing}')
    if require_empty and existing == target and any(target.iterdir()):
        raise ValueError(f'{prefix}{target} already holds files; a new job on the system disk '
                         'needs a new or empty folder')
    return target


def infer_source_mount(source):
    """Find a non-root mount containing a local source, including nested paths."""
    if isinstance(source, RemoteSource):
        return None
    for path in (source, *source.parents):
        if path.is_mount():
            return path if path != Path('/') else None
    return None


def check_source_mount(source, expected=None, expected_device=None):
    mount = infer_source_mount(source)
    if mount is None or (expected is not None and mount != expected):
        raise MountChanged(f'Source mount is unavailable or changed: {source}')
    device = mount.stat().st_dev
    if expected_device is not None and device != expected_device:
        raise MountChanged(f'Source filesystem changed: {mount}')
    if source.stat().st_dev != device:
        raise MountChanged(f'Source no longer resides on its mount: {source}')
    return mount, device


def check_local_destination(dest, destination_mount, expected_device=None, allow_root=False):
    """Keep a local destination on its selected writable filesystem.

    ``allow_root`` (--allow-root-dest, or a job that records it) lets the
    selected filesystem be ``/``, for an acceptable folder only.
    """
    mount = destination_mount.resolve()
    target = Path(dest).resolve()
    on_root = allow_root and mount == ROOT
    if on_root:
        check_root_destination(target)
    elif mount == ROOT or target == mount or not target.is_relative_to(mount):
        raise ValueError('Local --dest must be a dedicated directory below --dest-mount')
    if not mount.is_mount():
        raise MountChanged(f'Destination is not mounted: {mount}')
    if infer_destination_mount(dest, allow_root=on_root) != mount or target.is_mount():
        if on_root:
            moved = target if target.is_mount() else nearest_mount(target)
            raise MountChanged(f'{target} is no longer on the system disk: {moved} is a mount '
                               'point now')
        raise ValueError(f'Local --dest must stay on the selected filesystem: {mount}')
    if os.statvfs(mount).f_flag & os.ST_RDONLY:
        raise RuntimeError(f'Destination is read-only: {mount}')
    device = mount.stat().st_dev
    if expected_device is not None and device != expected_device:
        raise MountChanged(f'Destination filesystem changed: {mount}')
    return device


def saved_job_binding(state):
    """A job's job.json, or None before its first run."""
    path = Path(state) / 'job.json' if state is not None else None
    return json.loads(path.read_text()) if path is not None and path.exists() else None


def local_destination(dest, dest_mount=None, allow_root=False, state=None, require_empty=True):
    """(mount, device) for an absolute local DEST, applying --allow-root-dest and the job's record.

    The one entry point for backup run (any source), phone receive and the
    wizard. A job whose job.json records ``allow_root_dest`` needs the flag on
    every run; the flag never moves a job set up on another filesystem onto
    the system disk; and a mount that appears at or above DEST later is a
    different filesystem, so it is refused. ``require_empty`` asks a new job
    on the system disk for a new or empty folder (receive jobs never delete,
    so they pass False).
    """
    target = Path(dest).resolve()
    saved = saved_job_binding(state)
    name = Path(state).name if state is not None else 'this job'
    recorded = bool(saved and saved.get('allow_root_dest'))
    if recorded and not allow_root:
        raise ValueError(f'Job {name} writes to {target} on the system disk (root filesystem); '
                         'add --allow-root-dest to run it')
    where = (saved or {}).get('destination_mount') or 'its own filesystem'
    if allow_root and target == ROOT:
        check_root_destination(target)
    try:
        mount = (Path(dest_mount).resolve() if dest_mount else
                 infer_destination_mount(target, allow_root=allow_root))
    except RootFilesystemRefused:
        if saved is not None:
            raise ValueError(f'Job {name} writes to {target} on {where}, which is not mounted '
                             'now; mount it and run again') from None
        raise
    if saved is not None:
        if recorded and mount != ROOT:
            raise ValueError(f'Job {name} writes to the system disk, but {target} is now on '
                             f'{mount}; the filesystem changed, so start a new job for it')
        if not recorded and mount == ROOT and allow_root:
            raise ValueError(f'Job {name} was set up on {where}, which is not mounted now, so '
                             f'{target} would be on the system disk; mount it and run again '
                             '(--allow-root-dest does not move an existing job onto the system '
                             'disk)')
    if mount == ROOT and allow_root:
        check_root_destination(target, require_empty=require_empty and saved is None)
    return mount, check_local_destination(target, mount, allow_root=allow_root)


def root_dest_report(dest, allow_root, state=None):
    """backup plan's ALLOW_ROOT_DEST detail for an absolute DEST, or None when nothing applies."""
    target = Path(dest).resolve()
    saved = saved_job_binding(state)
    recorded = bool(saved and saved.get('allow_root_dest'))
    try:
        mount = nearest_mount(target)
    except RuntimeError:
        return None
    if mount != ROOT and not recorded:
        return f'unused: {target} is on {mount}, not the root filesystem' if allow_root else None
    try:
        local_destination(target, None, allow_root, state)
    except RootFilesystemRefused:
        return (f'needed: {target} is on the root filesystem; backup run refuses it without '
                '--allow-root-dest')
    except (OSError, ValueError, RuntimeError) as exc:
        if recorded and not allow_root:
            return (f'needed: job {Path(state).name} writes to {target} on the system disk; '
                    'backup run refuses it without --allow-root-dest')
        return 'refused: ' + str(exc).removeprefix('--allow-root-dest: ')
    return f'{target} is on the system disk (root filesystem); this job writes there by choice'


def validate_job_arguments(source, state, excludes, dest, require_mount,
                           destination_mount=None, one_file_system=False, allow_root=False):
    """Validate a proposed job before either the runner or wizard uses it."""
    on_root = False
    if Path(dest).is_absolute():
        if destination_mount is None:
            destination_mount = infer_destination_mount(dest, allow_root=allow_root)
        check_local_destination(dest, destination_mount, allow_root=allow_root)
        on_root = allow_root and Path(destination_mount).resolve() == ROOT
        target = Path(dest).resolve()
        if ((not isinstance(source, RemoteSource) and
             (source.is_relative_to(target) or target.is_relative_to(source))) or
            state.is_relative_to(target) or excludes.is_relative_to(target)):
            raise ValueError('Local --dest must be separate from source, state, and exclusion file')
    else:
        if destination_mount is not None:
            raise ValueError('--dest-mount applies only to an absolute local --dest')
        issue = destination_error(dest)
        if issue:
            raise ValueError(issue)
        if is_docker(dest):
            docker_host_path(dest, allow_missing=True)
    if not source.is_dir():
        raise ValueError(f'Source is not a directory: {source}')
    if isinstance(source, PhoneSource):
        if not Path(dest).is_absolute():
            raise ValueError('An Android phone source copies to a local or mounted directory '
                             'for now; give an absolute --dest path')
        if require_mount or one_file_system:
            raise ValueError('--require-mount and --one-file-system apply only to local sources')
        adb_transport.check_binding(state, source, str(Path(dest).resolve()), excludes,
                                    root_dest=on_root)
        return
    if isinstance(source, RemoteSource):
        if require_mount or one_file_system:
            raise ValueError('--require-mount and --one-file-system apply only to local sources')
        if is_remote(dest) and not isinstance(source, DockerSource):
            src_name, src_tail = split_remote(source)
            dst_name, dst_tail = split_remote(dest)
            if src_name == dst_name and (src_tail == dst_tail or
                                         src_tail.startswith(dst_tail.rstrip('/') + '/') or
                                         dst_tail.startswith(src_tail.rstrip('/') + '/')):
                raise ValueError('Remote source and destination must not overlap')
        if isinstance(source, DockerSource) and is_docker(dest):
            _, source_path = split_docker(source.location)
            _, dest_path = split_docker(dest)
            if (docker_binding(source.location)['container_id'] ==
                    docker_binding(dest)['container_id'] and
                    (source_path == dest_path or
                     source_path.startswith(dest_path.rstrip('/') + '/') or
                     dest_path.startswith(source_path.rstrip('/') + '/'))):
                raise ValueError('Docker source and destination must not overlap')
    if require_mount:
        check_source_mount(source)
    if not isinstance(source, RemoteSource) and (state.is_relative_to(source) or
                                                 excludes.is_relative_to(source)):
        raise ValueError('--state-dir and --exclude-file must be outside --source')
    check_job_binding(state, source, dest, excludes, require_mount,
                      destination_mount, one_file_system)


def run_batch(state, command, excludes, source, active_names, raw,
              destination_guard=None, quarantine_run=None, limit=None):
    if destination_guard:
        destination_guard()
    watch = LimitWatch(state, 'copy_batches', limit)
    expired = watch.expired_before_launch()
    if expired:
        return expired
    with (state / 'rclone.log').open('a') as output:
        start_offset = output.tell()
        process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        notified = None
        try:
            while process.poll() is None:
                time.sleep(POLL_SECONDS)
                watch.poll(process)
                if destination_guard:
                    try:
                        destination_guard()
                    except (RuntimeError, ValueError, OSError):
                        stop_process(process, state, 'endpoint change')
                        raise
                try:
                    current, rules = prepared_rules(excludes, source)
                except (OSError, UnicodeError, ValueError):
                    stop_process(process, state)
                    raise
                if current != raw and current != notified:
                    status(state, pending_exclusion_version=version(current))
                    notified = current
                    if any(excluded_path(name, rules) for name in active_names):
                        stop_process(process, state)
                        return 'changed'
        except BaseException:
            stop_process(process, state, 'runner interruption')
            raise
        finally:
            if process.poll() is not None:
                journal_rclone_events(state, 'copy_batches', start_offset, quarantine_run)
    limited = watch.result(process.returncode)
    if limited:
        return limited
    if '--drive-stop-on-upload-limit' in command:
        limit_line = drive_dest.upload_limit(state / 'rclone.log', start_offset, process.returncode)
        if limit_line:
            log(state, 'Drive upload-limit response: ' + limit_line)
            return 'upload_limit'
    return 'done' if process.returncode == 0 else 'failed'


def held_refresh_pass(state, quarantine, names, copy):
    """Pass (a) of a quarantined refresh: an ordinary held copy over the set.

    It transfers and holds content changes. The journaled copy events name the
    paths it sent; only the rest need pass (b), ``--ignore-times`` without
    ``--backup-dir``, whose bytes match the destination already.
    """
    quarantine.copied = set()
    result = copy(names)
    if result != 'done':
        return names, result
    rest = [name for name in names if name not in quarantine.copied]
    log(state, f'Attribute refresh: {len(names) - len(rest)} changed paths copied with '
        f'previous versions held; {len(rest)} re-sent with --ignore-times, not held')
    return rest, 'done'


def journal_size(state):
    path = state / 'events.jsonl'
    return path.stat().st_size if path.exists() else 0


def keep_confirmed(state, source, destination, selected, before, offset, result):
    """After a window or cap stop, save the attribute state of files already copied.

    Otherwise the next window or day would force them again with
    --ignore-times and spend its time or cap re-sending the same bytes.
    Only paths with a confirmed copy event since ``offset`` whose source is
    unchanged are saved; a failure saves nothing, as before.
    """
    if result not in ('limit', 'cap', 'upload_limit') or not (state / 'events.jsonl').exists():
        return
    prefix = str(destination).rstrip('/') + '/'
    copied = set()
    with (state / 'events.jsonl').open('rb') as stream:
        stream.seek(offset)
        for line in stream.read().splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            target = event.get('destination_path', '') if isinstance(event, dict) else ''
            if (event.get('action') == 'copy' and event.get('outcome') == 'confirmed' and
                    target.startswith(prefix)):
                copied.add(target[len(prefix):])
    done = [(virtual, original) for virtual, original in selected if virtual in copied]
    if not done:
        return
    after = attribute_state.file_signatures(source, done)
    attribute_state.record(state, 'file', {key: value for key, value in after.items()
                                           if before.get(key) == value})


def run_attribute_batch(state, common, source, destination, selected, excludes,
                        raw, destination_guard=None, quarantine=None, limit=None):
    """Refresh unknown or changed local paths once, then save successful copies."""
    before = attribute_state.file_signatures(source, selected)
    previous = attribute_state.saved(state, 'file', before)
    refresh = [virtual for virtual, _ in selected
               if previous.get(os.fsencode(virtual)) != before[os.fsencode(virtual)]]
    refresh_set = set(refresh)
    stable = [virtual for virtual, _ in selected if virtual not in refresh_set]
    status(state, attribute_refresh_files=len(refresh))
    if refresh:
        log(state, f'Attribute refresh: forcing {len(refresh)} changed or unknown '
            'source paths in this batch')

    def copy_names(names, force):
        write_list(state / 'batch.nul', names)
        command = common + ['copy', '--no-traverse']
        quarantine_run = None
        if force:
            command.append('--ignore-times')
        elif quarantine is not None:
            run = quarantine.next_run()
            command += quarantine.copy_flags(run)
            quarantine_run = (quarantine, run)
        if limit is not None:
            command += limit.flags()
        command += ['--files-from0', str(state / 'batch.nul'),
                    transfer_path(source), transfer_path(destination)]
        name_set = set(names)
        selected_originals = [original for virtual, original in selected
                              if virtual in name_set]
        return run_batch(state, command, excludes, source, selected_originals,
                         raw, destination_guard, quarantine_run, limit)

    offset = journal_size(state)
    for names, force in ((stable, False), (refresh, True)):
        if force and names and quarantine is not None:
            names, result = held_refresh_pass(state, quarantine, names,
                                              lambda held: copy_names(held, False))
            if result != 'done':
                keep_confirmed(state, source, destination, selected, before, offset, result)
                return result
        if not names:
            continue
        result = copy_names(names, force)
        if result != 'done':
            keep_confirmed(state, source, destination, selected, before, offset, result)
            return result
    after = attribute_state.file_signatures(source, selected)
    attribute_state.record(state, 'file',
                           {key: value for key, value in before.items()
                            if after.get(key) == value})
    return 'done' if after == before else 'source_changed'


def run_attribute_final(state, common, source, destination, selected, excludes,
                        raw, destination_guard=None, quarantine=None, limit=None):
    """Reconcile all selected paths and return the source snapshot copied."""
    before = attribute_state.file_signatures(source, selected)
    previous = attribute_state.saved(state, 'file', before)
    refresh = [virtual for virtual, _ in selected
               if previous.get(os.fsencode(virtual)) != before[os.fsencode(virtual)]]
    refresh_set = set(refresh)
    stable = [virtual for virtual, _ in selected if virtual not in refresh_set]
    status(state, attribute_refresh_files=len(refresh))
    if refresh:
        log(state, f'Attribute refresh: forcing {len(refresh)} changed or unknown '
            'source paths during final reconciliation')

    def copy_names(names, force, manifest_name):
        manifest = state / manifest_name
        write_list(manifest, names)
        return run_selected_phase(
            state, 'final_copy', common, 'copy', ['--ignore-times'] if force else [],
            manifest, [transfer_path(source), transfer_path(destination)],
            excludes, raw, destination_guard, None if force else quarantine, limit=limit)

    offset = journal_size(state)
    for names, force in ((stable, False), (refresh, True)):
        if force and names and quarantine is not None:
            names, result = held_refresh_pass(
                state, quarantine, names,
                lambda held: copy_names(held, False, 'include-refresh-held.nul'))
            if result != 'done':
                keep_confirmed(state, source, destination, selected, before, offset, result)
                return result, before
        if not names:
            continue
        result = copy_names(names, force,
                            'include-refresh.nul' if force else 'include-stable.nul')
        if result != 'done':
            keep_confirmed(state, source, destination, selected, before, offset, result)
            return result, before
    if attribute_state.file_signatures(source, selected) != before:
        return 'source_changed', before
    return 'done', before


def pause_for_source_attributes(state, report, message):
    """Require another destination probe after selected source attributes move."""
    finding = f'unverified: {message}'
    report['restore']['source_changed'] = finding
    report['blockers']['source_changed'] = finding
    report['accepted'] = False
    report['probe_error'] = True
    atomic_json(state / 'fidelity-report.json', report)
    status(state, phase='fidelity_paused', fidelity_accepted=False,
           fidelity_report=str(state / 'fidelity-report.json'), error=message)
    print(f'{message}. Report: {state / "fidelity-report.json"}', file=sys.stderr)
    log(state, message)
    return 3


def main():
    parser = argparse.ArgumentParser(prog='erawan backup run', description=__doc__)
    parser.add_argument('paths', nargs='*', metavar='PATH',
                        help='SOURCE DEST shorthand; provide exactly two paths')
    parser.add_argument('--source', help='local directory, configured rclone remote, '
                        'docker://CONTAINER/path, adb://SERIAL/path (Android phone over USB), '
                        'or kdeconnect://DEVICE/path (Android phone over Wi-Fi through KDE '
                        'Connect, DEVICE its KDE Connect name or id)')
    parser.add_argument('--exclude-file', type=Path,
                        help='editable relative-path exclusion list (default: JOB_STATE/exclude.txt)')
    parser.add_argument('--state-dir', type=Path,
                        help='private persistent state directory for this source and destination')
    parser.add_argument('--job', help='optional job name; a stable name is chosen if omitted')
    parser.add_argument('--dest',
                        help='configured rclone remote, guarded mounted directory, or docker://CONTAINER/path')
    parser.add_argument('--dest-mount', type=Path,
                        help='optional mounted filesystem for a local --dest; inferred when omitted')
    parser.add_argument('--allow-root-dest', action='store_true',
                        help='let a local --dest be on the system disk (the root filesystem), '
                             'which is refused by default so a missing drive cannot redirect the '
                             'copy there; only a new or empty folder you own inside your home '
                             'folder; needed on every run of such a job')
    parser.add_argument('--require-mount', action='store_true',
                        help='stop if --source is not a mounted filesystem')
    parser.add_argument('--one-file-system', action=argparse.BooleanOptionalAction,
                        default=None, help='stay on the source filesystem during scanning and copying')
    parser.add_argument('--transfers', type=int,
                        help='parallel copies (default: 4 local, 16 cloud)')
    parser.add_argument('--checkers', type=int,
                        help='parallel file checks (default: 8 local, 32 cloud)')
    parser.add_argument('--bwlimit', help='bandwidth limit, for example 8M; rclone destinations also accept a timetable')
    parser.add_argument('--accept-ssh-host-key', metavar='SHA256:FINGERPRINT',
                        help='after independent verification, pin this SSH host key for a new rsync job')
    parser.add_argument('--rsync-inplace', action=argparse.BooleanOptionalAction, default=None,
                        help='SSH only: update destination files directly; interrupted copies '
                             'remain incomplete until recovery and verification (default off)')
    parser.add_argument('--ssh-compress', choices=('off', 'zstd', 'lz4'),
                        help='SSH only: rsync transfer compression, not SSH stream compression '
                             '(default off; requires support on both peers)')
    parser.add_argument('--max-prune-files', type=int,
                        help='job-wide ceiling on destination objects deleted for exclusions')
    parser.add_argument('--max-prune-bytes',
                        help='job-wide ceiling on destination bytes deleted, for example 10GiB')
    parser.add_argument('--quarantine-days', metavar='N',
                        help='hold replaced destination versions and excluded copies for N '
                             'days (1 to 365) in a sibling .erawan-quarantine folder, then '
                             'purge them. Default: off, so changed files overwrite the old '
                             'copy and excluded copies are deleted immediately')
    parser.add_argument('--window', metavar='"[DAYS ]HH:MM-HH:MM[; ...]"',
                        help='copy and verify only inside these times on the 24-hour clock, '
                             'for example 22:00-07:00 or "Mon-Fri 22:00-07:00; Sat-Sun '
                             '00:00-24:00"; a window may cross midnight; off removes it. '
                             'Default: any time. Pruning and journaling are not gated')
    parser.add_argument('--window-end', choices=windows.END_MODES,
                        help='when the window closes: soft (default) lets running files '
                             'finish; hard stops them at once. Either way stopped files '
                             'restart from the beginning; finished files are never sent again')
    parser.add_argument('--zone', metavar='IANA',
                        help='time zone the window and the daily cap\'s day are read in, for '
                             'example Asia/Bangkok; saved with the job (default: this host\'s '
                             'zone at job creation)')
    parser.add_argument('--daily-cap', metavar='SIZE',
                        help='copy at most SIZE per local calendar day, for example 50GiB; '
                             'off removes it. While set, copies run one file at a time '
                             '(--transfers 1) so the cap holds. Counts completed files only, '
                             'so bytes of a file cut off are not counted; with a metered link '
                             'prefer --window-end soft. Default: no cap')
    parser.add_argument('--chunk-size', metavar='SIZE',
                        help='S3-type destinations only: multipart chunk size, 5MiB or more, '
                             'passed as --s3-chunk-size on copies; off removes it. Default: '
                             'rclone\'s 5 MiB')
    parser.add_argument('--upload-concurrency', metavar='N',
                        help='S3-type destinations only: parts of one file uploaded at once, '
                             'passed as --s3-upload-concurrency on copies; off removes it. '
                             'Default: rclone\'s 4. Memory is transfers x chunk x concurrency')
    parser.add_argument('--storage-class', metavar='CLASS',
                        help='S3-type destinations only: STANDARD or STANDARD_IA (Infrequent '
                             'Access), passed as --s3-storage-class on copies; off removes it. '
                             'Default: the remote\'s or the bucket\'s. Infrequent Access bills '
                             'retrieval per GB, so --verify-mode content costs money every run, '
                             'and objects replaced or pruned within 30 days are billed for 30')
    parser.add_argument('--allow-managed', action='append', metavar='SERIAL',
                        help='adb:// sources only: let this job use the phone with exactly this '
                             'serial although the device coordinator manages it (erawan phone '
                             'list still shows it as managed); repeat the flag for more phones, '
                             'saved with the job; off removes the saved list. Never a wildcard, '
                             'never usb or all')
    parser.add_argument('--accept-memory', action='store_true',
                        help='run although the multipart memory is above a quarter of '
                             'MemAvailable; this run only, not saved')
    parser.add_argument('--min-size', help='exclude source files smaller than this size')
    parser.add_argument('--max-size', help='exclude source files larger than this size')
    parser.add_argument('--min-age', help='exclude source files newer than this age, for example 7d')
    parser.add_argument('--max-age', help='exclude source files older than this age, for example 1w')
    parser.add_argument('--verify', action=argparse.BooleanOptionalAction, default=True,
                        help='verify eligible files after copying (default: on)')
    parser.add_argument('--accept-fidelity-loss', action='store_true',
                        help='continue when the default restore preflight finds loss or unknown attributes')
    parser.add_argument('--verify-mode', choices=('auto', 'size', 'hash', 'content'),
                        default='auto', help='auto: content for local destinations, available hashes for cloud; or choose a level')
    parser.add_argument('--delete-source-after-verify', action='store_true',
                        help='remove source files after a full content comparison; default: off')
    parser.add_argument('--drive-delete', choices=('trash', 'permanent'),
                        help='Drive prune destination (default: trash; saved with job)')
    parser.add_argument('--accept-low-space', action='store_true',
                        help='override Drive free-space check for this run only')
    parser.add_argument('--drive-docs', choices=GoogleDriveSource.DOCS_MODES,
                        help='Google Drive source only: skip lists Google Docs, Sheets and '
                             'Slides in the plan and copies none (default); export copies '
                             'docx, xlsx and pptx exports, which cannot be verified against '
                             'Drive and are reported separately. Fixed for the job')
    args = parser.parse_args()
    if args.transfers is not None and args.transfers < 1:
        parser.error('--transfers must be positive')
    if args.checkers is not None and args.checkers < 1:
        parser.error('--checkers must be positive')
    if args.max_prune_files is not None and args.max_prune_files < 0:
        parser.error('--max-prune-files must be zero or greater')
    if args.quarantine_days is not None:
        try:
            args.quarantine_days = parse_days(args.quarantine_days)
        except ValueError as exc:
            parser.error(str(exc) if 'must be' in str(exc) else
                         '--quarantine-days must be a whole number of days, 1 to 365')
    try:
        parsed_options = {key: parse_size(value) if key in ('min_size', 'max_size', 'max_prune_bytes')
                          else parse_age(value) if key in ('min_age', 'max_age') else value
                          for key in ('min_size', 'max_size', 'min_age', 'max_age',
                                      'max_prune_files', 'max_prune_bytes', 'bwlimit',
                                      'transfers', 'checkers', 'quarantine_days',
                                      'rsync_inplace', 'ssh_compress', 'drive_delete')
                          if (value := getattr(args, key)) is not None}
    except ValueError as exc:
        parser.error(str(exc))
    if (parsed_options.get('min_size') is not None and
            parsed_options.get('max_size') is not None and
            parsed_options['min_size'] > parsed_options['max_size']):
        parser.error('--min-size cannot exceed --max-size')
    if (parsed_options.get('min_age') is not None and
            parsed_options.get('max_age') is not None and
            parsed_options['min_age'] > parsed_options['max_age']):
        parser.error('--min-age cannot exceed --max-age')
    if not args.verify and (args.verify_mode != 'auto' or args.delete_source_after_verify):
        parser.error('--verify-mode and --delete-source-after-verify require --verify')
    if args.delete_source_after_verify and args.verify_mode in ('size', 'hash'):
        parser.error('--delete-source-after-verify requires full content verification')
    if args.paths:
        if len(args.paths) != 2 or args.source is not None or args.dest is not None:
            parser.error('Use exactly two positional paths, SOURCE DEST, or --source and --dest')
        args.source, args.dest = args.paths
    elif args.source is None or args.dest is None:
        parser.error('Provide SOURCE DEST or both --source and --dest')
    if args.accept_ssh_host_key and not args.dest.startswith('ssh://'):
        parser.error('--accept-ssh-host-key applies only to ssh:// destinations')
    if ((args.rsync_inplace is not None or args.ssh_compress is not None) and
            not args.dest.startswith('ssh://')):
        parser.error('--rsync-inplace and --ssh-compress apply only to ssh:// destinations')
    if args.bwlimit and not args.dest.startswith('ssh://'):
        probe = subprocess.run(['rclone', '--bwlimit', args.bwlimit, 'version'],
                               capture_output=True, text=True, check=False)
        if probe.returncode:
            parser.error(f'Invalid --bwlimit: {probe.stderr.strip()}')
    try:
        allow_flags, allow_off = adb_endpoint.parse_allow_managed(args.allow_managed)
        if args.allow_managed and not adb_endpoint.is_adb(args.source):
            raise ValueError('--allow-managed applies only to an Android phone (adb://) source')
        allowed = tuple(allow_flags)
        if adb_endpoint.is_adb(args.source):
            held = phone_job_state(args.source, args.dest, args.state_dir, args.job)
            if allow_off and held is not None:
                drop_saved_allowance(held)
            elif held is not None:
                allowed = tuple(dict.fromkeys(saved_allow_managed(held) + allowed))
        source = (source_from_location(args.source, allow_managed=allowed) if allowed else
                  source_from_location(args.source))
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    if isinstance(source, RemoteSource) and args.delete_source_after_verify:
        parser.error('--delete-source-after-verify is unavailable for remote sources')
    if (args.drive_delete or args.accept_low_space) and not drive_dest.is_drive(args.dest):
        parser.error('--drive-delete and --accept-low-space require a Drive destination')
    if args.drive_docs and not isinstance(source, GoogleDriveSource):
        parser.error('--drive-docs applies only to a Google Drive source')
    if args.verify_mode == 'hash' and (backend_type(args.dest) == 'ftp' or
                                        (isinstance(source, RemoteSource) and
                                         backend_type(source) == 'ftp')):
        parser.error('FTP has no hashes; choose --verify-mode content or size')
    if args.allow_root_dest and not Path(args.dest).is_absolute():
        parser.error('--allow-root-dest applies only to a local destination (an absolute path)')
    if Path(args.dest).is_absolute():
        args.dest = str(Path(args.dest).resolve())
    try:
        if args.job is None and args.state_dir is None:
            args.job = automatic_job_name(source, args.dest)
        state = resolve_state_dir(args.state_dir, args.job)
        excludes = resolve_exclusion_file(state, args.exclude_file)
        if args.one_file_system is None:
            binding = state / 'job.json'
            args.one_file_system = (bool(json.loads(binding.read_text()).get('one_file_system'))
                                    if binding.exists() else False)
        if isinstance(source, GoogleDriveSource):
            # The mode is fixed with the job: a rerun without the flag keeps it.
            saved_binding = state / 'job.json'
            source.docs = (args.drive_docs or
                           (json.loads(saved_binding.read_text()).get('drive_docs')
                            if saved_binding.exists() else None) or 'skip')
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    saved_options_path = state / 'options.json'
    try:
        quarantine_days = (args.quarantine_days if args.quarantine_days is not None else
                           json.loads(saved_options_path.read_text()).get('quarantine_days')
                           if saved_options_path.exists() else None)
        quarantine_location = (quarantine_root(args.dest, state.name)
                               if quarantine_days else None)
        if (quarantine_location and not isinstance(source, (DockerSource, PhoneSource)) and
                overlaps(quarantine_location, str(source))):
            raise ValueError(f'Quarantine folder {quarantine_location} overlaps the source')
    except (OSError, ValueError) as exc:
        parser.error(f'✗ {exc}')
    try:
        saved = (json.loads(saved_options_path.read_text())
                 if saved_options_path.exists() else {})
        window_removed = (args.window or '').strip().lower() == 'off'
        has_window = bool(args.window) and not window_removed
        cap_removed = (args.daily_cap or '').strip().lower() == 'off'
        has_cap = bool(args.daily_cap) and not cap_removed
        keeps_window = has_window or (bool(saved.get('window')) and not window_removed)
        keeps_cap = has_cap or (bool(saved.get('daily_cap')) and not cap_removed)
        if args.window_end and not keeps_window:
            raise ValueError('--window-end applies only with --window')
        if args.zone and not (keeps_window or keeps_cap):
            raise ValueError('--zone applies only with --window or --daily-cap')
        if has_cap and not rclone_engine(args.dest):
            raise ValueError('--daily-cap needs rclone\'s --max-transfer; an ssh:// '
                             'destination cannot enforce it')
        if keeps_window or keeps_cap:
            # A saved zone stays put when the host's zone changes; only a new
            # job, or an explicit --zone, reads it.
            zone = args.zone or saved.get('zone') or windows.host_zone()
            parsed_options['zone'] = zone
        if has_window or (keeps_window and (args.zone or args.window_end)):
            schedule = windows.parse(args.window if has_window else saved['window'], zone)
            parsed_options.update(window=schedule.text,
                                  window_end=args.window_end or saved.get('window_end') or 'soft')
        if has_cap:
            parsed_options['daily_cap'] = parse_size(args.daily_cap)
            if parsed_options['daily_cap'] < 1:
                raise ValueError('--daily-cap must be at least 1 byte; off removes it')
        chunk_removed = (args.chunk_size or '').strip().lower() == 'off'
        concurrency_removed = (args.upload_concurrency or '').strip().lower() == 'off'
        class_removed = (args.storage_class or '').strip().lower() == 'off'
        if ((args.chunk_size and not chunk_removed) or
                (args.upload_concurrency and not concurrency_removed) or
                (args.storage_class and not class_removed)):
            kind = destination_kind(args.dest)
            if kind != 's3':
                raise ValueError('--chunk-size, --upload-concurrency and --storage-class apply '
                                 'only to S3-type '
                                 f'destinations (rclone type s3, including R2); {args.dest} '
                                 f'is {kind or "of unknown type"}')
        if allow_flags:
            parsed_options['allow_managed'] = sorted(
                {*(saved.get('allow_managed') or ()), *allow_flags})
        if args.chunk_size and not chunk_removed:
            parsed_options['chunk_size'] = multipart.parse_chunk(args.chunk_size, parse_size)
        if args.upload_concurrency and not concurrency_removed:
            parsed_options['upload_concurrency'] = multipart.parse_concurrency(
                args.upload_concurrency)
        if args.storage_class and not class_removed:
            parsed_options['storage_class'] = storage_class.parse(args.storage_class)
        removed_keys = ((('allow_managed',) if allow_off else ()) +
                        (('chunk_size',) if chunk_removed else ()) +
                        (('storage_class',) if class_removed else ()) +
                        (('upload_concurrency',) if concurrency_removed else ()) +
                        (('window', 'window_end') if window_removed else ()) +
                        (('daily_cap',) if cap_removed else ()) +
                        (('zone',) if not (keeps_window or keeps_cap) else ()))
        # The memory guard judges the options this run would save, before any write.
        planned = {**{key: value for key, value in saved.items() if key not in removed_keys},
                   **parsed_options}
        if any(planned.get(key) for key in multipart.KEYS):
            effective = (1 if planned.get('daily_cap') else
                         transfer_parallelism(args.dest, planned.get('transfers'))[0])
            verdict, line, notes = multipart.assess(effective, planned, memory_available(),
                                                    accept=args.accept_memory)
            if verdict == 'refuse':
                raise ValueError(f'Multipart memory: {line}; ' + ' '.join(notes))
            memory_notes = [line, *notes]
        else:
            memory_notes = []
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if isinstance(source, PhoneSource):
        try:
            return adb_transport.run(args, source, state, excludes, planned, sys.modules[__name__])
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            parser.error(str(exc))
    if args.dest.startswith('ssh://'):
        try:
            return rsync_transport.run(args, source, state, excludes, planned, sys.modules[__name__])
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            parser.error(str(exc))
    try:
        destination_device = None
        if Path(args.dest).is_absolute():
            destination_mount, destination_device = local_destination(
                args.dest, args.dest_mount, args.allow_root_dest, state)
        else:
            destination_mount = args.dest_mount.resolve() if args.dest_mount else None
        validate_job_arguments(source, state, excludes, args.dest, args.require_mount,
                               destination_mount, args.one_file_system,
                               allow_root=args.allow_root_dest)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        parser.error(str(exc))
    on_root = destination_mount == ROOT
    docker_dest_identity = docker_binding(args.dest) if is_docker(args.dest) else None
    docker_dest_pid = docker_identity(args.dest)['pid'] if is_docker(args.dest) else None
    verification_mode = endpoint_defaults.verification_mode(
        args.verify_mode, dest=args.dest, source_remote=(isinstance(source, RemoteSource) and
            not (isinstance(source, DockerSource) and drive_dest.is_drive(args.dest))),
        local_mount=bool(destination_mount), verify=args.verify,
        delete_source=args.delete_source_after_verify)
    def destination_guard():
        if destination_mount:
            check_local_destination(args.dest, destination_mount, destination_device,
                                    allow_root=on_root)
        if docker_dest_identity is not None:
            docker_host_path(args.dest, expected=docker_dest_identity,
                             expected_pid=docker_dest_pid, allow_missing=True)
        if isinstance(source, DockerSource):
            source.rclone_path
        check_job_binding(state, source, args.dest, excludes, args.require_mount,
                          destination_mount, args.one_file_system)
    state.mkdir(parents=True, exist_ok=True)
    excludes.parent.mkdir(parents=True, exist_ok=True)
    excludes.touch(exist_ok=True)
    with (state / 'runner.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error(f'A backup runner is already active; see {state / "status.json"}')
        try:
            if recover_adoption(state):
                log(state, f'Recovered adoption of catalog revision {active_revision(state)}')
            clean_committed_proposal(state)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            parser.error(f'Cannot recover catalog adoption: {exc}')
        try:
            check_job_binding(state, source, args.dest, excludes, args.require_mount,
                              destination_mount, args.one_file_system)
            bind_job(state, source, args.dest, excludes, args.require_mount,
                     destination_mount, args.one_file_system)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            parser.error(str(exc))
        if on_root:
            log(state, f'⚠ {args.dest} is on the system disk (--allow-root-dest): '
                       'this copy is lost if that disk fails.')
        try:
            options = job_options(state, parsed_options, args.dest, remove=removed_keys)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        transfers, checkers = transfer_parallelism(
            args.dest, options.get('transfers'), options.get('checkers'))
        quarantine = (Quarantine(state, args.dest, state.name, options['quarantine_days'])
                      if options.get('quarantine_days') else None)
        schedule = windows.from_options(options)
        end_mode = options.get('window_end') or 'soft'
        waiting = {'until': None}

        cap = options.get('daily_cap')
        ledger = CapLedger(state, options['zone']) if cap else None
        copy_extra = multipart.flags(options) + storage_class.flags(options)
        drive_destination = drive_dest.is_drive(args.dest)
        if drive_destination:
            copy_extra += ['--drive-stop-on-upload-limit', '--drive-skip-shortcuts']
        def wait_upload_limit():
            drive_dest.wait_for_limit(state, clock, time.sleep, status, log)

        for note in memory_notes:
            log(state, f'Multipart memory: {note}')
        if options.get('storage_class'):
            log(state, f'Storage class: {options["storage_class"]}' +
                (f' (was {saved["storage_class"]}: objects already uploaded keep it)'
                 if saved.get('storage_class') not in (None, options['storage_class']) else ''))
            status(state, storage_class=options['storage_class'])
        elif class_removed:
            status(state, storage_class=None)

        def window_limit(phase, capped=True):
            """None without a window or cap; a RunLimit when open and under the cap;
            False after one wait.

            Outside the window, or with the day's cap used, no rclone process
            starts: the status names the next opening and the loop sleeps one
            POLL_SECONDS step. ``capped`` False (verification) ignores the cap.
            """
            extra = copy_extra if capped else []
            capped = capped and cap is not None
            if schedule is None and not capped and not extra:
                return None
            now = clock()
            cap_left = None
            if capped:
                used = ledger.used(now)
                day_start, day_end = windows.local_day(now, options['zone'])
                spent = cap_spent_day() == (day_start, cap)
                cap_left = 0 if spent else cap - used
                status(state, cap_used_today=used, cap_day_start_epoch=day_start,
                       cap_resets_epoch=day_end, **({} if spent else {'cap_note': None}))
            if (schedule is None or schedule.is_open(now)) and (cap_left is None or cap_left > 0):
                if waiting['until'] is not None:
                    waiting['until'] = None
                    status(state, next_open=None, next_open_epoch=None, waiting_phase=None,
                           cap_note=None)
                    log(state, f'{phase}: run window open and cap free; transfers resume'
                        if capped else f'{phase}: run window open; transfers resume')
                return RunLimit(now + schedule.time_left(now) if schedule else None,
                                end_mode, cap_left=cap_left, extra=extra)
            if cap_left is not None and cap_left <= 0:
                wait_for_window(phase, 'the daily cap is used; no rclone process starts',
                                now, cap_hit=True)
            else:
                wait_for_window(phase, 'outside the run window; no rclone process starts', now)
            time.sleep(POLL_SECONDS)
            return False

        def cap_spent_day():
            """(day, cap) of the last exit 8. Only the same cap on the same local day
            stays spent; a raised or lowered cap applies at the next poll."""
            try:
                saved = json.loads((state / 'status.json').read_text())
            except (OSError, ValueError):
                return None
            return saved.get('cap_reached_day'), saved.get('cap_reached_cap')

        def cap_reached(phase):
            """Exit 8: the cap holds for the rest of the local day, even with room
            left, because cautious refused the next file."""
            now = clock()
            day_start = windows.local_day(now, options['zone'])[0]
            used = ledger.used(now)
            note = 'the next file does not fit the daily cap' if used == 0 else None
            status(state, cap_reached_day=day_start, cap_reached_cap=cap, cap_used_today=used,
                   cap_note=note)
            if note:
                log(state, f'{phase}: {note} ({cap:,} bytes); nothing transferred today')
            wait_for_window(phase, 'daily cap reached', now, cap_hit=True)

        def wait_for_window(phase, reason, now=None, cap_hit=False):
            now = clock() if now is None else now
            if cap_hit:
                opens = windows.resume_after_cap(now, options['zone'], schedule)
                state_name = 'cap_reached'
            else:
                opens = schedule.next_open(now)
                state_name = 'waiting_for_window'
            status(state, phase=state_name, waiting_phase=phase,
                   next_open=windows.utc_iso(opens), next_open_epoch=opens)
            if waiting['until'] == opens:
                return
            waiting['until'] = opens
            log(state, f'{phase}: {reason}; phase {state_name}; relaunch suppressed '
                f'until {windows.utc_iso(opens)} '
                f'({windows.local_text(opens, options["zone"])})')
        if (is_remote(args.dest) or is_docker(args.dest)) and backend_type(args.dest) != 's3':
            created = subprocess.run(['rclone', 'mkdir', transfer_path(args.dest)],
                                     stdin=subprocess.DEVNULL, capture_output=True,
                                     timeout=60, check=False)
            if created.returncode:
                parser.error('Cannot create or access dedicated destination directory: ' +
                             created.stderr.decode('utf-8', 'replace').strip()[:300])
        filters = {key: options.get(key) for key in
                   ('min_size', 'max_size', 'min_age', 'max_age', 'reference_time')}
        if (state / 'source-deletion.json').exists():
            try:
                removed = resume_source_deletion(state, source, args.dest, excludes,
                                                 destination_guard)
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                parser.error(str(exc))
            log(state, f'Verified source deletion complete; {removed} files removed on this run')
            return 0
        source_mount = infer_source_mount(source) if args.require_mount else None
        source_device = source_mount.stat().st_dev if source_mount else None
        status(state, source=str(source), destination=args.dest,
               exclusion_file=str(excludes), phase='starting', pid=os.getpid(),
               catalog_revision=active_revision(state),
               require_mount=args.require_mount,
               source_mount=str(source_mount) if source_mount else None,
               source_mount_device=source_device,
               one_file_system=args.one_file_system, allow_root_dest=on_root,
               transfers=transfers, checkers=checkers,
               bwlimit=options.get('bwlimit'), selection_filters=filters,
               max_prune_files=options.get('max_prune_files'),
               max_prune_bytes=options.get('max_prune_bytes'),
               quarantine_days=options.get('quarantine_days'),
               quarantine_root=quarantine.root if quarantine else None,
               window=options.get('window'), window_end=options.get('window_end'),
               zone=options.get('zone'), next_open=None, next_open_epoch=None,
               waiting_phase=None, window_closing=None,
               daily_cap=options.get('daily_cap'),
               transfers_override=1 if options.get('daily_cap') else None,
               **({} if options.get('daily_cap') else
                  {'cap_reached_day': None, 'cap_reached_cap': None, 'cap_note': None}),
               verification_mode=verification_mode,
               delete_source_after_verify=args.delete_source_after_verify,
               attribute_refresh_files=None,
               included_files=None, included_bytes=None, excluded_files=None,
               excluded_bytes=None, pending_exclusion_version=None)
        if drive_destination:
            drive_dest.wait_for_limit(state, clock, time.sleep, status, log, newly_failed=False)
        catalog = load_catalog(source, state, excludes,
                               one_file_system=args.one_file_system, filters=filters)
        originals = [original_path(name, source) for name in catalog]
        track_attributes = not isinstance(source, RemoteSource) or isinstance(source, DockerSource)
        unsized = source.unsized_paths() if isinstance(source, RemoteSource) else set()
        if isinstance(source, GoogleDriveSource):
            summary = source.omitted_summary()
            status(state, drive_docs=source.docs, source_omitted=summary or None,
                   drive_exports={'total': len(unsized), 'present': None} if unsized else None)
            listed = len(source.inventory) + sum(item['files'] for item in source.omitted.values())
            log(state, f'Remote source inventory: {listed:,} objects')
            if unsized:
                log(state, f'Google documents: {len(unsized):,} will be exported (docx, xlsx, pptx)')
            for kind, counts in summary.items():
                log(state, f'Skipped at source: {counts["files"]:,} files, {kind} '
                    f'({counts["names"]:,} names)')
        if drive_destination:
            try:
                rows = drive_dest.guard_duplicates(args.dest)
                _, space_rules = prepared_rules(excludes, source)
                selected = [(virtual, name, (source / name).lstat().st_size)
                            for virtual, name in zip(catalog, originals)
                            if not selection_reason(name, space_rules, source, filters)]
                required = drive_dest.selected_estimate(source, selected, rows)
                free = drive_dest.check_space(args.dest, required, args.accept_low_space)
                status(state, drive_free_bytes=free, drive_required_bytes=required,
                       drive_delete=options.get('drive_delete', 'trash'))
            except drive_dest.StoragePaused as exc:
                status(state, phase='drive_preflight_paused', error=str(exc))
                log(state, str(exc))
                return 3
            except drive_dest.DuplicatesPaused as exc:
                status(state, phase='duplicates_paused', error=str(exc))
                log(state, str(exc))
                return 3
            except (ValueError, RuntimeError, OSError) as exc:
                status(state, phase='drive_preflight_paused', error=str(exc))
                log(state, str(exc))
                return 3
        directory_before = {}
        changed_directory_keys = set()
        status(state, phase='fidelity_preflight')
        try:
            fidelity_raw, fidelity_rules = prepared_rules(excludes, source)
            selected = [name for name in originals
                        if not selection_reason(name, fidelity_rules, source, filters)]
            if track_attributes:
                directory_before = attribute_state.directory_signatures(source, selected)
                saved_directories = attribute_state.saved(state, 'directory', directory_before)
                changed_directory_keys = {
                    key for key, value in directory_before.items()
                    if key in saved_directories and saved_directories[key] != value}
            fidelity = fidelity_report(
                source, selected, transfer_path(args.dest),
                excluded=lambda name: is_excluded(name, fidelity_rules, source),
                destination_guard=destination_guard)
            if changed_directory_keys:
                example = os.fsdecode(sorted(changed_directory_keys)[0])
                finding = ('unverified: source directory mode, ownership, or extended '
                           f'attributes changed since the last completed copy ({example!r}); '
                           'reuploading child files cannot establish directory fidelity')
                fidelity['restore']['directory_updates'] = finding
                fidelity['blockers']['directory_updates'] = finding
            if quarantine is not None:
                findings = quarantine.probe(destination_guard)
                fidelity['restore'].update(findings)
                fidelity['blockers'].update(
                    {key: value for key, value in findings.items()
                     if value.startswith(('lost', 'unverified'))})
                for value in findings.values():
                    log(state, f'Quarantine preflight: {value}')
            if excludes.read_bytes() != fidelity_raw:
                fidelity['blockers']['selection_changed'] = (
                    'unverified: exclusion rules changed during the restore preflight; rerun')
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            fidelity = {'version': 1, 'source': str(source), 'destination': args.dest,
                        'restore': {}, 'blockers': {'preflight': f'unverified: {exc}'},
                        'accepted': False}
        hard_fail = any(key in fidelity['blockers'] for key in
                        ('preflight', 'roundtrip', 'cleanup', 'selection_changed',
                         'quarantine'))
        fidelity['probe_error'] = hard_fail
        fidelity['accepted'] = bool(fidelity['blockers'] and args.accept_fidelity_loss and
                                    not hard_fail)
        atomic_json(state / 'fidelity-report.json', fidelity)
        if fidelity['blockers']:
            print('Filesystem fidelity preflight found restore risks:', file=sys.stderr)
            for attribute, finding in fidelity['blockers'].items():
                print(f'  {attribute}: {finding}', file=sys.stderr)
            print(f'Report: {state / "fidelity-report.json"}', file=sys.stderr)
            if not fidelity['accepted']:
                if hard_fail:
                    print('Backup paused before copy or prune. Resolve the probe or selection '
                          'error and rerun.', file=sys.stderr)
                else:
                    print('Backup paused before copy or prune. Review the report, then rerun '
                          'with --accept-fidelity-loss to proceed.', file=sys.stderr)
                status(state, phase='fidelity_paused', fidelity_report=str(state / 'fidelity-report.json'),
                       error='Restore fidelity loss or uncertainty requires explicit override')
                return 3
            log(state, 'Filesystem fidelity loss or uncertainty accepted for this run')
        else:
            log(state, 'Filesystem fidelity preflight passed')
        for finding in fidelity['restore'].values():
            if finding.startswith('not applicable'):
                log(state, 'Fidelity note: ' + finding.split(': ', 1)[1])
        status(state, fidelity_report=str(state / 'fidelity-report.json'),
               fidelity_accepted=fidelity['accepted'])
        total = len(catalog)
        cursor_path = state / 'cursor.txt'
        try:
            index = int(cursor_path.read_text()) if cursor_path.exists() else 0
        except ValueError:
            index = 0
        if index < 0 or index > total:
            index = 0
        pruned_version_path = state / 'pruned-exclusion-version.txt'
        pruned_version = (pruned_version_path.read_text().strip()
                          if pruned_version_path.exists() else None)
        common = ['rclone', '--links', '--metadata', '--use-json-log', '--stats', '10s',
                  '--stats-file-name-length', '0', '--log-level', 'INFO',
                  '--transfers', str(transfers), '--checkers', str(checkers)]
        if drive_destination:
            common += ['--drive-skip-shortcuts', '--server-side-across-configs=false']
        if args.one_file_system:
            common.append('--one-file-system')
        common.extend(source_flags(source))
        if options.get('bwlimit'):
            common.extend(['--bwlimit', options['bwlimit']])
        drive_batch_checked = False
        log(state, f'Batch catalog: {total} paths; resuming at {index}')
        while True:
            try:
                if args.require_mount:
                    check_source_mount(source, source_mount,
                                       source_device)
                if not source.is_dir():
                    raise RuntimeError(f'Source directory disappeared: {source}')
                if destination_guard:
                    destination_guard()
                raw, rules = prepared_rules(excludes, source)
                current_version = version(raw)
                if current_version != pruned_version:
                    excluded = [name for name, original in zip(catalog, originals)
                                if selection_reason(original, rules, source, filters)]
                    write_list(state / 'prune-now.nul', excluded)
                    status(state, phase='prune_new_exclusions', catalog_index=index,
                           catalog_total=total, excluded_files=len(excluded),
                           exclusion_rules=len(rules),
                           pending_exclusion_version=None,
                           applied_exclusion_version=current_version)
                    log(state, f'Pruning remote copies of {len(excluded)} excluded catalog paths before next batch')
                    if excluded:
                        result = run_prune(state, 'prune_new_exclusions', common,
                                           transfer_path(args.dest), state / 'prune-now.nul',
                                           current_version, options, excludes, raw,
                                           destination_guard, quarantine)
                        if result == 'changed':
                            continue
                        if result == 'failed':
                            status(state, phase='retrying_prune')
                            log(state, 'Remote exclusion pruning failed; retrying in 60 seconds')
                            time.sleep(60)
                            continue
                    save_pruned_version(state, current_version)
                    pruned_version = current_version
                    status(state, pruned_exclusion_version=pruned_version)
                    log(state, 'Remote exclusion pruning complete; resuming copy batches')
                if index < total:
                    end = min(index + BATCH_SIZE, total)
                    names = [catalog[position] for position in range(index, end)
                             if not selection_reason(originals[position], rules, source, filters)]
                    limit = window_limit('copy_batches') if names else None
                    if limit is False:
                        continue
                    status(state, phase='copy_batches', catalog_index=index,
                           catalog_total=total, active_batch_files=len(names),
                           exclusion_rules=len(rules), applied_exclusion_version=version(raw),
                           pending_exclusion_version=None, batch_started=stamp())
                    if names:
                        if drive_destination and not drive_batch_checked:
                            drive_dest.guard_duplicates(args.dest)
                            drive_batch_checked = True
                        active_names = [originals[position] for position in range(index, end)
                                        if not selection_reason(originals[position], rules, source, filters)]
                        if track_attributes:
                            result = run_attribute_batch(
                                state, common, source, args.dest,
                                list(zip(names, active_names)), excludes, raw,
                                destination_guard, quarantine, limit)
                        else:
                            write_list(state / 'batch.nul', names)
                            held_flags, quarantine_run = [], None
                            if quarantine is not None:
                                run = quarantine.next_run()
                                held_flags = quarantine.copy_flags(run)
                                quarantine_run = (quarantine, run)
                            if limit is not None:
                                held_flags = held_flags + limit.flags()
                            result = run_batch(state, common + ['copy', '--no-traverse',
                                               *held_flags,
                                               '--files-from0', str(state / 'batch.nul'),
                                               transfer_path(source), transfer_path(args.dest)],
                                               excludes, source, active_names, raw,
                                               destination_guard, quarantine_run, limit)
                        if result != 'done':
                            drive_batch_checked = False
                        if result == 'changed':
                            continue
                        if result == 'limit':
                            wait_for_window('copy_batches', 'batch '
                                            f'{index}:{end} stopped at the window end')
                            continue
                        if result == 'cap':
                            cap_reached('copy_batches')
                            continue
                        if result == 'source_changed':
                            return pause_for_source_attributes(
                                state, fidelity,
                                'Source attributes changed during batch copy; rerun preflight')
                        if result == 'upload_limit':
                            wait_upload_limit()
                            continue
                        if result == 'done':
                            drive_dest.clear_limit(state)
                        if result == 'failed':
                            status(state, phase='retrying_batch', catalog_index=index)
                            log(state, f'Batch {index}:{end} failed; retrying in 60 seconds')
                            time.sleep(60)
                            continue
                    index = end
                    save_cursor(state, index)
                    if index % 10000 < BATCH_SIZE or index == total:
                        log(state, f'Batch progress: {index}/{total} paths processed')
                    continue

                # Outside the window, wait before the edit pause, not after it.
                if window_limit('final_copy') is False:
                    continue
                # Wait for a short pause in edits before reconciling all files.
                raw = excludes.read_bytes()
                quiet_started = time.time()
                log(state, f'Waiting {QUIET_POLLS * POLL_SECONDS:g} s for exclusion-file edits '
                           'to settle before the final copy')
                status(state, phase='waiting_for_exclusion_edits', catalog_index=total,
                       catalog_total=total, applied_exclusion_version=version(raw),
                       quiet_started_epoch=quiet_started,
                       quiet_deadline_epoch=quiet_started + QUIET_POLLS * POLL_SECONDS)
                for _ in range(QUIET_POLLS):
                    time.sleep(POLL_SECONDS)
                    if excludes.read_bytes() != raw:
                        break
                if excludes.read_bytes() != raw:
                    continue
                raw, rules = prepared_rules(excludes, source)
                included = [name for name, original in zip(catalog, originals)
                            if not selection_reason(original, rules, source, filters)]
                excluded = [name for name, original in zip(catalog, originals)
                            if selection_reason(original, rules, source, filters)]
                write_list(state / 'include.nul', included)
                write_list(state / 'exclude.nul', excluded)
                limit = window_limit('final_copy')
                if limit is False:
                    continue
                status(state, phase='final_copy', included_files=len(included),
                       excluded_files=len(excluded), exclusion_rules=len(rules),
                       applied_exclusion_version=version(raw))
                included_set = set(included)
                included_pairs = [(name, original) for name, original in zip(catalog, originals)
                                  if name in included_set]
                if drive_destination:
                    drive_dest.guard_duplicates(args.dest)
                if track_attributes:
                    result, copied_signatures = run_attribute_final(
                        state, common, source, args.dest, included_pairs, excludes,
                        raw, destination_guard, quarantine, limit)
                else:
                    result = run_selected_phase(
                        state, 'final_copy', common, 'copy', [], state / 'include.nul',
                        [transfer_path(source), transfer_path(args.dest)], excludes, raw,
                        destination_guard, quarantine, limit=limit)
                if result == 'changed':
                    continue
                if result == 'limit':
                    wait_for_window('final_copy', 'stopped at the window end')
                    continue
                if result == 'cap':
                    cap_reached('final_copy')
                    continue
                if result == 'source_changed':
                    return pause_for_source_attributes(
                        state, fidelity,
                        'Source attributes changed during final copy; rerun preflight')
                if result == 'upload_limit':
                    wait_upload_limit()
                    continue
                if result == 'done':
                    drive_dest.clear_limit(state)
                if result == 'failed':
                    status(state, phase='retrying_final_copy')
                    time.sleep(60)
                    continue
                if excluded:
                    result = run_prune(state, 'prune_excluded', common,
                                       transfer_path(args.dest), state / 'exclude.nul',
                                       version(raw), options, excludes, raw,
                                       destination_guard, quarantine)
                    if result == 'changed':
                        continue
                    if result == 'failed':
                        status(state, phase='retrying_prune')
                        time.sleep(60)
                        continue
                exports = [name for name in included if name in unsized]
                if exports:
                    status(state, phase='confirm_exports')
                    missing = confirm_exports(state, transfer_path(args.dest), exports)
                    status(state, drive_exports={'total': len(exports),
                                                 'present': len(exports) - len(missing)})
                    if missing:
                        raise VerificationIncomplete(
                            f'{len(missing)} of {len(exports)} exported Google documents are '
                            f'missing or empty at the destination (first: {missing[0]}); '
                            'refusing to mark the job complete')
                    log(state, f'Exported documents: {len(exports):,} copied, 0 failed; '
                        f'{EXPORT_NOTE}')
                verified_names = [name for name in included if name not in unsized]
                if exports:
                    write_list(state / 'verify.nul', verified_names)
                verify_manifest = state / ('verify.nul' if exports else 'include.nul')
                if args.verify:
                    if drive_destination:
                        drive_dest.guard_duplicates(args.dest)
                    source_snapshot = (snapshot_source_files(source, included)
                                       if args.delete_source_after_verify else None)
                    verify_phase = {'size': 'verify_sizes', 'hash': 'verify_hashes',
                                    'content': 'verify_content'}[verification_mode]
                    limit = window_limit(verify_phase, capped=False)
                    if limit is False:
                        continue
                    status(state, phase=verify_phase,
                           verification_started=stamp(), verified_files=0)
                    check_log_offset = (state / 'rclone.log').stat().st_size
                    result = run_phase(state, verify_phase,
                                       verification_command(common, source, args.dest,
                                                            verify_manifest, mode=verification_mode),
                                       excludes, raw, destination_guard,
                                       limit=limit.by_runner() if limit else None)
                    if result == 'changed':
                        continue
                    if result == 'limit':
                        wait_for_window(verify_phase, 'stopped at the window end; '
                                        'the source is untouched')
                        continue
                    if result == 'failed':
                        status(state, phase='retrying_verification')
                        time.sleep(60)
                        continue
                    require_matching_count(state / 'rclone.log', check_log_offset,
                                           len(verified_names))
                    journal_verified_files(state, source, args.dest,
                                           verify_manifest, verify_phase)
                if excludes.read_bytes() != raw:
                    continue
                if track_attributes:
                    if attribute_state.file_signatures(source, included_pairs) != copied_signatures:
                        return pause_for_source_attributes(
                            state, fidelity,
                            'Source attributes changed during verification; rerun preflight')
                    current_directories = attribute_state.directory_signatures(
                        source, [original for _, original in included_pairs])
                    if any(current_directories.get(key) != value
                           for key, value in directory_before.items()
                           if key in current_directories):
                        return pause_for_source_attributes(
                            state, fidelity,
                            'Source directory attributes changed during this run; rerun preflight')
                    attribute_state.record(state, 'file', copied_signatures)
                    attribute_state.record(
                        state, 'directory',
                        {key: value for key, value in current_directories.items()
                         if key not in changed_directory_keys})
                if quarantine is not None:
                    status(state, phase='quarantine_purge')
                    try:
                        purged = quarantine.purge_expired(
                            state, destination_guard, log=lambda text: log(state, text))
                        status(state, quarantine_purge_error=None)
                        if purged:
                            log(state, f'Quarantine: purged {len(purged)} run folders older '
                                f'than {quarantine.days} days')
                    except (OSError, RuntimeError, ValueError,
                            subprocess.TimeoutExpired) as exc:
                        status(state, quarantine_purge_error=str(exc))
                        log(state, f'Quarantine purge skipped: {exc}')
                if args.delete_source_after_verify:
                    if any(source_identity(source / entry['path']) != entry['identity']
                           for entry in source_snapshot):
                        raise RuntimeError('Source changed during verification; refusing deletion')
                    write_deletion_journal(state, source, args.dest, version(raw),
                                           source_snapshot)
                    status(state, phase='deleting_source')
                    removed = resume_source_deletion(state, source, args.dest, excludes,
                                                     destination_guard)
                    log(state, f'Deleted {removed} verified source files')
                    return 0
                status(state, phase='complete', completed=stamp(),
                       catalog_index=total, catalog_total=total)
                log(state, 'Copy and exclusion pruning complete; verification ' +
                    ('skipped' if not args.verify else
                     'passed by full content read' if verification_mode == 'content' else
                     'passed by available hashes and sizes' if verification_mode == 'hash'
                     else 'passed by size comparison'))
                return 0
            except drive_dest.StoragePaused as exc:
                status(state, phase='drive_preflight_paused', error=str(exc))
                log(state, str(exc))
                return 3
            except drive_dest.DuplicatesPaused as exc:
                status(state, phase='duplicates_paused', error=str(exc))
                log(state, str(exc))
                return 3
            except PruneLimitExceeded as exc:
                status(state, phase='prune_paused', error=str(exc))
                log(state, str(exc))
                return 3
            except VerificationIncomplete as exc:
                status(state, phase='verification_incomplete', error=str(exc))
                log(state, str(exc))
                return 3
            except (EndpointChanged, MountChanged, DockerEndpointChanged) as exc:
                status(state, phase='error', error=str(exc))
                log(state, f'Endpoint changed: {exc}; run stopped')
                return 3
            except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
                status(state, phase='error', error=str(exc))
                log(state, f'Error: {exc}; retrying in 60 seconds')
                time.sleep(60)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('Interrupted', file=sys.stderr)
        sys.exit(130)
