"""Interactive, source-relative exclusion review inside the backup watcher."""

import fcntl
import json
import os
from pathlib import Path
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from remaining import BACKUP, size_text, snapshot
from size_projection import bar, direct_children, group_rows
from browser import treemap_rectangles
from size_tree import Node
from size_gradient import GradientCanvas, DIRECT_FILES, folder_color
from remote_source import RemoteSource, saved_allow_managed, source_from_location


def append_exact_exclusions(state, names):
    """Append exact rules without rewriting the user's existing file."""
    status = json.loads((state / 'status.json').read_text())
    target = Path(status['exclusion_file'])
    source = source_from_location(status['source'], allow_managed=saved_allow_managed(state))
    if isinstance(source, RemoteSource):
        source.load_inventory(state)
    catalog = {os.fsdecode(item) for item in (state / 'all.nul').read_bytes().split(b'\0')
               if item}
    originals = set(catalog)
    originals.update(item[:-len('.rclonelink')] for item in catalog
                     if item.endswith('.rclonelink') and
                     (source / item[:-len('.rclonelink')]).is_symlink())
    requested = list(dict.fromkeys(names))
    if not requested or any(name not in originals for name in requested):
        raise ValueError('selection contains a path outside this job catalog')
    lock = state / 'exclusion-write.lock'
    with lock.open('a+b') as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        for _ in range(3):
            with target.open('r+b') as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                before = os.fstat(stream.fileno())
                if os.stat(target).st_ino != before.st_ino:
                    continue
                raw = stream.read()
                parsed = BACKUP.parse_exclusions(raw, source, catalog)
                rules = [(name, directory or (matcher is None and
                          (source / name).is_dir()), matcher)
                         for name, directory, matcher in parsed]
                additions = [name for name in requested
                             if not BACKUP.excluded_path(name, rules)]
                if not additions:
                    return 0
                payload = (b'' if not raw or raw.endswith(b'\n') else b'\n')
                payload += ''.join(BACKUP.exact_rule(name) + '\n' for name in additions).encode()
                if os.stat(target).st_ino != before.st_ino or os.fstat(stream.fileno()).st_size != len(raw):
                    continue
                stream.seek(0, os.SEEK_END)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
                if os.stat(target).st_ino != before.st_ino:
                    raise RuntimeError('exclusion file was replaced during the write; refresh and retry')
                final = target.read_bytes()
                if final != raw + payload:
                    raise RuntimeError('exclusion file changed during the write; inspect it before retrying')
                return len(additions)
        raise RuntimeError('exclusion file changed repeatedly; refresh and retry')


def _safe(value):
    escaped = {'\n': '\\n', '\r': '\\r', '\t': '\\t'}
    return ''.join(char if char.isprintable() else
                   escaped.get(char, f'\\u{ord(char):04x}') for char in value)


