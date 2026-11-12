"""Read-only rclone source inventory with exact relative names."""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import threading
from types import SimpleNamespace

from locations import is_remote, join, normalize, split_remote
from docker_endpoint import host_path as docker_host_path
from docker_endpoint import identity as docker_identity, is_docker, split as split_docker
from size_tree import json_array_items


class RemoteFile:
    def __init__(self, source: 'RemoteSource', relative: str):
        self.source = source
        self.relative = relative

    def __str__(self):
        return join(str(self.source), self.relative)

    def _record(self):
        return self.source.inventory.get(self.relative)

    def exists(self):
        return self._record() is not None or self.is_dir()

    def is_dir(self):
        prefix = self.relative.rstrip('/') + '/'
        return any(path.startswith(prefix) for path in self.source.inventory)

    def is_symlink(self):
        return False  # rclone --links exposes link objects as .rclonelink files.

    def lstat(self):
        record = self._record()
        if record is None:
            raise FileNotFoundError(join(str(self.source), self.relative))
        modified = record.get('modified')
        if modified is None:
            modified = 0.0
        return SimpleNamespace(st_mode=stat.S_IFREG, st_size=record['size'],
                               st_mtime=modified)

    stat = lstat


class RemoteSource:
    def __init__(self, location: str):
        if not is_remote(location):
            raise ValueError('Expected an rclone remote source')
        self.location = normalize(location)
        self.inventory: dict[str, dict] = {}
        self.inventory_loaded = False

    def __str__(self):
        return self.location

    @property
    def rclone_path(self):
        return self.location

    @property
    def name(self):
        _, tail = split_remote(self.location)
        return tail.rstrip('/').rsplit('/', 1)[-1] or self.location.split(':', 1)[0]

    def __truediv__(self, relative: str):
        return RemoteFile(self, str(relative))

    def resolve(self):
        return self

    def is_dir(self):
        result = subprocess.run(['rclone', 'lsf', self.rclone_path, '--max-depth', '1'],
                                stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=30, check=False)
        return result.returncode == 0

    def is_mount(self):
        return False

    def load_inventory(self, state: Path | None = None):
        target = state / 'source-inventory.json' if state is not None else None
        if target is not None and target.exists():
            self.inventory = json.loads(target.read_text())
            self.inventory_loaded = True
            return self.inventory
        inventory = {}
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(
                ['rclone', 'lsjson', '--recursive', '--links', self.rclone_path],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors,
                start_new_session=True)
            try:
                for item in json_array_items(process.stdout, threading.Event()):
                    if item.get('IsDir'):
                        continue
                    relative = item.get('Path')
                    if (not isinstance(relative, str) or not relative or
                            relative.startswith('/') or '\x00' in relative or
                            any(part in ('', '.', '..') for part in relative.split('/'))):
                        raise ValueError(f'Unsafe path in remote source inventory: {relative!r}')
                    if relative in inventory:
                        raise ValueError(f'Duplicate path in remote source inventory: {relative!r}')
                    modified = item.get('ModTime')
                    if modified:
                        try:
                            modified = datetime.fromisoformat(
                                modified.replace('Z', '+00:00')).timestamp()
                        except ValueError:
                            modified = None
                    inventory[relative] = {'size': int(item.get('Size', 0)),
                                           'modified': modified}
            except BaseException:
                process.kill()
                process.wait()
                raise
            finally:
                process.stdout.close()
            if process.wait() != 0:
                errors.seek(0)
                detail = errors.read(2048).decode('utf-8', 'replace').strip()
                raise RuntimeError(f'Remote source inventory incomplete: {detail}')
        self.inventory = inventory
        self.inventory_loaded = True
        if target is not None:
            temporary = target.with_suffix('.json.tmp')
            temporary.write_text(json.dumps(inventory, ensure_ascii=True) + '\n')
            temporary.replace(target)
        return inventory


class DockerSource(RemoteSource):
    """Remote-shaped catalog backed by a running container's merged view."""

    def __init__(self, location: str):
        self.location = normalize(location)
        details = docker_identity(self.location)
        self.endpoint_binding = {key: details[key] for key in
                                 ('context', 'daemon', 'endpoint', 'container_id')}
        self.pid = details['pid']
        self.inventory = {}
        self.inventory_loaded = False

    @property
    def name(self):
        container, path = split_docker(self.location)
        return path.rstrip('/').rsplit('/', 1)[-1] or container

    @property
    def rclone_path(self):
        return docker_host_path(self.location, expected=self.endpoint_binding,
                                expected_pid=self.pid)

    def is_dir(self):
        return os.path.isdir(self.rclone_path)

    def load_inventory(self, state: Path | None = None):
        if state is None or not (state / 'source-inventory.json').exists():
            root = self.rclone_path

            def fail(exc):
                raise exc

            for directory, folders, files in os.walk(root, followlinks=False, onerror=fail):
                relative_dir = os.path.relpath(directory, root)
                for name in folders + files:
                    path = os.path.join(directory, name)
                    mode = os.lstat(path).st_mode
                    if stat.S_ISLNK(mode):
                        target = os.readlink(path)
                        if os.path.isabs(target):
                            raise ValueError(f'Docker source link leaves selected root: {path}')
                        parts = ([] if relative_dir == '.' else relative_dir.split(os.sep))
                        for part in target.split('/'):
                            if part == '..':
                                if not parts:
                                    raise ValueError(f'Docker source link leaves selected root: {path}')
                                parts.pop()
                            elif part not in ('', '.'):
                                parts.append(part)
                        if name in folders:
                            folders.remove(name)
                    elif not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                        raise ValueError(f'Unsupported special file in Docker source: {path}')
            self.rclone_path
        return super().load_inventory(state)


def source_from_location(location):
    if is_docker(location):
        return DockerSource(str(location))
    if is_remote(location):
        return RemoteSource(str(location))
    return Path(location).expanduser().resolve()
