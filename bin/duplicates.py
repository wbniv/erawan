#!/usr/bin/env python3
"""Read-only duplicate-file scan: walk, size groups, sample digest, complete SHA-256.

Only the last stage reads whole files. Hard-linked paths are aliases of one
inode: they are listed but never counted as reclaimable. Nothing here deletes,
moves or links anything; a reviewed report only records the action chosen for
each group, and duplicates_apply.py re-checks every rule before acting on it.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import tempfile
import time

from browser import human_size, safe_display
from docker_endpoint import is_docker
from folder_overlap import Entry, FolderError, _identity, hash_local, overlap
from locations import is_remote, normalize as normalize_location


VERSION = 2
ACTIONS = ('link', 'delete')
TAGS = ('store', 'build', 'tracked', 'container', 'other')
TAG_ORDER = ('container', 'store', 'tracked', 'build', 'other')
# Content-addressed or immutable stores: tools never rewrite these in place.
STORE = re.compile(r'/\.git/|/pack/pack-[0-9a-f]{40}\.(pack|idx|rev)$|/\.terraform/providers/|'
                   r'/(node_modules|site-packages|dist-packages)/|/\.cache/|/\.cargo/registry/|'
                   r'/\.rustup/|/go/pkg/mod/|/\.npm/|/pnpm/store/|/\.gradle/caches/|'
                   r'/\.m2/repository/')
GIT_STORE = re.compile(r'/\.git/|/pack/pack-[0-9a-f]{40}\.(pack|idx|rev)$')
CONTAINER = re.compile(r'/containerd/|/containers/storage/|/overlay2/')
BUILD = re.compile(r'/(build|\.scratch|target|dist|out|_build|cmake-build[^/]*)/')
CONTAINER_REASON = 'image layers are seen inside containers; neither link nor delete is offered'
SAMPLE = 64 * 1024
DEFAULT_MIN_SIZE = 1024 * 1024
POLICY_ORDER = ('earliest root', 'prefer prefix', 'oldest modification time',
                'fewest path components', 'lexical path')
POLICY_TEXT = 'earliest root, then --prefer, then oldest, then shortest path'
UNITS = {'': 1, 'B': 1, 'K': 1024, 'M': 1024 ** 2, 'G': 1024 ** 3, 'T': 1024 ** 4}


def parse_size(text: str) -> int:
    """Accept 1048576, 64K, 1M, 1MiB or 2G; suffixes are binary units."""
    value = text.strip().upper().removesuffix('IB').removesuffix('B')
    unit = value[-1:] if value[-1:] in UNITS and value[-1:] else ''
    number = value[:-1] if unit else value
    try:
        amount = float(number)
    except ValueError:
        raise ValueError(f'Invalid size: {text!r}') from None
    if amount < 0:
        raise ValueError(f'Invalid size: {text!r}')
    return int(amount * UNITS[unit])


def duration(seconds: float) -> str:
    if seconds < 10:
        return f'{seconds:.1f} s'
    if seconds < 60:
        return f'{seconds:.0f} s'
    minutes, rest = divmod(int(round(seconds)), 60)
    if minutes < 60:
        return f'{minutes} min {rest:02d} s'
    hours, minutes = divmod(minutes, 60)
    return f'{hours} h {minutes:02d} min'


class Progress:
    """Throttled, atomically replaced progress file for the staged loader."""

    STAGES = (('walk', 'Walk'), ('size', 'Size groups'), ('sample', 'Sample hashes'),
              ('full', 'Full SHA-256'))

    def __init__(self, path: Path | None):
        self.path = path
        self.state = {'stages': [{'name': name, 'label': label, 'state': 'pending',
                                  'detail': '', 'seconds': 0.0}
                                 for name, label in self.STAGES],
                      'meter': None, 'rates': [], 'current': None}
        self.written = 0.0
        self.started = {}
        self.rate_mark = None

    def stage(self, name: str, state: str, detail: str) -> None:
        for item in self.state['stages']:
            if item['name'] == name:
                if state == 'active' and name not in self.started:
                    self.started[name] = time.monotonic()
                item['state'] = state
                item['detail'] = detail
                now = time.monotonic()
                item['seconds'] = max(0.0, now - self.started.get(name, now))
        if state == 'done':
            self.state['meter'] = None
            self.state['current'] = None
        self.write(force=state != 'active')

    def meter(self, done: int, total: int, current: str | None = None,
              current_size: int = 0, current_done: int = 0) -> None:
        now = time.monotonic()
        if self.rate_mark is None:
            self.rate_mark = (now, done)
        elif now - self.rate_mark[0] >= 1:
            rate = (done - self.rate_mark[1]) / (now - self.rate_mark[0])
            self.state['rates'] = [*self.state['rates'][-29:], rate]
            self.rate_mark = (now, done)
        self.state['meter'] = {'done': done, 'total': total}
        self.state['current'] = ({'path': current, 'size': current_size,
                                  'done': current_done} if current else None)

    def write(self, *, force: bool = False) -> None:
        if self.path is None:
            return
        now = time.monotonic()
        if not force and now - self.written < 0.25:
            return
        self.written = now
        for item in self.state['stages']:
            if item['state'] == 'active' and item['name'] in self.started:
                item['seconds'] = now - self.started[item['name']]
        descriptor, temporary = tempfile.mkstemp(prefix='.progress-', dir=self.path.parent)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                json.dump(self.state, stream, ensure_ascii=True)
            os.replace(temporary, self.path)
        except OSError:
            try:
                os.unlink(temporary)
            except OSError:
                pass


class Record:
    """One inode at or above the minimum size and every path that reaches it."""

    __slots__ = ('root', 'device', 'inode', 'size', 'mtime_ns', 'ctime_ns', 'nlink', 'paths')

    def __init__(self, root: int, info: os.stat_result, path: str):
        self.root = root
        self.device, self.inode = info.st_dev, info.st_ino
        self.size, self.mtime_ns, self.ctime_ns = info.st_size, info.st_mtime_ns, info.st_ctime_ns
        self.nlink = info.st_nlink
        self.paths = [path]

    def entry(self) -> Entry:
        return Entry(self.paths[0], 'file', self.size, self.mtime_ns, self.ctime_ns,
                     self.device, self.inode)


class Tracker:
    """Whether a path is tracked by git, from one cached ls-files per repository."""

    def __init__(self, *, strict=False):
        self.strict = strict
        self.repo_of: dict[str, str | None] = {}
        self.tracked_in: dict[str, set[str]] = {}

    def repository(self, path: str) -> str | None:
        directory, seen, found = os.path.dirname(path), [], None
        while directory not in ('', '/'):
            if directory in self.repo_of:
                found = self.repo_of[directory]
                break
            seen.append(directory)
            if os.path.lexists(os.path.join(directory, '.git')):
                found = directory
                break
            directory = os.path.dirname(directory)
        for item in seen:
            self.repo_of[item] = found
        return found

    def tracked(self, path: str) -> str | None:
        """The enclosing repository when git tracks this path, else None."""
        if GIT_STORE.search(path):
            return None
        repo = self.repository(path)
        if repo is None:
            return None
        if repo not in self.tracked_in:
            environment = {key: value for key, value in os.environ.items()
                           if not key.startswith('GIT_')}
            try:
                result = subprocess.run(['git', '-C', repo, 'ls-files', '-z'],
                                        capture_output=True, stdin=subprocess.DEVNULL,
                                        env=environment, timeout=300)
                if self.strict and result.returncode:
                    raise FolderError(f'cannot verify Git tracking: {repo}')
                names = (set(result.stdout.decode('utf-8', 'surrogateescape').split('\0'))
                         if result.returncode == 0 else set())
            except (OSError, subprocess.SubprocessError) as exc:
                if self.strict:
                    raise FolderError(f'cannot verify Git tracking: {repo}: {exc}') from exc
                names = set()
            self.tracked_in[repo] = names
        return repo if os.path.relpath(path, repo) in self.tracked_in[repo] else None


def git_store(path: str) -> bool:
    """Recognize .git paths, pack files and bare repository contents."""
    resolved = os.path.realpath(path)
    if GIT_STORE.search(resolved):
        return True
    return any((parent / 'HEAD').is_file() and (parent / 'objects').is_dir()
               and (parent / 'refs').is_dir() for parent in Path(resolved).parents)


def path_tag(path: str, tracker: Tracker) -> tuple[str, str | None]:
    """The tag of one path under the apply rules, and its repository when tracked."""
    if CONTAINER.search(path):
        return 'container', None
    if STORE.search(path):
        return 'store', None
    repo = tracker.tracked(path)
    if repo is not None:
        return 'tracked', repo
    return ('build' if BUILD.search(path) else 'other'), None


def group_tag(group: dict) -> str:
    """container if any path is; store only if every path is in a store, because L
    marks store groups and must not make build or tracked paths read-only; otherwise
    the first of tracked, build and other held by a path outside the stores."""
    tags = {member.get('tag', 'other') for member in group['members']}
    if 'container' in tags:
        return 'container'
    if tags == {'store'}:
        return 'store'
    return next(tag for tag in ('tracked', 'build', 'other') if tag in tags or tag == 'other')


def tag_groups(groups: list[dict], tracker: Tracker | None = None) -> None:
    tracker = tracker or Tracker()
    for group in groups:
        for member in group['members']:
            member['tag'], repo = path_tag(member['path'], tracker)
            if repo is not None:
                member['repo'] = repo
            else:
                member.pop('repo', None)
        group['tag'] = group_tag(group)


def refusal(group: dict, action: str | None) -> str | None:
    """Why the review will not set this action on the group, or None."""
    if action is None:
        return None
    if group.get('tag') == 'container':
        return CONTAINER_REASON
    if action == 'delete':
        keeper = next(m for m in group['members'] if m['path'] == group['keeper'])
        for member in group['members']:
            if (member['device'], member['inode']) == (keeper['device'], keeper['inode']):
                continue
            if git_store(member['path']):
                return 'git object store'
            if member.get('tag') == 'tracked':
                return 'tracked by git'
    if action not in ACTIONS:
        return f'{action} is not implemented yet'
    return None


def next_action(group: dict) -> str | None:
    """The action after this one in the a cycle: none, link, delete, none."""
    cycle = (None, *ACTIONS)
    current = group.get('action')
    following = cycle[(cycle.index(current) + 1) % len(cycle)] if current in cycle else None
    return None if following == 'delete' and refusal(group, following) else following


def set_action(group: dict, action: str | None) -> None:
    reason = refusal(group, action)
    if reason:
        raise FolderError(reason)
    group['action'] = action


def mark_stores(report: dict) -> int:
    """Mark every store group for link; return how many groups changed."""
    changed = 0
    for group in report['groups']:
        if group.get('tag') == 'store' and group.get('action') != 'link':
            group['action'] = 'link'
            changed += 1
    report['version'] = VERSION
    return changed


def groups_under(report: dict, prefix: str) -> list[dict]:
    """Groups with at least one reclaimable copy under the directory."""
    prefer = report['policy']['prefer']
    return [group for group in report['groups']
            if any(_under(member['path'], prefix) for member in non_keepers(group, prefer))]


def mark_under(report: dict, prefix: str, action: str | None) -> tuple[int, int]:
    """Set the action on every group with a copy under PREFIX; return (changed, refused)."""
    changed = refused = 0
    for group in groups_under(report, prefix):
        if refusal(group, action):
            refused += 1
        elif group.get('action') != action:
            group['action'] = action
            changed += 1
    report['version'] = VERSION
    return changed, refused


def marked_totals(report: dict) -> dict:
    """Marked copies and bytes per action and tag, and what is never offered."""
    prefer = report['policy']['prefer']
    totals = {'link': {'bytes': 0, 'copies': 0, 'tags': {}},
              'delete': {'bytes': 0, 'copies': 0, 'tags': {}},
              'never': {'bytes': 0, 'copies': 0}}
    for group in report['groups']:
        copies = len(non_keepers(group, prefer))
        if group.get('tag') == 'container':
            totals['never']['bytes'] += group['reclaimable']
            totals['never']['copies'] += copies
        elif group.get('action') in totals:
            item = totals[group['action']]
            item['bytes'] += group['reclaimable']
            item['copies'] += copies
            item['tags'][group['tag']] = item['tags'].get(group['tag'], 0) + group['reclaimable']
    return totals


def validate(roots: list[str]) -> list[str]:
    if not roots:
        raise FolderError('Choose at least one local root')
    result = []
    for root in roots:
        if is_remote(str(root)) or is_docker(str(root)):
            raise FolderError(f'Remote and Docker roots are not supported by the duplicate scan: {root}')
        if Path(root).expanduser().is_symlink():
            raise FolderError(f'A selected root cannot be a symlink: {root}')
        path = normalize_location(root)
        if not Path(path).is_dir():
            raise FolderError(f'Local folder is missing or inaccessible: {root}')
        result.append(path)
    for index, root in enumerate(result):
        for other in result[index + 1:]:
            if overlap(root, other):
                raise FolderError(f'Nested or overlapping roots: {root} and {other}; '
                                  'choose the outer one')
    return result


def walk(roots: list[str], min_size: int, progress: Progress) -> tuple[dict, dict]:
    """Stat every entry once without following links or crossing a root's device."""
    records: dict[tuple[int, int], Record] = {}
    counts = {'files': 0, 'directories': 0, 'mounts': 0, 'devices': 0, 'kept': 0,
              'per_root': []}
    unreadable = []
    started = time.monotonic()
    devices = set()
    for index, root in enumerate(roots):
        root_info = os.stat(root, follow_symlinks=False)
        if not stat.S_ISDIR(root_info.st_mode):
            raise FolderError(f'Not a directory: {root}')
        devices.add(root_info.st_dev)
        files_before = counts['files']
        pending = [root]
        while pending:
            directory = pending.pop()
            counts['directories'] += 1
            try:
                stream = os.scandir(directory)
            except OSError as exc:
                if directory == root:
                    raise FolderError(f'Cannot read {root}: {exc}') from exc
                unreadable.append({'path': directory, 'stage': 'walk',
                                   'reason': exc.strerror or 'unreadable'})
                continue
            with stream:
                for child in stream:
                    try:
                        if child.is_symlink():
                            continue
                        info = child.stat(follow_symlinks=False)
                    except OSError as exc:
                        unreadable.append({'path': child.path, 'stage': 'walk',
                                           'reason': exc.strerror or 'unreadable'})
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        if info.st_dev != root_info.st_dev:
                            counts['mounts'] += 1
                        else:
                            pending.append(child.path)
                    elif stat.S_ISREG(info.st_mode):
                        counts['files'] += 1
                        if info.st_size < min_size:
                            continue
                        key = (info.st_dev, info.st_ino)
                        record = records.get(key)
                        if record is None:
                            records[key] = Record(index, info, child.path)
                        else:
                            record.paths.append(child.path)
                        counts['kept'] += 1
            progress.stage('walk', 'active',
                           f'{counts["files"]:,} files · {counts["directories"]:,} directories')
        after = os.stat(root, follow_symlinks=False)
        if (root_info.st_dev, root_info.st_ino) != (after.st_dev, after.st_ino):
            raise FolderError(
                f'Local root changed during inventory: {root}\n'
                'The directory was replaced while it was being walked, so the\n'
                'inventory cannot be trusted. Nothing was written.\n'
                'Rerun when the root is stable, or pass a narrower root.')
        counts['per_root'].append(counts['files'] - files_before)
    counts['devices'] = len(devices)
    counts['inodes'] = len(records)
    counts['unreadable'] = len(unreadable)
    counts['seconds'] = time.monotonic() - started
    return records, {'counts': counts, 'unreadable': unreadable}


