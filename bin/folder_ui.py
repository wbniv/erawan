#!/usr/bin/env python3
"""Shared curses review screens for selected-folder comparison and merge."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import curses
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tempfile
import time

from browser import browser_screen, draw, human_size, safe_display, treemap_rectangles
import duplicates
from folder_cli import _outside_roots, _save_json
from folder_merge import apply_resolutions
from folder_overlap import Entry, FolderError, Inventory, full_path
from size_projection import (compare_projection, duplicates_projection, merge_projection,
                             direct_children, bar)
from size_tree import Node
from size_gradient import GradientCanvas, STATUS_COLORS, DIRECT_FILES, folder_color


SCRIPT = Path(__file__).resolve().with_name('folder_cli.py')
STATUS_GLYPH = {'covered elsewhere': '█', 'already in KEEP': '█',
                'unique/unverified': '▓', 'copy from this root': '▓',
                'copy from another FROM': '▒', 'keep-both copy': '▌',
                'conflict': '░', 'unresolved conflict': '░', 'reclaimable copy': '█'}
STATUS_SHORT = {'reclaimable copy': 'copies', 'covered elsewhere': 'covered', 'already in KEEP': 'KEEP',
                'unique/unverified': 'unique?', 'copy from this root': 'copy',
                'copy from another FROM': 'peer', 'keep-both copy': 'both',
                'conflict': 'conflict', 'unresolved conflict': 'conflict'}


def _compact_parts(parts):
    def amount(value):
        for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
            if value < 1024 or unit == 'TiB':
                return f'{value:.0f}{unit}' if unit == 'B' else f'{value:.1f}{unit}'
            value /= 1024
    return ' · '.join(f'{STATUS_GLYPH.get(label, "▐")}{STATUS_SHORT.get(label, label)} '
                      f'{amount(value)}' for label, value in parts)


def _build_projections(screen, builder):
    """Keep the terminal responsive while grouping a large completed report."""
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='size-projection')
    future = worker.submit(builder)
    started = time.monotonic()
    screen.timeout(100)
    try:
        while not future.done():
            height, width = screen.getmaxyx()
            screen.erase()
            draw(screen, 0, 0, 'Building directory size view', width - 1,
                 curses.A_REVERSE | curses.A_BOLD)
            draw(screen, 2, 0,
                 f'Grouping completed report bytes · {time.monotonic() - started:.0f}s',
                 width - 1)
            draw(screen, height - 1, 0, 'No additional disk or remote scan',
                 width - 1, curses.A_REVERSE)
            screen.refresh()
            screen.getch()
        return future.result()
    finally:
        screen.timeout(-1)
        worker.shutdown(wait=False, cancel_futures=True)


def _status_map(screen, y, x, width, parts, total):
    """Draw one proportional row of category tiles with exact values below."""
    if total <= 0:
        draw(screen, y, x, ' ' * width, width)
        return
    used = 0
    for index, (label, amount) in enumerate(parts):
        span = (width - used if index == len(parts) - 1 else
                round(width * amount / total) if total else 0)
        span = max(0, min(span, width - used))
        if span:
            draw(screen, y, x + used, STATUS_GLYPH.get(label, '▐') * span, span)
            used += span
    if used < width:
        draw(screen, y, x + used, ' ' * (width - used), width - used)


def _status_treemap(screen, y, x, width, height, parts, gradient=None):
    tiles = [Node(label, label, False, amount) for label, amount in
             sorted(parts, key=lambda part: (-part[1], part[0])) if amount > 0]
    for tile, left, top, span, rows in treemap_rectangles(tiles, x, y, width, height):
        glyph = STATUS_GLYPH.get(tile.name, '▐')
        tile_label = f'{STATUS_SHORT.get(tile.name, tile.name)} · {human_size(tile.size)}'
        for line in range(top, top + rows):
            draw(screen, line, left, glyph * span, span)
        if span >= 14 and rows >= 2:
            draw(screen, top, left + 1,
                 f' {tile_label} ', span - 2,
                 curses.A_REVERSE)
        if gradient is not None:
            gradient.tile(left, top, span, rows,
                          STATUS_COLORS.get(tile.name, DIRECT_FILES),
                          ((0, tile_label),)
                          if span >= 14 and rows >= 2 else ())


def _classified_view(screen, roots, projections, title, removal=None):
    """Navigate cached comparison or merge bytes without a new scan."""
    selected = 0
    folder = ''
    item_index = 0
    screen.timeout(-1)
    while True:
        height, width = screen.getmaxyx()
        gradient = GradientCanvas(width, height)
        projection = projections[selected]
        group = projection.by_path.get(folder, projection.groups[0])
        children = direct_children(projection, folder)
        item_index = min(item_index, max(0, len(children) - 1))
        screen.erase()
        draw(screen, 0, 0, f'{title} · {selected + 1}/{len(roots)} · source lengths',
             width - 1, curses.A_REVERSE | curses.A_BOLD)
        draw(screen, 1, 0, f'ROOT  {safe_display(roots[selected])}', width - 1)
        draw(screen, 2, 0,
             f'/{safe_display(folder)} · {group.files:,} files · {group.bytes:,} bytes',
             width - 1)
        if height >= 18:
            parts = list(group.parts)
            map_height = min(7, max(3, height // 3))
            _status_treemap(screen, 4, 1, max(1, width - 3), map_height,
                            parts, gradient)
            legend_start = 5 + map_height
            for index, (label, amount) in enumerate(parts):
                draw(screen, legend_start + index, 0,
                     f'{STATUS_GLYPH.get(label, "▐")} {label}: {amount:,} B', width - 1)
            start = legend_start + len(parts) + 1
        else:
            draw(screen, 3, 0, _compact_parts(group.parts), width - 1)
            start = 5
        page = max(1, height - start - 2)
        first = max(0, item_index - page + 1)
        for index, child in enumerate(children[first:first + page], first):
            name = safe_display(child.path.rsplit('/', 1)[-1]) + '/'
            bar_width = max(4, min(30, width // 3))
            bar_text = bar(child.bytes, group.bytes, bar_width)
            line = (f'{"›" if index == item_index else " "} '
                    f'{child.bytes:>12,} B  '
                    f'{bar_text}  {name}')
            draw(screen, start + index - first, 0, line, width - 1,
                 curses.A_REVERSE if index == item_index else 0)
            gradient.bar(line.index(bar_text), start + index - first,
                         bar_width, bar_text.count('█'), folder_color(child.path),
                         selected=index == item_index)
        if not children:
            draw(screen, start, 0, 'No child directories; this total includes direct files.', width - 1)
        if removal is not None:
            draw(screen, height - 2, 0,
                 'Source removal: ' +
                 ('ON after full verification' if removal else 'OFF') +
                 ' · unresolved conflicts block removal · planned copy needs verification',
                 width - 1)
        draw(screen, height - 1, 0,
             'Tab next root  ↑↓ select  Enter directory  ←/h parent  Esc summary',
             width - 1, curses.A_REVERSE)
        screen.refresh()
        gradient.paint()
        key = screen.getch()
        if key in (27, 3, ord('q')):
            return
        if key == 9:
            selected = (selected + 1) % len(roots)
            folder = ''
            item_index = 0
        elif key in (curses.KEY_DOWN, ord('j')):
            item_index = min(max(0, len(children) - 1), item_index + 1)
        elif key in (curses.KEY_UP, ord('k')):
            item_index = max(0, item_index - 1)
        elif key in (10, 13, curses.KEY_ENTER) and children:
            folder = children[item_index].path
            item_index = 0
        elif key in (curses.KEY_LEFT, ord('h')):
            folder = folder.rpartition('/')[0]
            item_index = 0


SPARK = '▁▂▃▄▅▆▇█'


def _staged_progress(screen, row: int, width: int, path: Path, spinner: str) -> int:
    """Draw the stage list a command keeps in its progress file; return the next row."""
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError):
        return row
    for stage in state.get('stages', []):
        glyph = {'done': '✓', 'active': spinner}.get(stage['state'], '·')
        seconds = (duplicates.duration(stage['seconds'])
                   if stage['state'] != 'pending' else '')
        line = f'{glyph}  {stage["label"]:<15} {stage["detail"]}'
        draw(screen, row, 0, line, width - 1,
             curses.A_BOLD if stage['state'] == 'active' else 0)
        if seconds and len(line) + len(seconds) + 3 < width:
            draw(screen, row, width - len(seconds) - 2, seconds, len(seconds))
        row += 1
    meter = state.get('meter')
    if meter and meter['total']:
        row += 1
        meter_width = max(10, min(60, width - 12))
        share = 100 * meter['done'] / meter['total']
        draw(screen, row, 3, f'{bar(meter["done"], meter["total"], meter_width)} {share:.0f}%',
             width - 4)
        row += 1
    rates = state.get('rates') or []
    if rates:
        top = max(rates) or 1
        draw(screen, row, 3, 'recent read rate  ' + ''.join(
            SPARK[min(7, int(8 * rate / top))] for rate in rates), width - 4)
        row += 1
    current = state.get('current')
    if current:
        share = 100 * current['done'] / current['size'] if current['size'] else 0
        tail = f'  ({human_size(current["size"])}, {share:.0f}%)'
        name = duplicates.shorten(safe_display(current['path']), max(10, width - 20 - len(tail)))
        draw(screen, row, 3, f'now hashing  {name}{tail}', width - 4)
        row += 1
    return row


def _run_with_progress(screen, argv: list[str], title: str,
                       progress_file: Path | None = None,
                       notes: tuple[str, ...] = ()) -> tuple[bool, str]:
    """Keep curses responsive while a separate, cancellable command works.

    With `progress_file`, the command also replaces a small JSON stage file
    that is drawn under the spinner instead of a bare elapsed time.
    """
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        process = subprocess.Popen([sys.executable, str(SCRIPT), *argv, '--text'],
                                   stdin=subprocess.DEVNULL, stdout=output,
                                   stderr=errors, start_new_session=True)
        started = time.monotonic()
        screen.timeout(100)
        while process.poll() is None:
            height, width = screen.getmaxyx()
            screen.erase()
            draw(screen, 0, 0, title, width - 1, curses.A_REVERSE | curses.A_BOLD)
            spinner = '◐◓◑◒'[int((time.monotonic() - started) * 8) % 4]
            draw(screen, 2, 0, spinner +
                 (f'  Working · {duplicates.duration(time.monotonic() - started)}'
                  if progress_file else f'  Working · {int(time.monotonic() - started)} s'),
                 width - 1)
            if progress_file is not None:
                row = _staged_progress(screen, 4, width, progress_file, spinner) + 1
                for line in notes:
                    draw(screen, row, 0, line, width - 1)
                    row += 1
            draw(screen, height - 1, 0, 'Esc cancels this operation' +
                 (' · the partial result is discarded' if progress_file else ''), width - 1,
                 curses.A_REVERSE)
            screen.refresh()
            if screen.getch() in (27, 3):
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                return False, 'Cancelled.'
        errors.seek(0)
        output.seek(0)
        detail = errors.read().decode('utf-8', 'replace').strip()
        if process.returncode:
            summary = output.read().decode('utf-8', 'replace').strip()
            return False, '\n'.join(part for part in (summary, detail) if part) or (
                f'Command failed with status {process.returncode}')
        return True, output.read().decode('utf-8', 'replace')


def _pause_error(screen, title: str, detail: str) -> None:
    screen.timeout(-1)
    height, width = screen.getmaxyx()
    screen.erase()
    draw(screen, 0, 0, title, width - 1, curses.A_REVERSE | curses.A_BOLD)
    for row, line in enumerate(detail.splitlines()[:max(1, height - 4)], 2):
        draw(screen, row, 0, line, width - 1)
    draw(screen, height - 1, 0, 'Press any key to return', width - 1, curses.A_REVERSE)
    screen.refresh()
    screen.getch()


def _choose_keep(screen, roots: list[str]) -> int | None:
    selected = 0
    screen.timeout(-1)
    while True:
        height, width = screen.getmaxyx()
        screen.erase()
        draw(screen, 0, 0, 'Choose the KEEP directory', width - 1,
             curses.A_REVERSE | curses.A_BOLD)
        draw(screen, 2, 0, 'All other locations become FROM directories.', width - 1)
        for index, root in enumerate(roots[:max(1, height - 6)]):
            draw(screen, 4 + index, 0,
                 ('❯ ' if index == selected else '  ') + chr(65 + index) + '  ' + root,
                 width - 1, curses.A_REVERSE if index == selected else 0)
        draw(screen, height - 1, 0, '↑↓ choose  Enter review merge plan  Esc compare',
             width - 1, curses.A_REVERSE)
        screen.refresh()
        key = screen.getch()
        if key in (27, 3):
            return None
        if key in (curses.KEY_UP, ord('k')):
            selected = max(0, selected - 1)
        elif key in (curses.KEY_DOWN, ord('j')):
            selected = min(len(roots) - 1, selected + 1)
        elif key in (10, 13, curses.KEY_ENTER):
            return selected


def _show_rows(screen, title: str, rows: list[str]) -> None:
    offset = 0
    left = 0
    screen.timeout(-1)
    while True:
        height, width = screen.getmaxyx()
        page = max(1, height - 4)
        offset = max(0, min(offset, max(0, len(rows) - page)))
        screen.erase()
        draw(screen, 0, 0, title, width - 1, curses.A_REVERSE | curses.A_BOLD)
        for index, line in enumerate(rows[offset:offset + page], 2):
            draw(screen, index, 0, line[left:], width - 1)
        draw(screen, height - 1, 0, '↑↓ scroll  PgUp/PgDn page  h/l sideways  Esc back',
             width - 1, curses.A_REVERSE)
        screen.refresh()
        key = screen.getch()
        if key in (27, 3, ord('q')):
            return
        if key in (curses.KEY_DOWN, ord('j')):
            offset += 1
        elif key in (curses.KEY_UP, ord('k')):
            offset -= 1
        elif key == curses.KEY_NPAGE:
            offset += page
        elif key == curses.KEY_PPAGE:
            offset -= page
        elif key in (ord('l'), curses.KEY_RIGHT):
            left += max(8, width // 3)
        elif key in (ord('h'), curses.KEY_LEFT):
            left = max(0, left - max(8, width // 3))


def _show_compare_paths(screen, report: dict) -> None:
    priority = {'content-conflict': 0, 'type-conflict': 0, 'link-conflict': 0,
                'only': 1, 'unsupported': 1, 'identical': 3,
                'identical-link': 3, 'directory': 4}
    rows = sorted(report['rows'], key=lambda item: (
        priority.get(item['status'], 2),
        -max(item['sizes'].values(), default=0), item['path']))
    selected = 0
    query = ''
    screen.timeout(-1)
    while True:
        filtered = [item for item in rows if query.casefold() in item['path'].casefold()]
        selected = max(0, min(selected, len(filtered) - 1))
        height, width = screen.getmaxyx()
        page = max(1, height - 10)
        start = min(max(0, selected - page + 1), max(0, len(filtered) - page))
        screen.erase()
        draw(screen, 0, 0, f'Relative paths · {len(filtered)} shown · filter {query!r}',
             width - 1, curses.A_REVERSE | curses.A_BOLD)
        draw(screen, 1, 0, 'STATUS             SIZE       ROOTS  RELATIVE PATH', width - 1)
        for row, item in enumerate(filtered[start:start + page], 2):
            position = start + row - 2
            members = ','.join(chr(65 + index) for index in item['locations'])
            size = max(item['sizes'].values(), default=0)
            draw(screen, row, 0,
                 f'{item["status"]:18} {size:>10,} {members:6}  '
                 f'{safe_display(item["path"])}', width - 1,
                 curses.A_REVERSE if position == selected else 0)
        if filtered:
            item = filtered[selected]
            draw(screen, height - 7, 0, 'Selected: ' + safe_display(item['path']),
                 width - 1, curses.A_BOLD)
            for row, index in enumerate(item['locations'][:3], height - 6):
                entry = report['inventories'][index][item['path']]
                digest = entry.get('sha256') or 'not hashed'
                draw(screen, row, 0,
                     f'{chr(65+index)} {entry["kind"]} {entry["size"]:,} bytes · '
                     f'SHA-256 {digest}', width - 1)
        draw(screen, height - 1, 0,
             '↑↓ choose  Enter complete paths/hashes  / filter  Esc summary',
             width - 1, curses.A_REVERSE)
        screen.refresh()
        key = screen.getch()
        if key in (27, 3, ord('q')):
            return
        if key in (curses.KEY_DOWN, ord('j')):
            selected = min(len(filtered) - 1, selected + 1)
        elif key in (curses.KEY_UP, ord('k')):
            selected = max(0, selected - 1)
        elif key == curses.KEY_NPAGE:
            selected = min(len(filtered) - 1, selected + page)
        elif key == curses.KEY_PPAGE:
            selected = max(0, selected - page)
        elif key == ord('/'):
            draw(screen, height - 2, 0, 'Filter path: ', width - 1)
            screen.refresh()
            try:
                curses.echo()
                typed = screen.getstr(height - 2, 13, max(1, width - 14))
                query = typed.decode('utf-8', 'strict')
                selected = 0
            except (curses.error, UnicodeDecodeError):
                pass
            finally:
                curses.noecho()
        elif key in (10, 13, curses.KEY_ENTER) and filtered:
            item = filtered[selected]
            details = [f'Status: {item["status"]}',
                       'Relative path: ' + safe_display(item['path'])]
            for index in item['locations']:
                entry = report['inventories'][index][item['path']]
                details += ['', f'{chr(65+index)}  {safe_display(full_path(report["roots"][index], item["path"]))}',
                            f'Type: {entry["kind"]}  Size: {entry["size"]:,} bytes',
                            'SHA-256: ' + (entry.get('sha256') or 'not hashed')]
                if entry.get('target') is not None:
                    details.append('Link target: ' + safe_display(entry['target']))
            _show_rows(screen, 'Selected path · complete evidence', details)


def _prompt_target(screen, source: int, path: str, subtree_count: int = 0) -> str | None:
    height, width = screen.getmaxyx()
    screen.erase()
    draw(screen, 0, 0, f'Keep both · FROM {source}', width - 1,
         curses.A_REVERSE | curses.A_BOLD)
    draw(screen, 2, 0, 'Original: ' + safe_display(path), width - 1)
    message = (f'Move this directory and its {subtree_count} descendants to a fresh path.'
               if subtree_count else 'Enter a fresh relative path inside KEEP.')
    draw(screen, 3, 0, message, width - 1)
    label = 'New path: '
    draw(screen, 5, 0, label, width - 1)
    draw(screen, height - 1, 0, 'Enter saves the resolution · empty returns',
         width - 1, curses.A_REVERSE)
    screen.refresh()
    try:
        curses.echo()
        curses.curs_set(1)
        raw = screen.getstr(5, len(label), max(1, width - len(label) - 1))
    except curses.error:
        return None
    finally:
        curses.noecho()
        try:
            curses.curs_set(0)
        except curses.error:
            pass
    value = raw.decode('utf-8', 'strict')
    return value or None


def _review_conflicts(screen, plan: dict, resolutions: list[dict]) -> None:
    inventories = [Inventory(plan['keep'], {
        path: Entry(path, kind) for path, kind in plan['keep_entries'].items()})]
    for index, root in enumerate(plan['from'], 1):
        inventories.append(Inventory(root, {
            item['path']: Entry(item['path'], item['kind'])
            for item in plan['actions'] if item['source'] == index}))
    selected = 0
    screen.timeout(-1)
    while True:
        conflicts = [item for item in plan['actions'] if item['status'] == 'conflict']
        if not conflicts:
            _pause_error(screen, 'Conflicts', 'No unresolved conflicts remain.')
            return
        selected = min(selected, len(conflicts) - 1)
        height, width = screen.getmaxyx()
        page = max(1, height - 6)
        start = min(max(0, selected - page + 1), max(0, len(conflicts) - page))
        screen.erase()
        draw(screen, 0, 0, f'Unresolved conflicts · {len(conflicts)}', width - 1,
             curses.A_REVERSE | curses.A_BOLD)
        for row, item in enumerate(conflicts[start:start + page], 2):
            position = start + row - 2
            draw(screen, row, 0, f'FROM {item["source"]}  '
                 f'{safe_display(item["path"])} · {item["reason"]}', width - 1,
                 curses.A_REVERSE if position == selected else 0)
        draw(screen, height - 2, 0,
             'Enter keeps both at a new path (directory moves its subtree)', width - 1)
        draw(screen, height - 1, 0, '↑↓ choose  Enter resolve  Esc plan',
             width - 1, curses.A_REVERSE)
        screen.refresh()
        key = screen.getch()
        if key in (27, 3, ord('q')):
            return
        if key in (curses.KEY_DOWN, ord('j')):
            selected = min(len(conflicts) - 1, selected + 1)
        elif key in (curses.KEY_UP, ord('k')):
            selected = max(0, selected - 1)
        elif key in (10, 13, curses.KEY_ENTER):
            item = conflicts[selected]
            if item['kind'] not in ('file', 'symlink', 'directory'):
                _pause_error(screen, 'Keep-both resolution unavailable',
                             'Special-entry conflicts need another resolution.')
                continue
            descendants = sum(other['source'] == item['source'] and
                              other['path'].startswith(item['path'] + '/')
                              for other in plan['actions'])
            target = _prompt_target(screen, item['source'], item['path'], descendants)
            if target is None:
                continue
            record = {'source': item['source'], 'path': item['path'], 'target': target}
            try:
                apply_resolutions(plan, inventories, [record])
            except FolderError as exc:
                _pause_error(screen, 'Invalid keep-both path', str(exc))
                continue
            resolutions.append(record)
def merge_screen(screen, keep: str, sources: list[str]) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        report_path = Path(temporary) / 'merge.json'
        arguments = ['merge', '--keep', keep]
        for root in sources:
            arguments += ['--from', root]
        arguments += ['--json', str(report_path)]
        okay, detail = _run_with_progress(screen, arguments,
                                          'Consolidate directories · building read-only plan')
        if not okay:
            _pause_error(screen, 'Merge plan unavailable', detail)
            return
        plan = json.loads(report_path.read_text())
        try:
            projections = _build_projections(screen, lambda: [
                merge_projection(plan, index) for index in range(1, len(plan['sources']) + 1)])
        except ValueError as error:
            _pause_error(screen, 'Merge size view unavailable', str(error))
            return
        delete = False
        accept_metadata_loss = False
        resolutions: list[dict] = []
        screen.timeout(-1)
        while True:
            height, width = screen.getmaxyx()
            screen.erase()
            draw(screen, 0, 0, 'Consolidate directories · read-only plan', width - 1,
                 curses.A_REVERSE | curses.A_BOLD)
            draw(screen, 1, 0, 'KEEP  ' + keep, width - 1)
            row = 3
            for source, projection in zip(plan['sources'][:max(0, (height - 13) // 4)],
                                          projections):
                counts = source['counts']
                draw(screen, row, 0, f'FROM {source["source"]}  {source["root"]}', width - 1)
                draw(screen, row + 1, 2,
                     f'{counts["identical"]} in KEEP · {counts["shared"]} shared FROM · '
                     f'{counts["new"]} new · {counts["resolved"]} keep-both · '
                     f'{counts["conflict"]} conflicts', width - 3)
                draw(screen, row + 2, 2,
                     _compact_parts(projection.parts),
                     width - 3)
                _status_map(screen, row + 3, 2, max(1, width - 4),
                            projection.parts, projection.bytes)
                row += 4
            draw(screen, height - 7, 0,
                 f'{plan["copy_bytes"]:,} bytes to copy · {plan["conflicts"]} conflicts',
                 width - 1, curses.A_BOLD)
            if plan['remote_keep_blocker']:
                draw(screen, height - 6, 0, 'Apply blocked: ' + plan['remote_keep_blocker'],
                     width - 1)
            else:
                draw(screen, height - 6, 0,
                     'Source removal: ' + ('ON after full verification' if delete else 'OFF'),
                     width - 1)
            draw(screen, height - 5, 0,
                 'Metadata differences: ' +
                 ('accepted for removal' if accept_metadata_loss else 'block source removal'),
                 width - 1)
            draw(screen, height - 4, 0,
                 'No existing KEEP path will be overwritten. Conflicts stay unresolved.', width - 1)
            draw(screen, height - 2, 0,
                 't size tree/map  1 actions  2 conflicts  d removal  m metadata  a apply  Esc compare',
                 width - 1, curses.A_REVERSE)
            screen.refresh()
            key = screen.getch()
            if key in (27, 3, ord('q')):
                return
            if key == ord('t'):
                _classified_view(screen, [source['root'] for source in plan['sources']],
                                 projections, 'Merge impact · gross FROM bytes', delete)
            elif key == ord('2'):
                _review_conflicts(screen, plan, resolutions)
                try:
                    projections = _build_projections(screen, lambda: [
                        merge_projection(plan, index)
                        for index in range(1, len(plan['sources']) + 1)])
                except ValueError as error:
                    _pause_error(screen, 'Merge size view unavailable', str(error))
                    return
            elif key == ord('1'):
                filtered = plan['actions']
                lines = [f'FROM {action["source"]} {action["status"]} '
                         f'{safe_display(action["path"])} → {safe_display(action["target"])} '
                         f'({action["reason"]})' for action in filtered]
                _show_rows(screen, 'Merge actions', lines or ['No rows.'])
            elif key == ord('d'):
                if any(':' in root and not root.startswith('/') for root in sources):
                    _pause_error(screen, 'Remote removal unavailable',
                                 'Conditional object-version deletion is not available.')
                else:
                    delete = not delete
                    if not delete:
                        accept_metadata_loss = False
            elif key == ord('m') and delete:
                accept_metadata_loss = not accept_metadata_loss
            elif key == ord('a'):
                if plan['remote_keep_blocker']:
                    _pause_error(screen, 'Apply unavailable', plan['remote_keep_blocker'])
                    continue
                screen.erase()
                draw(screen, 0, 0, 'Start copy and full verification?', width - 1,
                     curses.A_REVERSE | curses.A_BOLD)
                draw(screen, 2, 0, 'KEEP  ' + keep, width - 1)
                draw(screen, 3, 0, f'Copy up to {plan["copy_bytes"]:,} bytes. '
                     f'Source removal: {"ON" if delete else "OFF"}.', width - 1)
                draw(screen, height - 1, 0, 'Press y to start, any other key to return',
                     width - 1, curses.A_REVERSE)
                screen.refresh()
                if screen.getch() != ord('y'):
                    continue
                apply_args = [*arguments, '--apply']
                if resolutions:
                    resolution_path = Path(temporary) / 'resolutions.json'
                    resolution_path.write_text(json.dumps(resolutions, ensure_ascii=True))
                    apply_args += ['--resolution-file', str(resolution_path)]
                if delete:
                    apply_args.append('--delete-sources-after-verify')
                if accept_metadata_loss:
                    apply_args.append('--accept-metadata-loss')
                success, result = _run_with_progress(screen, apply_args,
                                                     'Consolidate directories · copying and verifying')
                run_id = next((line.partition(': ')[2] for line in result.splitlines()
                               if line.startswith('Run ID: ')), None)
                journal = next((line.partition(': ')[2] for line in result.splitlines()
                                if line.startswith('Journal: ')), None)
                while True:
                    height, width = screen.getmaxyx()
                    screen.timeout(-1)
                    screen.erase()
                    draw(screen, 0, 0,
                         'Consolidation result' if success else 'Consolidation partial or stopped',
                         width - 1, curses.A_REVERSE | curses.A_BOLD)
                    for row, line in enumerate(result.splitlines()[-max(1, height - 4):], 2):
                        draw(screen, row, 0, line, width - 1)
                    draw(screen, height - 1, 0,
                         'r Generate report    Esc Leave' if run_id and journal else 'Esc Leave',
                         width - 1, curses.A_REVERSE)
                    screen.refresh()
                    key = screen.getch()
                    if key in (27, 3, ord('q')):
                        break
                    if key != ord('r') or not run_id or not journal:
                        continue
                    screen.erase()
                    draw(screen, 0, 0, 'Generate consolidation report', width - 1,
                         curses.A_REVERSE | curses.A_BOLD)
                    draw(screen, 2, 0, '1 HTML · readable and printable', width - 1)
                    draw(screen, 3, 0, '2 JSON · structured data for scripts', width - 1)
                    draw(screen, height - 1, 0, '1 HTML  2 JSON  Esc Back', width - 1,
                         curses.A_REVERSE)
                    screen.refresh()
                    choice = screen.getch()
                    if choice not in (ord('1'), ord('2')):
                        continue
                    output_format = 'html' if choice == ord('1') else 'json'
                    report_ok, report_detail = _run_with_progress(
                        screen, ['report', '--journal', journal, '--run', run_id,
                                 '--format', output_format],
                        'Generate consolidation report')
                    _pause_error(screen, 'Report saved' if report_ok else 'Report unavailable',
                                 report_detail)
                return


def compare_screen(screen, roots: list[str]) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        report_path = Path(temporary) / 'compare.json'
        okay, detail = _run_with_progress(screen,
                                          ['compare', *roots, '--json', str(report_path)],
                                          'Compare directories · full SHA-256 scan')
        if not okay:
            _pause_error(screen, 'Directory comparison unavailable', detail)
            return
        report = json.loads(report_path.read_text())
        try:
            projections = _build_projections(screen, lambda: [
                compare_projection(report, index) for index in range(len(roots))])
        except ValueError as error:
            _pause_error(screen, 'Comparison size view unavailable', str(error))
            return
        screen.timeout(-1)
        while True:
            height, width = screen.getmaxyx()
            screen.erase()
            draw(screen, 0, 0, f'Directory overlap · {len(roots)} locations',
                 width - 1, curses.A_REVERSE | curses.A_BOLD)
            row = 2
            for index, (root, coverage, projection) in enumerate(
                    zip(roots, report['coverage'], projections)):
                if row + 3 >= height - 5:
                    break
                files = coverage['files']
                total = coverage['bytes']
                file_pct = 100 * coverage['covered_files'] / files if files else 100
                byte_pct = 100 * coverage['covered_bytes'] / total if total else 100
                draw(screen, row, 0, f'{chr(65 + index)}  {root}', width - 1)
                draw(screen, row + 1, 3,
                     f'{files:,} files · {total:,} bytes · verified in other selected '
                     f'roots: {file_pct:.1f}% files, {byte_pct:.1f}% bytes', width - 4)
                draw(screen, row + 2, 3,
                     _compact_parts(projection.parts),
                     width - 4)
                _status_map(screen, row + 3, 3, max(1, width - 5),
                            projection.parts, projection.bytes)
                row += 4
            conflicts = sum(item['status'] in ('content-conflict', 'type-conflict',
                                               'link-conflict') for item in report['rows'])
            draw(screen, height - 5, 0,
                 f'{len(report["rows"]):,} relative paths · {conflicts:,} same-path conflicts',
                 width - 1)
            if report['nested_roots']:
                draw(screen, height - 4, 0,
                     'Nested roots selected; merge will require nonoverlapping roots.', width - 1)
            draw(screen, height - 2, 0,
                 't size tree/map  1 paths  2 matches  3 pairwise  4 gaps  k KEEP  Esc browser',
                 width - 1, curses.A_REVERSE)
            screen.refresh()
            key = screen.getch()
            if key in (27, 3, ord('q')):
                return
            if key == ord('t'):
                _classified_view(screen, roots, projections,
                                 'Directory comparison · classified gross bytes')
            elif key == ord('k'):
                index = _choose_keep(screen, roots)
                if index is not None:
                    merge_screen(screen, roots[index],
                                 [root for i, root in enumerate(roots) if i != index])
            elif key == ord('1'):
                _show_compare_paths(screen, report)
            elif key == ord('2'):
                digests = {}
                for index, entries in enumerate(report['inventories']):
                    for relative, entry in entries.items():
                        if entry['kind'] == 'file' and entry['sha256']:
                            digests.setdefault(entry['sha256'], []).append((index, relative))
                lines = [f'{digest[:12]}  ' + '  ↔  '.join(
                    f'{chr(65+i)}:{safe_display(path)}' for i, path in group)
                    for digest, group in digests.items() if len({i for i, _ in group}) > 1 and
                    len({path for _, path in group}) > 1]
                _show_rows(screen, 'Verified content at different relative paths',
                           lines or ['No cross-path matches in this scan.'])
            elif key == ord('3'):
                lines = []
                for index, coverage in enumerate(report['coverage']):
                    for pair in coverage['pairwise']:
                        fraction = (100 * pair['bytes'] / coverage['bytes']
                                    if coverage['bytes'] else 100)
                        lines.append(f'{chr(65+index)} → {chr(65+pair["root"])}  '
                                     f'{pair["files"]:,} files · {fraction:.1f}% bytes')
                _show_rows(screen, 'Directional pairwise coverage', lines)
            elif key == ord('4'):
                lines = [f'{item["status"]:17} {safe_display(item["path"])}'
                         for item in report['rows'] if item['status'] != 'identical']
                _show_rows(screen, 'Coverage gaps and conflicts', lines or ['No gaps.'])


def _prompt_line(screen, title: str, lines: list[str], label: str) -> str | None:
    height, width = screen.getmaxyx()
    screen.erase()
    draw(screen, 0, 0, title, width - 1, curses.A_REVERSE | curses.A_BOLD)
    for row, line in enumerate(lines, 2):
        draw(screen, row, 0, line, width - 1)
    row = 3 + len(lines)
    draw(screen, row, 0, label, width - 1)
    draw(screen, height - 1, 0, 'Enter accepts · empty returns', width - 1, curses.A_REVERSE)
    screen.refresh()
    try:
        curses.echo()
        curses.curs_set(1)
        raw = screen.getstr(row, len(label), max(1, width - len(label) - 1))
    except curses.error:
        return None
    finally:
        curses.noecho()
        try:
            curses.curs_set(0)
        except curses.error:
            pass
    try:
        return raw.decode('utf-8', 'strict').strip()
    except UnicodeDecodeError:
        return None


def _choose_keeper(screen, report: dict, group: dict) -> str | None:
    members = sorted(group['members'], key=lambda item: item['path'] != group['keeper'])
    selected = 0
    screen.timeout(-1)
    while True:
        height, width = screen.getmaxyx()
        page = max(1, height - 5)
        start = min(max(0, selected - page + 1), max(0, len(members) - page))
        screen.erase()
        draw(screen, 0, 0, f'Choose the kept copy · {human_size(group["size"])} · '
             f'SHA-256 {group["sha256"][:16]}…', width - 1, curses.A_REVERSE | curses.A_BOLD)
        draw(screen, 1, 0, 'The other inodes become the reclaimable copies; nothing is changed now.',
             width - 1)
        for row, member in enumerate(members[start:start + page], 3):
            position = start + row - 3
            mark = '★' if member['path'] == group['keeper'] else '=' if member['alias'] else ' '
            draw(screen, row, 0, f'{"❯" if position == selected else " "} {mark} '
                 f'{member["mtime"]}  {duplicates.display_path(report, member)}', width - 1,
                 curses.A_REVERSE if position == selected else 0)
        draw(screen, height - 1, 0, '↑↓ choose  Enter keep this copy  Esc back', width - 1,
             curses.A_REVERSE)
        screen.refresh()
        key = screen.getch()
        if key in (27, 3, ord('q')):
            return None
        if key in (curses.KEY_UP,):
            selected = max(0, selected - 1)
        elif key in (curses.KEY_DOWN, ord('j')):
            selected = min(len(members) - 1, selected + 1)
        elif key in (10, 13, curses.KEY_ENTER):
            return members[selected]['path']


def _group_hint(group: dict) -> str | None:
    """What the group's tag means for its action, shown under its first path."""
    tag = group.get('tag')
    if tag == 'container':
        return duplicates.CONTAINER_REASON
    if group.get('action') == 'delete':
        return 'copies removed; keep a surviving group member for undo'
    if group.get('action') != 'link':
        return None
    reason = duplicates.refusal(group, 'delete')
    if reason == 'git object store':
        return 'delete would be refused: git object store'
    if tag == 'build':
        return 'read-only after linking: a plain cp onto these paths will fail; cp -f replaces'
    if tag == 'tracked':
        trees = len({member['repo'] for member in group['members'] if member.get('repo')})
        return (f'delete would be refused: tracked by git in {trees:,} '
                f'work tree{"s" * (trees != 1)}')
    return None


