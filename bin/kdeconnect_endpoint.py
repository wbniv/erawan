"""Android phones over Wi-Fi, read through KDE Connect's SFTP mount.

A location is ``kdeconnect://DEVICE/absolute/path``, where DEVICE is the phone's
KDE Connect id or its name (``kdeconnect://Pixel 8 Pro/storage/emulated/0/DCIM``).
The phone needs only the KDE Connect app, paired with this computer, and no
developer options.

Erawan talks to the user's own KDE Connect daemon (``kdeconnectd``) over the
session D-Bus, through systemd's ``busctl`` with ``--auto-start=no``, so it
never starts the daemon. It asks the daemon to mount the phone
(``/modules/kdeconnect/devices/ID/sftp``: ``mountAndWait``, ``mountPoint``) and
reads the files through that sshfs mount. It never unpairs, pairs, shares,
enables plugins or changes daemon settings, and nothing here writes to or
deletes from the phone: files are only opened for reading.

The phone's SFTP server offers no shell, so the phone cannot hash its own files.
Copies are verified by hashing the bytes read through the mount while copying,
then re-reading the copy: see ``kdeconnect_transport``.

ERAWAN_BUSCTL names the busctl client; empty switches KDE Connect off.
"""

from __future__ import annotations

import contextvars
import errno
import ipaddress
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import select
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import time

from adb_endpoint import PhoneEndpointChanged, PhoneUnavailable, canonical

KDECONNECT = re.compile(r'^kdeconnect://([^/]+)(/.*)$', re.DOTALL)
SCHEME = 'kdeconnect://'
ENV_BINARY = 'ERAWAN_BUSCTL'
SERVICE = 'org.kde.kdeconnect'
DAEMON = '/modules/kdeconnect'
DAEMON_INTERFACE = 'org.kde.kdeconnect.daemon'
DEVICE_INTERFACE = 'org.kde.kdeconnect.device'
SFTP_INTERFACE = 'org.kde.kdeconnect.device.sftp'
SFTP_PLUGIN = 'kdeconnect_sftp'
# Methods Erawan may call; anything else (pairing, sharing, plugin switches) is
# never sent. Tests check every call against this list.
READ_METHODS = ('deviceNames', 'hasPlugin', 'isMounted', 'mountPoint', 'getMountError')
MOUNT_METHODS = ('mountAndWait', 'unmount')
MOUNTINFO = Path('/proc/self/mountinfo')
PORT = 1716  # KDE Connect's own port (TCP and UDP); the range is 1714-1764
PORTS = '1714–1764'
MOUNT_TIMEOUT = 60  # seconds busctl waits for mountAndWait
CALL_TIMEOUT = 15
PROBE_DEADLINE = 1.0  # seconds; a failure guard only, never the success path
# A stat of the mount root: answered from the kernel's or sshfs's cache in
# microseconds, or by one SFTP round trip over Wi-Fi. A root that has not answered
# in 5 s is treated as not live. On a half-dead sshfs that stat would otherwise wait
# until sshfs gives up: KDE Connect starts it with ServerAliveInterval=30, so about
# 90 s (seen as phone list running past 60 s in the plan's step 18).
STAT_TIMEOUT = 5.0
# The whole KDE Connect check in phone list. A healthy listing takes about 1 s;
# 10 s leaves room for one stalled mount (5 s) and one firewall probe (2 s) and is
# the usual limit for keeping a person's attention on a command that is working.
DOCTOR_DEADLINE = 10.0
OTHER_TYPES = ('desktop', 'laptop', 'tv')  # paired devices that are not phones or tablets


class KdeConnectMissing(RuntimeError):
    """The KDE Connect daemon is not on the session bus (Erawan never starts it)."""


class DoctorDeadline(Exception):
    """The phone doctor's time ran out. Raised only while ``phones()`` runs, and
    not a RuntimeError, so no per-call handler swallows it."""


