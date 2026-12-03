"""Hold replaced destination versions in a sibling quarantine for N days.

Quarantine is opt-in. With it off, every command line is unchanged and the
default stays immediate: a changed file overwrites its destination copy and
the prune phases delete excluded copies. With it on (slice 1), batch and final
copies gain ``--backup-dir Q/RUN/replaced``; the prune phases still delete.
"""

from __future__ import annotations

import calendar
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import time

from locations import backend_type, is_remote, join, parent, split_remote
from docker_endpoint import is_docker
from adb_endpoint import is_adb
from kdeconnect_endpoint import is_kdeconnect


MIN_DAYS, MAX_DAYS = 1, 365
RUN_PATTERN = re.compile(r'[0-9]{8}T[0-9]{6}Z-[0-9]{4}')
JOB_PATTERN = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]*')
BUCKET_DIRECTORY = '.erawan-quarantine'
PROBE_DIRECTORY = '.erawan-quarantine-probe'
# Bucket-style backends hold Q under the bucket (or share), beside the prefix.
BUCKET_KINDS = ('s3', 'b2', 'google cloud storage', 'gcs', 'azureblob', 'swift',
                'oracleobjectstorage', 'smb')
SERVER_SIDE = ('Moved (server-side)', 'Copied (server-side copy)')
TEXT_LINE = re.compile(r'^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d [A-Z]+\s*: (.+?): '
                       r'(Copied \([^)]*\)|Deleted|Moved \([^)]*\))\s*$')


def parse_days(value):
    days = int(value)
    if not MIN_DAYS <= days <= MAX_DAYS:
        raise ValueError(f'--quarantine-days must be {MIN_DAYS} to {MAX_DAYS}')
    return days


def destination_kind(dest):
    """The rclone backend type; the literal r2/aws-s3 fixtures count as S3."""
    if is_docker(dest):
        return 'docker'
    if is_adb(dest):
        return 'adb'
    if is_kdeconnect(dest):
        return 'kdeconnect'
    if not is_remote(dest):
        return 'local'
    kind = backend_type(dest)
    if not kind and split_remote(dest)[0] in ('r2', 'aws-s3'):
        kind = 's3'
    return kind


def s3_flags(kind):
    # Measured 2026-10-17 on AWS S3: without this, rclone tries CreateBucket for
    # the backup dir and exits 1 with IllegalLocationConstraintException.
    return ['--s3-no-check-bucket'] if kind == 's3' else []


def _within(inner, outer):
    if is_remote(inner) != is_remote(outer):
        return False
    if is_remote(inner):
        inner_name, inner_tail = split_remote(inner)
        outer_name, outer_tail = split_remote(outer)
        if inner_name != outer_name:
            return False
        inner_tail, outer_tail = inner_tail.strip('/'), outer_tail.strip('/')
        return (not outer_tail or inner_tail == outer_tail or
                inner_tail.startswith(outer_tail + '/'))
    return Path(inner).resolve().is_relative_to(Path(outer).resolve())


def overlaps(first, second):
    return _within(first, second) or _within(second, first)


def quarantine_root(dest, job, kind=None):
    """Return the sibling quarantine location, or refuse a configuration."""
    if not JOB_PATTERN.fullmatch(job or ''):
        raise ValueError('Quarantine needs a job name of letters, digits, _ or -; '
                         'use --job NAME')
    kind = destination_kind(dest) if kind is None else kind
    if kind == 'docker':
        raise ValueError('--quarantine-days applies to rclone destinations and '
                         'local directories, not docker:// destinations')
    if kind in ('adb', 'kdeconnect'):
        raise ValueError('An Android phone is a backup source only; it has no quarantine')
    if kind == 'local':
        return str(Path(dest).parent / f'{BUCKET_DIRECTORY}-{job}')
    name, tail = split_remote(dest)
    parts = [part for part in tail.split('/') if part]
    if kind in BUCKET_KINDS:
        if len(parts) < 2:
            bucket = f'{name}:{parts[0]}' if parts else f'{name}:'
            example = f'{bucket}/photos' if parts else f'{name}:BUCKET/photos'
            raise ValueError(f'{bucket} has no prefix to hold a sibling quarantine folder. '
                             f'Use a prefix such as {example}, then rerun.')
        root = f'{name}:{"/" if tail.startswith("/") else ""}{parts[0]}/{BUCKET_DIRECTORY}/{job}'
    else:
        if not parts:
            raise ValueError(f'{dest} is a remote root; choose a dedicated directory '
                             'so the quarantine folder can sit beside it.')
        root = join(parent(dest), f'{BUCKET_DIRECTORY}-{job}')
    if overlaps(root, dest):
        raise ValueError(f'Quarantine folder {root} overlaps the destination {dest}; '
                         'choose a destination outside .erawan-quarantine')
    return root


