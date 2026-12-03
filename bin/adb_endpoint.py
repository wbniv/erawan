"""Android phones over USB, reached through the user's own adb server.

A location is ``adb://SERIAL/absolute/path``, or ``adb://usb/absolute/path`` for
the only phone ready on USB. Erawan never runs ``adb connect``, never starts a
Wi-Fi connection, and always addresses one phone with ``-s SERIAL`` after
checking that the serial is a USB transport. A server Erawan starts has mDNS
discovery and auto-connect switched off, so it cannot reach a phone that
another adb server (such as a device coordinator's) holds over Wi-Fi.

A phone the device coordinator manages is hands-off: its device list is read
through the coordinator's own CLI (read-only), a phone is matched by serial, and
Erawan opens no adb connection to it. A job may name one such serial with
``--allow-managed SERIAL`` (saved in options.json); ``resolve`` then lets that
exact serial through, while ``phone list`` keeps showing it as managed.

The phone is a read-only source: nothing here writes to or deletes from it.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import tempfile
import time


ADB = re.compile(r'^adb://([A-Za-z0-9][A-Za-z0-9._-]*)(/.*)$', re.DOTALL)
USB = 'usb'  # the host part that means "the only phone ready on USB"
PRIMARY = '/storage/emulated/0'
# Spellings of the primary shared storage. /sdcard is a symlink that toybox
# find does not follow, so every alias is rewritten to the real directory.
ALIASES = ('/sdcard', '/storage/self/primary')
ENV_BINARY = 'ERAWAN_ADB'
ENV_COORDINATOR = 'ERAWAN_COORDINATOR_CLI'  # empty switches the lookup off
COORDINATOR_CLI = '/opt/wf-device-coordinator/bin/chromecast'
COORDINATOR_TIMEOUT = 15  # seconds; the real CLI needs about 3 s to start
COORDINATOR_TTL = 60  # seconds a lookup, or its failure, is reused
SYSFS = Path('/sys/bus/usb/devices')
DEVICE_KEYS = ('usb', 'product', 'model', 'device', 'transport_id')
COMMAND_LIMIT = 30_000  # bytes of file names per adb shell command
TAR_LIMIT = 8 * 1024 * 1024  # files below this travel in one tar stream per batch


class PhoneEndpointChanged(RuntimeError):
    """The phone behind a bound location is no longer the phone the job started with."""


class PhoneUnavailable(RuntimeError):
    """The phone is not ready on USB right now; the job can resume once it is."""


class PhoneManaged(RuntimeError):
    """The device coordinator manages this phone, so Erawan never connects to it."""


def is_adb(value) -> bool:
    return str(value).startswith('adb://')


def split(value) -> tuple[str, str]:
    text = str(value)
    match = ADB.fullmatch(text)
    if not match:
        raise ValueError('Android phone location must be adb://SERIAL/absolute/path '
                         'or adb://usb/absolute/path')
    serial, path = match.groups()
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise ValueError('Android phone location cannot contain control characters')
    if '//' in path or any(part in ('.', '..') for part in path.split('/')):
        raise ValueError('Android phone location cannot contain empty, . or .. path components')
    return serial, canonical(path.rstrip('/') or '/')


def canonical(path: str) -> str:
    """Rewrite /sdcard and /storage/self/primary to /storage/emulated/0."""
    for alias in ALIASES:
        if path == alias or path.startswith(alias + '/'):
            return PRIMARY + path[len(alias):]
    return path


def normalize(value) -> str:
    serial, path = split(value)
    return f'adb://{serial}{path}'


def join(value, child: str) -> str:
    if not child or '/' in child or child in ('.', '..') or any(ord(c) < 32 for c in child):
        raise ValueError('Unsafe Android phone child path')
    return normalize(value).rstrip('/') + '/' + child


def parent(value, root=None) -> str:
    current = normalize(value)
    if current == root:
        return current
    serial, path = split(current)
    result = f'adb://{serial}' + (str(PurePosixPath(path).parent) if path != '/' else '/')
    if root is not None and result != root and not result.startswith(root.rstrip('/') + '/'):
        return root
    return result


def bound(value, serial: str) -> str:
    """The same location addressed to one serial instead of ``usb``."""
    _, path = split(value)
    return f'adb://{serial}{path}'


# ── adb process layer ────────────────────────────────────────────────────────

def binary() -> str:
    """The adb client: $ERAWAN_ADB when set, otherwise adb on PATH."""
    override = os.environ.get(ENV_BINARY)
    if override:
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            raise RuntimeError(f'{ENV_BINARY}={override} is not an executable file')
        return override
    found = shutil.which('adb')
    if not found:
        raise RuntimeError('adb not found on PATH: install Android platform-tools '
                           f'(for example apt install adb) or set {ENV_BINARY}')
    return found


def environment() -> dict:
    """adb's environment: no default serial, and no Wi-Fi discovery if a server starts."""
    env = dict(os.environ)
    env.pop('ANDROID_SERIAL', None)
    env['ADB_MDNS'] = '0'
    env['ADB_MDNS_AUTO_CONNECT'] = '0'
    return env