def exclusion_screen(screen, state, checked):
    """Return retained, unapplied selections when the user returns to watch."""
    import curses

    checked = set(checked)
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='exclusion-list')
    result = None
    projection = None
    future = None
    position = 0
    top = 0
    column = 0
    message = ''
    last_write = ''
    mode = 'remaining'
    view = 'files'
    folder = ''
    folder_index = 0
    last_signature = None
    signature_checked = 0.0
    loading_started = 0.0
    spinner = '⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'
    try:
        color = curses.has_colors()
    except curses.error:
        color = False

    def signature(status):
        target = Path(status['exclusion_file']) if status.get('exclusion_file') else None
        try:
            details = target.stat() if target else None
            file_version = ((details.st_ino, details.st_size, details.st_mtime_ns)
                            if details else None)
        except OSError:
            file_version = None
        source = (source_from_location(status['source'], allow_managed=saved_allow_managed(state))
                  if status.get('source') else None)
        try:
            if source and status.get('require_mount'):
                BACKUP.check_source_mount(source, Path(status.get('source_mount') or status['source']),
                                          status.get('source_mount_device'))
            available = source.is_dir() if source else None
        except (OSError, RuntimeError, ValueError):
            available = False
        return (status.get('phase'), status.get('catalog_index'),
                status.get('catalog_total'), file_version, available)

    def refresh():
        nonlocal future, message, mode, loading_started, last_signature, signature_checked
        status = json.loads((state / 'status.json').read_text())
        last_signature = signature(status)
        signature_checked = time.monotonic()
        mode = ('copied' if status.get('phase') == 'complete' or
                (status.get('catalog_index') or 0) >= (status.get('catalog_total') or 0)
                else 'remaining')
        def load():
            listing = snapshot(state, review_copied=(mode == 'copied'))
            return listing, group_rows(listing.rows)
        future = worker.submit(load)
        loading_started = time.monotonic()
        message = 'Loading the saved catalog and current exclusions…'

    try:
        refresh()
        screen.timeout(100)
        while True:
            if future is not None and future.done():
                try:
                    highlighted = (result.rows[position].path if result is not None and
                                   position < len(result.rows) else None)
                    result, projection = future.result()
                    if folder not in projection.by_path:
                        folder = ''
                        folder_index = 0
                    positions = {row.path: index for index, row in enumerate(result.rows)}
                    position = positions.get(highlighted,
                                             min(position, max(0, len(result.rows) - 1)))
                    message = (last_write or '✓ List refreshed. ') + (
                        ' Source is offline; changes apply when the job runs again.'
                        if mode == 'copied' else '')
                except (OSError, ValueError, KeyError) as error:
                    message = f'✕ Cannot load files: {error}'
                    result = None
                    projection = None
                future = None
            if (result is not None and future is None and
                    time.monotonic() - signature_checked >= 1):
                signature_checked = time.monotonic()
                try:
                    current = signature(json.loads((state / 'status.json').read_text()))
                    if current != last_signature:
                        refresh()
                except (OSError, ValueError, KeyError) as error:
                    message = f'✕ Cannot refresh catalog state: {error}'
            height, width = screen.getmaxyx()
            gradient = GradientCanvas(width, height)
            if height < 9:
                screen.erase()
                if width > 1 and height > 0:
                    try:
                        screen.addnstr(0, 0, '📋 File exclusions', width - 1,
                                       curses.A_REVERSE)
                        if height > 1:
                            screen.addnstr(1, 0, 'Enlarge the terminal to show files.',
                                           width - 1)
                        screen.addnstr(height - 1, 0, 'm/q/Esc back', width - 1)
                    except curses.error:
                        pass
                screen.refresh()
                if screen.getch() in (ord('m'), ord('q'), 27, 3):
                    return checked
                continue
            page = height - 8
            rows = result.rows if result is not None else []
            groups = direct_children(projection, folder) if projection else []
            folder_index = min(folder_index, max(0, len(groups) - 1))
            top = min(top, max(0, len(rows) - page))
            if position < top:
                top = position
            elif position >= top + page:
                top = position - page + 1
            screen.erase()

            def put(y, value, attr=0):
                if 0 <= y < height and width > 1:
                    try:
                        screen.addnstr(y, 0, value, width - 1, attr)
                    except curses.error:
                        pass

            def put_at(y, x, value, attr=0):
                if 0 <= y < height and x < width - 1:
                    try:
                        screen.addnstr(y, x, value, width - x - 1, attr)
                    except curses.error:
                        pass

            wide = width >= 120
            file_span = width // 2 if wide else width

            title = '📋 Included catalog' if mode == 'copied' else '📋 Remaining files'
            put(0, f'{title} · {view} · current catalog bytes', curses.A_REVERSE)
            if result:
                put(1, f'{len(rows):,} files · {size_text(result.total_bytes)} · '
                       f'{len(checked)} checked')
                put(2, f'Exclusion file: {result.exclusion_file}')
            else:
                put(1, 'Preparing file list…')
            if wide or view == 'files':
                put(3, '   SIZE       STAGE     EXCLUDE  PATH', curses.A_BOLD)
            for y, row in enumerate(rows[top:top + page] if wide or view == 'files' else [], 4):
                selected = row.path in checked
                prefix = (f'{"›" if top + y - 4 == position else " "} '
                          f'{size_text(row.size):>10}  {row.stage:<8}  '
                          f'[{"x" if selected else " "}]  ')
                name = _safe(row.path)
                line = prefix + name[column:]
                put_at(y, 0, line[:file_span - 1], curses.A_REVERSE if top + y - 4 == position and view == 'files' else
                    curses.A_DIM if not row.selectable else
                    (curses.color_pair(3) | curses.A_BOLD) if selected and color else
                    curses.A_BOLD if selected else 0)
            if projection and (wide or view != 'files'):
                start = file_span + 1 if wide else 0
                span = width - start - 1
                label = 'Proportional map' if view == 'map' else 'Folder size tree'
                put_at(3, start, f'{label}: /{_safe(folder)}', curses.A_BOLD)
                parent_bytes = projection.by_path[folder].bytes
                show_map = height >= 16 and (wide or view == 'map')
                map_height = min(20, max(3, height // 3)) if show_map else 0
                map_top = height - 5 - map_height if show_map else height - 4
                group_page = max(1, map_top - (5 if show_map else 4))
                group_top = max(0, folder_index - group_page + 1)
                for index, group in enumerate(groups[group_top:group_top + group_page], group_top):
                    marker = '›' if index == folder_index and view != 'files' else ' '
                    name = _safe(group.path.rsplit('/', 1)[-1]) + '/'
                    share = 100 * group.bytes / parent_bytes if parent_bytes else 0
                    if view == 'map':
                        line = (f'{marker} {bar(group.bytes, parent_bytes, max(4, span - 28))} '
                                f'{size_text(group.bytes):>9} {name}')
                    else:
                        line = (f'{marker} {name:<{max(8, span - 43)}} '
                                f'{size_text(group.bytes):>9} {share:>5.0f}% '
                                f'{bar(group.bytes, parent_bytes, min(18, max(4, span // 5)))}')
                    put_at(4 + index - group_top, start, line,
                           curses.A_REVERSE if index == folder_index and view != 'files' else 0)
                if not groups:
                    put_at(4, start, 'No child folders; t returns to file rows.')
                direct_bytes = parent_bytes - sum(item.bytes for item in groups)
                if direct_bytes > 0 and len(groups) - group_top < group_page:
                    put_at(4 + len(groups) - group_top, start,
                           f'  {size_text(direct_bytes):>9} in files directly here')
                if show_map:
                    put_at(map_top - 1, start, 'Area = share of current folder bytes',
                           curses.A_BOLD)
                    tiles = [Node(item.path.rsplit('/', 1)[-1] + '/', item.path,
                                  True, item.bytes) for item in groups]
                    if direct_bytes:
                        tiles.append(Node('(files here)', '__direct_files__',
                                          False, direct_bytes))
                    tiles.sort(key=lambda item: (-item.size, item.name))
                    for tile_index, (tile, x, y, w, h) in enumerate(
                            treemap_rectangles(tiles, start, map_top, span, map_height)):
                        glyph = '█▓▒░'[tile_index % 4]
                        selected_tile = (view != 'files' and groups and
                                         tile.path == groups[folder_index].path)
                        attr = curses.A_REVERSE if selected_tile else 0
                        for line in range(y, y + h):
                            try:
                                screen.addnstr(line, x, glyph * w, w, attr)
                            except curses.error:
                                pass
                        if w >= 14 and h >= 2:
                            try:
                                screen.addnstr(y, x + 1,
                                               f' {_safe(tile.name)} {size_text(tile.size)} ',
                                               w - 2, curses.A_REVERSE)
                            except curses.error:
                                pass
                        gradient.tile(x, y, w, h,
                                      DIRECT_FILES if tile.path == '__direct_files__'
                                      else folder_color(tile.path),
                                      ((0, f'{_safe(tile.name)} {size_text(tile.size)}'),)
                                      if w >= 14 and h >= 2 else (),
                                      selected_tile)
            display_message = (f'{spinner[int((time.monotonic() - loading_started) * 10) % len(spinner)]} '
                               f'Loading catalog and exclusions… '
                               f'{time.monotonic() - loading_started:.0f}s'
                               if future is not None else message)
            message_color = (3 if display_message.startswith('✓') else
                             1 if future is not None else 0)
            put(max(4, height - 4), _safe(display_message),
                curses.color_pair(message_color) | curses.A_BOLD
                if message_color and color else 0)
            put(max(5, height - 3), f'Row {position + 1 if rows else 0:,}/{len(rows):,}  '
                f'· {len(checked)} checked  · ↑↓ move  Space select  1 exclude now')
            put(max(6, height - 2), 't files/tree/map  f mark folder  Enter open/write  h parent  C clear  r refresh')
            put(max(7, height - 1), 'm/q/Esc dashboard · Changes to a finished job apply on rerun',
                curses.A_REVERSE)
            screen.refresh()
            gradient.paint()
            key = screen.getch()
            if key in (ord('m'), ord('q'), 27, 3):
                return checked
            if key == -1:
                continue
            if (future is not None or result is None) and key in (
                    ord('f'), ord(' '), ord('1'), 10, 13, curses.KEY_ENTER):
                message = 'Refresh the current catalog before changing file marks.'
                continue
            if key == ord('?'):
                message = 't changes focus; f reviews folder file marks; Enter writes in file view.'
            elif key == ord('t'):
                view = {'files': 'tree', 'tree': 'map', 'map': 'files'}[view]
                message = f'✓ {view} view.'
            elif key == ord('h') and view != 'files':
                folder = folder.rpartition('/')[0]
                folder_index = 0
            elif key == ord('f') and projection and groups and view != 'files':
                selected_group = groups[folder_index]
                candidates = projection.descendants(selected_group.path, rows)
                selectable = [row for row in candidates if row.selectable]
                stages = dict(selected_group.stages)
                screen.erase()
                put(0, 'Review exact file marks · ' + _safe(selected_group.path) + '/',
                    curses.A_REVERSE | curses.A_BOLD)
                put(2, f'{len(candidates):,} files · {size_text(selected_group.bytes)} '
                    f'· {len(selectable):,} selectable exact-file rules')
                put(3, 'Stages: ' + ', '.join(f'{name} {count:,}' for name, count in stages.items()))
                for line, item in enumerate(selectable[:max(0, height - 8)], 5):
                    put(line, '  ' + _safe(item.path))
                put(height - 2, 'Unselectable files stay unmarked; new arrivals will not match these rules.')
                put(height - 1, 'Press y to mark these exact files, any other key to cancel',
                    curses.A_REVERSE)
                screen.refresh()
                if screen.getch() == ord('y'):
                    checked.update(row.path for row in selectable)
                    message = f'✓ Marked {len(selectable):,} exact files; t returns to file view to write.'
            elif key == ord('r') and future is None:
                refresh()
            elif key == ord('C'):
                checked.clear()
                message = '✓ Cleared all unapplied selections.'
            elif key in (curses.KEY_UP, ord('k')):
                if view == 'files':
                    position = max(0, position - 1)
                else:
                    folder_index = max(0, folder_index - 1)
            elif key in (curses.KEY_DOWN, ord('j')):
                if view == 'files':
                    position = min(max(0, len(rows) - 1), position + 1)
                else:
                    folder_index = min(max(0, len(groups) - 1), folder_index + 1)
            elif key == curses.KEY_PPAGE:
                position = max(0, position - page)
            elif key == curses.KEY_NPAGE:
                position = min(max(0, len(rows) - 1), position + page)
            elif key == curses.KEY_HOME:
                position = 0
            elif key == curses.KEY_END:
                position = max(0, len(rows) - 1)
            elif key == curses.KEY_LEFT:
                column = max(0, column - 8)
            elif key == curses.KEY_RIGHT:
                column += 8
            elif key in (10, 13, curses.KEY_ENTER) and view != 'files' and groups:
                folder = groups[folder_index].path
                folder_index = 0
            elif key == ord(' ') and rows and view == 'files':
                row = rows[position]
                if not row.selectable:
                    message = 'This saved symlink needs its source mounted before exclusion.'
                elif row.path in checked:
                    checked.remove(row.path)
                else:
                    checked.add(row.path)
            elif key in (ord('1'), 10, 13, curses.KEY_ENTER) and view == 'files':
                names = ([rows[position].path] if key == ord('1') and rows else
                         sorted(checked) if key != ord('1') else [])
                if not names:
                    message = 'No files selected.'
                    continue
                if any(not row.selectable for row in rows if row.path in names):
                    message = 'Mount the source before excluding saved symlinks.'
                    continue
                try:
                    added = append_exact_exclusions(state, names)
                    checked.difference_update(names)
                    last_write = (f'✓ Added {added} exact rules to the exclusion file. '
                                  'The runner will reconcile on its next pass.')
                    message = last_write
                    if future is None:
                        refresh()
                except (OSError, ValueError, RuntimeError) as error:
                    message = f'✕ Exclusion write failed: {error}'
    finally:
        screen.timeout(1000)
        worker.shutdown(wait=False, cancel_futures=True)