def check_root(root, dest, job, kind=None):
    """The purge and probe guard: Q must be exactly the computed sibling."""
    expected = quarantine_root(dest, job, kind)
    shape = (f'/{BUCKET_DIRECTORY}/{job}', f'/{BUCKET_DIRECTORY}-{job}',
             f':{BUCKET_DIRECTORY}-{job}')
    if root != expected or not root.endswith(shape):
        raise ValueError(f'Refusing quarantine operation: {root!r} is not exactly '
                         f'{expected!r} (.erawan-quarantine/<job>)')
    return root


def parse_text_line(line):
    """Read a plain-text rclone INFO line as a JSON-log-shaped record."""
    match = TEXT_LINE.match(line.strip())
    if not match:
        return None
    return {'object': match.group(1), 'msg': match.group(2)}


def classify(records, *, quarantine, server_side_source=False, move=False):
    """Pair each object record with a journal action, by phase not by message.

    On object stores rclone logs a move (a ``--backup-dir`` move or a prune
    ``move``) as ``Copied (server-side copy)`` then ``Deleted``; the local
    backend logs ``Moved (server-side)``. During a quarantine phase the first
    line for an object becomes one ``quarantine`` event and the rest of the
    pair is ``absorbed``: never a destination delete and never a transfer.

    ``move`` marks a prune move, where every object line belongs to the move;
    a lone ``Deleted`` means the identical copy was already held by an
    interrupted earlier attempt.
    """
    records = [item for item in records if isinstance(item.get('object'), str)]
    result = []
    quarantined = set()
    for position, item in enumerate(records):
        relative, message = item['object'], item.get('msg', '')
        if move:
            if not message.startswith(('Copied', 'Moved', 'Deleted')):
                continue
            action = 'absorbed' if relative in quarantined else 'quarantine'
            quarantined.add(relative)
            result.append((action, item))
            continue
        if not quarantine:
            action = ('copy' if message.startswith('Copied') else
                      'destination_delete' if message.startswith('Deleted') else None)
        elif message.startswith('Moved'):
            action = 'quarantine'
            quarantined.add(relative)
        elif message.startswith('Copied (server-side copy)') and (
                not server_side_source or any(
                    later.get('object') == relative and
                    later.get('msg', '').startswith(('Deleted', 'Copied'))
                    for later in records[position + 1:])):
            action = 'quarantine'
            quarantined.add(relative)
        elif message.startswith('Deleted'):
            action = 'absorbed' if relative in quarantined else 'destination_delete'
        elif message.startswith('Copied'):
            action = 'copy'
        else:
            action = None
        if action:
            result.append((action, item))
    return result


def _utc_name(epoch, number):
    return time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(epoch)) + f'-{number % 10000:04d}'


def run_epoch(name):
    return calendar.timegm(time.strptime(name[:16], '%Y%m%dT%H%M%SZ'))


def _connect(state):
    connection = sqlite3.connect(Path(state) / 'quarantine.sqlite3')
    connection.execute('CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, '
                       'name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, '
                       'created REAL NOT NULL, purged REAL)')
    connection.execute('CREATE TABLE IF NOT EXISTS items (run TEXT NOT NULL, '
                       'reason TEXT NOT NULL, path TEXT NOT NULL, bytes INTEGER, '
                       'time TEXT, PRIMARY KEY (run, reason, path))')
    # The rclone log lines a quarantine move produced, so the history and
    # deletions views can hide exactly those and still show a later real one.
    connection.execute('CREATE TABLE IF NOT EXISTS absorbed (run TEXT NOT NULL, '
                       'path TEXT NOT NULL, time TEXT NOT NULL, msg TEXT NOT NULL, '
                       'PRIMARY KEY (run, path, time, msg))')
    # A prune move retried after a failure reuses its run folder, so the copy
    # half that already landed is skipped instead of held twice.
    connection.execute('CREATE TABLE IF NOT EXISTS pending (key TEXT PRIMARY KEY, '
                       'version TEXT NOT NULL, run TEXT NOT NULL)')
    return connection