def run(args, *, serial=None, timeout=60, check=True):
    argv = [binary(), *(['-s', serial] if serial else []), *args]
    try:
        result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=timeout, env=environment(), check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f'adb {args[0]} did not finish within {timeout} seconds') from exc
    except OSError as exc:
        raise RuntimeError(f'Cannot run adb: {exc}') from exc
    if check and result.returncode:
        detail = result.stderr.decode('utf-8', 'replace').strip()[-300:]
        raise RuntimeError(f'adb {args[0]} failed: {detail or "exit " + str(result.returncode)}')
    return result


def shell(serial, command, *, timeout=60, check=True) -> bytes:
    """Run one sh command on the phone and return its raw standard output."""
    return run(['shell', command], serial=serial, timeout=timeout, check=check).stdout


# ── the device coordinator's list (read-only) ───────────────────────────────

_COORDINATOR: dict[str, tuple[float, dict]] = {}


def coordinator_lookup() -> dict:
    """The serials the device coordinator manages, read through its CLI.

    Runs ``CLI devices`` with WF_CC_JSON=true, which only asks the coordinator
    for its device records. Returns ``{'cli': path or None, 'devices': {serial:
    record}, 'problem': text or None}``. A missing CLI is no problem (most
    machines have no coordinator); a CLI that fails or hangs gives a problem and
    no devices. The result, failures included, is reused for COORDINATOR_TTL.
    """
    cli = os.environ.get(ENV_COORDINATOR, COORDINATOR_CLI)
    cached = _COORDINATOR.get(cli)
    if cached and time.monotonic() - cached[0] < COORDINATOR_TTL:
        return cached[1]
    found = {'cli': None, 'devices': {}, 'problem': None}
    if cli and os.path.isfile(cli) and os.access(cli, os.X_OK):
        found['cli'] = cli
        try:
            result = subprocess.run([cli, 'devices'], stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=COORDINATOR_TIMEOUT,
                                    env={**os.environ, 'WF_CC_JSON': 'true'}, check=False)
            if result.returncode:
                detail = result.stderr.decode('utf-8', 'replace').strip()[-200:]
                found['problem'] = f'exit {result.returncode}: {detail}' if detail \
                    else f'exit {result.returncode}'
            else:
                records = json.loads(result.stdout)
                found['devices'] = {record['serial']: record for record in records
                                    if isinstance(record, dict) and record.get('serial')}
        except subprocess.TimeoutExpired:
            found['problem'] = f'no answer within {COORDINATOR_TIMEOUT} seconds'
        except (OSError, ValueError, TypeError) as exc:
            found['problem'] = f'unreadable answer ({type(exc).__name__}: {exc})'
    _COORDINATOR[cli] = (time.monotonic(), found)
    return found


def coordinator_label(record: dict) -> str:
    """How the coordinator names a device: its id, which is what its own CLI takes."""
    return record.get('id') or record.get('name') or record.get('model') or 'device'


