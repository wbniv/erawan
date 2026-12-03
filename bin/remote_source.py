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

from locations import backend_type, drive_folder_id, is_remote, join, normalize, split_remote
from docker_endpoint import host_path as docker_host_path
from docker_endpoint import identity as docker_identity, is_docker, split as split_docker
from size_tree import json_array_items
import adb_endpoint
import kdeconnect_endpoint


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

    LISTING_TIMEOUT = 30  # seconds for the one-level listing that proves the source exists

    def is_dir(self):
        command = ['rclone', 'lsf', *self.source_flags(), self.rclone_path, '--max-depth', '1']
        try:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=self.LISTING_TIMEOUT, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f'Listing {self} did not finish within '
                               f'{self.LISTING_TIMEOUT} seconds; the remote is slow or '
                               'rate-limited. Rerun to resume.') from exc
        return result.returncode == 0

    def is_mount(self):
        return False

    def source_flags(self):
        """Backend flags every rclone read of this source needs; none by default."""
        return []

    def unsized_paths(self):
        """Inventory paths with no size and no checksum, so never verifiable."""
        return set()

    def omitted_summary(self):
        """Counts of paths left out at the source, for status; none by default."""
        return {}

    def inventory_error(self, detail):
        return f'Remote source inventory incomplete: {detail}'

    def admit(self, relative, size, modified, inventory):
        """Take one listed file; a repeated path is an error."""
        if relative in inventory:
            raise ValueError(f'Duplicate path in remote source inventory: {relative!r}')
        inventory[relative] = {'size': size, 'modified': modified}

    def finish_inventory(self, inventory):
        """Called once the whole listing is admitted; returns the final inventory."""
        return inventory

    def scan(self, inventory):
        """Stream ``rclone lsjson`` into ``admit``; any failure kills the listing."""
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(
                ['rclone', 'lsjson', '--recursive', '--links', *self.source_flags(),
                 self.rclone_path],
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
                    modified = item.get('ModTime')
                    if modified:
                        try:
                            modified = datetime.fromisoformat(
                                modified.replace('Z', '+00:00')).timestamp()
                        except ValueError:
                            modified = None
                    self.admit(relative, int(item.get('Size', 0)), modified, inventory)
            except BaseException:
                process.kill()
                process.wait()
                raise
            finally:
                process.stdout.close()
            if process.wait() != 0:
                errors.seek(0)
                detail = errors.read(2048).decode('utf-8', 'replace').strip()
                raise RuntimeError(self.inventory_error(detail))

    def save_inventory(self, state: Path, inventory):
        write_json(state / 'source-inventory.json', inventory)

    def load_inventory(self, state: Path | None = None):
        target = state / 'source-inventory.json' if state is not None else None
        if target is not None and target.exists():
            self.inventory = json.loads(target.read_text())
            self.inventory_loaded = True
            return self.inventory
        inventory = {}
        self.scan(inventory)
        inventory = self.finish_inventory(inventory)
        self.inventory = inventory
        self.inventory_loaded = True
        if state is not None:
            self.save_inventory(state, inventory)
        return inventory


def write_json(target: Path, value):
    temporary = target.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=True) + '\n')
    temporary.replace(target)


