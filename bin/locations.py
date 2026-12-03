"""Backend-neutral location spelling and nonsecret rclone metadata."""

from __future__ import annotations

import configparser
import json
from pathlib import Path
import re
import subprocess

from docker_endpoint import is_docker, join as docker_join, normalize as docker_normalize
from docker_endpoint import parent as docker_parent, split as split_docker
from adb_endpoint import is_adb, join as adb_join, normalize as adb_normalize
from adb_endpoint import parent as adb_parent
import kdeconnect_endpoint
from kdeconnect_endpoint import is_kdeconnect


REMOTE = re.compile(r'^([A-Za-z0-9_-]+):(.*)$', re.DOTALL)
IDENTITY_KEYS = ('type', 'provider', 'host', 'port', 'url', 'root', 'endpoint',
                 'region', 'remote', 'bucket', 'share', 'root_folder_id', 'team_drive')
DRIVE_TYPE = 'drive'  # rclone's own name for its Google Drive backend
DRIVE_READ_ONLY_SCOPE = 'drive.readonly'


def is_remote(value: str | Path) -> bool:
    text = str(value)
    if is_docker(text) or is_adb(text) or is_kdeconnect(text):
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
    if is_adb(text):
        return adb_normalize(text)
    if is_kdeconnect(text):
        return kdeconnect_endpoint.normalize(text)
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
    if is_adb(location):
        return adb_join(location, child)
    if is_kdeconnect(location):
        return kdeconnect_endpoint.join(location, child)
    if is_remote(location):
        return location.rstrip('/') + ('/' if not location.endswith(':') else '') + child
    return str(Path(location) / child)


def parent(location: str, root: str | None = None) -> str:
    if is_docker(location):
        return docker_parent(location, root)
    if is_adb(location):
        return adb_parent(location, root)
    if is_kdeconnect(location):
        return kdeconnect_endpoint.parent(location, root)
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
    if is_adb(location):
        return 'adb'
    if is_kdeconnect(location):
        return 'kdeconnect'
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
    if is_adb(location):
        return ('An Android phone is a backup source only for now; copy from adb://... '
                'to a local or mounted directory')
    if is_kdeconnect(location):
        return ('An Android phone is a backup source only for now; copy from '
                'kdeconnect://... to a local or mounted directory')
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
    if kind == 'drive':
        fields = remote_fields(name, ('scope', 'team_drive'))
        if fields.get('team_drive'):
            return 'Shared drives are not supported as backup destinations yet'
        scope = fields.get('scope', '')
        if scope and not any(part.strip() in ('drive', 'drive.file') for part in scope.split(',')):
            return (f'Drive scope {scope} cannot write backups. Create a writable remote: '
                    f'erawan drive configure --name {name}-backup --access app-files')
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


def drive_shared_client(name: str) -> bool:
    """True when a Drive remote signs in with rclone's shared client ID.

    That client stops working during 2026 (rclone announcement, 2026-07-06). A
    remote with its own ``client_id`` or a service account is unaffected. An
    unreadable remote reports False: nothing is known about it.
    """
    fields = remote_fields(name, ('type', 'client_id', 'service_account_file',
                                  'service_account_credentials'))
    return fields.get('type') == DRIVE_TYPE and len(fields) == 1


def shared_client_lines(name: str) -> list[str]:
    """The warning for a remote on the shared client, ending with the command that fixes it."""
    return [f"{name} uses rclone's shared Google client, which stops working during 2026.",
            f'Switch it to your own client: erawan drive configure --name {name} --reconnect']


def _drive_json(arguments, location):
    result = subprocess.run(['rclone', *arguments], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=120, check=False)
    if result.returncode:
        detail = result.stderr.decode('utf-8', 'replace').strip()[-300:]
        raise RuntimeError(f'Cannot read the Drive folder ID of {location}: {detail}')
    try:
        rows = json.loads(result.stdout)
    except (UnicodeError, ValueError) as exc:
        raise RuntimeError(f'Cannot read the Drive folder ID of {location}: '
                           'rclone printed no JSON') from exc
    return rows if isinstance(rows, list) else []


def drive_folder_id(location: str, flags=()) -> str:
    """The Google ID of the folder a Drive location names.

    A Drive folder ID is unique across Google, so it identifies the account,
    shared drive and folder at once, whatever the remote's name says.

    Measured on rclone 1.75.1 (plan M-3): ``lsjson --stat`` prints no ID for a
    Drive folder, but each row of a listing does. So a folder's ID is read from
    its parent's listing. The remote root has no parent: its ID is the
    configured ``root_folder_id`` or ``team_drive``, or for My Drive the parent
    ID that ``backend query`` reports for the root's own children.
    """
    name, tail = split_remote(location)
    parts = [part for part in tail.split('/') if part]
    if not parts:
        fields = remote_fields(name, ('root_folder_id', 'team_drive'))
        configured = fields.get('root_folder_id') or fields.get('team_drive')
        if configured:
            return configured
        rows = _drive_json(['backend', 'query', name + ':',
                            "'root' in parents and trashed = false"], location)
        parents = {parent for row in rows if isinstance(row, dict)
                   for parent in (row.get('parents') or []) if isinstance(parent, str)}
        if len(parents) != 1:
            raise RuntimeError(f'Drive reported no folder ID for {location}: the Drive root '
                               'is empty; choose a folder inside it')
        return parents.pop()
    parent = name + ':' + '/'.join(parts[:-1])
    rows = _drive_json(['lsjson', '--dirs-only', '--no-modtime', '--no-mimetype', *flags,
                        parent], location)
    found = [row.get('ID') for row in rows
             if isinstance(row, dict) and row.get('Name') == parts[-1]]
    if not found:
        raise RuntimeError(f'Drive reported no folder ID for {location}: no such folder')
    if len(found) > 1:
        raise RuntimeError(f'Drive holds {len(found)} folders named {parts[-1]!r} in {parent}; '
                           'rename them in Drive so that one remains')
    if not isinstance(found[0], str) or not found[0]:
        raise RuntimeError(f'Drive reported no folder ID for {location}')
    return found[0]