def summary(state):
    """Held objects and bytes per reason from the local index; never lists the remote."""
    result = {'objects': 0, 'bytes': 0, 'unknown_sizes': 0, 'oldest_run': None,
              'replaced': (0, 0), 'excluded': (0, 0)}
    path = Path(state) / 'quarantine.sqlite3'
    if not path.exists():
        return result
    connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        rows = connection.execute(
            'SELECT items.reason, COUNT(*), COALESCE(SUM(items.bytes), 0), '
            'COALESCE(SUM(items.bytes IS NULL), 0), MIN(items.run) FROM items '
            'JOIN runs ON runs.name = items.run WHERE runs.purged IS NULL '
            'GROUP BY items.reason').fetchall()
    except sqlite3.Error:
        return result
    finally:
        connection.close()
    for reason, objects, size, unknown, oldest in rows:
        result[reason] = (objects, size)
        result['objects'] += objects
        result['bytes'] += size
        result['unknown_sizes'] += unknown
        if result['oldest_run'] is None or oldest < result['oldest_run']:
            result['oldest_run'] = oldest
    return result


def display_line(path, when, message):
    """The line ``progress.log_lines`` renders for one JSON rclone record."""
    from datetime import datetime
    shown = datetime.fromisoformat(when).astimezone().strftime('%Y/%m/%d %H:%M:%S')
    return f'{shown} INFO  : {path}: {message}'


def absorbed_lines(state):
    """Display lines that belong to quarantine moves, not uploads or removals."""
    path = Path(state) / 'quarantine.sqlite3'
    if not path.exists():
        return frozenset()
    connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        rows = connection.execute('SELECT path, time, msg FROM absorbed').fetchall()
    except sqlite3.Error:
        return frozenset()
    finally:
        connection.close()
    lines = set()
    for relative, when, message in rows:
        try:
            lines.add(display_line(relative, when, message))
        except ValueError:
            continue
    return frozenset(lines)


def stamp():
    return time.strftime('%Y-%m-%d %H:%M:%S %Z')


