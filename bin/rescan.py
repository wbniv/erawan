#!/usr/bin/env python3
"""Propose and explicitly adopt a new catalog revision for a saved backup job."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import sys
import time

import backup
from catalog_revision import (active_revision, adopt, atomic_json, catalog_names,
                              clean_committed_proposal, digest, fingerprint,
                              read_metadata, recover_adoption)
from remote_source import (GoogleDriveSource, RemoteSource, saved_allow_managed,
                           source_from_location)


def job_context(state):
    binding = json.loads((state / 'job.json').read_text())
    source = source_from_location(binding['source'], drive_docs=binding.get('drive_docs'),
                                  allow_managed=saved_allow_managed(state))
    excludes = Path(binding['exclusion_file'])
    backup.check_job_binding(
        state, source, binding['destination'], excludes,
        binding.get('require_mount', False),
        Path(binding['destination_mount']) if binding.get('destination_mount') else None,
        binding.get('one_file_system', False))
    saved_status = json.loads((state / 'status.json').read_text())
    if ((state / 'source-deletion.json').exists() or
            saved_status.get('delete_source_after_verify') or
            saved_status.get('source_deletion_completed')):
        raise ValueError('Catalog revisions are unavailable for source-deletion jobs')
    options_path = state / 'options.json'
    options = json.loads(options_path.read_text()) if options_path.exists() else {}
    filters = {key: options.get(key) for key in
               ('min_size', 'max_size', 'min_age', 'max_age', 'reference_time')}
    return binding, source, excludes, filters


def make_proposal(state, *, reference_time=None):
    binding, source, excludes, filters = job_context(state)
    if any(filters.get(key) is not None for key in ('min_age', 'max_age')):
        filters['reference_time'] = (reference_time if reference_time is not None
                                     else time.time())
    if isinstance(source, RemoteSource):
        source.load_inventory()  # Bypass the prior revision's cached inventory.
    if not source.is_dir():
        raise ValueError(f'Source directory is unavailable: {source}')
    raw, rules = backup.prepared_rules(excludes, source)
    old_bytes = (state / 'all.nul').read_bytes()
    old_names = catalog_names(old_bytes)
    old_set = set(old_names)
    old_metadata = read_metadata(state) or {}
    found = {}
    eligible_files = eligible_bytes = excluded_files = excluded_bytes = 0
    destination_delete_candidates = []
    skipped_mounts = []
    for virtual, original, size, _ in backup.source_entries(
            source, rules, one_file_system=binding.get('one_file_system', False),
            skipped_mounts=skipped_mounts):
        if virtual in found:
            raise ValueError(f'Duplicate source path: {virtual!r}')
        found[virtual] = fingerprint(source, virtual, original)
        if backup.selection_reason(original, rules, source, filters):
            excluded_files += 1
            excluded_bytes += size
            destination_delete_candidates.append(virtual)
        else:
            eligible_files += 1
            eligible_bytes += size
    names = [name for name in old_names if name in found]
    names.extend(sorted(set(found) - old_set))
    diff = {
        'added': sorted(set(found) - old_set),
        'changed': sorted(name for name in found if name in old_set and
                          old_metadata.get(name) is not None and
                          found[name] != old_metadata[name]),
        'missing': sorted(old_set - set(found)),
        'unknown': sorted(name for name in found if name in old_set and
                          (old_metadata.get(name) is None or
                           (found[name].get('mtime_ns') is None and
                            found[name] == old_metadata[name]))),
    }
    return {
        'base_revision': active_revision(state),
        'base_catalog_sha256': digest(old_bytes),
        'source': binding['source'], 'destination': binding['destination'],
        'exclusion_sha256': digest(raw), 'filters': filters,
        'catalog': names, 'metadata': found, 'diff': diff,
        'eligible_files': eligible_files, 'eligible_bytes': eligible_bytes,
        'excluded_files': excluded_files, 'excluded_bytes': excluded_bytes,
        'destination_delete_candidates': sorted(destination_delete_candidates),
        'skipped_mounts': skipped_mounts,
        'source_inventory': source.inventory if isinstance(source, RemoteSource) else None,
        'source_omitted': (source.omitted if isinstance(source, GoogleDriveSource) else None),
    }


def show(proposal, limit):
    diff = proposal['diff']
    print(f"Catalog revision {proposal['base_revision']} → {proposal['base_revision'] + 1}")
    print(f"Source: {proposal['source']}")
    print(f"Destination: {proposal['destination']}")
    print('Changes: ' + ', '.join(f'{len(diff[key])} {key}' for key in
                                ('added', 'changed', 'missing', 'unknown')))
    print('Changed paths are detected by size/modification time, plus local symlink target.')
    print(f"Proposed selection: {proposal['eligible_files']:,} files / "
          f"{proposal['eligible_bytes']:,} bytes eligible; "
          f"{proposal['excluded_files']:,} excluded")
    for key in ('added', 'changed', 'missing', 'unknown'):
        for name in diff[key][:limit]:
            print(f'{key.upper()}\t{json.dumps(name, ensure_ascii=True)}')
        if len(diff[key]) > limit:
            print(f'{key.upper()}\t… {len(diff[key]) - limit} more')
    for name in proposal['destination_delete_candidates'][:limit]:
        print(f'DEST_DELETE?\t{json.dumps(name, ensure_ascii=True)}')
    if len(proposal['destination_delete_candidates']) > limit:
        print('DEST_DELETE?\t… '
              f"{len(proposal['destination_delete_candidates']) - limit} more")
    if proposal['destination_delete_candidates']:
        print('Saved exclusion or size/age rules may delete existing destination '
              'objects at DEST_DELETE? paths when the job runs.')
    if diff['missing']:
        print('Missing source paths will not cause destination deletion.')
    if diff['unknown']:
        print('UNKNOWN paths lack prior scan metadata; changes cannot be classified.')


def main():
    parser = argparse.ArgumentParser(prog='erawan backup rescan', description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--job', help='saved job name')
    target.add_argument('--state-dir', type=Path, help='saved job state directory')
    parser.add_argument('--adopt', action='store_true',
                        help='adopt the saved proposal after checking that source and rules are unchanged')
    parser.add_argument('--limit', type=int, default=50,
                        help='maximum paths shown per change category (default: 50)')
    args = parser.parse_args()
    if args.limit < 0:
        parser.error('--limit must be zero or greater')
    try:
        state = backup.resolve_state_dir(args.state_dir, args.job)
        if not (state / 'job.json').is_file() or not (state / 'all.nul').is_file():
            raise ValueError(f'No saved catalog in {state}')
        with (state / 'runner.lock').open('w') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('A backup runner is active; rescan between runs') from None
            recovered = recover_adoption(state)
            if recovered:
                print(f'Recovered adoption of catalog revision {active_revision(state)}.')
                if args.adopt:
                    return 0
            if clean_committed_proposal(state):
                print(f'Catalog revision {active_revision(state)} was already adopted.')
                if args.adopt:
                    return 0
            proposal_path = state / 'catalog-proposal.json'
            if args.adopt:
                if not proposal_path.exists():
                    raise ValueError('No saved proposal; run rescan without --adopt first')
                saved = json.loads(proposal_path.read_text())
                fresh = make_proposal(
                    state, reference_time=saved['filters'].get('reference_time'))
                if saved != fresh:
                    raise ValueError('Source, rules, or catalog changed since review; rescan again')
                show(saved, args.limit)
                number = adopt(state, saved)
                print(f'Adopted revision {number}. Run the saved backup job to copy and verify it.')
            else:
                fresh = make_proposal(state)
                atomic_json(proposal_path, fresh)
                show(fresh, args.limit)
                print('Review the changes, then run the same command with --adopt.')
        return 0
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        print(f'Cannot rescan job: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