def parse_devices(text: str) -> list[dict]:
    """Rows of ``adb devices -l``; the state may contain spaces ("no permissions")."""
    rows = []
    for line in text.splitlines():
        if not line.strip() or line.startswith(('List of devices', '*', 'adb ')):
            continue
        tokens = line.split()
        serial, rest = tokens[0], tokens[1:]
        fields, state_words = {}, []
        for token in rest:
            key, _, value = token.partition(':')
            if key in DEVICE_KEYS and value:
                fields[key] = value
            elif not fields:
                state_words.append(token)
        state = ' '.join(state_words)
        if state.startswith('no permissions'):
            state = 'no permissions'
        rows.append({'serial': serial, 'state': state, 'usb': fields.get('usb'),
                     'model': fields.get('model', '').replace('_', ' ') or None,
                     'product': fields.get('product'), 'device': fields.get('device'),
                     'transport_id': fields.get('transport_id')})
    return rows


def devices() -> list[dict]:
    return parse_devices(run(['devices', '-l'], timeout=30).stdout.decode('utf-8', 'replace'))


def _read(path: Path) -> str:
    try:
        return path.read_text(errors='replace').strip()
    except OSError:
        return ''


def usb_phones(root: Path | None = None) -> list[dict]:
    """USB devices offering adb or MTP, read from sysfs; nothing is opened or claimed."""
    root = SYSFS if root is None else root
    found = []
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return found
    for entry in entries:
        if ':' in entry.name or not (entry / 'idVendor').exists():
            continue
        adb = mtp = False
        for interface in sorted(entry.glob(entry.name + ':*')):
            klass = _read(interface / 'bInterfaceClass').lower()
            sub = _read(interface / 'bInterfaceSubClass').lower()
            protocol = _read(interface / 'bInterfaceProtocol').lower()
            label = _read(interface / 'interface')
            if klass == 'ff' and sub == '42' and protocol == '01':
                adb = True
            elif 'MTP' in label.upper():
                mtp = True
        if adb or mtp:
            found.append({'port': entry.name, 'serial': _read(entry / 'serial') or None,
                          'usb_id': f"{_read(entry / 'idVendor')}:{_read(entry / 'idProduct')}",
                          'name': _read(entry / 'product') or None,
                          'adb': adb, 'mtp': mtp})
    return found


STATES = {'device': 'ready', 'unauthorized': 'unauthorized', 'authorizing': 'unauthorized',
          'offline': 'offline', 'no permissions': 'no-permissions'}


def phones(*, details=True, sysfs: Path | None = None) -> list[dict]:
    """Every phone the user's adb server or the USB bus can see, with its state."""
    listed = devices()
    usb = usb_phones(sysfs)
    managed = coordinator_lookup()['devices']
    by_port = {item['port']: item for item in usb}
    by_serial = {item['serial']: item for item in usb if item['serial']}
    result, matched = [], set()
    for row in listed:
        bus = by_port.get(row['usb']) if row['usb'] else None
        if bus is None and row['usb']:
            bus = by_serial.get(row['serial'])
        if bus is not None:
            matched.add(bus['port'])
        phone = {'state': STATES.get(row['state'], row['state'] or 'unknown'),
                 'serial': row['serial'], 'transport': 'usb' if row['usb'] else 'wifi',
                 'port': row['usb'], 'usb_id': bus['usb_id'] if bus else None,
                 'model': row['model'] or (bus['name'] if bus else None)}
        if not row['usb']:
            phone['state'] = 'wifi'
        if row['serial'] in managed:
            phone.update(state='managed', coordinator_id=coordinator_label(managed[row['serial']]))
        if phone['state'] == 'ready' and details:
            phone.update(phone_details(row['serial']))
        result.append(phone)
    for bus in usb:
        if bus['port'] in matched:
            continue
        entry = {'state': 'busy' if bus['adb'] else 'mtp-only',
                 'serial': bus['serial'], 'transport': 'usb', 'port': bus['port'],
                 'usb_id': bus['usb_id'], 'model': bus['name']}
        if bus['serial'] in managed:
            entry.update(state='managed', coordinator_id=coordinator_label(managed[bus['serial']]))
        result.append(entry)
    order = {'ready': 0, 'unauthorized': 1, 'no-permissions': 2, 'offline': 3,
             'mtp-only': 4, 'busy': 5, 'wifi': 6, 'managed': 7}
    result.sort(key=lambda phone: (order.get(phone['state'], 9), phone['port'] or '',
                                   phone['serial'] or ''))
    return result


