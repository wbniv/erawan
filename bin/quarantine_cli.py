#!/usr/bin/env python3
"""List, restore or purge what a backup job's quarantine holds.

``list`` reads only the local index. ``restore`` moves excluded copies back
into the destination or copies held files out with ``--to``. ``purge``
previews whole run folders to remove and acts only with ``--apply``.
``lifecycle --print`` prints a provider rule and never applies it.
"""

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

import backup
import quarantine
from locations import is_remote, split_remote
from remote_source import RemoteSource, saved_allow_managed, source_from_location


class Refused(Exception):
    """A request that changes nothing, with the reason to show."""


def index_path(state):
    return Path(state) / 'quarantine.sqlite3'


def selector(state):
    """The --job or --state-dir words that name this job on a command line."""
    if state.parent == backup.named_state_root().resolve():
        return f'--job {state.name}'
    return f'--state-dir {state}'


def require_index(state):
    """Fail clearly when the index is gone, and name the command that rebuilds it."""
    path = index_path(state)
    try:
        if not path.is_file():
            raise sqlite3.OperationalError('missing')
        connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        try:
            connection.execute('SELECT run, reason, path, bytes FROM items LIMIT 1').fetchall()
            connection.execute('SELECT name, purged FROM runs LIMIT 1').fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise Refused(f'✗ The quarantine index {path} is missing or unreadable ({exc}).\n'
                      'Held objects are still under the quarantine folder on the remote. '
                      'Rebuild the index with:\n'
                      f'  erawan backup quarantine reindex {selector(state)} --apply') \
            from exc


def held_items(state, run=None):
    """Unpurged (run, reason, path, bytes) rows from the local index."""
    connection = sqlite3.connect(f'file:{index_path(state)}?mode=ro', uri=True)
    try:
        query = ('SELECT items.run, items.reason, items.path, items.bytes FROM items '
                 'JOIN runs ON runs.name = items.run WHERE runs.purged IS NULL')
        arguments = ()
        if run is not None:
            query += ' AND items.run = ?'
            arguments = (run,)
        return connection.execute(query + ' ORDER BY items.run, items.path',
                                  arguments).fetchall()
    finally:
        connection.close()


def job_context(state):
    binding = json.loads((state / 'job.json').read_text())
    options_path = state / 'options.json'
    options = json.loads(options_path.read_text()) if options_path.exists() else {}
    if not options.get('quarantine_days'):
        raise Refused(f'✗ Quarantine is off for {state.name}; nothing is held.')
    return binding, options


def expires(run, days):
    return time.strftime('%Y-%m-%d', time.gmtime(quarantine.run_epoch(run) + days * 86400))


def matcher(pattern):
    """The exclusion file's slash-aware glob syntax, for the user's pattern."""
    if pattern is None:
        return lambda path: True
    compiled = backup.compile_glob(pattern.rstrip('/'), pattern.endswith('/'))
    return lambda path: bool(compiled.fullmatch(path))


@contextmanager
def job_lock(state, waits='Restore and purge wait'):
    """Hold the runner's own lock, so no backup pass runs while files move."""
    with (state / 'runner.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused(f'✗ A backup pass for {state.name} is running. {waits} until it '
                          'stops; nothing changed.') from None
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def holder_for(state, binding, options, clock=time.time):
    return quarantine.Quarantine(state, binding['destination'], state.name,
                                 options['quarantine_days'], clock=clock)


def destination_guard_for(state, binding):
    """Check once that the bound endpoints are the job's, as the runner does."""
    source = source_from_location(binding['source'], allow_managed=saved_allow_managed(state))
    mount = Path(binding['destination_mount']) if binding.get('destination_mount') else None

    def guard():
        if mount is not None:
            backup.check_local_destination(binding['destination'], mount,
                                           allow_root=bool(binding.get('allow_root_dest')))
        backup.check_job_binding(state, source, binding['destination'],
                                 Path(binding['exclusion_file']),
                                 binding.get('require_mount', False), mount,
                                 binding.get('one_file_system', False))
    return source, guard


# list ---------------------------------------------------------------------

