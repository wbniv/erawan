#!/usr/bin/env python3
"""Link or delete reviewed duplicate copies, with a journal, resume and undo.

A reviewed report (version 2) marks groups with an action. Every rule is checked
in a preflight over all marked groups, and again for each copy immediately before
it changes. A link goes to a temporary name in the copy's directory and is renamed
over the path, so the path always exists and always holds the same bytes. Linked
files are read-only: the keeper's write bits are cleared, and its original mode
journaled, before the group's first link.

The journal is an append-only events.jsonl with one fsync per event, beside a
snapshot of the reviewed report, under
$XDG_STATE_HOME/erawan/duplicates/<roots digest>/. Rerunning the same --apply
resumes an interrupted run; --undo makes every linked path an independent copy
again with its original mode, owner, mtime and extended attributes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import base64
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import signal
import stat
import time
import uuid

import duplicates
from folder_overlap import Entry, FolderError, hash_local


TEMP_PREFIX = '.erawan-link-'
UNDO_PREFIX = '.erawan-undo-'
WRITE_BITS = 0o222
CHUNK = 1024 * 1024
REASON_ORDER = (
    'changed since the scan', 'keeper changed since the scan',
    'content differs from the report', 'execute bit differs', 'mode differs', 'owner differs',
    'extended attributes differ', 'links outside the group', 'different filesystem',
    'container image layer', 'git object store', 'tracked by git',
    'cannot verify Git tracking', 'delete failed', 'unknown action',
    'keeper is not a member', 'link failed')
SCAN_KEYS = ('path', 'device', 'inode', 'mtime_ns', 'ctime_ns')


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def state_directory(roots: list[str]) -> Path:
    """Beside the merge journals, keyed the same way by the list of roots."""
    base = Path(os.environ.get('XDG_STATE_HOME', str(Path.home() / '.local/state')))
    digest = hashlib.sha256(json.dumps(roots, ensure_ascii=True).encode()).hexdigest()[:20]
    return base / 'erawan' / 'duplicates' / digest


def default_journal_path(roots: list[str]) -> Path:
    return state_directory(roots) / 'events.jsonl'


def review_hint(roots: list[str]) -> str:
    return ('Mark groups in the review with a or L, and write it with w:\n   ' +
            shlex.join(['erawan', 'directories', 'duplicates', *roots]))


def _fsync_dir(path: str | Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def free_bytes(path: str | Path) -> int:
    details = os.statvfs(path)
    return details.f_bavail * details.f_frsize


def roots_free(roots: list[str]) -> int:
    devices = {}
    for root in roots:
        try:
            devices.setdefault(os.stat(root).st_dev, root)
        except OSError:
            continue
    return sum(free_bytes(root) for root in devices.values())


# ── Journal ──────────────────────────────────────────────────────────────────


def read_events(path: Path) -> list[dict]:
    """Every complete event; a line cut short by a crash was never acted on."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    events = []
    for line in raw.split(b'\n'):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and 'event' in event:
            events.append(event)
    return events


class Journal:
    """Append-only JSONL with one fsync per event, held under an exclusive lock."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        created = not path.exists()
        self.fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(self.fd)
            raise FolderError(f'Another apply or undo is using this journal: {path}') from None
        if created:
            _fsync_dir(path.parent)
        size = os.fstat(self.fd).st_size
        if size and os.pread(self.fd, 1, size - 1) != b'\n':
            # A crash cut the last event short; start the next one on its own line.
            os.write(self.fd, b'\n')
            os.fsync(self.fd)
        self.events = read_events(path)

    def append(self, event: dict) -> dict:
        event = {'time': utc_now(), **event}
        data = (json.dumps(event, ensure_ascii=True, separators=(',', ':')) + '\n').encode()
        view = memoryview(data)
        while view:
            written = os.write(self.fd, view)
            view = view[written:]
        os.fsync(self.fd)
        self.events.append(event)
        return event

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1


@dataclass
class RunState:
    """What one run's events record, keyed by group digest and copy inode."""

    run_id: str
    begin: dict
    keepers: dict = field(default_factory=dict)
    intents: dict = field(default_factory=dict)
    done: set = field(default_factory=set)
    temps: int = 0
    ended: bool = False

    @classmethod
    def from_events(cls, events: list[dict], run_id: str) -> 'RunState':
        begin = next(event for event in events
                     if event['event'] == 'begin' and event['run'] == run_id)
        state = cls(run_id, begin)
        for event in events:
            if event.get('run') != run_id:
                continue
            kind = event['event']
            if kind == 'keeper':
                state.keepers.setdefault(event['group'], event)
            elif kind == 'intent':
                key = (event['group'], event['device'], event['inode'])
                state.intents.setdefault(key, []).append(event)
                state.temps += len(event['temps'])
            elif kind == 'done':
                state.done.add((event['group'], event['device'], event['inode']))
            elif kind == 'end':
                state.ended = True
        return state


def find_run(events: list[dict], digest: str) -> RunState | None:
    """The latest run of this exact reviewed report, unless it was undone."""
    runs = [event['run'] for event in events
            if event['event'] == 'begin' and event.get('report_sha256') == digest]
    if not runs:
        return None
    run_id = runs[-1]
    if any(event['event'] == 'undo-begin' and event.get('run') == run_id for event in events):
        return None
    return RunState.from_events(events, run_id)


