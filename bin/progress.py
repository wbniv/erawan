#!/usr/bin/env python3
"""Show a backup's catalog progress and a rough copy ETA."""

import argparse
import calendar
from datetime import datetime, timedelta
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
from docker_endpoint import is_docker
from adb_endpoint import is_adb
from kdeconnect_endpoint import is_kdeconnect
import quarantine
import re
import struct
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
import windows


SCOPE_SCRIPT = Path(__file__).resolve().with_name('scope.py')
BACKUP_PATH = Path(__file__).resolve().with_name('backup.py')
BACKUP_SPEC = importlib.util.spec_from_file_location('live_backup', BACKUP_PATH)
BACKUP = importlib.util.module_from_spec(BACKUP_SPEC)
BACKUP_SPEC.loader.exec_module(BACKUP)
SCOPE_RECORD = struct.Struct('<QQ')
COPIED = re.compile(
    r'^(\d{4}/\d\d/\d\d \d\d:\d\d:\d\d) INFO\s+: (.*): Copied(?: \(.*\))?$'
)
DELETED = re.compile(
    r'^(\d{4}/\d\d/\d\d \d\d:\d\d:\d\d) INFO\s+: (.*): Deleted(?: \(.*\))?$'
)
ACTIVE_FILE = re.compile(r'^\s*\* (.*):\s*(\d+% /.*|transferring)$')
CHECKING_FILE = re.compile(r'^\s*\* (.*): checking$')
FD_POSITION = re.compile(r'^pos:\s*(\d+)$', re.MULTILINE)
ACTIVE_SPEED = re.compile(r',\s*([\d,.]+)\s+(B|KiB|MiB|GiB|TiB)/s(?:,|$)')
STATS_HEADER = re.compile(r'^(\d{4}/\d\d/\d\d \d\d:\d\d:\d\d) INFO\s+:\s*$')
TRANSFER_STAT = re.compile(r'^Transferred:\s+([\d,.]+)\s+(B|KiB|MiB|GiB|TiB)\s*/')
TRANSFER_COUNT = re.compile(r'^Transferred:\s+(\d+)\s*/\s*(\d+),')
CHECK_COUNT = re.compile(r'^Checks:\s+(\d+)\s*/\s*(\d+),')
ELAPSED_STAT = re.compile(r'^Elapsed time:\s+(?:(\d+)h)?(?:(\d+)m)?([\d.]+)s$')
BAR_WIDTH = 30
BAR_PARTS = ('', '▏', '▎', '▍', '▌', '▋', '▊', '▉')
BAR_LINE = re.compile(
    r'^(Eligible paths|Eligible bytes|✓ Verified files|↔ Content read)\s+([█▏▎▍▌▋▊▉░]{30})'
)
BAR_GRADIENTS = {
    'Eligible paths': ((41, 121, 255), (55, 213, 232)),
    'Eligible bytes': ((255, 179, 71), (46, 212, 122)),
    '✓ Verified files': ((57, 179, 232), (73, 218, 159)),
    '↔ Content read': ((159, 113, 247), (57, 205, 232)),
}
CHECK_BAR_LINE = re.compile(r'^      ⌕ (?:DEST|SOURCE)\s+\d+%  ([█▏▎▍▌▋▊▉░]{18})')
SPARK_LEVELS = '▁▂▃▄▅▆▇█'
SPARK_LINE = re.compile(r'^(?:Transfer rate  |  ↑\s+\d+%  )([▁▂▃▄▅▆▇█·]{1,30})')


def duration(seconds):
    minutes = max(0, round(seconds / 60))
    hours, minutes = divmod(minutes, 60)
    return f'{hours}h {minutes:02d}m' if hours else f'{minutes}m'


