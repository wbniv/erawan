#!/usr/bin/env python3
"""List eligible files at or beyond the backup cursor by size."""

import argparse
from array import array
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import subprocess
from dataclasses import dataclass
from remote_source import RemoteSource, saved_allow_managed, source_from_location

BIN_DIR = Path(__file__).resolve().parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))
from size_projection import bar, direct_children, group_rows


BACKUP_PATH = Path(__file__).resolve().with_name('backup.py')
SPEC = importlib.util.spec_from_file_location('live_backup', BACKUP_PATH)
BACKUP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BACKUP)


def size_text(size):
    value = float(size)
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if value < 1024 or unit == 'TiB':
            return f'{value:,.0f} {unit}' if unit == 'B' else f'{value:,.1f} {unit}'
        value /= 1024


def load_sizes(state, catalog_path, count):
    try:
        scope = json.loads((state / 'scope.json').read_text())
        details = catalog_path.stat()
        if (scope['catalog_total'] != count or
            scope['catalog_size'] != details.st_size or
            scope['catalog_mtime_ns'] != details.st_mtime_ns):
            return None
        sizes = array('q')
        sizes.frombytes((state / 'scope-sizes.bin').read_bytes())
        return sizes if len(sizes) == count else None
    except (OSError, KeyError, ValueError):
        return None


def source_size(source, original):
    path = source / original
    return len(os.fsencode(os.readlink(path))) if path.is_symlink() else path.stat().st_size


def source_sha256(source, original):
    path = source / original
    digest = hashlib.sha256()
    if isinstance(source, RemoteSource):
        process = subprocess.Popen(['rclone', 'cat', BACKUP.transfer_path(str(path))], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        for chunk in iter(lambda: process.stdout.read(4 * 1024 * 1024), b''):
            digest.update(chunk)
        process.stdout.close()
        error = process.stderr.read(2048).decode('utf-8', 'replace')
        if process.wait():
            raise RuntimeError(f'Cannot hash remote source file: {error.strip()}')
    elif path.is_symlink():
        digest.update(os.fsencode(os.readlink(path)))
    else:
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b''):
                digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class Row:
    size: int
    index: int
    path: str
    stage: str
    selectable: bool = True


@dataclass(frozen=True)
class Snapshot:
    rows: list
    total_bytes: int
    cursor: int
    catalog_total: int
    exclusion_file: Path
    mode: str


def snapshot(state, *, review_copied=False):
    """Return the same ordered catalog view used by the CLI and watcher."""
    from catalog_revision import assert_ready
    assert_ready(state)
    status_path = state / 'status.json'
    status = json.loads(status_path.read_text())
    source = source_from_location(status['source'], allow_managed=saved_allow_managed(state))
    if isinstance(source, RemoteSource):
        source.load_inventory(state)
    excludes = Path(status['exclusion_file'])
    try:
        if status.get('require_mount'):
            BACKUP.check_source_mount(source, Path(status.get('source_mount') or status['source']),
                                      status.get('source_mount_device'))
        available = source.is_dir()
    except (OSError, RuntimeError, ValueError):
        available = False
    if not available and not review_copied:
        raise ValueError(f'source directory is unavailable: {source}')
    catalog_path = state / 'all.nul'
    catalog = [os.fsdecode(name) for name in catalog_path.read_bytes().split(b'\0') if name]
    sizes = load_sizes(state, catalog_path, len(catalog))
    if sizes is None and not available:
        raise ValueError('cached source sizes are unavailable while the source is offline')
    included = ({os.fsdecode(name) for name in (state / 'include.nul').read_bytes().split(b'\0')
                 if name} if review_copied else None)
    known = set(catalog) if review_copied else None
    for _ in range(3):
        status = json.loads(status_path.read_text())
        cursor = max(0, min(status.get('catalog_index') or 0, len(catalog)))
        raw, parsed = BACKUP.read_exclusions(excludes, source, known)
        rules = [(name, directory or (matcher is None and available and
                  (source / name).is_dir()), matcher) for name, directory, matcher in parsed]
        filters = status.get('selection_filters')
        rows = []
        start = 0 if review_copied else cursor
        batch_end = min(cursor + BACKUP.BATCH_SIZE, len(catalog))
        for index in range(start, len(catalog)):
            virtual = catalog[index]
            if included is not None and virtual not in included:
                continue
            original = BACKUP.original_path(virtual, source) if available else virtual
            if BACKUP.excluded_path(original, rules):
                continue
            if not review_copied and BACKUP.selection_reason(original, rules, source, filters):
                continue
            size = sizes[index] if sizes is not None else -1
            if size < 0:
                if not available:
                    continue
                size = source_size(source, original)
            selectable = available or not virtual.endswith('.rclonelink')
            rows.append(Row(size, index, original,
                            'INCLUDED' if review_copied else
                            'BATCH' if index < batch_end else 'QUEUED', selectable))
        if excludes.read_bytes() == raw:
            break
    else:
        raise ValueError('exclusions changed repeatedly while listing; refresh again')
    if not review_copied:
        latest = json.loads(status_path.read_text())
        cursor = max(cursor, min(latest.get('catalog_index') or 0, len(catalog)))
        rows = [row for row in rows if row.index >= cursor]
    rows.sort(key=lambda row: (-row.size, row.path))
    return Snapshot(rows, sum(row.size for row in rows), cursor, len(catalog),
                    excludes, 'copied' if review_copied else 'remaining')