# ── Report and rules ─────────────────────────────────────────────────────────


def load_report(path: Path) -> tuple[dict, str]:
    """The reviewed report and the SHA-256 of its bytes, or a refusal."""
    try:
        raw = path.expanduser().read_bytes()
    except OSError as exc:
        raise FolderError(f'cannot read {path}: {exc.strerror or exc}') from None
    try:
        report = json.loads(raw)
    except ValueError:
        raise FolderError(f'not a duplicates report (invalid JSON): {path}') from None
    if not isinstance(report, dict) or not isinstance(report.get('groups'), list) or \
            not isinstance(report.get('roots'), list):
        raise FolderError(f'not a duplicates report: {path}')
    roots = report['roots']
    version = report.get('version')
    if version == 1:
        raise FolderError('this report has no actions (version 1).\n' + review_hint(roots))
    if version != duplicates.VERSION:
        raise FolderError(f'unsupported report version {version!r}; '
                          f'this erawan applies version {duplicates.VERSION}')
    for root in roots:
        if not Path(root).is_dir():
            raise FolderError(f'a root of this report is missing: {root}\nNothing was changed.')
    marked = [group for group in report['groups'] if group.get('action') is not None]
    if not marked:
        raise FolderError('no group in this report is marked for an action.\n' +
                          review_hint(roots))
    for group in marked:
        if not all(key in group for key in ('sha256', 'size', 'keeper', 'members')) or \
                not all(all(key in member for key in SCAN_KEYS) for member in group['members']):
            raise FolderError('this report does not record the scan identity of every '
                              'marked file.\nScan again with this erawan, mark the groups, '
                              'and write the report with w.')
    return report, hashlib.sha256(raw).hexdigest()


def xattrs(path: str) -> dict[str, bytes]:
    try:
        names = os.listxattr(path, follow_symlinks=False)
    except OSError as exc:
        if exc.errno in (errno.ENOTSUP, errno.EOPNOTSUPP):
            return {}
        raise
    return {name: os.getxattr(path, name, follow_symlinks=False) for name in sorted(names)}


def changed_fields(info: os.stat_result, scan: dict, size: int) -> list[str]:
    if not stat.S_ISREG(info.st_mode):
        return ['type']
    if (info.st_dev, info.st_ino) != (scan['device'], scan['inode']):
        return ['inode']
    fields = []
    if info.st_size != size:
        fields.append('size')
    if info.st_mtime_ns != scan['mtime_ns']:
        fields.append('mtime')
    if info.st_ctime_ns != scan['ctime_ns']:
        fields.append('ctime')
    return fields


@dataclass
class Refusal:
    reason: str
    path: str
    size: int
    detail: str = ''


@dataclass
class Copy:
    """One copy inode of a group and every path the report found for it."""

    key: tuple[int, int]
    paths: list[str]
    size: int
    state: str = 'planned'          # linked means fully applied, not yet recorded (either action)
    original: list[str] = field(default_factory=list)
    info: os.stat_result | None = None
    mtime_change: bool = False


@dataclass
class GroupPlan:
    group: dict
    keeper: str
    keeper_info: os.stat_result | None
    copies: list[Copy]

    @property
    def planned(self) -> list[Copy]:
        return [copy for copy in self.copies if copy.state == 'planned']


def _inodes(group: dict) -> dict[tuple[int, int], list[dict]]:
    by_inode: dict[tuple[int, int], list[dict]] = {}
    for member in group['members']:
        by_inode.setdefault((member['device'], member['inode']), []).append(member)
    return by_inode


def check_copy(group: dict, key: tuple[int, int], members: list[dict], keeper_path: str,
               keeper_info: os.stat_result, keeper_xattrs: dict, state: RunState | None,
               tracker: duplicates.Tracker | None = None
               ) -> Copy | Refusal:
    """Every action rule for one copy against the keeper as it is now."""
    size = group['size']
    paths = [member['path'] for member in members]
    resumed = state is not None and (group['sha256'], *key) in state.intents
    if state is not None and (group['sha256'], *key) in state.done:
        return Copy(key, paths, size, state='done')
    keeper_key = (keeper_info.st_dev, keeper_info.st_ino)
    original: list[tuple[str, os.stat_result]] = []
    for path in paths:
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            if resumed and group['action'] == 'delete':
                continue
            return Refusal('changed since the scan', path, size, 'missing')
        if resumed and group['action'] == 'link' and (info.st_dev, info.st_ino) == keeper_key:
            continue
        fields = changed_fields(info, members[0], size)
        if resumed and fields == ['ctime']:
            fields = []                 # our own partial relink changed the link count
        if fields:
            return Refusal('changed since the scan', path, size, ', '.join(fields))
        original.append((path, info))
    if not original:
        return Copy(key, paths, size, state='linked')
    first, info = original[0]
    if any(duplicates.CONTAINER.search(os.path.realpath(path)) for path in paths):
        return Refusal('container image layer', first, size)
    if info.st_nlink != len(original):
        return Refusal('links outside the group', first, size,
                       f'link count {info.st_nlink}, {len(paths)} '
                       f'path{"s" * (len(paths) != 1)} in the report')
    if group['action'] == 'delete':
        tracker = tracker or duplicates.Tracker(strict=True)
        for path in paths:
            if duplicates.git_store(path):
                return Refusal('git object store', path, size)
            try:
                if tracker.tracked(os.path.realpath(path)):
                    return Refusal('tracked by git', path, size)
            except FolderError as exc:
                return Refusal('cannot verify Git tracking', path, size, str(exc))
        return Copy(key, paths, size, original=[path for path, _ in original], info=info)
    if info.st_dev != keeper_info.st_dev:
        return Refusal('different filesystem', first, size)
    if (info.st_uid, info.st_gid) != (keeper_info.st_uid, keeper_info.st_gid):
        return Refusal('owner differs', first, size,
                       f'{info.st_uid}:{info.st_gid} vs {keeper_info.st_uid}:{keeper_info.st_gid}')
    mode, keeper_mode = stat.S_IMODE(info.st_mode), stat.S_IMODE(keeper_info.st_mode)
    if (mode ^ keeper_mode) & 0o111:
        return Refusal('execute bit differs', first, size, f'{mode:04o} vs {keeper_mode:04o}')
    if (mode ^ keeper_mode) & ~WRITE_BITS:
        return Refusal('mode differs', first, size, f'{mode:04o} vs {keeper_mode:04o}')
    try:
        same_xattrs = xattrs(first) == keeper_xattrs
    except OSError as exc:
        return Refusal('extended attributes differ', first, size, exc.strerror or str(exc))
    if not same_xattrs:
        return Refusal('extended attributes differ', first, size)
    return Copy(key, paths, size, original=[path for path, _ in original], info=info,
                mtime_change=info.st_mtime_ns != keeper_info.st_mtime_ns)


