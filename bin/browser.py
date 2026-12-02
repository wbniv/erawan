#!/usr/bin/env python3
"""Browse local directories and rclone prefixes without changing backup data."""

import argparse
import curses
from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import threading
import textwrap
import time
import unicodedata

import backup
from size_tree import DockerScan, LocalScan, Node, RemoteScan, Snapshot
from size_gradient import GradientCanvas, DIRECT_FILES, folder_color
from docker_endpoint import host_path as docker_host_path, is_docker
import adb_endpoint
from adb_endpoint import is_adb
from locations import (backend_type, is_remote, join as location_join,
                       normalize as normalize_location, parent as location_parent,
                       remote_metadata)
from remote_source import GoogleDriveSource
from size_scan_policy import automatic as automatic_remote_size_scan


PREVIEW_BYTES = 64 * 1024


def safe_display(value):
    """Escape control/surrogate characters for curses, keeping path data intact."""
    result = []
    for char in str(value):
        if char == '\n':
            result.append('\\n')
        elif char == '\r':
            result.append('\\r')
        elif char == '\t':
            result.append('\\t')
        elif not char.isprintable():
            result.append(f'\\u{ord(char):04x}')
        else:
            result.append(char)
    return ''.join(result)


def fit_cells(value, width):
    """Fit a filename into terminal cells without changing the stored name."""
    rendered = safe_display(value)
    result = []
    used = 0
    for char in rendered:
        char_width = (0 if unicodedata.combining(char) else
                      2 if unicodedata.east_asian_width(char) in ('W', 'F') else 1)
        if used + char_width > width:
            break
        result.append(char)
        used += char_width
    return ''.join(result) + ' ' * (width - used)


def auto_size_scan(pane):
    """Auto-scan local paths and explicitly named unmetered rclone remotes."""
    if is_adb(pane.current):
        return False  # a phone folder is listed one level at a time, never size-scanned
    if not is_remote(pane.current):
        return True
    return automatic_remote_size_scan(pane.current.split(':', 1)[0])


def location_label(location):
    if is_docker(location):
        return 'DOCKER'
    if is_adb(location):
        return 'PHONE'
    if not is_remote(location):
        return 'LOCAL'
    remote = location.split(':', 1)[0]
    settings = remote_metadata(remote)
    if settings.get('type', '').lower() == 's3':
        provider = settings.get('provider', '').lower()
        if provider == 'cloudflare':
            return 'R2'
        if provider == 'aws':
            return 'S3'
    return settings.get('type', 'REMOTE').upper()


def human_size(size):
    if size is None or size < 0:
        return '—'
    amount = float(size)
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if amount < 1024 or unit == 'TiB':
            return f'{amount:,.0f} {unit}' if unit == 'B' else f'{amount:,.1f} {unit}'
        amount /= 1024


def local_date(timestamp):
    try:
        return datetime.fromtimestamp(timestamp).strftime('%Y-%m-%d %H:%M')
    except (OverflowError, OSError, ValueError):
        return '—'


def remote_date(value):
    if not value:
        return '—'
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone().strftime('%Y-%m-%d %H:%M')
    except ValueError:
        return '—'


@dataclass
class Entry:
    name: str
    is_dir: bool
    size: int | None
    modified: str
    kind: str


def list_local(location):
    entries = []
    with os.scandir(location) as directory:
        for item in directory:
            info = item.stat(follow_symlinks=False)
            is_dir = stat.S_ISDIR(info.st_mode)
            kind = ('directory' if is_dir else 'symlink' if stat.S_ISLNK(info.st_mode)
                    else 'file' if stat.S_ISREG(info.st_mode) else 'special')
            entries.append(Entry(item.name, is_dir, None if is_dir else info.st_size,
                                 local_date(info.st_mtime), kind))
    return entries


def drive_scan_options(location):
    """RemoteScan keywords for a Google Drive location; none for any other remote."""
    return {'drive': True} if backend_type(location) == 'drive' else {}


def size_label(entry):
    """A Google document has no size in Drive; say so instead of a dash."""
    return 'no size' if entry.kind == 'document' else human_size(entry.size)


def list_phone(location):
    """One folder on an Android phone over USB, read with find on the phone."""
    serial = adb_endpoint.resolve(location)
    _, path = adb_endpoint.split(location)
    return [Entry(item['name'], item['directory'], item['size'],
                  local_date(item['modified']), item['kind'])
            for item in adb_endpoint.list_dir(serial, path)]


def list_remote(location, run):
    result = run(['rclone', 'lsjson', '--no-mimetype', location])
    if result.returncode:
        raise RuntimeError(remote_error(result.stderr))
    try:
        objects = json.loads(result.stdout)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError('Could not parse the remote listing') from exc
    if not isinstance(objects, list):
        raise RuntimeError('The remote listing had an unexpected format')
    entries = []
    backend = backend_type(location)
    drive = backend == 'drive'
    object_store = backend == 's3'
    for item in objects:
        name = item.get('Name')
        if not isinstance(name, str):
            continue
        directory = bool(item.get('IsDir'))
        size = item.get('Size')
        document = (drive and not directory and isinstance(size, int) and
                    GoogleDriveSource.is_document(size))
        entries.append(Entry(name, directory,
                             None if directory or document or not isinstance(size, int) else size,
                             remote_date(item.get('ModTime')),
                             'document' if document else
                             'bucket' if item.get('IsBucket') else
                             'prefix' if directory and object_store else
                             'object' if object_store else
                             'directory' if directory else 'file'))
    return entries


def remote_error(stderr):
    message = stderr.decode('utf-8', 'replace').lower()
    if 'accessdenied' in message or 'access denied' in message or 'permission denied' in message:
        return 'Access denied listing this prefix; check the remote credentials and bucket permissions'
    if 'nosuchbucket' in message or 'bucket not found' in message:
        return 'Bucket not found; check the remote and bucket name'
    if 'config section' in message or 'not found in config' in message:
        return 'Configured rclone remote not found'
    return 'Could not list this location; press r to retry or go to its parent'