# The monotonic time the current phones() call must finish by; None elsewhere, so
# mount() and backup jobs keep their own per-call timeouts.
_deadline: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    'kdeconnect_doctor_deadline', default=None)


def _within(limit: float) -> float:
    """``limit`` seconds, cut to what is left of the doctor's deadline when one is set."""
    end = _deadline.get()
    if end is None:
        return limit
    left = end - time.monotonic()
    if left <= 0:
        raise DoctorDeadline
    return min(limit, left)


def _span(seconds: float) -> str:
    """A busctl --timeout value: whole seconds as given, else milliseconds rounded up."""
    if float(seconds).is_integer():
        return str(int(seconds))
    return f'{max(1, math.ceil(seconds * 1000))}ms'


def is_kdeconnect(value) -> bool:
    return str(value).startswith(SCHEME)


def split(value) -> tuple[str, str]:
    text = str(value)
    match = KDECONNECT.fullmatch(text)
    if not match:
        raise ValueError('KDE Connect location must be kdeconnect://DEVICE/absolute/path, '
                         'with DEVICE the phone\'s KDE Connect name or id')
    device, path = match.groups()
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise ValueError('KDE Connect location cannot contain control characters')
    if device != device.strip():
        raise ValueError('KDE Connect device name cannot start or end with a space')
    if '//' in path or any(part in ('.', '..') for part in path.split('/')):
        raise ValueError('KDE Connect location cannot contain empty, . or .. path components')
    return device, canonical(path.rstrip('/') or '/')


def normalize(value) -> str:
    device, path = split(value)
    return f'{SCHEME}{device}{path}'


def join(value, child: str) -> str:
    if not child or '/' in child or child in ('.', '..') or any(ord(c) < 32 for c in child):
        raise ValueError('Unsafe KDE Connect child path')
    return normalize(value).rstrip('/') + '/' + child


def parent(value, root=None) -> str:
    current = normalize(value)
    if current == root:
        return current
    device, path = split(current)
    result = f'{SCHEME}{device}' + (str(PurePosixPath(path).parent) if path != '/' else '/')
    if root is not None and result != root and not result.startswith(root.rstrip('/') + '/'):
        return root
    return result


def bound(value, device_id: str) -> str:
    """The same location addressed to the phone's id instead of its name."""
    _, path = split(value)
    return f'{SCHEME}{device_id}{path}'


# ── D-Bus through busctl ─────────────────────────────────────────────────────

def binary() -> str | None:
    """busctl: $ERAWAN_BUSCTL when set (empty switches KDE Connect off), else PATH."""
    override = os.environ.get(ENV_BINARY)
    if override is not None:
        if not override:
            return None
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            raise RuntimeError(f'{ENV_BINARY}={override} is not an executable file')
        return override
    found = shutil.which('busctl')
    if not found:
        raise RuntimeError('busctl not found on PATH: Erawan reaches KDE Connect over D-Bus '
                           f'with systemd\'s busctl, or set {ENV_BINARY}')
    return found


def _bus(args, *, timeout=None) -> list:
    """Run busctl. ``timeout`` defaults to CALL_TIMEOUT; inside ``phones()`` both
    busctl's own timeout and the wait for it are cut to the doctor's deadline."""
    client = binary()
    if client is None:
        raise RuntimeError(f'KDE Connect is switched off ({ENV_BINARY} is empty)')
    timeout = CALL_TIMEOUT if timeout is None else timeout
    wait = _within(timeout + 5)
    timeout = min(timeout, wait)
    argv = [client, '--user', '--auto-start=no', '--json=short', f'--timeout={_span(timeout)}',
            *args]
    try:
        result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=wait, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f'KDE Connect did not answer {args[3]} within {timeout:g} '
                           'seconds') from exc
    except OSError as exc:
        raise RuntimeError(f'Cannot run busctl: {exc}') from exc
    if result.returncode:
        detail = result.stderr.decode('utf-8', 'replace').strip()[-300:]
        if re.search(r'does not exist|was not provided by any|ServiceUnknown', detail):
            raise KdeConnectMissing('The KDE Connect daemon is not running on this computer; '
                                    'start KDE Connect (Erawan never starts it)')
        raise RuntimeError(f'KDE Connect {args[3]} failed: '
                           f'{detail or "exit " + str(result.returncode)}')
    try:
        return [json.loads(line) for line in result.stdout.decode('utf-8').splitlines()
                if line.strip()]
    except ValueError as exc:
        raise RuntimeError(f'Unreadable answer from busctl for {args[3]}') from exc


