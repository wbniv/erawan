"""Copy an Android phone folder to a local or mounted directory.

The phone engine for every ``PhoneSource``: ``adb://`` over USB and
``kdeconnect://`` over Wi-Fi (whose own copy step is in ``kdeconnect_transport``).
The rclone runner is left intact. This engine shares the job binding, the
exclusion syntax, the size and age filters, status, events and the catalog
with it. Each source's ``fetch`` copies one batch into a private staging folder
on the destination filesystem and returns the source SHA-256 of each file; a
copy is moved into place only after its own SHA-256 equals that. Nothing is
ever written to or deleted from the phone.

For ``adb://``, ``fetch`` (below) hashes each batch on the phone with toybox
``sha256sum`` and copies with ``adb exec-out tar`` (small files) or
``adb pull -a`` (large files); the catalog is one ``find`` pass on the phone.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import stat
import sys
import time

import adb_endpoint
from adb_endpoint import PhoneEndpointChanged, PhoneUnavailable

BATCH_FILES = 64
BATCH_BYTES = 1024 * 1024 * 1024
STAGING = '.erawan-partial'
VERIFIED = 'phone-verified.json'


def refuse_options(args, options):
    """The phone route supports the core job; refuse what it does not enforce."""
    if args.delete_source_after_verify:
        raise ValueError('An Android phone source is never deleted from; '
                         '--delete-source-after-verify is unavailable')
    if not args.verify or args.verify_mode == 'size':
        raise ValueError('An Android phone source is always verified by SHA-256 of every file; '
                         'leave --verify on and choose --verify-mode auto, hash or content')
    for key, flag in (('quarantine_days', '--quarantine-days'), ('daily_cap', '--daily-cap'),
                      ('window', '--window'), ('bwlimit', '--bwlimit'),
                      ('max_prune_files', '--max-prune-files'),
                      ('max_prune_bytes', '--max-prune-bytes'),
                      ('chunk_size', '--chunk-size'),
                      ('upload_concurrency', '--upload-concurrency')):
        if options.get(key) is not None:
            raise ValueError(f'{flag} is not available for an Android phone source yet')
    if args.transfers is not None or args.checkers is not None:
        raise ValueError('An Android phone source copies one batch at a time; '
                         '--transfers and --checkers do not apply')
    if args.require_mount or args.one_file_system:
        raise ValueError('--require-mount and --one-file-system apply only to local sources')


def destination(args, state, excludes, backup):
    """A dedicated local directory on a mounted filesystem, as for local sources."""
    if not Path(args.dest).is_absolute():
        raise ValueError('An Android phone source copies to a local or mounted directory for '
                         'now; give an absolute --dest path')
    dest = Path(args.dest).resolve()
    mount, device = backup.local_destination(dest, args.dest_mount,
                                             getattr(args, 'allow_root_dest', False), state)
    if state.is_relative_to(dest) or excludes.is_relative_to(dest):
        raise ValueError('Local --dest must be separate from state and exclusion file')
    return dest, mount, device


def check_binding(state, source, dest, excludes, root_dest=False):
    """Compare with a saved job binding without writing; the wizard calls this too.

    ``root_dest``: DEST is on the system disk by --allow-root-dest. The key is
    added only then, so other phone jobs keep their bindings unchanged.
    """
    binding = {'source': source.location, 'destination': str(dest),
               'exclusion_file': str(excludes), 'transport': source.transport,
               source.identity_key: source.identity}
    if root_dest:
        binding['allow_root_dest'] = True
    path = state / 'job.json'
    if path.exists():
        previous = json.loads(path.read_text())
        saved = previous.get(source.identity_key)
        if saved is not None and saved != source.identity and \
                previous.get('source') == binding['source']:
            raise PhoneEndpointChanged(
                f'the phone behind {source.requested_location} changed.\n'
                f'  started with  {saved}\n'
                f'  now attached  {source.identity}')
        if previous != binding:
            raise ValueError(f'{state} belongs to a different backup job; use a new --state-dir')
    elif (state / 'all.nul').exists() or (state / 'cursor.txt').exists():
        raise ValueError(f'{state} contains unbound backup state; use a new --state-dir')
    return binding


def bind(state, source, dest, excludes, backup, root_dest=False):
    binding = check_binding(state, source, dest, excludes, root_dest)
    if not (state / 'job.json').exists():
        backup.atomic_json(state / 'job.json', binding)
    return binding


def load_verified(state):
    path = state / VERIFIED
    return json.loads(path.read_text()) if path.exists() else {}


def is_done(relative, record, verified, dest):
    saved = verified.get(relative)
    if not saved or saved.get('size') != record['size'] or \
            saved.get('modified') != record['modified']:
        return False
    try:
        details = (dest / relative).lstat()
    except OSError:
        return False
    return stat.S_ISREG(details.st_mode) and details.st_size == record['size']


def batches(names, inventory):
    batch, used = [], 0
    for name in names:
        size = inventory[name]['size']
        if batch and (len(batch) >= BATCH_FILES or used + size > BATCH_BYTES):
            yield batch
            batch, used = [], 0
        batch.append(name)
        used += size
    if batch:
        yield batch


def append_event(state, action, phase, relative, source, dest, byte_count, backup):
    event = {'time': backup.stamp(), 'action': action, 'phase': phase,
             'source_path': source.location.rstrip('/') + '/' + relative,
             'destination_path': str(dest) + '/' + relative,
             'bytes': byte_count, 'outcome': 'confirmed'}
    with (state / 'events.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(event, ensure_ascii=True) + '\n')


def fetch(source, batch, staging):
    """adb: hash on the phone first, then copy the batch into ``staging``."""
    inventory = source.inventory
    total = sum(inventory[name]['size'] for name in batch)
    phone_hashes = adb_endpoint.sha256(source.serial, source.path, batch, total_bytes=total)
    small = [name for name in batch if inventory[name]['size'] < adb_endpoint.TAR_LIMIT]
    large = [name for name in batch if name not in small]
    if small:
        adb_endpoint.pull_tar(source.serial, source.path, small, staging,
                              total_bytes=sum(inventory[name]['size'] for name in small))
    for name in large:
        adb_endpoint.pull(source.serial, source.path + '/' + name, staging / name,
                          size=inventory[name]['size'])
    return phone_hashes


def copy_batch(source, batch, staging, dest, verified, state, backup, mode='hash'):
    """Copy with the source's ``fetch``, hash each copy, and publish only equal files."""
    inventory = source.inventory
    total = sum(inventory[name]['size'] for name in batch)
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    phone_hashes = source.fetch(batch, staging, mode)
    published = []
    for name in batch:
        staged = staging / name
        details = staged.lstat()
        if not stat.S_ISREG(details.st_mode):
            raise RuntimeError(f'Phone copy of {name} is not a regular file')
        if details.st_size != inventory[name]['size']:
            raise RuntimeError(f'{name} changed on the phone during the copy: expected '
                               f'{inventory[name]["size"]:,} bytes, received '
                               f'{details.st_size:,}. Nothing was deleted; rerun to retry')
        copy_hash = adb_endpoint.local_sha256(staged)
        if copy_hash != phone_hashes[name]:
            raise RuntimeError(f'SHA-256 of the copy of {name} differs from the phone: '
                               f'{copy_hash[:12]}... != {phone_hashes[name][:12]}... '
                               'Nothing was deleted; rerun to retry')
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staged, target)
        verified[name] = {'size': inventory[name]['size'],
                          'modified': inventory[name]['modified'], 'sha256': copy_hash}
        published.append(name)
    backup.atomic_json(state / VERIFIED, verified)
    for name in published:
        size = inventory[name]['size']
        append_event(state, 'copy', 'copy_batches', name, source, dest, size, backup)
        append_event(state, 'verify', 'verify_hashes', name, source, dest, size, backup)
    shutil.rmtree(staging, ignore_errors=True)
    return total