class Quarantine:
    def __init__(self, state, dest, job, days, *, kind=None, clock=time.time,
                 root=None):
        self.state = Path(state)
        self.dest = str(dest)
        self.job = job
        self.days = parse_days(days)
        self.kind = destination_kind(dest) if kind is None else kind
        self.clock = clock
        self.root = quarantine_root(self.dest, job, self.kind) if root is None else root
        self.copied = set()  # copy events journaled since the caller reset it

    # Paths and flags -----------------------------------------------------

    def run_path(self, run, reason=None):
        if not RUN_PATTERN.fullmatch(run):
            raise ValueError(f'Refusing quarantine path for malformed run {run!r}')
        location = self.root.rstrip('/') + '/' + run
        return location + '/' + reason if reason else location

    def next_run(self, kind='copy'):
        """Allocate one run folder per rclone invocation."""
        connection = _connect(self.state)
        try:
            with connection:
                number = connection.execute(
                    'SELECT COALESCE(MAX(id), 0) + 1 FROM runs').fetchone()[0]
                now = self.clock()
                name = _utc_name(now, number)
                connection.execute('INSERT INTO runs (id, name, kind, created) '
                                   'VALUES (?, ?, ?, ?)', (number, name, kind, now))
        finally:
            connection.close()
        return name

    def copy_flags(self, run):
        return ['--backup-dir', self.run_path(run, 'replaced'), *s3_flags(self.kind)]

    def prune_run(self, key, version):
        """The run folder for one prune move; a retry of the same move reuses it."""
        connection = _connect(self.state)
        try:
            row = connection.execute(
                'SELECT pending.run FROM pending JOIN runs ON runs.name = pending.run '
                'WHERE pending.key=? AND pending.version=? AND runs.purged IS NULL',
                (key, version)).fetchone()
        finally:
            connection.close()
        if row:
            return row[0]
        run = self.next_run('prune')
        connection = _connect(self.state)
        try:
            with connection:
                connection.execute('INSERT OR REPLACE INTO pending VALUES (?, ?, ?)',
                                   (key, version, run))
        finally:
            connection.close()
        return run

    def finish_run(self, key):
        connection = _connect(self.state)
        try:
            with connection:
                connection.execute('DELETE FROM pending WHERE key=?', (key,))
        finally:
            connection.close()

    def move_command(self, common, manifest, run, direct=False, reason='excluded'):
        """``rclone move --files-from0 LIST DEST Q/RUN/excluded`` for a prune.

        The runner's shared flags are copied without any ``--max-delete``:
        measured on R2 and S3, a capped move exits 7 with objects in both
        places. The prune reservation database is the only ceiling.
        """
        base, skip = [], False
        for part in common:
            if skip:
                skip = False
                continue
            if part in ('--max-delete', '--max-delete-size'):
                skip = True
                continue
            if part.startswith(('--max-delete=', '--max-delete-size=')):
                continue
            base.append(part)
        return base + ['move', *(['--no-traverse'] if direct else []), *s3_flags(self.kind),
                       '--files-from0', str(manifest), self.dest,
                       self.run_path(run, reason)]

    def rclone(self, *arguments, timeout=600):
        # Built from scratch, never from the runner's common flags, so a
        # --max-delete can never reach a move (measured: it leaves objects in
        # both places).
        command = ['rclone', *arguments[:1], *s3_flags(self.kind), *arguments[1:]]
        return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=timeout, check=False)

    # Journal and index ---------------------------------------------------

    def journal(self, state, phase, run, items, reason='replaced', absorbed=(),
                known_sizes=None):
        """Append one quarantine event per object, then index it.

        An object already indexed for this run and reason (a retried move) is
        not journaled again. Sizes come from the log, then ``known_sizes``
        (the prune inventory), then one listing of this run folder.
        """
        connection = _connect(self.state)
        try:
            with connection:
                connection.executemany(
                    'INSERT OR IGNORE INTO absorbed VALUES (?, ?, ?, ?)',
                    [(run, relative, when, message) for relative, when, message in absorbed
                     if when])
            indexed = {row[0] for row in connection.execute(
                'SELECT path FROM items WHERE run=? AND reason=?', (run, reason))}
        finally:
            connection.close()
        fresh, seen = [], set(indexed)
        for relative, size, when in items:
            if relative not in seen:
                seen.add(relative)
                fresh.append((relative, size, when))
        items = fresh
        if not items:
            return
        known_sizes = known_sizes or {}
        items = [(relative, size if size is not None else known_sizes.get(relative), when)
                 for relative, size, when in items]
        missing = [relative for relative, size, _ in items if size is None]
        sizes = self.held_sizes(run, reason) if missing else {}
        with (Path(state) / 'events.jsonl').open('a', encoding='utf-8') as output:
            rows = []
            for relative, size, when in items:
                size = size if size is not None else sizes.get(relative)
                output.write(json.dumps({
                    'time': when or stamp(), 'action': 'quarantine', 'phase': phase,
                    'source_path': self.dest.rstrip('/') + '/' + relative,
                    'destination_path': self.run_path(run, reason) + '/' + relative,
                    'run': run, 'reason': reason, 'bytes': size,
                    'outcome': 'confirmed'}, ensure_ascii=False) + '\n')
                rows.append((run, reason, relative, size, when or stamp()))
        connection = _connect(self.state)
        try:
            with connection:
                connection.executemany('INSERT OR REPLACE INTO items VALUES (?, ?, ?, ?, ?)',
                                       rows)
        finally:
            connection.close()

    def held_sizes(self, run, reason):
        """List only this run's folder; the local backend's move log has no size."""
        try:
            result = self.rclone('lsjson', '--recursive', '--files-only',
                                 self.run_path(run, reason), timeout=120)
            if result.returncode:
                return {}
            return {entry['Path']: int(entry['Size']) for entry in json.loads(result.stdout)}
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
            return {}

    # Retention -----------------------------------------------------------

    def purge_run(self, run, destination_guard=None):
        """Purge exactly Q/RUN after checking the root and the run name."""
        check_root(self.root, self.dest, self.job, self.kind)
        target = self.run_path(run)
        if target != self.root.rstrip('/') + '/' + run:
            raise ValueError(f'Refusing to purge {target!r}')
        if destination_guard:
            destination_guard()
        result = self.rclone('purge', target)
        if result.returncode not in (0, 3):  # 3: directory not found
            raise RuntimeError(f'rclone purge {target} failed: {result.stderr.strip()[:300]}')

    def listed_runs(self):
        result = self.rclone('lsf', '--dirs-only', self.root, timeout=120)
        if result.returncode == 3:
            return set()
        if result.returncode:
            raise RuntimeError(f'Cannot list quarantine runs: {result.stderr.strip()[:300]}')
        return {line.rstrip('/') for line in result.stdout.splitlines() if line.strip()}

    def purge_expired(self, state, destination_guard=None, log=None):
        """Remove whole run folders older than N days, journaling each first."""
        check_root(self.root, self.dest, self.job, self.kind)
        now = self.clock()
        connection = _connect(self.state)
        try:
            indexed = {name: purged for name, purged in
                       connection.execute('SELECT name, purged FROM runs')}
        finally:
            connection.close()
        listed = self.listed_runs()
        candidates = listed | {name for name, purged in indexed.items() if purged is None}
        purged = []
        for run in sorted(candidates):
            if not RUN_PATTERN.fullmatch(run):
                if log:
                    log(f'Quarantine: left unexpected folder {self.root}/{run} in place')
                continue
            if now - run_epoch(run) <= self.days * 86400:
                continue
            self.purge_one(state, run, 'quarantine_purge', destination_guard,
                           remote=run in listed)
            purged.append(run)
        return purged

    def purge_one(self, state, run, phase, destination_guard=None, remote=True):
        """Journal, purge exactly Q/RUN through the guard, then mark the index."""
        check_root(self.root, self.dest, self.job, self.kind)
        self.run_path(run)  # refuses a malformed run name before anything else
        held = summary_for_run(self.state, run)
        with (Path(state) / 'events.jsonl').open('a', encoding='utf-8') as output:
            output.write(json.dumps({
                'time': stamp(), 'action': 'quarantine_purge', 'phase': phase,
                'destination_path': self.run_path(run), 'run': run,
                'objects': held[0], 'bytes': held[1], 'retention_days': self.days,
                'outcome': 'started'}, ensure_ascii=False) + '\n')
        if remote:
            self.purge_run(run, destination_guard)
        now = self.clock()
        connection = _connect(self.state)
        try:
            with connection:
                connection.execute('INSERT OR IGNORE INTO runs (name, kind, created) '
                                   'VALUES (?, ?, ?)', (run, 'copy', run_epoch(run)))
                connection.execute('UPDATE runs SET purged=? WHERE name=?', (now, run))
        finally:
            connection.close()

    # Probe ---------------------------------------------------------------

    def probe(self, destination_guard=None):
        """Move a disposable object from the destination into Q, then purge it.

        A leftover from an interrupted probe (the move is a copy then a delete)
        is removed first, on both sides.
        """
        findings = {}
        try:
            check_root(self.root, self.dest, self.job, self.kind)
        except ValueError as exc:
            return {'quarantine': f'unverified: ✗ {exc}'}
        live = join(self.dest, PROBE_DIRECTORY)
        stale = _stale_probe_runs(self.state)
        try:
            for run in stale:
                self.purge_run(run, destination_guard)
                _mark_purged(self.state, run, self.clock())
            if destination_guard:
                destination_guard()
            self.rclone('purge', live, timeout=120)
            run = self.next_run('probe')
            with tempfile.TemporaryDirectory(prefix='erawan-quarantine-') as temporary:
                sample = Path(temporary) / 'probe.txt'
                sample.write_bytes(b'Erawan quarantine probe\n')
                placed = self.rclone('copyto', str(sample), live + '/probe.txt', timeout=120)
                if placed.returncode:
                    raise RuntimeError(f'rclone exit {placed.returncode}: '
                                       f'{_last_error(placed.stderr)}')
                # The same shape as a prune move: a manifest relative to DEST.
                manifest = Path(temporary) / 'probe.nul'
                manifest.write_bytes(f'{PROBE_DIRECTORY}/probe.txt'.encode() + b'\0')
                if destination_guard:
                    destination_guard()
                moved = self.rclone('move', '--use-json-log', '--log-level', 'INFO',
                                    '--files-from0', str(manifest), self.dest,
                                    self.run_path(run, 'probe'), timeout=120)
            server_side = any(record.get('msg', '').startswith(SERVER_SIDE)
                              for record in _json_records(moved.stderr))
            if moved.returncode or not server_side:
                reason = (_last_error(moved.stderr) if moved.returncode else
                          'move not supported server-side')
                findings['quarantine'] = (
                    f'unverified: ✗ {self.dest} failed the move probe (rclone exit '
                    f'{moved.returncode}: {reason}). Quarantine needs server-side move or '
                    'copy; nothing moved · nothing deleted.')
            else:
                findings['quarantine'] = (f'ok: server-side move into {self.root} probed '
                                          f'{time.strftime("%H:%M", time.gmtime(self.clock()))} UTC')
            self.purge_run(run, destination_guard)
            _mark_purged(self.state, run, self.clock())
            self.rclone('purge', live, timeout=120)
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
            findings['quarantine'] = (f'unverified: ✗ {self.dest} failed the move probe ({exc}). '
                                      'Quarantine needs server-side move or copy; '
                                      'nothing moved · nothing deleted.')
        if self.kind == 's3':
            findings.update(self.versioning())
        return findings

    def versioning(self):
        """Warn on a versioned bucket: a move leaves the old version as well."""
        name, tail = split_remote(self.dest)
        bucket = f'{name}:{tail.strip("/").split("/", 1)[0]}'
        state, source = None, 'rclone backend versioning'
        try:
            result = self.rclone('backend', 'versioning', bucket, timeout=60)
            if result.returncode == 0:
                state = versioning_state(result.stdout)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if state is None:
            try:
                from s3_conditional import ConditionalStore
                store = ConditionalStore(self.dest)
                if store.provider == 'aws':
                    # GetBucketVersioning omits Status on a never-versioned bucket.
                    status = store.call('get-bucket-versioning').get('Status')
                    state = versioning_state(json.dumps(status or 'Unversioned'))
                    source = 'aws s3api get-bucket-versioning'
            except Exception:  # noqa: BLE001 - any failure means "could not read"
                state = None
        if state is None:
            return {'quarantine_versioning': (
                'unknown: ? the token cannot read bucket versioning. Held copies may be '
                'doubled by versions; this is not a statement that they are.')}
        if state == 'Enabled':
            return {'quarantine_versioning': (
                f'unverified: ! {bucket} has versioning enabled ({source}: '
                'Enabled). A move leaves the old version behind as well, so holding can cost '
                'up to twice the storage. Prefer a noncurrent-version expiry rule on this '
                'bucket, or turn quarantine off for this job.')}
        return {'quarantine_versioning': f'ok: bucket versioning {state.lower()}'}


