"""Offline Drive destination safety checks; no Google credentials required."""
import json
import sys
from pathlib import Path
from unittest.mock import patch
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import backup
import drive_dest
import locations
import endpoint_defaults


def test_scope_and_shared_drive_refusals():
    with patch.object(locations, 'backend_type', return_value='drive'):
        for scope in ('drive.readonly', 'drive.metadata.readonly', 'drive.appfolder'):
            with patch.object(locations, 'remote_fields', return_value={'scope': scope}):
                assert '--access app-files' in locations.destination_error('g:backup')
        for scope in ('drive', 'drive.file', ''):
            with patch.object(locations, 'remote_fields', return_value={'scope': scope}):
                assert locations.destination_error('g:backup') is None
        with patch.object(locations, 'remote_fields', return_value={'team_drive': 'id'}):
            assert 'Shared drives' in locations.destination_error('g:backup')


def test_binding_created_once_and_changed_folder_stops(tmp_path):
    state = tmp_path / 'state'
    state.mkdir()
    source = tmp_path / 'source'
    excludes = state / 'exclude.txt'
    with patch.object(drive_dest, 'is_drive', return_value=True), \
         patch.object(backup, 'remote_metadata', return_value={'type': 'drive'}), \
         patch.object(drive_dest, 'folder_id', return_value='first'), \
         patch.object(drive_dest, 'create_folder', return_value='first') as run:
        backup.bind_job(state, source, 'g:backup', excludes, False)
        backup.bind_job(state, source, 'g:backup', excludes, False)
        run.assert_called_once_with('g:backup')
        assert json.loads((state / 'job.json').read_text())['destination_drive_folder_id'] == 'first'
        with patch.object(drive_dest, 'folder_id', return_value='second'):
            with pytest.raises(backup.EndpointChanged, match='Destination Drive folder changed'):
                backup.check_job_binding(state, source, 'g:backup', excludes, False)


def test_duplicates_include_directories():
    rows = [{'Path': 'same', 'ID': 'a', 'IsDir': True},
            {'Path': 'same', 'ID': 'b', 'IsDir': True}]
    with patch.object(drive_dest, 'inventory', return_value=rows):
        with pytest.raises(drive_dest.DuplicatesPaused):
            drive_dest.guard_duplicates('g:backup')
    assert drive_dest.duplicates([rows[0]]) == {}


def test_space_override_unknown_and_matching_hashes(tmp_path):
    (tmp_path / 'a').write_bytes(b'abc')
    rows = [{'Path': 'a', 'Size': 3, 'Hashes': {'md5': '900150983cd24fb0d6963f7d28e17f72'}}]
    assert drive_dest.selected_estimate(tmp_path, [('a', 'a', 3)], rows) == 0
    (tmp_path / 'a').write_bytes(b'xyz')
    assert drive_dest.selected_estimate(tmp_path, [('a', 'a', 3)], rows) == 3
    with patch.object(drive_dest, 'free_bytes', return_value=2):
        with pytest.raises(ValueError, match='accept-low-space'):
            drive_dest.check_space('g:backup', 3)
        assert drive_dest.check_space('g:backup', 3, True) == 2
    with patch.object(drive_dest, 'run', return_value=b'{"used":10}'):
        assert drive_dest.free_bytes('g:backup') is None


def test_upload_limit_only_current_fatal_log(tmp_path):
    log = tmp_path / 'rclone.log'
    text = 'Received upload limit error: User rate limit exceeded.\n'
    log.write_text(text)
    assert drive_dest.upload_limit(log, 0, 7) == text.strip()
    assert drive_dest.upload_limit(log, 0, 1) is None
    assert drive_dest.upload_limit(log, log.stat().st_size, 7) is None
    log.write_text('permission denied\n')
    assert drive_dest.upload_limit(log, 0, 7) is None
    assert [drive_dest.retry_delay(i) for i in range(6)] == [3600, 7200, 14400, 21600, 21600, 21600]