def sample_digest(record: Record) -> bytes:
    """BLAKE2b of the first and last 64 KiB, refusing a file that changes."""
    path = record.paths[0]
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    try:
        opened = os.fstat(descriptor)
        if _identity(opened) != (record.device, record.inode, record.size,
                                 record.mtime_ns, record.ctime_ns):
            raise FolderError(f'File changed since inventory: {path}')
        digest = hashlib.blake2b(digest_size=16)
        if record.size <= 2 * SAMPLE:
            digest.update(os.pread(descriptor, record.size, 0))
        else:
            digest.update(os.pread(descriptor, SAMPLE, 0))
            digest.update(os.pread(descriptor, SAMPLE, record.size - SAMPLE))
        if _identity(os.fstat(descriptor)) != _identity(opened):
            raise FolderError(f'File changed while sampling: {path}')
    finally:
        os.close(descriptor)
    return digest.digest()


def _skip(skipped: list, record: Record, stage_name: str, exc: Exception) -> None:
    reason = (str(exc).split(':', 1)[0] if isinstance(exc, FolderError) else
              getattr(exc, 'strerror', None) or str(exc))
    skipped.append({'path': record.paths[0], 'stage': stage_name, 'reason': reason})


def scan(roots: list[str], *, min_size: int = DEFAULT_MIN_SIZE,
         prefer: list[str] | None = None, progress_path: Path | None = None) -> dict:
    roots = validate(roots)
    progress = Progress(progress_path)
    started = time.monotonic()
    progress.stage('walk', 'active', 'starting')
    records, walked = walk(roots, min_size, progress)
    counts = walked['counts']
    progress.stage('walk', 'done',
                   f'{counts["files"]:,} files · {counts["directories"]:,} directories · '
                   f'{counts["devices"]} device{"s" * (counts["devices"] != 1)} · '
                   f'{counts["unreadable"]:,} unreadable entries skipped')

    by_size: dict[int, list[Record]] = {}
    for record in records.values():
        by_size.setdefault(record.size, []).append(record)
    size_groups = {size: items for size, items in by_size.items() if len(items) >= 2}
    del by_size
    size_bound = sum(size * (len(items) - 1) for size, items in size_groups.items())
    size_stage = {'files': len(records), 'groups': len(size_groups),
                  'inodes': sum(len(items) for items in size_groups.values()),
                  'reclaimable_bound': size_bound}
    progress.stage('size', 'done',
                   f'{len(records):,} files ≥ {human_size(min_size)} → '
                   f'{len(size_groups):,} same-size groups ({human_size(size_bound)})')

    skipped: list[dict] = []
    sample_started = time.monotonic()
    sample_total = size_stage['inodes']
    sampled = 0
    candidates: list[list[Record]] = []
    progress.stage('sample', 'active', f'0 of {sample_total:,} files')
    for size, items in sorted(size_groups.items(), key=lambda item: -item[0] * (len(item[1]) - 1)):
        buckets: dict[bytes, list[Record]] = {}
        for record in items:
            try:
                buckets.setdefault(sample_digest(record), []).append(record)
            except (FolderError, OSError) as exc:
                _skip(skipped, record, 'sample', exc)
            sampled += 1
            progress.meter(sampled, sample_total, record.paths[0], size, 0)
            progress.state['stages'][2]['detail'] = (
                f'head + tail 64 KiB each · {sampled:,} of {sample_total:,} files')
            progress.write()
        candidates.extend(group for group in buckets.values() if len(group) >= 2)
    del size_groups
    sample_bound = sum(group[0].size * (len(group) - 1) for group in candidates)
    to_read = sum(record.size for group in candidates for record in group)
    sample_stage = {'files': sampled, 'groups': len(candidates),
                    'inodes': sum(len(group) for group in candidates),
                    'reclaimable_bound': sample_bound, 'bytes': to_read,
                    'seconds': time.monotonic() - sample_started}
    progress.stage('sample', 'done',
                   f'head + tail 64 KiB each → {len(candidates):,} groups still match '
                   f'({human_size(sample_bound)})')

    full_started = time.monotonic()
    read = 0
    hashed = 0
    total_files = sample_stage['inodes']
    verified: list[tuple[str, list[Record]]] = []
    progress.stage('full', 'active', f'0 of {human_size(to_read)} read')
    for group in candidates:
        buckets: dict[str, list[Record]] = {}
        for record in group:
            base = read

            def advance(amount, record=record, base=base):
                nonlocal read
                read += amount
                elapsed = time.monotonic() - full_started
                rate = read / elapsed if elapsed > 0 else 0
                left = (to_read - read) / rate if rate else 0
                progress.meter(read, to_read, record.paths[0], record.size, read - base)
                progress.state['stages'][3]['detail'] = (
                    f'{human_size(read)} of {human_size(to_read)} read · '
                    f'{hashed:,} of {total_files:,} files · {human_size(rate)}/s · '
                    f'about {duration(left)} left')
                progress.write()

            try:
                digest = hash_local(record.paths[0], record.entry(), progress=advance)
                buckets.setdefault(digest, []).append(record)
            except (FolderError, OSError) as exc:
                _skip(skipped, record, 'full', exc)
            read = base + record.size
            hashed += 1
        verified.extend((digest, members) for digest, members in buckets.items()
                        if len(members) >= 2)
    full_stage = {'files': hashed, 'bytes': read, 'groups': len(verified),
                  'inodes': sum(len(members) for _, members in verified),
                  'seconds': time.monotonic() - full_started}
    progress.stage('full', 'done',
                   f'{human_size(read)} read → {len(verified):,} verified groups')

    groups = []
    for digest, members in verified:
        rows = []
        for record in members:
            for position, path in enumerate(record.paths):
                root = next(index for index, item in enumerate(roots)
                            if path == item or path.startswith(item.rstrip('/') + '/'))
                rows.append({'path': path, 'root': root, 'inode': record.inode,
                             'device': record.device, 'nlink': record.nlink,
                             'mtime_ns': record.mtime_ns, 'ctime_ns': record.ctime_ns,
                             'mtime': time.strftime('%Y-%m-%dT%H:%M:%SZ',
                                                    time.gmtime(record.mtime_ns / 1e9)),
                             'alias': position > 0})
        groups.append({'sha256': digest, 'size': members[0].size, 'members': rows,
                       'keeper': None, 'keeper_source': 'policy', 'reclaimable': 0,
                       'action': None, 'tag': 'other'})
    tag_groups(groups)
    used = 0
    for device_root in {os.stat(root).st_dev: root for root in roots}.values():
        details = os.statvfs(device_root)
        used += (details.f_blocks - details.f_bfree) * details.f_frsize
    report = {'version': VERSION, 'roots': roots, 'min_size': min_size,
              'policy': {'order': list(POLICY_ORDER), 'prefer': [], 'reviewed': 0},
              'stages': {'walk': {key: value for key, value in counts.items()},
                         'size': size_stage, 'sample': sample_stage, 'full': full_stage,
                         'seconds': time.monotonic() - started},
              'filesystem_used': used, 'groups': groups, 'directories': [], 'pairs': [],
              'skipped': skipped, 'unreadable': walked['unreadable']}
    apply_policy(report, prefer or [])
    return report


