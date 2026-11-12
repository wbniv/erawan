"""Write-mode, saved-option and failure-state contracts for SSH controls."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import rsync_transport as transport
import wizard
import backup


@pytest.mark.parametrize('inplace', [False, True])
@pytest.mark.parametrize('compression', ['off', 'zstd', 'lz4'])
def test_copy_flags_and_verify_are_distinct(tmp_path, inplace, compression):
    dest = transport.parse('ssh://peer/srv/backup')
    args = (dest, tmp_path, tmp_path / 'source', tmp_path / 'manifest')
    copy = transport.command(*args, inplace=inplace, compression=compression)
    assert ('--inplace' in copy) == inplace
    assert ('--partial-dir=.erawan-partial' in copy) == (not inplace)
    assert (f'--compress-choice={compression}' in copy) == (compression != 'off')
    assert '--remove-source-files' not in copy
    assert '--delete' not in copy
    verify = transport.command(*args, verify=True, inplace=inplace, compression=compression)
    assert '--inplace' not in verify
    assert not any(flag.startswith('--partial-dir') for flag in verify)
    assert '--dry-run' in verify
    assert 'Compression=no' in copy[copy.index('-e') + 1]


def test_unknown_compression_refused(tmp_path):
    with pytest.raises(ValueError, match='compression'):
        transport.command(transport.parse('ssh://peer/backup'), tmp_path, tmp_path,
                          tmp_path / 'manifest', compression='shell;command')


def test_compression_capability_refusal(monkeypatch, tmp_path):
    def fake(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, b'rsync  version 3.4.1\n'
            b'Compress list:\n    zstd zlib none\n', b'')
    monkeypatch.setattr(transport.subprocess, 'run', fake)
    dest = transport.parse('ssh://peer/backup')
    transport.check_peer(dest, tmp_path, compression='zstd')
    with pytest.raises(ValueError, match='lz4'):
        transport.check_peer(dest, tmp_path, compression='lz4')


def test_wizard_explicit_off_and_on_commands():
    values = dict(job='test', source='/src', dest='ssh://peer/dest',
                  exclude='/exclude', require_mount=False, provider='ssh',
                  options={'rsync_inplace': False, 'ssh_compress': 'off'})
    assert '--no-rsync-inplace' in wizard.commands(values)
    assert '--ssh-compress off' in wizard.commands(values)
    assert '--no-rsync-inplace' in wizard.plan_command(values)
    values['options']['rsync_inplace'] = True
    values['options']['ssh_compress'] = 'zstd'
    assert '--rsync-inplace' in wizard.commands(values)
    assert '--ssh-compress zstd' in wizard.plan_command(values)


@pytest.mark.parametrize('command', ['run', 'plan'])
@pytest.mark.parametrize('option', ['--rsync-inplace', '--no-rsync-inplace',
                                   '--ssh-compress=off'])
def test_controls_refuse_non_ssh_destination(tmp_path, command, option):
    cli = Path(__file__).resolve().parents[1] / 'bin' / 'erawan'
    result = subprocess.run([str(cli), 'backup', command, str(tmp_path),
                             str(tmp_path / 'dest'), option], capture_output=True, text=True)
    assert result.returncode != 0
    assert 'only' in result.stderr and 'ssh://' in result.stderr


def test_remote_hard_link_probe_uses_manifest_and_fails_closed(tmp_path, monkeypatch):
    seen = []
    def fake(args, **kwargs):
        seen.append((args, kwargs))
        return subprocess.CompletedProcess(args, 3, b'', b'multiply linked destination')
    monkeypatch.setattr(transport.subprocess, 'run', fake)
    manifest = tmp_path / 'manifest'
    manifest.write_bytes(b'file with spaces\0')
    with pytest.raises(RuntimeError, match='multiply linked'):
        transport.check_inplace_targets(transport.parse('ssh://peer/dest'), tmp_path, manifest)
    assert seen[0][1]['input'] == manifest.read_bytes()


def test_live_local_hard_link_guard(tmp_path):
    """Run the exact remote helper locally, including a symlink and literal names."""
    target = tmp_path / 'target'
    target.mkdir()
    (target / 'a*').write_bytes(b'old')
    alias = tmp_path / 'alias'
    alias.hardlink_to(target / 'a*')
    command = [sys.executable, '-c', transport.INPLACE_CHECK, str(target)]
    result = subprocess.run(command, input=b'a*\0', capture_output=True)
    assert result.returncode != 0
    assert b'multiply linked' in result.stderr
    assert (target / 'a*').read_bytes() == b'old'
    alias.unlink()
    assert subprocess.run(command, input=b'a*\0', capture_output=True).returncode == 0
    (target / 'directory-link').symlink_to(tmp_path, target_is_directory=True)
    result = subprocess.run(command, input=b'directory-link/file\0', capture_output=True)
    assert result.returncode != 0
    assert b'symlink' in result.stderr


def test_checksum_difference_cannot_pass_verification(tmp_path):
    excludes = tmp_path / 'exclude'
    excludes.write_bytes(b'')
    with pytest.raises(RuntimeError, match='verification found differences'):
        transport.run_command(
            [sys.executable, '-c', "print('>fc........|100|image')"],
            state=tmp_path, phase='verify_hashes', excludes=excludes, expected=b'',
            deadline=None, backup=backup, source=tmp_path, destination='ssh://peer/dest',
            verify=True)


def test_runner_sigterm_stops_owned_transfer_and_marks_unverified(tmp_path):
    """Signal the runner, not its transfer: the child must be reaped."""
    script = '''
import os, signal, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import rsync_transport, backup
state = Path(sys.argv[2])
backup.status(state, phase="complete", completed="old", verified_files=1)
with rsync_transport.owned_process(
        [sys.executable, "-c", "import time; time.sleep(60)"], state, backup) as process:
    (state / "child").write_text(str(process.pid))
    os.kill(os.getpid(), signal.SIGTERM)
'''
    result = subprocess.run([sys.executable, '-c', script,
        str(Path(transport.__file__).parent), str(tmp_path)], capture_output=True, timeout=20)
    assert result.returncode != 0
    status = json.loads((tmp_path / 'status.json').read_text())
    assert status['phase'] == 'stopped'
    assert status['verification_required'] is True
    assert status['completed'] is None
    import os
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / 'child').read_text()), 0)


def test_wizard_control_selection(monkeypatch):
    values = {'provider': 'ssh', 'options': {'rsync_inplace': True, 'ssh_compress': 'zstd'}}
    monkeypatch.setattr(wizard, 'yes_no', lambda *args: False)
    answers = iter(['invalid', 'off'])
    monkeypatch.setattr(wizard, 'ask', lambda *args, **kwargs: next(answers))
    wizard.choose_ssh_controls(values)
    assert values['options'] == {'rsync_inplace': False, 'ssh_compress': 'off'}


def test_plan_reads_saved_controls_and_explicit_reset(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'file').write_bytes(b'hello')
    state = tmp_path / 'state'
    state.mkdir()
    excludes = tmp_path / 'exclude'
    excludes.write_bytes(b'')
    (state / 'job.json').write_text(json.dumps({
        'source': str(source), 'destination': 'ssh://peer/backup',
        'exclusion_file': str(excludes)}))
    (state / 'options.json').write_text(json.dumps({
        'rsync_inplace': True, 'ssh_compress': 'lz4'}))
    cli = Path(__file__).resolve().parents[1] / 'bin' / 'erawan'
    args = [str(cli), 'backup', 'plan', '--state-dir', str(state)]
    planned = subprocess.run(args, capture_output=True, text=True)
    assert planned.returncode == 0, planned.stderr
    assert 'SSH_WRITE_MODE\tin place' in planned.stderr
    assert 'SSH_COMPRESSION\tlz4' in planned.stderr
    reset = subprocess.run(args + ['--no-rsync-inplace', '--ssh-compress', 'off'],
                           capture_output=True, text=True)
    assert reset.returncode == 0, reset.stderr
    assert 'SSH_WRITE_MODE\ttemporary file then publish' in reset.stderr
    assert 'SSH_COMPRESSION\toff' in reset.stderr
    assert json.loads((state / 'options.json').read_text())['rsync_inplace'] is True
    (state / 'options.json').write_text('{"rsync_inplace": "false"}')
    invalid = subprocess.run(args, capture_output=True, text=True)
    assert invalid.returncode != 0 and 'must be a boolean' in invalid.stderr
    (state / 'options.json').write_text('{}')
    old = subprocess.run(args, capture_output=True, text=True)
    assert old.returncode == 0
    assert 'SSH_WRITE_MODE\ttemporary file then publish' in old.stderr
    assert 'SSH_COMPRESSION\toff' in old.stderr