def _group_lines(report: dict, group: dict, width: int, visible: int = 3) -> list[str]:
    inodes = len({(item['device'], item['inode']) for item in group['members']})
    ordered = sorted(group['members'], key=lambda item: item['path'] != group['keeper'])
    action = ('never' if group.get('tag') == 'container' else group.get('action') or '  ·')
    left = (f'{action:<6}{human_size(group["reclaimable"]):>10}  {inodes:>3} × '
            f'{human_size(group["size"]):>10}  {group.get("tag", ""):<10} ')
    hint = _group_hint(group)
    room = visible - (1 if hint else 0)
    shown = room if len(ordered) <= room else max(1, room - 1)
    lines = []
    for position, member in enumerate(ordered[:shown]):
        mark = '★ ' if member['path'] == group['keeper'] else '= ' if member['alias'] else '  '
        lines.append((left if position == 0 else ' ' * len(left)) + mark + duplicates.shorten(
            duplicates.display_path(report, member), max(10, width - len(left) - 6)))
    if hint:
        lines.insert(1, ' ' * len(left) + '  ' + hint)
    if len(ordered) > shown:
        lines.append(' ' * len(left) + f'  … {len(ordered) - shown:,} more paths')
    return lines


def _marked_lines(report: dict) -> list[str]:
    """The header's marked totals by action and tag."""
    totals = duplicates.marked_totals(report)
    link = totals['link']
    tags = ' · '.join(f'{tag} {human_size(link["tags"][tag])}' + (' (L)' if tag == 'store' else '')
                      for tag in duplicates.TAGS if link['tags'].get(tag))
    lines = [f'Marked  link  {human_size(link["bytes"]):>10} {link["copies"]:>7,} copies   ' +
             (tags + '      ' if tags else '') + 'nothing changes until --apply']
    deleted = totals['delete']
    if deleted['copies']:
        tags = ' · '.join(f'{tag} {human_size(size)}' for tag, size in deleted['tags'].items())
        lines.append(f'        delete {human_size(deleted["bytes"]):>9} '
                     f'{deleted["copies"]:>7,} copies   {tags}')
    never = totals['never']
    if never['copies']:
        lines.append(f'        never {human_size(never["bytes"]):>10} {never["copies"]:>7,} copies   '
                     'container image layers')
    return lines