class AsyncOperation:
    """Run one listing or bounded preview while curses remains responsive."""

    def __init__(self, mode, location):
        self.mode = mode
        self.location = location
        self.result = None
        self.error = None
        self.done = threading.Event()
        self.cancelled = threading.Event()
        self.process = None
        self._lock = threading.Lock()
        threading.Thread(target=self._work, daemon=True).start()

    def _run(self, argv):
        with self._lock:
            if self.cancelled.is_set():
                raise RuntimeError('Cancelled')
            self.process = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                            start_new_session=True)
        stdout, stderr = self.process.communicate()
        return subprocess.CompletedProcess(argv, self.process.returncode, stdout, stderr)

    def _work(self):
        try:
            if is_adb(self.location):
                if self.mode != 'list':
                    raise ValueError('Text preview is unavailable for files on a phone')
                self.result = list_phone(self.location)
                return
            actual = docker_host_path(self.location) if is_docker(self.location) else self.location
            if self.mode == 'list':
                self.result = (list_remote(actual, self._run) if is_remote(self.location)
                               else list_local(actual))
            else:
                if is_remote(self.location):
                    response = self._run(['rclone', 'cat', '--head', str(PREVIEW_BYTES),
                                          self.location])
                    if response.returncode:
                        raise RuntimeError(remote_error(response.stderr))
                    data = response.stdout[:PREVIEW_BYTES]
                else:
                    with open(actual, 'rb') as stream:
                        data = stream.read(PREVIEW_BYTES)
                if b'\0' in data:
                    raise ValueError('Binary file; text preview is unavailable')
                try:
                    self.result = data.decode('utf-8')
                except UnicodeDecodeError as exc:
                    raise ValueError('File is not UTF-8 text; preview is unavailable') from exc
        except (OSError, RuntimeError, ValueError) as exc:
            self.error = str(exc)
        finally:
            self.done.set()

    def cancel(self):
        self.cancelled.set()
        with self._lock:
            process = self.process
        if process is not None and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            def finish_cancel():
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            threading.Thread(target=finish_cancel, daemon=True).start()


def sort_entries(entries, sort_key='name', query=''):
    if query:
        entries = [item for item in entries if query.casefold() in item.name.casefold()]
    key = {'name': lambda item: item.name.casefold(),
           'size': lambda item: (-(item.size or 0), item.name.casefold()),
           'modified': lambda item: (item.modified == '—', item.modified, item.name.casefold())}[sort_key]
    ordered = sorted(entries, key=key, reverse=sort_key == 'modified')
    return sorted(ordered, key=lambda item: not item.is_dir)


def copy_path(location):
    encoded = location.encode('utf-8', 'surrogateescape')
    commands = ([['wl-copy']] if os.environ.get('WAYLAND_DISPLAY') else []) + [
        ['xclip', '-selection', 'clipboard'], ['xsel', '--clipboard', '--input']]
    for command in commands:
        if shutil.which(command[0]):
            try:
                result = subprocess.run(command, input=encoded, capture_output=True,
                                        timeout=2, check=False)
                if result.returncode == 0:
                    return True
            except (OSError, subprocess.TimeoutExpired):
                pass
    return False


@dataclass
class Pane:
    root: str
    current: str
    role: str = ''
    label: str = ''
    entries: list[Entry] = field(default_factory=list)
    selected: int = 0
    scroll: int = 0
    query: str = ''
    sort_key: str = 'name'
    error: str = ''
    loaded: bool = False


def job_panes(state, endpoint='source'):
    binding_path = state / 'job.json'
    if not binding_path.is_file():
        raise ValueError(f'No backup job binding at {binding_path}')
    binding = json.loads(binding_path.read_text())
    if not binding.get('source') or not binding.get('destination'):
        raise ValueError('The job binding lacks a source or destination')
    panes = [Pane(normalize_location(binding['source']), normalize_location(binding['source']), 'SOURCE'),
             Pane(normalize_location(binding['destination']),
                  normalize_location(binding['destination']), 'DEST')]
    return panes, 1 if endpoint == 'dest' else 0


def named_jobs():
    root = backup.named_state_root()
    if not root.is_dir():
        return []
    return sorted(path for path in root.iterdir() if path.is_dir() and
                  (path / 'job.json').is_file())


def configured_remotes():
    try:
        result = subprocess.run(['rclone', 'listremotes'], capture_output=True,
                                timeout=10, check=False)
        if result.returncode:
            return []
        return [line for line in result.stdout.decode('utf-8', 'replace').splitlines()
                if line.endswith(':')]
    except (OSError, subprocess.TimeoutExpired):
        return []


def ready_phones():
    """Phones ready on USB through the user's own adb server; none when adb is absent."""
    try:
        return [phone for phone in adb_endpoint.phones(details=False)
                if phone['state'] == 'ready' and phone['transport'] == 'usb']
    except (RuntimeError, ValueError):
        return []


def running_containers():
    try:
        result = subprocess.run(['docker', 'ps', '--format', '{{.Names}}'],
                                capture_output=True, timeout=5, check=False)
        return result.stdout.decode('utf-8', 'replace').splitlines() if result.returncode == 0 else []
    except (OSError, subprocess.TimeoutExpired):
        return []


def choose_start(screen):
    """Choose a known job, configured remote, or local starting directory."""
    options = [('📂 Current directory', 'location', str(Path.cwd())),
               ('⌂ Home directory', 'location', str(Path.home()))]
    options.extend((f'☁ Remote {name}', 'location', name)
                   for name in configured_remotes())
    options.extend((f'🐳 Container {name}', 'location', f'docker://{name}/')
                   for name in running_containers())
    options.extend((f"📱 Phone {phone.get('model') or ''} {phone['serial']}".replace('  ', ' '),
                    'location', f"adb://{phone['serial']}{adb_endpoint.PRIMARY}")
                   for phone in ready_phones())
    options.extend((f'↔ Job {path.name}', 'job', path) for path in named_jobs())
    selected = scroll = 0
    screen.timeout(-1)
    while True:
        height, width = screen.getmaxyx()
        page = max(1, height - 5)
        scroll = min(scroll, max(0, len(options) - page))
        if selected < scroll:
            scroll = selected
        elif selected >= scroll + page:
            scroll = selected - page + 1
        screen.erase()
        draw(screen, 0, 0, '📂 Choose a location', width - 1, curses.A_REVERSE | curses.A_BOLD)
        draw(screen, 2, 0, 'Local paths, configured remotes, and known backup jobs', width - 1)
        for row, (label, _kind, _value) in enumerate(options[scroll:scroll + page], 3):
            index = scroll + row - 3
            draw(screen, row, 0, ('❯ ' if index == selected else '  ') + label,
                 width - 1, curses.A_REVERSE if index == selected else 0)
        draw(screen, height - 1, 0, '↑↓ move  Enter open  q cancel', width - 1,
             curses.A_REVERSE)
        screen.refresh()
        key = screen.getch()
        if key in (ord('q'), ord('Q'), 27, 3):
            return None
        if key in (curses.KEY_DOWN, ord('j')):
            selected = min(len(options) - 1, selected + 1)
        elif key in (curses.KEY_UP, ord('k')):
            selected = max(0, selected - 1)
        elif key == curses.KEY_PPAGE:
            selected = max(0, selected - page)
        elif key == curses.KEY_NPAGE:
            selected = min(len(options) - 1, selected + page)
        elif key in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT):
            _, kind, value = options[selected]
            return kind, value