def call(path, interface, method, signature='', *values, timeout=None):
    """One method call; returns the out-arguments as a list."""
    if method not in READ_METHODS + MOUNT_METHODS:
        raise ValueError(f'Erawan never calls KDE Connect {method}')
    args = ['call', SERVICE, path, interface, method]
    if signature:
        args += [signature, *values]
    answer = _bus(args, timeout=timeout)
    return answer[0].get('data', []) if answer else []


def properties(path, interface, *names) -> dict:
    answer = _bus(['get-property', SERVICE, path, interface, *names])
    if len(answer) != len(names):
        raise RuntimeError(f'KDE Connect returned {len(answer)} of {len(names)} properties')
    return {name: item.get('data') for name, item in zip(names, answer)}


def device_path(device_id: str) -> str:
    if not re.fullmatch(r'[A-Za-z0-9_]+', device_id):
        raise ValueError(f'Unexpected KDE Connect device id: {device_id!r}')
    return f'{DAEMON}/devices/{device_id}'


def _flag(text) -> str:
    return 'true' if text else 'false'


def device_names(*, reachable_only=False, paired_only=True) -> dict[str, str]:
    data = call(DAEMON, DAEMON_INTERFACE, 'deviceNames', 'bb',
                _flag(reachable_only), _flag(paired_only))
    names = data[0] if data else {}
    return {key: value for key, value in names.items() if isinstance(value, str)}


def device_info(device_id: str) -> dict:
    """Name, type, pairing and reachability of one device, as the daemon reports them."""
    info = properties(device_path(device_id), DEVICE_INTERFACE,
                      'name', 'type', 'isPaired', 'isReachable')
    return {'id': device_id, 'name': info['name'], 'type': info['type'],
            'paired': bool(info['isPaired']), 'reachable': bool(info['isReachable'])}


def has_sftp(device_id: str) -> bool:
    data = call(device_path(device_id), DEVICE_INTERFACE, 'hasPlugin', 's', SFTP_PLUGIN)
    return bool(data and data[0])


def sftp(device_id: str, method: str, *, timeout=None):
    data = call(device_path(device_id) + '/sftp', SFTP_INTERFACE, method, timeout=timeout)
    return data[0] if data else None


# ── the kernel's mount table ─────────────────────────────────────────────────

def _unescape(field: str) -> str:
    return re.sub(r'\\([0-7]{3})', lambda match: chr(int(match.group(1), 8)), field)


def mount_entry(mount_point) -> dict | None:
    """The mount table row for ``mount_point``: fstype, source and the phone's address."""
    try:
        lines = MOUNTINFO.read_text(errors='replace').splitlines()
    except OSError:
        return None
    target = str(mount_point)
    for line in lines:
        head, separator, tail = line.partition(' - ')
        fields = head.split()
        if not separator or len(fields) < 5 or _unescape(fields[4]) != target:
            continue
        rest = tail.split()
        fstype, source = (rest + ['', ''])[:2]
        source = _unescape(source)
        address = None
        match = re.fullmatch(r'[^@]+@(?:\[([^\]]+)\]|([^:\[\]]+)):.*', source)
        if match:
            try:
                address = str(ipaddress.ip_address(match.group(1) or match.group(2)))
            except ValueError:
                address = None
        return {'fstype': fstype, 'source': source, 'address': address}
    return None


