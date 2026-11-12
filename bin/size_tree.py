"""Read-only, cancellable logical-size inventory for the browser."""

from dataclasses import dataclass, field
import codecs
import json
import os
import signal
import stat
import subprocess
import threading
from datetime import datetime

from docker_endpoint import host_path as docker_host_path, identity as docker_identity


class ScanCancelled(Exception):
    pass


@dataclass
class Node:
    name: str
    path: str
    is_dir: bool
    size: int = 0
    children: list = field(default_factory=list)
    note: str = ''
    skipped: bool = False
    incomplete: bool = False


@dataclass
class Snapshot:
    root: Node
    files: int
    directories: int
    scanned_at: str
    physical_bytes: int
    skipped_count: int = 0
    skipped_paths: list[str] = field(default_factory=list)
    rows: list | None = None
    row_index: dict | None = None
    unsized_count: int = 0


def scan_local(location, cancelled=None, progress=None):
    """Count each pathname once, without following links or crossing devices."""
    cancelled = cancelled or threading.Event()
    root_stat = os.stat(location, follow_symlinks=False)
    if not stat.S_ISDIR(root_stat.st_mode):
        raise NotADirectoryError(location)
    root = Node(os.path.basename(location.rstrip(os.sep)) or location, location, True)
    seen_inodes = set()
    physical = files = directories = 0
    skipped_count = 0
    skipped_paths = []
    total_nodes = 1

    def skip(node, reason, hide=True):
        nonlocal skipped_count
        node.note = reason
        node.skipped = hide
        node.incomplete = True
        skipped_count += 1
        if len(skipped_paths) < 20:
            skipped_paths.append(node.path)

    def walk(node, depth=0):
        nonlocal physical, files, directories, total_nodes
        if cancelled.is_set():
            raise ScanCancelled()
        if depth >= 512:
            skip(node, 'nesting limit reached', hide=False)
            return
        try:
            before = os.stat(node.path, follow_symlinks=False)
        except OSError as exc:
            if node is root:
                raise
            skip(node, exc.strerror or 'unreadable')
            return
        if before.st_dev != root_stat.st_dev:
            skip(node, 'mount skipped')
            return
        directories += 1
        if progress is not None:
            progress(directories, files, node.path)
        try:
            listing = os.scandir(node.path)
        except OSError as exc:
            if node is root:
                raise
            skip(node, exc.strerror or 'unreadable')
            return
        with listing:
            for entry in listing:
                if cancelled.is_set():
                    raise ScanCancelled()
                if total_nodes >= 250_000:
                    skip(node, 'scan limit reached', hide=False)
                    break
                total_nodes += 1
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    child = Node(entry.name, entry.path, False)
                    node.children.append(child)
                    skip(child, exc.strerror or 'unreadable')
                    continue
                child = Node(entry.name, entry.path, stat.S_ISDIR(info.st_mode))
                node.children.append(child)
                if child.is_dir:
                    if info.st_dev != root_stat.st_dev:
                        skip(child, 'mount skipped')
                    else:
                        walk(child, depth + 1)
                else:
                    files += 1
                    if progress is not None and files % 128 == 0:
                        progress(directories, files, node.path)
                    child.size = info.st_size if stat.S_ISREG(info.st_mode) else 0
                    if stat.S_ISLNK(info.st_mode):
                        child.note = 'symlink'
                    elif not stat.S_ISREG(info.st_mode):
                        child.note = 'special'
                    inode = (info.st_dev, info.st_ino)
                    if stat.S_ISREG(info.st_mode) and inode not in seen_inodes:
                        seen_inodes.add(inode)
                        physical += info.st_blocks * 512
                node.size += child.size
                if child.incomplete:
                    node.incomplete = True
        after = os.stat(node.path, follow_symlinks=False)
        if ((before.st_dev, before.st_ino, before.st_mtime_ns, before.st_ctime_ns) !=
                (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_ctime_ns)):
            raise RuntimeError('Directory changed during scan; press r to rescan')

    walk(root)
    if cancelled.is_set():
        raise ScanCancelled()
    return Snapshot(root, files, directories,
                    datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S'),
                    physical, skipped_count, skipped_paths)


class LocalScan:
    def __init__(self, location):
        self.location = location
        self.cancelled = threading.Event()
        self.done = threading.Event()
        self.result = None
        self.error = ''
        self.directories = 0
        self.files = 0
        self.current = location
        self.started = datetime.now().timestamp()
        threading.Thread(target=self._work, daemon=True).start()

    def _progress(self, directories, files, current):
        self.directories = directories
        self.files = files
        self.current = current

    def _work(self):
        try:
            self.result = scan_local(self.location, self.cancelled, self._progress)
        except ScanCancelled:
            pass
        except (OSError, RuntimeError) as exc:
            self.error = str(exc)
        finally:
            self.done.set()

    def cancel(self):
        self.cancelled.set()


