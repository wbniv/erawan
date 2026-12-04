"""Wizard command generation and provider-check behavior without cloud access."""

from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import wizard  # noqa: E402
from backup import bind_job, validate_job_arguments  # noqa: E402


class WizardTests(unittest.TestCase):
    def test_ssh_wizard_run_command_carries_verified_host_key(self):
        values = {'provider': 'ssh', 'job': 'images', 'source': '/data/images',
                  'dest': 'ssh://will@peer.example/srv/backups/images',
                  'exclude': '/tmp/images.exclude', 'require_mount': False,
                  'options': {}, 'verify_mode': 'hash', 'delete_source': False,
                  'ssh_host_key': 'SHA256:example'}
        run = shlex.split(wizard.commands(values).replace('\\\n', ''))
        self.assertIn('--accept-ssh-host-key', run)
        self.assertEqual(run[run.index('--accept-ssh-host-key') + 1],
                         'SHA256:example')
        self.assertIn('--verify-mode', run)
        self.assertNotIn('--delete-source-after-verify', run)

    def test_quit_is_clean_and_starts_no_backup(self):
        output, diagnostic = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', ['wizard.py']), \
             patch.object(sys, 'stdin', io.StringIO(':quit\n')), \
             redirect_stdout(output), redirect_stderr(diagnostic):
            self.assertEqual(wizard.main(), 0)
        self.assertEqual(output.getvalue(), '')
        self.assertIn('no backup started', diagnostic.getvalue())

    def test_unicode_heading_can_use_true_color_and_disable_it(self):
        with patch.object(wizard, 'COLOR_MODE', 'always'):
            self.assertIn('\x1b[38;2;', wizard.paint('🧙', 'heading'))
        with patch.object(wizard, 'COLOR_MODE', 'never'):
            self.assertEqual(wizard.paint('🧙', 'heading'), '🧙')

    def test_curses_menu_moves_with_arrows_and_confirms_with_enter(self):
        class Screen:
            def __init__(self):
                self.keys = iter((wizard.curses.KEY_DOWN, 10))
                self.lines = []

            def keypad(self, _enabled):
                pass

            def erase(self):
                self.lines.clear()

            def getmaxyx(self):
                return 20, 80

            def addnstr(self, row, _column, value, _limit, _attribute):
                self.lines.append((row, value))

            def refresh(self):
                pass

            def getch(self):
                return next(self.keys)

        screen = Screen()
        with patch.object(wizard.curses, 'curs_set'), \
             patch.object(wizard.curses, 'has_colors', return_value=False):
            self.assertEqual(wizard.menu_screen(
                screen, '1/6 · Choose destination', ['Cloudflare R2', 'AWS S3']), 1)
        self.assertIn((5, '  ❯ AWS S3'), screen.lines)

    def test_selected_menu_row_uses_reverse_video_even_with_colour(self):
        # Black on cyan plus bold came out grey on cyan in Konsole: unreadable.
        drawn = []

        class Screen:
            def keypad(self, _enabled):
                pass

            def erase(self):
                drawn.clear()

            def getmaxyx(self):
                return 20, 80

            def addnstr(self, _row, _column, value, _limit, attribute):
                drawn.append((value, attribute))

            def refresh(self):
                pass

            def getch(self):
                return 10

        with patch.object(wizard.curses, 'curs_set'), \
             patch.object(wizard.curses, 'has_colors', return_value=True), \
             patch.object(wizard.curses, 'start_color'), \
             patch.object(wizard.curses, 'use_default_colors'), \
             patch.object(wizard.curses, 'init_pair') as init_pair, \
             patch.object(wizard.curses, 'color_pair', return_value=1 << 8), \
             patch.object(wizard, 'COLOR_MODE', 'always'):
            wizard.menu_screen(Screen(), 'Verify and retain', ['Auto', 'Size only'])
        self.assertEqual(dict(drawn)['  ❯ Auto'],
                         wizard.curses.A_REVERSE | wizard.curses.A_BOLD)
        for call in init_pair.call_args_list:
            self.assertEqual(call.args[2], -1, 'no palette background for menu rows')

    def test_provider_menu_switches_provider_without_a_numbered_prompt(self):
        values = {'provider': 'r2', 'remote': 'r2', 'bucket': 'old-bucket',
                  'dest': 'r2:old-bucket/photos'}
        with patch.object(wizard, 'interactive_menu', return_value=1), \
             patch.object(wizard, 'ask', side_effect=AssertionError('text prompt used')), \
             redirect_stderr(io.StringIO()):
            wizard.choose_provider(values)
        self.assertEqual(values['provider'], 's3')
        self.assertNotIn('remote', values)
        self.assertNotIn('dest', values)

    def test_r2_bucket_error_explains_dot_and_suggests_a_valid_name(self):
        entered = '202610121855.will-latitude5320'
        self.assertFalse(wizard.valid_bucket(entered, 'r2'))
        message = wizard.bucket_name_help(entered, 'r2')
        self.assertIn('dots are not allowed', message)
        self.assertIn('202610121855-will-latitude5320', message)
        self.assertEqual(wizard.bucket_name_suggestion(entered, 'r2'),
                         '202610121855-will-latitude5320')
        self.assertTrue(wizard.valid_bucket('202610121855-will-latitude5320', 'r2'))

    def exercise(self, provider, source, excludes, *, bucket_ok=True):
        remote = 'r2' if provider == 'r2' else 'aws-s3'
        settings = {'type': 's3', 'provider': 'Cloudflare' if provider == 'r2' else 'AWS',
                    'profile': 'archive' if provider == 's3' else '', 'region': 'us-east-2'}
        answers = (["1" if provider == 'r2' else '2', '', 'example-backup',
                    'photos-2026'] + (['', ''] if provider == 's3' else []) +
                   [str(source), 'photos', '', str(excludes)] +
                   (['n'] if wizard.infer_source_mount(source) else []) +
                   ['', '', '', '', '', '', '', '', ''])
        # advanced, window, cap, chunk, concurrency, storage class, verification, probe, review
        output, diagnostic, calls = io.StringIO(), io.StringIO(), []

        def fake_run(argv, **_kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0 if bucket_ok else 1,
                                               stdout=b'', stderr=b'')

        with tempfile.TemporaryDirectory() as state_home, \
             patch.dict(os.environ, {'XDG_STATE_HOME': state_home, 'NO_COLOR': '1'}), \
             patch.object(sys, 'argv', ['wizard.py']), \
             patch.object(sys, 'stdin', io.StringIO('\n'.join(answers) + '\n')), \
             patch.object(wizard, 'remote_names', return_value=[remote]), \
             patch.object(wizard, 'remote_settings', return_value=settings), \
             patch.object(wizard, 'run_command', side_effect=fake_run), \
             patch.object(wizard.shutil, 'which', side_effect=lambda name:
                          '/usr/bin/tool' if name in ('rclone', 'aws') else None), \
             redirect_stdout(output), redirect_stderr(diagnostic):
            code = wizard.main()
            self.assertFalse(excludes.exists())
            self.assertFalse((Path(state_home) / 'erawan/photos').exists())
        return code, output.getvalue(), diagnostic.getvalue(), calls

    def test_r2_prints_a_quoted_command_without_creating_job_files(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'My Photos'
            source.mkdir()
            excludes = Path(directory) / 'photos exclude.txt'
            code, output, diagnostic, calls = self.exercise('r2', source, excludes)
            self.assertEqual(code, 0)
            self.assertIn('🧙 Erawan wizard', diagnostic)
            self.assertIn('Bucket listing works: r2:example-backup', diagnostic)
            self.assertIn('# Read-only action preview', output, diagnostic)
            plan_text = output.split('# Read-only action preview\n', 1)[1].splitlines()[0]
            plan = shlex.split(plan_text)
            self.assertEqual(Path(plan[0]).resolve(), BIN / 'erawan')
            self.assertEqual(plan[1:6], ['backup', 'plan', '--job', 'photos', '--source'])
            run_text = output.split('# Run command\n', 1)[1]
            command = shlex.split(run_text.replace('\\\n', ''))
            self.assertEqual(Path(command[0]).resolve(), BIN / 'erawan')
            self.assertEqual(command[1:3], ['backup', 'run'])
            self.assertEqual(command[command.index('--source') + 1], str(source))
            self.assertEqual(command[command.index('--exclude-file') + 1], str(excludes))
            self.assertNotIn('Task is missing', diagnostic)
            self.assertEqual(calls, [['rclone', 'lsf', 'r2:example-backup',
                                      '--max-depth', '1']])

    def test_s3_checks_profile_and_prints_same_runner_options(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'photos'
            source.mkdir()
            code, output, diagnostic, calls = self.exercise(
                's3', source, Path(directory) / 'photos.exclude')
            self.assertEqual(code, 0)
            self.assertIn('AWS profile identity check succeeded', diagnostic)
            self.assertIn('--dest aws-s3:example-backup/photos-2026', output)
            self.assertTrue(any(command[:3] == ['aws', 'sts', 'get-caller-identity']
                                for command in calls))
            self.assertTrue(any(command[:2] == ['rclone', 'lsf'] for command in calls))
            self.assertFalse(any(command[:2] == ['rclone', 'rcat'] for command in calls))

    def test_failed_bucket_check_labels_command_draft(self):
        for provider in ('r2', 's3'):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / 'photos'
                source.mkdir()
                code, output, diagnostic, calls = self.exercise(
                    provider, source, Path(directory) / 'photos.exclude', bucket_ok=False)
                self.assertEqual(code, 1)
                self.assertIn('# DRAFT', output)
                self.assertIn('NOT READY', diagnostic)
                self.assertFalse(any(call[:2] == ['rclone', 'rcat'] for call in calls))

    def test_missing_remote_and_existing_binding_are_rejected_without_writes(self):
        values = {'provider': 'r2', 'remote': 'missing', 'bucket': 'example-backup',
                  'profile': '', 'dest': 'missing:example-backup/photos'}
        diagnostic = io.StringIO()
        with patch.object(wizard, 'remote_settings', return_value={}), \
             patch.object(wizard.shutil, 'which', return_value='/usr/bin/tool'), \
             redirect_stderr(diagnostic):
            wizard.verify(values)
        self.assertIn('remote is missing', diagnostic.getvalue())
        self.assertTrue(values['failures'])

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            state = root / 'state'
            state.mkdir()
            excludes = root / 'exclude'
            bind_job(state, source, 'r2:example-backup/one', excludes, False)
            previous = (state / 'job.json').read_bytes()
            with self.assertRaisesRegex(ValueError, 'different backup job'):
                validate_job_arguments(source, state, excludes,
                                       'r2:example-backup/two', False)
            self.assertEqual((state / 'job.json').read_bytes(), previous)

    def test_new_remote_destination_checks_existing_ancestor(self):
        values = {'provider': 'remote', 'remote': 'sftp-home',
                  'dest': 'sftp-home:/srv/new/photos'}
        calls = []

        def list_remote(argv, **_kwargs):
            calls.append(argv)
            code = 0 if argv[2] == 'sftp-home:/srv' else 1
            return subprocess.CompletedProcess(argv, code, stdout=b'', stderr=b'')

        diagnostic = io.StringIO()
        with patch.object(wizard, 'remote_settings', return_value={'type': 'sftp'}), \
             patch.object(wizard.shutil, 'which', return_value='/usr/bin/tool'), \
             patch.object(wizard, 'run_command', side_effect=list_remote), \
             patch.object(wizard, 'yes_no', return_value=False), \
             redirect_stderr(diagnostic):
            wizard.verify(values)
        self.assertEqual(values['failures'], [])
        self.assertEqual([call[2] for call in calls],
                         ['sftp-home:/srv/new/photos', 'sftp-home:/srv/new',
                          'sftp-home:/srv'])
        self.assertIn('creation permission is untested', diagnostic.getvalue())

    def test_ftp_wizard_reprompts_for_unavailable_hash_mode(self):
        values = {'provider': 'remote', 'source': '/data/photos',
                  'dest': 'legacy-ftp:archive/photos'}
        diagnostic = io.StringIO()
        with patch.object(wizard, 'interactive_menu', side_effect=[2, 3]) as menu, \
             patch.object(wizard, 'backend_type', return_value='ftp'), \
             patch.object(wizard, 'yes_no', return_value=False), \
             redirect_stderr(diagnostic):
            wizard.choose_verification(values)
        self.assertEqual(menu.call_count, 2)
        self.assertEqual(values['verify_mode'], 'content')
        self.assertIn('FTP has no backend hashes', diagnostic.getvalue())

    def test_remote_metadata_does_not_return_credentials(self):
        output = (b'[r2]\ntype = s3\nprovider = Cloudflare\n'
                  b'access_key_id = PRIVATE\nsecret_access_key = SECRET\n')
        result = subprocess.CompletedProcess(['rclone'], 0, stdout=output)
        with patch.object(wizard, 'run_command', return_value=result):
            settings = wizard.remote_settings('r2')
        self.assertEqual(settings['provider'], 'Cloudflare')
        self.assertNotIn('SECRET', repr(settings))
        self.assertNotIn('PRIVATE', repr(settings))

    def test_bucket_failures_are_actionable_without_echoing_remote_errors(self):
        cases = ((b'NoSuchBucket: private-host', 'Bucket not found'),
                 (b'InvalidAccessKeyId: PRIVATE', 'Authentication failed'),
                 (b'AccessDenied: PRIVATE', 'Bucket listing denied'),
                 (b'AuthorizationHeaderMalformed: PRIVATE', 'Bucket region'))
        for error, expected in cases:
            with self.subTest(error=error):
                result = subprocess.CompletedProcess(['rclone'], 1, stderr=error)
                reason = wizard.bucket_failure_reason(result, 's3')
                self.assertIn(expected, reason)
                self.assertNotIn('PRIVATE', reason)

    def test_mount_choice_is_included_only_when_selected(self):
        values = {'job': 'photos', 'source': '/media/Photos',
                  'dest': 'r2:example-backup/photos', 'exclude': '/home/user/photos.exclude',
                  'require_mount': True}
        run_command = wizard.commands(values)
        self.assertEqual(shlex.split(run_command)[-1], '--require-mount')
        values['require_mount'] = False
        self.assertNotIn('--require-mount', wizard.commands(values))

    def test_new_runner_options_appear_in_wizard_run_and_plan_commands(self):
        values = {'job': 'photos', 'source': '/data/photos',
                  'dest': 'r2:example-backup/photos', 'exclude': '/home/user/photos.exclude',
                  'require_mount': False,
                  'options': {'one_file_system': True, 'min_size': '10MiB',
                              'max_age': '12w', 'max_prune_files': '50',
                              'transfers': '8', 'bwlimit': '8M'}}
        run = wizard.commands(values)
        self.assertIn('--one-file-system', run)
        self.assertIn('--min-size 10MiB', run)
        self.assertIn('--max-prune-files 50', run)
        self.assertIn('--transfers 8', run)
        self.assertIn('--bwlimit 8M', run)
        plan = wizard.plan_command(values)
        self.assertIn('--min-size 10MiB', plan)
        self.assertIn('--one-file-system', plan)
        self.assertNotIn('--bwlimit', plan)
        self.assertNotIn('--max-prune-files', plan)

    def test_local_wizard_prints_guarded_content_verified_source_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            mount = root / 'card'
            mount.mkdir()
            dest = mount / 'photos'
            excludes = root / 'photos.exclude'
            answers = [str(dest), '', '', str(source), 'photos', '', str(excludes),
                       'n', '', '', '', 'content', 'yes', '']
            output, diagnostic = io.StringIO(), io.StringIO()
            with patch.object(sys, 'argv', ['wizard.py', '--destination', 'local']), \
                 patch.object(sys, 'stdin', io.StringIO('\n'.join(answers) + '\n')), \
                 patch.object(wizard, 'infer_destination_mount', return_value=mount), \
                 patch.object(wizard, 'check_local_destination', return_value=1), \
                 patch.object(wizard, 'validate_job_arguments'), \
                 patch.object(wizard.shutil, 'which', return_value='/usr/bin/tool'), \
                 redirect_stdout(output), redirect_stderr(diagnostic):
                self.assertEqual(wizard.main(), 0)
            self.assertIn('--dest-mount', output.getvalue())
            self.assertIn('--verify-mode content', output.getvalue())
            self.assertIn('--delete-source-after-verify', output.getvalue())
            self.assertIn('DESTINATION', diagnostic.getvalue().upper())
            self.assertFalse(excludes.exists())
            self.assertFalse(dest.exists())

    def test_resume_uses_saved_binding_and_state_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            (source / 'one.txt').write_text('one')
            state = root / 'custom state'
            state.mkdir()
            excludes = root / 'exclude.txt'
            excludes.write_text('')
            bind_job(state, source, 'r2:example-backup/photos', excludes, False)
            (state / 'options.json').write_text('{"transfers": 8}')
            (state / 'status.json').write_text(
                '{"verification_mode": "hash", "delete_source_after_verify": false}')
            (state / 'all.nul').write_bytes(b'one.txt\0')
            answers = ['', '', '', '', '', '', '', '', '']
            # limits, window, cap, chunk, concurrency, storage class, verification, probe, review
            output, diagnostic = io.StringIO(), io.StringIO()
            settings = {'type': 's3', 'provider': 'Cloudflare'}
            fake = subprocess.CompletedProcess(['rclone'], 0, stdout=b'', stderr=b'')
            with patch.object(sys, 'argv', ['wizard.py', '--resume-state-dir', str(state)]), \
                 patch.object(sys, 'stdin', io.StringIO('\n'.join(answers) + '\n')), \
                 patch.object(wizard, 'remote_settings', return_value=settings), \
                 patch.object(wizard, 'run_command', return_value=fake), \
                 patch.object(wizard.shutil, 'which', return_value='/usr/bin/tool'), \
                 redirect_stdout(output), redirect_stderr(diagnostic):
                self.assertEqual(wizard.main(), 0)
            self.assertIn(f'--state-dir {shlex.quote(str(state))}', output.getvalue())
            self.assertIn('--verify-mode hash', output.getvalue())
            self.assertIn('saved catalog and cursor', diagnostic.getvalue())
            self.assertEqual((state / 'all.nul').read_bytes(), b'one.txt\0')

    def test_new_job_preview_names_the_job_or_state_dir_the_run_command_uses(self):
        values = {'job': 'photos', 'source': '/data/photos', 'dest': 'r2:bucket/photos',
                  'exclude': '/home/will/photos.exclude', 'require_mount': False}
        plan = shlex.split(wizard.plan_command(values))
        run = shlex.split(wizard.commands(values))
        self.assertEqual(plan[plan.index('--job') + 1], run[run.index('--job') + 1])
        self.assertNotIn('--state-dir', plan)
        custom = shlex.split(wizard.plan_command({**values, 'state_dir': '/srv/state/photos'}))
        self.assertEqual(custom[custom.index('--state-dir') + 1], '/srv/state/photos')
        self.assertNotIn('--job', custom)

    def test_parent_workspace_commands_use_direct_entry_point(self):
        values = {'mode': 'resume', 'job': 'photos', 'source': '/data/photos',
                  'dest': 'r2:bucket/photos', 'exclude': '/home/will/photos.exclude',
                  'require_mount': False, 'verify_mode': 'none'}
        with patch.object(os, 'getcwd', return_value=str(wizard.PROJECT.parent)):
            run = wizard.commands(values)
            plan = wizard.plan_command(values)
        prefix = str(wizard.PROJECT / 'bin/erawan')
        self.assertTrue(run.startswith(prefix + ' backup run --job photos'))
        self.assertTrue(plan.startswith(prefix + ' backup plan --job photos'))
        self.assertIn('--no-verify', plan)

    def test_wizard_prints_bare_command_when_entry_point_is_on_path(self):
        with tempfile.TemporaryDirectory() as directory:
            link = Path(directory) / 'erawan'
            link.symlink_to(wizard.PROJECT / 'bin/erawan')
            with patch.dict(os.environ, {'PATH': directory}):
                self.assertEqual(wizard.direct_prefix('run')[:3],
                                 ['erawan', 'backup', 'run'])

    def test_verification_choices_gate_source_deletion(self):
        for provider, selected, expected_mode, expected_delete in (
                ('local', 0, 'content', True), ('r2', 0, 'auto', False),
                ('r2', 1, 'size', False), ('r2', 2, 'hash', False),
                ('r2', 3, 'content', True), ('local', 4, 'none', False)):
            with self.subTest(provider=provider, selected=selected), \
                 patch.object(wizard, 'interactive_menu', return_value=selected), \
                 patch.object(wizard, 'yes_no', return_value=True) as yes_no, \
                 redirect_stderr(io.StringIO()):
                values = {'provider': provider, 'delete_source': True}
                wizard.choose_verification(values)
                self.assertEqual(values['delete_source'], expected_delete)
                if expected_delete:
                    self.assertEqual(values['verify_mode'], expected_mode)
                    yes_no.assert_called_once()
                else:
                    yes_no.assert_not_called()

    def test_optional_probe_uses_selected_prefix_and_checks_readback(self):
        calls = []

        def fake_run(argv, *, input_data=None, **_kwargs):
            calls.append(argv)
            if argv[1] == 'rcat':
                self.assertEqual(len(input_data), 64)
                self.assertTrue(argv[2].startswith(
                    'r2:example-backup/photos-2026/.erawan-wizard-probe-'))
                fake_run.payload = input_data
                return subprocess.CompletedProcess(argv, 0, stdout=b'')
            if argv[1] == 'cat':
                return subprocess.CompletedProcess(argv, 0, stdout=fake_run.payload)
            return subprocess.CompletedProcess(argv, 0, stdout=b'')

        with patch.object(wizard, 'run_command', side_effect=fake_run):
            self.assertIsNone(wizard.probe_write('r2:example-backup/photos-2026'))
        self.assertEqual([call[1] for call in calls], ['rcat', 'cat', 'deletefile'])
        self.assertEqual(calls[0][2], calls[1][2])
        self.assertEqual(calls[0][2], calls[2][2])

    def test_optional_probe_reports_cleanup_failure_with_exact_key(self):
        def fake_run(argv, *, input_data=None, **_kwargs):
            if argv[1] == 'rcat':
                fake_run.payload = input_data
            result = 1 if argv[1] == 'deletefile' else 0
            return subprocess.CompletedProcess(argv, result,
                                               stdout=fake_run.payload if argv[1] == 'cat' else b'')

        with patch.object(wizard, 'run_command', side_effect=fake_run):
            issue = wizard.probe_write('r2:example-backup/photos-2026')
        self.assertIn('Could not confirm cleanup of r2:example-backup/photos-2026/', issue)


    def test_schedule_step_saves_a_window_and_passes_it_to_run_and_plan(self):
        values = {'job': 'photos', 'source': '/data/photos',
                  'dest': 'r2:example-backup/photos', 'exclude': '/home/user/photos.exclude',
                  'require_mount': False, 'options': {'bwlimit': '8M'}}
        diagnostic = io.StringIO()
        answers = ['Mon-Fri 22:00-7:00', '', 'Mon-Fri 22:00-07:00; Sat-Sun 00:00-24:00',
                   'Asia/Bangkok', 'later', 'hard', '', '', '', '']  # ..., cap, chunk, parts, class
        with patch.object(sys, 'stdin', io.StringIO('\n'.join(answers) + '\n')), \
             patch.dict(os.environ, {'NO_COLOR': '1', 'TZ': 'Asia/Bangkok'}), \
             redirect_stderr(diagnostic):
            wizard.choose_schedule(values)
        text = diagnostic.getvalue()
        self.assertIn('5/8 · When may this job transfer?', text)
        self.assertIn('Bandwidth       8M', text)
        self.assertIn("✗ 'Mon-Fri 22:00-7:00': '7:00' is not a time", text)
        self.assertIn('✗ Enter soft or hard.', text)
        self.assertIn('✓ Run window: Mon-Fri 22:00-07:00; Sat-Sun 00:00-24:00 · Asia/Bangkok '
                      '(UTC+07:00) · end hard', text)
        self.assertIn('Stopping ends the running files. They restart from the beginning; '
                      'finished files are never sent again.', text)
        self.assertIn('Whether a cloud upload can resume has not been verified', text)
        self.assertEqual({key: values['options'][key] for key in ('window', 'zone', 'window_end')},
                         {'window': 'Mon-Fri 22:00-07:00; Sat-Sun 00:00-24:00',
                          'zone': 'Asia/Bangkok', 'window_end': 'hard'})
        run = shlex.split(wizard.commands(values).replace('\\\n', ''))
        self.assertEqual(run[run.index('--window') + 1], 'Mon-Fri 22:00-07:00; Sat-Sun 00:00-24:00')
        self.assertEqual(run[run.index('--zone') + 1], 'Asia/Bangkok')
        self.assertEqual(run[run.index('--window-end') + 1], 'hard')
        plan = shlex.split(wizard.plan_command(values))
        self.assertEqual(plan[plan.index('--window') + 1], 'Mon-Fri 22:00-07:00; Sat-Sun 00:00-24:00')
        self.assertNotIn('--bwlimit', plan)

    def test_blank_window_adds_nothing_and_resume_off_removes_it(self):
        values = {'job': 'photos', 'source': '/s', 'dest': 'r2:b/p', 'exclude': '/e',
                  'require_mount': False, 'options': {}}
        with patch.object(sys, 'stdin', io.StringIO('\n\n\n\n\n')), redirect_stderr(io.StringIO()):
            wizard.choose_schedule(values)
        self.assertNotIn('--window', wizard.commands(values))
        self.assertNotIn('--daily-cap', wizard.commands(values))
        self.assertNotIn('--zone', wizard.plan_command(values))
        values.update(mode='resume', options={'window': '01:00-07:00', 'zone': 'UTC',
                                              'window_end': 'soft'})
        with patch.object(sys, 'stdin', io.StringIO('off\n\n\n\n\n')), redirect_stderr(io.StringIO()):
            wizard.choose_schedule(values)
        run = wizard.commands(values)
        self.assertIn('--window off', run)
        self.assertNotIn('--zone', run)
        self.assertIn('--window off', wizard.plan_command(values))

    def test_schedule_step_saves_a_daily_cap_without_a_window(self):
        values = {'job': 'photos', 'source': '/s', 'dest': 'r2:b/p', 'exclude': '/e',
                  'require_mount': False, 'options': {}}
        diagnostic = io.StringIO()
        answers = ['', 'lots', '0', '50GiB', 'Asia/Bangkok', '', '', '']
        with patch.object(sys, 'stdin', io.StringIO('\n'.join(answers) + '\n')), \
             patch.dict(os.environ, {'NO_COLOR': '1', 'TZ': 'UTC'}), \
             redirect_stderr(diagnostic):
            wizard.choose_schedule(values)
        text = diagnostic.getvalue()
        self.assertIn('✗ Daily cap: Invalid size', text)
        self.assertIn('✗ Daily cap: must be at least 1 byte', text)
        self.assertIn('✓ Daily cap: 50GiB per local day (Asia/Bangkok) · copies run one file '
                      'at a time (transfers 1) so the cap holds', text)
        self.assertIn('counts completed files only', text)
        self.assertIn('A file larger than the cap never transfers', text)
        run = shlex.split(wizard.commands(values).replace('\\\n', ''))
        self.assertEqual(run[run.index('--daily-cap') + 1], '50GiB')
        self.assertEqual(run[run.index('--zone') + 1], 'Asia/Bangkok')
        self.assertNotIn('--window', run)
        plan = shlex.split(wizard.plan_command(values))
        self.assertEqual(plan[plan.index('--daily-cap') + 1], '50GiB')
        values.update(mode='resume')
        with patch.object(sys, 'stdin', io.StringIO('\noff\n\n\n\n')), redirect_stderr(io.StringIO()):
            wizard.choose_schedule(values)
        self.assertEqual(wizard.window_options(values), [['--daily-cap', 'off']])


    def test_multipart_control_for_s3_with_memory_line_and_off(self):
        import multipart
        values = {'job': 'photos', 'source': '/s', 'dest': 'r2:b/p', 'exclude': '/e',
                  'provider': 'r2', 'require_mount': False, 'options': {}}
        diagnostic = io.StringIO()
        answers = ['', '', '4MiB', '64MiB', '0', '4', 'glacier', 'standard_ia']
        # window, cap, chunk x2, parts x2, storage class x2
        with patch.object(sys, 'stdin', io.StringIO('\n'.join(answers) + '\n')), \
             patch.object(wizard, 'memory_available', lambda: 12 * 2 ** 30), \
             patch.dict(os.environ, {'NO_COLOR': '1'}), redirect_stderr(diagnostic):
            wizard.choose_schedule(values)
        text = diagnostic.getvalue()
        self.assertIn("✗ --chunk-size 4MiB is below S3's 5 MiB minimum part size", text)
        self.assertIn('✗ --upload-concurrency must be 1 or more', text)
        self.assertIn('Multipart       chunk 64 MiB × 4 parts at once × 16 files = 4.0 GiB of '
                      'memory · 12.0 GiB available ✗', text)
        self.assertIn('✗ refused: 4.0 GiB is more than a quarter of the 12.0 GiB available', text)
        self.assertIn('add --accept-memory to that run', text)
        run = shlex.split(wizard.commands(values).replace('\\\n', ''))
        self.assertEqual(run[run.index('--chunk-size') + 1], '64MiB')
        self.assertEqual(run[run.index('--upload-concurrency') + 1], '4')
        self.assertNotIn('--accept-memory', run)  # a per-run override, never printed
        self.assertIn('--chunk-size 64MiB', wizard.plan_command(values))
        self.assertIn('--storage-class glacier is not one of STANDARD, STANDARD_IA', text)
        self.assertIn('Infrequent Access (STANDARD_IA) suits backups', text)
        self.assertEqual(run[run.index('--storage-class') + 1], 'STANDARD_IA')
        self.assertIn('--storage-class STANDARD_IA', wizard.plan_command(values))
        # A warning case, and the control is absent for a local destination.
        values['options'] = {'chunk_size': '16MiB', 'upload_concurrency': '8'}
        warn = io.StringIO()
        with patch.object(wizard, 'memory_available', lambda: 64 * 2 ** 30), \
             patch.dict(os.environ, {'NO_COLOR': '1'}), redirect_stderr(warn):
            self.assertEqual(wizard.memory_lines(values), 'warn')
        self.assertIn('2.0 GiB of memory · 64.0 GiB available ⚠', warn.getvalue())
        self.assertIn('⚠ 2.0 GiB of upload buffers is above 1 GiB', warn.getvalue())
        local = {'job': 'p', 'source': '/s', 'dest': '/mnt/card/p', 'exclude': '/e',
                 'provider': 'local', 'require_mount': False, 'options': {}}
        quiet = io.StringIO()
        with patch.object(sys, 'stdin', io.StringIO('\n\n')), redirect_stderr(quiet):
            wizard.choose_schedule(local)
        self.assertNotIn('Multipart', quiet.getvalue())
        self.assertNotIn('Storage class', quiet.getvalue())
        values.update(mode='resume')
        with patch.object(sys, 'stdin', io.StringIO('\n\noff\noff\noff\n')), \
             patch.object(wizard, 'memory_available', lambda: None), \
             redirect_stderr(io.StringIO()):
            wizard.choose_schedule(values)
        self.assertIn('--chunk-size off', wizard.commands(values))
        self.assertIn('--upload-concurrency off', wizard.commands(values))
        self.assertIn('--storage-class off', wizard.commands(values))
        self.assertIn('--storage-class off', wizard.plan_command(values))


class RootDestWizardTests(unittest.TestCase):
    """The wizard offers --allow-root-dest for a folder on the system disk, default no."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name).resolve()
        self.home = self.root / 'home'
        (self.home / 'Backups').mkdir(parents=True)
        self.patches = [patch.dict(os.environ, {'HOME': str(self.home)}),
                        patch.object(Path, 'is_mount', lambda path: path == Path('/')),
                        patch.object(sys.modules['backup'], 'FSTAB', self.root / 'no-fstab')]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.directory.cleanup()

    def choose(self, paths, answers):
        values, asked = {}, []

        def yes_no(label, default=False):
            asked.append((label, default))
            return answers.pop(0)
        output = io.StringIO()
        with patch.object(wizard, 'interactive_menu', return_value=None), \
             patch.object(wizard, 'ask', side_effect=[str(path) for path in paths]), \
             patch.object(wizard, 'yes_no', side_effect=yes_no), \
             redirect_stdout(output), redirect_stderr(output):
            wizard.choose_local_destination(values)
        return values, asked, output.getvalue()

    def test_offered_with_default_no_and_added_to_both_commands(self):
        dest = self.home / 'Backups' / 'documents'
        values, asked, output = self.choose([dest], [True])
        self.assertEqual(asked, [('Back up to the system disk anyway (adds --allow-root-dest)?',
                                  False)])
        self.assertEqual((values['dest'], values['allow_root_dest']), (str(dest), True))
        self.assertNotIn('dest_mount', values)
        self.assertIn('is on the system disk (the root filesystem)', output)
        self.assertIn(f'On the system disk by choice: {dest}', output)
        values.update(job='documents', source=str(self.home / 'Documents'),
                      exclude=str(self.root / 'exclude.txt'), require_mount=False, options={},
                      provider='local')
        self.assertIn('--allow-root-dest', wizard.commands(values))
        self.assertIn('--allow-root-dest', wizard.plan_command(values))
        values.pop('allow_root_dest')
        self.assertNotIn('--allow-root-dest', wizard.commands(values))

    def test_declined_or_refused_folders_are_asked_again(self):
        first, second = self.home / 'Backups' / 'one', self.home / 'Backups' / 'two'
        values, asked, output = self.choose([first, '/var/tmp/erawan-wizard', second],
                                            [False, True])
        self.assertEqual(len(asked), 2)
        self.assertIn('✗ --allow-root-dest: /var/tmp/erawan-wizard is inside /var, a system folder',
                      output)
        self.assertEqual(values['dest'], str(second))

    def test_a_bound_root_job_validates_only_with_the_flag(self):
        dest = self.home / 'Backups' / 'documents'
        source = self.home / 'Documents'
        source.mkdir()
        state, excludes = self.root / 'state', self.root / 'exclude.txt'
        state.mkdir()
        bind_job(state, source, str(dest), excludes, False, Path('/'))
        self.assertTrue(wizard.json.loads((state / 'job.json').read_text())['allow_root_dest'])
        validate_job_arguments(source, state, excludes, str(dest), False, Path('/'),
                               allow_root=True)
        with self.assertRaisesRegex(ValueError, 'dedicated directory below --dest-mount'):
            validate_job_arguments(source, state, excludes, str(dest), False, Path('/'))


if __name__ == '__main__':
    unittest.main()