def prune_excluded(state, source, dest, excluded, verified, backup):
    """Delete only this job's own verified copies of files now excluded."""
    removed = 0
    for name in excluded:
        if name not in verified:
            continue
        target = dest / name
        try:
            if stat.S_ISREG(target.lstat().st_mode):
                size = target.lstat().st_size
                target.unlink()
                append_event(state, 'delete', 'prune_new_exclusions', name, source, dest,
                             size, backup)
                removed += 1
        except FileNotFoundError:
            pass
        verified.pop(name, None)
    if removed:
        backup.atomic_json(state / VERIFIED, verified)
    return removed


def stopped(state, source, dest, args, backup, exc, batch_number, batch_total, verified_count):
    backup.status(state, phase='stopped', error=str(exc).splitlines()[0])
    print(f'✗ Stopped after batch {batch_number} of {batch_total}: {exc}', file=sys.stderr)
    print(f'  Nothing was deleted. {verified_count:,} files copied and verified so far.',
          file=sys.stderr)
    resume = (f'erawan backup run {source.location} "{dest}" --job {state.name}' +
              (' --allow-root-dest' if getattr(args, 'allow_root_dest', False) else ''))
    if isinstance(exc, PhoneEndpointChanged):
        print(f'  {source.replug_text} and resume:', file=sys.stderr)
        print(f'    {resume}', file=sys.stderr)
        print(f'  Use {source.bind_hint} to bind a job to one phone.', file=sys.stderr)
    else:
        print(f'  {source.reconnect_text} and resume:', file=sys.stderr)
        print(f'    {resume}', file=sys.stderr)
    return 4