def list_command(state, pattern=None, clock=time.time):
    require_index(state)
    _, options = job_context(state)
    days = options['quarantine_days']
    now = clock()
    rows = held_items(state)
    if pattern is not None:
        match = matcher(pattern)
        selected = [row for row in rows if match(row[2])]
        lines = ['RUN                    REASON     BYTES        PATH']
        lines += [f'{run:<22} {reason:<10} {quarantine.size_text(size or 0):>10}   {path}'
                  for run, reason, path, size in selected]
        lines.append(f'{len(selected):,} held objects match {pattern}')
        return '\n'.join(lines)
    runs = {}
    for run, reason, _, size in rows:
        count, total = runs.get((run, reason), (0, 0))
        runs[(run, reason)] = (count + 1, total + (size or 0))
    lines = ['RUN                    REASON       OBJECTS      BYTES   HELD  EXPIRES (UTC)']
    for (run, reason), (count, total) in sorted(runs.items(), reverse=True):
        held = int((now - quarantine.run_epoch(run)) // 86400)
        lines.append(f'{run:<22} {reason:<10} {count:>9,} {quarantine.size_text(total):>10}'
                     f' {held:>4} d  {expires(run, days)}')
    names = {run for run, _ in runs}
    if names:
        oldest = min(names)
        next_count = sum(count for (run, _), (count, _) in runs.items() if run == oldest)
        tail = f' · next purge {expires(oldest, days)} ({next_count:,} objects)'
    else:
        tail = ' · nothing held'
    lines.append(f'{len(names):,} runs · {len(rows):,} objects · '
                 f'{quarantine.size_text(sum(size or 0 for *_, size in rows))}{tail}')
    return '\n'.join(lines)


# restore ------------------------------------------------------------------

def still_excluded(state, binding, options, source, path):
    """Name the exclude.txt rule and line that would quarantine PATH again.

    Each line is parsed by the runner's own parser and matched by its
    ``is_excluded``; size and age limits use ``selection_reason``.
    """
    exclusions = Path(binding['exclusion_file'])
    original = backup.original_path(path, source)
    raw = exclusions.read_bytes() if exclusions.exists() else b''
    for number, line in enumerate(raw.decode('utf-8').splitlines(), 1):
        if not line or line.startswith('#'):
            continue
        rules = backup.parse_exclusions(line.encode('utf-8'), source)
        if backup.is_excluded(original, rules, source):
            return f'rule {exclusions.name}:{number} {line}'
    filters = {key: options.get(key) for key in
               ('min_size', 'max_size', 'min_age', 'max_age', 'reference_time')}
    try:
        reason = backup.selection_reason(original, [], source, filters)
    except OSError:
        reason = None  # the source file is gone; no size or age limit applies
    return f'the job\'s {reason} limit' if reason else None


def write_manifest(directory, names):
    manifest = Path(directory) / f'list-{len(list(Path(directory).iterdir()))}.nul'
    manifest.write_bytes(b''.join(os.fsencode(name) + b'\0' for name in names))
    return manifest


def live_sizes(holder, location, names, directory):
    """Sizes of NAMES at LOCATION, by direct lookup rather than a listing."""
    if not names:
        return {}
    manifest = write_manifest(directory, names)
    result = holder.rclone('lsjson', '--recursive', '--files-only', '--no-traverse',
                           '--files-from0',
                           str(manifest), location, timeout=600)
    if result.returncode not in (0, 3):
        raise RuntimeError(f'Cannot inspect {location}: {result.stderr.strip()[:300]}')
    return ({entry['Path']: int(entry['Size']) for entry in json.loads(result.stdout or '[]')}
            if result.returncode == 0 else {})


def journal_restore(state, holder, run, reason, path, size, target, mode):
    with (state / 'events.jsonl').open('a', encoding='utf-8') as output:
        output.write(json.dumps({
            'time': quarantine.stamp(), 'action': 'restore', 'phase': 'quarantine_restore',
            'source_path': holder.run_path(run, reason) + '/' + path,
            'destination_path': target, 'run': run, 'reason': reason, 'bytes': size,
            'mode': mode, 'outcome': 'confirmed'}, ensure_ascii=False) + '\n')


def restore_command(state, pattern=None, run=None, force=False, to=None, clock=time.time):
    """Return the report lines; raise Refused when nothing may change."""
    require_index(state)
    binding, options = job_context(state)
    if pattern is None and run is None:
        raise Refused('✗ Name what to restore: a GLOB, --run RUN, or both.')
    if run is not None and not quarantine.RUN_PATTERN.fullmatch(run):
        raise Refused(f'✗ {run!r} is not a run name such as 20261017T120412Z-0001.')
    match = matcher(pattern)
    items = [row for row in held_items(state, run) if match(row[2])]
    if not items:
        raise Refused('✗ Nothing held matches' + (f' {pattern}' if pattern else '') +
                      (f' in run {run}' if run else '') + '; nothing changed.')
    if run is None:
        runs_by_path = {}
        for item_run, reason, path, _ in items:
            runs_by_path.setdefault(path, []).append(f'{item_run} ({reason})')
        ambiguous = {path: runs for path, runs in runs_by_path.items() if len(runs) > 1}
        if ambiguous:
            lines = [f'✗ {path} is held in {len(runs)} runs: {", ".join(runs)}'
                     for path, runs in sorted(ambiguous.items())[:5]]
            if len(ambiguous) > 5:
                lines.append(f'  … and {len(ambiguous) - 5:,} more paths')
            lines.append('Choose one with --run RUN; erawan backup quarantine list GLOB '
                         'shows every copy. Nothing changed.')
            raise Refused('\n'.join(lines))
    replaced = [item for item in items if item[1] == 'replaced']
    if replaced and to is None:
        raise Refused(
            f'✗ {len(replaced):,} replaced versions match. Replaced versions are never moved '
            'back in place: the next pass would overwrite them with the current source file. '
            'Add --to DIR to copy them out; nothing changed.')
    holder = holder_for(state, binding, options, clock)
    source, guard = destination_guard_for(state, binding)
    if isinstance(source, RemoteSource):
        source.load_inventory(state)
    with job_lock(state):
        guard()
        if to is not None:
            return copy_out(state, holder, items, Path(to).expanduser(), options, guard)
        return move_back(state, holder, binding, options, source, items, force, guard)


def copy_out(state, holder, items, target, options, guard):
    target.mkdir(parents=True, exist_ok=True)
    copied, skipped, total = 0, [], 0
    for run, reason, path, size in items:
        destination = target / path
        guard()
        result = holder.rclone('copyto', holder.run_path(run, reason) + '/' + path,
                               str(destination), timeout=None)
        actual = destination.stat().st_size if destination.is_file() else None
        if result.returncode or actual is None or (size is not None and actual != size):
            skipped.append(f'✗ {path}: copy failed or size differs '
                           f'(rclone exit {result.returncode})')
            continue
        journal_restore(state, holder, run, reason, path, actual, str(destination), 'copy_out')
        copied += 1
        total += actual
    days = options['quarantine_days']
    last = max(expires(run, days) for run, *_ in items)
    kind = ('previous versions' if all(item[1] == 'replaced' for item in items) else
            'held objects')
    lines = [f'✓ {copied:,} {kind} ({quarantine.size_text(total)}) copied out to {target}',
             f'  The quarantine copies stay until {last}. Replaced versions are never moved '
             'back in place: the next pass would overwrite them with the current source file.']
    lines += skipped
    return lines


def move_back(state, holder, binding, options, source, items, force, guard):
    refusals = []
    for _, _, path, _ in items:
        rule = still_excluded(state, binding, options, source, path)
        if rule:
            refusals.append(f'✗ {path} still excluded by {rule}')
    if refusals:
        lines = refusals[:5]
        if len(refusals) > 5:
            lines.append(f'  … and {len(refusals) - 5:,} more still-excluded paths')
        lines.append('The next pass would move it straight back into quarantine. '
                     'Edit the rule, then rerun.')
        lines.append(f'restored 0 of {len(items):,} objects · nothing changed')
        raise Refused('\n'.join(lines))
    dest = binding['destination']
    lines, skipped, failed = [], [], []
    with tempfile.TemporaryDirectory(prefix='erawan-restore-') as directory:
        occupied = live_sizes(holder, dest, [path for _, _, path, _ in items], directory)
        if occupied and not force:
            skipped += [(path, 'a live object already exists there') for path in occupied]
            items = [item for item in items if item[2] not in occupied]
        elif occupied:
            guard()
            run = holder.next_run('restore')
            manifest = write_manifest(directory, sorted(occupied))
            moved = holder_move(holder, manifest, dest, holder.run_path(run, 'replaced'))
            if moved.returncode:
                raise RuntimeError('Could not quarantine the live copies first '
                                   f'(rclone exit {moved.returncode}); nothing was restored. '
                                   f'{moved.stderr.strip()[:300]}')
            holder.journal(state, 'quarantine_restore', run,
                           [(path, size, None) for path, size in sorted(occupied.items())],
                           'replaced')
            lines.append(f'! {len(occupied):,} live objects quarantined first in run {run} '
                         '(--force)')
        restored, total = [], 0
        by_run = {}
        for run, reason, path, size in items:
            by_run.setdefault(run, []).append((path, size))
        for run, entries in sorted(by_run.items()):
            guard()
            manifest = write_manifest(directory, [path for path, _ in entries])
            moved = holder_move(holder, manifest, holder.run_path(run, 'excluded'), dest)
            sizes = live_sizes(holder, dest, [path for path, _ in entries], directory)
            for path, size in entries:
                actual = sizes.get(path)
                if actual is None or (size is not None and actual != size):
                    failed.append(f'✗ {path}: not at the destination with the held size after '
                                  f'the move (rclone exit {moved.returncode}); it stays indexed. '
                                  'A provider lifecycle rule may already have expired it: run '
                                  f'erawan backup quarantine reindex {selector(state)} to '
                                  'reconcile the index')
                    continue
                journal_restore(state, holder, run, 'excluded', path, actual,
                                dest.rstrip('/') + '/' + path, 'move_back')
                restored.append((run, path))
                total += actual
        drop_items(state, restored)
    lines.insert(0, f'✓ {len(restored):,} objects ({quarantine.size_text(total)}) moved back '
                    f'to {dest}/ · checked by size')
    if skipped:
        reasons = sorted({reason for _, reason in skipped})
        lines.append(f'! {len(skipped):,} skipped: ' + '; '.join(reasons) +
                     ('. --force quarantines the live copy first'
                      if any(reason.startswith('a live object') for reason in reasons) else ''))
        lines += [f'  {path}: {reason}' for path, reason in skipped[:20]]
    return lines + failed


def holder_move(holder, manifest, source, target):
    # Built from scratch: never --max-delete, always --s3-no-check-bucket on S3.
    return holder.rclone('move', '--use-json-log', '--log-level', 'INFO',
                         '--files-from0', str(manifest), source, target, timeout=None)


def drop_items(state, restored):
    connection = sqlite3.connect(index_path(state))
    try:
        with connection:
            connection.executemany(
                "DELETE FROM items WHERE run=? AND reason='excluded' AND path=?", restored)
    finally:
        connection.close()


# lifecycle ----------------------------------------------------------------

def config_section(destination):
    """The remote's rclone config section from the file, without running rclone."""
    import configparser
    name, _ = split_remote(destination)
    path = Path(os.environ.get('RCLONE_CONFIG') or
                Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) /
                'rclone' / 'rclone.conf')
    config = configparser.ConfigParser(interpolation=None)
    try:
        config.read_string(path.read_text())
        return dict(config[name])
    except (OSError, UnicodeError, configparser.Error, KeyError):
        raise Refused(f'✗ Cannot read the type of remote {name} from {path} without running '
                      'rclone (missing, encrypted or unreadable); nothing printed.') from None