# The stat of a mount root runs as this child: exit 0 for a directory, 3 for anything
# else, 1 when stat fails. -I -S: no user site, no environment, nothing imported
# beyond what the stat needs. Tests replace the command with a stand-in.
STAT_COMMAND = (sys.executable, '-I', '-S', '-c',
                'import os, stat, sys\n'
                'sys.exit(0 if stat.S_ISDIR(os.stat(sys.argv[1]).st_mode) else 3)')
_abandoned: list[int] = []  # stat children killed on timeout, reaped once they end


def _reap_abandoned() -> None:
    for pid in list(_abandoned):
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            done = pid
        if done:
            _abandoned.remove(pid)


def _is_dir_within(path, timeout: float) -> bool | None:
    """Whether ``path`` is a directory, or None when stat did not answer in ``timeout`` s.

    A stat of a half-dead sshfs mount waits in the kernel until sshfs answers.
    Once sshfs has read the request, not even SIGKILL ends that wait, and a
    process cannot finish exiting while one of its threads is in it: a stat
    thread kept ``phone list`` alive for about 35 s after it had printed (plan
    step 28). So the stat runs in a child process, with its standard streams on
    /dev/null so that it holds no pipe of ours open. One that has not answered
    in time is sent SIGKILL, which takes effect when the kernel wait ends, and
    is abandoned: never waited for, only reaped by a later call when it has
    ended. Erawan can then exit at once; the child ends with sshfs.
    """
    _reap_abandoned()
    streams = [(os.POSIX_SPAWN_OPEN, fd, os.devnull, flags, 0)
               for fd, flags in ((0, os.O_RDONLY), (1, os.O_WRONLY), (2, os.O_WRONLY))]
    pid = os.posix_spawn(STAT_COMMAND[0], [*STAT_COMMAND, os.fspath(path)], os.environ,
                         file_actions=streams)
    handle = os.pidfd_open(pid)
    try:
        waiter = select.poll()
        waiter.register(handle, select.POLLIN)  # readable once the child has ended
        if not waiter.poll(max(0, math.ceil(timeout * 1000))):  # a failure guard only
            signal.pidfd_send_signal(handle, signal.SIGKILL)
            _abandoned.append(pid)
            return None
        _, status = os.waitpid(pid, 0)  # it has ended: this returns at once
    finally:
        os.close(handle)
    return os.waitstatus_to_exitcode(status) == 0


def mount_state(mount_point) -> str:
    """``live``: the kernel lists the mount and its root answers. ``dead``: listed,
    but stat fails (a dead sshfs gives ENOTCONN). ``stalled``: listed, but its root
    did not answer within STAT_TIMEOUT. ``absent``: not listed."""
    if not mount_point or mount_entry(mount_point) is None:
        return 'absent'
    answer = _is_dir_within(mount_point, _within(STAT_TIMEOUT))
    return 'stalled' if answer is None else 'live' if answer else 'dead'


def is_live(mount_point) -> bool:
    """The kernel lists the mount, and its root answers within STAT_TIMEOUT."""
    return mount_state(mount_point) == 'live'


# ── devices and the phone doctor ─────────────────────────────────────────────