def check_keeper(group: dict, state: RunState | None) -> tuple[str, os.stat_result] | Refusal:
    keeper = next((member for member in group['members']
                   if member['path'] == group['keeper']), None)
    if keeper is None:
        return Refusal('keeper is not a member', group.get('keeper') or '', group['size'])
    key = (keeper['device'], keeper['inode'])
    if any(duplicates.CONTAINER.search(member['path']) for member in _inodes(group)[key]):
        return Refusal('container image layer', keeper['path'], group['size'])
    try:
        info = os.lstat(keeper['path'])
    except FileNotFoundError:
        return Refusal('keeper changed since the scan', keeper['path'], group['size'], 'missing')
    fields = changed_fields(info, keeper, group['size'])
    if fields == ['ctime'] and state is not None and group['sha256'] in state.keepers:
        fields = []                     # our own chmod and links changed it
    if fields:
        return Refusal('keeper changed since the scan', keeper['path'], group['size'],
                       ', '.join(fields))
    return keeper['path'], info


def evaluate(group: dict, state: RunState | None, tracker: duplicates.Tracker | None = None
             ) -> tuple[GroupPlan | None, list[Refusal]]:
    """The group's copies that pass every rule now, and the refusals with reasons."""
    by_inode = _inodes(group)
    keeper = next((member for member in group['members']
                   if member['path'] == group['keeper']), None)
    copies_scan = [(key, members) for key, members in by_inode.items()
                   if keeper is None or key != (keeper['device'], keeper['inode'])]

    def refuse_all(reason: str, detail: str = '') -> tuple[None, list[Refusal]]:
        return None, [Refusal(reason, members[0]['path'], group['size'], detail)
                      for _, members in copies_scan]

    action = group.get('action')
    if action not in ('link', 'delete'):
        return refuse_all('unknown action', str(action))
    checked = check_keeper(group, state)
    if isinstance(checked, Refusal):
        return refuse_all(checked.reason, checked.detail)
    keeper_path, keeper_info = checked
    try:
        keeper_xattrs = xattrs(keeper_path) if action == 'link' else {}
    except OSError as exc:
        return refuse_all('keeper changed since the scan', exc.strerror or str(exc))
    copies, refusals = [], []
    for key, members in copies_scan:
        result = check_copy(group, key, members, keeper_path, keeper_info, keeper_xattrs, state, tracker)
        (refusals if isinstance(result, Refusal) else copies).append(result)
    return GroupPlan(group, keeper_path, keeper_info, copies), refusals


def preflight(report: dict, state: RunState | None = None) -> dict:
    """Check every marked group against the scan and the rules; read nothing in full."""
    marked = [group for group in report['groups'] if group.get('action') is not None]
    plan = {'groups': [], 'refused': [], 'marked_groups': len(marked), 'marked_copies': 0,
            'link_copies': 0, 'link_bytes': 0, 'delete_copies': 0, 'delete_bytes': 0, 'done_copies': 0, 'unrecorded': 0,
            'mtime_copies': 0, 'write_keepers': 0, 'read_bytes': 0,
            'free': roots_free(report['roots'])}
    tracker = duplicates.Tracker(strict=True)
    for group in marked:
        plan['marked_copies'] += len(_inodes(group)) - 1
        group_plan, refusals = evaluate(group, state, tracker)
        plan['refused'] += refusals
        if group_plan is None:
            continue
        plan['groups'].append(group_plan)
        planned = group_plan.planned
        plan['done_copies'] += sum(copy.state in ('done', 'linked') for copy in group_plan.copies)
        plan['unrecorded'] += sum(copy.state == 'linked' for copy in group_plan.copies)
        plan[group['action'] + '_copies'] += len(planned)
        plan[group['action'] + '_bytes'] += group['size'] * len(planned)
        plan['mtime_copies'] += sum(copy.mtime_change for copy in planned)
        if planned:
            plan['write_keepers'] += bool(group['action'] == 'link' and group_plan.keeper_info.st_mode & WRITE_BITS)
            plan['read_bytes'] += group['size'] * (1 + len(planned))
    plan['refused_bytes'] = sum(item.size for item in plan['refused'])
    plan['keepers'] = sum(bool(group_plan.planned) for group_plan in plan['groups'])
    return plan