def config_kind(destination):
    return config_section(destination).get('type', '').lower()


def lifecycle_command(state):
    """A prefix-scoped S3 lifecycle rule for this job's quarantine; print only."""
    binding, options = job_context(state)
    destination = binding['destination']
    if not is_remote(destination):
        raise Refused(f'✗ {destination} is not a bucket; lifecycle rules apply to S3 and R2 '
                      'destinations only.')
    kind = config_kind(destination)
    if kind != 's3':
        raise Refused(f'✗ {destination} is an rclone {kind or "unknown"} remote; lifecycle '
                      'rules apply to S3 and R2 destinations only.')
    root = quarantine.quarantine_root(destination, state.name, kind)
    bucket = split_remote(destination)[1].strip('/').split('/', 1)[0]
    prefix = split_remote(root)[1].strip('/')[len(bucket) + 1:] + '/'
    days = options['quarantine_days']
    rules = {'Rules': [{'ID': f'erawan-quarantine-{state.name}',
                        'Filter': {'Prefix': prefix}, 'Status': 'Enabled',
                        'Expiration': {'Days': days}}]}
    notes = [
        f'Erawan never applies this rule. It expires {bucket}/{prefix} after {days} days.',
        'Putting a lifecycle configuration replaces the bucket\'s whole rule set. Save the '
        'existing rules first with',
        f'  aws s3api get-bucket-lifecycle-configuration --bucket {bucket}'
        '  (add --endpoint-url for R2)',
        'and merge this rule into them before put-bucket-lifecycle-configuration.',
        'Age counts from LastModified, which a move resets (measured on R2 and S3), so the '
        f'{days} days run from quarantine time.',
        'The provider then deletes held objects on its own: quarantine list can still show '
        'objects it has expired, and restoring one fails its size check. Run erawan backup '
        f'quarantine reindex {selector(state)} to reconcile the index with the bucket.']
    return json.dumps(rules, indent=2), notes


