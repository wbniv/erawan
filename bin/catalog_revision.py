"""Durable, explicitly reviewed revisions of one backup job's source catalog."""

import hashlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import stat


def atomic_bytes(path, data):
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('wb') as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
    temporary.replace(path)


def atomic_json(path, value):
    atomic_bytes(path, (json.dumps(value, indent=2, ensure_ascii=True) + '\n').encode())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def catalog_names(data):
    return [os.fsdecode(item) for item in data.split(b'\0') if item]


def catalog_bytes(names):
    return b''.join(os.fsencode(name) + b'\0' for name in names)


def fingerprint(source, virtual, original):
    path = source / original
    details = path.lstat()
    modified = (source.inventory.get(original) or {}).get('modified') if hasattr(
        source, 'inventory') else details.st_mtime
    mtime_ns = (int(modified * 1e9) if modified is not None else None) if hasattr(
        source, 'inventory') else details.st_mtime_ns
    if path.is_symlink():
        target = os.fsencode(os.readlink(path))
        return {'size': len(target), 'link_sha256': digest(target),
                'mtime_ns': mtime_ns}
    if not stat.S_ISREG(details.st_mode):
        raise ValueError(f'Unsupported special file: {path}')
    return {'size': details.st_size, 'mtime_ns': mtime_ns}


def snapshot_metadata(source, names, original_path):
    result = {}
    for virtual in names:
        try:
            result[virtual] = fingerprint(source, virtual, original_path(virtual, source))
        except FileNotFoundError:
            result[virtual] = None  # A source change during the scan remains uncertain.
    return result


def active_revision(state):
    path = state / 'catalog-revision.json'
    return int(json.loads(path.read_text())['active']) if path.exists() else 1


def read_metadata(state):
    path = state / 'catalog-metadata.json'
    return json.loads(path.read_text()) if path.exists() else None


def assert_ready(state):
    if (state / 'catalog-adoption.json').exists():
        raise RuntimeError('Catalog adoption was interrupted; run backup rescan or backup run to recover it')


def clean_committed_proposal(state):
    """Remove the proposal if adoption committed before its final cleanup."""
    proposal_path = state / 'catalog-proposal.json'
    if not proposal_path.exists() or (state / 'catalog-adoption.json').exists():
        return False
    try:
        proposal_data = proposal_path.read_bytes()
        proposal = json.loads(proposal_data)
        number = active_revision(state)
        committed = state / 'catalog-revisions' / f'{number:06d}' / 'proposal.json'
        if proposal['base_revision'] + 1 != number or not committed.exists():
            return False
        if committed.read_bytes() != proposal_data:
            return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    proposal_path.unlink()
    return True


def archive_current(state, number):
    """Keep the old catalog and state before publishing a replacement."""
    folder = state / 'catalog-revisions' / f'{number:06d}'
    folder.mkdir(parents=True, exist_ok=True)
    for name in ('all.nul', 'catalog-metadata.json', 'cursor.txt',
                 'status.json', 'source-inventory.json', 'source-omitted.json',
                 'skipped-mounts.json',
                 'options.json', 'include.nul', 'exclude.nul',
                 'pruned-exclusion-version.txt'):
        source = state / name
        target = folder / name
        if source.exists():
            shutil.copy2(source, target)
        else:
            target.unlink(missing_ok=True)
    binding_path = state / 'job.json'
    if binding_path.exists():
        exclusion_path = Path(json.loads(binding_path.read_text())['exclusion_file'])
        if exclusion_path.exists():
            shutil.copy2(exclusion_path, folder / 'exclusion-rules.txt')
        else:
            (folder / 'exclusion-rules.txt').unlink(missing_ok=True)


