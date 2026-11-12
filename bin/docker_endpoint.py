"""Resolve a running Docker container path through its merged procfs view.

The Docker daemon supplies identity; the host kernel supplies the filesystem.
Never resolve the /proc/PID/root magic link with Path.resolve().
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import stat
import subprocess


DOCKER = re.compile(r'^docker://([A-Za-z0-9][A-Za-z0-9_.-]*)(/.*)$', re.DOTALL)


class DockerEndpointChanged(RuntimeError):
    """The bound container's live filesystem is no longer the same endpoint."""


def is_docker(value) -> bool:
    return str(value).startswith('docker://')


def split(value) -> tuple[str, str]:
    text = str(value)
    match = DOCKER.fullmatch(text)
    if not match:
        raise ValueError('Docker location must be docker://CONTAINER/absolute/path')
    container, path = match.groups()
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise ValueError('Docker location cannot contain control characters')
    if '//' in path or any(part in ('.', '..') for part in path.split('/')):
        raise ValueError('Docker location cannot contain empty, . or .. path components')
    return container, path.rstrip('/') or '/'


def normalize(value) -> str:
    container, path = split(value)
    return f'docker://{container}{path}'


def join(value, child: str) -> str:
    if not child or '/' in child or child in ('.', '..') or any(ord(c) < 32 for c in child):
        raise ValueError('Unsafe Docker child path')
    return normalize(value).rstrip('/') + '/' + child


def parent(value, root=None) -> str:
    current = normalize(value)
    if current == root:
        return current
    container, path = split(current)
    result = f'docker://{container}' + (str(Path(path).parent) if path != '/' else '/')
    if root is not None and result != root and not result.startswith(root.rstrip('/') + '/'):
        return root
    return result


def _docker(*args) -> str:
    try:
        result = subprocess.run(['docker', *args], stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f'Cannot reach Docker: {exc}') from exc
    if result.returncode:
        raise RuntimeError('Docker endpoint unavailable: ' + result.stderr.strip()[:300])
    return result.stdout.strip()


def identity(value) -> dict:
    container, _ = split(value)
    context = _docker('context', 'show')
    daemon = _docker('info', '--format', '{{.ID}}')
    endpoint = _docker('context', 'inspect', context, '--format', '{{.Endpoints.docker.Host}}')
    try:
        details = _docker('inspect', container, '--format', '{{.Id}} {{.State.Pid}} {{.State.Running}}')
    except RuntimeError as exc:
        raise DockerEndpointChanged(f'Docker container disappeared or is inaccessible: {container}') from exc
    parts = details.split()
    if len(parts) != 3 or len(parts[0]) != 64:
        raise RuntimeError('Docker returned an invalid container identity')
    return {'context': context, 'daemon': daemon, 'endpoint': endpoint,
            'container_id': parts[0], 'pid': int(parts[1]), 'running': parts[2] == 'true'}


def binding(value) -> dict:
    details = identity(value)
    return {key: details[key] for key in ('context', 'daemon', 'endpoint', 'container_id')}


def host_path(value, *, expected=None, expected_pid=None, allow_missing=False) -> str:
    """Return a host path to the running container's merged filesystem."""
    _, inner = split(value)
    details = identity(value)
    if expected is not None and any(details.get(key) != saved for key, saved in expected.items()):
        raise DockerEndpointChanged('Docker context, daemon, or container identity changed')
    if not details['running'] or details['pid'] <= 0:
        raise DockerEndpointChanged('Docker container is stopped; start it before using this path')
    if expected_pid is not None and details['pid'] != expected_pid:
        raise DockerEndpointChanged('Docker container restarted during this run')
    root = f"/proc/{details['pid']}/root"
    if not os.path.isdir(root):
        raise DockerEndpointChanged('Docker container filesystem is inaccessible from this user')
    current = root
    parts = [part for part in inner.split('/') if part]
    for index, part in enumerate(parts):
        current += '/' + part
        try:
            mode = os.lstat(current).st_mode
        except FileNotFoundError:
            if allow_missing:
                break
            raise
        if stat.S_ISLNK(mode):
            raise ValueError(f'Docker endpoint path crosses a symlink: {part}')
        if index < len(parts) - 1 and not stat.S_ISDIR(mode):
            raise NotADirectoryError(current)
    return root + inner