def _prefix(value: str) -> str:
    return os.path.abspath(os.path.expanduser(value)).rstrip('/') or '/'


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix.rstrip('/') + '/')


def _rank(member: dict, prefer: list[str]) -> tuple:
    preferred = next((index for index, prefix in enumerate(prefer)
                      if _under(member['path'], prefix)), len(prefer))
    return (member['root'], preferred, member['mtime_ns'], member['path'].count('/'),
            member['path'])


def apply_policy(report: dict, prefer: list[str]) -> None:
    """Choose keepers by policy, keeping any chosen in the review, then attribute."""
    prefer = [_prefix(item) for item in prefer]
    report['policy']['prefer'] = prefer
    for group in report['groups']:
        if group['keeper_source'] != 'review' or not any(
                member['path'] == group['keeper'] for member in group['members']):
            group['keeper'] = min(group['members'], key=lambda item: _rank(item, prefer))['path']
            group['keeper_source'] = 'policy'
    attribute(report)


def set_keeper(report: dict, group: dict, path: str) -> None:
    if not any(member['path'] == path for member in group['members']):
        raise FolderError(f'Not a member of this group: {path}')
    group['keeper'] = path
    group['keeper_source'] = 'review'
    attribute(report)


def non_keepers(group: dict, prefer: list[str]) -> list[dict]:
    """The best-ranked path of every inode other than the keeper's."""
    keeper_inode = next((member['device'], member['inode']) for member in group['members']
                        if member['path'] == group['keeper'])
    best: dict[tuple[int, int], dict] = {}
    for member in group['members']:
        key = (member['device'], member['inode'])
        if key != keeper_inode and (key not in best or
                                    _rank(member, prefer) < _rank(best[key], prefer)):
            best[key] = member
    return list(best.values())