def phones() -> dict:
    """Every paired KDE Connect phone and its state; never mounts or connects.

    Returns ``{'daemon': bool, 'phones': [...], 'problem': text or None,
    'enabled': bool, 'timed_out': bool}``. States: ``reachable``,
    ``unreachable``, ``firewall`` (a probe to its last known address was
    rejected by this host), ``no-sftp`` (reachable, but the filesystem plugin is
    not loaded).

    The probe runs when the phone has a known address (from its KDE Connect row
    in the kernel's mount table) and its mount is not live: the daemon calls it
    unreachable, or still calls it reachable while the mount's root fails or
    does not answer. A live mount is never probed.

    The whole check stops at DOCTOR_DEADLINE: every busctl call, stat and probe
    is cut to what is left, and ``timed_out`` says the list may be incomplete.
    The daemon's ``getMountError`` is never read here: it can be stale after a
    good mount (seen on a Pixel), so only a failed ``mount()`` reports it.
    """
    found = {'enabled': True, 'daemon': False, 'phones': [], 'problem': None,
             'timed_out': False}
    end = time.monotonic() + DOCTOR_DEADLINE
    token = _deadline.set(end)
    try:
        if binary() is None:
            found['enabled'] = False
            return found
        names = device_names(paired_only=True)
        found['daemon'] = True
        for device_id in sorted(names):
            phone = _doctor(device_id)
            if phone is not None:
                found['phones'].append(phone)
    except KdeConnectMissing as exc:
        found['problem'] = str(exc)
    except (DoctorDeadline, RuntimeError, ValueError) as exc:
        if isinstance(exc, DoctorDeadline) or time.monotonic() >= end:
            found['timed_out'] = True
            found['problem'] = (f'KDE Connect was too slow: the check stopped after '
                                f'{DOCTOR_DEADLINE:g} seconds, so this list may be incomplete')
        else:
            found['problem'] = str(exc)
    finally:
        _deadline.reset(token)
    order = {'reachable': 0, 'no-sftp': 1, 'firewall': 2, 'unreachable': 3}
    found['phones'].sort(key=lambda phone: (order.get(phone['state'], 9), phone['name']))
    return found


def _doctor(device_id: str) -> dict | None:
    """One paired device's entry for ``phones()``; None for desktops, laptops and TVs."""
    info = device_info(device_id)
    if info['type'] in OTHER_TYPES:
        return None
    phone = {**info, 'state': 'unreachable', 'mounted': False, 'mount_stalled': False,
             'mount_point': None, 'address': None, 'probe': None}
    if info['reachable']:
        phone['state'] = 'reachable' if has_sftp(device_id) else 'no-sftp'
    if phone['state'] == 'no-sftp':
        return phone
    try:
        point = sftp(device_id, 'mountPoint')
    except RuntimeError:
        point = None
    if point:
        entry = mount_entry(point)
        phone['mount_point'] = point
        phone['address'] = entry['address'] if entry else None
        if info['reachable']:  # an unreachable phone's leftover mount is not touched
            answer = mount_state(point)
            phone['mounted'] = answer == 'live'
            phone['mount_stalled'] = answer == 'stalled'
    if phone['address'] and not phone['mounted']:
        phone['probe'] = probe(phone['address'], deadline=_within(2 * PROBE_DEADLINE) / 2)
        if phone['probe']['verdict'] == 'local':
            phone['state'] = 'firewall'
    return phone


def resolve(location, *, expected: str | None = None) -> str:
    """The id of the paired phone a location names (by id, else by exact name).

    ``expected`` is the id a job is bound to: when the name now belongs to
    another phone, PhoneEndpointChanged stops the job. Reachability is not
    needed here, so a job's state can be read while the phone is away.
    """
    device, _ = split(location)
    try:
        names = device_names(paired_only=True)
    except KdeConnectMissing as exc:
        raise PhoneUnavailable(str(exc)) from exc
    if device in names:
        found = device
    else:
        matches = sorted(key for key, name in names.items() if name == device)
        if not matches:
            folded = device.casefold()
            matches = sorted(key for key, name in names.items() if name.casefold() == folded)
        if len(matches) > 1:
            raise ValueError(f'Several paired KDE Connect devices are called {device!r} '
                             f'({", ".join(matches)}); use kdeconnect://ID/... to choose one')
        if not matches:
            raise PhoneUnavailable(f'No paired KDE Connect phone is called {device!r}; '
                                   'pair it in KDE Connect, then run erawan phone list')
        found = matches[0]
    if expected is not None and found != expected:
        raise PhoneEndpointChanged(
            f'the phone behind {SCHEME}{device} changed.\n'
            f'  started with  {expected}\n'
            f'  now paired    {found}  {names.get(found, "")}'.rstrip())
    return found


