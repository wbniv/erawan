"""Destination-only rsync over pinned SSH for local backup sources.

The rclone runner and its command lines are left intact. This engine shares
the job binding, exclusion syntax, status, events, and run-window state, but
uses rsync's file list, delta transfer, and checksum dry run for SSH peers.
"""

from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import select
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit, unquote

import windows


HOST = re.compile(r'^[A-Za-z0-9][A-Za-z0-9.-]*$')
USER = re.compile(r'^[A-Za-z_][A-Za-z0-9_.-]*$')
FINGERPRINT = re.compile(r'SHA256:[A-Za-z0-9+/]+=?')


@dataclass(frozen=True)
class Destination:
    user: str | None
    host: str
    port: int
    path: str

    @property
    def peer(self):
        return (self.user + '@' if self.user else '') + self.host

    @property
    def rsync_path(self):
        return f'{self.peer}:{self.path.rstrip("/")}/'


def parse(value: str) -> Destination:
    parts = urlsplit(value)
    if parts.scheme != 'ssh' or not parts.hostname or parts.query or parts.fragment:
        raise ValueError('SSH destination must be ssh://[user@]host[:port]/absolute/path')
    if parts.password is not None or (parts.username and not USER.fullmatch(parts.username)):
        raise ValueError('SSH destination uses key or agent authentication, not a password')
    if not HOST.fullmatch(parts.hostname):
        raise ValueError('SSH host must be a DNS name or IPv4 address')
    try:
        requested_port = parts.port
    except ValueError as exc:
        raise ValueError('SSH port must be 1 through 65535') from exc
    if requested_port == 0:
        raise ValueError('SSH port must be 1 through 65535')
    port = requested_port or 22
    path = unquote(parts.path)
    if (not path.startswith('/') or path == '/' or path.endswith('/') or
            any(component in ('', '.', '..') for component in path[1:].split('/')) or
            any(ord(char) < 32 for char in path)):
        raise ValueError('SSH destination needs a dedicated absolute directory without . or ..')
    return Destination(parts.username, parts.hostname, port, path)


def _fingerprints(lines: bytes) -> set[str]:
    result = subprocess.run(['ssh-keygen', '-lf', '-', '-E', 'sha256'], input=lines,
                            capture_output=True, check=False)
    if result.returncode:
        raise ValueError('Cannot read SSH host key fingerprint: ' +
                         result.stderr.decode(errors='replace').strip())
    return set(FINGERPRINT.findall(result.stdout.decode()))


def pin_host(dest: Destination, state: Path, accepted: str | None) -> str:
    """Pin a key only when its observed fingerprint was supplied explicitly."""
    key_file = state / 'known_hosts'
    if key_file.exists():
        if not key_file.read_bytes().strip():
            raise ValueError(f'Empty SSH host key pin at {key_file}')
        return sorted(_fingerprints(key_file.read_bytes()))[0]
    scan = subprocess.run(['ssh-keyscan', '-T', '8', '-p', str(dest.port), dest.host],
                          capture_output=True, timeout=15, check=False)
    lines = b'\n'.join(line for line in scan.stdout.splitlines()
                       if line and not line.startswith(b'#')) + b'\n'
    if not lines.strip():
        raise ValueError('Could not obtain an SSH host key: ' +
                         scan.stderr.decode(errors='replace').strip())
    fingerprints = _fingerprints(lines)
    if accepted not in fingerprints:
        shown = ', '.join(sorted(fingerprints))
        raise ValueError(f'SSH host {dest.host}:{dest.port} offered {shown}. Verify the '
                         'fingerprint out of band, then rerun with '
                         '--accept-ssh-host-key SHA256:...')
    # Accepting one fingerprint must not silently trust the other key types
    # returned by ssh-keyscan.
    pinned = b'\n'.join(line for line in lines.splitlines()
                        if accepted in _fingerprints(line + b'\n')) + b'\n'
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = key_file.with_name('known_hosts.tmp')
    with temporary.open('wb') as stream:
        stream.write(pinned)
    temporary.chmod(0o600)
    temporary.replace(key_file)
    return accepted


def ssh_args(dest: Destination, state: Path) -> list[str]:
    return ['ssh', '-p', str(dest.port), '-o', 'BatchMode=yes',
            '-o', 'Compression=no',
            '-o', 'StrictHostKeyChecking=yes', '-o',
            f'UserKnownHostsFile={state / "known_hosts"}']


