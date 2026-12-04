#!/usr/bin/env python3
"""Preview a backup's source selection and provisional destination actions."""

import argparse
from array import array
import importlib.util
import json
import math
import os
from pathlib import Path
import sys
import re
import time
from remote_source import (AdbSource, GoogleDriveSource, KdeConnectSource, PhoneSource,
                           RemoteSource, saved_allow_managed, source_from_location)
import adb_endpoint
import adb_transport
import prices
import quarantine
import windows
import multipart
import storage_class
import drive_dest
import endpoint_defaults
import rsync_transport
import subprocess
import tempfile
from locations import (drive_read_only, drive_scope, drive_shared_client, is_remote,
                       remote_metadata, shared_client_lines, split_remote)


def memory_available():
    """MemAvailable in bytes or None; tests replace it to fake a host."""
    return multipart.mem_available()


SPEC = importlib.util.spec_from_file_location('live_backup', Path(__file__).with_name('backup.py'))
BACKUP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BACKUP)


def source_size(path):
    return len(os.fsencode(os.readlink(path))) if path.is_symlink() else path.stat().st_size


def preview(source, destination, exclusions, *, state=None, one_file_system=False,
            filters=None, verify=True, delete_source=False, verification_mode='auto',
            quarantine_days=None):
    """Build a read-only action preview; remote presence is deliberately unknown."""
    if state is not None:
        from catalog_revision import assert_ready
        assert_ready(state)
    if not source.is_dir():
        raise ValueError(f'Source is unavailable: {source}')
    if isinstance(source, RemoteSource):
        source.load_inventory(state)
    if exclusions.exists():
        raw, rules = BACKUP.prepared_rules(exclusions, source)
    else:
        raw, rules = b'', []
    skipped_mounts = []
    if state is not None and (state / 'all.nul').exists():
        catalog = [os.fsdecode(item) for item in
                   (state / 'all.nul').read_bytes().split(b'\0') if item]
        skipped_path = state / 'skipped-mounts.json'
        if skipped_path.exists():
            skipped_mounts = json.loads(skipped_path.read_text())
        cursor_path = state / 'cursor.txt'
        cursor = int(cursor_path.read_text()) if cursor_path.exists() else 0
        cached = array('q')
        sizes_path = state / 'scope-sizes.bin'
        if sizes_path.exists():
            cached.frombytes(sizes_path.read_bytes())
        def catalog_entries():
            for index, virtual in enumerate(catalog):
                relative = BACKUP.original_path(virtual, source)
                try:
                    yield virtual, relative, source_size(source / relative), False
                except FileNotFoundError:
                    fallback = cached[index] if index < len(cached) and cached[index] >= 0 else 0
                    yield virtual, relative, fallback, True
        entries = catalog_entries()
    else:
        cursor = 0
        entries = ((virtual, relative, size, False) for virtual, relative, size, _ in
                   BACKUP.source_entries(source, rules, one_file_system=one_file_system,
                                         skipped_mounts=skipped_mounts))
    rows = []
    largest = None  # the biggest selected file at or after the catalog cursor
    counts = {'copy_or_skip': [0, 0], 'skip_source': [0, 0],
              'missing_source': [0, 0],
              'destination_delete_candidate': [0, 0],
              'verify': [0, 0], 'source_delete_candidate': [0, 0]}
    for position, (virtual, relative, size, missing) in enumerate(entries):
        if missing:
            counts['missing_source'][0] += 1
            counts['missing_source'][1] += size
            rows.append((size, 'MISSING_SOURCE', virtual,
                         'source file absent; cached size if available'))
            continue
        reason = BACKUP.selection_reason(relative, rules, source, filters)
        action = 'skip_source' if reason else 'copy_or_skip'
        counts[action][0] += 1
        counts[action][1] += size
        if reason:
            counts['destination_delete_candidate'][0] += 1
            counts['destination_delete_candidate'][1] += size
            rows.append((size, 'DEST_QUARANTINE?', virtual,
                         f'provisional: moved to quarantine for {quarantine_days} days '
                         'if present') if quarantine_days else
                        (size, 'DEST_DELETE?', virtual,
                         'provisional: destination presence unknown'))
        else:
            if position >= cursor and (largest is None or size > largest[0]):
                largest = (size, virtual)
            if verify:
                counts['verify'][0] += 1
                counts['verify'][1] += size
                rows.append((size, 'VERIFY', virtual,
                             'after copy or remote equality check'))
            if delete_source:
                counts['source_delete_candidate'][0] += 1
                counts['source_delete_candidate'][1] += size
                rows.append((size, 'SOURCE_DELETE?', virtual,
                             'only after full verification succeeds'))
        rows.append((size, action.upper(), virtual, reason or 'remote equality unknown'))
    omitted = getattr(source, 'omitted', None) or {}
    for relative, entry in sorted(omitted.items()):
        rows.append((entry['size'], 'SKIP_SOURCE', relative, entry['reason']))
    rows.sort(key=lambda item: (-(item[0] or 0), item[2]))
    return {'source': str(source), 'destination': destination,
            'exclusion_file': str(exclusions), 'exclusion_version': BACKUP.version(raw),
            'catalog_cursor': cursor, 'catalog_total': sum(counts[key][0] for key in
            ('copy_or_skip', 'skip_source', 'missing_source')),
            'skipped_mounts': skipped_mounts, 'counts': counts, 'rows': rows,
            'verify': verify, 'delete_source': delete_source,
            'verification_mode': verification_mode if verify else 'none',
            'largest_remaining': largest,
            'source_omitted': source.omitted_summary() if isinstance(source, RemoteSource) else {},
            'excluded_sizes': [size for size, action, *_ in rows
                               if action in ('DEST_DELETE?', 'DEST_QUARANTINE?')]}