def test_defaults_and_prune_flags(tmp_path):
    assert endpoint_defaults.verification_mode(dest_type='drive') == 'hash'
    assert endpoint_defaults.verification_mode(dest_type='drive', source_remote=True) == 'content'
    with patch.object(drive_dest, 'is_drive', return_value=True), \
         patch.object(drive_dest, 'guard_duplicates') as guard, \
         patch.object(backup, 'prune_options', return_value=[]), \
         patch.object(backup, 'run_selected_phase', return_value='done') as run:
        assert backup.transfer_parallelism('g:backup') == (4, 8)
        assert backup.transfer_parallelism('g:backup', 2, 3) == (2, 3)
        for mode in ('trash', 'permanent'):
            backup.run_prune(tmp_path, 'prune', ['rclone'], 'g:backup', tmp_path / 'names',
                             'v', {'drive_delete': mode}, tmp_path / 'exclude', b'', None, None)
            assert drive_dest.delete_flags(mode)[0] in run.call_args.args[4]
        assert guard.call_count == 2


def test_upload_wait_is_persistent_and_interruptible(tmp_path):
    now = [100]
    phases = []
    def status(state, **values):
        phases.append(values)
    def interrupt(seconds):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        drive_dest.wait_for_limit(tmp_path, lambda: now[0], interrupt, status, lambda *a: None)
    assert phases[-1]['phase'] == 'waiting_for_upload_limit'
    assert phases[-1]['next_open_epoch'] == 3700
    now[0] = 3699
    def advance(seconds):
        now[0] += seconds
    drive_dest.wait_for_limit(tmp_path, lambda: now[0], advance, status, lambda *a: None,
                              newly_failed=False)
    assert now[0] == 3700
    with pytest.raises(KeyboardInterrupt):
        drive_dest.wait_for_limit(tmp_path, lambda: now[0], interrupt, status, lambda *a: None)
    assert phases[-1]['next_open_epoch'] == 10900
    drive_dest.clear_limit(tmp_path)
    assert not (tmp_path / 'drive-upload-limit.json').exists()


def test_storage_full_does_not_wait_for_daily_reset(tmp_path):
    log = tmp_path / 'rclone.log'
    log.write_text('Received upload limit error: storageQuotaExceeded\n')
    with pytest.raises(drive_dest.StoragePaused):
        drive_dest.upload_limit(log, 0, 7)


def test_ambiguous_parent_cannot_bind_a_nested_destination():
    with patch.object(drive_dest, 'drive_folder_id', side_effect=RuntimeError('duplicate folders')) as read:
        with pytest.raises(RuntimeError, match='duplicate folders'):
            drive_dest.folder_id('g:a/b')
        assert read.call_args.args[0] == 'g:a'


def test_configure_app_files_and_full_scopes():
    from test_drive_source import ConfigureDriveTests
    # Reuse the fake-rclone harness, never a real token or configured remote.
    fixture = ConfigureDriveTests()
    fixture.setUp()
    try:
        for access, scope in [('app-files', 'drive.file'), ('full', 'drive')]:
            code, out, err = fixture.run_command('--name', 'dest-' + access,
                                                '--access', access, '--shared-client')
            assert code == 0, err
            assert 'scope = ' + scope in fixture.config.read_text()
            assert 'PRIVATE' not in out + err
        for flag in ('--root-folder-id', '--shared-drive'):
            with pytest.raises(SystemExit):
                fixture.run_command('--access', 'app-files', flag, 'FOLDER')
    finally:
        fixture.doCleanups()


def test_runner_pauses_before_probe_or_copy_for_duplicates(tmp_path):
    source, state = tmp_path / 'source', tmp_path / 'state'
    source.mkdir()
    (source / 'a').write_text('fixture')
    with patch.object(sys, 'argv', ['backup.py', str(source), 'g:backup', '--state-dir', str(state)]), \
         patch.object(backup, 'destination_error', return_value=None), \
         patch.object(backup, 'remote_metadata', return_value={'type': 'drive'}), \
         patch.object(backup, 'backend_type', return_value='drive'), \
         patch.object(drive_dest, 'is_drive', return_value=True), \
         patch.object(drive_dest, 'create_folder', return_value='folder'), \
         patch.object(drive_dest, 'folder_id', return_value='folder'), \
         patch.object(drive_dest, 'guard_duplicates', side_effect=drive_dest.DuplicatesPaused('repeated path')), \
         patch.object(backup.subprocess, 'run') as run, \
         patch.object(backup, 'fidelity_report') as probe:
        run.return_value.returncode = 0
        run.return_value.stdout = b'[g]\ntype = drive\n'
        assert backup.main() == 3
        assert json.loads((state / 'status.json').read_text())['phase'] == 'duplicates_paused'
        probe.assert_not_called()
        assert not any('copy' in c.args[0] for c in run.call_args_list)