def remote_shell(dest: Destination, state: Path) -> str:
    return shlex.join(ssh_args(dest, state))


def check_peer(dest: Destination, state: Path, *, compression='off'):
    compression_flags(compression)
    command = ssh_args(dest, state) + [dest.peer, 'rsync --version']
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=30, check=False)
    if result.returncode or b'rsync  version ' not in result.stdout:
        raise ValueError('SSH peer is unreachable, its key changed, or rsync is missing: ' +
                         result.stderr.decode(errors='replace').strip()[:300])
    if compression != 'off':
        local = _checked(['rsync', '--version'], 'Local rsync capabilities')
        for label, text in (('local', local.stdout), ('peer', result.stdout)):
            match = re.search(rb'Compress list:\s*\n([^\n]+)', text)
            if match is None or compression.encode() not in match[1].split():
                raise ValueError(f'{label} rsync does not advertise {compression} compression; '
                                 'choose --ssh-compress off or install a supporting rsync')


def compression_flags(compression):
    if compression not in ('off', 'zstd', 'lz4'):
        raise ValueError('SSH transfer compression must be off, zstd or lz4')
    return [] if compression == 'off' else ['--compress', f'--compress-choice={compression}']


# Python is required only for the optional in-place guard. No shell interpolation
# of manifest paths: they arrive as NUL-delimited stdin. Refuse symlink ancestors
# and multiple links, including aliases outside the selected tree.
INPLACE_CHECK = r'''
import os, stat, sys
root = os.path.abspath(sys.argv[1])
try:
    ancestor = '/'
    for component in root.strip('/').split('/'):
        ancestor = os.path.join(ancestor, component)
        if os.path.islink(ancestor):
            raise ValueError('symlink in in-place destination root')
    for raw in sys.stdin.buffer.read().split(b'\0'):
        if not raw:
            continue
        relative = os.fsdecode(raw)
        if relative.startswith('/') or any(p in ('', '.', '..') for p in relative.split('/')):
            raise ValueError('invalid in-place manifest path')
        path = root
        for component in relative.split('/'):
            path = os.path.join(path, component)
            try:
                info = os.lstat(path)
            except FileNotFoundError:
                break
            if stat.S_ISLNK(info.st_mode):
                raise ValueError('symlink in in-place destination path: ' + relative)
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                raise ValueError('multiply linked destination: ' + relative)
except (OSError, ValueError) as exc:
    print(str(exc), file=sys.stderr)
    sys.exit(3)
'''


def check_inplace_targets(dest, state, manifest):
    args = ssh_args(dest, state) + [dest.peer, 'python3 -c ' +
                                    shlex.quote(INPLACE_CHECK) + ' ' + shlex.quote(dest.path)]
    result = subprocess.run(args, input=manifest.read_bytes(), capture_output=True,
                            timeout=120, check=False)
    if result.returncode:
        raise RuntimeError('In-place destination check failed (peer python3 required): ' +
                           result.stderr.decode(errors='replace').strip()[-500:])


def _checked(command_line, what):
    result = subprocess.run(command_line, stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=120, check=False)
    if result.returncode:
        raise RuntimeError(f'{what} failed ({result.returncode}): ' +
                           result.stderr.decode(errors='replace').strip()[-350:])
    return result