def main():
    parser = argparse.ArgumentParser(prog='erawan backup remaining', description=__doc__)
    parser.add_argument('--state-dir', type=Path)
    parser.add_argument('--job', help='named job under ~/.local/state/erawan')
    parser.add_argument('--limit', type=int, metavar='N',
                        help='show only the N largest files (default: all)')
    parser.add_argument('--paths-only', action='store_true',
                        help='print only relative paths, one per line')
    parser.add_argument('--checksums', action='store_true',
                        help='append SHA-256 checksums for displayed files (reads their full contents)')
    parser.add_argument('--group-by-directory', action='store_true',
                        help='show largest top-level folders instead of individual files')
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error('--limit must be positive')
    if args.paths_only and args.checksums:
        parser.error('--checksums cannot be combined with --paths-only')
    if args.group_by_directory and (args.paths_only or args.checksums):
        parser.error('--group-by-directory cannot be combined with --paths-only or --checksums')

    try:
        state = BACKUP.resolve_state_dir(args.state_dir, args.job, auto_select=True)
    except ValueError as exc:
        parser.error(str(exc))
    result = snapshot(state)
    if args.group_by_directory:
        projection = group_rows(result.rows)
        groups = list(direct_children(projection))
        root_files = [row for row in result.rows if '/' not in row.path]
        if root_files:
            from size_projection import Group
            groups.append(Group('(root files)', 1, len(root_files),
                                sum(row.size for row in root_files), (),
                                sum(row.selectable for row in root_files)))
        groups.sort(key=lambda group: (-group.bytes, group.path))
        print(f'REMAINING AT CURSOR {result.cursor:,}/{result.catalog_total:,} '
              f'· {size_text(result.total_bytes)} · source lengths')
        print(f'{"FOLDER":<30} {"FILES":>9} {"BYTES":>12} {"SHARE":>7}  MAP')
        for group in groups[:args.limit]:
            percent = 100 * group.bytes / result.total_bytes if result.total_bytes else 0
            safe = (group.path + '/' if group.path != '(root files)' else group.path)
            safe = safe.replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
            print(f'{safe:<30} {group.files:>9,} {size_text(group.bytes):>12} '
                  f'{percent:>6.0f}%  {bar(group.bytes, result.total_bytes, 20)}')
        return
    source_text = json.loads((state / 'status.json').read_text())['source']
    source = source_from_location(source_text, allow_managed=saved_allow_managed(state))
    shown = result.rows[:args.limit] if args.limit is not None else result.rows

    if not args.paths_only:
        print(f'{len(result.rows):,} eligible files at or beyond cursor '
              f'{result.cursor:,}/{result.catalog_total:,}; '
              f'{size_text(result.total_bytes)} of source data', file=sys.stderr)
        if args.limit is not None:
            print(f'Showing the {len(shown):,} largest files.', file=sys.stderr)
        print(f'PATH is tab-separated field 3; use cut -f3 to extract it. '
              f'Copy paths into {result.exclusion_file}; sizes use source file lengths.',
              file=sys.stderr)
        print('BATCH means rclone may already be transferring that file. Final verification follows.',
              file=sys.stderr)
        columns = f'{"SIZE":>10}\t{"STAGE":<6}\tPATH'
        if args.checksums:
            columns += '\tSHA256'
        print(columns, file=sys.stderr)
    for row in shown:
        safe_name = row.path.replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
        if args.paths_only:
            print(safe_name)
        else:
            output = f'{size_text(row.size):>10}\t{row.stage:<6}\t{safe_name}'
            if args.checksums:
                output += f'\t{source_sha256(source, row.path)}'
            print(output)


if __name__ == '__main__':
    try:
        main()
    except BrokenPipeError:
        # A consumer such as `head` may close the pipe before all rows are written.
        with open(os.devnull, 'w') as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
        sys.exit(0)
    except (OSError, ValueError, KeyError) as error:
        print(f'Cannot list remaining files: {error}', file=sys.stderr)
        sys.exit(1)