def runner_active(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    result = subprocess.run(['ps', '-p', str(pid), '-o', 'args='],
                            capture_output=True, text=True, check=False)
    return result.returncode == 0 and (
        re.search(r'(?:^|[ /])erawan\s+backup\s+run(?:\s|$)', result.stdout) is not None or
        '/bin/backup.py' in result.stdout)


def active_entry(line):
    match = ACTIVE_FILE.match(line)
    if not match:
        return None
    detail = match.group(2)
    percent = re.match(r'^(\d+)%', detail)
    speed = ACTIVE_SPEED.search(detail)
    rate = (float(speed.group(1).replace(',', '')) *
            1024 ** ('B', 'KiB', 'MiB', 'GiB', 'TiB').index(speed.group(2))
            if speed else None)
    return {'name': match.group(1), 'percent': int(percent.group(1)) if percent else 0,
            'rate': rate}


def log_lines(path, limit_bytes):
    """Read recent legacy text and current rclone JSON logs as display lines."""
    if not path.exists():
        return []
    with path.open('rb') as stream:
        stream.seek(0, 2)
        start = max(0, stream.tell() - limit_bytes)
        stream.seek(start)
        if start:
            stream.readline()
        raw_lines = stream.read().decode('utf-8', errors='replace').splitlines()
    result = []
    for line in raw_lines:
        if not line.startswith('{'):
            result.append(line)
            continue
        try:
            item = json.loads(line)
            when = datetime.fromisoformat(item['time']).astimezone().strftime('%Y/%m/%d %H:%M:%S')
            message = item.get('msg', '')
        except (KeyError, TypeError, ValueError):
            result.append(line)
            continue
        if item.get('object'):
            result.append(f'{when} INFO  : {item["object"]}: {message}')
        else:
            result.append(f'{when} INFO  : ')
            result.extend(message.splitlines())
    return result


def recent_files(log_path, history_limit=5, held=frozenset()):
    """``held`` lines belong to quarantine moves, not uploads or removals."""
    lines = log_lines(log_path, 262144)
    if not lines:
        return [], [], []
    history = []
    deletions = []
    for line in reversed(lines):
        if len(history) < history_limit:
            match = COPIED.match(line)
            if match and line not in held:
                history.append((match.group(1)[11:16], match.group(2)))
        if len(deletions) < history_limit:
            match = DELETED.match(line)
            if match and line not in held:
                deletions.append((match.group(1)[11:16], match.group(2)))
        if len(history) >= history_limit and len(deletions) >= history_limit:
            break
    snapshots = []
    timestamp = None
    for position, line in enumerate(lines):
        header = STATS_HEADER.match(line)
        if header:
            timestamp = datetime.strptime(header.group(1), '%Y/%m/%d %H:%M:%S')
        if timestamp is None or line.strip() != 'Transferring:':
            continue
        entries = []
        for detail in lines[position + 1:]:
            entry = active_entry(detail)
            if entry is None:
                break
            entries.append(entry)
        snapshots.append((timestamp, entries))
    active = []
    now = datetime.now()
    if snapshots and 0 <= (now - snapshots[-1][0]).total_seconds() <= 30:
        recent = [entries for when, entries in snapshots
                  if 0 <= (now - when).total_seconds() <= 120][-12:]
        for entry in snapshots[-1][1]:
            rates = [sample['rate'] for entries in recent for sample in entries
                     if sample['name'] == entry['name'] and sample['rate'] is not None]
            active.append({**entry, 'rates': rates})
    return active, history, deletions


def recent_checking(log_path):
    """Return names in rclone's latest live Checking block, if still fresh."""
    lines = log_lines(log_path, 131072)
    if not lines:
        return []
    latest = None
    timestamp = None
    for index, line in enumerate(lines):
        header = STATS_HEADER.match(line)
        if header:
            timestamp = datetime.strptime(header.group(1), '%Y/%m/%d %H:%M:%S')
        if timestamp is None or line.strip() != 'Checking:':
            continue
        names = []
        for detail in lines[index + 1:]:
            match = CHECKING_FILE.match(detail)
            if match is None:
                break
            names.append(match.group(1))
        latest = (timestamp, names)
    if latest and 0 <= (datetime.now() - latest[0]).total_seconds() <= 30:
        return latest[1]
    return []


def rclone_child_pid(runner_pid):
    if not isinstance(runner_pid, int) or runner_pid <= 0:
        return None
    result = subprocess.run(['ps', '--ppid', str(runner_pid), '-o', 'pid=,comm='],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        return None
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[1] == 'rclone':
            return int(fields[0])
    return None


def local_check_offsets(pid, source, destination, names):
    """Read Linux file offsets without opening or reading the model data."""
    if not pid or not Path(destination).is_absolute():
        return {}
    roots = [('source', Path(source)), ('card', Path(destination))]
    wanted = set(names)
    progress = {}
    try:
        descriptors = list(Path(f'/proc/{pid}/fd').iterdir())
    except OSError:
        return {}
    for descriptor in descriptors:
        try:
            target = Path(os.readlink(descriptor))
            details = descriptor.stat()
            if not target.is_absolute() or details.st_size <= 0:
                continue
            position_match = FD_POSITION.search(
                (Path(f'/proc/{pid}/fdinfo') / descriptor.name).read_text())
            if not position_match:
                continue
            position = min(details.st_size, int(position_match.group(1)))
        except (OSError, ValueError):
            continue
        for location, root in roots:
            try:
                name = target.relative_to(root).as_posix()
            except ValueError:
                continue
            if name in wanted:
                key = (name, location)
                progress[key] = max(progress.get(key, 0.0), position / details.st_size)
    return progress


def recent_batch_stats(log_path, status_updated):
    lines = log_lines(log_path, 1048576)
    if not lines:
        return None
    try:
        started = datetime.fromisoformat(status_updated).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None
    all_samples = []
    for index, line in enumerate(lines):
        header = STATS_HEADER.match(line)
        if not header:
            continue
        when = datetime.strptime(header.group(1), '%Y/%m/%d %H:%M:%S')
        amount = None
        elapsed = None
        completed_files = None
        checked_files = None
        for detail in lines[index + 1:index + 7]:
            if STATS_HEADER.match(detail):
                break
            match = TRANSFER_STAT.match(detail)
            if match:
                amount = float(match.group(1).replace(',', '')) * 1024 ** (
                    ('B', 'KiB', 'MiB', 'GiB', 'TiB').index(match.group(2)))
            match = ELAPSED_STAT.match(detail)
            if match:
                elapsed = (int(match.group(1) or 0) * 3600 +
                           int(match.group(2) or 0) * 60 + float(match.group(3)))
            match = TRANSFER_COUNT.match(detail)
            if match:
                completed_files = int(match.group(1))
            match = CHECK_COUNT.match(detail)
            if match:
                checked_files = int(match.group(1))
        if amount is not None and elapsed is not None:
            all_samples.append((when, amount, elapsed, completed_files, checked_files))
    # A stopped runner can leave an orphaned rclone writing to the same log.
    # Match each snapshot's inferred process start to this batch, not merely
    # its wall-clock timestamp, so interleaved transfers cannot inflate rates.
    samples = [sample for sample in all_samples
               if sample[0] >= started and
               abs(((sample[0] - timedelta(seconds=sample[2])) - started)
                   .total_seconds()) <= 15]
    if not samples or (datetime.now() - samples[-1][0]).total_seconds() > 45:
        return None
    rates = []
    for before, after in zip(samples, samples[1:]):
        seconds = (after[0] - before[0]).total_seconds()
        if (0 < seconds <= 45 and after[1] >= before[1] and
            after[2] >= before[2]):
            rates.append((after[1] - before[1]) / seconds)
    latest_time, latest_bytes, elapsed, completed_files, checked_files = samples[-1]
    earlier = next((when for when, amount, _, _, _ in reversed(samples[:-1])
                    if amount < latest_bytes - 1024 * 1024), None)
    stalled = ((latest_time - earlier).total_seconds() > 120 if earlier else
               elapsed > 120 and all(amount >= latest_bytes - 1024 * 1024
                                     for _, amount, _, _, _ in samples))
    return {'bytes': latest_bytes, 'elapsed': elapsed, 'stalled': stalled,
            'rates': rates[-BAR_WIDTH:], 'completed_files': completed_files or 0,
            'checked_files': checked_files or 0}


def size_text(size):
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if size < 1024 or unit == 'TiB':
            return f'{size:,.0f} {unit}' if unit == 'B' else f'{size:,.1f} {unit}'
        size /= 1024


def remaining_folder_summary(state):
    """Compact catalog view for the watcher; runs outside its redraw loop."""
    bin_dir = str(Path(__file__).resolve().parent)
    if bin_dir not in sys.path:
        sys.path.insert(0, bin_dir)
    from remaining import snapshot
    from size_projection import direct_children, group_rows
    listing = snapshot(state)
    projection = group_rows(listing.rows)
    groups = direct_children(projection)[:3]
    return [f'Largest pending folders · saved cursor {listing.cursor:,}/'
            f'{listing.catalog_total:,} · {size_text(listing.total_bytes)} total',
            *(f'  {size_text(group.bytes):>10}  {group.path}/'
              for group in groups),
            '  m review exact files and folders · b browse source']


def export_text(exports):
    """The Exported docs line: copied exports are only ever 'unverified'."""
    total, present = exports['total'], exports.get('present')
    if present is None:
        return f'{total:,} to export · presence at destination not yet confirmed · unverified'
    if present == total:
        return f'{total:,} copied · present at destination · unverified'
    return (f'{total:,} exported · {present:,} present at destination, '
            f'{total - present:,} missing · unverified')


def skipped_at_source_text(omitted):
    """'Skipped at source: 41 Google docs · 12 files with a duplicate name', or '' when nothing."""
    labels = (('google document', 'Google docs'), ('duplicate name', 'files with a duplicate name'))
    parts = [f'{omitted[kind]["files"]:,} {label}' for kind, label in labels
             if omitted and omitted.get(kind)]
    return 'Skipped at source: ' + ' · '.join(parts) if parts else ''


ROOT_DEST_SUFFIX = ' · system disk (--allow-root-dest)'


def route_lines(status):
    source = status.get('source') or 'unknown source'
    destination = status.get('destination') or 'unknown destination'
    destination_icon = ('🐳' if is_docker(destination) else
                        '💾' if Path(destination).is_absolute() else '☁')
    source_icon = ('🐳' if is_docker(source) else
                   '📱' if is_adb(source) or is_kdeconnect(source) else
                   '📲' if status.get('transport') == 'quickshare' else
                   '☁' if status.get('drive_docs') else '📁')
    if is_adb(source) and status.get('phone_serial'):
        source += f" · {status.get('phone_model') or 'Android phone'} {status['phone_serial']}"
    if is_kdeconnect(source) and status.get('phone_id'):
        source += f" · {status.get('phone_model') or 'Android phone'} over KDE Connect"
    if status.get('drive_docs'):
        source += ' · Google Drive'
    destination += ROOT_DEST_SUFFIX if status.get('allow_root_dest') else ''
    phase = status.get('phase')
    if phase == 'starting':
        source_work, action = 'Cataloging source paths', 'PREPARE'
    elif phase == 'copy_batches':
        source_work, action = 'Selected source paths feeding the copy', 'COPY'
    elif phase == 'final_copy':
        source_work, action = 'Selected source paths ready', 'RECONCILE'
    elif phase in ('verify_sizes', 'verify_hashes', 'verify_content'):
        source_work, action = 'Source paths retained for comparison', 'VERIFY'
    elif phase in ('prune_new_exclusions', 'prune_excluded', 'prune_paused'):
        source_work, action = 'Ineligible source paths selected for destination cleanup', 'DEST CLEANUP'
    elif phase == 'deleting_source':
        source_work, action = 'Removing files already verified at destination', 'SOURCE CLEANUP'
    elif phase == 'waiting_for_window':
        source_work, action = 'Selected source paths wait for the run window', 'WAIT'
    elif phase == 'waiting_for_upload_limit':
        source_work, action = 'Waiting for the next Drive upload attempt', 'WAIT'
    elif phase in ('duplicates_paused', 'drive_preflight_paused'):
        source_work, action = 'Review the Drive destination before resuming', 'PAUSED'
    elif phase == 'cap_reached':
        source_work, action = 'Selected source paths wait for the next day\'s cap', 'WAIT'
    elif phase == 'complete':
        source_work = ('Verified source files removed' if status.get('source_deletion_completed')
                       else 'Source files retained')
        action = 'COMPLETE'
    else:
        source_work = 'Catalog ready; exclusion file remains editable'
        action = 'COPY ONLY' if status.get('verification_mode') == 'none' else 'COPY + VERIFY'
    connector = '↔' if action == 'VERIFY' else '→'
    return [f'╭─ {source_icon} SOURCE  {source}',
            f'│  ╰─ {source_work}',
            f'│       ╰──────────────{connector}  {action}',
            f'╰─ {destination_icon} DEST    {destination}']


def destination_icon(status):
    destination = status.get('destination') or ''
    return '🐳' if is_docker(destination) else '💾' if Path(destination).is_absolute() else '☁'


def phase_label(phase):
    return {
        'starting': 'Preparing source catalog',
        'revision_adopted': 'New catalog revision ready; run the backup to copy and verify',
        'copy_batches': 'Copying source files to destination',
        'waiting_for_exclusion_edits': 'Waiting for final exclusion edits',
        'final_copy': 'Final reconciliation · checking destination and copying changed files',
        'prune_new_exclusions': 'Removing newly excluded destination files',
        'prune_excluded': 'Removing excluded destination files',
        'verify_sizes': 'Verifying source and destination sizes',
        'verify_hashes': 'Verifying source and destination hashes',
        'verify_content': 'Reading source and destination content for verification',
        'deleting_source': 'Deleting source files after verification',
        'complete': 'Complete',
        'prune_paused': 'Destination deletion paused at configured limit',
        'quarantine_purge': 'Purging expired quarantine run folders',
        'verification_incomplete': 'Verification did not cover every selected file',
        'confirm_exports': 'Confirming exported Google documents at the destination',
        'waiting_for_window': 'Waiting for the run window',
        'cap_reached': 'Daily cap reached',
    }.get(phase, phase.replace('_', ' '))


def window_lines(status, now=None):
    """The run window, and while waiting the next opening in both clocks.

    Times come from what the runner saved: ``next_open_epoch`` and
    ``last_limit``, shown in the job's zone with UTC beside them.
    """
    if status.get('phase') == 'waiting_for_upload_limit' and status.get('next_open_epoch'):
        opens = status['next_open_epoch']
        local = (windows.local_text(opens, status['zone']) if status.get('zone') else
                 datetime.fromtimestamp(opens).astimezone().isoformat())
        return [f'Drive upload limit: retry {local} ({windows.utc_iso(opens)})']
    if not status.get('window'):
        return []
    now = time.time() if now is None else now
    zone = status.get('zone') or 'UTC'
    lines = ['Run window: ' + windows.describe(status, now)]
    if status.get('phase') == 'waiting_for_window' and status.get('next_open_epoch'):
        opens = status['next_open_epoch']
        lines.append(f'⏸ waiting_for_window · next opens {windows.local_text(opens, zone)} '
                     f'({windows.utc_iso(opens)}) · in {windows.span_text(opens - now)}')
        if status.get('waiting_phase'):
            lines.append(f'  then: {phase_label(status["waiting_phase"])}')
        limit = status.get('last_limit') or {}
        if limit.get('at_epoch'):
            lines.append(f'  last stop: {windows.local_text(limit["at_epoch"], zone, with_date=False)} '
                         f'({limit.get("at")}) · {limit.get("phase")} · {limit.get("how")}')
        lines.append('  No rclone transfer or check starts until the window opens; '
                     'pruning is not gated.')
    elif status.get('window_closing'):
        closed = status['window_closing']
        try:
            epoch = utc_epoch(closed)
            shown = windows.local_text(epoch, zone, with_date=False)
        except ValueError:
            shown = closed
        lines.append(f'closing · window ended {shown} ({closed}) · no new files start; '
                     'running files finish (soft)')
    else:
        lines.append('  ' + windows.state_text(status, now))
    return lines


def cap_lines(status, now=None):
    """Today's cap usage, and when cap_reached the time copying resumes in both clocks.

    Usage is what the runner last counted; on a new local day it reads zero.
    """
    cap = status.get('daily_cap')
    if not cap:
        return []
    now = time.time() if now is None else now
    zone = status.get('zone') or 'UTC'
    day_start, day_end = windows.local_day(now, zone)
    used = (status.get('cap_used_today') or 0
            if status.get('cap_day_start_epoch') == day_start else 0)
    lines = [f'Daily cap: {size_text(used)} of {size_text(cap)} today · '
             f'{size_text(max(0, cap - used))} left · resets '
             f'{windows.local_text(day_end, zone)} ({windows.utc_iso(day_end)}) · '
             'completed files only']
    if status.get('phase') == 'cap_reached' and status.get('next_open_epoch'):
        opens = status['next_open_epoch']
        lines.append(f'⏸ cap_reached · {size_text(used)} of {size_text(cap)} · resumes '
                     f'{windows.local_text(opens, zone)} ({windows.utc_iso(opens)}) · '
                     f'in {windows.span_text(opens - now)}')
        if status.get('window') and opens != day_end:
            lines.append(f'  the cap resets at {windows.local_text(day_end, zone, with_date=False)}'
                         f' · next window opens {windows.local_text(opens, zone)}')
        if status.get('waiting_phase'):
            lines.append(f'  then: {phase_label(status["waiting_phase"])}')
        if status.get('cap_note'):
            lines.append(f'  ⚠ {status["cap_note"]} ({size_text(cap)}); raise --daily-cap '
                         'or exclude that file')
        limit = status.get('last_limit') or {}
        if limit.get('at_epoch'):
            lines.append(f'  last stop: {windows.local_text(limit["at_epoch"], zone, with_date=False)} '
                         f'({limit.get("at")}) · {limit.get("phase")} · {limit.get("how")}')
    return lines


def utc_epoch(text):
    return calendar.timegm(time.strptime(text, '%Y-%m-%dT%H:%M:%SZ'))


def quiet_window(status, now=None):
    """Return the current edit-window countdown, including old runner states."""
    now = time.time() if now is None else now
    started = status.get('quiet_started_epoch')
    deadline = status.get('quiet_deadline_epoch')
    if not isinstance(started, (int, float)) or not isinstance(deadline, (int, float)):
        try:
            started = datetime.fromisoformat(status['updated'][:19]).astimezone().timestamp()
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
        deadline = started + BACKUP.QUIET_POLLS * BACKUP.POLL_SECONDS
    if not math.isfinite(started) or not math.isfinite(deadline):
        return None
    total = max(1, deadline - started)
    left = max(0, math.ceil(deadline - now))
    minutes, seconds = divmod(left, 60)
    fraction = max(0, min(1, (now - started) / total))
    if left == 0:
        return f'⏳ Final edit window  {progress_bar(1)} 00:00 · reconciliation starting'
    finish = datetime.fromtimestamp(deadline).strftime('%H:%M:%S')
    return (f'⏳ Final edit window  {progress_bar(fraction)} '
            f'{minutes:02d}:{seconds:02d} left · reconcile ~{finish} if unchanged')


def active_watch_states(extra_state_dirs=()):
    """Combine named jobs with explicitly configured legacy state directories."""
    result = {path.resolve() for path in BACKUP.active_job_paths()}
    for candidate in extra_state_dirs:
        path = Path(candidate).expanduser().resolve()
        if not (path / 'job.json').is_file() or not (path / 'status.json').is_file():
            continue
        try:
            if BACKUP.job_is_active(path):
                result.add(path)
        except OSError:
            continue
    return sorted(result)


def multiple_jobs_message(states):
    names = ', '.join(path.name if path.parent == BACKUP.named_state_root() else
                      str(path) for path in states)
    return ('Several backup jobs are running. Use --job NAME or --state-dir DIR: ' + names)


def state_phase(state):
    try:
        saved = (json.loads((state / 'status.json').read_text())
                     if (state / 'status.json').exists() else {})
        return saved.get('phase') if isinstance(saved, dict) else None
    except (OSError, ValueError):
        return None


def progress_bar(fraction, width=BAR_WIDTH):
    filled, part = divmod(round(width * 8 * max(0.0, min(fraction, 1.0))), 8)
    if filled == width:
        return '█' * width
    return '█' * filled + BAR_PARTS[part] + '░' * (width - filled - bool(part))


def rate_sparkline(rates):
    if not rates:
        return ''
    ordered = sorted(rates)
    ceiling = max(1.0, ordered[round((len(ordered) - 1) * 0.9)])
    return ''.join('·' if rate <= 0 else
                   SPARK_LEVELS[min(7, max(0, round(rate / ceiling * 7)))]
                   for rate in rates)


def paint_truecolor_bars(rows, scroll, page_size, width, column):
    """Color the Unicode bars after curses draws their screen positions."""
    if width < 2:
        return
    output = ['\x1b7']
    for offset, line in enumerate(rows[scroll:scroll + page_size], start=1):
        match = BAR_LINE.match(line)
        check = CHECK_BAR_LINE.match(line) if not match else None
        spark = SPARK_LINE.match(line) if not match and not check else None
        if not match and not check and not spark:
            continue
        start, end = match.span(2) if match else check.span(1) if check else spark.span(1)
        left = max(start, column)
        right = min(end, column + width - 1)
        if left >= right:
            continue
        colors = (BAR_GRADIENTS[match.group(1)] if match else
                  ((57, 179, 232), (73, 218, 159)) if check else None)
        output.append(f'\x1b[{offset + 1};{left - column + 1}H')
        previous = None
        for position in range(left, right):
            glyph = line[position]
            if glyph in ('░', '·'):
                color = (59, 69, 85)
            elif spark:
                portion = SPARK_LEVELS.index(glyph) / 7
                color = (round(69 + 30 * portion), round(161 + 61 * portion),
                         round(202 - 59 * portion))
            else:
                portion = (position - start) / max(1, end - start - 1)
                color = tuple(round(first + (last - first) * portion)
                              for first, last in zip(*colors))
            if color != previous:
                output.append(f'\x1b[38;2;{color[0]};{color[1]};{color[2]}m')
                previous = color
            output.append(glyph)
        output.append('\x1b[0m')
    output.append('\x1b8')
    os.write(sys.stdout.fileno(), ''.join(output).encode())


def scope_snapshot(state, status):
    try:
        metadata = json.loads((state / 'scope.json').read_text())
        raw = Path(status['exclusion_file']).read_bytes()
        catalog_stat = (state / 'all.nul').stat()
        if (metadata['version'] != BACKUP.selection_version(
                raw, status.get('selection_filters')) or
            metadata['catalog_total'] != status.get('catalog_total') or
            metadata['catalog_size'] != catalog_stat.st_size or
            metadata['catalog_mtime_ns'] != catalog_stat.st_mtime_ns):
            return None
        index = max(0, min(status.get('catalog_index') or 0, metadata['catalog_total']))
        with (state / 'scope-prefix.bin').open('rb') as prefix:
            prefix.seek(index * SCOPE_RECORD.size)
            data = prefix.read(SCOPE_RECORD.size)
        if len(data) != SCOPE_RECORD.size:
            return None
        metadata['processed_files'], metadata['processed_bytes'] = SCOPE_RECORD.unpack(data)
        return metadata
    except (OSError, KeyError, TypeError, ValueError):
        return None


def scope_is_stale(state):
    if (state / 'catalog-adoption.json').exists():
        return False
    try:
        status = json.loads((state / 'status.json').read_text())
        if status.get('transport') == 'quickshare':
            return False  # a receive job has no catalog, so no scope to calculate
        return scope_snapshot(state, status) is None
    except (OSError, ValueError):
        return False


def refresh_scope(state, wait=False):
    command = [sys.executable, str(SCOPE_SCRIPT), '--state-dir', str(state)]
    if wait:
        # A foreground status must not queue behind another scope calculation
        # (a slow remote source can hold scope.lock for minutes); display()
        # then reports that eligible totals are still being calculated.
        subprocess.run(command + ['--no-wait'], check=False)
        return None
    with (state / 'scope.log').open('a') as log:
        return subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)


RECEIVE_PHASES = {'starting': 'Starting', 'waiting': 'Waiting for the phone',
                  'offer': 'Offer waiting for an answer', 'receiving': 'Receiving',
                  'filing': 'Filing', 'complete': 'Complete', 'stopped': 'Stopped'}


def receive_display(state, status):
    """A Quick Share receive job (erawan phone receive): no catalog, no batches."""
    try:
        received = json.loads((state / 'received.json').read_text())
    except (OSError, ValueError):
        received = {}
    phase = status.get('phase', 'unknown')
    running = phase not in ('complete', 'stopped') and BACKUP.job_is_active(state)
    total = sum(record.get('size', 0) for record in received.values())

    def files(count):
        return f"{count:,} file{'s' if count != 1 else ''}"
    lines = [f"📲 Quick Share receive job · {RECEIVE_PHASES.get(phase, phase)}"
             f"{'' if running or phase in ('complete', 'stopped') else ' (not running)'}",
             f"  Into      {status.get('destination', 'unknown destination')}"
             f"{ROOT_DEST_SUFFIX if status.get('allow_root_dest') else ''}",
             f"  Filed     {files(len(received))} ({size_text(total)}) · last run "
             f"{files(status.get('run_received_files', 0))} "
             f"({size_text(status.get('run_received_bytes', 0))})",
             f"  Offers    {status.get('declined_offers', 0):,} declined · "
             f"{files(status.get('rejected_files', 0))} not filed",
             f"  Checked   SHA-256 on receipt"
             f"{' and against --expect-sha256' if status.get('verification_mode') == 'receipt+expected' else ''}"
             ' (the phone cannot be asked for a hash)',
             f"  Helper    {status.get('helper', 'unknown')}"
             f"{' · listening on ' + status['listening'] if running and status.get('listening') else ''}"]
    latest = sorted(received.items(), key=lambda item: item[1].get('received', ''))[-5:]
    if latest:
        lines.append('  Latest    ' + ', '.join(name for name, _ in latest))
    if status.get('updated'):
        lines.append(f"  Updated   {status['updated']}")
    return '\n'.join(lines)


def display(state, folder_summary=None):
    if (state / 'catalog-adoption.json').exists():
        return 'Catalog adoption was interrupted; run backup rescan or backup run to recover it.'
    status_path = state / 'status.json'
    if not status_path.exists():
        return 'No backup status yet. Start a job with: erawan backup run --help'
    status = json.loads(status_path.read_text())
    if status.get('transport') == 'quickshare':
        return receive_display(state, status)
    phase = status.get('phase', 'unknown')
    total = status.get('catalog_total') or 0
    index = status.get('catalog_index') or 0
    scope = scope_snapshot(state, status)
    batch = (recent_batch_stats(state / 'rclone.log',
                                status.get('batch_started') or status.get('updated'))
             if phase == 'copy_batches' else None)
    verifying = phase in ('verify_sizes', 'verify_hashes', 'verify_content')
    check_stats = (recent_batch_stats(state / 'rclone.log',
                                      status.get('verification_started') or status.get('updated'))
                   if verifying else None)
    checking_files = (recent_checking(state / 'rclone.log')
                      if phase in ('copy_batches', 'final_copy',
                                   'verify_sizes', 'verify_hashes', 'verify_content') else [])
    check_offsets = (local_check_offsets(rclone_child_pid(status.get('pid')),
                                         status.get('source', ''),
                                         status.get('destination', ''), checking_files)
                     if checking_files else {})
    if status.get('transport') == 'rsync':
        completed = phase == 'complete'
        percent = 100 if completed else (status.get('verify_percent') if verifying
                                          else status.get('copy_percent')) or 0
        eligible = status.get('included_files') or 0
        eligible_bytes = status.get('included_bytes') or 0
        lines = [f'Eligible paths  {progress_bar(percent / 100)} {percent:5.1f}%  '
                 f'{eligible:,} selected',
                 f'Eligible bytes  {progress_bar(percent / 100)} {percent:5.1f}%  '
                 f'{size_text(status.get("rsync_bytes") or 0)}/'
                 f'{size_text(eligible_bytes)}',
                 f'Engine: rsync over pinned SSH · checksum comparison '
                 f'by rsync · {eligible:,} files']
    elif scope:
        eligible = scope['included_files']
        passed = min(eligible, scope['processed_files'] +
                     (min(status.get('active_batch_files') or 0,
                          batch['completed_files'] + batch['checked_files']) if batch else 0))
        fraction = passed / eligible if eligible else 1.0
        eligible_bytes = scope['included_bytes']
        passed_bytes = min(eligible_bytes, scope['processed_bytes'] +
                           (batch['bytes'] if batch else 0))
        byte_fraction = passed_bytes / eligible_bytes if eligible_bytes else 1.0
        lines = [f'Eligible paths  {progress_bar(fraction)} {fraction:5.1%}  '
                 f'{passed:,}/{eligible:,}',
                 f'Eligible bytes  {progress_bar(byte_fraction)} {byte_fraction:5.1%}  '
                 f'{size_text(passed_bytes)}/{size_text(eligible_bytes)}',
                 f'Excluded: {scope["excluded_files"]:,} paths; '
                 f'catalog cursor: {index:,}/{total:,}']
    elif total:
        index = max(0, min(index, total))
        lines = [f'Recalculating eligible totals; catalog cursor: {index:,}/{total:,}']
    else:
        lines = ['Building file catalog; path count not available yet']

    exports = status.get('drive_exports')
    if exports and exports.get('total'):
        lines.append(f'Exported docs   {export_text(exports)}')
    lines.append(f'Phase: {phase_label(phase)}')
    if status.get('transport') == 'rsync':
        lines.append('SSH: ' + ('in-place writes' if status.get('rsync_inplace')
                               else 'temporary-file publication') +
                     f' · compression {status.get("ssh_compress", "off")}')
        if status.get('verification_required'):
            lines.append('Verification REQUIRED' +
                         (' — destination may contain an incomplete update'
                          if status.get('rsync_inplace') else ''))
    if status.get('transport') == 'rsync' and status.get('rsync_literal_bytes') is not None:
        lines.append('Last delta: '
                     f'{size_text(status["rsync_literal_bytes"])} literal · '
                     f'{size_text(status.get("rsync_matched_bytes") or 0)} matched')
    if status.get('catalog_revision'):
        lines.append(f'Catalog revision: {status["catalog_revision"]}')
    if status.get('transfers') or status.get('checkers') or status.get('bwlimit'):
        settings = []
        if status.get('transfers'):
            settings.append('transfers 1 (daily cap; saved '
                            f'{status["transfers"]})' if status.get('transfers_override')
                            else f'{status["transfers"]} transfers')
        if status.get('checkers'):
            settings.append(f'{status["checkers"]} checkers')
        settings.append(f'bandwidth {status.get("bwlimit") or "unlimited"}')
        lines.append('Resources: ' + ' · '.join(settings))
    if status.get('max_prune_files') is not None or status.get('max_prune_bytes') is not None:
        lines.append('Destination prune limit: '
                     f'{status.get("max_prune_files", "∞")} files · '
                     f'{size_text(status["max_prune_bytes"]) if status.get("max_prune_bytes") is not None else "∞"}')
    lines.append(quarantine.status_line(status.get('quarantine_days'),
                                        quarantine.summary(state)))
    lines.extend(window_lines(status))
    lines.extend(cap_lines(status))
    if verifying and scope and status.get('transport') != 'rsync':
        # Exported Google documents have nothing to compare against, so they are
        # not part of what verification can cover.
        eligible = max(0, eligible - ((status.get('drive_exports') or {}).get('total') or 0))
        checked = min(eligible, check_stats['checked_files'] if check_stats else 0)
        lines.append(f'✓ Verified files  {progress_bar(checked / eligible if eligible else 1)} '
                     f'{checked / eligible if eligible else 1:5.1%}  {checked:,}/{eligible:,}')
        if phase == 'verify_content':
            total_read = 2 * eligible_bytes
            read = min(total_read, check_stats['bytes'] if check_stats else 0)
            lines.append(f'↔ Content read    {progress_bar(read / total_read if total_read else 1)} '
                         f'{read / total_read if total_read else 1:5.1%}  '
                         f'{size_text(read)}/{size_text(total_read)}')
    active = runner_active(status.get('pid')) or BACKUP.job_is_active(state)
    if phase == 'complete':
        outcome = ('copy complete; verification skipped' if status.get('verification_mode') == 'none'
                   else 'backup complete and verified')
        lines.append(f'✓ {outcome} at {status.get("completed", "unknown time")}')
    elif verifying and active:
        mode = ('full content comparison' if phase == 'verify_content' else
                'sizes only' if phase == 'verify_sizes' else 'size and available hashes')
        lines.append(f'🔍 Verifying by {mode}; current check is in progress')
        if phase == 'verify_content' and check_stats and any(check_stats['rates']):
            recent = check_stats['rates'][-3:]
            lines.append(f'Verification read rate  {rate_sparkline(check_stats["rates"])}  '
                         f'{size_text(sum(recent) / len(recent))}/s (last 30s avg)')
    elif phase == 'prune_paused':
        lines.append(status.get('error') or 'Raise the configured prune limit after reviewing the plan.')
    elif phase == 'verification_incomplete':
        lines.append(status.get('error') or 'Inspect the runner log before relying on this backup.')
    elif phase == 'waiting_for_window':
        if not active:
            lines.append('■ Service stopped; a rerun waits for the same window.')
    elif phase == 'cap_reached':
        if not active:
            lines.append('■ Service stopped; a rerun waits for the next day\'s cap.')
    elif not active:
        lines.append(f'■ Service stopped; last phase: {phase}')
    elif phase == 'waiting_for_exclusion_edits' and active:
        countdown = quiet_window(status)
        lines.append(countdown or '⏳ Waiting for a pause in exclusion edits before reconciliation')
        lines.append('Editing the exclusion file restarts this window; copying resumes afterward.')
    elif phase == 'copy_batches' and status.get('transport') == 'rsync':
        lines.append('Delta transfer in progress; verified copies follow this phase.')
    elif phase == 'copy_batches' and total:
        if checking_files and batch and batch['bytes'] == 0:
            lines.append(f'🔎 Checking existing destination files; elapsed {duration(batch["elapsed"])}')
        elif batch and batch['stalled']:
            lines.append('⏸ Byte ETA paused: current batch has not advanced recently')
        elif scope and batch and batch['bytes'] > 100 * 1024 * 1024 and batch['elapsed'] >= 60:
            rate = batch['bytes'] / batch['elapsed']
            remaining = max(0, scope['included_bytes'] - scope['processed_bytes'] -
                            batch['bytes']) / rate
            finish = datetime.now() + timedelta(seconds=remaining)
            lines.append(f'Byte ETA: ⏱ ~{duration(remaining)} '
                         f'(⏲ around {finish:%Y-%m-%d %H:%M}; '
                         f'batch average {size_text(rate)}/s)')
        else:
            lines.append('⏳ Byte ETA: waiting for enough current-batch transfer data')
        if checking_files and batch and batch['bytes'] == 0:
            lines.append(f'Checks in progress: {len(checking_files)}; transfer rate appears after copying begins')
        elif batch and batch['rates']:
            recent = batch['rates'][-3:]
            rate = sum(recent) / len(recent)
            lines.append(f'Transfer rate  {rate_sparkline(batch["rates"])}  '
                         f'{size_text(rate)}/s (last 30s avg)')
        else:
            lines.append('Transfer rate: gathering snapshots')
        lines.append('Final exclusion cleanup and verification follow the copy phase.')
    elif phase == 'final_copy' and active:
        lines.append('Comparing existing destination files; missing or changed files are copied.')
    elif phase in ('prune_new_exclusions', 'prune_excluded'):
        matched = status.get('excluded_files')
        lines.append('Deleting previously uploaded exclusions from the destination now.')
        if matched is not None:
            lines.append(f'{matched:,} catalog paths match the exclusions; only remote copies are deleted.')
    elif phase.startswith('retrying_') or phase in ('error', 'prune_paused', 'duplicates_paused', 'drive_preflight_paused'):
        lines.append('Awaiting a retry or updated job settings.')
        if status.get('error'):
            lines.append(f'Error: {status["error"]}')
    elif phase not in ('complete',):
        lines.append('ETA is unavailable for this phase.')

    if status.get('pending_exclusion_version'):
        lines.append('New exclusions detected; current batch will finish or restart as needed.')
    lines.append(f'Exclusion rules applied: {status.get("exclusion_rules", "unknown")}')
    if folder_summary:
        lines.extend(['', *folder_summary])
    lines.extend(['', *route_lines(status)])
    if status.get('drive_delete'):
        lines.append('Drive prunes: ' + ('moved to Drive trash' if status['drive_delete'] == 'trash'
                                         else 'permanently deleted'))
    skipped = skipped_at_source_text(status.get('source_omitted'))
    if skipped:
        lines.append(skipped)
    active_files, history, deletions = recent_files(state / 'rclone.log')
    if phase in ('copy_batches', 'final_copy', 'verify_sizes',
                 'verify_hashes', 'verify_content') and active:
        if active_files:
            heading = ('↔ Verifying destination against source'
                       if phase == 'verify_content' else
                       '↑ Copying from source to destination')
            lines.append(f'   ╰─ {heading} ({len(active_files)} active):')
            for entry in active_files:
                spark = rate_sparkline(entry['rates'][-12:]) or '·'
                speed = f'{size_text(entry["rate"])}/s' if entry['rate'] is not None else 'waiting'
                icon = '⌕' if phase == 'verify_content' else '↑'
                lines.append(f'      {icon} {entry["percent"]:3d}%  {spark:<12}  '
                             f'{speed:>12}  {entry["name"]}')
        if checking_files:
            if verifying:
                noun = 'file' if len(checking_files) == 1 else 'files'
                lines.append(f'   ╰─ ↔ Checking {len(checking_files)} destination '
                             f'{noun} against source:')
            else:
                noun = 'file' if len(checking_files) == 1 else 'files'
                lines.append(f'   ╰─ ⌕ Checking {len(checking_files)} existing '
                             f'destination {noun} against source:')
            for name in checking_files:
                location = 'card' if (name, 'card') in check_offsets else 'source'
                fraction = check_offsets.get((name, location))
                if fraction is None:
                    lines.append(f'      ⌕ {"VERIFY" if verifying else "DEST"}  {name}')
                else:
                    endpoint = 'DEST' if location == 'card' else 'SOURCE'
                    lines.append(f'      ⌕ {endpoint} {fraction:3.0%}  {progress_bar(fraction, 18)}  '
                                 f'{endpoint.lower()} read  {name}')
        elif not active_files:
            lines.append('   ╰─ ↔ Checking destination against source · waiting for the next snapshot'
                         if verifying else
                         '   ╰─ ↑ Destination activity · waiting for the next 10-second snapshot')
    elif phase in ('prune_new_exclusions', 'prune_excluded') and active:
        lines.append('   ╰─ ✕ Deleting excluded destination objects')
    elif phase == 'deleting_source' and active:
        lines.append('   ╰─ ✓ Verified destination copy retained')
    elif phase == 'complete':
        lines.append('   ╰─ ✓ Backup complete')
    if history:
        lines.append('✓ Recently copied to destination:')
        lines.extend(f'  ✓ {when}  {name}' for when, name in history)
    elif phase in ('copy_batches', 'final_copy') and active and not checking_files:
        lines.append('No new copies logged; existing files may be checked and reused.')
    if deletions:
        lines.append('✕ Recently deleted from destination:')
        lines.extend(f'  ✕ {when}  {name}' for when, name in deletions)
    elif phase in ('prune_new_exclusions', 'prune_excluded') and active:
        lines.append('Deletion history will appear as remote objects are removed.')
    if verifying:
        lines.append('Verified files counts successful checks.' +
                     (' Content read includes both copies.' if phase == 'verify_content' else ''))
    elif phase in ('copy_batches', 'final_copy'):
        lines.append('Paths count copied or matching files; bytes include current-batch transfer.')
    if phase == 'copy_batches':
        lines.append('ETA uses the current batch average; final reconciliation follows.')
    return '\n'.join(lines)


def watch_curses(state, discover_state_dirs=()):
    import curses

    scope_process = None
    summary_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pending-folders')
    summary_future = None
    summary_state = None
    summary_lines = None
    summary_at = 0.0

    def run_inner(screen):
        nonlocal scope_process, summary_future, summary_state, summary_lines, summary_at
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        route_colors = False
        try:
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_CYAN, -1)
            curses.init_pair(2, curses.COLOR_YELLOW, -1)
            curses.init_pair(3, curses.COLOR_GREEN, -1)
            route_colors = True
        except curses.error:
            pass
        screen.timeout(1000)
        scroll = 0
        column = 0
        output = ''
        refreshed = 0.0
        selected_state = state
        checked_by_state = {}
        quit_warning = False
        truecolor = (os.environ.get('COLORTERM', '').lower() in ('truecolor', '24bit') or
                     'direct' in os.environ.get('TERM', '').lower())
        while True:
            now = time.monotonic()
            refresh_seconds = (1 if selected_state is not None and
                               state_phase(selected_state) == 'waiting_for_exclusion_edits'
                               else 5)
            if not output or now - refreshed >= refresh_seconds:
                active_jobs = active_watch_states(discover_state_dirs) if state is None else []
                next_state = (active_jobs[0] if len(active_jobs) == 1 else None) if state is None else state
                if next_state != selected_state:
                    if scope_process is not None and scope_process.poll() is None:
                        scope_process.terminate()
                        try:
                            scope_process.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            scope_process.kill()
                            scope_process.wait()
                    scope_process = None
                    selected_state = next_state
                    summary_lines = None
                    summary_state = None
                    scroll = 0
                    column = 0
                if scope_process is not None and scope_process.poll() is not None:
                    scope_process = None
                if selected_state is None:
                    output = ('Waiting for a backup job to start…  Press q to quit.'
                              if not active_jobs else
                              multiple_jobs_message(active_jobs))
                else:
                    if scope_process is None and scope_is_stale(selected_state):
                        scope_process = refresh_scope(selected_state)
                    if summary_future is not None and summary_future.done():
                        try:
                            built = summary_future.result()
                            if summary_state == selected_state:
                                summary_lines = built
                        except (OSError, ValueError, KeyError):
                            summary_lines = None
                        summary_future = None
                    if (summary_future is None and now - summary_at >= 60 and
                            (selected_state / 'scope-sizes.bin').exists()):
                        summary_state = selected_state
                        summary_at = now
                        summary_future = summary_worker.submit(
                            remaining_folder_summary, selected_state)
                    try:
                        output = display(selected_state, summary_lines)
                    except (OSError, ValueError, json.JSONDecodeError) as error:
                        output = f'Waiting for a readable backup status: {error}'
                refreshed = now

            height, width = screen.getmaxyx()
            rows = output.splitlines()
            page_size = max(1, height - 2)
            scroll = min(scroll, max(0, len(rows) - page_size))
            screen.erase()
            if width > 1 and height > 0:
                screen.addnstr(0, 0, 'Erawan backup progress', width - 1, curses.A_REVERSE)
            for offset, line in enumerate(rows[scroll:scroll + page_size], start=1):
                if offset >= height - 1 or width < 2:
                    break
                try:
                    color = (1 if line.startswith(('╭─ 📁 SOURCE', '╭─ 🐳 SOURCE', '│  ╰─', '      ⌕ ')) else
                             2 if line.startswith('│       ╰') else
                             3 if line.startswith(('╰─ 💾 DEST', '╰─ ☁ DEST', '╰─ 🐳 DEST',
                                                   '   ╰─')) else 0)
                    attribute = (curses.color_pair(color) | curses.A_BOLD
                                 if color and route_colors else 0)
                    screen.addnstr(offset, 0, line[column:], width - 1, attribute)
                except curses.error:
                    pass
            if height > 1 and width > 1:
                footer = (f'Updated {datetime.now():%H:%M:%S}  '
                          f'Lines {scroll + 1}-{min(len(rows), scroll + page_size)}/{len(rows)}  '
                          f'Col {column + 1}  arrows/PgUp/PgDn scroll  '
                          f's source  d dest  b browse  m files  q quit')
                try:
                    screen.addnstr(height - 1, 0, footer, width - 1, curses.A_REVERSE)
                except curses.error:
                    pass
            screen.refresh()
            if truecolor:
                paint_truecolor_bars(rows, scroll, page_size, width, column)

            key = screen.getch()
            if key in (ord('q'), ord('Q'), 27, 3):
                pending_count = sum(map(len, checked_by_state.values()))
                if pending_count and not quit_warning:
                    output = (f'{pending_count} file selections have not been written. '
                              'Press q again to discard them, or m to review this job.')
                    quit_warning = True
                    refreshed = time.monotonic()
                    continue
                return
            if key not in (-1, ord('q'), ord('Q'), 27, 3):
                quit_warning = False
            if key == ord('m') and selected_state is not None:
                bin_dir = str(Path(__file__).resolve().parent)
                if bin_dir not in sys.path:
                    sys.path.insert(0, bin_dir)
                from exclusion_ui import exclusion_screen
                try:
                    checked_by_state[selected_state] = exclusion_screen(
                        screen, selected_state, checked_by_state.get(selected_state, set()))
                except (OSError, ValueError, json.JSONDecodeError) as error:
                    output = f'Unable to open file exclusions: {error}'
                refreshed = 0.0
                continue
            if key in (ord('s'), ord('d'), ord('b')) and selected_state is not None:
                if key == ord('d'):
                    try:
                        selected_status = json.loads((selected_state / 'status.json').read_text())
                    except (OSError, ValueError):
                        selected_status = {}
                    if selected_status.get('transport') == 'rsync':
                        output = ('The SSH rsync destination is not available in the '
                                  'rclone browser. Use an SFTP remote to browse it.')
                        refreshed = time.monotonic()
                        continue
                bin_dir = str(Path(__file__).resolve().parent)
                if bin_dir not in sys.path:
                    sys.path.insert(0, bin_dir)
                from browser import browser_screen
                try:
                    browser_screen(screen, state=selected_state,
                                   endpoint='dest' if key == ord('d') else 'source',
                                   embedded=True)
                except (ValueError, OSError, json.JSONDecodeError) as error:
                    output = f'Unable to open job browser: {error}'
                refreshed = 0.0
                continue
            if key == curses.KEY_UP:
                scroll = max(0, scroll - 1)
            elif key == curses.KEY_DOWN:
                scroll = min(max(0, len(rows) - page_size), scroll + 1)
            elif key == curses.KEY_PPAGE:
                scroll = max(0, scroll - page_size)
            elif key == curses.KEY_NPAGE:
                scroll = min(max(0, len(rows) - page_size), scroll + page_size)
            elif key == curses.KEY_HOME:
                scroll = 0
            elif key == curses.KEY_END:
                scroll = max(0, len(rows) - page_size)
            elif key == curses.KEY_LEFT:
                column = max(0, column - 8)
            elif key == curses.KEY_RIGHT:
                column = min(max((len(line) for line in rows), default=0), column + 8)
            elif key == curses.KEY_RESIZE:
                curses.update_lines_cols()

    def run(screen):
        curses.raw()  # Let Ctrl+C reach getch() for a clean viewer exit.
        try:
            return run_inner(screen)
        finally:
            try:
                if scope_process is not None and scope_process.poll() is None:
                    scope_process.terminate()
                    try:
                        scope_process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        scope_process.kill()
                        scope_process.wait()
            finally:
                summary_worker.shutdown(wait=False, cancel_futures=True)
                curses.noraw()

    curses.wrapper(run)