def test_cleanup_preview_and_folder_refusal_do_not_mutate(tmp_path):
    import drive_duplicates
    state = tmp_path
    (state / 'job.json').write_text(json.dumps({'destination': 'g:backup',
                                               'destination_drive_folder_id': 'folder'}))
    rows = [{'Path': 'a', 'ID': '1'}, {'Path': 'a', 'ID': '2'}]
    with patch.object(sys, 'argv', ['duplicates', '--state-dir', str(state)]), \
         patch.object(drive_dest, 'is_drive', return_value=True), \
         patch.object(drive_dest, 'folder_id', return_value='folder'), \
         patch.object(drive_duplicates, 'destination_error', return_value=None), \
         patch.object(drive_dest, 'inventory', return_value=rows), \
         patch.object(drive_dest, 'run') as run:
        assert drive_duplicates.main() == 0
        run.assert_not_called()
        rows[0]['IsDir'] = True
        with pytest.raises(SystemExit):
            drive_duplicates.main()
        run.assert_not_called()


def test_runner_upload_limit_retry_keeps_confirmed_copies(tmp_path):
    import time
    from test_run_windows import Fixture, limit_resources
    limit_resources()
    fixture = Fixture(tmp_path)
    (fixture.source / 'a').write_text('fixture payload')
    actual_batch = backup.run_batch
    calls = []
    waited = []
    def batch(*args, **kwargs):
        calls.append(args[1])
        result = actual_batch(*args, **kwargs)
        assert result == 'done'
        # Model an upload-limit response after the last confirmed file event.
        return 'upload_limit' if len(calls) == 1 else result
    def wait(state, clock, sleep, status, log, *, newly_failed=True):
        if newly_failed:
            status(state, phase='waiting_for_upload_limit')
            waited.append(json.loads((state / 'status.json').read_text())['phase'])
    try:
        with patch.object(drive_dest, 'is_drive', side_effect=lambda dest: str(dest).startswith('fixture:')), \
             patch.object(drive_dest, 'folder_id', return_value='fixture-folder'), \
             patch.object(drive_dest, 'create_folder', return_value='fixture-folder'), \
             patch.object(drive_dest, 'free_bytes', return_value=10**9), \
             patch.object(endpoint_defaults, 'backend_type', return_value='drive'), \
             patch.object(backup, 'run_batch', side_effect=batch), \
             patch.object(drive_dest, 'wait_for_limit', side_effect=wait):
            assert fixture.run(clock=time.time) == 0, fixture.log()
        assert waited == ['waiting_for_upload_limit']
        assert len(calls) == 2
        assert '--ignore-times' in calls[0]
        assert '--ignore-times' not in calls[1]
        assert all('--drive-stop-on-upload-limit' in command for command in calls)
        assert fixture.status()['verification_mode'] == 'hash'
        assert fixture.status()['phase'] == 'complete'
        assert (fixture.dest / 'a').read_text() == 'fixture payload'
    finally:
        fixture.close()


def test_cleanup_apply_journals_only_removed_ids_and_honors_permanent(tmp_path):
    import drive_duplicates
    (tmp_path / 'job.json').write_text(json.dumps({'destination': 'g:backup',
                                                  'destination_drive_folder_id': 'folder'}))
    (tmp_path / 'options.json').write_text('{"drive_delete":"permanent"}')
    rows = [{'Path': 'a', 'ID': 'keep', 'Size': 3}, {'Path': 'a', 'ID': 'remove', 'Size': 3}]
    with patch.object(sys, 'argv', ['duplicates', '--state-dir', str(tmp_path), '--cleanup', '--apply']), \
         patch.object(drive_dest, 'is_drive', return_value=True), \
         patch.object(drive_dest, 'folder_id', return_value='folder'), \
         patch.object(drive_duplicates, 'destination_error', return_value=None), \
         patch.object(drive_dest, 'inventory', side_effect=[rows, rows, rows[:1]]), \
         patch.object(drive_dest, 'run') as run:
        assert drive_duplicates.main() == 0
        assert '--drive-use-trash=false' in run.call_args.args
        assert run.call_args.args[2] == 'skip'
    events = [json.loads(line) for line in (tmp_path / 'events.jsonl').read_text().splitlines()]
    assert [event['drive_id'] for event in events] == ['remove']