def draw(screen, row, column, value, limit, attribute=0):
    height, width = screen.getmaxyx()
    if not (0 <= row < height and 0 <= column < width and limit > 0):
        return
    try:
        screen.addnstr(row, column, safe_display(value), min(limit, width - column - 1),
                       attribute)
    except curses.error:
        pass


def read_filter(screen, current):
    height, width = screen.getmaxyx()
    screen.timeout(-1)
    try:
        curses.curs_set(1)
    except curses.error:
        pass
    try:
        screen.move(height - 1, 0)
        screen.clrtoeol()
        draw(screen, height - 1, 0, '/ filter: ', width - 1)
        curses.echo()
        raw = screen.getstr(height - 1, min(10, width - 1), max(1, width - 12))
        try:
            return raw.decode('utf-8', 'surrogateescape')
        except UnicodeError:
            return current
    finally:
        curses.noecho()
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        screen.timeout(100)


def entry_icon(entry):
    return ('📁' if entry.is_dir else '↗' if entry.kind == 'symlink' else
            '▣' if entry.name.lower().endswith(('.jpg', '.jpeg', '.png', '.gif', '.webp')) else '▤')


def loading_frame(elapsed, width):
    """An activity marquee, deliberately without a percentage."""
    width = max(1, width)
    band = min(7, max(1, width // 5))
    offset = int(elapsed * 8) % (width - band + 1)
    return ('◐◓◑◒'[int(elapsed * 8) % 4],
            '░' * offset + '█' * band + '░' * (width - offset - band))


def draw_loading(screen, pane, elapsed, colors):
    """Show a prominent, centered activity card while a folder opens."""
    height, width = screen.getmaxyx()
    remote = is_remote(pane.current)
    title = f'☁  OPENING {pane.label or "REMOTE"} DIRECTORY' if remote else '📂  OPENING FOLDER'
    spinner, marquee = loading_frame(elapsed, min(40, max(1, width - 10)))
    detail = 'Listing remote entries' if remote else 'Reading directory entries'
    timer = f'{int(elapsed // 60):02d}:{int(elapsed % 60):02d} elapsed  ·  Esc cancels'
    if width < 44 or height < 20:
        lines = [title, pane.current, spinner + '  ' + detail, marquee, timer]
        if height < 13:
            lines = [title, spinner + '  ' + detail, timer]
        for row, value in enumerate(lines[:max(0, height - 8)], 4):
            draw(screen, row, 1, value, width - 2, curses.A_BOLD if row == 4 else 0)
        return

    box_width = min(82, width - 4)
    left = (width - box_width) // 2
    top = max(5, (height - 10) // 2)
    inner = box_width - 6
    border_attr = curses.color_pair(11) | curses.A_BOLD if colors else curses.A_BOLD
    title_attr = curses.color_pair(13) | curses.A_BOLD if colors else curses.A_BOLD
    activity_attr = curses.color_pair(12) | curses.A_BOLD if colors else curses.A_BOLD
    draw(screen, top, left, '╭' + '─' * (box_width - 2) + '╮', box_width, border_attr)
    for row in range(top + 1, top + 9):
        draw(screen, row, left, '│', 1, border_attr)
        draw(screen, row, left + box_width - 1, '│', 1, border_attr)
    draw(screen, top + 9, left, '╰' + '─' * (box_width - 2) + '╯',
         box_width, border_attr)
    draw(screen, top + 2, left + 3, title, inner, title_attr)
    draw(screen, top + 3, left + 3, fit_cells(pane.current, inner), inner)
    draw(screen, top + 5, left + 3, spinner + '  ' + detail, inner, activity_attr)
    draw(screen, top + 6, left + 3, marquee, inner, activity_attr)
    draw(screen, top + 7, left + 3, timer, inner)


def size_rows(snapshot):
    """Preorder navigation shared by the size tree and treemap."""
    if snapshot.rows is not None:
        return snapshot.rows
    rows = []
    pending = [(snapshot.root, 0)]
    while pending:
        node, depth = pending.pop()
        rows.append((node, depth))
        if node.is_dir:
            ordered = sorted(node.children,
                             key=lambda item: (-item.size, item.name.casefold()))
            pending.extend((child, depth + 1) for child in reversed(ordered))
    snapshot.rows = rows
    snapshot.row_index = {node.path: index for index, (node, _) in enumerate(rows)}
    return rows


def local_subtree_snapshot(snapshots, location):
    """Reuse a completed local ancestor inventory during navigation."""
    for root_path, snapshot in sorted(snapshots.items(),
                                      key=lambda item: len(item[0]), reverse=True):
        if is_remote(root_path) or not location.startswith(root_path.rstrip('/') + '/'):
            continue
        size_rows(snapshot)
        index = snapshot.row_index.get(location)
        if index is None:
            continue
        node = snapshot.rows[index][0]
        if not node.is_dir or node.skipped:
            continue
        descendants = []
        stack = [node]
        while stack:
            current = stack.pop()
            descendants.append(current)
            stack.extend(current.children)
        return Snapshot(node,
                        sum(not item.is_dir for item in descendants),
                        sum(item.is_dir for item in descendants), snapshot.scanned_at,
                        0, sum(item.skipped or item.note in
                               ('scan limit reached', 'nesting limit reached')
                               for item in descendants),
                        [item.path for item in descendants if item.skipped or
                         item.note in ('scan limit reached', 'nesting limit reached')][:20])
    return None


def treemap_rectangles(children, x, y, width, height):
    """Stable binary partition of terminal cells by logical bytes."""
    if not children or width <= 0 or height <= 0:
        return []
    if width * height == 1 and len(children) > 1:
        other = Node(f'Other ({len(children)})', '__other__', False,
                     sum(child.size for child in children), children)
        return [(other, x, y, width, height)]
    if len(children) == 1:
        return [(children[0], x, y, width, height)]
    total = sum(max(0, child.size) for child in children)
    if total == 0:
        weights = [1] * len(children)
        total = len(children)
    else:
        weights = [max(0, child.size) for child in children]
    halfway = total / 2
    split = 1
    subtotal = weights[0]
    while split < len(children) - 1 and subtotal + weights[split] <= halfway:
        subtotal += weights[split]
        split += 1
    ratio = subtotal / total
    if width >= height and width > 1:
        left = max(1, min(width - 1, round(width * ratio)))
        return (treemap_rectangles(children[:split], x, y, left, height) +
                treemap_rectangles(children[split:], x + left, y, width - left, height))
    if height > 1:
        top = max(1, min(height - 1, round(height * ratio)))
        return (treemap_rectangles(children[:split], x, y, width, top) +
                treemap_rectangles(children[split:], x, y + top, width, height - top))
    other = Node(f'Other ({len(children)})', '__other__', False,
                 sum(child.size for child in children), children)
    return [(other, x, y, width, height)]


def draw_size_view(screen, snapshot, selected, focus_area, colors, top, bottom, width,
                   gradient=None):
    """Render the completed size snapshot beside the normal file listing."""
    height = max(1, bottom - top)
    tree_left = 44 if width >= 80 else 0
    tree_width = min(55, max(37, width // 3)) if width >= 112 else width - tree_left - 2
    map_left = tree_left + tree_width + 1
    rows = size_rows(snapshot)
    selected = max(0, min(selected, len(rows) - 1))
    node = rows[selected][0]
    draw(screen, top - 1, tree_left,
         ('▣ SIZE TREE  ·  ' if focus_area == 'tree' else 'SIZE TREE  ·  ') +
         ('≥' if snapshot.skipped_count else '') +
         human_size(snapshot.root.size) + ' · bars parent',
         max(1, tree_width - 1), curses.A_BOLD | curses.A_UNDERLINE)
    scroll = max(0, min(selected - height // 2, len(rows) - height))
    ancestors = []
    parent_shares = []
    branch_colors = []
    for item, depth in rows:
        ancestors = ancestors[:depth]
        parent = ancestors[-1] if ancestors else snapshot.root
        parent_shares.append(item.size / parent.size if parent.size else 0)
        branch = item if depth <= 1 else ancestors[1]
        branch_colors.append(DIRECT_FILES if depth == 1 and not branch.is_dir
                             else folder_color(branch.path))
        ancestors.append(item)
    for row, (item, depth) in enumerate(rows[scroll:scroll + height], top):
        share = (item.size * 100 / snapshot.root.size) if snapshot.root.size else 0
        parent_share = parent_shares[scroll + row - top]
        label = ('  ' * min(depth, 6) + ('▸ ' if item.is_dir else '· ') + item.name)
        value = ('—' if item.skipped else 'no size' if item.note == 'no size' else
                 ('≥' if item.incomplete else '') + human_size(item.size))
        percent = '—' if value in ('—', 'no size') else f'{share:4.0f}%'
        show_bar = width < 80 or tree_width >= 48
        if show_bar:
            filled = min(8, round(parent_share * 8))
            bar_text = '█' * filled + '░' * (8 - filled)
            label_width = max(1, tree_width - 28)
            line = (f'{fit_cells(label, label_width)} {value:>9} '
                    f'{bar_text} {percent:>5}')
            if gradient is not None:
                gradient.bar(tree_left + label_width + 11, row, 8, filled,
                             branch_colors[scroll + row - top],
                             selected=rows[scroll + row - top][0] is node)
        else:
            line = f'{fit_cells(label, max(1, tree_width - 18))} {value:>9} {percent:>5}'
        draw(screen, row, tree_left, line, tree_width - 1,
             curses.A_REVERSE | curses.A_BOLD if rows[scroll + row - top][0] is node else
             curses.color_pair(14) if colors and value == '—' else 0)
    if width >= 112:
        map_width = width - map_left - 2
        draw(screen, top - 1, map_left,
             ('▣ ' if focus_area == 'map' else '') +
             ('TREEMAP  ·  reachable bytes' if snapshot.skipped_count else
              'TREEMAP  ·  logical bytes'), map_width,
             curses.A_BOLD | curses.A_UNDERLINE)
        children = sorted(snapshot.root.children,
                          key=lambda item: (-item.size, item.name.casefold()))
        if not children:
            draw(screen, top + 1, map_left, 'Empty directory · 0 B', map_width)
        def tile(item, x, y, w, h, depth, index, branch_color=None):
            active = (item.path == node.path or
                      node.path.startswith(item.path.rstrip('/') + '/'))
            attr = (curses.color_pair(13 if active else 11 if (index + depth) % 2 else 12)
                    if colors else curses.A_BOLD if active else 0)
            for line_y in range(y, y + h):
                draw(screen, line_y, x, ('▓' if active else '▒') * w, w, attr)
            if w >= 5:
                draw(screen, y, x, item.name, w, attr | curses.A_BOLD | curses.A_REVERSE)
            if h >= 2 and w >= 8:
                draw(screen, y + 1, x, human_size(item.size), w, attr | curses.A_REVERSE)
            palette = branch_color or (folder_color(item.path) if item.is_dir else DIRECT_FILES)
            if gradient is not None:
                labels = []
                if w >= 5:
                    labels.append((0, safe_display(item.name)))
                if h >= 2 and w >= 8:
                    labels.append((1, human_size(item.size)))
                gradient.tile(x, y, w, h, palette, labels, active, depth)
            if item.is_dir and item.children and h >= 5 and w >= 12 and depth < 2:
                nested = sorted(item.children,
                                key=lambda child: (-child.size, child.name.casefold()))
                for child_index, rectangle in enumerate(
                        treemap_rectangles(nested, x, y + 2, w, h - 2)):
                    child, child_x, child_y, child_w, child_h = rectangle
                    tile(child, child_x, child_y, child_w, child_h,
                         depth + 1, child_index, palette)

        for index, rectangle in enumerate(
                treemap_rectangles(children, map_left, top, map_width, height)):
            child, x, y, w, h = rectangle
            tile(child, x, y, w, h, 0, index)
    return node, rows


def browser_screen(screen, *, location=None, state=None, endpoint='source',
                   embedded=False, pick_directory=False, pick_compare=False):
    """Run the common browser inside an existing or standalone curses screen."""
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    screen.keypad(True)
    colors = False
    try:
        curses.start_color()
        curses.use_default_colors()
        # Separate pairs leave the watcher's route colors intact on return.
        for number, foreground in ((11, curses.COLOR_CYAN), (12, curses.COLOR_GREEN),
                                    (13, curses.COLOR_YELLOW), (14, curses.COLOR_RED)):
            curses.init_pair(number, foreground, -1)
        colors = True
    except curses.error:
        pass

    def start_from(choice):
        kind, value = choice
        if kind == 'job':
            result, tab = job_panes(Path(value), endpoint)
        else:
            normalized = normalize_location(value)
            result, tab = [Pane(normalized, normalized)], 0
        for item in result:
            item.label = location_label(item.root)
        return result, tab

    if state is not None:
        panes, current_tab = start_from(('job', state))
    elif location is not None:
        panes, current_tab = start_from(('location', location))
    else:
        choice = choose_start(screen)
        if choice is None:
            return None
        panes, current_tab = start_from(choice)

    task = None
    task_pane = None
    mode = 'list'
    detail_entry = None
    preview_lines = []
    preview_scroll = 0
    message = ''
    pane_cache = {}
    loading_view = False
    task_started = 0.0
    comparison_roots = []
    comparison_selected = 0
    size_scan = None
    size_snapshots = {}
    size_errors = {}
    size_selected = 0
    size_focus = 'list'

    def begin_listing(pane, *, refresh=False):
        nonlocal task, task_pane, mode, message, loading_view, task_started
        nonlocal size_scan, size_selected, size_focus
        if task is not None:
            task.cancel()
        if size_scan is not None:
            size_scan.cancel()
            size_scan = None
        size_selected = 0
        size_focus = 'list'
        if refresh:
            size_snapshots.pop(pane.current, None)
        size_errors.pop(pane.current, None)
        if (not refresh and not is_remote(pane.current) and not is_adb(pane.current) and
                pane.current not in size_snapshots):
            reused = local_subtree_snapshot(size_snapshots, pane.current)
            if reused is not None:
                size_snapshots[pane.current] = reused
        for item in pane.entries:
            if item.is_dir:
                item.size = None
        if auto_size_scan(pane) and pane.current not in size_snapshots:
            size_scan = (DockerScan(pane.current) if is_docker(pane.current) else
                         RemoteScan(pane.current, **drive_scan_options(pane.current))
                         if is_remote(pane.current) else LocalScan(pane.current))
        if not refresh:
            # Keep a successful view visible while a refresh is in flight.
            pane.entries = pane_cache.get(pane.current, [])
            pane.loaded = pane.current in pane_cache
            pane.error = ''
            pane.selected = pane.scroll = 0
            pane.query = ''
        task = AsyncOperation('list', pane.current)
        task_pane = pane
        task_started = time.monotonic()
        loading_view = not refresh
        mode = 'list'
        message = '⟳ Loading this directory or prefix… Esc cancels the request.'

    begin_listing(panes[current_tab])
    screen.timeout(100)
    try:
        while True:
            pane = panes[current_tab]
            if size_scan is not None and size_scan.done.is_set():
                completed_scan = size_scan
                size_scan = None
                if not completed_scan.cancelled.is_set():
                    if completed_scan.error:
                        size_errors[completed_scan.location] = completed_scan.error
                        message = '✗ Size scan: ' + completed_scan.error
                    else:
                        size_snapshots[completed_scan.location] = completed_scan.result
                        if completed_scan.location == pane.current:
                            sizes = {child.name: child.size if not child.incomplete else None for child in
                                     completed_scan.result.root.children if child.is_dir}
                            for item in pane.entries:
                                if item.is_dir:
                                    item.size = sizes.get(item.name)
                        message = ('✓ Size scan complete: ' +
                                   human_size(completed_scan.result.root.size) +
                                   (f' · {completed_scan.result.skipped_count} skipped · partial'
                                    if completed_scan.result.skipped_count else '') +
                                   (f' · {completed_scan.result.unsized_count:,} Google documents '
                                    'have no size and count as 0 B'
                                    if completed_scan.result.unsized_count else '') +
                                   ' · t focuses size tree')
            if task is not None and task.done.is_set():
                completed = task
                task = None
                loading_view = False
                if not completed.cancelled.is_set():
                    if completed.mode == 'list':
                        if completed.error:
                            task_pane.error = completed.error
                            message = '✗ ' + completed.error
                        else:
                            task_pane.entries = completed.result
                            task_pane.loaded = True
                            task_pane.error = ''
                            snapshot = size_snapshots.get(task_pane.current)
                            if snapshot is not None:
                                sizes = {child.name: child.size if not child.incomplete else None for child in
                                         snapshot.root.children if child.is_dir}
                                for item in completed.result:
                                    if item.is_dir:
                                        item.size = sizes.get(item.name)
                            pane_cache[task_pane.current] = completed.result
                            message = f'✓ Listed {len(completed.result):,} entries.'
                    elif completed.error:
                        mode = 'detail'
                        message = '✗ ' + completed.error
                    else:
                        preview_lines = [safe_display(line) for line in
                                         completed.result.splitlines()]
                        preview_scroll = 0
                        mode = 'preview'
                        message = f'Preview: first {PREVIEW_BYTES // 1024} KiB at most.'

            visible = sort_entries(pane.entries, pane.sort_key, pane.query)
            pane.selected = min(pane.selected, max(0, len(visible) - 1))
            height, width = screen.getmaxyx()
            gradient = GradientCanvas(width, height)
            size_snapshot = size_snapshots.get(pane.current)
            show_size = size_snapshot is not None and height >= 10
            list_width = 43 if show_size and width >= 80 else width - 1
            comparison_row = bool(comparison_roots or pick_compare)
            row_offset = 1 if comparison_row else 0
            page_size = max(1, height - 9 - row_offset)
            if pane.selected < pane.scroll:
                pane.scroll = pane.selected
            elif pane.selected >= pane.scroll + page_size:
                pane.scroll = pane.selected - page_size + 1
            pane.scroll = min(pane.scroll, max(0, len(visible) - page_size))
            focus = visible[pane.selected] if visible else None
            title = ('📂 Browse · ' + pane.label +
                     (f' · {pane.role}' if pane.role else ''))
            role_color = 11 if pane.role == 'SOURCE' or not is_remote(pane.current) else 12
            screen.erase()
            draw(screen, 0, 0, title, width - 1,
                 curses.A_REVERSE | curses.A_BOLD)
            draw(screen, 1, 0, pane.current, width - 1,
                 curses.color_pair(role_color) | curses.A_BOLD if colors else curses.A_BOLD)
            if len(panes) > 1:
                tabs = '  '.join(('[' if number == current_tab else ' ')
                                 + f'{item.role}: {item.root}'
                                 + (']' if number == current_tab else ' ')
                                 for number, item in enumerate(panes))
                draw(screen, 2, 0, tabs, width - 1)
            else:
                draw(screen, 2, 0,
                     'Read-only listing · container filesystem' if is_docker(pane.current) else
                     'Read-only listing · Android phone over USB' if is_adb(pane.current) else
                     'Read-only listing · local directory' if not is_remote(pane.current) else
                     'Read-only listing · ' + pane.label + ' remote', width - 1)
            if comparison_row:
                chosen = ('  '.join(f'{"❯" if index == comparison_selected else " "}'
                                   f'{chr(65 + index)}:{safe_display(root)}'
                                   for index, root in enumerate(comparison_roots))
                          or 'No comparison directories selected')
                draw(screen, 3, 0, 'Compare [' + chosen + ']', width - 1,
                     curses.color_pair(13) if colors else curses.A_BOLD)
            scan_banner = ''
            if size_scan is not None and size_scan.location == pane.current:
                scan_banner = (f'◐ SCANNING SIZES · {size_scan.directories:,} directories · '
                               f'{size_scan.files:,} files · {int(time.time() - size_scan.started)}s · '
                               f'{safe_display(size_scan.current)}')
            elif pane.current in size_errors:
                scan_banner = '✗ SIZE SCAN STOPPED · ' + size_errors[pane.current]
            elif size_snapshot is not None and size_snapshot.skipped_count:
                scan_banner = (f'⚠ PARTIAL SIZE VIEW · {size_snapshot.skipped_count:,} '
                               'unreadable or mounted paths skipped · totals cover reachable data')
            elif is_remote(pane.current) and size_snapshot is None:
                scan_banner = 'Size scan off · press z to scan this remote prefix'
            if mode == 'list':
                if task is not None and task.mode == 'list' and loading_view:
                    draw_loading(screen, pane, time.monotonic() - task_started, colors)
                else:
                    count = (f'{sum(item.is_dir for item in pane.entries)} directories · '
                             f'{sum(not item.is_dir for item in pane.entries)} files'
                             + (f' · filter: {pane.query}' if pane.query else ''))
                    draw(screen, 3 + row_offset, 0, scan_banner or count, width - 1,
                         (curses.color_pair(14) if colors else curses.A_BOLD)
                         if pane.current in size_errors else
                         (curses.color_pair(13) if colors else curses.A_BOLD)
                         if scan_banner else 0)
                    draw(screen, 4 + row_offset, 0,
                         f'{"NAME":<27} {"SIZE":>11}' if show_size and width >= 80 else
                         f'{"NAME":<36} {"SIZE":>11}  {"MODIFIED":<16} TYPE',
                         list_width, curses.A_UNDERLINE)
                    for row, entry in enumerate(visible[pane.scroll:pane.scroll + page_size],
                                                5 + row_offset):
                        index = pane.scroll + row - 5 - row_offset
                        label = entry.name + ('/' if entry.is_dir else '')
                        line = (f'{"❯" if index == pane.selected else " "} {entry_icon(entry)} '
                                f'{fit_cells(label, 23 if show_size and width >= 80 else 31)} '
                                f'{size_label(entry):>11}' +
                                ('' if show_size and width >= 80 else
                                 f'  {entry.modified:<16.16} {entry.kind}'))
                        draw(screen, row, 0, line, list_width,
                             (curses.A_REVERSE | curses.A_BOLD) if index == pane.selected else 0)
                    if not visible and task is None:
                        empty = ('No objects under this prefix.' if is_remote(pane.current)
                                 else 'This directory is empty.')
                        if pane.query:
                            empty = 'No names match the current filter.'
                        if pane.error:
                            empty = 'Listing unavailable. Press r to retry or ← for parent.'
                        draw(screen, 5 + row_offset, 0, empty, width - 1)
                    if show_size:
                        if size_focus == 'list' and focus is not None:
                            target = location_join(pane.current, focus.name)
                            size_rows(size_snapshot)
                            size_selected = size_snapshot.row_index.get(target, size_selected)
                        if width >= 80 or size_focus != 'list':
                            selected_node, size_nodes = draw_size_view(
                                screen, size_snapshot, size_selected, size_focus, colors,
                                5 + row_offset, height - 4, width, gradient)
                        else:
                            size_nodes = size_rows(size_snapshot)
                            selected_node = size_nodes[size_selected][0]
                            draw(screen, 4 + row_offset, 0,
                                 'SIZE TREE ready · t focus · ' + human_size(size_snapshot.root.size),
                                 width - 1, curses.A_UNDERLINE | curses.A_BOLD)
                    elif size_snapshot is not None:
                        draw(screen, height - 5, 0,
                             'Size scan complete: ' + human_size(size_snapshot.root.size) +
                             ' · widen terminal for size tree', width - 1, curses.A_BOLD)
                    elif size_scan is not None and size_scan.location == pane.current:
                        draw(screen, height - 5, 0,
                             '◐ Scanning sizes in background · totals appear when complete',
                             width - 1, curses.A_BOLD)
            elif mode == 'remote_confirm':
                draw(screen, 5, 2, 'Scan sizes under this exact remote prefix?', width - 4,
                     curses.A_BOLD)
                draw(screen, 7, 2, pane.current, width - 4,
                     curses.color_pair(13) if colors else curses.A_BOLD)
                draw(screen, 9, 2,
                     'This makes recursive listing requests; the server may charge.',
                     width - 4)
                draw(screen, 10, 2, 'Object contents are not downloaded.', width - 4)
                draw(screen, 12, 2, 'Enter start scan    Esc back', width - 4,
                     curses.A_REVERSE)
            elif mode == 'detail' and detail_entry is not None:
                lines = [f'{entry_icon(detail_entry)} {safe_display(detail_entry.name)}',
                         f'Type: {detail_entry.kind}',
                         f'Size: {size_label(detail_entry)}',
                         f'Modified: {detail_entry.modified}',
                         'Location:']
                lines.extend(textwrap.wrap(safe_display(location_join(pane.current,
                                                                     detail_entry.name)),
                                           width=max(10, width - 3), break_long_words=True))
                lines.append('Press p for a bounded text preview; Esc returns to the list.')
                for row, line in enumerate(lines[:max(0, height - 8)], 4):
                    draw(screen, row, 0, line, width - 1)
            elif mode == 'preview':
                draw(screen, 3, 0, f'▤ Text preview · {safe_display(detail_entry.name)}',
                     width - 1, curses.A_BOLD)
                for row, line in enumerate(preview_lines[preview_scroll:
                                                       preview_scroll + max(1, height - 8)], 4):
                    draw(screen, row, 0, line, width - 1)
            selected_path = (selected_node.path if mode == 'list' and show_size and
                             size_focus != 'list' else
                             location_join(pane.current, focus.name) if focus and mode == 'list'
                             else pane.current)
            draw(screen, height - 4, 0,
                 ('Opening: ' + pane.current if loading_view and task is not None else
                  'Selected: ' + selected_path +
                  ((' · size unknown' if selected_node.skipped else
                    f' · {"≥" if selected_node.incomplete else ""}{selected_node.size:,} B') +
                   f' · scanned {size_snapshot.scanned_at}'
                   if show_size and mode == 'list' else '')), width - 1)
            status_attr = curses.color_pair(14) if colors and message.startswith('✗') else (
                curses.color_pair(13) if colors and task is not None else 0)
            draw(screen, height - 3, 0, message, width - 1, status_attr)
            if loading_view and task is not None:
                footer_top = '◐ Reading location  ·  read-only browser'
                footer_bottom = ('Esc cancel  ·  Tab endpoint  ·  ' +
                                 ('q watch' if embedded else 'q quit'))
            else:
                footer_top = ('→ open  Enter select  . select here  ← parent  Tab endpoint' if
                              pick_directory else
                              '↑↓ move  Enter open/details  ← parent  Tab endpoint  / filter  n/S/M sort')
                footer_bottom = ('↑↓ move  / filter  p preview  y copy  L locations  Esc back' if
                                 pick_directory else
                                 'p preview  y copy  L locations  r refresh  ' +
                                 ('Esc/q watch' if embedded else 'Esc/q quit'))
                if mode == 'list' and pick_compare:
                    footer_bottom = 'c add directory  [/] choose  x remove  g compare  Esc/q quit'
                elif mode == 'list' and not pick_directory:
                    footer_bottom = ('c add directory  [/] choose  x remove  g compare  ' +
                                     ('Esc/q watch' if embedded else 'Esc/q quit'))
                if mode == 'list' and (show_size or size_scan is not None or is_remote(pane.current)):
                    footer_top = ('t focus size tree/map  ↑↓ choose  ' +
                                  ('Enter select  . select here' if pick_directory and
                                   size_focus == 'list' else 'Enter open') +
                                  '  Tab endpoint  r refresh')
                    footer_bottom = (('x cancel size scan  ' if size_scan is not None else '') +
                                     ('z remote size scan  ' if is_remote(pane.current) else '') +
                                     ('/ filter  Esc back' if pick_directory else
                                      'c add compare directory  / filter  ' +
                                      ('Esc/q watch' if embedded else 'Esc/q quit')))
            draw(screen, height - 2, 0, footer_top, width - 1, curses.A_REVERSE)
            draw(screen, height - 1, 0, footer_bottom, width - 1, curses.A_REVERSE)
            screen.refresh()
            gradient.paint()
            key = screen.getch()
            if key == -1:
                continue
            if key in (27, 3) and task is not None:
                task.cancel()
                task = None
                loading_view = False
                message = 'Listing or preview cancelled.'
                continue
            if mode == 'remote_confirm':
                if key in (10, 13, curses.KEY_ENTER):
                    size_snapshots.pop(pane.current, None)
                    size_errors.pop(pane.current, None)
                    if size_scan is not None:
                        size_scan.cancel()
                    size_scan = RemoteScan(pane.current, **drive_scan_options(pane.current))
                    message = '◐ Scanning remote sizes · LIST requests may be billed · x cancels'
                elif key in (27, 3, ord('q')):
                    message = 'Remote size scan not started.'
                mode = 'list'
                continue
            if mode in ('detail', 'preview'):
                if key in (27, 3, ord('q')):
                    return None
                if key in (curses.KEY_LEFT, curses.KEY_BACKSPACE):
                    mode = 'detail' if mode == 'preview' else 'list'
                elif (key == ord('p') and mode == 'detail' and detail_entry is not None
                      and task is None):
                    task = AsyncOperation('preview', location_join(pane.current, detail_entry.name))
                    message = '⟳ Reading a bounded text preview… Esc cancels.'
                elif mode == 'preview' and key in (curses.KEY_DOWN, ord('j')):
                    preview_scroll = min(max(0, len(preview_lines) - (height - 8)), preview_scroll + 1)
                elif mode == 'preview' and key in (curses.KEY_UP, ord('k')):
                    preview_scroll = max(0, preview_scroll - 1)
                continue
            if key in (ord('q'), ord('Q'), 3, 27):
                return None
            if key == ord('t') and show_size:
                size_focus = ({'list': 'tree', 'tree': 'map', 'map': 'list'}[size_focus]
                              if width >= 112 else
                              {'list': 'tree', 'tree': 'list', 'map': 'list'}[size_focus])
                message = 'Size focus: ' + size_focus + ' · ↑↓ choose · Enter open · t next panel'
                continue
            if key == ord('x') and size_scan is not None:
                size_scan.cancel()
                size_scan = None
                message = ('Size scan cancelled. Press z to restart this remote prefix.'
                           if is_remote(pane.current) else
                           'Size scan cancelled. Press r to restart.')
                continue
            if show_size and size_focus != 'list' and key != ord('\t'):
                if key in (curses.KEY_DOWN, ord('j')):
                    size_selected = min(len(size_nodes) - 1, size_selected + 1)
                elif key in (curses.KEY_UP, ord('k')):
                    size_selected = max(0, size_selected - 1)
                elif key == curses.KEY_PPAGE:
                    size_selected = max(0, size_selected - max(1, height - 9))
                elif key == curses.KEY_NPAGE:
                    size_selected = min(len(size_nodes) - 1, size_selected + max(1, height - 9))
                elif key in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT, ord('l')):
                    if selected_node.is_dir and selected_node.path != pane.current:
                        pane.current = selected_node.path
                        begin_listing(pane)
                    elif not selected_node.is_dir:
                        message = ('File: ' + safe_display(selected_node.path) +
                                   ' · ' + str(selected_node.size) + ' bytes')
                elif key in (curses.KEY_LEFT, curses.KEY_BACKSPACE, ord('h')):
                    size_focus = 'list'
                elif key == ord('y'):
                    message = ('✓ Copied exact path: ' if copy_path(selected_node.path) else
                               'Clipboard unavailable: ') + safe_display(selected_node.path)
                elif key == ord('r'):
                    begin_listing(pane, refresh=True)
                continue
            if key == curses.KEY_RESIZE:
                curses.update_lines_cols()
            elif key in (curses.KEY_DOWN, ord('j')):
                pane.selected = min(max(0, len(visible) - 1), pane.selected + 1)
            elif key in (curses.KEY_UP, ord('k')):
                pane.selected = max(0, pane.selected - 1)
            elif key == curses.KEY_PPAGE:
                pane.selected = max(0, pane.selected - page_size)
            elif key == curses.KEY_NPAGE:
                pane.selected = min(max(0, len(visible) - 1), pane.selected + page_size)
            elif key == curses.KEY_HOME:
                pane.selected = 0
            elif key == curses.KEY_END:
                pane.selected = max(0, len(visible) - 1)
            elif key in (curses.KEY_LEFT, curses.KEY_BACKSPACE, ord('h')):
                parent = location_parent(pane.current, pane.root if pane.role else None)
                if parent != pane.current:
                    pane.current = parent
                    begin_listing(pane)
            elif key == ord('\t') and len(panes) > 1:
                if task is not None:
                    task.cancel()
                    task = None
                    loading_view = False
                mode = 'list'
                current_tab = (current_tab + 1) % len(panes)
                if not panes[current_tab].loaded:
                    begin_listing(panes[current_tab])
            elif key == ord('r'):
                begin_listing(pane, refresh=True)
            elif key == ord('z') and is_remote(pane.current):
                mode = 'remote_confirm'
                message = 'Confirm the exact prefix before recursive LIST requests.'
            elif key == ord('/'):
                pane.query = read_filter(screen, pane.query)
                pane.selected = pane.scroll = 0
            elif key in (ord('n'), ord('S'), ord('M')):
                pane.sort_key = {ord('n'): 'name', ord('S'): 'size',
                                 ord('M'): 'modified'}[key]
                pane.selected = pane.scroll = 0
            elif key == ord('L'):
                choice = choose_start(screen)
                screen.timeout(100)
                if choice is not None:
                    if task is not None:
                        task.cancel()
                    panes, current_tab = start_from(choice)
                    pane_cache = {}
                    begin_listing(panes[current_tab])
            elif key == ord('c') and not pick_directory:
                candidate = (location_join(pane.current, focus.name)
                             if focus and focus.is_dir else pane.current)
                if candidate not in comparison_roots:
                    comparison_roots.append(candidate)
                    comparison_selected = len(comparison_roots) - 1
                message = f'Comparison directory {chr(65 + comparison_selected)}: {safe_display(candidate)}'
            elif key in (ord('['), ord(']')) and comparison_roots:
                comparison_selected = (comparison_selected +
                                       (-1 if key == ord('[') else 1)) % len(comparison_roots)
                message = ('Selected comparison root ' + chr(65 + comparison_selected) + ': ' +
                           safe_display(comparison_roots[comparison_selected]))
            elif key == ord('x') and comparison_roots:
                removed = comparison_roots.pop(comparison_selected)
                comparison_selected = min(comparison_selected, max(0, len(comparison_roots) - 1))
                message = 'Removed comparison root: ' + safe_display(removed)
            elif key == ord('g') and len(comparison_roots) >= 2:
                if pick_compare:
                    return comparison_roots[:]
                from folder_ui import compare_screen
                compare_screen(screen, comparison_roots[:])
                screen.timeout(100)
                message = 'Returned from directory comparison.'
            elif key == ord('g'):
                message = 'Add at least two directories with c before comparing.'
            elif key == ord('y'):
                path = location_join(pane.current, focus.name) if focus else pane.current
                message = ('✓ Copied exact path to clipboard: ' if copy_path(path)
                           else 'Clipboard unavailable; selected path: ') + safe_display(path)
            elif key == ord('.') and pick_directory:
                return pane.current
            elif key == ord('p') and focus and not focus.is_dir and task is None:
                detail_entry = focus
                mode = 'detail'
                task = AsyncOperation('preview', location_join(pane.current, focus.name))
                message = '⟳ Reading a bounded text preview… Esc cancels.'
            elif key in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT, ord('l')) and focus:
                if focus.is_dir:
                    if pick_directory and key in (10, 13, curses.KEY_ENTER):
                        return location_join(pane.current, focus.name)
                    pane.current = location_join(pane.current, focus.name)
                    begin_listing(pane)
                elif not pick_directory:
                    detail_entry = focus
                    mode = 'detail'
    finally:
        if task is not None:
            task.cancel()
        if size_scan is not None:
            size_scan.cancel()
        screen.timeout(1000 if embedded else -1)


def pick_directory(location):
    """Open the common browser for the wizard and return a selected directory."""
    if not (sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get('TERM') not in
            (None, 'dumb')):
        return None
    try:
        return curses.wrapper(lambda screen: browser_screen(
            screen, location=location, pick_directory=True))
    except (curses.error, KeyboardInterrupt):
        return None


def main():
    parser = argparse.ArgumentParser(
        prog='erawan directories browse', description=__doc__,
        epilog='Examples: browse /data/photos; browse r2:bucket/prefix; '
               'browse --job photos --endpoint dest')
    parser.add_argument('location', nargs='?', help='local directory or configured rclone REMOTE:PATH')
    parser.add_argument('--job', help='named backup job; opens SOURCE and DEST tabs')
    parser.add_argument('--state-dir', type=Path, help='existing job state directory')
    parser.add_argument('--endpoint', choices=('source', 'dest'), default='source',
                        help='initial tab with --job or --state-dir')
    args = parser.parse_args()
    if args.location and (args.job or args.state_dir):
        parser.error('Choose one LOCATION or one job selector, not both')
    if args.endpoint != 'source' and not (args.job or args.state_dir):
        parser.error('--endpoint requires --job or --state-dir')
    if args.job and args.state_dir:
        parser.error('Choose either --job or --state-dir')
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        parser.error('browse requires an interactive terminal')
    try:
        state = (backup.resolve_state_dir(args.state_dir, args.job) if
                 args.job or args.state_dir else None)
        if state is None and args.location is None:
            active = backup.active_job_paths()
            if len(active) == 1:
                state = active[0]
        if state is not None:
            job_panes(state, args.endpoint)
        elif args.location:
            normalize_location(args.location)
        curses.wrapper(lambda screen: browser_screen(
            screen, location=args.location, state=state, endpoint=args.endpoint))
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
