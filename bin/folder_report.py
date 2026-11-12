#!/usr/bin/env python3
"""Historical, read-only outcome reports for folder consolidation runs."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import uuid

from docker_endpoint import is_docker
from folder_overlap import FolderError, is_remote


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def _source_row(index: int, root: str) -> dict:
    return {'index': index, 'root': root, 'planned_entries': 0,
            'copied_entries': 0, 'created_directories': 0,
            'preexisting_entries': 0, 'shared_entries': 0, 'reused_entries': 0,
            'verified_entries': 0, 'blocked_entries': 0,
            'removed_entries': 0, 'planned_file_bytes': 0,
            'copied_file_bytes': 0, 'verified_file_bytes': 0,
            'removal': 'unknown', 'removal_recovered': False,
            'metadata': 'not_established'}


def load_report(journal_path: Path, run_id: str | None = None) -> dict:
    """Derive one run from saved evidence without touching any endpoint."""
    path = journal_path.expanduser().resolve()
    journal = json.loads(path.read_text(encoding='utf-8'))
    roots = journal.get('roots')
    if not isinstance(roots, list) or len(roots) < 2 or not all(
            isinstance(root, str) for root in roots):
        raise FolderError('Merge journal has no valid KEEP/FROM binding')
    starts = [event for event in journal.get('events', [])
              if event.get('action') == 'run-start' and isinstance(event.get('run_id'), str)]
    if journal.get('version') != 2 or not starts:
        raise FolderError('Journal has no reportable run; apply with a new journal first')
    selected = next((event for event in starts if event['run_id'] == run_id), None) if run_id else starts[-1]
    if selected is None:
        raise FolderError(f'Merge run ID not found: {run_id}')
    run_id = selected['run_id']
    relative = selected.get('snapshot')
    if relative != f'runs/{run_id}.json':
        raise FolderError('Run snapshot path is invalid')
    snapshot_path = (path.parent / relative).resolve()
    if not snapshot_path.is_relative_to(path.parent):
        raise FolderError('Run snapshot escapes the journal directory')
    payload = snapshot_path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != selected.get('snapshot_sha256'):
        raise FolderError('Run snapshot digest does not match the journal')
    snapshot = json.loads(payload)
    if snapshot.get('run_id') != run_id or snapshot.get('roots') != roots:
        raise FolderError('Run snapshot belongs to different roots or run')
    plan = snapshot['plan']
    events = [event for event in journal['events'] if event.get('run_id') == run_id]
    later_events = []
    if not any(event.get('action') == 'run-end' for event in events):
        selected_position = journal['events'].index(selected)
        later_events = journal['events'][selected_position + 1:]
    by_entry: dict[tuple[int, str], list[dict]] = defaultdict(list)
    blockers = []
    for event in events:
        index, relative = event.get('source'), event.get('path')
        if type(index) is int and isinstance(relative, str):
            by_entry[index, relative].append(event)
        if event.get('action') == 'blocker':
            blockers.append({'source': index, 'path': relative,
                             'reason': event.get('reason', 'unknown')})
    sources = [_source_row(i, root) for i, root in enumerate(roots[1:], 1)]
    entries = []
    for action in plan['actions']:
        index, relative = action['source'], action['path']
        source = sources[index - 1]
        source['planned_entries'] += 1
        kind, size = action['kind'], action['size']
        if kind == 'file':
            source['planned_file_bytes'] += size
        matches = by_entry[index, relative]
        published = any(e['action'] == 'published' for e in matches)
        directory_created = any(e['action'] == 'created-directory' for e in matches)
        represented = any(e['action'] == 'represented-by-prefix' for e in matches)
        verified = next((e for e in reversed(matches) if e['action'] == 'verified'), None)
        issue = next((e for e in reversed(matches) if e['action'] == 'blocker'), None)
        removed = any(e['action'] in ('deleted', 'deleted-version') for e in matches)
        if published:
            source['copied_entries'] += 1
            if kind == 'file':
                source['copied_file_bytes'] += size
        if directory_created:
            source['created_directories'] += 1
        if verified:
            source['verified_entries'] += 1
            if kind == 'file':
                source['verified_file_bytes'] += size
        if issue:
            source['blocked_entries'] += 1
        if removed:
            source['removed_entries'] += 1
        if published and verified:
            outcome = 'copied_and_verified'
        elif published:
            outcome = 'copied_unverified'
        elif directory_created and verified:
            outcome = 'created_directory_and_verified'
        elif verified:
            if action['status'] == 'identical':
                outcome = 'preexisting_and_verified'
                source['preexisting_entries'] += 1
            elif action['status'] == 'shared':
                outcome = 'shared_and_verified'
                source['shared_entries'] += 1
            else:
                outcome = 'reused_and_verified'
                source['reused_entries'] += 1
        elif represented:
            outcome = 'represented_by_object_prefix'
        elif issue:
            outcome = 'blocked'
        elif action['status'] in ('new', 'resolved') and any(
                e.get('action') == 'verified' and e.get('run_id') != run_id and
                e.get('source') == index and e.get('path') == relative and
                e.get('target') == action['target'] for e in later_events):
            outcome = 'publication_origin_unknown'
        else:
            outcome = 'not_recorded'
        item = {'source': index, 'path': relative, 'target': action['target'],
                'kind': kind, 'size': size, 'planned_action': action['status'],
                'outcome': outcome, 'source_removed': removed}
        if verified and verified.get('sha256'):
            item['sha256'] = verified['sha256']
        if issue:
            item['reason'] = issue.get('reason', 'unknown')
        entries.append(item)
    removal_requested = snapshot['options']['delete_sources_after_verify']
    metadata_override = snapshot['options']['accept_metadata_loss']
    for source in sources:
        index = source['index']
        source_events = [e for e in events if e.get('source') == index]
        source['removal_recovered'] = any(
            e.get('recovered') and e['action'] in ('deleted-root', 'deleted-version')
            for e in source_events)
        if any(e['action'] == 'deleted-root' for e in source_events):
            source['removal'] = 'removed'
        elif is_remote(source['root']) and source['planned_entries'] and source['removed_entries'] == source['planned_entries']:
            source['removal'] = 'objects_removed'
        elif not removal_requested:
            source['removal'] = 'retained_by_choice'
        elif any(b['source'] == index for b in blockers):
            source['removal'] = 'blocked'
        else:
            source['removal'] = 'retained_or_incomplete'
        if not removal_requested:
            source['metadata'] = 'not_checked_for_removal'
        elif any(b['source'] == index and 'metadata differs' in b['reason'] for b in blockers):
            source['metadata'] = 'difference_blocked'
        elif metadata_override:
            source['metadata'] = 'loss_override_enabled'
        elif source['removal'] == 'removed':
            source['metadata'] = 'passed_removal_gate'
    ends = [e for e in events if e.get('action') == 'run-end']
    end = ends[-1] if ends else None
    status = end['status'] if end else 'interrupted'
    summary = {key: sum(source[key] for source in sources) for key in (
        'planned_entries', 'copied_entries', 'created_directories',
        'preexisting_entries', 'shared_entries', 'reused_entries',
        'verified_entries', 'blocked_entries', 'removed_entries',
        'planned_file_bytes', 'copied_file_bytes', 'verified_file_bytes')}
    summary['removed_source_roots'] = sum(s['removal'] == 'removed' for s in sources)
    summary['blocked_source_operations'] = sum(b['path'] == '.' for b in blockers)
    summary['physical_bytes_saved'] = None
    return {'schema_version': 1, 'run_id': run_id, 'status': status,
            'started_at': selected.get('at'), 'finished_at': end.get('at') if end else None,
            'generated_at': _now(), 'journal': str(path), 'keep': roots[0],
            'options': snapshot['options'],
            'related_runs': [e['run_id'] for e in starts if e['run_id'] != run_id],
            'summary': summary, 'sources': sources, 'entries': entries,
            'blockers': blockers,
            'evidence': {'verification_scope': 'at_apply_time',
                         'physical_bytes_saved': None,
                         'limit': ('Run has no completion event; some outcomes may be unknown'
                                   if end is None else None)}}


def render_html(report: dict) -> str:
    escape = lambda value: html.escape(str(value), quote=True)
    label = lambda value: escape(str(value).replace('_', ' '))
    summary = report['summary']
    heading = f"Consolidation outcome · {escape(report['status'])}"
    source_rows = ''.join(
        '<tbody><tr class="source-path"><th colspan="8" scope="rowgroup">' +
        f'FROM {escape(source["index"])}: <code>{escape(source["root"])}</code>' +
        '</th></tr><tr>' + ''.join(f'<td>{escape(value)}</td>' for value in (
            source['planned_entries'],
            source['copied_entries'], source['verified_entries'],
            source['planned_file_bytes'], source['copied_file_bytes'],
            source['verified_file_bytes'])) +
        f'<td>{label(source["removal"])}' +
        (' (recovered)' if source['removal_recovered'] else '') + '</td>' +
        f'<td>{label(source["metadata"])}</td></tr></tbody>'
        for source in report['sources'])
    entry_rows = ''.join(
        '<tr>' + ''.join(f'<td>{escape(value)}</td>' for value in (
            item.get('source'), item.get('path'), item.get('target'))) +
        f'<td>{label(item.get("planned_action", "unknown"))}</td>' +
        f'<td>{label(item["outcome"])}</td>' +
        f'<td class="digest">{escape(item.get("sha256", ""))}</td>' +
        f'<td>{escape(item.get("reason", ""))}</td></tr>'
        for item in report['entries'])
    blocker_rows = ''.join(
        f"<li>FROM {escape(item['source'])} · {escape(item['path'])}: {escape(item['reason'])}</li>"
        for item in report['blockers']) or '<li>None recorded.</li>'
    limit = report['evidence'].get('limit')
    note = f'<p class="warning">{escape(limit)}</p>' if limit else ''
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{heading}</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:1540px;margin:2rem auto;padding:0 1rem;color:#18212b}}
.table-wrap{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;margin:1rem 0}}
th,td{{border:1px solid #aeb8c2;padding:.45rem;text-align:left;vertical-align:top;overflow-wrap:anywhere}}
th{{background:#eaf1f7}}.entries{{table-layout:fixed;min-width:1500px}}
.sources .source-path th{{background:#f4f7fa;text-align:left}}.sources .source-path code{{font-weight:400}}
.entries th:nth-child(1){{width:5%}}.entries th:nth-child(2),.entries th:nth-child(3){{width:11%}}
.entries th:nth-child(4){{width:12%}}.entries th:nth-child(5){{width:17%}}
.entries th:nth-child(6){{width:29%}}.entries th:nth-child(7){{width:15%}}
.entries th:first-child,.entries th:last-child{{white-space:nowrap}}
.entries td:first-child{{white-space:nowrap}}.entries .digest{{font:0.68rem/1.3 ui-monospace,monospace;white-space:nowrap;overflow-wrap:normal}}
code{{overflow-wrap:anywhere}}.warning{{background:#fff1ce;padding:.7rem}}
@media print{{@page{{size:landscape;margin:10mm}}body{{max-width:none;margin:0;font-size:10pt}}.table-wrap{{overflow:visible}}.entries{{min-width:0;table-layout:auto;font-size:8pt}}.entries .digest{{font-size:.5rem}}thead{{display:table-header-group}}tr,.sources tbody{{break-inside:avoid}}h2{{break-after:avoid}}}}</style></head><body>
<h1>{heading}</h1><p>Run: <code>{escape(report['run_id'])}</code><br>
Started: {escape(report['started_at'] or 'unknown')} · Finished: {escape(report['finished_at'] or 'unknown')}<br>
Generated: {escape(report['generated_at'])}<br>KEEP: <code>{escape(report['keep'])}</code><br>
Journal: <code>{escape(report['journal'])}</code></p>
<p><strong>{escape(summary['copied_entries'])}</strong> entries copied this run ·
<strong>{escape(summary['verified_entries'])}</strong> retained entries verified ·
<strong>{escape(summary['blocked_entries'])}</strong> blocked entries ·
<strong>{escape(summary['blocked_source_operations'])}</strong> blocked source operations ·
<strong>{escape(summary['removed_source_roots'])}</strong> source roots removed.</p>
<p>Planned file bytes: {escape(summary['planned_file_bytes'])} ·
Copied file bytes: {escape(summary['copied_file_bytes'])} ·
Verified file bytes: {escape(summary['verified_file_bytes'])}.</p>
{note}<p>Verification describes retained content at apply time, not current integrity.
Byte totals are logical content bytes; physical storage reclaimed is unknown.
Content verification does not establish preservation of every filesystem attribute.</p>
<h2>FROM roots</h2><div class="table-wrap"><table class="sources"><thead><tr><th>Planned entries</th><th>Copied entries</th><th>Verified entries</th><th>Planned file bytes</th><th>Copied file bytes</th><th>Verified file bytes</th><th>Removal</th><th>Metadata removal gate</th></tr></thead>{source_rows}</table></div>
<h2>Blockers</h2><ul>{blocker_rows}</ul>
<h2>Entry details</h2><div class="table-wrap"><table class="entries"><thead><tr><th>FROM</th><th>Original path</th><th>KEEP target</th><th>Planned action</th><th>Actual outcome</th><th>SHA-256</th><th>Reason</th></tr></thead><tbody>{entry_rows}</tbody></table></div>
<p>Related run IDs: {escape(', '.join(report['related_runs']) or 'none')}.</p>
</body></html>'''


def write_report(journal_path: Path, *, run_id: str | None = None,
                 format: str = 'html', output: Path | None = None) -> tuple[Path, dict]:
    if format not in ('html', 'json'):
        raise FolderError(f'Unsupported report format: {format}')
    report = load_report(journal_path, run_id)
    journal = Path(report['journal'])
    if output is None:
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        name = f"{report['run_id']}-{stamp}-{uuid.uuid4().hex[:6]}.{format}"
        output = journal.parent / 'reports' / name
    target = output.expanduser().resolve()
    for root in [report['keep'], *(source['root'] for source in report['sources'])]:
        if not is_remote(root) and not is_docker(root) and target.is_relative_to(Path(root).resolve()):
            raise FolderError(f'Report output must be outside selected roots: {target}')
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    content = (json.dumps(report, ensure_ascii=True, indent=2) + '\n'
               if format == 'json' else render_html(report))
    temporary = target.with_name(target.name + '.tmp-' + uuid.uuid4().hex)
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, target, follow_symlinks=False)
        except FileExistsError as exc:
            raise FolderError(f'Report output already exists: {target}') from exc
        directory_fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        temporary.unlink(missing_ok=True)
    return target, report