# reindex ------------------------------------------------------------------

REASONS = ('replaced', 'excluded')


def classify_listing(listing):
    """Split ``(path, size, time)`` rows into recognized held objects and the rest."""
    recognized, unrecognized = {}, []
    for path, size, when in listing:
        parts = path.split('/', 2)
        if (len(parts) == 3 and quarantine.RUN_PATTERN.fullmatch(parts[0]) and
                parts[1] in REASONS and parts[2]):
            recognized[(parts[0], parts[1], parts[2])] = (size, when)
        else:
            unrecognized.append(path)
    return recognized, unrecognized


def compare(listing, items, runs):
    """Reconcile one listing of Q with the index; a pure function of both.

    ``items`` are ``(run, reason, path, bytes)`` rows of every run and
    ``runs`` maps run name to its ``purged`` stamp (None while held). The
    bucket is the truth: a run the index marks purged that still has files is
    held again and its files are adopted.
    """
    recognized, unrecognized = classify_listing(listing)
    held = {(run, reason, path): size for run, reason, path, size in items
            if run in runs and runs[run] is None}
    adopted = sorted(key for key in recognized if key not in held)
    expired = sorted(key for key in held if key not in recognized)
    resized = sorted(key for key in held if key in recognized and
                     recognized[key][0] != held[key])
    unchanged = len(held) - len(expired) - len(resized)
    folders = {path.split('/', 1)[0] for path, _, _ in listing}
    revived = sorted({run for run, _, _ in adopted if runs.get(run, None) is not None})
    emptied = sorted(run for run, purged in runs.items()
                     if purged is None and run not in folders and
                     not any(key[0] == run for key in held if key not in expired))
    return {'recognized': recognized, 'unrecognized': unrecognized, 'held': held,
            'adopted': adopted, 'expired': expired, 'resized': resized,
            'unchanged': unchanged, 'revived': revived, 'emptied': emptied,
            'files': len(listing),
            'run_folders': len({run for run, _, _ in recognized})}