VERSIONING_STATES = {'enabled': 'Enabled', 'suspended': 'Suspended',
                     'unversioned': 'Unversioned'}


def versioning_state(output):
    """Read ``rclone backend versioning`` output as Enabled, Suspended or Unversioned.

    rclone prints a JSON string, quotes included (measured on AWS S3:
    ``"Enabled"``). Anything else, empty or unparseable, is None: unknown,
    never a reason to report the bucket as safe.
    """
    text = (output or '').strip()
    try:
        value = json.loads(text)
    except ValueError:
        value = text.strip('"\' ')
    if not isinstance(value, str):
        return None
    return VERSIONING_STATES.get(value.strip().lower())


def summary_for_run(state, run):
    connection = _connect(state)
    try:
        return connection.execute('SELECT COUNT(*), COALESCE(SUM(bytes), 0) FROM items '
                                  'WHERE run=?', (run,)).fetchone()
    finally:
        connection.close()


def _stale_probe_runs(state):
    connection = _connect(state)
    try:
        return [name for (name,) in connection.execute(
            "SELECT name FROM runs WHERE kind='probe' AND purged IS NULL ORDER BY id")]
    finally:
        connection.close()


def _mark_purged(state, run, now):
    connection = _connect(state)
    try:
        with connection:
            connection.execute('UPDATE runs SET purged=? WHERE name=?', (now, run))
    finally:
        connection.close()