def phone_details(serial: str) -> dict:
    """Android version and shared-storage space; best effort, never fatal."""
    try:
        text = shell(serial, 'getprop ro.build.version.release; getprop ro.build.version.sdk; '
                             'getprop ro.product.model; df -k ' + PRIMARY, timeout=15,
                     check=False).decode('utf-8', 'replace').splitlines()
    except RuntimeError:
        return {}
    info = {}
    if len(text) >= 3:
        info.update(android=text[0].strip() or None, sdk=text[1].strip() or None,
                    model=text[2].strip() or None)
    for line in text[3:]:
        columns = line.split()
        if len(columns) >= 4 and columns[1].isdigit() and columns[3].isdigit():
            info.update(total_bytes=int(columns[1]) * 1024, free_bytes=int(columns[3]) * 1024)
    return {key: value for key, value in info.items() if value is not None}


def managed_message(serial: str, record: dict) -> str:
    return (f'Phone {serial} is managed by the device coordinator '
            f'({coordinator_label(record)}); the tools stay separate, so Erawan never '
            'connects to it. Use another phone, or for a backup job name this one with '
            f'--allow-managed {serial}.')


def parse_allow_managed(values) -> tuple[list[str], bool]:
    """The serials of ``--allow-managed`` flags, and whether ``off`` was given.

    One exact serial per flag. ``off`` removes the saved list and stands alone.
    No wildcard, no ``usb`` alias, no ``all``: a job names the phone it overrides.
    """
    serials, off = [], False
    for value in values or ():
        text = str(value)
        if text.strip().lower() == 'off':
            off = True
        elif (not text or any(char.isspace() or ord(char) < 32 or ord(char) == 127
                              for char in text)
              or '/' in text or any(char in text for char in '*?[]')
              or text.lower() in (USB, 'all')):
            raise ValueError(f'--allow-managed {text!r} is not an adb serial; give one exact '
                             'serial from erawan phone list (no wildcard, no usb, no all)')
        elif text not in serials:
            serials.append(text)
    if off and serials:
        raise ValueError('--allow-managed off removes the saved serials and cannot be '
                         'combined with a serial')
    return serials, off


def resolve(location, *, expected: str | None = None, allow_managed=()) -> str:
    """The serial behind a location; it must be ready on USB.

    ``expected`` is the serial a job is bound to. When ``adb://usb`` now
    resolves to another phone, PhoneEndpointChanged stops the job.
    ``allow_managed`` lists coordinator-managed serials this job may use anyway
    (exact match only).
    """
    serial, _ = split(location)
    managed = {key: record for key, record in coordinator_lookup()['devices'].items()
               if key not in allow_managed}
    if serial in managed:
        raise PhoneManaged(managed_message(serial, managed[serial]))
    listed = devices()
    if serial == USB:
        ready = [row for row in listed if row['usb'] and row['state'] == 'device']
        held = [row for row in ready if row['serial'] in managed]
        ready = [row for row in ready if row['serial'] not in managed]
        if not ready and held:
            raise PhoneManaged(managed_message(held[0]['serial'], managed[held[0]['serial']]))
        if not ready:
            raise PhoneUnavailable('No Android phone is ready on USB; run erawan phone list')
        if len(ready) > 1:
            names = ', '.join(row['serial'] for row in ready)
            raise ValueError(f'Several phones are ready on USB ({names}); '
                             'use adb://SERIAL/... to choose one')
        found = ready[0]
    else:
        rows = [row for row in listed if row['serial'] == serial]
        if not rows:
            raise PhoneUnavailable(f'Phone {serial} is not attached; run erawan phone list')
        found = rows[0]
        if not found['usb']:
            raise PhoneUnavailable(f'Phone {serial} is connected over Wi-Fi; Erawan copies '
                                   'from phones over USB only')
        if found['state'] != 'device':
            raise PhoneUnavailable(f"Phone {serial} is {STATES.get(found['state'], found['state'])}; "
                                   'run erawan phone list')
    if expected is not None and found['serial'] != expected:
        raise PhoneEndpointChanged(
            f'the phone behind adb://{serial} changed.\n'
            f'  started with  {expected}\n'
            f"  now attached  {found['serial']}  {found['model'] or ''}".rstrip())
    return found['serial']