def read_index(state):
    """Every item and run, or None when the file is missing or unreadable."""
    path = index_path(state)
    if not path.is_file():
        return None, 'no such file'
    try:
        connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        try:
            items = connection.execute('SELECT run, reason, path, bytes FROM items').fetchall()
            runs = dict(connection.execute('SELECT name, purged FROM runs').fetchall())
        finally:
            connection.close()
    except sqlite3.Error as exc:
        return None, str(exc)
    return (items, runs), None


def reindex_target(state, binding, options):
    """Q and a holder for it, learned without starting any process but rclone lsjson."""
    destination = binding['destination']
    if is_remote(destination):
        section = config_section(destination)
        identity = binding.get('destination_remote_identity')
        if identity and {key: section.get(key, '') for key in identity} != identity:
            raise Refused(f'✗ The rclone remote for {destination} no longer matches this job; '
                          'nothing was listed or changed.')
        kind = section.get('type', '').lower()
    else:
        kind = 'local'
    return quarantine.Quarantine(state, destination, state.name, options['quarantine_days'],
                                 kind=kind)


def list_quarantine(holder):
    result = holder.rclone('lsjson', '--recursive', '--files-only', holder.root, timeout=None)
    if result.returncode == 3:
        return []
    if result.returncode:
        raise RuntimeError(f'Cannot list {holder.root}: {result.stderr.strip()[:300]}')
    return [(entry['Path'], int(entry['Size']), entry.get('ModTime'))
            for entry in json.loads(result.stdout or '[]')]


def run_counts(keys):
    counts = {}
    for run, reason, _ in keys:
        counts[(run, reason)] = counts.get((run, reason), 0) + 1
    return counts