def drive_access_text(source):
    """'Google Drive, read-only', or the writable scope, from the remote's own config."""
    scope = drive_scope(source.remote_name)
    return ('Google Drive, read-only' if drive_read_only(scope) else
            f'Google Drive, scope {scope or "drive"} (can write)')


def drive_notes(result, verify_bytes):
    """The Drive lines after the counts: an empty folder, verification cost, shortcuts."""
    notes = []
    if result['counts']['copy_or_skip'][0] == 0:
        found = result['source_omitted'].get(GoogleDriveSource.DOCUMENT)
        notes.append('⚠ The source folder lists no files.' + (
            f' {found["files"]:,} Google documents were found and are not copied; '
            'pass --drive-docs export to include them.' if found else ''))
    if verify_bytes:
        notes.append(f'⚠ content verification reads the source again: about {gib(verify_bytes)} '
                     "more download from Drive. --verify-mode hash compares Drive's checksums.")
    notes.append('Shortcuts are not followed. Trashed files are not listed.')
    return notes


def omitted_lines(source_omitted, exclusions):
    """Indented breakdown of the SKIP_SOURCE line, one row per reason."""
    lines = []
    documents = source_omitted.get(GoogleDriveSource.DOCUMENT)
    if documents:
        lines.append(f'  {GoogleDriveSource.DOCUMENT_REASON}\t{documents["files"]:,} files'
                     '\t(no size or hash in Drive)')
    duplicates = source_omitted.get(GoogleDriveSource.DUPLICATE)
    if duplicates:
        lines.append(f'  duplicate name in folder\t{duplicates["files"]:,} files\t'
                     f'({duplicates["names"]:,} names; Drive allows repeats)')
    if lines and exclusions[0]:
        lines.append(f'  exclusion file\t{exclusions[0]:,} files\t'
                     f'{exclusions[1]:,} source bytes')
    return lines


def quarantine_text(days, destination, job):
    """State exactly what moves where; the off wording keeps immediate delete."""
    if not days:
        return ('off · excluded copies are deleted immediately · '
                'changed files overwrite the old copy')
    try:
        root = quarantine.quarantine_root(destination, job or '')
    except ValueError as exc:
        return f'refused: {exc}'
    return (f'{days} days at {root} · replaced versions and excluded copies are held '
            f'{days} days, then purged')


def bwlimit_rate(text):
    """Bytes per second of a fixed rclone --bwlimit, or None for off or a timetable.

    rclone reads a bare number as KiB/s and suffixes as binary units; in
    UPLOAD:DOWNLOAD form the upload half applies.
    """
    if not text:
        return None
    text = text.strip()
    if ' ' in text or ',' in text:
        return None
    text = text.split(':', 1)[0]
    match = re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)([BKMGTP]?)(?:i?B)?', text, re.I)
    if not match:
        return None
    unit = (match.group(2) or 'K').upper()
    rate = float(match.group(1)) * (1 if unit == 'B' else 1024 ** ('KMGTP'.index(unit) + 1))
    return rate or None


def gib(byte_count):
    if byte_count >= 2 ** 30:
        return f'{byte_count / 2 ** 30:,.1f} GiB'
    return f'{byte_count / 2 ** 20:,.1f} MiB'


def window_text(options, now=None):
    """The WINDOW line: the schedule, zone, end mode and whether it is open now."""
    described = windows.describe(options, now)
    state = windows.state_text(options, now)
    return described + (f' · {state}' if state else '')


def cap_text(options, largest, state=None, now=None):
    """DAILY_CAP: the cap, what today has used, the forced single transfer, and a
    warning for a file that can never fit."""
    cap = options.get('daily_cap')
    if not cap:
        return ['DAILY_CAP\toff']
    now = time.time() if now is None else now
    zone = options['zone']
    used = BACKUP.CapLedger(state, zone).used(now) if state is not None else 0
    reset = windows.local_day(now, zone)[1]
    lines = [f'DAILY_CAP\t{gib(cap)} per local day ({zone}) · used today {gib(used)} · '
             f'{gib(max(0, cap - used))} left · resets {windows.local_text(reset, zone)} '
             f'({windows.utc_iso(reset)}) · transfers 1 (daily cap; saved '
             f'{options.get("transfers")})',
             '  The cap counts completed files only: bytes of a file cut off are not counted.']
    if largest is not None and largest[0] > cap:
        lines.append(f'  ⚠ {largest[1]} ({gib(largest[0])}) is larger than the daily cap and '
                     'will not transfer')
    return lines


def multipart_text(options, *, accept=False):
    """MULTIPART: the implied upload memory against MemAvailable, with the runner's
    warning or refusal. A refusal is printed, as the quarantine one is."""
    transfers = 1 if options.get('daily_cap') else options.get('transfers')
    verdict, line, notes = multipart.assess(transfers, options, memory_available(),
                                            accept=accept)
    shown = ('set' if any(options.get(key) for key in multipart.KEYS) else
             'rclone defaults')
    return [f'MULTIPART\t{line} ({shown})', *(f'  {note}' for note in notes)]