def attribute(report: dict) -> None:
    """Recompute reclaimable bytes per group, per directory and per sibling pair."""
    roots = report['roots']
    prefer = report['policy']['prefer']
    folders: dict[str, list] = {}
    pairs: dict[tuple[str, str], dict] = {}
    for index, group in enumerate(report['groups']):
        size = group['size']
        others = non_keepers(group, prefer)
        group['reclaimable'] = size * len(others)
        for member in others:
            root = roots[member['root']]
            parts = member['path'][len(root.rstrip('/')) + 1:].split('/')
            entries = [(root, 'directory')]
            entries += [(root.rstrip('/') + '/' + '/'.join(parts[:end]), 'directory')
                        for end in range(1, len(parts))]
            if len(parts) == 1:
                # A file directly in a root is its own top-level entry, so the
                # top-level totals always add up to the headline.
                entries.append((member['path'], 'file'))
            for path, kind in entries:
                item = folders.setdefault(path, [0, set(), member['root'], kind])
                item[0] += size
                item[1].add(index)
        units: dict[str, set[str]] = {}
        keeper_unit = None
        for member in group['members']:
            root = roots[member['root']]
            relative = member['path'][len(root.rstrip('/')) + 1:]
            top, _, rest = relative.partition('/')
            if not rest:
                continue
            unit = root.rstrip('/') + '/' + top
            units.setdefault(unit, set()).add(rest)
            if member['path'] == group['keeper']:
                keeper_unit = unit
        names = sorted(units)
        for first_index, first in enumerate(names):
            for second in names[first_index + 1:]:
                pair = pairs.setdefault((first, second), {
                    'a': first, 'b': second, 'bytes': 0, 'same_path_bytes': 0,
                    'other_path_bytes': 0, 'groups': 0, 'votes': {first: 0, second: 0}})
                pair['bytes'] += size
                pair['groups'] += 1
                key = 'same_path_bytes' if units[first] & units[second] else 'other_path_bytes'
                pair[key] += size
                if keeper_unit in (first, second):
                    pair['votes'][keeper_unit] += size
    report['directories'] = [
        {'path': path, 'root': values[2], 'kind': values[3], 'reclaimable': values[0],
         'groups': len(values[1])}
        for path, values in sorted(folders.items(), key=lambda item: (-item[1][0], item[0]))]
    ranked = sorted(pairs.values(), key=lambda item: (-item['bytes'], item['a'], item['b']))[:20]
    for pair in ranked:
        votes = pair.pop('votes')
        keep = max((pair['a'], pair['b']), key=lambda unit: (votes[unit], unit == pair['a']))
        pair['keep'] = keep
        pair['from'] = pair['b'] if keep == pair['a'] else pair['a']
    report['pairs'] = ranked
    report['groups'].sort(key=lambda group: (-group['reclaimable'], group['sha256']))
    report['reclaimable'] = sum(group['reclaimable'] for group in report['groups'])
    report['policy']['reviewed'] = sum(group['keeper_source'] == 'review'
                                       for group in report['groups'])