def reindex_command(state, apply=False, clock=time.time):
    binding, options = job_context(state)
    holder = reindex_target(state, binding, options)
    with job_lock(state, 'Reindex waits'):
        listing = list_quarantine(holder)
        index, problem = read_index(state)
        items, runs = index if index is not None else ([], {})
        result = compare(listing, items, runs)
        recognized = result['recognized']
        after_keys = set(result['held']) - set(result['expired']) | set(result['adopted'])
        size_after = sum(recognized[key][0] if key in recognized else (result['held'][key] or 0)
                         for key in after_keys)
        after = (f'after: {len({key[0] for key in after_keys}):,} runs · '
                 f'{len(after_keys):,} objects · {quarantine.size_text(size_after)}')
        lines = [f'Listing {holder.root}/ (read-only: one listing, nothing moved, copied or '
                 'deleted)']
        if index is None:
            adopted_size = sum(size for size, _ in recognized.values())
            summary = (f'adopted {len(recognized):,} objects ({quarantine.size_text(adopted_size)})'
                       f' in {result["run_folders"]:,} runs · '
                       f'{len(result["unrecognized"]):,} unrecognized files left untouched')
            if not apply:
                return lines + [
                    f'  No readable index at {index_path(state)} ({problem}).',
                    f'  --apply will {"move it aside and " if index_path(state).exists() else ""}'
                    f'create a new one: {summary}',
                    'Preview only: nothing was written.']
            moved = rebuild_index(state, clock)
            write_index(state, holder, result, clock)
            journal_reindex(state, holder, result, rebuilt=True, moved_aside=moved)
            out = []
            if moved:
                out.append(f'! the index is unreadable: moved aside to {moved} (never deleted)')
            else:
                out.append('! no index found: building a new one')
            return out + [f'✓ new index built: {summary}',
                          'Past move lines are not rebuilt, so backup history and deletions '
                          'may show the delete half of an old quarantine move.']
        lines += report_lines(result)
        lines.append(f'  {after}')
        if not apply:
            return lines + ['Preview only: the index is unchanged. Add --apply to write it.']
        write_index(state, holder, result, clock)
        journal_reindex(state, holder, result, rebuilt=False, moved_aside=None)
        return [f'✓ index updated: expired {len(result["expired"]):,} · adopted '
                f'{len(result["adopted"]):,} · resized {len(result["resized"]):,} · '
                f'unrecognized {len(result["unrecognized"]):,} (journaled as one reindex event)']


def report_lines(result):
    recognized, held = result['recognized'], result['held']
    before = run_counts(held)
    after = run_counts(set(held) - set(result['expired']) | set(result['adopted']))
    lines = [f'  {result["files"]:,} files in {result["run_folders"]:,} run folders · '
             f'index holds {len(held):,} objects']

    def touched(keys):
        return [f'    {run}  {reason}  {before.get((run, reason), 0):,} → '
                f'{after.get((run, reason), 0):,} objects'
                for run, reason in sorted({(key[0], key[1]) for key in keys})]

    expired_size = sum(held[key] or 0 for key in result['expired'])
    adopted_size = sum(recognized[key][0] for key in result['adopted'])
    lines.append(f'  expired       {len(result["expired"]):,} objects  '
                 f'{quarantine.size_text(expired_size)}  in the index, gone from the bucket '
                 '(a lifecycle rule or a manual delete)')
    lines += touched(result['expired'])
    lines.append(f'  adopted       {len(result["adopted"]):,} objects  '
                 f'{quarantine.size_text(adopted_size)}  in the bucket, not in the index')
    lines += touched(result['adopted'])
    if result['revived']:
        lines.append('    held again (the index had marked them purged): ' +
                     ', '.join(result['revived']))
    lines.append(f'  resized       {len(result["resized"]):,} objects  size differs: the index '
                 "takes the bucket's size")
    for run, reason, path in result['resized'][:10]:
        old = held[(run, reason, path)]
        lines.append(f'    {run}  {reason}  {path}  '
                     f'{"unknown" if old is None else f"{old:,}"} → '
                     f'{recognized[(run, reason, path)][0]:,} B')
    lines.append(f'  unrecognized  {len(result["unrecognized"]):,} files  not under RUN/replaced '
                 'or RUN/excluded: counted, never indexed, never touched')
    return lines