def storage_class_text(options, destination, source, result, quarantine_days, saved_class):
    """STORAGE_CLASS: the class, and what Infrequent Access costs this job.

    A content verification reads every selected byte back, which Infrequent
    Access bills per GB; the mode is resolved as the runner resolves it.
    """
    mode = endpoint_defaults.verification_mode(
        result['verification_mode'] or 'auto', dest=destination,
        source_remote=isinstance(source, RemoteSource), verify=result['verify'],
        delete_source=result['delete_source'])
    key = prices.backend_key('s3', remote_metadata(split_remote(destination)[0])
                             if is_remote(destination) else {})
    return storage_class.plan_lines(
        options, key=key, copy_bytes=result['counts']['copy_or_skip'][1],
        read_back_bytes=result['counts']['verify'][1] if mode == 'content' else 0,
        quarantine_days=quarantine_days, delete_source=result['delete_source'],
        previous=saved_class)


def overshoot_text(options, largest):
    """How long a soft close may run past the window: largest file ÷ fixed rate."""
    if (options.get('window_end') or 'soft') == 'hard':
        return ('none (hard): running files stop at the window end and restart from the '
                'beginning in the next window; finished files are never sent again')
    if largest is None:
        return 'none: no selected files remain'
    size, path = largest
    rate = bwlimit_rate(options.get('bwlimit'))
    if rate is None:
        reason = ('a --bwlimit timetable has no single rate' if options.get('bwlimit') and
                  options['bwlimit'].strip().lower() != 'off'
                  else 'no fixed --bwlimit, so plan has no transfer rate')
        return (f'unknown (soft): {reason}; the largest remaining file, {path} '
                f'({gib(size)}), may finish after the window closes')
    seconds = size / rate
    late = f'{math.ceil(seconds)} s' if seconds < 60 else windows.span_text(seconds)
    return (f'about {late} after the window closes (soft): '
            f'largest remaining file {path} ({gib(size)}) ÷ --bwlimit '
            f'{rate / 2 ** 20:,.1f} MiB/s')


def gb(byte_count):
    return f'{byte_count / 1e9:,.1f} GB'


def cost_lines(days, destination, excluded_sizes, state=None, today=None):
    """What holding costs, from what plan knows before the pass.

    Excluded copies are priced as an upper bound: plan cannot see which are
    present at the destination. Replaced versions cannot be known before
    rclone compares files, so only the index's current holding is quoted.
    """
    import time
    excluded_bytes, objects = sum(excluded_sizes), len(excluded_sizes)
    requests = prices.copy_requests(excluded_sizes)
    kind = quarantine.destination_kind(destination)
    metadata = remote_metadata(split_remote(destination)[0]) if is_remote(destination) else {}
    key = prices.backend_key(kind, metadata)
    today = time.time() if today is None else today
    purge_date = time.strftime('%Y-%m-%d', time.gmtime(today + days * 86400))
    gb_months = excluded_bytes / 1e9 * days / 30
    held = quarantine.summary(state) if state is not None else None
    replaced = held['replaced'] if held else (0, 0)
    replaced_line = ('  replaced versions\tnot known before the pass; they add storage in '
                     'proportion to churn' +
                     (f' (held now: {replaced[0]:,} objects · {gb(replaced[1])})'
                      if replaced[0] else ''))
    multipart = sum(1 for size in excluded_sizes if size > prices.COPY_CUTOFF)
    if key is None:
        where = 'a local destination' if kind == 'local' else (
            f'this {kind or "unknown"} backend' + (
                f' in {metadata.get("region")}' if metadata.get('region') else ''))
        return [f'COST\tprice unknown for {where}: it is not in the price table, so this '
                'is unpriced, not a sign of high cost',
                f'  storage\tup to {gb(excluded_bytes)} of excluded copies held {days} days '
                f'= {gb_months:,.1f} GB-months',
                f'  copies\tup to {objects:,} objects',
                replaced_line,
                f'  Held objects are purged {purge_date}.']
    price = prices.TABLE[key]
    cost = prices.estimate(excluded_bytes, requests, days, key)
    lines = [f'COST\t{price["label"]} · prices dated {prices.PRICES_DATED}',
             f'  storage\tup to {gb(excluded_bytes)} held {days} days = '
             f'{gb_months:,.1f} GB-months × ${price["storage"]}\t'
             f'{prices.dollars(cost["storage"])}',
             f'  requests\tup to {requests:,} server-side copies × {price["request_text"]}\t'
             f'{prices.dollars(cost["requests"])}',
             f'  deletes\t{price["deletes"]}',
             f'  extra for this pass\tup to {prices.dollars(cost["total"])}\t'
             'immediate delete: $0.00']
    if multipart:
        lines.append(f'  {multipart:,} objects above {prices.COPY_CUTOFF / 2 ** 30:.3f} GiB are '
                     'copied in parts; the request count includes one per part')
    lines.append(replaced_line)
    lines.append(f'  {price["note"]} Excluded copies are counted as if all are at the '
                 f'destination. Held objects are purged {purge_date}.')
    return lines