def _json_records(text):
    records = []
    for line in text.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            item = parse_text_line(line)
        if isinstance(item, dict):
            records.append(item)
    return records


def _last_error(text):
    for record in reversed(_json_records(text)):
        if record.get('level') in ('error', 'critical') or 'Failed' in record.get('msg', ''):
            return record.get('msg', '').strip()[:200]
    lines = [line for line in text.strip().splitlines() if line.strip()]
    return lines[-1][:200] if lines else 'no output'


def size_text(size):
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if size < 1000 or unit == 'TB':
            return f'{size:.0f} {unit}' if unit == 'B' else f'{size:.1f} {unit}'
        size /= 1000


def status_line(days, held):
    """The one-line status wording, with replaced and excluded counted apart."""
    if not days:
        return ('Quarantine: off · excluded copies are deleted immediately · '
                'changed files overwrite the old copy')
    replaced, excluded = held.get('replaced', (0, 0)), held.get('excluded', (0, 0))
    unknown = f' · {held["unknown_sizes"]:,} of unknown size' if held.get('unknown_sizes') else ''
    return (f'Quarantine: {days} days · replaced versions held: {replaced[0]:,} objects · '
            f'{size_text(replaced[1])} · excluded copies held: {excluded[0]:,} objects · '
            f'{size_text(excluded[1])}{unknown} · oldest run {held["oldest_run"] or "none"}')