# ── reading the phone ────────────────────────────────────────────────────────

_FIND_MODE: dict[str, str] = {}


def find_mode(serial: str) -> str:
    """'printf' when toybox find has -printf, else 'stat' (older or OEM builds)."""
    if serial not in _FIND_MODE:
        probe = shell(serial, "find / -maxdepth 0 -printf '%s\\t%T@\\t%p\\0'",
                      timeout=15, check=False)
        _FIND_MODE[serial] = ('printf' if re.fullmatch(rb'\d+\t\d+(\.\d+)?\t/\0', probe)
                              else 'stat')
    return _FIND_MODE[serial]


def is_dir(serial: str, path: str) -> bool:
    return shell(serial, f'[ -d {shlex.quote(path)} ] && echo dir', timeout=15,
                 check=False).strip() == b'dir'


def _relative(root: str, path: str) -> str:
    prefix = root.rstrip('/') + '/'
    if not path.startswith(prefix):
        raise ValueError(f'Phone listing left the selected folder: {path!r}')
    relative = path[len(prefix):]
    if (not relative or '\x00' in relative or '\n' in relative or
            any(part in ('', '.', '..') for part in relative.split('/'))):
        raise ValueError(f'Unsafe path in phone listing: {relative!r}')
    return relative


def catalog(serial: str, root: str, *, timeout=600) -> dict[str, dict]:
    """Every regular file below ``root``: relative path -> size and mtime, in one pass."""
    quoted = shlex.quote(root)
    if not is_dir(serial, root):
        raise ValueError(f'Not a folder on the phone: {root}')
    special = shell(serial, f'find {quoted} ! -type f ! -type d', timeout=timeout)
    if special.strip():
        first = special.decode('utf-8', 'replace').splitlines()[0]
        raise ValueError(f'Unsupported special file or link on the phone: {first}')
    inventory = {}
    if find_mode(serial) == 'printf':
        raw = shell(serial, f"find {quoted} -type f -printf '%s\\t%T@\\t%p\\0'", timeout=timeout)
        records = [item for item in raw.split(b'\0') if item]
    else:
        raw = shell(serial, f"find {quoted} -type f -exec stat -c '%s\t%Y\t%n' {{}} +",
                    timeout=timeout)
        records = [item for item in raw.split(b'\n') if item]
    for record in records:
        try:
            size, modified, path = record.decode('utf-8').split('\t', 2)
            size, modified = int(size), float(modified)
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError(f'Unreadable phone listing line: {record[:120]!r}') from exc
        relative = _relative(root, path)
        if relative in inventory:
            raise ValueError(f'Duplicate path in phone listing: {relative!r}')
        inventory[relative] = {'size': size, 'modified': modified}
    return inventory