def mount(device_id: str) -> str:
    """Make sure the daemon has the phone mounted and return the mount point.

    A mount the kernel no longer serves (the phone dropped off Wi-Fi) is
    unmounted and mounted again. PhoneUnavailable when the phone cannot be
    reached; the job can resume once it is.
    """
    try:
        return _mount(device_id)
    except PhoneUnavailable:
        raise
    except RuntimeError as exc:
        # The daemon answered an error, or not at all ("Connection timed out" when the
        # phone left Wi-Fi mid-call). That is the phone being away, not a fault in Erawan:
        # stop with the same exit code and advice as every other unreachable-phone case.
        raise PhoneUnavailable(f'KDE Connect lost the phone ({exc}): open KDE Connect on the '
                               'phone, on the same Wi-Fi, and rerun the same command') from exc


def _mount(device_id: str) -> str:
    try:
        info = device_info(device_id)
    except KdeConnectMissing as exc:
        raise PhoneUnavailable(str(exc)) from exc
    name = info['name'] or device_id
    if not info['paired']:
        raise PhoneUnavailable(f'{name} is no longer paired with KDE Connect')
    if not info['reachable']:
        raise PhoneUnavailable(f'{name} is not reachable over KDE Connect: open KDE Connect '
                               'on the phone, on the same Wi-Fi, and run erawan phone list')
    if not has_sftp(device_id):
        raise PhoneUnavailable(f'{name} does not offer file browsing over KDE Connect: turn on '
                               'its Filesystem expose plugin and All files access')
    if sftp(device_id, 'isMounted'):
        point = sftp(device_id, 'mountPoint')
        if point and is_live(point):
            return point
        sftp(device_id, 'unmount')
    if not sftp(device_id, 'mountAndWait', timeout=MOUNT_TIMEOUT):
        error = sftp(device_id, 'getMountError') or 'no reason given'
        raise PhoneUnavailable(f'KDE Connect could not mount {name}: {error}')
    point = sftp(device_id, 'mountPoint')
    if not point or not is_live(point):
        raise PhoneUnavailable(f'KDE Connect reports {name} mounted, but nothing is mounted '
                               f'at {point or "its mount point"}')
    return point


# ── reading through the mount ────────────────────────────────────────────────

def local_path(mount_point: str, path: str) -> Path:
    return Path(mount_point + (path if path != '/' else ''))


def catalog(root: Path) -> dict[str, dict]:
    """Every regular file below ``root`` (a folder inside the mount): size and mtime."""
    if not root.is_dir():
        raise ValueError(f'Not a folder on the phone: {root}')
    inventory = {}
    pending = ['']
    while pending:
        relative_dir = pending.pop()
        with os.scandir(root / relative_dir if relative_dir else root) as entries:
            for entry in entries:
                relative = f'{relative_dir}/{entry.name}' if relative_dir else entry.name
                if '\n' in entry.name or '\x00' in entry.name:
                    raise ValueError(f'Unsafe path on the phone: {relative!r}')
                details = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(details.st_mode):
                    pending.append(relative)
                elif stat.S_ISREG(details.st_mode):
                    inventory[relative] = {'size': details.st_size,
                                           'modified': details.st_mtime}
                else:
                    raise ValueError(f'Unsupported special file or link on the phone: '
                                     f'{root / relative}')
    return inventory


# ── the firewall probe ───────────────────────────────────────────────────────

SO_EE_ORIGIN_ICMP, SO_EE_ORIGIN_ICMP6 = 2, 3


def _offender(ancillary) -> str | None:
    """The address that sent an ICMP error, from an IP_RECVERR control message."""
    for level, kind, data in ancillary:
        if (level, kind) not in ((socket.IPPROTO_IP, getattr(socket, 'IP_RECVERR', 11)),
                                 (socket.IPPROTO_IPV6, getattr(socket, 'IPV6_RECVERR', 25))):
            continue
        if len(data) < 16:
            continue
        _, origin = struct.unpack_from('=IB', data)
        if origin not in (SO_EE_ORIGIN_ICMP, SO_EE_ORIGIN_ICMP6):
            continue
        family = struct.unpack_from('=H', data, 16)[0] if len(data) >= 18 else None
        if family == socket.AF_INET and len(data) >= 24:
            return socket.inet_ntop(socket.AF_INET, data[20:24])
        if family == socket.AF_INET6 and len(data) >= 40:
            return socket.inet_ntop(socket.AF_INET6, data[24:40])
    return None