def rebuild_index(state, clock):
    """Move an unreadable index aside, never deleting it; the caller recreates it."""
    path = index_path(state)
    if not path.exists():
        return None
    stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(clock()))
    target = path.with_name(f'{path.name}.corrupt-{stamp}')
    path.rename(target)
    for suffix in ('-journal', '-wal', '-shm'):
        sidecar = path.with_name(path.name + suffix)
        if sidecar.exists():
            sidecar.rename(target.with_name(target.name + suffix))
    return target.name


def write_index(state, holder, result, clock):
    recognized = result['recognized']
    connection = quarantine._connect(state)  # creates the schema on a fresh file
    try:
        with connection:
            for run in result['revived']:
                connection.execute('DELETE FROM items WHERE run=?', (run,))
                connection.execute('UPDATE runs SET purged=NULL WHERE name=?', (run,))
            for run, reason, path in result['expired']:
                connection.execute('DELETE FROM items WHERE run=? AND reason=? AND path=?',
                                   (run, reason, path))
            for key in list(result['adopted']) + list(result['resized']):
                run, reason, path = key
                size, when = recognized[key]
                connection.execute('INSERT OR IGNORE INTO runs (name, kind, created) '
                                   'VALUES (?, ?, ?)',
                                   (run, 'adopted', quarantine.run_epoch(run)))
                connection.execute('INSERT OR REPLACE INTO items VALUES (?, ?, ?, ?, ?)',
                                   (run, reason, path, size, when or quarantine.stamp()))
            now = clock()
            for run in result['emptied']:
                connection.execute('UPDATE runs SET purged=? WHERE name=? AND purged IS NULL',
                                   (now, run))
    finally:
        connection.close()


def journal_reindex(state, holder, result, rebuilt, moved_aside):
    with (state / 'events.jsonl').open('a', encoding='utf-8') as output:
        output.write(json.dumps({
            'time': quarantine.stamp(), 'action': 'reindex', 'phase': 'quarantine_reindex',
            'destination_path': holder.root, 'files': result['files'],
            'adopted': len(result['adopted']), 'expired': len(result['expired']),
            'resized': len(result['resized']), 'unchanged': result['unchanged'],
            'unrecognized': len(result['unrecognized']), 'held_again': result['revived'],
            'runs_closed': result['emptied'], 'rebuilt': rebuilt,
            'moved_aside': moved_aside, 'outcome': 'confirmed'}, ensure_ascii=False) + '\n')


# purge --------------------------------------------------------------------

def purge_command(state, run=None, older_than=None, everything=False, apply=False,
                  clock=time.time):
    require_index(state)
    binding, options = job_context(state)
    if sum(value is not None and value is not False
           for value in (run, older_than, everything or None)) != 1:
        raise Refused('✗ Choose exactly one of --run RUN, --older-than DAYS or --all.')
    if run is not None and not quarantine.RUN_PATTERN.fullmatch(run):
        raise Refused(f'✗ {run!r} is not a run name such as 20261017T120412Z-0001.')
    now = clock()
    connection = sqlite3.connect(f'file:{index_path(state)}?mode=ro', uri=True)
    try:
        runs = [name for (name,) in connection.execute(
            "SELECT name FROM runs WHERE purged IS NULL AND kind != 'probe' ORDER BY name")]
    finally:
        connection.close()
    if run is not None:
        selected = [name for name in runs if name == run]
    elif older_than is not None:
        selected = [name for name in runs
                    if now - quarantine.run_epoch(name) > older_than * 86400]
    else:
        selected = runs
    if not selected:
        return ['Nothing to purge; nothing changed.']
    counts = {}
    for item_run, _, _, size in held_items(state):
        count, total = counts.get(item_run, (0, 0))
        counts[item_run] = (count + 1, total + (size or 0))
    objects = sum(counts.get(name, (0, 0))[0] for name in selected)
    size = sum(counts.get(name, (0, 0))[1] for name in selected)
    lines = [f'  {name}  {counts.get(name, (0, 0))[0]:,} objects  '
             f'{quarantine.size_text(counts.get(name, (0, 0))[1])}' for name in selected]
    summary = (f'{len(selected):,} run folders · {objects:,} objects · '
               f'{quarantine.size_text(size)}')
    if not apply:
        return lines + [f'Would purge {summary}. Add --apply to delete them permanently; '
                        'nothing changed.']
    holder = holder_for(state, binding, options, clock)
    _, guard = destination_guard_for(state, binding)
    with job_lock(state):
        guard()
        for name in selected:
            holder.purge_one(state, name, 'quarantine_purge_manual', guard)
    return lines + [f'✓ Purged {summary}.']