def _marked_brief(report: dict) -> str:
    totals = duplicates.marked_totals(report)
    return ' · '.join(f'{action}: {human_size(totals[action]["bytes"])} in '
                      f'{totals[action]["copies"]:,} copies' for action in duplicates.ACTIONS)


def _directory_marks(screen, report: dict) -> str:
    """The by-directory view; a marks every group with a copy under the selection."""
    directories = report['directories']
    selected = 0
    message = ''
    screen.timeout(-1)
    while True:
        height, width = screen.getmaxyx()
        page = max(1, height - 5)
        selected = max(0, min(selected, len(directories) - 1))
        start = min(max(0, selected - page + 1), max(0, len(directories) - page))
        screen.erase()
        draw(screen, 0, 0, 'Reclaimable by directory · every level · a cycles actions for groups with a '
             'copy under the directory', width - 1, curses.A_REVERSE | curses.A_BOLD)
        for row, item in enumerate(directories[start:start + page], 2):
            position = start + row - 2
            draw(screen, row, 0, f'{"❯" if position == selected else " "} '
                 f'{human_size(item["reclaimable"]):>10}  {item["groups"]:>7,} groups  '
                 f'{safe_display(item["path"])}' + ('/' if item['kind'] == 'directory' else ''),
                 width - 1, curses.A_REVERSE if position == selected else 0)
        if not directories:
            draw(screen, 2, 0, 'No reclaimable copies.', width - 1)
        if message:
            draw(screen, height - 2, 0, message, width - 1, curses.A_BOLD)
        draw(screen, height - 1, 0, '↑↓ select  a none → link → delete → none  '
             'PgUp/PgDn page  Esc back', width - 1, curses.A_REVERSE)
        screen.refresh()
        key = screen.getch()
        message = ''
        if key in (27, 3, ord('q')):
            return ''
        if key in (curses.KEY_DOWN, ord('j')):
            selected += 1
        elif key in (curses.KEY_UP, ord('k')):
            selected -= 1
        elif key == curses.KEY_NPAGE:
            selected += page
        elif key == curses.KEY_PPAGE:
            selected -= page
        elif key == ord('a') and directories:
            item = directories[selected]
            groups = [group for group in duplicates.groups_under(report, item['path'])
                      if group.get('tag') != 'container']
            actions = {group.get('action') for group in groups}
            action = ('delete' if actions == {'link'} else
                      None if 'delete' in actions else 'link')
            if action == 'delete' and all(duplicates.refusal(g, action) for g in groups):
                action = None
            changed, refused = duplicates.mark_under(report, item['path'], action)
            message = (f'{"Marked " + action if action else "Cleared"} {changed:,} '
                       f'group{"s" * (changed != 1)} under '
                       f'{safe_display(item["path"])}' +
                       (f' · {refused:,} groups refused' if refused else '') +
                       ' · ' + _marked_brief(report))