def consolidate_argv(pair: dict) -> list[str]:
    return ['erawan', 'directories', 'consolidate', '--keep', pair['keep'],
            '--from', pair['from']]


def top_level(report: dict) -> list[dict]:
    """Entries one level below each root; their totals add up to the headline."""
    depths = [root.rstrip('/').count('/') + 1 for root in report['roots']]
    return [item for item in report['directories']
            if item['path'].count('/') == depths[item['root']]
            and item['path'] != report['roots'][item['root']]]


def display_path(report: dict, member: dict) -> str:
    root = report['roots'][member['root']]
    relative = member['path'][len(root.rstrip('/')) + 1:] or member['path']
    if len(report['roots']) > 1:
        relative = f'{chr(65 + member["root"])}:{relative}'
    return safe_display(relative)


def entry_label(report: dict, item: dict) -> str:
    root = report['roots'][item['root']]
    name = item['path'][len(root.rstrip('/')) + 1:] or item['path']
    if len(report['roots']) > 1:
        name = f'{chr(65 + item["root"])}:{name}'
    return safe_display(name) + ('/' if item['kind'] == 'directory' else '')


def relative_label(report: dict, path: str) -> str:
    """A path below one of the roots, as the review and text report show it."""
    for index, root in enumerate(report['roots']):
        if _under(path, root):
            name = path[len(root.rstrip('/')) + 1:] or path
            if len(report['roots']) > 1:
                name = f'{chr(65 + index)}:{name}'
            return safe_display(name)
    return safe_display(path)