def probe_fidelity(dest: Destination, state: Path, source: Path, *,
                   inplace=False, compression='off') -> dict:
    """Round-trip a disposable attribute fixture through this peer filesystem."""
    report = {'version': 1, 'source': str(source), 'destination': dest.rsync_path,
              'transport': 'rsync', 'restore': {}, 'blockers': {}, 'accepted': False,
              'rsync_inplace': inplace, 'ssh_compress': compression}
    flags = compression_flags(compression) + (['--inplace'] if inplace else [])
    probe_name = '.erawan-fidelity-' + secrets.token_hex(12)
    target = Destination(dest.user, dest.host, dest.port,
                         dest.path + '/' + probe_name)
    shell = remote_shell(dest, state)
    with tempfile.TemporaryDirectory(prefix='erawan-rsync-fidelity-') as temporary:
        root = Path(temporary)
        before, after, empty = root / 'before', root / 'after', root / 'empty'
        before.mkdir()
        after.mkdir()
        empty.mkdir()
        (before / 'empty-dir').mkdir()
        (before / 'file').write_bytes(b'Erawan SSH fidelity probe\n')
        (before / 'file').chmod(0o640)
        os.link(before / 'file', before / 'hard-link')
        (before / 'link').symlink_to('file')
        with (before / 'sparse').open('wb') as stream:
            stream.seek(2 * 1024 * 1024)
            stream.write(b'X')
        old = 1_700_000_000
        os.utime(before / 'empty-dir', (old, old))
        os.utime(before / 'file', (old, old))
        xattr_set = False
        try:
            os.setxattr(before / 'file', 'user.erawan_probe', b'restored')
            xattr_set = True
        except OSError:
            report['restore']['xattr'] = 'unverified: source fixture cannot set a user xattr'
        acl_set = False
        if shutil.which('setfacl') and shutil.which('getfacl'):
            acl = subprocess.run(['setfacl', '-m', f'u:{os.getuid()}:r--',
                                  str(before / 'file')], capture_output=True,
                                 check=False)
            acl_set = acl.returncode == 0
        if not acl_set:
            report['restore']['acl'] = 'unverified: source fixture cannot set an extended ACL'
        try:
            _checked(['rsync', '-aHAXsS', '--mkpath', *flags, '-e', shell,
                      str(before) + '/', target.rsync_path], 'SSH fidelity upload')
            # Inspect allocation on the destination: a sparse restore could mask
            # a dense destination. Also exercise an existing-file update.
            def peer_sparse():
                result = _checked(ssh_args(dest, state) + [dest.peer,
                    "stat -c '%s %b' -- " + shlex.quote(target.path + '/sparse')],
                    'SSH sparse allocation inspection')
                size, blocks = map(int, result.stdout.split())
                return blocks * 512 < size // 4
            sparse_created = peer_sparse()
            with (before / 'sparse').open('r+b') as stream:
                stream.seek(1024 * 1024)
                stream.write(b'updated')
                stream.truncate(3 * 1024 * 1024)
            _checked(['rsync', '-aHAXsS', '--checksum', *flags, '-e', shell,
                      str(before / 'sparse'), target.rsync_path],
                     'SSH fidelity existing sparse update')
            sparse_updated = peer_sparse()
            _checked(['rsync', '-aHAXsS', '-e', shell, target.rsync_path,
                      str(after) + '/'], 'SSH fidelity restore')
            checks = {
                'content': (after / 'file').read_bytes() == (before / 'file').read_bytes(),
                'mode': stat.S_IMODE((after / 'file').stat().st_mode) ==
                        stat.S_IMODE((before / 'file').stat().st_mode),
                'ownership': ((after / 'file').stat().st_uid, (after / 'file').stat().st_gid) ==
                             ((before / 'file').stat().st_uid, (before / 'file').stat().st_gid),
                'mtime': int((after / 'file').stat().st_mtime) == old,
                'hard_links': (after / 'file').stat().st_ino ==
                              (after / 'hard-link').stat().st_ino,
                'symlink': (after / 'link').is_symlink() and
                           os.readlink(after / 'link') == 'file',
                'empty_directory': (after / 'empty-dir').is_dir() and
                                   int((after / 'empty-dir').stat().st_mtime) == old,
                'sparse': sparse_created and sparse_updated and
                          (after / 'sparse').read_bytes() == (before / 'sparse').read_bytes(),
            }
            if xattr_set:
                try:
                    checks['xattr'] = (os.getxattr(after / 'file', 'user.erawan_probe')
                                       == b'restored')
                except OSError:
                    checks['xattr'] = False
            if acl_set:
                def acl_text(path):
                    return _checked(['getfacl', '-cp', str(path)], 'ACL inspection').stdout
                checks['acl'] = acl_text(after / 'file') == acl_text(before / 'file')
            for name, passed in checks.items():
                report['restore'][name] = ('preserved' if passed else
                                           'lost: SSH peer did not round-trip this attribute')
        finally:
            # --delete is restricted to the random, dedicated probe directory.
            try:
                _checked(['rsync', '-a', '--delete', '-e', shell,
                          str(empty) + '/', target.rsync_path],
                         'SSH fidelity cleanup')
                _checked(ssh_args(dest, state) + [dest.peer,
                          'rmdir -- ' + shlex.quote(target.path)],
                         'SSH fidelity directory cleanup')
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                report['blockers']['cleanup'] = f'unverified: {exc}'
    report['blockers'].update({key: value for key, value in report['restore'].items()
                               if value.startswith(('lost', 'unverified'))})
    return report