def _duplicate_map(screen, report: dict, y: int, x: int, width: int, height: int,
                   gradient) -> None:
    """Tile the top-level entries by reclaimable bytes; the rest share one tile."""
    tops = duplicates.top_level(report)
    shown, rest = tops[:5], tops[5:]
    tiles = [Node(duplicates.entry_label(report, item), item['path'], item['kind'] == 'directory',
                  item['reclaimable']) for item in shown]
    labels = {item['path']: f'{item["groups"]:,} groups' for item in shown}
    if rest:
        tiles.append(Node(f'{len(rest):,} other entries', '__other__', True,
                          sum(item['reclaimable'] for item in rest)))
    for index, (tile, left, top, span, rows) in enumerate(
            treemap_rectangles(tiles, x, y, width, height)):
        glyph = '█▓▒░▓▒'[index % 6]
        for line in range(top, top + rows):
            draw(screen, line, left, glyph * span, span)
        text = f' {tile.name} {human_size(tile.size)} '
        if span >= 8:
            draw(screen, top, left + 1, text, span - 2, curses.A_REVERSE)
            if rows >= 2 and span >= 14:
                draw(screen, top + 1, left + 1, f' {labels.get(tile.path, "")} ', span - 2,
                     curses.A_REVERSE)
        if gradient is not None:
            gradient.tile(left, top, span, rows, folder_color(tile.path),
                          ((0, text),) if span >= 8 else ())