def list_dir(serial: str, path: str) -> list[dict]:
    """One folder's children for the browser: name, kind, size, mtime."""
    quoted = shlex.quote(path)
    if find_mode(serial) == 'printf':
        raw = shell(serial, f"find {quoted} -mindepth 1 -maxdepth 1 -printf '%y\\t%s\\t%T@\\t%p\\0'")
        records = [item.decode('utf-8', 'replace').split('\t', 3)
                   for item in raw.split(b'\0') if item]
    else:
        raw = shell(serial, f"find {quoted} -mindepth 1 -maxdepth 1 -exec stat -c "
                            f"'%F\t%s\t%Y\t%n' {{}} +")
        records = [item.decode('utf-8', 'replace').split('\t', 3)
                   for item in raw.split(b'\n') if item]
    entries = []
    for kind, size, modified, child in (record for record in records if len(record) == 4):
        directory = kind in ('d', 'directory')
        entries.append({'name': child.rsplit('/', 1)[-1], 'directory': directory,
                        'kind': 'directory' if directory else
                                'file' if kind in ('f', 'regular file', 'regular empty file')
                                else 'symlink' if kind in ('l', 'symbolic link') else 'special',
                        'size': None if directory else int(size or 0),
                        'modified': float(modified or 0)})
    return entries


def _groups(names, limit=COMMAND_LIMIT):
    group, used = [], 0
    for name in names:
        cost = len(shlex.quote(name)) + 1
        if group and used + cost > limit:
            yield group
            group, used = [], 0
        group.append(name)
        used += cost
    if group:
        yield group


def sha256(serial: str, root: str, relatives, *, total_bytes=0) -> dict[str, str]:
    """SHA-256 of each file, computed on the phone by toybox sha256sum."""
    relatives = list(relatives)
    timeout = 120 + total_bytes // (20 * 1024 * 1024)
    result = {}
    for group in _groups(relatives):
        command = (f'cd {shlex.quote(root)} && sha256sum -- ' +
                   ' '.join(shlex.quote(name) for name in group))
        lines = shell(serial, command, timeout=timeout).decode('utf-8', 'replace').splitlines()
        if len(lines) != len(group):
            raise RuntimeError(f'Phone hashed {len(lines)} of {len(group)} files')
        for name, line in zip(group, lines):
            digest = line[1:65] if line.startswith('\\') else line[:64]
            if not re.fullmatch(r'[0-9a-f]{64}', digest) or (
                    not line.startswith('\\') and line[66:] != name):
                raise RuntimeError(f'Unexpected sha256sum line from the phone: {line[:120]!r}')
            result[name] = digest
    return result


def local_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def pull(serial: str, remote: str, local: Path, *, size=0):
    """``adb pull -a``: one file, keeping its timestamp and mode."""
    local.parent.mkdir(parents=True, exist_ok=True)
    run(['pull', '-a', remote, str(local)], serial=serial,
        timeout=120 + size // (5 * 1024 * 1024))


def pull_tar(serial: str, root: str, relatives, staging: Path, *, total_bytes=0):
    """Stream many small files in one ``tar -c`` on the phone, unpacked under ``staging``."""
    staging.mkdir(parents=True, exist_ok=True)
    timeout = 120 + total_bytes // (5 * 1024 * 1024)
    for group in _groups(list(relatives)):
        command = (f'cd {shlex.quote(root)} && tar -cf - -- ' +
                   ' '.join(shlex.quote(name) for name in group))
        with tempfile.TemporaryFile() as errors:
            producer = subprocess.Popen([binary(), '-s', serial, 'exec-out', command],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=errors, env=environment())
            consumer = subprocess.Popen(['tar', '-xf', '-', '-C', str(staging),
                                         '--no-same-owner', '--delay-directory-restore'],
                                        stdin=producer.stdout, stdout=subprocess.DEVNULL,
                                        stderr=errors)
            producer.stdout.close()
            try:
                consumer_code = consumer.wait(timeout=timeout)
                producer_code = producer.wait(timeout=30)
            except subprocess.TimeoutExpired as exc:
                producer.kill()
                consumer.kill()
                raise RuntimeError(f'Phone tar stream did not finish within {timeout} '
                                   'seconds') from exc
            if consumer_code or producer_code:
                errors.seek(0)
                detail = errors.read(600).decode('utf-8', 'replace').strip()
                raise RuntimeError(f'Phone tar stream failed: {detail or "no detail"}')