# ── Apply ────────────────────────────────────────────────────────────────────


class Stop:
    """Ctrl-C asks the run to stop after the current copy."""

    def __init__(self):
        self.requested = False
        self.previous = None

    def __enter__(self):
        def handler(signum, frame):
            self.requested = True
        try:
            self.previous = signal.signal(signal.SIGINT, handler)
        except ValueError:              # not the main thread
            self.previous = None
        return self

    def __exit__(self, *exc):
        if self.previous is not None:
            signal.signal(signal.SIGINT, self.previous)


def _snapshot(directory: Path, run_id: str, raw: bytes) -> Path:
    path = directory / 'runs' / f'{run_id}.json'
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    _fsync_dir(path.parent)
    return path


def _clear_write_bits(path: str, info: os.stat_result) -> os.stat_result:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(descriptor)
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            raise FolderError(f'File changed while opening: {path}')
        if opened.st_mode & WRITE_BITS:
            os.fchmod(descriptor, stat.S_IMODE(opened.st_mode) & ~WRITE_BITS)
            os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return os.lstat(path)


def _remove_temps(intents: list[dict]) -> int:
    removed = 0
    for intent in intents:
        for temp in intent['temps']:
            try:
                info = os.lstat(temp)
            except FileNotFoundError:
                continue
            if (info.st_dev, info.st_ino) == (intent['keeper_device'], intent['keeper_inode']):
                os.unlink(temp)
                _fsync_dir(os.path.dirname(temp))
                removed += 1
    return removed


def clean_stray_temps(state: RunState) -> int:
    """Remove this run's temporary link names left by an interrupted copy."""
    return sum(_remove_temps(intents) for key, intents in state.intents.items()
               if key not in state.done)


def _entry(path: str, info: os.stat_result) -> Entry:
    return Entry(path, 'file', info.st_size, info.st_mtime_ns, info.st_ctime_ns,
                 info.st_dev, info.st_ino)


def apply(report_path: Path, *, journal_path: Path | None = None,
          on_event=None) -> dict:
    """Apply the marked action to every copy that passes the rules; resume this report's run if it exists."""
    report, digest = load_report(report_path)
    raw = report_path.expanduser().read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise FolderError(f'the report changed while it was read: {report_path}')
    journal_path = (journal_path or default_journal_path(report['roots'])).expanduser()
    notify = on_event or (lambda kind, **values: None)
    journal = Journal(journal_path)
    started = time.monotonic()
    try:
        state = find_run(journal.events, digest)
        plan = preflight(report, state)
        outcome = {'run_id': state.run_id if state else None, 'journal': str(journal_path),
                   'plan': plan, 'linked': 0, 'deleted': 0, 'freed': 0, 'refused': list(plan['refused']),
                   'free_before': plan['free'], 'stopped': False, 'resumed': state is not None,
                   'nothing_left': False, 'report': report, 'removed_temps': 0}
        if state is not None and not plan['link_copies'] and not plan['delete_copies'] and not plan['unrecorded'] and \
                not any(key not in state.done for key in state.intents):
            outcome['nothing_left'] = True
            outcome['done'] = plan['done_copies']
            return outcome
        if state is None:
            run_id = (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' +
                      uuid.uuid4().hex[:8])
            snapshot = _snapshot(journal_path.parent, run_id, raw)
            journal.append({'event': 'begin', 'run': run_id,
                            'report': str(report_path.expanduser().resolve()),
                            'report_sha256': digest, 'roots': report['roots'],
                            'snapshot': str(snapshot), 'action': 'reviewed'})
            state = RunState.from_events(journal.events, run_id)
        else:
            journal.append({'event': 'resume', 'run': state.run_id})
            outcome['removed_temps'] = clean_stray_temps(state)
        run_id = outcome['run_id'] = state.run_id
        notify('start', run_id=run_id, journal=str(journal_path), plan=plan)
        total_groups = sum(bool(item.planned) for item in plan['groups'])
        group_index = 0
        with Stop() as stop:
            for group_plan in plan['groups']:
                if stop.requested:
                    break
                group = group_plan.group
                sha = group['sha256']
                for copy in group_plan.copies:
                    if copy.state == 'linked':
                        journal.append({'event': 'done', 'run': run_id, 'group': sha,
                                        'device': copy.key[0], 'inode': copy.key[1],
                                        'paths': copy.paths, 'recorded_on_resume': True})
                        state.done.add((sha, *copy.key))
                if not group_plan.planned:
                    continue
                group_index += 1
                outcome['deleted' if group['action'] == 'delete' else 'linked'] += _apply_group(journal, state, group_plan, outcome, stop,
                                                 notify, group_index, total_groups)
            outcome['stopped'] = stop.requested
        if not outcome['stopped']:
            journal.append({'event': 'end', 'run': run_id})
        outcome['free_after'] = roots_free(report['roots'])
        outcome['seconds'] = time.monotonic() - started
        outcome['done'] = len(state.done)
        return outcome
    finally:
        journal.close()