def recover_adoption(state):
    """Finish an interrupted adoption before a runner reads catalog or cursor."""
    journal = state / 'catalog-adoption.json'
    if not journal.exists():
        return False
    transaction = json.loads(journal.read_text())
    proposal_path = state / 'catalog-proposal.json'
    proposal_data = proposal_path.read_bytes()
    if digest(proposal_data) != transaction['proposal_sha256']:
        raise RuntimeError('Catalog adoption journal does not match its proposal')
    proposal = json.loads(proposal_data)
    revision_dir = state / 'catalog-revisions' / f"{transaction['revision']:06d}"
    revision_dir.mkdir(parents=True, exist_ok=True)
    atomic_bytes(revision_dir / 'proposal.json', proposal_data)
    atomic_json(revision_dir / 'adoption.json', {
        'revision': transaction['revision'],
        'adopted_at_utc': transaction['adopted_at_utc'],
        'base_catalog_sha256': proposal['base_catalog_sha256']})
    atomic_bytes(state / 'all.nul', catalog_bytes(proposal['catalog']))
    atomic_json(state / 'catalog-metadata.json', proposal['metadata'])
    options_path = state / 'options.json'
    options = json.loads(options_path.read_text()) if options_path.exists() else {}
    if proposal['filters'].get('reference_time') is not None:
        options['reference_time'] = proposal['filters']['reference_time']
    atomic_json(options_path, options)
    if proposal.get('source_omitted') is not None:
        atomic_json(state / 'source-omitted.json', proposal['source_omitted'])
    if proposal.get('source_inventory') is not None:
        atomic_json(state / 'source-inventory.json', proposal['source_inventory'])
    if proposal.get('skipped_mounts') is not None:
        atomic_json(state / 'skipped-mounts.json', proposal['skipped_mounts'])
    atomic_bytes(state / 'cursor.txt', b'0\n')
    for name in ('include.nul', 'exclude.nul', 'batch.nul', 'prune-now.nul',
                 'pruned-exclusion-version.txt', 'scope.json', 'scope-sizes.bin',
                 'scope-prefix.bin'):
        (state / name).unlink(missing_ok=True)
    status_path = state / 'status.json'
    previous = json.loads(status_path.read_text()) if status_path.exists() else {}
    previous.update(phase='revision_adopted', catalog_index=0,
                    catalog_total=len(proposal['catalog']),
                    catalog_revision=transaction['revision'],
                    catalog_revision_adopted_at_utc=transaction['adopted_at_utc'],
                    selection_filters=proposal['filters'],
                    included_files=None, included_bytes=None,
                    excluded_files=None, excluded_bytes=None,
                    pending_exclusion_version=None)
    previous.pop('completed', None)
    previous.pop('error', None)
    atomic_json(status_path, previous)
    atomic_json(state / 'catalog-revision.json', {'active': transaction['revision']})
    journal.unlink()
    proposal_path.unlink(missing_ok=True)
    return True


def adopt(state, proposal):
    current = active_revision(state)
    if proposal['base_revision'] != current:
        raise ValueError('Proposal targets an older catalog revision; rescan again')
    if digest((state / 'all.nul').read_bytes()) != proposal['base_catalog_sha256']:
        raise ValueError('Active catalog changed since review; rescan again')
    if set(proposal['metadata']) != set(proposal['catalog']):
        raise ValueError('Proposal metadata does not match its catalog')
    proposed_bytes = (state / 'catalog-proposal.json').read_bytes()
    if json.loads(proposed_bytes) != proposal:
        raise ValueError('Saved proposal changed since review; rescan again')
    archive_current(state, current)
    rules_path = state / 'catalog-revisions' / f'{current:06d}' / 'exclusion-rules.txt'
    if not rules_path.exists() or digest(rules_path.read_bytes()) != proposal['exclusion_sha256']:
        raise ValueError('Exclusion rules changed during adoption; rescan again')
    atomic_json(state / 'catalog-adoption.json', {
        'revision': current + 1, 'proposal_sha256': digest(proposed_bytes),
        'adopted_at_utc': datetime.now(timezone.utc).isoformat()})
    recover_adoption(state)
    return current + 1