class GoogleDriveSource(RemoteSource):
    """A Google Drive folder read through rclone, with what Drive cannot copy named.

    Drive lists Google documents without a size and lets one folder hold several
    files of one name, so the listing is classified instead of trusted: regular
    files enter the inventory; documents (unless exported) and every copy of a
    repeated name are left out and saved beside it in ``source-omitted.json``
    with their reason.
    """

    # Unmeasured rclone behaviour (plan M-1 to M-4). Change it here and nowhere else.
    # Measured 2026-11-12: with rclone's shared client ID, Drive throttled a one-level
    # listing past 30 seconds in the middle of a run.
    LISTING_TIMEOUT = 180
    SKIP_SHORTCUTS = ['--drive-skip-shortcuts']  # M-4: hides shortcuts in lsjson and copy
    EXPORT_FORMATS = ['--drive-export-formats', 'docx,xlsx,pptx']  # for --drive-docs export

    @staticmethod
    def is_document(size):
        """M-1: rclone lists a Google document with a Size below zero."""
        return size < 0

    # M-2: two files of one name in one folder come back as repeated ``Path`` rows,
    # counted in ``admit``. M-3: the folder ID is read in locations.drive_folder_id.

    DOCUMENT = 'google document'
    DUPLICATE = 'duplicate name'
    DOCUMENT_REASON = 'google document, not copied'
    DOCS_MODES = ('skip', 'export')

    @staticmethod
    def duplicate_reason(files):
        return f'duplicate name in folder ({files} files)'

    def __init__(self, location: str, docs: str = 'skip'):
        super().__init__(location)
        if docs not in self.DOCS_MODES:
            raise ValueError(f'--drive-docs must be one of {", ".join(self.DOCS_MODES)}')
        self.docs = docs
        self.omitted: dict[str, dict] = {}

    @property
    def remote_name(self):
        return self.location.split(':', 1)[0]

    def source_flags(self):
        return [*self.SKIP_SHORTCUTS, *(self.EXPORT_FORMATS if self.docs == 'export' else [])]

    def folder_id(self):
        return drive_folder_id(self.location, self.SKIP_SHORTCUTS)

    def inventory_error(self, detail):
        message = super().inventory_error(detail)
        if 'invalid_grant' in detail or 'token' in detail.lower():
            message += f'\nSign in again with: rclone config reconnect {self.remote_name}:'
        return message

    def unsized_paths(self):
        return {path for path, record in self.inventory.items() if record.get('unsized')}

    def omitted_summary(self):
        summary = {}
        for entry in self.omitted.values():
            counts = summary.setdefault(entry['kind'], {'files': 0, 'names': 0})
            counts['files'] += entry['files']
            counts['names'] += 1
        return summary

    def admit(self, relative, size, modified, rows):
        # ``rows`` keeps [count, size, modified, bytes] per path until the whole
        # listing is known: only then can a repeated name be told apart.
        row = rows.get(relative)
        if row is None:
            rows[relative] = [1, size, modified, max(0, size)]
        else:
            row[0] += 1
            row[3] += max(0, size)

    def finish_inventory(self, rows):
        inventory, omitted = {}, {}
        for relative, (count, size, modified, total) in sorted(rows.items()):
            if count > 1:
                omitted[relative] = {'kind': self.DUPLICATE, 'files': count, 'size': total,
                                     'reason': self.duplicate_reason(count)}
            elif self.is_document(size):
                if self.docs == 'export':
                    inventory[relative] = {'size': 0, 'modified': modified, 'unsized': True}
                else:
                    omitted[relative] = {'kind': self.DOCUMENT, 'files': 1, 'size': None,
                                         'reason': self.DOCUMENT_REASON}
            else:
                inventory[relative] = {'size': size, 'modified': modified}
        self.omitted = omitted
        return inventory

    def save_inventory(self, state: Path, inventory):
        # Omitted list first: a cached inventory without it would hide the omissions.
        write_json(state / 'source-omitted.json', self.omitted)
        super().save_inventory(state, inventory)

    def load_inventory(self, state: Path | None = None):
        if state is not None and (state / 'source-inventory.json').exists():
            omitted = state / 'source-omitted.json'
            self.omitted = json.loads(omitted.read_text()) if omitted.exists() else {}
        return super().load_inventory(state)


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
        self.omitted = {}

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


class PhoneSource(RemoteSource):
    """A read-only folder on an Android phone, copied by ``adb_transport``.

    Subclasses name their transport, the job-binding key that pins the phone
    (``identity_key`` holding ``identity``), and ``fetch``, which copies one
    batch into a staging folder and returns the source SHA-256 of each file.
    """

    transport = ''
    identity_key = ''
    verified_claim = ''
    replug_text = 'Reconnect the original phone'
    reconnect_text = 'Reconnect the phone (erawan phone list)'
    bind_hint = ''

    @property
    def identity(self) -> str:
        raise NotImplementedError

    @property
    def requested_location(self) -> str:
        raise NotImplementedError

    def details(self) -> dict:
        return {}

    def status_fields(self, details) -> dict:
        return {}

    def verification(self, mode) -> str:
        """The verification level a run records; always a SHA-256 of every file."""
        return 'hash'

    def fetch(self, batch, staging, mode):
        raise NotImplementedError


class AdbSource(PhoneSource):
    """A folder on an Android phone over USB, cataloged and hashed on the phone.

    Read-only: nothing writes to or deletes from the phone. The serial is
    resolved once, when the source is opened; ``check`` re-resolves it before
    every batch, so ``adb://usb`` cannot silently switch to another phone.
    """

    transport = 'adb'
    identity_key = 'source_phone_serial'
    verified_claim = 'SHA-256 on the phone equals each copy'
    replug_text = 'Replug the original phone'
    bind_hint = 'adb://SERIAL/...'

    def __init__(self, location: str, serial: str | None = None, allow_managed=()):
        self.location = adb_endpoint.normalize(location)
        self.requested, self.path = adb_endpoint.split(self.location)
        # Coordinator-managed serials this job may use; exact serials from --allow-managed.
        self.allow_managed = tuple(allow_managed)
        self.serial = serial or adb_endpoint.resolve(self.location,
                                                     allow_managed=self.allow_managed)
        self.inventory = {}
        self.inventory_loaded = False
        self.omitted = {}
        self.model = None

    @property
    def name(self):
        return self.path.rstrip('/').rsplit('/', 1)[-1] or self.serial

    @property
    def rclone_path(self):
        raise ValueError('An Android phone source is copied over adb, not rclone')

    def check(self):
        """Stop when the phone is gone or another phone answers for the location."""
        adb_endpoint.resolve(self.location, expected=self.serial,
                             allow_managed=self.allow_managed)

    def is_dir(self):
        return adb_endpoint.is_dir(self.serial, self.path)

    def inventory_error(self, detail):
        return f'Phone source inventory incomplete: {detail}'

    def scan(self, inventory):
        for relative, record in sorted(adb_endpoint.catalog(self.serial, self.path).items()):
            self.admit(relative, record['size'], record['modified'], inventory)

    @property
    def identity(self):
        return self.serial

    @property
    def requested_location(self):
        return f'adb://{self.requested}'

    def details(self):
        return adb_endpoint.phone_details(self.serial)

    def status_fields(self, details):
        return {'phone_serial': self.serial, 'phone_model': details.get('model')}

    def fetch(self, batch, staging, mode):
        import adb_transport
        return adb_transport.fetch(self, batch, staging)