def _apply_group(journal: Journal, state: RunState, group_plan: GroupPlan, outcome: dict,
                stop: Stop, notify, group_index: int, total_groups: int) -> int:
    group = group_plan.group
    sha = group['sha256']
    keeper = group_plan.keeper
    planned = group_plan.planned

    def refuse_rest(reason: str, detail: str = '', copies=None) -> None:
        for copy in copies if copies is not None else planned:
            outcome['refused'].append(Refusal(reason, copy.paths[0], copy.size, detail))

    try:
        recheck = check_keeper(group, state)
        if isinstance(recheck, Refusal):
            refuse_rest(recheck.reason, recheck.detail)
            return 0
        _, keeper_info = recheck
        notify('keeper', path=keeper, group=group_index, groups=total_groups)
        if hash_local(keeper, _entry(keeper, keeper_info)) != sha:
            refuse_rest('content differs from the report', 'keeper')
            return 0
    except (FolderError, OSError) as exc:
        refuse_rest('keeper changed since the scan', getattr(exc, 'strerror', None) or str(exc))
        return 0
    if group['action'] == 'delete':
        return _delete_group(journal, state, group_plan, outcome, stop, notify,
                             group_index, total_groups, keeper_info)
    if sha not in state.keepers:
        state.keepers[sha] = journal.append({
            'event': 'keeper', 'run': state.run_id, 'group': sha, 'path': keeper,
            'device': keeper_info.st_dev, 'inode': keeper_info.st_ino,
            'mode': stat.S_IMODE(keeper_info.st_mode), 'uid': keeper_info.st_uid,
            'gid': keeper_info.st_gid})
    original_mode = state.keepers[sha]['mode']
    try:
        keeper_now = _clear_write_bits(keeper, keeper_info)
    except (FolderError, OSError) as exc:
        refuse_rest('keeper changed since the scan', getattr(exc, 'strerror', None) or str(exc))
        return 0
    notify('keeper-ready', path=keeper, mode=original_mode)
    keeper_key = (keeper_now.st_dev, keeper_now.st_ino)
    by_inode = _inodes(group)
    linked = 0
    for position, copy in enumerate(planned):
        if stop.requested:
            return linked
        notify('copy', path=copy.paths[0], group=group_index, groups=total_groups)
        # Every rule again, immediately before this copy changes.
        try:
            keeper_now = os.lstat(keeper)
            keeper_x = xattrs(keeper)
        except OSError as exc:
            refuse_rest('keeper changed since the scan', exc.strerror or str(exc),
                        planned[position:])
            return linked
        if (keeper_now.st_dev, keeper_now.st_ino, keeper_now.st_size,
                keeper_now.st_mtime_ns) != (*keeper_key, group['size'], keeper_info.st_mtime_ns):
            refuse_rest('keeper changed since the scan', 'inode or mtime', planned[position:])
            return linked
        result = check_copy(group, copy.key, by_inode[copy.key], keeper, keeper_now, keeper_x,
                            state)
        if isinstance(result, Refusal):
            outcome['refused'].append(result)
            continue
        if result.state != 'planned':
            continue
        copy = result
        try:
            digest = hash_local(copy.original[0], _entry(copy.original[0], copy.info))
        except (FolderError, OSError):
            outcome['refused'].append(Refusal('changed since the scan', copy.original[0],
                                              copy.size, 'while hashing'))
            continue
        if digest != sha:
            outcome['refused'].append(Refusal('content differs from the report',
                                              copy.original[0], copy.size))
            continue
        try:
            names = list(xattrs(copy.original[0]))
        except OSError:
            names = []
        temps = []
        for path in copy.original:
            temps.append(os.path.join(os.path.dirname(path),
                                      f'{TEMP_PREFIX}{state.run_id}-{state.temps}'))
            state.temps += 1
        info = copy.info
        intent = journal.append({
            'event': 'intent', 'run': state.run_id, 'group': sha, 'action': 'link',
            'keeper': keeper, 'keeper_device': keeper_key[0], 'keeper_inode': keeper_key[1],
            'device': copy.key[0], 'inode': copy.key[1], 'size': info.st_size,
            'mtime_ns': info.st_mtime_ns, 'ctime_ns': info.st_ctime_ns,
            'atime_ns': info.st_atime_ns, 'mode': stat.S_IMODE(info.st_mode),
            'uid': info.st_uid, 'gid': info.st_gid, 'xattrs': names, 'sha256': digest,
            'paths': copy.paths, 'original': copy.original, 'temps': temps})
        state.intents.setdefault((sha, *copy.key), []).append(intent)
        try:
            for path, temp in zip(copy.original, temps):
                current = os.lstat(path)
                if (current.st_dev, current.st_ino) != copy.key:
                    raise FolderError(f'File changed before linking: {path}')
                os.link(keeper, temp, follow_symlinks=False)
                made = os.lstat(temp)
                if (made.st_dev, made.st_ino) != keeper_key:
                    os.unlink(temp)
                    raise FolderError(f'Keeper changed while linking: {keeper}')
                os.rename(temp, path)
                _fsync_dir(os.path.dirname(path))
        except (FolderError, OSError) as exc:
            _remove_temps([intent])
            journal.append({'event': 'failed', 'run': state.run_id, 'group': sha,
                            'device': copy.key[0], 'inode': copy.key[1],
                            'reason': getattr(exc, 'strerror', None) or str(exc)})
            outcome['refused'].append(Refusal('link failed', copy.original[0], copy.size,
                                              getattr(exc, 'strerror', None) or str(exc)))
            continue
        journal.append({'event': 'done', 'run': state.run_id, 'group': sha,
                        'device': copy.key[0], 'inode': copy.key[1], 'paths': copy.paths})
        state.done.add((sha, *copy.key))
        linked += 1
        outcome['freed'] += copy.size
        notify('linked', path=copy.paths[0], size=copy.size, linked=outcome['linked'] + linked,
               freed=outcome['freed'])
    return linked