def command(dest: Destination, state: Path, source: Path, manifest: Path, *,
            verify=False, bwlimit=None, inplace=False, compression='off') -> list[str]:
    compressed = compression_flags(compression)
    args = ['rsync', '-aHAXsS', '--checksum', '--mkpath', '--info=progress2', '--from0',
            f'--files-from={manifest}', '--itemize-changes',
            '--out-format=%i|%l|%n', '-e', remote_shell(dest, state)]
    if verify:
        args += ['--dry-run']
    else:
        args += (['--inplace'] if inplace else ['--partial-dir=.erawan-partial'])
        args += ['--stats', *compressed]
    if bwlimit:
        args += ['--bwlimit', bwlimit]
    return args + [str(source) + '/', dest.rsync_path]


def selected(source: Path, rules, filters, one_file_system, backup, allowed=None):
    """List native rsync paths, including explicit directories and symlinks."""
    entries, excluded = [], []
    seen = set()
    device = source.stat().st_dev
    for root, dirs, files in os.walk(source, followlinks=False):
        dirs.sort()
        files.sort()
        rel_root = Path(root).relative_to(source)
        if rel_root != Path('.'):
            relative = rel_root.as_posix()
            if not backup.is_excluded(relative, rules, source):
                entries.append((relative, 0, True))
        kept = []
        for name in dirs:
            path = Path(root) / name
            relative = path.relative_to(source).as_posix()
            if path.is_symlink():
                files.append(name)
            elif not one_file_system or path.stat().st_dev == device:
                kept.append(name)
        dirs[:] = kept
        for name in sorted(files):
            path = Path(root) / name
            relative = path.relative_to(source).as_posix()
            if allowed is not None and relative not in allowed:
                continue
            seen.add(relative)
            if '\n' in relative or '\r' in relative:
                raise ValueError('SSH transport currently cannot journal paths with newlines')
            details = path.lstat()
            if not (stat.S_ISREG(details.st_mode) or stat.S_ISLNK(details.st_mode)):
                raise ValueError(f'Unsupported source entry for SSH transfer: {path}')
            if one_file_system and details.st_dev != device:
                continue
            size = (len(os.fsencode(os.readlink(path))) if stat.S_ISLNK(details.st_mode)
                    else details.st_size)
            (excluded if backup.selection_reason(relative, rules, source, filters)
             else entries).append((relative, size, False))
    if allowed is not None:
        missing = allowed - seen
        if missing:
            example = sorted(missing)[0]
            raise ValueError(f'Catalog source path is missing: {example}; review a rescan')
    return entries, excluded


def write_manifest(path: Path, entries):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_bytes(b''.join(os.fsencode(name) + b'\0'
                                   for name, _, _ in entries))
    temporary.replace(path)


def prune_command(dest: Destination, state: Path, empty: Path, manifest: Path):
    """Delete only named missing file arguments; no recursive --delete or filter glob."""
    return ['rsync', '-a', '-s', '--delete-missing-args', '--from0',
            f'--files-from={manifest}', '--itemize-changes',
            '--out-format=%i|%l|%n', '-e', remote_shell(dest, state),
            str(empty) + '/', dest.rsync_path]