def main(argv=None, clock=time.time):
    parser = argparse.ArgumentParser(prog='erawan backup quarantine', description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument('--job', help='saved job name')
    shared.add_argument('--state-dir', type=Path, help='saved job state directory')
    listing = commands.add_parser(
        'list', parents=[shared], prog='erawan backup quarantine list',
        help='show held runs from the local index; never lists the remote',
        description='Show held runs, or held objects matching GLOB, from the local index. '
                    'Makes no rclone call.')
    listing.add_argument('glob', nargs='?', metavar='GLOB',
                         help='exclusion-file glob syntax, such as notes/**')
    restore = commands.add_parser(
        'restore', parents=[shared], prog='erawan backup quarantine restore',
        help='move excluded copies back, or copy held files out with --to',
        description='Move excluded copies back into the destination, or copy held files out '
                    'with --to. Refuses paths an exclusion rule still matches, occupied '
                    'targets without --force, replaced versions without --to, and a path '
                    'held in several runs without --run.')
    restore.add_argument('glob', nargs='?', metavar='GLOB',
                         help='exclusion-file glob syntax, such as notes/**')
    restore.add_argument('--run', help='restore only from this run folder')
    restore.add_argument('--force', action='store_true',
                         help='quarantine an existing live copy first, then restore over it')
    restore.add_argument('--to', type=Path, metavar='DIR',
                         help='copy held files out to DIR; required for replaced versions')
    purge = commands.add_parser(
        'purge', parents=[shared], prog='erawan backup quarantine purge',
        help='preview, then with --apply delete, whole run folders',
        description='Preview whole run folders to delete; --apply deletes them permanently.')
    choice = purge.add_mutually_exclusive_group(required=True)
    choice.add_argument('--run', help='one run folder')
    choice.add_argument('--older-than', type=int, metavar='DAYS',
                        help='run folders held longer than DAYS')
    choice.add_argument('--all', action='store_true', help='every run folder of this job')
    purge.add_argument('--apply', action='store_true',
                       help='delete the previewed run folders; default is a dry run')
    lifecycle = commands.add_parser(
        'lifecycle', parents=[shared], prog='erawan backup quarantine lifecycle',
        help='print a prefix-scoped S3 lifecycle rule for the quarantine; never applies it',
        description='Print an S3 lifecycle rule that expires this job\'s quarantine prefix '
                    'after the retention period. Erawan never applies it and makes no '
                    'network call.')
    lifecycle.add_argument('--print', dest='print_rule', action='store_true', required=True,
                           help='print the rule JSON on stdout and the caveats on stderr')
    reindex = commands.add_parser(
        'reindex', parents=[shared], prog='erawan backup quarantine reindex',
        help='rebuild or reconcile the local index from one read-only listing',
        description='List the quarantine folder once, read-only, and compare it with the '
                    'local index: adopted, expired, resized and unrecognized files. Previews '
                    'by default; --apply writes the index, moving an unreadable one aside.')
    reindex.add_argument('--apply', action='store_true',
                         help='write the index; default is a preview that changes nothing')
    args = parser.parse_args(argv)
    try:
        state = backup.resolve_state_dir(args.state_dir, args.job, auto_select=True)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        if args.command == 'list':
            print(list_command(state, args.glob, clock))
        elif args.command == 'reindex':
            print('\n'.join(reindex_command(state, args.apply, clock)))
        elif args.command == 'lifecycle':
            rule, notes = lifecycle_command(state)
            print(rule)
            print('\n'.join(notes), file=sys.stderr)
        elif args.command == 'restore':
            lines = restore_command(state, args.glob, args.run, args.force, args.to, clock)
            print('\n'.join(lines))
            if any(line.startswith('✗') for line in lines):
                return 1
        else:
            if args.older_than is not None and args.older_than < 0:
                parser.error('--older-than must be zero or greater')
            print('\n'.join(purge_command(state, args.run, args.older_than, args.all,
                                          args.apply, clock)))
    except Refused as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f'✗ {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