def _delete_group(journal, state, group_plan, outcome, stop, notify,
                  group_index, total_groups, keeper_info):
    group, keeper = group_plan.group, group_plan.keeper
    sha = group['sha256']
    deleted = 0
    for copy in group_plan.planned:
        if stop.requested:
            break
        notify('delete-copy', path=copy.paths[0], group=group_index, groups=total_groups)
        try:
            checked = check_keeper(group, state)
            if isinstance(checked, Refusal):
                outcome['refused'].append(checked)
                break
            result = check_copy(group, copy.key, _inodes(group)[copy.key], keeper,
                                checked[1], {}, state)
            if isinstance(result, Refusal):
                outcome['refused'].append(result)
                continue
            copy = result
            info = copy.info
            if hash_local(copy.original[0], _entry(copy.original[0], info)) != sha:
                raise FolderError('content differs from the report')
            checked = check_keeper(group, state)
            if isinstance(checked, Refusal):
                raise FolderError('keeper changed before deletion')
            attrs = {name: base64.b64encode(value).decode('ascii')
                     for name, value in xattrs(copy.original[0]).items()}
            intent = journal.append({
                'event': 'intent', 'run': state.run_id, 'group': sha, 'action': 'delete',
                'keeper': keeper, 'keeper_device': keeper_info.st_dev,
                'keeper_inode': keeper_info.st_ino, 'device': copy.key[0],
                'inode': copy.key[1], 'size': info.st_size, 'mtime_ns': info.st_mtime_ns,
                'ctime_ns': info.st_ctime_ns, 'atime_ns': info.st_atime_ns,
                'mode': stat.S_IMODE(info.st_mode), 'uid': info.st_uid, 'gid': info.st_gid,
                'xattrs': list(attrs), 'xattr_values': attrs, 'sha256': sha,
                'paths': copy.paths, 'original': copy.original, 'temps': [],
                'sources': [m['path'] for m in group['members']]})
            state.intents.setdefault((sha, *copy.key), []).append(intent)
            expected_ctime = info.st_ctime_ns
            for path in copy.original:
                current = os.lstat(path)
                if changed_fields(current, dict(device=copy.key[0], inode=copy.key[1],
                                  mtime_ns=info.st_mtime_ns, ctime_ns=expected_ctime), copy.size):
                    raise FolderError(f'File changed before deletion: {path}')
                # Hold the original inode so our own unlink's ctime can be distinguished.
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    if (os.fstat(fd).st_dev, os.fstat(fd).st_ino) != copy.key:
                        raise FolderError(f'File changed before deletion: {path}')
                    os.unlink(path)
                    expected_ctime = os.fstat(fd).st_ctime_ns
                    _fsync_dir(os.path.dirname(path))
                finally:
                    os.close(fd)
            journal.append({'event': 'done', 'run': state.run_id, 'group': sha,
                            'device': copy.key[0], 'inode': copy.key[1], 'paths': copy.paths})
            state.done.add((sha, *copy.key))
            deleted += 1
            outcome['freed'] += copy.size
            notify('deleted', path=copy.paths[0], deleted=outcome['deleted'] + deleted,
                   freed=outcome['freed'])
        except (FolderError, OSError) as exc:
            journal.append({'event': 'failed', 'run': state.run_id, 'group': sha,
                            'device': copy.key[0], 'inode': copy.key[1], 'reason': str(exc)})
            outcome['refused'].append(Refusal('delete failed', copy.paths[0], copy.size,
                                              str(exc)))
    return deleted


# ── Undo ─────────────────────────────────────────────────────────────────────


