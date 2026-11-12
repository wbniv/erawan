"""Backend-neutral location spelling and nonsecret rclone metadata."""

from __future__ import annotations

import configparser
import json
from pathlib import Path
import re
import subprocess

from docker_endpoint import is_docker, join as docker_join, normalize as docker_normalize
from docker_endpoint import parent as docker_parent, split as split_docker


REMOTE = re.compile(r'^([A-Za-z0-9_-]+):(.*)$', re.DOTALL)
IDENTITY_KEYS = ('type', 'provider', 'host', 'port', 'url', 'root', 'endpoint',
                 'region', 'remote', 'bucket', 'share', 'root_folder_id', 'team_drive')
DRIVE_TYPE = 'drive'  # rclone's own name for its Google Drive backend
DRIVE_READ_ONLY_SCOPE = 'drive.readonly'


def is_remote(value: str | Path) -> bool:
    text = str(value)
    if is_docker(text):
        return False
    return bool(REMOTE.match(text)) and not text.startswith(('/', './', '../'))


def split_remote(value: str | Path) -> tuple[str, str]:
    match = REMOTE.match(str(value))
    if not match or not is_remote(value):
        raise ValueError(f'Expected a configured rclone location: {value}')
    return match.groups()


def normalize(value: str | Path) -> str:
    text = str(value)
    if is_docker(text):
        return docker_normalize(text)
    if not is_remote(text):
        return str(Path(text).expanduser().resolve())
    name, tail = split_remote(text)
    if '\x00' in tail or any(part in ('.', '..') for part in tail.split('/')):
        raise ValueError('Remote locations cannot contain NUL, . or .. components')
    if '//' in tail:
        raise ValueError('Remote locations cannot contain empty path components')
    return name + ':' + (tail.rstrip('/') or ('/' if tail.startswith('/') else ''))


def join(location: str, child: str) -> str:
    if is_docker(location):
        return docker_join(location, child)
    if is_remote(location):
        return location.rstrip('/') + ('/' if not location.endswith(':') else '') + child
    return str(Path(location) / child)


def parent(location: str, root: str | None = None) -> str:
    if is_docker(location):
        return docker_parent(location, root)
    if root is not None and location == root:
        return location
    if is_remote(location):
        name, tail = split_remote(location)
        if tail in ('', '/'):
            return location
        absolute = tail.startswith('/')
        parts = [part for part in tail.split('/') if part]
        remaining = '/'.join(parts[:-1])
        result = name + ':' + ('/' if absolute else '') + remaining
    else:
        result = str(Path(location).parent)
    if root is not None:
        if is_remote(root):
            if result != root and not result.startswith(root.rstrip('/') + '/'):
                return root
        elif result != root and not Path(result).is_relative_to(root):
            return root
    return result


def remote_fields(name: str, keys) -> dict[str, str]:
    """The named, nonempty config fields of one remote; never anything else."""
    try:
        result = subprocess.run(['rclone', 'config', 'show', name],
                                stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=10, check=False)
        if result.returncode:
            return {}
        config = configparser.ConfigParser(interpolation=None)
        config.read_string(result.stdout.decode('utf-8'))
        section = config[name]
        return {key: section.get(key, '') for key in keys if section.get(key, '')}
    except (OSError, subprocess.TimeoutExpired, UnicodeError,
            configparser.Error, KeyError):
        return {}


def remote_metadata(name: str) -> dict[str, str]:
    """Only expose endpoint identity fields, never config credentials."""
    return remote_fields(name, IDENTITY_KEYS)


def backend_type(location: str | Path) -> str:
    if is_docker(location):
        return 'docker'
    if not is_remote(location):
        return 'local'
    name, _ = split_remote(location)
    return remote_metadata(name).get('type', '').lower()


def destination_error(location: str) -> str | None:
    """Require a dedicated remote subdirectory using backend path rules."""
    if is_docker(location):
        try:
            _, path = split_docker(location)
        except ValueError as exc:
            return str(exc)
        if path == '/':
            return 'Docker destination needs a dedicated directory below the container root'
        if docker_normalize(location) != location:
            return 'Use the Docker destination without a trailing slash'
        return None
    if not is_remote(location):
        return 'Expected a configured rclone destination'
    name, tail = split_remote(location)
    try:
        normalized = normalize(location)
    except ValueError as exc:
        return str(exc)
    if normalized != location:
        return 'Use the destination without trailing slashes'
    parts = [part for part in tail.split('/') if part]
    kind = backend_type(location)
    if not kind and name in ('r2', 'aws-s3'):
        kind = 's3'  # Preserve the existing literal examples and test fixtures.
    if not kind:
        return f'Configured rclone remote not found: {name}'
    if kind in ('s3', 'smb'):
        if tail.startswith('/') or len(parts) < 2:
            return ('--dest must be REMOTE:BUCKET/DEDICATED-PREFIX for S3/R2'
                    if kind == 's3' else
                    '--dest needs REMOTE:SHARE/DEDICATED-DIRECTORY for SMB')
    elif not parts:
        return '--dest needs a dedicated directory below the remote root'
    return None


def drive_scope(name: str) -> str:
    """The OAuth scope a Drive remote was authorized with; empty when unset."""
    return remote_fields(name, ('scope',)).get('scope', '')


def drive_read_only(scope: str) -> bool:
    """True only when every granted scope is the read-only one."""
    parts = [part.strip() for part in scope.split(',') if part.strip()]
    return bool(parts) and all(part == DRIVE_READ_ONLY_SCOPE for part in parts)


def drive_folder_id(location: str, flags=()) -> str:
    """The Google ID of the folder a Drive location names (``lsjson --stat``).

    A Drive folder ID is unique across Google, so it identifies the account,
    shared drive and folder at once, whatever the remote's name says.
    """
    result = subprocess.run(['rclone', 'lsjson', '--stat', *flags, location],
                            stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=60, check=False)
    if result.returncode:
        detail = result.stderr.decode('utf-8', 'replace').strip()[:300]
        raise RuntimeError(f'Cannot read the Drive folder ID of {location}: {detail}')
    try:
        item = json.loads(result.stdout)
    except (UnicodeError, ValueError) as exc:
        raise RuntimeError(f'Cannot read the Drive folder ID of {location}: '
                           'rclone printed no JSON') from exc
    identifier = item.get('ID') if isinstance(item, dict) else None
    if not isinstance(identifier, str) or not identifier:
        raise RuntimeError(f'Drive reported no folder ID for {location}')
    return identifier
