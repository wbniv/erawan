"""Google Drive destination checks; credentials stay in rclone."""
from collections import defaultdict
import json
import hashlib
import os
from pathlib import Path
import subprocess
from locations import backend_type, split_remote, drive_folder_id


class StoragePaused(RuntimeError):
    pass


class DuplicatesPaused(RuntimeError):
    pass


def is_drive(destination):
    return backend_type(destination) == 'drive'


def run(*args):
    try:
        result = subprocess.run(['rclone', *args], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=120, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('Drive operation timed out; inspect the job before retrying') from exc
    if result.returncode:
        raise RuntimeError('Drive operation failed: ' + result.stderr.decode('utf-8', 'replace')[-500:])
    return result.stdout


def inventory(destination):
    rows = json.loads(run('lsjson', '--recursive', '--hash', '--drive-skip-shortcuts', destination))
    if not isinstance(rows, list):
        raise RuntimeError('Drive returned an invalid inventory')
    return rows


def duplicates(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row['Path']].append(row)
    return {path: entries for path, entries in grouped.items() if len(entries) > 1}


def guard_duplicates(destination):
    rows = inventory(destination)
    found = duplicates(rows)
    if found:
        raise DuplicatesPaused(f'Drive has {len(found)} repeated paths; run erawan backup duplicates '
                               '--job NAME. Rename duplicate folders in Drive before continuing.')
    return rows


def free_bytes(destination):
    data = json.loads(run('about', '--json', split_remote(destination)[0] + ':'))
    free = data.get('free')
    if free is not None and (not isinstance(free, int) or isinstance(free, bool) or free < 0):
        raise RuntimeError('Drive returned an invalid free-space value')
    return free


def needed_bytes(rows, selected):
    """Conservative remaining allocation: skip matching sizes only when MD5 agrees."""
    present = {row['Path']: row for row in rows if not row.get('IsDir')}
    total = 0
    for path, size, md5 in selected:
        existing = present.get(path, {})
        if md5 and existing.get('Size') == size and existing.get('Hashes', {}).get('md5') == md5:
            continue
        total += size
    return total


def check_space(destination, required, accept=False):
    free = free_bytes(destination)
    if free is not None and free < required and not accept:
        raise ValueError(f'Drive free space {free:,} bytes is below the conservative remaining '
                         f'copy estimate {required:,}; use --accept-low-space for this run')
    return free


def delete_flags(mode='trash'):
    return ['--drive-use-trash=' + ('false' if mode == 'permanent' else 'true')]


def upload_limit(log_path, offset, code):
    # rclone drive.go shouldRetry wraps these as fserrors.FatalError; exit 7.
    if code != 7:
        return None
    found = None
    with log_path.open('rb') as stream:
        stream.seek(offset)
        for raw in stream:
            line = raw.decode('utf-8', 'replace')
            if 'storagequotaexceeded' in line.lower():
                raise StoragePaused('Drive storage quota exceeded; free space or increase storage before resuming')
            if any(text in line.lower() for text in ('upload limit', 'uploadlimitexceeded',
                                                      'userratelimitexceeded', 'rate limit')):
                found = found or line.strip()
    return found


def retry_delay(attempt):
    return min(3600 * 2 ** min(attempt, 3), 21600)


def selected_estimate(source, selected, rows):
    """Read local hashes only for size-matched candidates; remote sizes stay conservative."""
    from remote_source import RemoteSource, DockerSource
    present = {row['Path']: row for row in rows if not row.get('IsDir')}
    entries = []
    for virtual, original, size in selected:
        md5 = None
        candidate = present.get(virtual, {})
        if candidate.get('Size') == size and candidate.get('Hashes', {}).get('md5'):
            if not isinstance(source, RemoteSource) or isinstance(source, DockerSource):
                path = (Path(source.rclone_path) if isinstance(source, DockerSource) else source) / original
                if path.is_symlink():
                    md5 = hashlib.md5(os.fsencode(os.readlink(path))).hexdigest()
                else:
                    with path.open('rb') as stream:
                        md5 = hashlib.file_digest(stream, 'md5').hexdigest()
        entries.append((virtual, size, md5))
    return needed_bytes(rows, entries)


def preview_inventory(destination):
    try:
        result = subprocess.run(['rclone', 'lsjson', '--stat', '--drive-skip-shortcuts', destination],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=120, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('Drive destination inspection timed out') from exc
    if result.returncode == 3:  # rclone directory not found; the plan never creates it
        return []
    if result.returncode:
        raise RuntimeError('Cannot inspect Drive destination: ' + result.stderr.decode('utf-8', 'replace')[-300:])
    return inventory(destination)


def folder_id(destination):
    """Reject ambiguous ancestors too, rather than letting rclone pick a folder."""
    name, tail = split_remote(destination)
    parts = [part for part in tail.split('/') if part]
    result = None
    for end in range(1, len(parts) + 1):
        result = drive_folder_id(name + ':' + '/'.join(parts[:end]), flags=['--drive-skip-shortcuts'])
    if result is None:
        raise ValueError('Drive destinations require a dedicated folder')
    return result


def wait_for_limit(state, clock, sleep, status, log, *, newly_failed=True):
    """Persist retry timing so restarting the runner does not bypass the backoff."""
    from datetime import datetime, timezone
    path = state / 'drive-upload-limit.json'
    saved = json.loads(path.read_text()) if path.exists() else {'attempt': 0}
    if newly_failed:
        saved['deadline'] = clock() + retry_delay(saved['attempt'])
        saved['attempt'] += 1
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(saved) + '\n')
        temporary.replace(path)
    if 'deadline' not in saved:
        return
    deadline = saved['deadline']
    utc = datetime.fromtimestamp(deadline, timezone.utc).isoformat()
    local = datetime.fromtimestamp(deadline).astimezone().isoformat()
    status(state, phase='waiting_for_upload_limit', next_open_epoch=deadline, next_open=utc)
    log(state, f'Drive upload limit: next attempt {local} ({utc})')
    while clock() < deadline:
        sleep(max(0, min(3, deadline - clock())))


def clear_limit(state):
    (state / 'drive-upload-limit.json').unlink(missing_ok=True)


def create_folder(destination):
    """Create each missing component only after checking its parent for ambiguity."""
    name, tail = split_remote(destination)
    parts = [part for part in tail.split('/') if part]
    for end in range(1, len(parts) + 1):
        current = name + ':' + '/'.join(parts[:end])
        try:
            folder_id(current)
        except RuntimeError as exc:
            if 'no such folder' not in str(exc):
                raise
            run('mkdir', '--drive-skip-shortcuts', current)
            folder_id(current)
    return folder_id(destination)