def _undo_plan(events: list[dict], run_id: str | None) -> dict:
    begins = [event for event in events if event['event'] == 'begin']
    if not begins:
        raise FolderError('this journal records no duplicate apply run')
    if run_id is None:
        run_id = begins[-1]['run']
    elif not any(event['run'] == run_id for event in begins):
        raise FolderError(f'run {run_id} is not in this journal')
    intents: dict[tuple, dict] = {}
    order: list[tuple] = []
    keepers: dict[str, dict] = {}
    undone: set = set()
    keepers_undone: set = set()
    for event in events:
        if event.get('run') != run_id:
            continue
        kind = event['event']
        if kind == 'intent':
            key = (event['group'], event['device'], event['inode'])
            if key not in intents:
                intents[key] = event
                order.append(key)
        elif kind == 'keeper':
            keepers.setdefault(event['group'], event)
        elif kind == 'undo':
            undone.add((event['group'], event['device'], event['inode']))
        elif kind == 'undo-keeper':
            keepers_undone.add(event['group'])
    todo = []
    for key in reversed(order):
        if key in undone:
            continue
        intent = intents[key]
        linked = []
        if intent['action'] == 'delete':
            todo.append((key, intent, list(intent['paths'])))
            continue
        for path in intent['paths']:
            try:
                info = os.lstat(path)
            except FileNotFoundError:
                continue
            if (info.st_dev, info.st_ino) == (intent['keeper_device'], intent['keeper_inode']):
                linked.append(path)
        todo.append((key, intent, linked))
    keeper_todo = [keepers[sha] for sha in reversed(list(keepers)) if sha not in keepers_undone]
    space = {}
    for _, intent, paths in todo:
        if not paths:
            continue
        directory = os.path.dirname(paths[0])
        device = os.stat(directory).st_dev
        item = space.setdefault(device, {'needs': 0, 'free': free_bytes(directory)})
        # A surviving alias can restore missing names without allocating content.
        existing_alias = intent['action'] == 'delete' and any(os.path.lexists(p) for p in paths)
        item['needs'] += 0 if existing_alias else intent['size']
    return {'run_id': run_id, 'todo': todo, 'keepers': keeper_todo,
            'needs': sum(item['needs'] for item in space.values()),
            'free': sum(item['free'] for item in space.values()),
            'copies': sum(bool(linked) for _, _, linked in todo), 'space': list(space.values())}


def undo_preview(journal_path: Path, run_id: str | None = None) -> dict:
    return _undo_plan(read_events(journal_path.expanduser()), run_id)


def _restore_copy(intent: dict, linked: list[str], temp_base: str, journal: Journal) -> int:
    """Make each linked path of one copy an independent file again; return bytes restored."""
    first, *others = linked
    directory = os.path.dirname(first)
    temps = [os.path.join(os.path.dirname(path), f'{temp_base}-{index}')
             for index, path in enumerate(linked)]
    journal.append({'event': 'undo-intent', 'run': intent['run'], 'group': intent['group'],
                    'device': intent['device'], 'inode': intent['inode'], 'temps': temps})
    temp = temps[0]
    source = os.open(first, os.O_RDONLY | os.O_NOFOLLOW)
    created = False
    try:
        opened = os.fstat(source)
        if (opened.st_dev, opened.st_ino) != (intent['keeper_device'], intent['keeper_inode']):
            raise FolderError(f'File changed before undo: {first}')
        target = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        created = True
        digest = hashlib.sha256()
        try:
            while block := os.read(source, CHUNK):
                digest.update(block)
                view = memoryview(block)
                while view:
                    view = view[os.write(target, view):]
            os.fsync(target)
        finally:
            os.close(target)
        if digest.hexdigest() != intent['sha256'] or os.lstat(temp).st_size != intent['size']:
            raise FolderError(f'SHA-256 differs from the journal; nothing restored at {first}')
        for name in intent['xattrs']:
            os.setxattr(temp, name, os.getxattr(first, name, follow_symlinks=False),
                        follow_symlinks=False)
        made = os.lstat(temp)
        if (made.st_uid, made.st_gid) != (intent['uid'], intent['gid']):
            os.chown(temp, intent['uid'], intent['gid'], follow_symlinks=False)
        os.chmod(temp, intent['mode'])
        os.utime(temp, ns=(intent['atime_ns'], intent['mtime_ns']), follow_symlinks=False)
        os.rename(temp, first)
    except BaseException:
        if created and os.path.lexists(temp):
            os.unlink(temp)
        raise
    finally:
        os.close(source)
    _fsync_dir(directory)
    for path, alias_temp in zip(others, temps[1:]):
        os.link(first, alias_temp, follow_symlinks=False)
        os.rename(alias_temp, path)
        _fsync_dir(os.path.dirname(path))
    return intent['size']


