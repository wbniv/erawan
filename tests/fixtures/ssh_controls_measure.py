"""Disposable localhost SSH measurements. Run explicitly; never uses user data."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import resource
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time


def checked(args, **kwargs):
    return subprocess.run(args, check=True, capture_output=True, **kwargs)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def metadata(path):
    st = path.stat()
    return dict(size=st.st_size, allocated=st.st_blocks * 512, inode=st.st_ino,
                links=st.st_nlink, sha256=digest(path))


def production_checks(root, src, dst, ssh, user, port, report):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'bin'))
    import rsync_transport as transport
    import backup
    transport.ssh_args = lambda dest, state: ssh
    dest = transport.Destination(user, '127.0.0.1', port, str(dst))
    report['production_probes'] = []
    report['production_runs'] = []
    with (src / 'sparse').open('wb') as stream:
        stream.seek(4 * 1024**2)
        stream.write(b'content')
    (src / 'image').write_bytes(os.urandom(8 * 1024**2))
    for mode in (False, True):
        for algorithm in ('off', 'zstd', 'lz4'):
            transport.check_peer(dest, root, compression=algorithm)
            verdict = transport.probe_fidelity(dest, root, src, inplace=mode,
                                               compression=algorithm)
            report['production_probes'].append(verdict)
            assert not verdict['blockers'], verdict
            state = root / f'state-{mode}-{algorithm}'
            state.mkdir()
            shutil.copy(root / 'known_hosts', state / 'known_hosts')
            args = ['backup.py', '--source', str(src),
                    '--dest', f'ssh://{user}@127.0.0.1:{port}{dst}',
                    '--state-dir', str(state), '--ssh-compress', algorithm,
                    '--rsync-inplace' if mode else '--no-rsync-inplace']
            sys.argv = args
            assert backup.main() == 0
            status = json.loads((state / 'status.json').read_text())
            assert status['verification_required'] is False
            assert digest(src / 'sparse') == digest(dst / 'sparse')
            # Omitted controls on a rerun must preserve both saved values.
            sys.argv = args[:-3]
            assert backup.main() == 0
            options = json.loads((state / 'options.json').read_text())
            assert options['rsync_inplace'] == mode
            assert options['ssh_compress'] == algorithm
            # Stop the real runner's copy through its deadline path, then
            # resume from saved settings and verify the repaired destination.
            (src / 'image').write_bytes(os.urandom(8 * 1024**2))
            original_run = transport.run_command
            def interrupted(command, **kwargs):
                if kwargs['phase'] == 'copy_batches':
                    kwargs['deadline'] = time.time() + .7
                    assert original_run(command, **kwargs) == 'window'
                    raise RuntimeError('intentional measurement stop after deadline')
                return original_run(command, **kwargs)
            transport.run_command = interrupted
            try:
                sys.argv = args + ['--bwlimit', '1024']
                try:
                    backup.main()
                except SystemExit as exc:
                    assert exc.code != 0
                else:
                    raise AssertionError('Runner did not stop')
            finally:
                transport.run_command = original_run
            status = json.loads((state / 'status.json').read_text())
            assert status['verification_required'] and status['completed'] is None
            sys.argv = args[:-3] + ['--bwlimit', '0']
            assert backup.main() == 0
            assert digest(src / 'image') == digest(dst / 'image')
            report['production_runs'].append(dict(mode=mode, algorithm=algorithm,
                                                  completed=True, resume_settings=True,
                                                  deadline_recovery=True))
    # Explicit reset of saved controls must reach disk as false/off.
    sys.argv = args[:-3] + ['--no-rsync-inplace', '--ssh-compress', 'off']
    assert backup.main() == 0
    options = json.loads((state / 'options.json').read_text())
    assert options['rsync_inplace'] is False and options['ssh_compress'] == 'off'
    # Selected manifest names are guarded immediately before a mutating copy.
    (root / 'alias').hardlink_to(dst / 'sparse')
    sys.argv = args[:-3] + ['--rsync-inplace']
    try:
        backup.main()
    except SystemExit as exc:
        assert exc.code != 0
    else:
        raise AssertionError('In-place hard-link guard did not refuse')
    status = json.loads((state / 'status.json').read_text())
    assert status['verification_required'] is True and status['completed'] is None
    report['hard_link_refusal'] = True
    (root / 'alias').unlink()
    original_run = transport.run_command
    def changed_source(command, **kwargs):
        if kwargs['phase'] == 'verify_hashes':
            info = (src / 'image').stat()
            with (src / 'image').open('r+b') as stream:
                stream.write(b'changed after copying')
            os.utime(src / 'image', ns=(info.st_atime_ns, info.st_mtime_ns))
        return original_run(command, **kwargs)
    transport.run_command = changed_source
    try:
        sys.argv = args[:-3] + ['--no-rsync-inplace', '--ssh-compress', 'off']
        try:
            backup.main()
        except SystemExit as exc:
            assert exc.code != 0
        else:
            raise AssertionError('Changed source passed verification')
    finally:
        transport.run_command = original_run
    assert json.loads((state / 'status.json').read_text())['verification_required']
    report['source_changed_verification_refusal'] = True


def main():
    output = Path(sys.argv[1]).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {'cases': [], 'compression': [], 'cleanup': False}
    server = None
    with tempfile.TemporaryDirectory(prefix='erawan-ssh-controls-', dir=Path.home()) as name:
        root = Path(name)
        try:
            if shutil.disk_usage(root).free < 2 * 1024**3:
                raise RuntimeError('Need 2 GiB free for disposable fixtures')
            for key in ('host', 'client'):
                checked(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(root / key)])
            (root / 'authorized_keys').write_bytes((root / 'client.pub').read_bytes())
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            user = pwd.getpwuid(os.getuid()).pw_name
            config = root / 'sshd_config'
            config.write_text(f'''ListenAddress 127.0.0.1
Port {port}
HostKey {root}/host
PidFile {root}/sshd.pid
AuthorizedKeysFile {root}/authorized_keys
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM no
StrictModes yes
AllowUsers {user}
''')
            log = (root / 'sshd.log').open('wb')
            server = subprocess.Popen(['/usr/sbin/sshd', '-D', '-e', '-f', str(config)],
                                      stdout=log, stderr=log, start_new_session=True)
            for _ in range(50):
                if server.poll() is not None:
                    raise RuntimeError((root / 'sshd.log').read_text())
                with socket.socket() as sock:
                    if sock.connect_ex(('127.0.0.1', port)) == 0:
                        break
                time.sleep(.1)
            key = (root / 'host.pub').read_text().split()
            (root / 'known_hosts').write_text(f'[127.0.0.1]:{port} {key[0]} {key[1]}\n')
            ssh = ['ssh', '-F', '/dev/null', '-i', str(root / 'client'),
                   '-p', str(port), '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
                   '-o', 'StrictHostKeyChecking=yes', '-o', 'Compression=no',
                   '-o', f'UserKnownHostsFile={root}/known_hosts']
            import shlex
            shell = shlex.join(ssh)
            peer = f'{user}@127.0.0.1'
            checked(ssh + [peer, 'true'])
            report['rsync'] = checked(['rsync', '--version']).stdout.decode()
            report['peer_rsync'] = checked(ssh + [peer, 'rsync --version']).stdout.decode()
            report['kernel'] = os.uname().release
            report['filesystem'] = checked(['findmnt', '-T', str(root), '-o',
                                           'FSTYPE,OPTIONS', '-n']).stdout.decode().strip()
            src, dst = root / 'src', root / 'dst'
            src.mkdir()
            dst.mkdir()
            if '--production-only' in sys.argv:
                production_checks(root, src, dst, ssh, user, port, report)
                return
            def cmd(mode=False, compress='off', extra=()):
                flags = ['--inplace'] if mode else ['--partial-dir=.erawan-partial']
                if compress != 'off':
                    flags += ['--compress', f'--compress-choice={compress}']
                return ['rsync', '-aHAXsS', '--checksum', '--stats', '-e', shell,
                        *flags, *extra, str(src) + '/', f'{peer}:{dst}/']

            def clear():
                for path in (src, dst):
                    shutil.rmtree(path)
                    path.mkdir()

            for mode in (False, True):
                clear()
                image = src / 'image'
                with image.open('wb') as f:
                    f.write(os.urandom(65536))
                    f.seek(256 * 1024**2)
                    f.write(os.urandom(65536))
                    f.truncate(512 * 1024**2)
                for case in ('new_sparse', 'sparse_update', 'grow', 'shrink', 'data_to_zeros'):
                    if case == 'sparse_update':
                        with image.open('r+b') as f:
                            f.seek(128 * 1024**2)
                            f.write(os.urandom(65536))
                    elif case == 'grow':
                        with image.open('r+b') as f:
                            f.truncate(600 * 1024**2)
                    elif case == 'shrink':
                        with image.open('r+b') as f:
                            f.truncate(300 * 1024**2)
                    elif case == 'data_to_zeros':
                        with image.open('r+b') as f:
                            f.write(bytes(65536))
                    result = checked(cmd(mode))
                    before, after = metadata(image), metadata(dst / 'image')
                    assert before['sha256'] == after['sha256']
                    report['cases'].append(dict(mode=mode, case=case, source=before,
                                                destination=after, stats=result.stdout.decode()))
                clear()
                image = src / 'image'
                image.write_bytes(bytes(32 * 1024**2))
                (dst / 'image').write_bytes(os.urandom(32 * 1024**2))
                checked(cmd(mode))
                report['cases'].append(dict(mode=mode, case='dense_to_sparse',
                                            destination=metadata(dst / 'image')))
                for stop in (signal.SIGTERM, signal.SIGKILL):
                    for compress in ('off', 'zstd', 'lz4'):
                        clear()
                        image.write_bytes(os.urandom(32 * 1024**2))
                        (dst / 'image').write_bytes(os.urandom(32 * 1024**2))
                        before = metadata(dst / 'image')
                        args = cmd(mode, compress, ['--bwlimit=4096'])
                        with (root / 'transfer.log').open('wb') as stream:
                            proc = subprocess.Popen(args, stdout=stream, stderr=stream,
                                                    start_new_session=True)
                            time.sleep(1)
                            if proc.poll() is not None:
                                raise RuntimeError('Transfer ended before interruption')
                            os.killpg(proc.pid, stop)
                            proc.wait(timeout=15)
                        time.sleep(.3)
                        interrupted = metadata(dst / 'image')
                        if not mode:
                            assert before['sha256'] == interrupted['sha256']
                        result = checked(cmd(mode, compress))
                        assert digest(image) == digest(dst / 'image')
                        report['cases'].append(dict(mode=mode, case=stop.name,
                            compression=compress, before=before, interrupted=interrupted,
                            recovered=metadata(dst / 'image'), stats=result.stdout.decode()))
                clear()
                image.write_bytes(b'new content')
                (dst / 'image').write_bytes(b'old content')
                os.link(dst / 'image', root / 'alias')
                checked(cmd(mode))
                report['cases'].append(dict(mode=mode, case='hard_link_alias',
                                            alias_changed=(root / 'alias').read_bytes() == b'new content'))
                (root / 'alias').unlink()

            for data_type in ('text', 'random', 'compressed'):
                import gzip
                clear()
                data = (b'Example repeated text for compression testing.\n' * 400000
                        if data_type == 'text' else os.urandom(16 * 1024**2))
                if data_type == 'compressed':
                    data = gzip.compress(data)
                (src / 'data').write_bytes(data)
                changed_block = os.urandom(65536)
                for mode in (False, True):
                    for algorithm in ('off', 'zstd', 'lz4'):
                        for repeat in range(3):
                            (src / 'data').write_bytes(data)
                            shutil.rmtree(dst)
                            dst.mkdir()
                            for phase in ('initial', 'changed'):
                                if phase == 'changed':
                                    with (src / 'data').open('r+b') as stream:
                                        stream.write(changed_block)
                                usage = resource.getrusage(resource.RUSAGE_CHILDREN)
                                start = time.monotonic()
                                result = checked(cmd(mode, algorithm))
                                elapsed = time.monotonic() - start
                                now = resource.getrusage(resource.RUSAGE_CHILDREN)
                                assert digest(src / 'data') == digest(dst / 'data')
                                report['compression'].append(dict(type=data_type, mode=mode,
                                    algorithm=algorithm, repeat=repeat, phase=phase,
                                    seconds=elapsed, local_child_cpu=now.ru_utime + now.ru_stime -
                                    usage.ru_utime - usage.ru_stime, stats=result.stdout.decode()))
            clear()
            production_checks(root, src, dst, ssh, user, port, report)
        finally:
            if server is not None:
                os.killpg(server.pid, signal.SIGTERM)
                server.wait(timeout=10)
            report['cleanup'] = True
            output.write_text(json.dumps(report, indent=2) + '\n')
    print(output)


if __name__ == '__main__':
    main()