def test_wizard_selects_writable_drive_and_generates_matching_commands(tmp_path):
    import wizard
    values = {'provider': 'gdrive', 'job': 'photos-drive', 'source': '/data/photos',
              'state': str(tmp_path), 'exclude': str(tmp_path / 'exclude.txt'),
              'require_mount': False, 'options': {}}
    with patch.object(wizard, 'remote_names', return_value=['read', 'write']), \
         patch.object(wizard, 'drive_remotes', return_value=['read', 'write']), \
         patch.object(wizard, 'destination_error', side_effect=lambda value: 'read-only' if value.startswith('read:') else None), \
         patch.object(wizard, 'backend_type', return_value='drive'), \
         patch.object(wizard, 'drive_scope', return_value='drive.file'), \
         patch.object(wizard, 'interactive_menu', return_value=0), \
         patch.object(wizard, 'ask', return_value='photos'), \
         patch.object(drive_dest, 'preview_inventory', return_value=[]), \
         patch.object(drive_dest, 'free_bytes', return_value=123):
        wizard.choose_destination(values)
    assert values['dest'] == 'write:photos'
    assert '--dest write:photos' in wizard.commands(values)
    assert '--dest write:photos' in wizard.plan_command(values)


def test_plan_refuses_read_only_destination_before_listing(tmp_path):
    import plan
    with patch.object(sys, 'argv', ['plan', str(tmp_path), 'g:backup']), \
         patch.object(drive_dest, 'is_drive', return_value=True), \
         patch.object(plan.BACKUP, 'destination_error', return_value='Drive scope drive.readonly cannot write'), \
         patch.object(drive_dest, 'preview_inventory') as listing:
        with pytest.raises(SystemExit) as error:
            plan.main()
        assert error.value.code == 2
        listing.assert_not_called()


def test_plan_low_space_refusal_and_override(tmp_path, capsys):
    import plan
    (tmp_path / 'file').write_bytes(b'123')
    with patch.object(drive_dest, 'is_drive', return_value=True), \
         patch.object(plan.BACKUP, 'destination_error', return_value=None), \
         patch.object(endpoint_defaults, 'backend_type', return_value='drive'), \
         patch.object(drive_dest, 'preview_inventory', return_value=[]), \
         patch.object(drive_dest, 'free_bytes', return_value=1):
        with patch.object(sys, 'argv', ['plan', str(tmp_path), 'g:backup']):
            with pytest.raises(SystemExit):
                plan.main()
        with patch.object(sys, 'argv', ['plan', str(tmp_path), 'g:backup', '--accept-low-space']):
            plan.main()
    output = capsys.readouterr().err
    assert 'VERIFICATION_MODE\thash' in output
    assert 'moved to Drive trash' in output
    assert '4 transfers, 8 checkers' in output


def test_phase_classifies_only_this_copy_process_log(tmp_path):
    from types import SimpleNamespace
    excludes = tmp_path / 'exclude.txt'
    excludes.write_bytes(b'')
    backup.status(tmp_path, source=str(tmp_path / 'source'), destination='g:backup')
    def process(command, *, stdout, **kwargs):
        stdout.write('Received upload limit error: User rate limit exceeded.\n')
        stdout.flush()
        return SimpleNamespace(returncode=7, poll=lambda: 7)
    with patch.object(backup.subprocess, 'Popen', side_effect=process):
        result = backup.run_phase(tmp_path, 'final_copy',
            ['rclone', 'copy', '--drive-stop-on-upload-limit'], excludes, b'')
    assert result == 'upload_limit'
    assert 'Drive upload-limit response:' in (tmp_path / 'runner.log').read_text()