def _restore_deleted(intent, paths, temp_base, journal):
    """Restore missing names exclusively; retain aliases and resume publication safely."""
    key = (intent['group'], intent['device'], intent['inode'])
    made = {(e['restored_device'], e['restored_inode']) for e in journal.events
            if e['event'] == 'undo-created' and e['run'] == intent['run']
            and (e['group'], e['device'], e['inode']) == key}
    existing, missing = [], []
    for path in paths:
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            missing.append(path)
            continue
        identity = (info.st_dev, info.st_ino)
        if identity not in made and identity != (intent['device'], intent['inode']):
            raise FolderError(f'Path exists; refusing to overwrite: {path}')
        if hash_local(path, _entry(path, info)) != intent['sha256']:
            raise FolderError(f'Existing copy changed: {path}')
        existing.append(path)
    if not missing:
        return 0
    if existing:
        source = existing[0]
        for path in missing:
            os.link(source, path, follow_symlinks=False)
            _fsync_dir(os.path.dirname(path))
        return 0
    source = None
    for candidate in dict.fromkeys([intent['keeper'], *intent.get('sources', [])]):
        try:
            info = os.lstat(candidate)
            if stat.S_ISREG(info.st_mode) and hash_local(candidate, _entry(candidate, info)) == intent['sha256']:
                source = candidate
                break
        except (FolderError, OSError):
            continue
    if source is None:
        raise FolderError('No surviving group member matches the journal digest')
    temp = os.path.join(os.path.dirname(missing[0]), temp_base)
    journal.append({'event': 'undo-intent', 'run': intent['run'], 'group': key[0],
                    'device': key[1], 'inode': key[2], 'temps': [temp]})
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        digest = hashlib.sha256()
        with open(source, 'rb') as stream:
            while block := stream.read(CHUNK):
                digest.update(block)
                view = memoryview(block)
                while view:
                    view = view[os.write(fd, view):]
        if digest.hexdigest() != intent['sha256'] or os.fstat(fd).st_size != intent['size']:
            raise FolderError('Source changed during undo')
        info = os.fstat(fd)
        if (info.st_uid, info.st_gid) != (intent['uid'], intent['gid']):
            os.fchown(fd, intent['uid'], intent['gid'])
        os.fchmod(fd, intent['mode'])
        for name in xattrs(temp):
            if name not in intent['xattr_values']:
                os.removexattr(fd, name)
        for name, value in intent['xattr_values'].items():
            os.setxattr(fd, name, base64.b64decode(value))
        os.utime(fd, ns=(intent['atime_ns'], intent['mtime_ns']))
        os.fsync(fd)
        journal.append({'event': 'undo-created', 'run': intent['run'], 'group': key[0],
                        'device': key[1], 'inode': key[2],
                        'restored_device': info.st_dev, 'restored_inode': info.st_ino})
        for path in missing:
            os.link(temp, path, follow_symlinks=False)
            _fsync_dir(os.path.dirname(path))
    finally:
        os.close(fd)
        os.unlink(temp)
        _fsync_dir(os.path.dirname(temp))
    return intent['size']


def undo(journal_path: Path, run_id: str | None = None, *, on_event=None) -> dict:
    """Reverse one run, last change first; refuse when free space is short."""
    journal_path = journal_path.expanduser()
    if not journal_path.exists():
        raise FolderError(f'journal not found: {journal_path}')
    notify = on_event or (lambda kind, **values: None)
    journal = Journal(journal_path)
    started = time.monotonic()
    try:
        plan = _undo_plan(journal.events, run_id)
        run_id = plan['run_id']
        outcome = {'run_id': run_id, 'plan': plan, 'restored': 0, 'bytes': 0, 'keepers': 0,
                   'skipped': [], 'errors': [], 'stopped': False, 'journal': str(journal_path)}
        if not plan['copies'] and not plan['keepers'] and not plan['todo']:
            outcome['nothing_left'] = True
            return outcome
        outcome['nothing_left'] = False
        short = next((item for item in plan['space'] if item['free'] < item['needs']), None)
        if short is not None:
            plan = dict(plan, **short)
            raise FolderError(
                f'undo needs {duplicates.human_size(plan["needs"])} free; '
                f'{duplicates.human_size(plan["free"])} is free.\n'
                f'Nothing was restored. Free at least '
                f'{duplicates.human_size(plan["needs"] - plan["free"])}\n'
                'more, then run the same command again.')
        journal.append({'event': 'undo-begin', 'run': run_id})
        # Temporary names from an undo that was interrupted.
        for event in journal.events:
            if event['event'] == 'undo-intent' and event['run'] == run_id:
                for temp in event['temps']:
                    if os.path.lexists(temp):
                        os.unlink(temp)
                        _fsync_dir(os.path.dirname(temp))
        notify('undo-start', plan=plan)
        counter = sum(event['event'] == 'undo-intent' for event in journal.events)
        with Stop() as stop:
            for key, intent, linked in plan['todo']:
                if stop.requested:
                    break
                if not linked:
                    outcome['skipped'].append(intent['paths'][0])
                    journal.append({'event': 'undo', 'run': run_id, 'group': key[0],
                                    'device': key[1], 'inode': key[2], 'restored': []})
                    continue
                notify('undo-copy', path=linked[0])
                try:
                    outcome['bytes'] += (_restore_deleted if intent['action'] == 'delete' else _restore_copy)(
                        intent, linked, f'{UNDO_PREFIX}{run_id}-{counter}', journal)
                except (FolderError, OSError) as exc:
                    outcome['errors'].append((linked[0], getattr(exc, 'strerror', None) or str(exc)))
                    continue
                finally:
                    counter += 1
                journal.append({'event': 'undo', 'run': run_id, 'group': key[0],
                                'device': key[1], 'inode': key[2], 'restored': linked})
                outcome['restored'] += 1
            outcome['stopped'] = stop.requested
            if not outcome['stopped'] and not outcome['errors']:
                for keeper in plan['keepers']:
                    try:
                        info = os.lstat(keeper['path'])
                        if (info.st_dev, info.st_ino) == (keeper['device'], keeper['inode']):
                            os.chmod(keeper['path'], keeper['mode'])
                            outcome['keepers'] += 1
                    except OSError as exc:
                        outcome['errors'].append((keeper['path'], exc.strerror or str(exc)))
                        continue
                    journal.append({'event': 'undo-keeper', 'run': run_id,
                                    'group': keeper['group']})
                journal.append({'event': 'undo-end', 'run': run_id})
        outcome['seconds'] = time.monotonic() - started
        return outcome
    finally:
        journal.close()