def main():
    command = ('watch' if '--watch' in sys.argv else
               'history' if '--history' in sys.argv else
               'deletions' if '--deletions' in sys.argv else 'status')
    parser = argparse.ArgumentParser(prog=f'erawan backup {command}', description=__doc__)
    parser.add_argument('--state-dir', type=Path)
    parser.add_argument('--job', help='named job under ~/.local/state/erawan')
    parser.add_argument('--watch', action='store_true', help='show a live curses view in a terminal')
    parser.add_argument('--discover-state-dir', type=Path, action='append', default=[],
                        metavar='DIR', help='also watch an active job in this explicit state directory')
    parser.add_argument('--history', type=int, metavar='COUNT',
                        help='show this many recently uploaded filenames')
    parser.add_argument('--deletions', type=int, metavar='COUNT',
                        help='show this many recently deleted destination filenames')
    args = parser.parse_args()
    state = None
    if not args.watch or args.state_dir is not None or args.job is not None:
        try:
            state = BACKUP.resolve_state_dir(args.state_dir, args.job, auto_select=True)
        except ValueError as exc:
            parser.error(str(exc))
    if args.history is not None or args.deletions is not None:
        if args.history is not None and args.deletions is not None:
            parser.error('choose either --history or --deletions')
        count = args.history if args.history is not None else args.deletions
        if count < 1:
            parser.error('history count must be at least 1')
        _, uploads, deletions = recent_files(state / 'rclone.log', count,
                                             quarantine.absorbed_lines(state))
        selected = uploads if args.history is not None else deletions
        if args.deletions is not None:
            saved = json.loads((state / 'status.json').read_text())
            if saved.get('drive_delete'):
                print('Drive prunes: ' + ('moved to Drive trash' if saved['drive_delete'] == 'trash'
                                         else 'permanently deleted'))
        if selected:
            print('\n'.join(f'{when}  {name}' for when, name in selected))
        else:
            kind = 'upload' if args.history is not None else 'deletion'
            print(f'No per-file {kind} history has been recorded yet.')
        return
    if args.watch and sys.stdout.isatty() and sys.stdin.isatty():
        try:
            watch_curses(state, args.discover_state_dir)
        except KeyboardInterrupt:
            pass
        print('Stopped watching; the backup keeps running.')
        return
    try:
        while True:
            active_jobs = active_watch_states(args.discover_state_dir) if state is None else []
            selected = (active_jobs[0] if len(active_jobs) == 1 else None) if state is None else state
            if selected is None:
                output = ('Waiting for a backup job to start…'
                          if not active_jobs else
                          multiple_jobs_message(active_jobs))
            else:
                if scope_is_stale(selected):
                    refresh_scope(selected, wait=True)
                output = display(selected)
            print(output, flush=True)
            if not args.watch:
                return
            time.sleep(1 if selected is not None and
                       state_phase(selected) == 'waiting_for_exclusion_edits' else 10)
    except KeyboardInterrupt:
        print('\nStopped watching; the backup keeps running.')


if __name__ == '__main__':
    main()