def duplicates_screen(screen, roots: list[str], min_size: str = '1M',
                      prefer: list[str] | None = None) -> list[str]:
    """Run the read-only scan, then review groups; return lines to print on exit."""
    printed: list[str] = []
    with tempfile.TemporaryDirectory() as temporary:
        report_path = Path(temporary) / 'duplicates.json'
        progress_path = Path(temporary) / 'progress.json'
        arguments = ['duplicates', *roots, '--min-size', min_size,
                     '--json', str(report_path), '--progress', str(progress_path)]
        for prefix in prefer or []:
            arguments += ['--prefer', prefix]
        okay, detail = _run_with_progress(
            screen, arguments,
            f'Duplicate files · {" · ".join(roots)} · scanning', progress_path,
            ('Candidates leave the funnel as soon as one stage shows a difference; nothing is',
             'reported until its complete hash matches another file\'s. A file that changes',
             'while it is read is left out and listed under skipped.'))
        if not okay:
            _pause_error(screen, 'Duplicate scan unavailable', detail)
            return printed
        report = json.loads(report_path.read_text())
    projections = None
    selected = 0
    message = ''
    screen.timeout(-1)
    while True:
        height, width = screen.getmaxyx()
        gradient = GradientCanvas(width, height)
        groups = report['groups']
        selected = max(0, min(selected, len(groups) - 1))
        root_text = (safe_display(report['roots'][0]) if len(report['roots']) == 1 else
                     f'{len(report["roots"])} roots')
        stages = report['stages']
        screen.erase()
        used = report['filesystem_used']
        draw(screen, 0, 0, f'Duplicate files · {root_text} · verified by complete SHA-256 · '
             f'reclaimable {human_size(report["reclaimable"])}' +
             (f' of {human_size(used)} used' if used else ''),
             width - 1, curses.A_REVERSE | curses.A_BOLD)
        draw(screen, 1, 0,
             f'Walked {stages["walk"]["files"]:,} files in '
             f'{duplicates.duration(stages["walk"]["seconds"])} · '
             f'{stages["size"]["files"]:,} ≥ {human_size(report["min_size"])} · '
             f'{stages["size"]["groups"]:,} same-size → {stages["sample"]["groups"]:,} sample '
             f'matches → {stages["full"]["inodes"]:,} verified copies in {len(groups):,} groups · '
             f'{duplicates.duration(stages["seconds"])}', width - 1)
        if not groups:
            row = 3
            lines = [f'No duplicate files of {human_size(report["min_size"])} or more under '
                     f'{"this root" if len(report["roots"]) == 1 else "these roots"}.']
            if report['min_size'] > 64 * 1024:
                lines += ['Smaller files were not examined. To include them:',
                          '   ' + shlex.join(['erawan', 'directories', 'duplicates',
                                              *report['roots'], '--min-size', '64K'])]
            aliases = sum(member['alias'] for group in groups for member in group['members'])
            lines += ['', f'Hard links: {aliases:,} · Changed during scan: '
                          f'{len(report["skipped"]):,} · Skipped: {len(report["unreadable"]):,}']
            for line in lines:
                draw(screen, row, 0, line, width - 1)
                row += 1
            draw(screen, height - 1, 0, 'Esc quit', width - 1, curses.A_REVERSE)
            screen.refresh()
            if screen.getch() in (27, 3, ord('q')):
                return printed
            continue
        reviewed = report['policy']['reviewed']
        prefer_text = ', '.join(report['policy']['prefer']) or 'none'
        draw(screen, 2, 0, 'Hard-linked paths share blocks and are listed, not counted. '
             'Logical bytes; physical reclaim depends on the filesystem.', width - 1)
        marked = _marked_lines(report)
        for offset, line in enumerate(marked):
            draw(screen, 3 + offset, 0, line, width - 1, curses.A_BOLD if offset == 0 else 0)
        top = 2 + len(marked)
        draw(screen, top + 2, 0, 'Where the duplicate bytes are · tile area = reclaimable bytes under '
             'each directory · prefer ' + safe_display(prefer_text) +
             (f' · {reviewed:,} keepers chosen with k' if reviewed else ''),
             width - 1, curses.A_BOLD)
        map_height = max(2, min(6, (height - 16 - top) // 3))
        _duplicate_map(screen, report, top + 3, 1, max(1, width - 3), map_height, gradient)
        row = top + 4 + map_height
        draw(screen, row, 0, 'Largest groups · action · reclaimable · copies × size · tag · '
             f'★ keeper ({duplicates.POLICY_TEXT})', width - 1, curses.A_BOLD)
        row += 1
        pair_rows = 3 if report['pairs'] else 0
        bottom = height - 3 - pair_rows
        blocks = [_group_lines(report, group, width - 3) for group in groups]
        first = selected
        space = blocks[selected].__len__()
        while first > 0 and space + len(blocks[first - 1]) <= bottom - row - 1:
            first -= 1
            space += len(blocks[first])
        shown_last = first
        for index in range(first, len(groups)):
            if row + len(blocks[index]) > bottom - 1:
                break
            for offset, line in enumerate(blocks[index]):
                prefix = '❯ ' if index == selected and offset == 0 else '  '
                draw(screen, row, 0, prefix + line, width - 1,
                     curses.A_REVERSE if index == selected and offset == 0 else 0)
                row += 1
            shown_last = index
        more = len(groups) - (shown_last + 1)
        draw(screen, bottom - 1, 0, (f'   … {more:,} more groups · ' if more else '   ') +
             '1 members  2 by directory (a marks every group with a copy under the directory)  '
             '3 pairs', width - 1)
        if report['pairs']:
            pair = report['pairs'][0]
            draw(screen, bottom, 0, 'Biggest directory pair sharing content · handoff to the '
                 'existing reviewed consolidation; whether these trees should become one is '
                 'your call', width - 1, curses.A_BOLD)
            draw(screen, bottom + 1, 3,
                 f'{duplicates.pair_label(report, pair)}   '
                 f'{human_size(pair["same_path_bytes"])} verified identical at the same '
                 f'relative paths, {human_size(pair["other_path_bytes"])} at different paths',
                 width - 4)
            draw(screen, bottom + 2, 3, 'c prints:  ' + shlex.join(
                duplicates.consolidate_argv(pair)), width - 4)
        if message:
            draw(screen, height - 2, 0, message, width - 1, curses.A_BOLD)
        draw(screen, height - 1, 0,
             '↑↓ select  a action: none → link → delete  L link every store group  Enter members  '
             't map  k keeper  p prefer  w write  c consolidate  Esc quit',
             width - 1, curses.A_REVERSE)
        screen.refresh()
        gradient.paint()
        key = screen.getch()
        message = ''
        if key in (27, 3, ord('q')):
            return printed
        group = groups[selected]
        if key in (curses.KEY_DOWN, ord('j')):
            selected = min(len(groups) - 1, selected + 1)
        elif key == curses.KEY_UP:
            selected = max(0, selected - 1)
        elif key == curses.KEY_NPAGE:
            selected = min(len(groups) - 1, selected + 10)
        elif key == curses.KEY_PPAGE:
            selected = max(0, selected - 10)
        elif key in (10, 13, curses.KEY_ENTER, ord('1')):
            lines = [f'SHA-256 {group["sha256"]}',
                     f'{human_size(group["size"])} each · reclaimable '
                     f'{human_size(group["reclaimable"])} · keeper by '
                     f'{"your choice (k)" if group["keeper_source"] == "review" else "policy"}',
                     '']
            for member in sorted(group['members'], key=lambda item: item['path'] != group['keeper']):
                mark = '★' if member['path'] == group['keeper'] else '=' if member['alias'] else ' '
                lines += [f'{mark} {safe_display(member["path"])}',
                          f'    root {chr(65 + member["root"])} · inode {member["inode"]} · '
                          f'{member["nlink"]} links · modified {member["mtime"]}' +
                          (' · hard link of a listed path, not counted' if member['alias'] else '')]
            _show_rows(screen, 'Group members · ★ kept copy · = hard-linked alias', lines)
        elif key == ord('a'):
            action = duplicates.next_action(group)
            try:
                duplicates.set_action(group, action)
                report['version'] = duplicates.VERSION
                message = f'Action {action or "none"} · ' + _marked_brief(report)
            except FolderError as error:
                message = f'Not offered: {error}'
        elif key == ord('L'):
            changed = duplicates.mark_stores(report)
            totals = duplicates.marked_totals(report)['link']
            message = (f'Marked {changed:,} more store groups for link · store '
                       f'{human_size(totals["tags"].get("store", 0))} · content that tools '
                       'never rewrite in place')
        elif key == ord('2'):
            message = _directory_marks(screen, report)
        elif key == ord('3'):
            lines = [f'{human_size(pair["bytes"]):>10}  {pair["groups"]:>7,} groups  '
                     f'{duplicates.pair_label(report, pair)}  ·  '
                     + shlex.join(duplicates.consolidate_argv(pair))
                     for pair in report['pairs']]
            _show_rows(screen, 'Sibling directory pairs by shared verified bytes',
                       lines or ['No two sibling directories share verified content.'])
        elif key == ord('t'):
            if projections is None:
                try:
                    projections = _build_projections(screen, lambda: [
                        duplicates_projection(report, index)
                        for index in range(len(report['roots']))])
                except ValueError as error:
                    _pause_error(screen, 'Duplicate size view unavailable', str(error))
                    continue
            _classified_view(screen, report['roots'], projections,
                             'Duplicate files · reclaimable bytes')
        elif key == ord('k'):
            chosen = _choose_keeper(screen, report, group)
            if chosen is not None and chosen != group['keeper']:
                duplicates.set_keeper(report, group, chosen)
                projections = None
                selected = groups.index(group)
                message = 'Keeper changed; directory totals recomputed.'
        elif key == ord('p'):
            value = _prompt_line(screen, 'Prefer prefix', [
                'Keep the copy under this path when groups tie on root.',
                'Current: ' + safe_display(prefer_text),
                'Keepers chosen with k stay. An empty answer clears the prefix.'], 'Prefix: ')
            if value is not None:
                duplicates.apply_policy(report, [value] if value else [])
                projections = None
                selected = groups.index(group)
                message = 'Policy re-applied without rescanning.'
        elif key == ord('w'):
            value = _prompt_line(screen, 'Write reviewed JSON', [
                'A new mode-0600 file outside every root; an existing file is never replaced.'],
                'File: ')
            if not value:
                continue
            target = Path(value).expanduser()
            try:
                _outside_roots(target, report['roots'], 'Reviewed JSON')
                _save_json(target, report, exclusive=True)
            except (FolderError, OSError) as error:
                _pause_error(screen, 'Reviewed JSON not written', str(error))
                continue
            marked = duplicates.marked_totals(report)['link']['copies']
            preview = shlex.join(['erawan', 'directories', 'duplicates', '--apply',
                                  str(target.resolve()), '--dry-run'])
            printed.append(f'Reviewed JSON: {target.resolve()}')
            if marked:
                printed.append(f'Preview: {preview}')
                message = (f'✓ Wrote {safe_display(target.resolve())} (0600, {marked:,} marked '
                           f'copies).  Preview:  {preview}')
            else:
                message = (f'✓ Wrote {safe_display(target.resolve())} (0600, nothing marked: '
                           'a and L mark groups for link)')
        elif key == ord('c'):
            if not report['pairs']:
                _pause_error(screen, 'Consolidate command',
                             'No two sibling directories share verified content.')
                continue
            pair = report['pairs'][0]
            command = shlex.join(duplicates.consolidate_argv(pair))
            printed.append(command)
            _pause_error(screen, 'Consolidate command · printed again when you quit', '\n'.join([
                f'{duplicates.pair_label(report, pair)} · {human_size(pair["bytes"])} verified '
                f'in {pair["groups"]:,} groups',
                '',
                command,
                '',
                'This only prints the command. It is read-only until you add --apply,',
                'and source removal needs --delete-sources-after-verify as well.']))


def launch_duplicates(roots: list[str], min_size: str = '1M',
                      prefer: list[str] | None = None) -> None:
    printed = curses.wrapper(lambda screen: duplicates_screen(screen, roots, min_size, prefer))
    for line in printed:
        print(line)


def launch_compare(roots: list[str] | None = None) -> None:
    def run(screen):
        chosen = roots
        if chosen is None:
            chosen = browser_screen(screen, pick_compare=True)
        if chosen:
            compare_screen(screen, chosen)
    curses.wrapper(run)
