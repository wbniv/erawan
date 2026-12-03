#!/usr/bin/env python3
"""Cache exclusion-aware path and byte totals for a backup display."""

import argparse
from array import array
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import sys
from remote_source import RemoteSource, saved_allow_managed, source_from_location


SCRIPT = Path(__file__).resolve().with_name('backup.py')
SPEC = importlib.util.spec_from_file_location('live_backup', SCRIPT)
BACKUP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BACKUP)
RECORD = struct.Struct('<QQ')


def atomic_bytes(path, data):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_bytes(data)
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', type=Path, required=True)
    parser.add_argument('--no-wait', action='store_true',
                        help='exit at once, leaving the last published scope in place, '
                             'when another calculation holds the scope lock')
    args = parser.parse_args()
    state = args.state_dir
    from catalog_revision import assert_ready
    assert_ready(state)
    with (state / 'scope.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if args.no_wait else 0))
        except BlockingIOError:
            # Read-only callers (status, watch) never wait on a running calculation:
            # its atomic publish of scope.json is picked up on their next refresh.
            return
        status = json.loads((state / 'status.json').read_text())
        source = source_from_location(status['source'], allow_managed=saved_allow_managed(state))
        if isinstance(source, RemoteSource):
            source.load_inventory(state)
        excludes = Path(status['exclusion_file'])
        catalog_path = state / 'all.nul'
        catalog_stat = catalog_path.stat()
        raw, rules = BACKUP.prepared_rules(excludes, source)
        filters = status.get('selection_filters')
        version = BACKUP.selection_version(raw, filters)
        metadata_path = state / 'scope.json'
        if metadata_path.exists():
            try:
                cached = json.loads(metadata_path.read_text())
                if (cached['version'] == version and
                    cached['catalog_size'] == catalog_stat.st_size and
                    cached['catalog_mtime_ns'] == catalog_stat.st_mtime_ns and
                    (state / 'scope-prefix.bin').exists()):
                    return
            except (OSError, KeyError, ValueError):
                pass

        catalog = [os.fsdecode(item) for item in catalog_path.read_bytes().split(b'\0') if item]
        sizes_path = state / 'scope-sizes.bin'
        sizes = array('q')
        if sizes_path.exists():
            sizes.frombytes(sizes_path.read_bytes())
        if len(sizes) != len(catalog):
            sizes = array('q', [-1]) * len(catalog)

        prefix_tmp = state / 'scope-prefix.bin.tmp'
        included_files = 0
        included_bytes = 0
        with prefix_tmp.open('wb') as prefix:
            prefix.write(RECORD.pack(0, 0))
            for index, virtual in enumerate(catalog):
                original = BACKUP.original_path(virtual, source)
                if not BACKUP.selection_reason(original, rules, source, filters):
                    if sizes[index] < 0:
                        path = source / original
                        sizes[index] = (len(os.fsencode(os.readlink(path))) if path.is_symlink()
                                        else path.stat().st_size)
                    included_files += 1
                    included_bytes += sizes[index]
                prefix.write(RECORD.pack(included_files, included_bytes))

        # A concurrent edit makes this snapshot obsolete; the next refresh retries.
        current_catalog = catalog_path.stat()
        if (excludes.read_bytes() != raw or
            current_catalog.st_size != catalog_stat.st_size or
            current_catalog.st_mtime_ns != catalog_stat.st_mtime_ns):
            prefix_tmp.unlink()
            return
        atomic_bytes(sizes_path, sizes.tobytes())
        prefix_tmp.replace(state / 'scope-prefix.bin')
        metadata = {
            'version': version,
            'catalog_size': catalog_stat.st_size,
            'catalog_mtime_ns': catalog_stat.st_mtime_ns,
            'catalog_total': len(catalog),
            'included_files': included_files,
            'included_bytes': included_bytes,
            'excluded_files': len(catalog) - included_files,
        }
        atomic_bytes(metadata_path, (json.dumps(metadata, indent=2) + '\n').encode())


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        print(f'Cannot calculate backup scope: {error}', file=sys.stderr)
        sys.exit(1)
