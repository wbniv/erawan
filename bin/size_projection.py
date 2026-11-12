"""Immutable, exact-path folder totals for saved catalog and comparison views."""

from __future__ import annotations

from dataclasses import dataclass
from collections import defaultdict
from types import MappingProxyType


@dataclass(frozen=True)
class Group:
    path: str
    depth: int
    files: int
    bytes: int
    stages: tuple[tuple[str, int], ...]
    selectable: int


@dataclass(frozen=True)
class Projection:
    groups: tuple[Group, ...]
    files: int
    bytes: int
    by_path: object
    children_by_parent: object

    def descendants(self, folder: str, rows) -> list:
        prefix = folder + '/' if folder else ''
        return [row for row in rows if row.path.startswith(prefix)]


@dataclass(frozen=True)
class ClassifiedGroup:
    path: str
    depth: int
    files: int
    bytes: int
    parts: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class ClassifiedProjection:
    groups: tuple[ClassifiedGroup, ...]
    files: int
    bytes: int
    parts: tuple[tuple[str, int], ...]
    by_path: object
    children_by_parent: object


def _indexes(groups):
    by_path = {group.path: group for group in groups}
    children = defaultdict(list)
    for group in groups:
        if group.path:
            children[group.path.rpartition('/')[0]].append(group)
    return (MappingProxyType(by_path),
            MappingProxyType({parent: tuple(sorted(items,
                                               key=lambda group: (-group.bytes, group.path)))
                              for parent, items in children.items()}))


def classified_rows(rows) -> ClassifiedProjection:
    """Aggregate exact file path, byte count, and one exclusive classification."""
    totals = defaultdict(lambda: [0, 0, defaultdict(int)])
    files = total = 0
    categories = defaultdict(int)
    for path, size, category in rows:
        if size < 0:
            raise ValueError(f'unknown size for {path!r}')
        files += 1
        total += size
        categories[category] += size
        parts = path.split('/')
        for end in range(len(parts)):
            folder = '/'.join(parts[:end])
            item = totals[folder]
            item[0] += 1
            item[1] += size
            item[2][category] += size
    totals['']
    groups = tuple(ClassifiedGroup(path, path.count('/') + 1 if path else 0,
                                   values[0], values[1], tuple(sorted(values[2].items())))
                   for path, values in sorted(totals.items(), key=lambda item: (
                       item[0].count('/'), -item[1][1], item[0])))
    by_path, children = _indexes(groups)
    return ClassifiedProjection(groups, files, total, tuple(sorted(categories.items())),
                                by_path, children)


def compare_projection(report: dict, root_index: int) -> ClassifiedProjection:
    """Classify only completed comparison data; issue no remote requests."""
    inventories = report['inventories']
    other_digests = {entry.get('sha256') for index, inventory in enumerate(inventories)
                     if index != root_index for entry in inventory.values()
                     if entry['kind'] == 'file' and entry.get('sha256')}
    conflicts = {row['path'] for row in report['rows']
                 if row['status'] in ('content-conflict', 'type-conflict', 'link-conflict')
                 and root_index in row['locations']}
    rows = []
    for path, entry in inventories[root_index].items():
        if entry['kind'] != 'file':
            continue
        category = ('conflict' if path in conflicts else
                    'covered elsewhere' if entry.get('sha256') in other_digests else
                    'unique/unverified')
        rows.append((path, entry['size'], category))
    result = classified_rows(rows)
    if result.bytes != report['coverage'][root_index]['bytes']:
        raise ValueError('comparison visualization does not reconcile with coverage')
    return result


def merge_projection(plan: dict, root_index: int) -> ClassifiedProjection:
    """Classify file actions for one FROM root; no apply or removal inference."""
    labels = {'identical': 'already in KEEP', 'new': 'copy from this root',
              'shared': 'copy from another FROM', 'resolved': 'keep-both copy',
              'conflict': 'unresolved conflict'}
    rows = [(item['path'], item['size'], labels[item['status']])
            for item in plan['actions'] if item['source'] == root_index and
            item['kind'] == 'file']
    result = classified_rows(rows)
    if result.bytes != plan['sources'][root_index - 1]['bytes']:
        raise ValueError('merge visualization does not reconcile with plan')
    return result


def duplicates_projection(report: dict, root_index: int) -> ClassifiedProjection:
    """Reclaimable bytes of non-kept copies under one root; no file is read."""
    from duplicates import non_keepers

    root = report['roots'][root_index].rstrip('/')
    prefer = report['policy']['prefer']
    rows = []
    for group in report['groups']:
        # One row per non-kept inode, at the path its bytes are attributed to.
        for member in non_keepers(group, prefer):
            if member['root'] == root_index:
                rows.append((member['path'][len(root) + 1:], group['size'], 'reclaimable copy'))
    result = classified_rows(rows)
    expected = next((item['reclaimable'] for item in report['directories']
                     if item['root'] == root_index and item['path'] == report['roots'][root_index]), 0)
    if result.bytes != expected:
        raise ValueError('duplicate visualization does not reconcile with the report')
    return result


def group_rows(rows) -> Projection:
    """Sum each pathname once, including it in every ancestor folder.

    The root group is always present. `rows` may be remaining-catalog rows or
    records with path/size/stage/selectable attributes from another report.
    """
    totals = defaultdict(lambda: [0, 0, defaultdict(int), 0])
    count = 0
    total = 0
    for row in rows:
        if row.size < 0:
            raise ValueError(f'unknown size for {row.path!r}')
        count += 1
        total += row.size
        parts = row.path.split('/')
        for end in range(len(parts)):
            folder = '/'.join(parts[:end])
            item = totals[folder]
            item[0] += 1
            item[1] += row.size
            item[2][row.stage] += 1
            item[3] += bool(row.selectable)
    totals['']  # Include a zero-byte root for an empty view.
    groups = tuple(Group(path, path.count('/') + 1 if path else 0,
                         values[0], values[1], tuple(sorted(values[2].items())),
                         values[3]) for path, values in sorted(
                             totals.items(), key=lambda item: (item[0].count('/'),
                             -item[1][1], item[0])))
    by_path, children = _indexes(groups)
    return Projection(groups, count, total, by_path, children)


def direct_children(projection, parent: str = '') -> tuple:
    return projection.children_by_parent.get(parent, ())


def bar(part: int, total: int, width: int) -> str:
    if width <= 0:
        return ''
    cells = min(width, round(width * part / total)) if total else 0
    return '█' * cells + '░' * (width - cells)