class KdeConnectSource(PhoneSource):
    """A folder on an Android phone over Wi-Fi, read through KDE Connect's SFTP mount.

    Read-only: files are only opened for reading. The phone's KDE Connect id is
    resolved when the source is opened, without needing the phone in reach;
    ``check`` re-resolves it and makes sure the mount is live before every
    batch, asking the daemon for a remount when the phone dropped off Wi-Fi.
    """

    transport = 'kdeconnect'
    identity_key = 'source_phone_id'
    verified_claim = ('SHA-256 of each copy equals the SHA-256 of the bytes read through '
                      'KDE Connect')
    replug_text = 'Bring the original phone back on KDE Connect'
    reconnect_text = 'Open KDE Connect on the phone, on the same Wi-Fi (erawan phone list),'
    bind_hint = 'kdeconnect://ID/...'

    def __init__(self, location: str, device_id: str | None = None):
        self.location = kdeconnect_endpoint.normalize(location)
        self.requested, self.path = kdeconnect_endpoint.split(self.location)
        self.device_id = device_id or kdeconnect_endpoint.resolve(self.location)
        self.mount_point = None
        self.inventory = {}
        self.inventory_loaded = False
        self.omitted = {}

    @property
    def name(self):
        return self.path.rstrip('/').rsplit('/', 1)[-1] or self.device_id

    @property
    def identity(self):
        return self.device_id

    @property
    def requested_location(self):
        return f'kdeconnect://{self.requested}'

    @property
    def rclone_path(self):
        raise ValueError('A KDE Connect phone source is read through its mount, not rclone')

    def root(self) -> Path:
        """The selected folder inside a live mount, mounting it when needed."""
        if not kdeconnect_endpoint.is_live(self.mount_point):
            self.mount_point = kdeconnect_endpoint.mount(self.device_id)
        return kdeconnect_endpoint.local_path(self.mount_point, self.path)

    def remount(self) -> Path:
        self.mount_point = None
        return self.root()

    def check(self):
        """Stop when another phone answers for the name; remount a dropped mount."""
        kdeconnect_endpoint.resolve(self.location, expected=self.device_id)
        self.root()

    def is_dir(self):
        return self.root().is_dir()

    def inventory_error(self, detail):
        return f'Phone source inventory incomplete: {detail}'

    def scan(self, inventory):
        for relative, record in sorted(kdeconnect_endpoint.catalog(self.root()).items()):
            self.admit(relative, record['size'], record['modified'], inventory)

    def details(self):
        try:
            info = kdeconnect_endpoint.device_info(self.device_id)
        except (RuntimeError, ValueError):
            return {}
        return {'model': info['name'], 'reachable': info['reachable']}

    def status_fields(self, details):
        return {'phone_id': self.device_id, 'phone_model': details.get('model'),
                'phone_mount': self.mount_point}

    def verification(self, mode):
        return 'content' if mode == 'content' else 'hash'

    def fetch(self, batch, staging, mode):
        import kdeconnect_transport
        return kdeconnect_transport.fetch(self, batch, staging, mode)


def saved_allow_managed(state) -> tuple[str, ...]:
    """The serials a job's options.json lets through although the coordinator lists them."""
    try:
        saved = json.loads((Path(state) / 'options.json').read_text()).get('allow_managed')
    except (OSError, ValueError, AttributeError):
        return ()
    return tuple(item for item in saved if isinstance(item, str)) if isinstance(saved, list) else ()


def source_from_location(location, drive_docs=None, allow_managed=()):
    if adb_endpoint.is_adb(location):
        return AdbSource(str(location), allow_managed=allow_managed)
    if kdeconnect_endpoint.is_kdeconnect(location):
        return KdeConnectSource(str(location))
    if is_docker(location):
        return DockerSource(str(location))
    if is_remote(location):
        if backend_type(location) == 'drive':
            return GoogleDriveSource(str(location), drive_docs or 'skip')
        return RemoteSource(str(location))
    return Path(location).expanduser().resolve()