def pair_label(report: dict, pair: dict) -> str:
    return f'{relative_label(report, pair["a"])}/ ⇄ {relative_label(report, pair["b"])}/'


def pair_lines(report: dict, pair: dict, width: int, narrow: bool = False) -> list[str]:
    """The pair's names, then its shared-byte figures, each fitted to the width."""
    room = max(10, (width - 10) // 2)
    names = (f'   {shorten(relative_label(report, pair["a"]), room)}/ ⇄ '
             f'{shorten(relative_label(report, pair["b"]), room)}/')
    figures = (f'   {human_size(pair["same_path_bytes"])} identical at the same relative paths' +
               ('' if narrow else f', {human_size(pair["other_path_bytes"])} at different paths'))
    return [shorten(names, width), shorten(figures, width)]


def shorten(text: str, width: int) -> str:
    if width <= 1 or len(text) <= width:
        return text[:max(width, 0)] if width < len(text) else text
    head = (width - 1) * 2 // 5
    return text[:head] + '…' + text[len(text) - (width - 1 - head):]


def summary_lines(report: dict, *, narrow: bool = False) -> list[str]:
    """Header, funnel and totals shared by the text report and the review."""
    walk_counts = report['stages']['walk']
    size, sample, full = (report['stages'][key] for key in ('size', 'sample', 'full'))
    if narrow:
        return [f'   {walk_counts["files"]:,} files · {size["files"]:,} ≥ '
                f'{human_size(report["min_size"])} · {size["groups"]:,} → '
                f'{sample["groups"]:,} → {full["inodes"]:,} copies',
                f'   {len(report["groups"]):,} groups · reclaimable '
                f'{human_size(report["reclaimable"])} logical · '
                f'{duration(report["stages"]["seconds"])}']
    unreadable = walk_counts['unreadable']
    devices = walk_counts['devices']
    lines = [f'   {walk_counts["files"]:,} files walked in {duration(walk_counts["seconds"])} · '
             f'{devices} device{"s" * (devices != 1)}' +
             (f' · {walk_counts["mounts"]:,} mount points not crossed' if walk_counts['mounts'] else '') +
             (f' · {unreadable:,} unreadable entries skipped (--show-skipped)' if unreadable else ''),
             f'   {size["files"]:,} files ≥ {human_size(report["min_size"])} → '
             f'{size["groups"]:,} same-size groups → {sample["groups"]:,} sample matches → '
             f'{full["inodes"]:,} verified copies']
    used = report['filesystem_used']
    share = f' ({100 * report["reclaimable"] / used:.1f}% of {human_size(used)} used)' if used else ''
    lines.append(f'   {len(report["groups"]):,} groups · reclaimable '
                 f'{human_size(report["reclaimable"])} logical{share} · '
                 f'scan {duration(report["stages"]["seconds"])}')
    return lines


def render_text(report: dict, *, limit: int = 10, width: int = 100,
                show_skipped: bool = False) -> list[str]:
    narrow = width < 90
    lines = ['Duplicate files · ' + f'{len(report["roots"])} root{"s" * (len(report["roots"]) != 1)}'
             ' · read-only · complete SHA-256' + ('' if narrow else ' for every reported group')]
    for index, root in enumerate(report['roots']):
        lines.append(f'{chr(65 + index)}  {safe_display(root)}')
    lines += summary_lines(report, narrow=narrow)
    if not report['groups']:
        lines += ['', f'No duplicate files of {human_size(report["min_size"])} or more '
                      f'under {"this root" if len(report["roots"]) == 1 else "these roots"}.']
        if report['min_size'] > 64 * 1024:
            lines += ['Smaller files were not examined. To include them:',
                      '   ' + shlex.join(['erawan', 'directories', 'duplicates',
                                          *report['roots'], '--min-size', '64K'])]
    else:
        tops = top_level(report)
        shown = tops[:3 if narrow else 5]
        lines += ['', 'Reclaimable by directory' +
                  ('' if narrow else f' (default keeper policy; totals add up to '
                                     f'{human_size(report["reclaimable"])})')]
        for item in shown:
            label = shorten(entry_label(report, item), width - (15 if narrow else 30))
            lines.append(f'   {human_size(item["reclaimable"]):>10}  ' +
                         ('' if narrow else f'{item["groups"]:>6,} groups   ') + label)
        rest = tops[len(shown):]
        if rest:
            rest_bytes = sum(item['reclaimable'] for item in rest)
            lines.append(f'   {human_size(rest_bytes):>10}  ' +
                         ('' if narrow else f'{"":>6}          ') +
                         f'({len(rest):,} other entries)')
        lines += ['', 'Largest groups' +
                  ('' if narrow else ' (reclaimable · copies × size · ★ keeper)')]
        chosen = report['groups'][:limit if limit else None]
        for group in chosen:
            inodes = len({(m['device'], m['inode']) for m in group['members']})
            ordered = sorted(group['members'], key=lambda m: m['path'] != group['keeper'])
            visible = 3 if len(ordered) <= 3 else 2
            left = (f'   {human_size(group["reclaimable"]):>10}  {inodes:>3}×  ' if narrow else
                    f'   {human_size(group["reclaimable"]):>10}  {inodes:>3} × '
                    f'{human_size(group["size"]):>10}  ')
            pad = ' ' * len(left)
            for position, member in enumerate(ordered[:visible]):
                mark = '★ ' if member['path'] == group['keeper'] else ('= ' if member['alias'] else '  ')
                path = shorten(display_path(report, member), width - len(left) - 3)
                lines.append((left if position == 0 else pad) + mark + path)
            if len(ordered) > visible:
                lines.append(pad + f'  … {len(ordered) - visible:,} more paths')
        remaining = len(report['groups']) - len(chosen)
        if remaining:
            lines.append(f'   {remaining:,} more groups · ' +
                         ('--json FILE for all' if narrow else
                          '--limit 0 prints all · --json FILE writes every group and member'))
    aliases = sum(member['alias'] for group in report['groups'] for member in group['members'])
    lines += ['', f'Hard links: {aliases:,} paths share an inode with a listed member '
                  'and are not counted.' if not narrow else f'Hard links: {aliases:,} not counted.']
    changed = len(report['skipped'])
    if changed:
        lines.append(f'Changed during scan: {changed:,} files left out' + (
            '.' if narrow else ' because they changed or could not be read (--show-skipped).'))
    if report['pairs']:
        pair = report['pairs'][0]
        lines += ['', 'Biggest directory pair sharing content',
                  *pair_lines(report, pair, width, narrow),
                  '   If these two trees should become one, review with the existing command:',
                  '   ' + shlex.join(consolidate_argv(pair))]
    if show_skipped:
        lines += ['', 'Skipped entries']
        for item in [*report['unreadable'], *report['skipped']]:
            lines.append(f'   {item["stage"]:6} {item["reason"]}: {safe_display(item["path"])}')
        if not report['unreadable'] and not report['skipped']:
            lines.append('   none')
    lines += ['', 'No files were changed. Nothing is deleted or linked by this command.']
    return lines