class DockerScan(LocalScan):
    """Scan a running container without showing its transient procfs path."""

    def _progress(self, directories, files, current):
        super()._progress(directories, files, self.location + current[len(self._physical):])

    def _work(self):
        try:
            details = docker_identity(self.location)
            binding = {key: details[key] for key in
                       ('context', 'daemon', 'endpoint', 'container_id')}
            self._physical = docker_host_path(self.location, expected=binding,
                                              expected_pid=details['pid'])
            snapshot = scan_local(self._physical, self.cancelled, self._progress)
            docker_host_path(self.location, expected=binding, expected_pid=details['pid'])

            def relabel(node):
                node.path = self.location + node.path[len(self._physical):]
                for child in node.children:
                    relabel(child)

            relabel(snapshot.root)
            snapshot.skipped_paths = [self.location + path[len(self._physical):]
                                      for path in snapshot.skipped_paths]
            self.result = snapshot
        except ScanCancelled:
            pass
        except (OSError, RuntimeError, ValueError) as exc:
            self.error = str(exc)
        finally:
            self.done.set()


def json_array_items(stream, cancelled):
    """Decode rclone's JSON array one object at a time, retaining exact names."""
    decoder = json.JSONDecoder()
    utf8 = codecs.getincrementaldecoder('utf-8')('surrogateescape')
    buffer = ''
    started = False
    ended = False
    eof = False
    while not ended:
        if cancelled.is_set():
            raise ScanCancelled()
        buffer = buffer.lstrip(' \r\n\t,')
        if not started and buffer:
            if buffer[0] != '[':
                raise ValueError('Remote listing is not a JSON array')
            buffer = buffer[1:]
            started = True
        if started and buffer:
            if buffer[0] == ']':
                ended = True
                break
            try:
                item, offset = decoder.raw_decode(buffer)
            except json.JSONDecodeError:
                if eof:
                    raise ValueError('Incomplete remote JSON listing')
            else:
                if not isinstance(item, dict):
                    raise ValueError('Unexpected remote listing item')
                yield item
                buffer = buffer[offset:]
                continue
        if eof:
            raise ValueError('Incomplete remote JSON listing')
        chunk = stream.read1(65536) if hasattr(stream, 'read1') else stream.read(65536)
        if chunk:
            buffer += utf8.decode(chunk)
            if len(buffer) > 8 * 1024 * 1024:
                raise ValueError('Remote listing item exceeds 8 MiB')
        else:
            buffer += utf8.decode(b'', final=True)
            eof = True


class RemoteScan:
    """Explicit remote scan; rclone output is parsed incrementally."""

    def __init__(self, location, drive=False):
        self.location = location
        self.drive = drive  # a Google Drive location: its documents list without a size
        self.cancelled = threading.Event()
        self.done = threading.Event()
        self.result = None
        self.error = ''
        self.directories = 0
        self.files = 0
        self.current = location
        self.started = datetime.now().timestamp()
        self.process = None
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        root = Node(self.location.rstrip('/').split('/')[-1], self.location, True)
        nodes = {'': root}
        unsized = 0
        try:
            from remote_source import GoogleDriveSource  # remote_source imports this module
            self.process = subprocess.Popen(
                ['rclone', 'lsjson', '--recursive', '--no-mimetype', '--no-modtime',
                 self.location], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, start_new_session=True)
            for item in json_array_items(self.process.stdout, self.cancelled):
                relative = item.get('Path')
                if not isinstance(relative, str) or not relative or relative.startswith('/'):
                    raise ValueError('Remote listing contains an invalid path')
                parts = relative.split('/')
                if any(part in ('', '.', '..') for part in parts):
                    raise ValueError('Remote listing contains an unsafe path')
                parent = ''
                for index, part in enumerate(parts):
                    path = '/'.join(parts[:index + 1])
                    if path not in nodes:
                        if len(nodes) >= 250_000:
                            raise RuntimeError('Remote size scan exceeded 250,000 entries; choose a smaller prefix')
                        directory = index < len(parts) - 1 or bool(item.get('IsDir'))
                        node = Node(part, self.location.rstrip('/') + '/' + path,
                                    directory)
                        nodes[path] = node
                        nodes[parent].children.append(node)
                        if directory:
                            self.directories += 1
                    parent = path
                node = nodes[relative]
                if not item.get('IsDir'):
                    size = item.get('Size')
                    if self.drive and isinstance(size, int) and GoogleDriveSource.is_document(size):
                        node.note = 'no size'  # a Google document: counted as 0 B
                        unsized += 1
                        size = 0
                    if not isinstance(size, int) or size < 0:
                        raise ValueError('Remote object has no valid size')
                    node.size = size
                    self.files += 1
                self.current = relative
            if self.process.wait() != 0:
                raise RuntimeError('Remote recursive listing failed; check access and retry')
            for path in sorted(nodes, key=lambda value: value.count('/'), reverse=True):
                if path:
                    parent = path.rsplit('/', 1)[0] if '/' in path else ''
                    nodes[parent].size += nodes[path].size
            if not self.cancelled.is_set():
                self.result = Snapshot(root, self.files, self.directories + 1,
                                       datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S'), 0,
                                       unsized_count=unsized)
        except ScanCancelled:
            pass
        except (OSError, RuntimeError, ValueError) as exc:
            # A denied rclone request can close stdout before writing its JSON
            # array. Report the failed request instead of a misleading parser error.
            code = None
            if isinstance(exc, ValueError) and self.process is not None:
                try:
                    code = self.process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
            if isinstance(exc, ValueError) and code not in (None, 0):
                self.error = 'Remote recursive listing failed; check access and retry'
            else:
                self.error = str(exc)
        finally:
            if self.process is not None and self.process.poll() is None:
                try:
                    os.killpg(self.process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            self.done.set()

    def cancel(self):
        self.cancelled.set()
        if self.process is not None and self.process.poll() is None:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