def run(args, source, state, excludes, options, backup):
    refuse_options(args, options)
    dest, mount, device = destination(args, state, excludes, backup)
    state.mkdir(parents=True, exist_ok=True)
    excludes.parent.mkdir(parents=True, exist_ok=True)
    excludes.touch(exist_ok=True)
    with (state / 'runner.lock').open('w') as lock:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        bind(state, source, dest, excludes, backup, root_dest=mount == backup.ROOT)
        if mount == backup.ROOT:
            backup.log(state, f'⚠ {dest} is on the system disk (--allow-root-dest): '
                       'this copy is lost if that disk fails.')
        if source.transport == 'adb' and source.serial in source.allow_managed and \
                source.serial in adb_endpoint.coordinator_lookup()['devices']:
            backup.log(state, f'Phone {source.serial} is managed by the device coordinator; '
                       'this job overrides that (--allow-managed)')
        saved_path = state / 'options.json'
        previous = json.loads(saved_path.read_text()) if saved_path.exists() else {}
        options = {key: value for key, value in options.items()
                   if key not in ('transfers', 'checkers')}
        for key in ('min_size', 'max_size', 'min_age', 'max_age'):
            if key in previous and options.get(key) != previous[key]:
                raise ValueError(f'{key.replace("_", "-")} is fixed for this catalog; use a new job')
        options['reference_time'] = previous.get('reference_time', time.time())
        backup.atomic_json(saved_path, options)
        details = source.details()
        backup.status(state, source=source.location, destination=str(dest),
                      exclusion_file=str(excludes), phase='starting', pid=os.getpid(),
                      verification_mode=source.verification(args.verify_mode),
                      transport=source.transport, **source.status_fields(details),
                      allow_root_dest=mount == backup.ROOT,
                      verification_required=True, verified_files=0, completed=None)
        filters = {key: options.get(key) for key in
                   ('min_size', 'max_size', 'min_age', 'max_age', 'reference_time')}
        catalog = backup.load_catalog(source, state, excludes, filters=filters)
        backup.status(state, catalog_total=len(catalog), catalog_index=0,
                      selection_filters=filters)
        verified = load_verified(state)
        staging = dest / STAGING / state.name
        batch_number, batch_total = 0, 0
        while True:
            raw, rules = backup.prepared_rules(excludes, source)
            selected, excluded = [], []
            for name in catalog:
                (excluded if backup.selection_reason(name, rules, source, filters)
                 else selected).append(name)
            removed = prune_excluded(state, source, dest, excluded, verified, backup)
            if removed:
                backup.status(state, phase='prune_new_exclusions', excluded_files=removed)
            inventory = source.inventory
            todo = [name for name in selected
                    if not is_done(name, inventory[name], verified, dest)]
            included_bytes = sum(inventory[name]['size'] for name in selected)
            done_bytes = included_bytes - sum(inventory[name]['size'] for name in todo)
            plan = list(batches(todo, inventory))
            batch_total = len(plan)
            backup.status(state, phase='copy_batches', exclusion_rules=len(rules),
                          pruned_exclusion_version=backup.version(raw),
                          included_files=len(selected), included_bytes=included_bytes,
                          verified_files=len(selected) - len(todo),
                          copy_percent=100 if not included_bytes else
                          int(100 * done_bytes / included_bytes),
                          batches_total=batch_total, batches_done=0)
            restart = False
            started = time.monotonic()
            moved = 0
            for batch_number, batch in enumerate(plan, 1):
                if excludes.read_bytes() != raw:
                    restart = True
                    break
                try:
                    source.check()
                    backup.check_local_destination(dest, mount, device,
                                                   allow_root=mount == backup.ROOT)
                    moved += copy_batch(source, batch, staging, dest, verified, state, backup,
                                        args.verify_mode)
                except (PhoneEndpointChanged, PhoneUnavailable) as exc:
                    return stopped(state, source, dest, args, backup, exc, batch_number - 1,
                                   batch_total, sum(name in verified for name in selected))
                done_bytes += sum(inventory[name]['size'] for name in batch)
                elapsed = max(time.monotonic() - started, 1e-6)
                backup.status(state, batches_done=batch_number,
                              verified_files=sum(name in verified for name in selected),
                              copy_percent=100 if not included_bytes else
                              int(100 * done_bytes / included_bytes),
                              verify_percent=100 if not included_bytes else
                              int(100 * done_bytes / included_bytes),
                              speed_bytes_per_second=int(moved / elapsed))
            if restart:
                continue
            if excludes.read_bytes() != raw:
                continue
            for leftover in (dest / STAGING / state.name, dest / STAGING):
                try:
                    leftover.rmdir()
                except OSError:
                    pass
            backup.status(state, phase='complete', catalog_index=len(catalog),
                          verified_files=len(selected), copy_percent=100, verify_percent=100,
                          completed=backup.stamp(), verification_required=False)
            (state / 'cursor.txt').write_text(str(len(catalog)) + '\n')
            print(f'✓ Verified {len(selected):,} files from 📱 {source.location} '
                  f'({source.verified_claim}). The phone was not modified.')
            return 0