def append_event(state, action, phase, relative, source, destination, byte_count,
                 backup):
    """Journal native rsync names without rclone's .rclonelink translation."""
    event = {'time': backup.stamp(), 'action': action, 'phase': phase,
             'source_path': str(source / relative),
             'destination_path': destination.rstrip('/') + '/' + relative,
             'bytes': byte_count, 'outcome': 'confirmed'}
    with (state / 'events.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(event, ensure_ascii=True) + '\n')


@contextmanager
def owned_process(command_line, state, backup):
    """A stop of the runner also stops its transfer process group."""
    process = subprocess.Popen(command_line, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, start_new_session=True)
    handlers = {}
    def stop(signum, frame):
        raise KeyboardInterrupt
    if threading.current_thread() is threading.main_thread():
        for signum in (signal.SIGINT, signal.SIGTERM):
            handlers[signum] = signal.signal(signum, stop)
    try:
        yield process
    except KeyboardInterrupt:
        backup.status(state, phase='stopped', verification_required=True,
                      completed=None, verified_files=0)
        raise
    finally:
        # Disable our interruption handler during cleanup, then restore the
        # caller's handlers after the owned subprocess has exited.
        for signum in handlers:
            signal.signal(signum, signal.SIG_IGN)
        try:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
            if process.stdout:
                process.stdout.close()
        finally:
            for signum, handler in handlers.items():
                signal.signal(signum, handler)


def run_command(command_line, *, state, phase, excludes, expected, deadline,
                backup, source, destination, verify=False, source_guard=None):
    """Run one rsync phase; journal completed copies even if interrupted."""
    if deadline is not None and time.time() >= deadline:
        return 'window'
    log_path = state / 'rsync.log'
    with log_path.open('ab') as stream, owned_process(command_line, state, backup) as process:
        output = bytearray()
        changed = timed_out = False
        last_progress = 0.0
        while process.poll() is None:
            readable, _, _ = select.select([process.stdout], [], [], 0.25)
            chunk = process.stdout.read1(65536) if readable else b''
            if chunk:
                output.extend(chunk)
                stream.write(chunk)
                stream.flush()
                if time.monotonic() - last_progress >= 0.5:
                    progress = re.findall(rb'([0-9][0-9,]*)\s+([0-9]{1,3})%\s',
                                          bytes(output[-512:]))
                    if progress:
                        number, percent = progress[-1]
                        backup.status(state, **({
                            'verify_percent' if verify else 'copy_percent': int(percent),
                            'rsync_bytes': int(number.replace(b',', b''))}))
                        last_progress = time.monotonic()
            if excludes.read_bytes() != expected:
                changed = True
            if source_guard is not None:
                try:
                    source_guard()
                except (OSError, RuntimeError, ValueError):
                    os.killpg(process.pid, signal.SIGTERM)
                    process.wait()
                    raise
            if deadline is not None and time.time() >= deadline:
                timed_out = True
            if changed or timed_out:
                os.killpg(process.pid, signal.SIGTERM)
                break
        process.wait()
        tail = process.stdout.read() if process.stdout else b''
        output.extend(tail)
        stream.write(tail)
    lines = output.decode(errors='replace').splitlines()
    if not verify and phase == 'copy_batches':
        stats = {}
        for label, field in (('Literal data:', 'rsync_literal_bytes'),
                             ('Matched data:', 'rsync_matched_bytes')):
            for line in lines:
                if line.startswith(label):
                    number = re.search(r'[0-9][0-9,]*', line[len(label):])
                    if number:
                        stats[field] = int(number.group().replace(',', ''))
                    break
        if stats:
            backup.status(state, **stats)
    if not verify:
        for line in lines:
            if line.startswith('*deleting') and '|' in line:
                _, _, name = line.split('|', 2)
                append_event(state, 'delete', phase, name, source, destination,
                             None, backup)
                continue
            if not line.startswith(('<f', '>f')) or '|' not in line:
                continue
            _, length, name = line.split('|', 2)
            try:
                byte_count = int(length)
            except ValueError:
                continue
            append_event(state, 'copy', phase, name, source, destination,
                         byte_count, backup)
    if changed:
        return 'changed'
    if timed_out:
        return 'window'
    if process.returncode:
        raise RuntimeError(f'rsync {phase} exited {process.returncode}: ' +
                           '\n'.join(lines[-5:]))
    if verify and any(re.match(r'^.{11}\|[0-9]+\|', line) for line in lines):
        raise RuntimeError('rsync checksum verification found differences: ' +
                           '\n'.join(line for line in lines if '|' in line)[:500])
    return 'done'


def run(args, source, state, excludes, options, backup):
    dest = parse(args.dest)
    if not isinstance(source, Path):
        raise ValueError('SSH transport accepts a local source directory only')
    if args.delete_source_after_verify:
        raise ValueError('SSH transport does not support source deletion after verification')
    if args.verify_mode not in ('auto', 'hash') or not args.verify:
        raise ValueError('SSH transport requires checksum verification (--verify-mode hash)')
    if options.get('quarantine_days'):
        raise ValueError('SSH transport does not support --quarantine-days')
    if options.get('daily_cap'):
        raise ValueError('SSH transport does not support --daily-cap')
    if options.get('window') and options.get('window_end', 'soft') != 'hard':
        raise ValueError('SSH transport currently requires --window-end hard for run windows')
    if options.get('bwlimit') and (',' in options['bwlimit'] or ' ' in options['bwlimit']):
        raise ValueError('SSH transport accepts one fixed --bwlimit, not a timetable')
    if options.get('max_prune_files') is not None or options.get('max_prune_bytes') is not None:
        raise ValueError('SSH transport does not yet enforce --max-prune-files or --max-prune-bytes')
    if args.transfers is not None or args.checkers is not None:
        raise ValueError('SSH rsync uses one transfer process; --transfers and --checkers do not apply')
    if args.dest_mount:
        raise ValueError('SSH destination does not use --dest-mount')
    if not source.is_dir():
        raise ValueError(f'Source directory is unavailable: {source}')
    if state.is_relative_to(source) or excludes.is_relative_to(source):
        raise ValueError('State and exclusion file must be outside the source')
    source_mount, source_device = (backup.check_source_mount(source)
                                   if args.require_mount else (None, None))
    def source_guard():
        if args.require_mount:
            backup.check_source_mount(source, source_mount, source_device)
        if not source.is_dir():
            raise RuntimeError(f'Source directory disappeared: {source}')
    source_guard()
    state.mkdir(parents=True, exist_ok=True)
    excludes.parent.mkdir(parents=True, exist_ok=True)
    excludes.touch(exist_ok=True)
    with (state / 'runner.lock').open('w') as lock:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        binding_path = state / 'job.json'
        if binding_path.exists():
            previous_binding = json.loads(binding_path.read_text())
            if (previous_binding.get('source') != str(source) or
                    previous_binding.get('destination') != args.dest or
                    previous_binding.get('exclusion_file') != str(excludes)):
                raise ValueError('State belongs to a different backup job; use a new --state-dir')
        fingerprint = pin_host(dest, state, args.accept_ssh_host_key)
        inplace = options.get('rsync_inplace', False)
        compression = options.get('ssh_compress', 'off')
        if not isinstance(inplace, bool):
            raise ValueError('Saved rsync_inplace must be a boolean')
        check_peer(dest, state, compression=compression)
        options.update(rsync_inplace=inplace, ssh_compress=compression)
        binding = {'source': str(source), 'destination': args.dest,
                   'exclusion_file': str(excludes), 'ssh_host_key': fingerprint,
                   'one_file_system': bool(args.one_file_system)}
        if args.require_mount:
            binding.update(require_mount=True, source_mount=str(source_mount),
                           source_mount_device=source_device)
        if binding_path.exists():
            if json.loads(binding_path.read_text()) != binding:
                raise ValueError('SSH job binding changed; use a new --state-dir')
        else:
            backup.atomic_json(binding_path, binding)
        options = {key: value for key, value in options.items()
                   if key not in ('transfers', 'checkers')}
        saved_options_path = state / 'options.json'
        previous_options = (json.loads(saved_options_path.read_text())
                            if saved_options_path.exists() else {})
        for key in ('min_size', 'max_size', 'min_age', 'max_age'):
            if key in previous_options and options.get(key) != previous_options[key]:
                raise ValueError(f'{key.replace("_", "-")} is fixed for this catalog; '
                                 'use a new job')
        options['reference_time'] = previous_options.get('reference_time', time.time())
        backup.atomic_json(state / 'options.json', options)
        backup.status(state, source=str(source), destination=args.dest,
                      exclusion_file=str(excludes), phase='starting', pid=os.getpid(),
                      verification_mode='hash', transport='rsync',
                      ssh_host_key=fingerprint, window=options.get('window'),
                      window_end=options.get('window_end'), zone=options.get('zone'),
                      rsync_inplace=inplace, ssh_compress=compression,
                      verification_required=True, verified_files=0, completed=None)
        backup.status(state, phase='fidelity_preflight')
        try:
            fidelity = probe_fidelity(dest, state, source, inplace=inplace,
                                      compression=compression)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            fidelity = {'version': 1, 'source': str(source),
                        'destination': args.dest, 'transport': 'rsync',
                        'restore': {}, 'blockers': {'preflight': f'unverified: {exc}'},
                        'accepted': False}
        hard = any(key in fidelity['blockers'] for key in ('preflight', 'cleanup'))
        fidelity['accepted'] = bool(fidelity['blockers'] and
                                    args.accept_fidelity_loss and not hard)
        backup.atomic_json(state / 'fidelity-report.json', fidelity)
        if fidelity['blockers'] and not fidelity['accepted']:
            backup.status(state, phase='fidelity_paused',
                          fidelity_report=str(state / 'fidelity-report.json'),
                          error='SSH restore fidelity needs review')
            print('SSH restore fidelity preflight paused the backup:', file=sys.stderr)
            for finding in fidelity['blockers'].values():
                print('  ' + finding, file=sys.stderr)
            return 3
        backup.status(state, fidelity_report=str(state / 'fidelity-report.json'),
                      fidelity_accepted=fidelity['accepted'])
        schedule = windows.from_options(options)
        filters = {key: options.get(key) for key in
                   ('min_size', 'max_size', 'min_age', 'max_age', 'reference_time')}
        catalog = backup.load_catalog(source, state, excludes,
                                      one_file_system=args.one_file_system,
                                      filters=filters)
        allowed = {backup.original_path(name, source) for name in catalog}
        (state / 'rclone.log').touch(exist_ok=True)
        backup.status(state, catalog_total=len(catalog), catalog_index=0,
                      selection_filters=filters)
        while True:
            raw, rules = backup.prepared_rules(excludes, source)
            source_guard()
            entries, excluded = selected(source, rules, filters,
                                         args.one_file_system, backup, allowed)
            write_manifest(state / 'include.nul', entries)
            write_manifest(state / 'included-files.nul',
                           [entry for entry in entries if not entry[2]])
            write_manifest(state / 'exclude.nul', excluded)
            if excluded:
                with tempfile.TemporaryDirectory(prefix='erawan-rsync-prune-') as empty_name:
                    empty = Path(empty_name)
                    for relative, _, _ in excluded:
                        (empty / relative).parent.mkdir(parents=True, exist_ok=True)
                    backup.status(state, phase='prune_new_exclusions',
                                  excluded_files=len(excluded))
                    result = run_command(prune_command(dest, state, empty,
                                                       state / 'exclude.nul'),
                                         state=state, phase='prune_new_exclusions',
                                         excludes=excludes, expected=raw, deadline=None,
                                         backup=backup, source=source,
                                         destination=args.dest, source_guard=source_guard)
                    if result != 'done':
                        continue
            backup.status(state, exclusion_rules=len(rules),
                          pruned_exclusion_version=backup.version(raw))
            backup.status(state, included_files=sum(not directory for _, _, directory in entries),
                          included_bytes=sum(size for _, size, _ in entries),
                          phase='copy_batches', copy_percent=0,
                          rsync_literal_bytes=None, rsync_matched_bytes=None)
            while schedule is not None and not schedule.is_open(time.time()):
                opens = schedule.next_open(time.time())
                backup.status(state, phase='waiting_for_window',
                              next_open=windows.utc_iso(opens), next_open_epoch=opens,
                              waiting_phase='copy_batches')
                time.sleep(min(3, max(0.1, opens - time.time())))
            backup.status(state, phase='copy_batches', next_open=None,
                          next_open_epoch=None, waiting_phase=None)
            deadline = time.time() + schedule.time_left(time.time()) if schedule else None
            if inplace:
                check_inplace_targets(dest, state, state / 'included-files.nul')
            backup.status(state, verification_required=True, verified_files=0,
                          completed=None)
            result = run_command(command(dest, state, source, state / 'include.nul',
                                         bwlimit=options.get('bwlimit'), inplace=inplace,
                                         compression=compression),
                                 state=state, phase='copy_batches', excludes=excludes,
                                 expected=raw, deadline=deadline if options.get('window_end') == 'hard' else None,
                                 backup=backup, source=source, destination=args.dest,
                                 source_guard=source_guard)
            if result != 'done':
                continue
            backup.status(state, catalog_index=len(catalog))
            backup.status(state, phase='verify_hashes', verify_percent=0)
            result = run_command(command(dest, state, source, state / 'include.nul', verify=True),
                                 state=state, phase='verify_hashes', excludes=excludes,
                                 expected=raw, deadline=deadline, backup=backup,
                                 source=source, destination=args.dest, verify=True,
                                 source_guard=source_guard)
            if result != 'done':
                continue
            if excludes.read_bytes() != raw:
                continue
            for relative, size, directory in entries:
                if not directory:
                    append_event(state, 'verify', 'verify_hashes', relative, source,
                                 args.dest, size, backup)
            backup.status(state, phase='complete', verified_files=sum(
                not directory for _, _, directory in entries),
                rsync_bytes=sum(size for _, size, _ in entries),
                copy_percent=100, verify_percent=100, completed=backup.stamp(),
                verification_required=False)
            (state / 'cursor.txt').write_text(str(len(catalog)) + '\n')
            return 0