def quarantine_moves(days, counts):
    """The what-moves-where lines of the plan mockup, without the cost lines."""
    excluded = counts['destination_delete_candidate']
    return [f'  replace changed → quarantine\tprevious versions held {days} days',
            f'  excluded → quarantine\t{excluded[0]:,} files\t{excluded[1]:,} source bytes'
            '\twithout quarantine: deleted immediately',
            '  other objects under the destination prefix\tnot touched: '
            'never mirrored, never moved']


def allow_managed_lines(source, allowed):
    """One line per --allow-managed serial: the override in force, or why it is unused."""
    managed = adb_endpoint.coordinator_lookup()['devices']
    for serial in allowed:
        if serial == source.serial and serial in managed:
            detail = (f'{serial} is managed by the device coordinator '
                      f'({adb_endpoint.coordinator_label(managed[serial])}); '
                      'this job overrides that')
        elif serial == source.serial:
            detail = f'{serial} unused: the device coordinator does not list this phone'
        else:
            detail = f'{serial} unused: this job copies from {source.serial}'
        print(f'ALLOW_MANAGED\t{detail}', file=sys.stderr)


def phone_lines(source, requested, result):
    """How a phone job reads, copies and verifies; the phone is never written."""
    details = adb_endpoint.phone_details(source.serial)
    model = details.get('model') or 'Android phone'
    android = f" · Android {details['android']}" if details.get('android') else ''
    print(f'PHONE\t📱 {model} {source.serial} · adb over USB · ready{android}', file=sys.stderr)
    if requested and adb_endpoint.is_adb(requested):
        try:
            asked = requested.split('/', 3)[3] if requested.count('/') >= 3 else ''
            if '/' + asked.rstrip('/') != source.path:
                print(f'PHONE_PATH\t{source.path} (/{asked.split("/", 1)[0]} normalised)',
                      file=sys.stderr)
        except IndexError:
            pass
    selected = [(size, path) for size, action, path, _ in result['rows']
                if action == 'COPY_OR_SKIP']
    inventory = {path: {'size': size} for size, path in selected}
    count = len(list(adb_transport.batches([path for _, path in selected], inventory)))
    small = sum(1 for size, _ in selected if size < adb_endpoint.TAR_LIMIT)
    print(f'COPY\t{len(selected):,} files in {count:,} batches · {small:,} small files by '
          f'adb exec-out tar, {len(selected) - small:,} by adb pull -a', file=sys.stderr)
    print('PHONE_VERIFY\tSHA-256 on the phone (toybox sha256sum) vs SHA-256 of each copy',
          file=sys.stderr)
    print('PHONE_SOURCE\tnever modified (no --delete-source-after-verify for phones)',
          file=sys.stderr)