def classify(target: str, local: str | None, offender: str | None,
             connect_errno: int | None) -> str:
    """'local' when this host rejected the probe, 'remote' when something else
    answered it, 'none' when nothing was learnt."""
    if connect_errno in (errno.EPERM, errno.EACCES):
        return 'local'  # only this host's packet filter fails connect() with these
    if offender:
        try:
            sender = ipaddress.ip_address(offender)
        except ValueError:
            return 'none'
        if offender != target and (offender == local or sender.is_loopback):
            return 'local'
        return 'remote'
    return 'none'


def _udp_probe(address: str, port: int,
               deadline: float) -> tuple[str | None, str | None, int | None]:
    """Send one empty UDP datagram; return this end's address, the sender of any
    ICMP error, and the errno if sending itself failed."""
    family = socket.AF_INET6 if ':' in address else socket.AF_INET
    level, option = ((socket.IPPROTO_IPV6, getattr(socket, 'IPV6_RECVERR', 25))
                     if family == socket.AF_INET6 else
                     (socket.IPPROTO_IP, getattr(socket, 'IP_RECVERR', 11)))
    with socket.socket(family, socket.SOCK_DGRAM) as probe_socket:
        probe_socket.setsockopt(level, option, 1)
        try:
            probe_socket.connect((address, port))
            local = probe_socket.getsockname()[0]
            probe_socket.send(b'')
        except OSError as exc:
            return None, None, exc.errno
        waiter = select.poll()
        waiter.register(probe_socket, 0)  # POLLERR is always reported: an error is queued
        if not waiter.poll(int(deadline * 1000)):
            return local, None, None
        try:
            _, ancillary, _, _ = probe_socket.recvmsg(512, socket.CMSG_SPACE(512),
                                                      socket.MSG_ERRQUEUE)
        except OSError:
            return local, None, None
        return local, _offender(ancillary), None


def _tcp_errno(address: str, port: int, deadline: float) -> int | None:
    family = socket.AF_INET6 if ':' in address else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe_socket:
        probe_socket.setblocking(False)
        code = probe_socket.connect_ex((address, port))
        if code in (0, errno.EINPROGRESS):
            _, writable, _ = select.select([], [probe_socket], [], deadline)
            if not writable:
                return None
            code = probe_socket.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        return code or None


def probe(address: str, *, port=PORT, deadline=PROBE_DEADLINE) -> dict:
    """Ask whether this host's own firewall rejects traffic to the phone.

    Two probes to KDE Connect's port: a TCP connect, which only this host's
    packet filter fails with EPERM or EACCES, and an empty UDP datagram with
    IP_RECVERR, whose ICMP error names the sender: this host's own address
    means the rejection happened here, not on the phone or the network. The
    deadline only limits how long to wait; silence is reported as 'none'.
    Rules that drop *incoming* traffic are not visible from here.
    """
    try:
        connect_errno = _tcp_errno(address, port, deadline)
        local, offender, send_errno = _udp_probe(address, port, deadline)
    except OSError as exc:
        return {'address': address, 'port': port, 'verdict': 'none', 'detail': str(exc)}
    if connect_errno not in (errno.EPERM, errno.EACCES) and \
            send_errno in (errno.EPERM, errno.EACCES):
        connect_errno = send_errno
    verdict = classify(address, local, offender, connect_errno)
    detail = (os.strerror(connect_errno) if connect_errno else
              f'ICMP error from {offender}' if offender else 'no rejection seen')
    return {'address': address, 'port': port, 'verdict': verdict, 'detail': detail}