def kdeconnect_lines(source, result, verification_mode):
    """How a KDE Connect job reads, copies and verifies; the phone is never written."""
    details = source.details()
    model = details.get('model') or 'Android phone'
    print(f'PHONE\t📱 {model} {source.device_id} · KDE Connect over Wi-Fi · mounted at '
          f'{source.mount_point}', file=sys.stderr)
    selected = [(size, path) for size, action, path, _ in result['rows']
                if action == 'COPY_OR_SKIP']
    inventory = {path: {'size': size} for size, path in selected}
    count = len(list(adb_transport.batches([path for _, path in selected], inventory)))
    print(f'COPY\t{len(selected):,} files in {count:,} batches · read through KDE Connect\'s '
          'SFTP mount (about 3 MB/s over Wi-Fi)', file=sys.stderr)
    print('PHONE_VERIFY\tSHA-256 of the bytes read through the mount vs SHA-256 of each copy'
          + (' · content: each file is read through the mount twice'
             if verification_mode == 'content' else ''), file=sys.stderr)
    print('PHONE_SOURCE\tnever modified (no --delete-source-after-verify for phones)',
          file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(prog='erawan backup plan', description=__doc__)
    parser.add_argument('paths', nargs='*', metavar='PATH', help='SOURCE DEST for a new job')
    parser.add_argument('--source', help='local directory, configured rclone remote, '
                        'docker://CONTAINER/path, adb://SERIAL/path (Android phone over USB), '
                        'or kdeconnect://DEVICE/path (Android phone over Wi-Fi through KDE '
                        'Connect, DEVICE its KDE Connect name or id)')
    parser.add_argument('--dest')
    parser.add_argument('--job')
    parser.add_argument('--state-dir', type=Path)
    parser.add_argument('--exclude-file', type=Path)
    parser.add_argument('--one-file-system', action='store_true')
    parser.add_argument('--min-size')
    parser.add_argument('--max-size')
    parser.add_argument('--min-age')
    parser.add_argument('--max-age')
    parser.add_argument('--no-verify', action='store_true')
    parser.add_argument('--verify-mode', choices=('auto', 'size', 'hash', 'content'))
    parser.add_argument('--delete-source-after-verify', action=argparse.BooleanOptionalAction,
                        default=None)
    parser.add_argument('--drive-delete', choices=('trash', 'permanent'))
    parser.add_argument('--accept-low-space', action='store_true')
    parser.add_argument('--drive-docs', choices=GoogleDriveSource.DOCS_MODES,
                        help='Google Drive source: skip (default) or export Google Docs, '
                             'Sheets and Slides')
    parser.add_argument('--quarantine-days', type=int, metavar='N',
                        help='preview holding replaced versions for N days; default off')
    parser.add_argument('--window', help='preview a run window, for example 22:00-07:00')
    parser.add_argument('--window-end', choices=windows.END_MODES,
                        help='preview a soft or hard window end (default soft)')
    parser.add_argument('--zone', help='time zone for --window (default: the job\'s, '
                                       'else this host\'s)')
    parser.add_argument('--bwlimit', help='preview a bandwidth limit for the overshoot estimate')
    parser.add_argument('--rsync-inplace', action=argparse.BooleanOptionalAction, default=None,
                        help='preview direct SSH destination writes (default off)')
    parser.add_argument('--ssh-compress', choices=('off', 'zstd', 'lz4'),
                        help='preview rsync compression over SSH (default off)')
    parser.add_argument('--daily-cap', metavar='SIZE',
                        help='preview a daily cap, for example 50GiB; off for none')
    parser.add_argument('--chunk-size', metavar='SIZE',
                        help='preview an S3 multipart chunk size; off for rclone\'s default')
    parser.add_argument('--upload-concurrency', metavar='N',
                        help='preview S3 parts uploaded at once; off for rclone\'s default')
    parser.add_argument('--storage-class', metavar='CLASS',
                        help='preview an S3 storage class, STANDARD or STANDARD_IA, with the '
                             'Infrequent Access warnings; off for the remote\'s default')
    parser.add_argument('--allow-managed', action='append', metavar='SERIAL',
                        help='adb:// sources only: preview letting this job use the phone with '
                             'exactly this serial although the device coordinator manages it; '
                             'repeat for more phones; off drops the job\'s saved list')
    parser.add_argument('--allow-root-dest', action='store_true',
                        help='preview a local DEST on the system disk (the root filesystem), '
                             'as backup run --allow-root-dest allows it; prints ALLOW_ROOT_DEST')
    parser.add_argument('--accept-memory', action='store_true',
                        help='preview a run that accepts multipart memory above a quarter '
                             'of MemAvailable')
    parser.add_argument('--limit', type=int, default=50, help='show N largest files (default 50; 0 for all)')
    args = parser.parse_args()
    if args.limit < 0:
        parser.error('--limit must be zero or greater')
    if args.quarantine_days is not None:
        try:
            quarantine.parse_days(args.quarantine_days)
        except ValueError as exc:
            parser.error(str(exc))
    if args.no_verify and args.delete_source_after_verify:
        parser.error('source deletion requires verification')
    if args.no_verify and args.verify_mode:
        parser.error('--verify-mode requires verification')
    if args.paths and (len(args.paths) != 2 or args.source or args.dest):
        parser.error('Provide exactly SOURCE DEST, or --source and --dest')
    if args.paths:
        args.source, args.dest = args.paths
    try:
        state = None
        allow_flags, allow_off = adb_endpoint.parse_allow_managed(args.allow_managed)
        allowed = allow_flags
        if args.source is None and args.dest is None:
            state = BACKUP.resolve_state_dir(args.state_dir, args.job, auto_select=True)
            binding = json.loads((state / 'job.json').read_text())
            status_path = state / 'status.json'
            status = json.loads(status_path.read_text()) if status_path.exists() else {}
            allowed = list(dict.fromkeys(
                ([] if allow_off else list(saved_allow_managed(state))) + allow_flags))
            source = source_from_location(binding['source'],
                                          drive_docs=args.drive_docs or binding.get('drive_docs'),
                                          allow_managed=allowed)
            destination = binding['destination']
            exclusions = Path(binding['exclusion_file'])
            options_path = state / 'options.json'
            options = json.loads(options_path.read_text()) if options_path.exists() else {}
            filters = {key: options.get(key) for key in
                       ('min_size', 'max_size', 'min_age', 'max_age')}
            filters['reference_time'] = options.get('reference_time', time.time())
            one_file_system = binding.get('one_file_system', False)
            verify = status.get('verification_mode') != 'none'
            delete_source = status.get('delete_source_after_verify', False)
            verification_mode = status.get('verification_mode', 'auto')
            quarantine_days = options.get('quarantine_days')
            job = state.name
            window_options = {key: options[key] for key in
                              ('window', 'zone', 'window_end', 'bwlimit', 'daily_cap',
                               'transfers', 'chunk_size', 'upload_concurrency',
                               'storage_class', 'rsync_inplace', 'ssh_compress', 'drive_delete', 'checkers')
                              if options.get(key) is not None}
        elif args.source is not None and args.dest is not None:
            source = source_from_location(args.source, drive_docs=args.drive_docs,
                                          allow_managed=allowed)
            destination = args.dest
            exclusions = args.exclude_file.expanduser().resolve() if args.exclude_file else Path('/dev/null')
            filters = {key: (BACKUP.parse_size(value) if key.endswith('size') else
                             BACKUP.parse_age(value)) if value is not None else None
                       for key in ('min_size', 'max_size', 'min_age', 'max_age')
                       for value in [getattr(args, key)]}
            filters['reference_time'] = time.time()
            one_file_system = args.one_file_system
            verify = not args.no_verify
            delete_source = bool(args.delete_source_after_verify)
            verification_mode = args.verify_mode or 'auto'
            quarantine_days = None
            # A named job is the new job's own name, as for `backup run`; it never
            # selects saved state, so other jobs on this pair cannot change the preview.
            job = (BACKUP.resolve_state_dir(args.state_dir, args.job).name
                   if args.job is not None or args.state_dir is not None
                   else BACKUP.automatic_job_name(source, destination))
            window_options = {}
        else:
            parser.error('Choose an existing --job/--state-dir, or provide SOURCE DEST')
        if args.drive_docs and not isinstance(source, GoogleDriveSource):
            parser.error('--drive-docs applies only to a Google Drive source')
        if args.allow_managed and not isinstance(source, AdbSource):
            parser.error('--allow-managed applies only to an Android phone (adb://) source')
        if args.allow_root_dest and not Path(destination).is_absolute():
            parser.error('--allow-root-dest applies only to a local destination (an absolute path)')
        # The job's own state, read only for what its job.json records about the
        # system disk; a SOURCE DEST preview never reads other jobs.
        root_state = state if state is not None else BACKUP.resolve_state_dir(
            args.state_dir, None if args.state_dir is not None else job)
        if args.no_verify:
            verify = False
        elif args.verify_mode:
            verify = True
        if args.delete_source_after_verify is not None:
            delete_source = args.delete_source_after_verify
        if args.verify_mode:
            verification_mode = args.verify_mode
        if args.quarantine_days is not None:
            quarantine_days = args.quarantine_days
        for key in ('window', 'zone', 'window_end', 'bwlimit', 'rsync_inplace', 'ssh_compress'):
            if getattr(args, key) is not None:
                window_options[key] = getattr(args, key)
        if (window_options.get('window') or '').strip().lower() == 'off':
            window_options.pop('window')
        if args.daily_cap is not None:
            window_options.pop('daily_cap', None)
            if args.daily_cap.strip().lower() != 'off':
                window_options['daily_cap'] = BACKUP.parse_size(args.daily_cap)
                if window_options['daily_cap'] < 1:
                    parser.error('--daily-cap must be at least 1 byte; off removes it')
        if args.window_end and not window_options.get('window'):
            parser.error('--window-end applies only with --window')
        if window_options.get('window') or window_options.get('daily_cap'):
            window_options['zone'] = window_options.get('zone') or windows.host_zone()
        elif args.zone:
            parser.error('--zone applies only with --window or --daily-cap')
        if window_options.get('window'):
            window_options['window'] = windows.parse(window_options['window'],
                                                     window_options['zone']).text
        window_options.setdefault('transfers', BACKUP.transfer_parallelism(destination)[0])
        for key, parse in (('chunk_size', lambda text: multipart.parse_chunk(
                                text, BACKUP.parse_size)),
                           ('upload_concurrency', multipart.parse_concurrency)):
            value = getattr(args, key)
            if value is None:
                continue
            window_options.pop(key, None)
            if value.strip().lower() != 'off':
                try:
                    window_options[key] = parse(value)
                except ValueError as exc:
                    parser.error(str(exc))
        saved_class = window_options.get('storage_class')
        if args.storage_class is not None:
            window_options.pop('storage_class', None)
            if args.storage_class.strip().lower() != 'off':
                try:
                    window_options['storage_class'] = storage_class.parse(args.storage_class)
                except ValueError as exc:
                    parser.error(str(exc))
        kind = quarantine.destination_kind(destination)
        if (any(window_options.get(key) for key in multipart.KEYS + storage_class.KEYS) and
                kind != 's3'):
            parser.error('--chunk-size, --upload-concurrency and --storage-class apply only to '
                         f'S3-type destinations (rclone type s3, including R2); {destination} is '
                         f'{kind or "of unknown type"}')
        if delete_source and not verify:
            parser.error('source deletion requires verification')
        if delete_source and verification_mode in ('size', 'hash'):
            parser.error('source deletion requires full-content verification')
        if delete_source:
            if isinstance(source, RemoteSource):
                parser.error('source deletion is unavailable for remote sources')
            verification_mode = 'content'
        if ((args.rsync_inplace is not None or args.ssh_compress is not None) and
                not destination.startswith('ssh://')):
            parser.error('--rsync-inplace and --ssh-compress apply only to ssh:// destinations')
        if destination.startswith('ssh://'):
            rsync_transport.parse(destination)
            if not isinstance(window_options.get('rsync_inplace', False), bool):
                parser.error('Saved rsync_inplace must be a boolean')
            rsync_transport.compression_flags(window_options.get('ssh_compress', 'off'))
            if isinstance(source, RemoteSource):
                parser.error('SSH transport accepts a local source only')
            if delete_source or not verify or verification_mode not in ('auto', 'hash'):
                parser.error('SSH transport requires checksum verification and cannot delete the source')
            if quarantine_days or window_options.get('daily_cap'):
                parser.error('SSH transport does not support quarantine or the daily cap')
            if (window_options.get('window') and
                    window_options.get('window_end', 'soft') != 'hard'):
                parser.error('SSH transport currently requires --window-end hard for run windows')
            if window_options.get('bwlimit') and any(char in window_options['bwlimit'] for char in ', '):
                parser.error('SSH transport accepts one fixed --bwlimit, not a timetable')
        if (args.drive_delete or args.accept_low_space) and not drive_dest.is_drive(destination):
            parser.error('--drive-delete and --accept-low-space require a Drive destination')
        if isinstance(source, PhoneSource):
            if not Path(destination).is_absolute():
                parser.error('An Android phone source copies to a local or mounted directory '
                             'for now; give an absolute DEST path')
            saved_identity = binding.get(source.identity_key) if state is not None else None
            if saved_identity and saved_identity != source.identity:
                parser.error(f'the phone behind {source.requested_location} changed: the job '
                             f'started with {saved_identity}, now {source.identity} is attached')
            if not verify or verification_mode == 'size':
                parser.error('An Android phone source is always verified by SHA-256 of every '
                             'file')
            verification_mode = source.verification(verification_mode)
        if drive_dest.is_drive(destination):
            issue = BACKUP.destination_error(destination)
            if issue:
                parser.error(issue)
            if state is not None and binding.get('destination_drive_folder_id') != drive_dest.folder_id(destination):
                parser.error('Destination Drive folder changed; preview stopped')
            verification_mode = endpoint_defaults.verification_mode(
                verification_mode or 'auto', dest=destination,
                source_remote=isinstance(source, RemoteSource) and not BACKUP.is_docker(str(source)),
                verify=verify, delete_source=delete_source)
        result = preview(source, destination, exclusions, state=state,
                         one_file_system=one_file_system, filters=filters,
                         verify=verify, delete_source=delete_source,
                         verification_mode=verification_mode,
                         quarantine_days=quarantine_days)
    except (OSError, KeyError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    drive = isinstance(source, GoogleDriveSource)
    print(f'SOURCE\t{result["source"]}' + (f' ({drive_access_text(source)})' if drive else ''),
          file=sys.stderr)
    print(f'DEST\t{result["destination"]}', file=sys.stderr)
    if Path(destination).is_absolute():
        detail = BACKUP.root_dest_report(destination, args.allow_root_dest, root_state)
        if detail:
            print(f'ALLOW_ROOT_DEST\t{detail}', file=sys.stderr)
    if isinstance(source, AdbSource):
        phone_lines(source, args.source, result)
        allow_managed_lines(source, allowed)
    elif isinstance(source, KdeConnectSource):
        kdeconnect_lines(source, result, verification_mode)
    if drive_dest.is_drive(destination):
        try:
            rows = drive_dest.preview_inventory(destination)
            selected = [(path, BACKUP.original_path(path, source), size)
                        for size, action, path, _ in result['rows'] if action == 'COPY_OR_SKIP']
            required = drive_dest.selected_estimate(source, selected, rows)
            if rows and state is None:
                print('DRIVE_EXISTING\tExisting files are present; Erawan ownership is not established. '
                      'Use a dedicated destination without concurrent writers.', file=sys.stderr)
        except (OSError, RuntimeError, ValueError) as exc:
            parser.error(str(exc))
        mode = args.drive_delete or window_options.get('drive_delete', 'trash')
        print(f'DRIVE_DELETE\t' + ('moved to Drive trash' if mode == 'trash' else 'permanently deleted'), file=sys.stderr)
        transfers, checkers = BACKUP.transfer_parallelism(destination, window_options.get('transfers'),
                                                         window_options.get('checkers'))
        print(f'DRIVE_DEFAULTS\t{transfers} transfers, {checkers} checkers; folder ID bound on first run', file=sys.stderr)
        days = max(1, math.ceil(required / (750 * 1024**3)))
        print(f'DRIVE_UPLOAD_LIMIT\tapproximately 750 GiB/day; at least {days} {"day" if days == 1 else "days"} at that ceiling. '
              'Use --daily-cap to budget; uploads wait with 1, 2, 4, 6 hour retry backoff.', file=sys.stderr)
        print('DRIVE_FIDELITY\tRun pauses for restore review unless --accept-fidelity-loss is given. '
              'Trash and retained revisions can consume storage.', file=sys.stderr)
        try:
            free = drive_dest.free_bytes(destination)
            print(f'DRIVE_SPACE\tfree: {free if free is not None else "unknown"}; '
                  f'conservative copy estimate: {required}', file=sys.stderr)
            if free is not None and free < required and not args.accept_low_space:
                parser.error('Insufficient Drive space; --accept-low-space overrides this preview only')
        except (RuntimeError, ValueError) as exc:
            parser.error(str(exc))

    print(f'EXCLUSIONS\t{result["exclusion_file"]} (version {result["exclusion_version"]})',
          file=sys.stderr)
    print(f'CATALOG\t{result["catalog_cursor"]:,}/{result["catalog_total"]:,} cursor',
          file=sys.stderr)
    print(f'VERIFICATION_MODE\t{result["verification_mode"]}', file=sys.stderr)
    quarantine_line = quarantine_text(quarantine_days, destination, job)
    print(f'QUARANTINE\t{quarantine_line}', file=sys.stderr)
    held = quarantine_days and not quarantine_line.startswith('refused')
    if held:
        for line in quarantine_moves(quarantine_days, result['counts']):
            print(line, file=sys.stderr)
        for line in cost_lines(quarantine_days, destination, result['excluded_sizes'], state):
            print(line, file=sys.stderr)
    print(f'WINDOW\t{window_text(window_options)}', file=sys.stderr)
    for line in cap_text(window_options, result['largest_remaining'], state):
        print(line, file=sys.stderr)
    if quarantine.destination_kind(destination) == 's3':
        for line in multipart_text(window_options, accept=args.accept_memory):
            print(line, file=sys.stderr)
        for line in storage_class_text(window_options, destination, source, result,
                                       quarantine_days, saved_class):
            print(line, file=sys.stderr)
    if window_options.get('window'):
        print(f'OVERSHOOT\t{overshoot_text(window_options, result["largest_remaining"])}',
              file=sys.stderr)
        if (window_options.get('window_end') or 'soft') == 'soft':
            print('  A run stopped mid-file (signal, crash) restarts that file from the '
                  'beginning; finished files are never sent again.', file=sys.stderr)
    omitted = result['source_omitted']
    omitted_files = sum(item['files'] for item in omitted.values())
    for action, (count, size) in result['counts'].items():
        if held and action == 'destination_delete_candidate':
            action = 'destination_quarantine_candidate'
        if action == 'skip_source' and omitted_files:
            unknown = omitted.get(GoogleDriveSource.DOCUMENT, {}).get('files', 0)
            print(f'SKIP_SOURCE\t{count + omitted_files:,} files\t{size:,} source bytes' +
                  (f'\tsize unknown for {unknown:,}' if unknown else ''), file=sys.stderr)
            for line in omitted_lines(omitted, (count, size)):
                print(line, file=sys.stderr)
            continue
        print(f'{action.upper()}\t{count:,} files\t{size:,} source bytes', file=sys.stderr)
    if drive:
        content = result['verify'] and result['verification_mode'] in ('auto', 'content')
        for line in drive_notes(result, result['counts']['verify'][1] if content else None):
            print(line, file=sys.stderr)
        if drive_shared_client(source.remote_name):
            warning, fix = shared_client_lines(source.remote_name)
            print(f'⚠ {warning}\n  {fix}', file=sys.stderr)
    for mount in result['skipped_mounts']:
        print(f'SKIPPED MOUNT\t{mount}', file=sys.stderr)
    if destination.startswith('ssh://'):
        print('TRANSPORT\trsync over pinned SSH; checksum verification on both peers',
              file=sys.stderr)
        inplace = window_options.get('rsync_inplace', False)
        compression = window_options.get('ssh_compress', 'off')
        print(f'SSH_WRITE_MODE\t{"in place" if inplace else "temporary file then publish"}',
              file=sys.stderr)
        print(f'SSH_COMPRESSION\t{compression} (rsync); SSH stream compression off',
              file=sys.stderr)
        if inplace:
            print('SSH_WARNING\tInterrupted updates can leave incomplete destination files; '
                  'existing hard links and symlink destination paths are refused. '
                  'Use an exclusive destination and quiescent sources.', file=sys.stderr)
        if state is None or not (state / 'known_hosts').exists():
            print('DELTA_PREVIEW\tHost key is not pinned. Run with '
                  '--accept-ssh-host-key after verifying the fingerprint.', file=sys.stderr)
        else:
            try:
                dest = rsync_transport.parse(destination)
                rsync_transport.check_peer(dest, state, compression=compression)
                raw, rules = BACKUP.prepared_rules(exclusions, source)
                with tempfile.TemporaryDirectory(prefix='erawan-rsync-plan-') as temporary:
                    manifest = Path(temporary) / 'include.nul'
                    allowed = ({BACKUP.original_path(name, source) for name in
                                BACKUP.catalog_names((state / 'all.nul').read_bytes())}
                               if (state / 'all.nul').exists() else None)
                    entries, _ = rsync_transport.selected(source, rules, filters,
                                                           one_file_system, BACKUP,
                                                           allowed)
                    rsync_transport.write_manifest(manifest, entries)
                    if inplace:
                        rsync_transport.check_inplace_targets(dest, state, manifest)
                    command = rsync_transport.command(dest, state, source, manifest,
                                                      verify=False,
                                                      bwlimit=window_options.get('bwlimit'),
                                                      inplace=inplace, compression=compression)
                    command.insert(1, '--dry-run')
                    command.insert(2, '--stats')
                    dry = subprocess.run(command, capture_output=True, text=True,
                                         timeout=180, check=False)
                if dry.returncode:
                    raise ValueError(f'rsync preview exited {dry.returncode}: {dry.stderr.strip()}')
                for line in dry.stdout.splitlines():
                    if line.startswith(('Total transferred file size:',
                                        'Number of regular files transferred:')):
                        print(f'DELTA_PREVIEW\t{line}', file=sys.stderr)
                print('DELTA_PREVIEW\tLiteral and matched bytes are unknown until rsync '
                      'actually transfers the changed blocks.', file=sys.stderr)
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                parser.error(str(exc))
        print('Destination deletions are limited to exact excluded file paths.',
              file=sys.stderr)
    elif isinstance(source, PhoneSource):
        print('Destination deletions are limited to this job\'s own verified copies of '
              'excluded files.', file=sys.stderr)
    else:
        print('Remote copy/skip equality and destination ' +
              ('quarantine' if held else 'deletion') +
              ' are provisional until rclone checks them.', file=sys.stderr)
    print('SIZE_BYTES\tACTION\tPATH\tREASON')
    shown = result['rows'] if args.limit == 0 else result['rows'][:args.limit]
    for size, action, path, reason in shown:
        safe = lambda value: value.replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
        print(f'{"-" if size is None else size}\t{action}\t{safe(path)}\t{reason}')


if __name__ == '__main__':
    main()
