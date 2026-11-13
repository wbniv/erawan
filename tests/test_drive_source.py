"""Google Drive source behaviour, offline: rclone is faked or an alias remote stands in."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import backup  # noqa: E402
import browser  # noqa: E402
import catalog_revision  # noqa: E402
import configure_drive  # noqa: E402
import locations  # noqa: E402
import plan  # noqa: E402
import progress  # noqa: E402
import remote_source  # noqa: E402
import rescan  # noqa: E402
import size_tree  # noqa: E402
import wizard  # noqa: E402
from remote_source import GoogleDriveSource, RemoteSource, source_from_location  # noqa: E402

CLI = BIN / 'erawan'


def rows(*items):
    """lsjson rows: (path, size) pairs, with a Size below zero for a Google document."""
    return [{'Path': path, 'Name': path.rsplit('/', 1)[-1], 'Size': size, 'IsDir': False,
             'ModTime': '2026-11-01T10:00:00Z'} for path, size in items]


class FakeListing:
    """Stands in for ``rclone lsjson --recursive``: records argv, serves fixed rows."""

    def __init__(self, items, returncode=0, stderr=b''):
        self.items, self.returncode, self.stderr = items, returncode, stderr
        self.commands = []

    def popen(self, argv, **options):
        self.commands.append(list(argv))
        options['stderr'].write(self.stderr)
        listing = self

        class Process:
            stdout = io.BytesIO(b'')

            def wait(self):
                return listing.returncode

            def kill(self):
                pass

        return Process()

    def json_array_items(self, stream, cancelled):
        yield from self.items

    def load(self, source, state=None):
        with patch.object(remote_source.subprocess, 'Popen', side_effect=self.popen), \
             patch.object(remote_source, 'json_array_items', side_effect=self.json_array_items):
            return source.load_inventory(state)


class ClassificationTests(unittest.TestCase):
    def listing(self, docs='skip'):
        source = GoogleDriveSource('gdrive:Photos', docs)
        fake = FakeListing(rows(('trip/a.jpg', 5), ('trip/Itinerary.docx', -1),
                                ('trip/Budget.xlsx', -1), ('trip/same.jpg', 3),
                                ('trip/same.jpg', 4), ('trip/triple.txt', 1),
                                ('trip/triple.txt', 2), ('trip/triple.txt', 3),
                                ('top.txt', 7)))
        return source, fake

    def test_google_documents_and_duplicates_are_omitted_with_reasons(self):
        source, fake = self.listing()
        inventory = fake.load(source)
        self.assertEqual(sorted(inventory), ['top.txt', 'trip/a.jpg'])
        self.assertEqual(inventory['trip/a.jpg']['size'], 5)
        self.assertEqual({path: entry['reason'] for path, entry in source.omitted.items()}, {
            'trip/Itinerary.docx': 'google document, not copied',
            'trip/Budget.xlsx': 'google document, not copied',
            'trip/same.jpg': 'duplicate name in folder (2 files)',
            'trip/triple.txt': 'duplicate name in folder (3 files)'})
        self.assertIsNone(source.omitted['trip/Budget.xlsx']['size'])
        self.assertEqual(source.omitted['trip/triple.txt']['size'], 6)
        self.assertEqual(source.omitted_summary(), {
            'google document': {'files': 2, 'names': 2},
            'duplicate name': {'files': 5, 'names': 2}})
        self.assertEqual(source.unsized_paths(), set())

    def test_every_copy_of_a_repeated_name_is_omitted_even_a_document(self):
        source = GoogleDriveSource('gdrive:x')
        FakeListing(rows(('Notes.docx', -1), ('Notes.docx', -1), ('ok.txt', 1))).load(source)
        self.assertEqual(list(source.inventory), ['ok.txt'])
        self.assertEqual(source.omitted['Notes.docx']['kind'], 'duplicate name')
        self.assertEqual(source.omitted['Notes.docx']['size'], 0)

    def test_export_mode_keeps_documents_as_unsized_inventory(self):
        source, fake = self.listing('export')
        inventory = fake.load(source)
        self.assertEqual(inventory['trip/Itinerary.docx']['size'], 0)  # never counted in bytes
        self.assertEqual(source.unsized_paths(), {'trip/Itinerary.docx', 'trip/Budget.xlsx'})
        self.assertEqual(set(source.omitted), {'trip/same.jpg', 'trip/triple.txt'})
        stat_result = (source / 'trip/Budget.xlsx').lstat()
        self.assertEqual(stat_result.st_size, 0)

    def test_saved_inventory_and_omissions_round_trip_through_the_state_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            source, fake = self.listing()
            fake.load(source, state)
            self.assertEqual(json.loads((state / 'source-omitted.json').read_text())
                             ['trip/same.jpg']['files'], 2)
            again = GoogleDriveSource('gdrive:Photos')
            second = FakeListing([])
            second.load(again, state)  # served from the saved files: no rclone call
            self.assertEqual(second.commands, [])
            self.assertEqual(again.omitted, source.omitted)
            self.assertEqual(again.inventory, source.inventory)

    def test_listing_always_carries_the_shortcut_flag_and_exports_add_their_formats(self):
        for docs, extra in (('skip', []),
                            ('export', ['--drive-export-formats', 'docx,xlsx,pptx'])):
            with self.subTest(docs=docs):
                source = GoogleDriveSource('gdrive:Photos', docs)
                fake = FakeListing([])
                fake.load(source)
                self.assertEqual(fake.commands, [
                    ['rclone', 'lsjson', '--recursive', '--links', '--drive-skip-shortcuts',
                     *extra, 'gdrive:Photos']])
                self.assertEqual(source.source_flags(), ['--drive-skip-shortcuts', *extra])

    def test_is_dir_check_uses_the_shortcut_flag(self):
        with patch.object(remote_source.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess([], 0)
            self.assertTrue(GoogleDriveSource('gdrive:Photos').is_dir())
        self.assertEqual(run.call_args.args[0], [
            'rclone', 'lsf', '--drive-skip-shortcuts', 'gdrive:Photos', '--max-depth', '1'])

    def test_expired_sign_in_tells_the_user_how_to_reconnect(self):
        source = GoogleDriveSource('gdrive:Photos')
        fake = FakeListing([], returncode=1,
                           stderr=b"couldn't fetch token: invalid_grant")
        with self.assertRaises(RuntimeError) as caught:
            fake.load(source)
        self.assertIn('Remote source inventory incomplete', str(caught.exception))
        self.assertIn('rclone config reconnect gdrive:', str(caught.exception))
        self.assertFalse(source.inventory_loaded)

    def test_plain_remote_source_is_unchanged(self):
        source = RemoteSource('other:dir')
        fake = FakeListing(rows(('a', -1), ('b', 2)))
        self.assertEqual(fake.load(source)['a']['size'], -1)
        self.assertEqual(fake.commands[0], ['rclone', 'lsjson', '--recursive', '--links',
                                            'other:dir'])
        self.assertEqual(source.source_flags(), [])
        with self.assertRaisesRegex(ValueError, 'Duplicate path'):
            FakeListing(rows(('a', 1), ('a', 2))).load(RemoteSource('other:dir'))

    def test_the_source_class_follows_rclones_backend_type(self):
        with patch.object(remote_source, 'backend_type', return_value='drive'):
            self.assertIsInstance(source_from_location('gdrive:Photos', 'export'),
                                  GoogleDriveSource)
            self.assertEqual(source_from_location('gdrive:Photos', 'export').docs, 'export')
            self.assertEqual(source_from_location('gdrive:Photos').docs, 'skip')
        for kind in ('s3', 'sftp', ''):
            with patch.object(remote_source, 'backend_type', return_value=kind):
                self.assertNotIsInstance(source_from_location('other:x'), GoogleDriveSource)
        with self.assertRaisesRegex(ValueError, 'skip, export'):
            GoogleDriveSource('gdrive:x', 'everything')


class LocationTests(unittest.TestCase):
    CONFIG = (b'[gdrive]\ntype = drive\nscope = drive.readonly\nroot_folder_id = ROOT\n'
              b'team_drive = TEAM\nclient_secret = SECRET\ntoken = {"access_token":"PRIVATE"}\n')

    def shown(self):
        return patch.object(locations.subprocess, 'run', return_value=subprocess.CompletedProcess(
            [], 0, stdout=self.CONFIG))

    def test_drive_fields_join_the_endpoint_identity_without_credentials(self):
        self.assertIn('root_folder_id', locations.IDENTITY_KEYS)
        self.assertIn('team_drive', locations.IDENTITY_KEYS)
        with self.shown():
            identity = locations.remote_metadata('gdrive')
        self.assertEqual(identity, {'type': 'drive', 'root_folder_id': 'ROOT',
                                    'team_drive': 'TEAM'})
        self.assertNotIn('PRIVATE', repr(identity))
        with self.shown():
            self.assertEqual(locations.backend_type('gdrive:Photos'), 'drive')
            self.assertEqual(locations.drive_scope('gdrive'), 'drive.readonly')

    def test_only_the_readonly_scope_counts_as_read_only(self):
        for scope, expected in (('drive.readonly', True), ('drive', False), ('', False),
                                ('drive.readonly,drive.file', False),
                                ('drive.readonly, drive.readonly', True)):
            with self.subTest(scope=scope):
                self.assertEqual(locations.drive_read_only(scope), expected)

    def test_a_drive_remote_without_its_own_client_is_on_the_shared_one(self):
        def config_show(section):
            return patch.object(locations.subprocess, 'run',
                                return_value=subprocess.CompletedProcess(
                                    [], 0, stdout=('[gdrive]\n' + section).encode()))
        for section, expected in (
                ('type = drive\nscope = drive.readonly\ntoken = {"x":"PRIVATE"}\n', True),
                ('type = drive\nclient_id = mine\nclient_secret = PRIVATE\n', False),
                ('type = drive\nservice_account_file = /k.json\n', False),
                ('type = s3\n', False)):
            with self.subTest(section=section), config_show(section):
                self.assertEqual(locations.drive_shared_client('gdrive'), expected)
        with patch.object(locations.subprocess, 'run',
                          return_value=subprocess.CompletedProcess([], 1, stdout=b'')):
            self.assertFalse(locations.drive_shared_client('gdrive'))  # unknown: no warning
        self.assertEqual(locations.shared_client_lines('gdrive'), [
            "gdrive uses rclone's shared Google client, which stops working during 2026.",
            'Switch it to your own client: erawan drive configure --name gdrive --reconnect'])

    def test_folder_id_is_read_from_the_parent_listing(self):
        reply = subprocess.CompletedProcess([], 0, stdout=(
            b'[{"Name":"Other","ID":"zzz","IsDir":true},'
            b'{"Name":"2026","ID":"1aBcD","IsDir":true}]'))
        with patch.object(locations.subprocess, 'run', return_value=reply) as run:
            self.assertEqual(locations.drive_folder_id('gdrive:Photos/2026',
                                                       ['--drive-skip-shortcuts']), '1aBcD')
        self.assertEqual(run.call_args.args[0], [
            'rclone', 'lsjson', '--dirs-only', '--no-modtime', '--no-mimetype',
            '--drive-skip-shortcuts', 'gdrive:Photos'])

    def test_root_folder_id_comes_from_the_config_or_a_backend_query(self):
        with patch.object(locations, 'remote_fields',
                          return_value={'root_folder_id': 'ROOT', 'team_drive': 'TEAM'}), \
             patch.object(locations.subprocess, 'run') as run:
            self.assertEqual(locations.drive_folder_id('gdrive:'), 'ROOT')
        run.assert_not_called()
        with patch.object(locations, 'remote_fields', return_value={'team_drive': 'TEAM'}):
            self.assertEqual(locations.drive_folder_id('gdrive:'), 'TEAM')
        reply = subprocess.CompletedProcess([], 0, stdout=(
            b'[{"id":"a","parents":["MYROOT"]},{"id":"b","parents":["MYROOT"]}]'))
        with patch.object(locations, 'remote_fields', return_value={}), \
             patch.object(locations.subprocess, 'run', return_value=reply) as run:
            self.assertEqual(locations.drive_folder_id('gdrive:'), 'MYROOT')
        self.assertEqual(run.call_args.args[0][:4], ['rclone', 'backend', 'query', 'gdrive:'])

    def test_folder_id_failures_are_explained(self):
        two = b'[{"Name":"x","ID":"1"},{"Name":"x","ID":"2"}]'
        for reply, text in (
                (subprocess.CompletedProcess([], 3, stdout=b'', stderr=b'directory not found'),
                 'directory not found'),
                (subprocess.CompletedProcess([], 0, stdout=b'[{"Name":"y","ID":"1"}]'),
                 'no such folder'),
                (subprocess.CompletedProcess([], 0, stdout=b'[{"Name":"x"}]'), 'no folder ID'),
                (subprocess.CompletedProcess([], 0, stdout=two), '2 folders named'),
                (subprocess.CompletedProcess([], 0, stdout=b'not json'), 'no JSON')):
            with self.subTest(text=text), \
                 patch.object(locations.subprocess, 'run', return_value=reply):
                with self.assertRaisesRegex(RuntimeError, text):
                    locations.drive_folder_id('gdrive:x')
        empty = subprocess.CompletedProcess([], 0, stdout=b'[]')
        with patch.object(locations, 'remote_fields', return_value={}), \
             patch.object(locations.subprocess, 'run', return_value=empty):
            with self.assertRaisesRegex(RuntimeError, 'root is empty'):
                locations.drive_folder_id('gdrive:')


class JobBindingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.state = self.root / 'state'
        self.state.mkdir()
        self.excludes = self.root / 'exclude.txt'
        self.dest = str(self.root / 'dest')
        for patcher in (
                patch.object(backup, 'remote_metadata',
                             return_value={'type': 'drive', 'root_folder_id': 'ROOT'}),
                patch.object(GoogleDriveSource, 'folder_id', side_effect=self.folder_id)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.current_id = 'ID-ONE'

    def folder_id(self):
        return self.current_id

    def bind(self, docs='skip'):
        source = GoogleDriveSource('gdrive:Photos/2026', docs)
        backup.bind_job(self.state, source, self.dest, self.excludes, False)
        return source

    def check(self, docs='skip'):
        backup.check_job_binding(self.state, GoogleDriveSource('gdrive:Photos/2026', docs),
                                 self.dest, self.excludes, False)

    def test_the_folder_id_and_document_mode_are_saved_with_the_job(self):
        self.bind('export')
        saved = json.loads((self.state / 'job.json').read_text())
        self.assertEqual(saved['source_drive_folder_id'], 'ID-ONE')
        self.assertEqual(saved['drive_docs'], 'export')
        self.assertEqual(saved['source_remote_identity']['root_folder_id'], 'ROOT')
        self.check('export')  # an unchanged resume passes

    def test_a_different_folder_id_stops_the_run_and_names_both_ids(self):
        self.bind()
        original = (self.state / 'job.json').read_bytes()
        self.current_id = 'ID-TWO'
        with self.assertRaises(backup.EndpointChanged) as caught:
            self.check()
        message = str(caught.exception)
        self.assertIn('Source Drive folder changed', message)
        self.assertIn('Saved folder ID   ID-ONE', message)
        self.assertIn('Current folder ID ID-TWO', message)
        self.assertEqual((self.state / 'job.json').read_bytes(), original)

    def test_the_folder_id_is_reported_even_when_the_remote_config_also_changed(self):
        self.bind()
        self.current_id = 'ID-TWO'
        with patch.object(backup, 'remote_metadata',
                          return_value={'type': 'drive', 'root_folder_id': 'OTHER'}):
            with self.assertRaisesRegex(backup.EndpointChanged, 'Source Drive folder changed'):
                self.check()

    def test_the_document_mode_is_fixed_for_the_job(self):
        self.bind('skip')
        with self.assertRaisesRegex(ValueError, 'different backup job') as caught:
            self.check('export')
        self.assertNotIsInstance(caught.exception, backup.EndpointChanged)

    def test_a_saved_drive_job_without_the_binding_field_is_refused(self):
        self.bind()
        saved = json.loads((self.state / 'job.json').read_text())
        del saved['source_drive_folder_id'], saved['drive_docs']
        (self.state / 'job.json').write_text(json.dumps(saved))
        with self.assertRaisesRegex(ValueError, 'different backup job') as caught:
            self.check()
        self.assertNotIsInstance(caught.exception, backup.EndpointChanged)

    def test_non_drive_sources_gain_no_drive_fields(self):
        with patch.object(backup, 'remote_metadata', return_value={'type': 'sftp'}):
            backup.bind_job(self.state, RemoteSource('sftp-home:x'), self.dest,
                            self.excludes, False)
        self.assertNotIn('source_drive_folder_id',
                         json.loads((self.state / 'job.json').read_text()))

    def test_every_rclone_command_of_a_job_receives_the_source_flags(self):
        self.assertEqual(backup.source_flags(GoogleDriveSource('gdrive:x')),
                         ['--drive-skip-shortcuts'])
        self.assertEqual(backup.source_flags(GoogleDriveSource('gdrive:x', 'export')),
                         ['--drive-skip-shortcuts', '--drive-export-formats', 'docx,xlsx,pptx'])
        self.assertEqual(backup.source_flags(RemoteSource('other:x')), [])
        self.assertEqual(backup.source_flags(Path('/tmp')), [])
        common = ['rclone', *backup.source_flags(GoogleDriveSource('gdrive:x'))]
        check = backup.verification_command(common, 'gdrive:x', 'r2:b/p', Path('i.nul'),
                                            mode='content')
        self.assertIn('--drive-skip-shortcuts', check[:check.index('check')])


class ExportConfirmationTests(unittest.TestCase):
    def confirm(self, listing, names):
        with tempfile.TemporaryDirectory() as directory:
            reply = subprocess.CompletedProcess([], 0, stdout=json.dumps(listing).encode())
            with patch.object(backup.subprocess, 'run', return_value=reply) as run:
                missing = backup.confirm_exports(Path(directory), 'r2:b/p', names)
            return missing, run.call_args.args[0]

    def test_a_missing_or_empty_export_is_reported(self):
        missing, command = self.confirm(
            [{'Path': 'a.docx', 'Size': 10}, {'Path': 'b.xlsx', 'Size': 0}],
            ['a.docx', 'b.xlsx', 'c.pptx'])
        self.assertEqual(missing, ['b.xlsx', 'c.pptx'])
        self.assertIn('--files-from0', command)
        # Regression: without --recursive an export in a subfolder reads as missing.
        self.assertIn('--recursive', command)
        self.assertEqual(command[-1], 'r2:b/p')

    def test_an_export_in_a_subfolder_is_found_by_real_rclone(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'dest' / 'docs').mkdir(parents=True)
            (root / 'dest' / 'docs' / 'Notes.docx').write_bytes(b'exported')
            (root / 'state').mkdir()
            self.assertEqual(backup.confirm_exports(root / 'state', str(root / 'dest'),
                                                    ['docs/Notes.docx', 'docs/Gone.xlsx']),
                             ['docs/Gone.xlsx'])

    def test_a_slow_source_listing_is_an_explained_error_not_a_traceback(self):
        source = GoogleDriveSource('gdrive:x')
        self.assertGreaterEqual(source.LISTING_TIMEOUT, 120)
        with patch.object(remote_source.subprocess, 'run',
                          side_effect=subprocess.TimeoutExpired(['rclone'], 1)):
            with self.assertRaisesRegex(RuntimeError, 'slow or rate-limited'):
                source.is_dir()

    def test_all_present_exports_report_nothing_missing(self):
        self.assertEqual(self.confirm([{'Path': 'a.docx', 'Size': 1}], ['a.docx'])[0], [])

    def test_a_failed_destination_listing_is_an_error_not_a_pass(self):
        reply = subprocess.CompletedProcess([], 1, stdout=b'', stderr=b'boom')
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(backup.subprocess, 'run', return_value=reply):
            with self.assertRaisesRegex(RuntimeError, 'boom'):
                backup.confirm_exports(Path(directory), 'r2:b/p', ['a.docx'])


class DriveBackupTests(unittest.TestCase):
    """The real backup runner against an rclone alias that is treated as Google Drive."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source, self.dest = self.root / 'source', self.root / 'dest'
        self.source.mkdir()
        self.dest.mkdir()
        self.state = self.root / 'state'
        self.exclusions = self.root / 'exclude.txt'
        environment = patch.dict(os.environ, {'RCLONE_CONFIG': str(self.root / 'rclone.conf'),
                                              'XDG_CONFIG_HOME': str(self.root / 'config')})
        environment.start()
        self.addCleanup(environment.stop)
        for name, target in (('fixture-source', self.source), ('fixture-dest', self.dest)):
            result = subprocess.run(['rclone', 'config', 'create', name, 'alias', 'remote',
                                     str(target)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        (self.source / 'photos').mkdir()
        (self.source / 'photos/a.jpg').write_text('regular file')
        (self.source / 'dup.txt').write_text('one of two')
        (self.source / 'Notes.docx').write_text('exported notes')
        (self.source / 'Itinerary.docx').write_text('exported itinerary')
        self.folder = 'FOLDER-ONE'
        self.commands = []
        real_popen = subprocess.Popen

        def spy(argv, *args, **options):
            self.commands.append(list(argv))
            return real_popen(argv, *args, **options)

        real_items = remote_source.json_array_items

        def items(stream, cancelled):
            seen = set()
            for item in real_items(stream, cancelled):
                seen.add(item.get('Path'))
                if item.get('Path', '').endswith('.docx'):
                    item = {**item, 'Size': -1}  # a Google document
                yield item
            if 'dup.txt' in seen:  # Drive lists a second file of the same name
                yield {'Path': 'dup.txt', 'Name': 'dup.txt', 'Size': 9, 'IsDir': False}

        for patcher in (
                patch.object(remote_source, 'backend_type',
                             side_effect=lambda location: 'drive'
                             if str(location).startswith('fixture-source:') else ''),
                patch.object(GoogleDriveSource, 'folder_id', side_effect=lambda: self.folder),
                patch.object(remote_source, 'json_array_items', side_effect=items),
                patch.object(backup.subprocess, 'Popen', side_effect=spy),
                patch.object(backup, 'POLL_SECONDS', 0.03), patch.object(backup, 'QUIET_POLLS', 1),
                patch.object(plan, 'drive_scope', return_value='drive.readonly'),
                patch.object(plan, 'drive_shared_client', return_value=False)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_backup(self, *extra):
        argv = ['backup.py', '--source', 'fixture-source:', '--dest', 'fixture-dest:backup',
                '--state-dir', str(self.state), '--exclude-file', str(self.exclusions),
                '--verify-mode', 'content', '--accept-fidelity-loss', *extra]
        real_sleep = time.sleep

        def fast_sleep(seconds):
            if seconds >= 60:
                raise AssertionError('Backup phase failed and entered retry')
            real_sleep(min(seconds, 0.03))

        output = io.StringIO()
        with patch.object(sys, 'argv', argv), \
             patch.object(backup.time, 'sleep', side_effect=fast_sleep), \
             redirect_stderr(io.StringIO()) as errors, redirect_stdout(output):
            try:
                code = backup.main()
            except SystemExit as exit_:
                code = exit_.code
        return code, output.getvalue(), errors.getvalue()

    def status(self):
        return json.loads((self.state / 'status.json').read_text())

    def rclone_verbs(self, verb):
        """Job commands of one verb; the fidelity probe's own copies name no manifest."""
        return [command for command in self.commands
                if command[0] == 'rclone' and verb in command and
                (verb == 'lsjson' or '--files-from0' in command)]

    def test_skip_mode_copies_regular_files_only_and_reports_the_omissions(self):
        code, _, errors = self.run_backup()
        self.assertEqual(code, 0, errors)
        self.assertEqual((self.dest / 'backup/photos/a.jpg').read_text(), 'regular file')
        self.assertFalse((self.dest / 'backup/dup.txt').exists())
        self.assertFalse((self.dest / 'backup/Notes.docx').exists())
        self.assertEqual(self.status()['phase'], 'complete')
        self.assertEqual(self.status()['source_omitted'], {
            'google document': {'files': 2, 'names': 2},
            'duplicate name': {'files': 2, 'names': 1}})
        self.assertIsNone(self.status()['drive_exports'])
        omitted = json.loads((self.state / 'source-omitted.json').read_text())
        self.assertEqual(omitted['dup.txt']['reason'], 'duplicate name in folder (2 files)')
        catalog = (self.state / 'all.nul').read_bytes().split(b'\0')
        self.assertEqual([item for item in catalog if item], [b'photos/a.jpg'])
        self.assertIn('Skipped at source: 2 Google docs · 2 files with a duplicate name',
                      progress.display(self.state))
        self.assertNotIn('Exported docs', progress.display(self.state))

    def test_copy_and_check_commands_carry_the_shortcut_flag(self):
        self.assertEqual(self.run_backup()[0], 0)
        for verb in ('copy', 'check'):
            commands = self.rclone_verbs(verb)
            self.assertTrue(commands, verb)
            for command in commands:
                self.assertIn('--drive-skip-shortcuts', command[:command.index(verb)], verb)
        listing = self.rclone_verbs('lsjson')[0]
        self.assertIn('--drive-skip-shortcuts', listing)

    def test_export_mode_confirms_presence_and_keeps_exports_out_of_verification(self):
        code, output, errors = self.run_backup('--drive-docs', 'export')
        self.assertEqual(code, 0, errors)
        self.assertEqual((self.dest / 'backup/Notes.docx').read_text(), 'exported notes')
        self.assertEqual((self.dest / 'backup/Itinerary.docx').read_text(),
                         'exported itinerary')
        self.assertEqual(self.status()['drive_exports'], {'total': 2, 'present': 2})
        self.assertEqual(self.status()['source_omitted'],
                         {'duplicate name': {'files': 2, 'names': 1}})
        verified = (self.state / 'verify.nul').read_bytes().split(b'\0')
        self.assertEqual([item for item in verified if item], [b'photos/a.jpg'])
        self.assertIn('Exported documents: 2 copied, 0 failed; not verified against Drive',
                      output)
        screen = progress.display(self.state)
        self.assertIn('Exported docs   2 copied · present at destination · unverified', screen)
        for command in self.rclone_verbs('copy'):
            self.assertIn('docx,xlsx,pptx', command)

    def test_a_missing_export_blocks_completion(self):
        real_confirm = backup.confirm_exports
        with patch.object(backup, 'confirm_exports',
                          side_effect=lambda *args: real_confirm(*args) + ['Notes.docx']):
            code, _, _ = self.run_backup('--drive-docs', 'export')
        self.assertEqual(code, 3)
        self.assertEqual(self.status()['phase'], 'verification_incomplete')
        self.assertIn('exported Google documents are missing', self.status()['error'])

    def test_resume_keeps_the_saved_document_mode_without_the_flag(self):
        self.assertEqual(self.run_backup('--drive-docs', 'export')[0], 0)
        self.assertEqual(self.run_backup()[0], 0)
        self.assertEqual(json.loads((self.state / 'job.json').read_text())['drive_docs'],
                         'export')

    def test_resume_against_another_folder_stops_before_copying(self):
        self.assertEqual(self.run_backup()[0], 0)
        copies = len(self.rclone_verbs('copy'))
        self.folder = 'FOLDER-TWO'
        code, _, errors = self.run_backup()
        self.assertEqual(code, 2)
        self.assertIn('Source Drive folder changed', errors)
        self.assertIn('FOLDER-ONE', errors)
        self.assertIn('FOLDER-TWO', errors)
        self.assertEqual(len(self.rclone_verbs('copy')), copies)

    def test_the_document_mode_flag_is_refused_for_other_sources(self):
        with patch.object(remote_source, 'backend_type', return_value=''):
            code, _, errors = self.run_backup('--drive-docs', 'export')
        self.assertEqual(code, 2)
        self.assertIn('--drive-docs applies only to a Google Drive source', errors)

    def plan_output(self, *extra, source='fixture-source:'):
        argv = ['plan.py', source, 'fixture-dest:backup', '--limit', '0', *extra]
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', argv), redirect_stdout(out), redirect_stderr(err):
            plan.main()
        return out.getvalue(), err.getvalue()

    def test_plan_lists_each_omission_with_its_reason(self):
        table, summary = self.plan_output()
        lines = table.splitlines()
        self.assertIn('-\tSKIP_SOURCE\tItinerary.docx\tgoogle document, not copied', lines)
        self.assertIn('-\tSKIP_SOURCE\tNotes.docx\tgoogle document, not copied', lines)
        self.assertIn('19\tSKIP_SOURCE\tdup.txt\tduplicate name in folder (2 files)', lines)
        self.assertIn('SOURCE\tfixture-source: (Google Drive, read-only)', summary)
        self.assertIn('SKIP_SOURCE\t4 files\t0 source bytes\tsize unknown for 2', summary)
        self.assertIn('  google document, not copied\t2 files\t(no size or hash in Drive)',
                      summary)
        self.assertIn('  duplicate name in folder\t2 files\t(1 names; Drive allows repeats)',
                      summary)
        self.assertIn('Shortcuts are not followed. Trashed files are not listed.', summary)
        self.assertIn('more download from Drive. --verify-mode hash compares', summary)
        self.assertIn('CATALOG\t0/1 cursor', summary)

    def test_plan_warns_about_a_remote_on_the_shared_client_without_blocking(self):
        _, summary = self.plan_output()
        self.assertNotIn('shared Google client', summary)
        with patch.object(plan, 'drive_shared_client', return_value=True):
            _, summary = self.plan_output()
        self.assertIn("⚠ fixture-source uses rclone's shared Google client, which stops "
                      'working during 2026.\n  Switch it to your own client: erawan drive '
                      'configure --name fixture-source --reconnect', summary)
        self.assertIn('COPY_OR_SKIP', summary)

    def test_plan_with_export_counts_documents_as_copies_of_unknown_size(self):
        table, summary = self.plan_output('--drive-docs', 'export')
        self.assertIn('0\tCOPY_OR_SKIP\tNotes.docx\tremote equality unknown', table.splitlines())
        self.assertIn('COPY_OR_SKIP\t3 files', summary)
        self.assertIn('SKIP_SOURCE\t2 files\t0 source bytes\n', summary)  # only the duplicates
        self.assertNotIn('size unknown', summary)

    def test_plan_of_a_folder_with_only_documents_says_so(self):
        (self.source / 'photos/a.jpg').unlink()
        (self.source / 'dup.txt').unlink()
        _, summary = self.plan_output()
        self.assertIn('COPY_OR_SKIP\t0 files', summary)
        self.assertIn('⚠ The source folder lists no files. 2 Google documents were found and '
                      'are not copied; pass --drive-docs export to include them.', summary)


class RescanTests(unittest.TestCase):
    def test_a_reviewed_revision_replaces_the_saved_omissions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, state = root / 'source', root / 'state'
            source.mkdir()
            state.mkdir()
            (source / 'first.txt').write_text('first')
            config = root / 'rclone.conf'
            config.write_text('[fixture]\ntype = local\n')
            location = 'fixture:' + str(source)
            destination = str(root / 'destination')
            excludes = state / 'exclude.txt'
            excludes.touch()
            documents = ['Old.docx']
            real_items = remote_source.json_array_items

            def items(stream, cancelled):
                yield from real_items(stream, cancelled)
                for name in documents:
                    yield {'Path': name, 'Name': name, 'Size': -1, 'IsDir': False}

            with patch.dict(os.environ, {'RCLONE_CONFIG': str(config)}), \
                 patch.object(remote_source, 'backend_type', return_value='drive'), \
                 patch.object(GoogleDriveSource, 'folder_id', return_value='ID-ONE'), \
                 patch.object(remote_source, 'json_array_items', side_effect=items):
                drive = source_from_location(location)
                backup.bind_job(state, drive, destination, excludes, False)
                backup.status(state, source=location, destination=destination,
                              exclusion_file=str(excludes), phase='complete',
                              delete_source_after_verify=False)
                (state / 'options.json').write_text(json.dumps({'reference_time': 1}) + '\n')
                self.assertEqual(backup.load_catalog(drive, state, excludes), ['first.txt'])
                self.assertEqual(list(json.loads((state / 'source-omitted.json').read_text())),
                                 ['Old.docx'])
                (source / 'second.txt').write_text('second')
                documents[:] = ['New.docx']
                proposal = rescan.make_proposal(state)
                self.assertEqual(proposal['diff']['added'], ['second.txt'])
                self.assertEqual(list(proposal['source_omitted']), ['New.docx'])
                catalog_revision.atomic_json(state / 'catalog-proposal.json', proposal)
                catalog_revision.adopt(state, proposal)
                self.assertEqual(list(json.loads((state / 'source-omitted.json').read_text())),
                                 ['New.docx'])
                archived = state / 'catalog-revisions/000001/source-omitted.json'
                self.assertEqual(list(json.loads(archived.read_text())), ['Old.docx'])


class BrowserTests(unittest.TestCase):
    def scan(self, drive):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'rclone'
            script.write_text('#!/usr/bin/env python3\nimport json, sys\n'
                              'sys.stdout.write(json.dumps([\n'
                              '  {"Path": "a.jpg", "IsDir": False, "Size": 100},\n'
                              '  {"Path": "Notes.docx", "IsDir": False, "Size": -1}]))\n')
            script.chmod(0o755)
            with patch.dict(os.environ, {'PATH': directory + os.pathsep + os.environ['PATH']}):
                scan = size_tree.RemoteScan('gdrive:Photos', drive=drive)
                self.assertTrue(scan.done.wait(5))
        return scan

    def test_drive_documents_count_as_zero_bytes_and_are_marked(self):
        scan = self.scan(drive=True)
        self.assertEqual(scan.error, '')
        self.assertEqual(scan.result.root.size, 100)
        self.assertEqual(scan.result.unsized_count, 1)
        notes = next(node for node in scan.result.root.children if node.name == 'Notes.docx')
        self.assertEqual((notes.size, notes.note), (0, 'no size'))

    def test_other_remotes_still_reject_a_negative_size(self):
        scan = self.scan(drive=False)
        self.assertIsNone(scan.result)
        self.assertEqual(scan.error, 'Remote object has no valid size')

    def test_listing_shows_no_size_for_a_google_document(self):
        output = json.dumps([{'Name': 'Itinerary.docx', 'IsDir': False, 'Size': -1},
                             {'Name': 'a.jpg', 'IsDir': False, 'Size': 2048}]).encode()
        run = lambda argv: subprocess.CompletedProcess(argv, 0, stdout=output)  # noqa: E731
        for kind, expected in (('drive', ['no size', '2.0 KiB']), ('sftp', ['—', '2.0 KiB'])):
            with self.subTest(kind=kind), patch.object(browser, 'backend_type',
                                                       return_value=kind):
                entries = browser.list_remote('gdrive:Photos', run)
                self.assertEqual([browser.size_label(entry) for entry in entries], expected)


class DisplayTests(unittest.TestCase):
    def test_skipped_and_exported_lines(self):
        self.assertEqual(progress.skipped_at_source_text(
            {'google document': {'files': 41, 'names': 41},
             'duplicate name': {'files': 12, 'names': 5}}),
            'Skipped at source: 41 Google docs · 12 files with a duplicate name')
        self.assertEqual(progress.skipped_at_source_text(None), '')
        self.assertEqual(progress.skipped_at_source_text({}), '')
        self.assertEqual(progress.export_text({'total': 41, 'present': 41}),
                         '41 copied · present at destination · unverified')
        self.assertIn('not yet confirmed', progress.export_text({'total': 3, 'present': None}))
        self.assertIn('1 missing', progress.export_text({'total': 3, 'present': 2}))

    def test_route_names_google_drive(self):
        lines = progress.route_lines({'source': 'gdrive:Photos/2026', 'drive_docs': 'skip',
                                      'destination': 'r2:b/p', 'phase': 'copy_batches'})
        self.assertEqual(lines[0], '╭─ ☁ SOURCE  gdrive:Photos/2026 · Google Drive')


class WizardTests(unittest.TestCase):
    def test_first_drive_route_asks_the_setup_questions_and_runs_the_setup_command(self):
        answers = iter(['gdrive', 'shared-drive', '0AShared', 'own'])
        asked = []

        def ask(label, default=None, **options):
            asked.append(label)
            return next(answers)

        with patch.object(wizard, 'remote_names', return_value=['r2']), \
             patch.object(wizard, 'backend_type', return_value='s3'), \
             patch.object(wizard, 'ask', side_effect=ask), \
             patch.object(wizard, 'yes_no', return_value=False), \
             patch.object(wizard.subprocess, 'run') as run, \
             redirect_stderr(io.StringIO()):
            run.return_value = subprocess.CompletedProcess([], 0)
            self.assertEqual(wizard.choose_drive_remote(), 'gdrive')
        command = run.call_args.args[0]
        self.assertTrue(command[1].endswith('configure_drive.py'))
        self.assertEqual(command[2:], ['--name', 'gdrive', '--shared-drive', '0AShared',
                                       '--no-browser'])
        self.assertEqual(asked, ['Remote name', 'Which Drive? (my-drive/shared-drive)',
                                 'Shared drive ID', 'Google API client (own/shared)'])

    def run_first_drive_route(self, *client_answers):
        answers = iter(['gdrive', 'my-drive', *client_answers])
        defaults = {}

        def ask(label, default=None, **options):
            defaults[label] = default
            return next(answers)

        said = io.StringIO()
        with patch.object(wizard, 'remote_names', return_value=[]), \
             patch.object(wizard, 'ask', side_effect=ask), \
             patch.object(wizard, 'yes_no', return_value=True), \
             patch.object(wizard.subprocess, 'run') as run, redirect_stderr(said):
            run.return_value = subprocess.CompletedProcess([], 0)
            self.assertEqual(wizard.choose_drive_remote(), 'gdrive')
        return run.call_args.args[0][2:], defaults, said.getvalue()

    def test_the_wizard_defaults_to_an_own_client_and_lets_configure_ask_for_it(self):
        command, defaults, said = self.run_first_drive_route('own')
        self.assertEqual(defaults['Google API client (own/shared)'], 'own')
        self.assertEqual(command, ['--name', 'gdrive'])  # configure reuses or prompts
        self.assertIn("rclone's shared", said)
        self.assertIn('stops working during 2026', said)
        self.assertIn('reuse the client of another Drive remote', said)

    def test_the_shared_client_is_only_an_explicit_wizard_choice(self):
        command, _, said = self.run_first_drive_route('maybe', 'SHARED')
        self.assertIn('Enter own or shared.', said)
        self.assertEqual(command, ['--name', 'gdrive', '--shared-client'])

    def test_an_existing_drive_remote_is_listed_with_its_access(self):
        said = io.StringIO()
        with patch.object(wizard, 'remote_names', return_value=['r2', 'gdrive', 'old']), \
             patch.object(wizard, 'backend_type',
                          side_effect=lambda name: 'drive' if name != 'r2:' else 's3'), \
             patch.object(wizard, 'drive_scope',
                          side_effect=lambda name: 'drive.readonly' if name == 'gdrive'
                          else 'drive'), \
             patch.object(wizard, 'drive_shared_client', side_effect=lambda name: name == 'old'), \
             patch.object(wizard, 'ask', return_value='old'), redirect_stderr(said):
            self.assertEqual(wizard.choose_drive_remote(), 'old')
        self.assertIn('Google Drive remotes: gdrive (read-only), old (can write, shared client)',
                      said.getvalue())

    def source(self):
        with patch.object(remote_source, 'backend_type', return_value='drive'):
            return source_from_location('old-drive:Archive')

    def test_a_writable_remote_warns_and_defaults_to_no(self):
        values = {}
        said = io.StringIO()
        with patch.object(wizard, 'drive_scope', return_value='drive'), \
             patch.object(wizard, 'drive_shared_client', return_value=False), \
             patch.object(wizard, 'yes_no', return_value=False) as confirm, \
             patch.object(GoogleDriveSource, 'folder_id', return_value='1aBcDx9Z'), \
             redirect_stderr(said):
            self.assertFalse(wizard.confirm_drive_source(values, self.source()))
        self.assertEqual(confirm.call_args.args, ('Continue with old-drive anyway?', False))
        self.assertIn('erawan drive configure --name old-drive-ro', said.getvalue())
        self.assertNotIn('drive_docs', values)

    def test_a_read_only_remote_binds_the_folder_and_states_the_document_default(self):
        values = {}
        said = io.StringIO()
        source = self.source()
        with patch.object(wizard, 'drive_scope', return_value='drive.readonly'), \
             patch.object(wizard, 'drive_shared_client', return_value=False), \
             patch.object(wizard, 'ask') as ask, \
             patch.object(GoogleDriveSource, 'folder_id',
                          return_value='1aBcDefghijklmnopqrstuvwx9Z'), \
             redirect_stderr(said):
            self.assertTrue(wizard.confirm_drive_source(values, source))
        text = said.getvalue()
        self.assertIn('Google Drive access is read-only (drive.readonly)', text)
        self.assertIn('Reading the folder ID from Google Drive', text)
        self.assertIn('Bound to Drive folder ID 1aBcD…x9Z', text)
        self.assertIn('Shortcuts are not followed. Trashed files are not listed.', text)
        self.assertIn('listed in the plan but not copied', text)
        self.assertIn('add --drive-docs export to the run command', text)
        # Regression: the wizard does not ask about Google documents.
        ask.assert_not_called()
        self.assertEqual((values['drive_docs'], source.docs), ('skip', 'skip'))

    def test_a_job_that_already_exports_keeps_exporting_without_a_question(self):
        values = {'drive_docs': 'export'}
        said = io.StringIO()
        source = self.source()
        with patch.object(wizard, 'drive_scope', return_value='drive.readonly'), \
             patch.object(wizard, 'drive_shared_client', return_value=False), \
             patch.object(wizard, 'ask') as ask, \
             patch.object(GoogleDriveSource, 'folder_id', return_value='1aBcDx9Z'), \
             redirect_stderr(said):
            self.assertTrue(wizard.confirm_drive_source(values, source))
        ask.assert_not_called()
        self.assertIn('copied as docx/xlsx/pptx exports', said.getvalue())
        self.assertEqual((values['drive_docs'], source.docs), ('export', 'export'))

    def test_a_remote_on_the_shared_client_is_warned_about_without_a_question(self):
        values = {}
        said = io.StringIO()
        with patch.object(wizard, 'drive_scope', return_value='drive.readonly'), \
             patch.object(wizard, 'drive_shared_client', return_value=True), \
             patch.object(wizard, 'ask') as ask, patch.object(wizard, 'yes_no') as confirm, \
             patch.object(GoogleDriveSource, 'folder_id', return_value='1aBcDx9Z'), \
             redirect_stderr(said):
            self.assertTrue(wizard.confirm_drive_source(values, self.source()))
        ask.assert_not_called()
        confirm.assert_not_called()
        text = said.getvalue()
        self.assertIn("old-drive uses rclone's shared Google client, which stops working "
                      'during 2026.', text)
        self.assertIn('erawan drive configure --name old-drive --reconnect', text)

    def test_printed_commands_carry_the_document_mode(self):
        values = {'job': 'photos', 'source': 'gdrive:Photos', 'dest': 'r2:b/p',
                  'exclude': '/tmp/x', 'require_mount': False, 'drive_docs': 'export'}
        self.assertIn('--drive-docs export', wizard.commands(values))
        self.assertIn('--drive-docs export', wizard.plan_command(values))
        values.pop('drive_docs')
        self.assertNotIn('--drive-docs', wizard.commands(values))


def configparser_of(path):
    import configparser
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(path)
    return parser


class ConfigureDriveTests(unittest.TestCase):
    """``erawan drive configure`` against a fake rclone that writes into --config."""

    FAKE = '''#!/usr/bin/env python3
import configparser, json, os, sys
argv = sys.argv[1:]
with open(os.environ['FAKE_RCLONE_LOG'], 'a') as log:
    log.write(json.dumps(argv) + '\\n')
config = argv[argv.index('--config') + 1]
rest = argv[argv.index('--config') + 2:]
if rest[:2] == ['config', 'update']:
    if os.environ.get('FAKE_RCLONE_FAIL'):
        sys.stderr.write('Failed to configure token: access_denied\\n')
        sys.exit(1)
    name = rest[2]
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(config)
    parser[name]['token'] = '{"access_token":"PRIVATE"}'
    with open(config, 'w') as output:
        parser.write(output)
elif rest[0] == 'lsf':
    if os.environ.get('FAKE_RCLONE_NOLIST'):
        sys.stderr.write('Failed to lsf: forbidden\\n')
        sys.exit(1)
'''

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        bindir = self.root / 'bin'
        bindir.mkdir()
        (bindir / 'rclone').write_text(self.FAKE)
        (bindir / 'rclone').chmod(0o755)
        self.log = self.root / 'calls.jsonl'
        self.config = self.root / 'rclone.conf'
        environment = patch.dict(os.environ, {
            'PATH': f'{bindir}{os.pathsep}{os.environ["PATH"]}',
            'FAKE_RCLONE_LOG': str(self.log), 'RCLONE_CONFIG': str(self.config)})
        environment.start()
        self.addCleanup(environment.stop)
        for key in ('FAKE_RCLONE_FAIL', 'FAKE_RCLONE_NOLIST'):
            os.environ.pop(key, None)

    def run_command(self, *args, hidden=(), typed=(), terminal=False):
        out, err = io.StringIO(), io.StringIO()
        stdin = io.StringIO()
        stdin.isatty = lambda: terminal
        with patch.object(sys, 'argv', ['configure_drive.py', *args]), \
             patch.object(configure_drive.getpass, 'getpass', side_effect=list(hidden)), \
             patch.object(configure_drive, 'input', create=True, side_effect=list(typed)), \
             patch.object(configure_drive.sys, 'stdin', stdin), \
             redirect_stdout(out), redirect_stderr(err):
            code = configure_drive.main()
        return code, out.getvalue(), err.getvalue()

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_creates_a_read_only_remote_and_saves_it_privately(self):
        code, out, err = self.run_command('--name', 'gdrive', '--shared-client',
                                          '--shared-drive', '0AShared',
                                          '--root-folder-id', 'FOLDER')
        self.assertEqual(code, 0, err)
        self.assertIn('Opening a browser to sign in to Google (read-only access)…', out)
        self.assertIn('come back to this terminal: rclone is the tool Erawan signs in with', out)
        self.assertIn(f'Saved private rclone configuration to {self.config.resolve()}', out)
        self.assertIn('Drive listing works: gdrive: (read-only)', out)
        saved = self.config.read_text()
        self.assertIn('scope = drive.readonly', saved)
        self.assertIn('team_drive = 0AShared', saved)
        self.assertIn('root_folder_id = FOLDER', saved)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('PRIVATE', out + err)
        sign_in = self.calls()[0]
        self.assertNotIn(str(self.config), sign_in)  # sign-in happens in a scratch config
        self.assertEqual(sign_in[sign_in.index('config'):],
                         ['config', 'update', 'gdrive', 'scope', 'drive.readonly'])

    def test_an_existing_name_is_refused_without_calling_rclone(self):
        self.config.write_text('[gdrive]\ntype = drive\n')
        before = self.config.read_text()
        code, _, err = self.run_command('--name', 'gdrive')
        self.assertEqual(code, 1)
        self.assertIn('An rclone remote named gdrive already exists; choose another --name, '
                      'or add --reconnect', err)
        self.assertEqual(self.config.read_text(), before)
        self.assertFalse(self.log.exists())

    def test_failed_sign_in_leaves_the_config_untouched(self):
        os.environ['FAKE_RCLONE_FAIL'] = '1'
        code, _, err = self.run_command('--name', 'gdrive', '--shared-client')
        self.assertEqual(code, 1)
        self.assertIn('Google sign-in did not finish: no token was saved.', err)
        self.assertIn('rclone: Failed to configure token: access_denied', err)
        self.assertIn(f'Nothing was written to {self.config.resolve()}.', err)
        self.assertFalse(self.config.exists())

    def test_a_token_that_cannot_list_the_drive_is_not_saved(self):
        os.environ['FAKE_RCLONE_NOLIST'] = '1'
        code, _, err = self.run_command('--name', 'gdrive', '--shared-client')
        self.assertEqual(code, 1)
        self.assertIn('listing the Drive failed; nothing was saved', err)
        self.assertFalse(self.config.exists())

    def test_no_browser_reads_the_token_with_hidden_input(self):
        token = '{"access_token":"PRIVATE","expiry":"2026-11-12T10:00:00Z"}'
        code, out, err = self.run_command('--name', 'gdrive', '--shared-client', '--no-browser',
                                          hidden=[token])
        self.assertEqual(code, 0, err)
        self.assertIn('rclone authorize "drive" --drive-scope drive.readonly', out)
        # The token is written to the private config and never passed as an argument.
        self.assertEqual([call[2] for call in self.calls()], ['lsf'])
        self.assertNotIn('PRIVATE', json.dumps(self.calls()))
        self.assertNotIn('PRIVATE', out)
        self.assertIn('"access_token":"PRIVATE"', self.config.read_text())
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)

    def test_the_client_secret_never_reaches_rclone_arguments(self):
        code, out, err = self.run_command('--name', 'gdrive', '--client-id', 'my-client',
                                          hidden=['TOPSECRET'])
        self.assertEqual(code, 0, err)
        self.assertNotIn('TOPSECRET', json.dumps(self.calls()))
        self.assertNotIn('TOPSECRET', out + err)
        saved = self.config.read_text()
        self.assertIn('client_id = my-client', saved)
        self.assertIn('client_secret = TOPSECRET', saved)

    def test_no_browser_with_a_client_id_keeps_both_secrets_out_of_arguments(self):
        token = '{"access_token":"PRIVATE"}'
        code, out, err = self.run_command('--name', 'gdrive', '--client-id', 'my-client',
                                          '--no-browser', hidden=['TOPSECRET', token])
        self.assertEqual(code, 0, err)
        self.assertNotIn('TOPSECRET', json.dumps(self.calls()) + out + err)
        self.assertNotIn('PRIVATE', json.dumps(self.calls()) + out + err)
        self.assertIn('RCLONE_DRIVE_CLIENT_SECRET', out)

    def test_no_browser_rejects_text_that_is_not_a_token(self):
        with self.assertRaisesRegex(SystemExit, 'not the token JSON'):
            self.run_command('--name', 'gdrive', '--shared-client', '--no-browser',
                             hidden=['hello'])
        self.assertFalse(self.config.exists())

    OWN = '[mine]\ntype = drive\nscope = drive.readonly\nclient_id = own-client\n' \
          'client_secret = REUSEDSECRET\ntoken = {"access_token":"MINE"}\n\n'

    def secrets_absent(self, out, err, *secrets):
        calls = json.dumps(self.calls())
        for secret in secrets:
            self.assertNotIn(secret, calls)
            self.assertNotIn(secret, out + err)

    def test_without_a_client_or_a_terminal_it_names_both_options(self):
        code, out, err = self.run_command('--name', 'gdrive')
        self.assertEqual(code, 2)
        self.assertIn('Google Drive needs a Google API client', err)
        self.assertIn('--client-file PATH or --client-id ID', err)
        self.assertIn('--shared-client', err)
        self.assertIn('https://rclone.org/drive/#making-your-own-client-id', err)
        self.assertFalse(self.log.exists())
        self.assertFalse(self.config.exists())

    def test_the_shared_client_is_an_explicit_choice_with_a_warning(self):
        code, out, err = self.run_command('--name', 'gdrive', '--shared-client')
        self.assertEqual(code, 0, err)
        self.assertIn("Using rclone's shared Google client: it stops working during 2026", err)
        self.assertIn('rate-limited', err)
        self.assertIn('erawan drive configure --name gdrive --reconnect', err)
        self.assertNotIn('client_id', self.config.read_text())

    def test_shared_client_and_client_id_are_mutually_exclusive(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_command('--name', 'gdrive', '--shared-client', '--client-id', 'x')
        self.assertEqual(caught.exception.code, 2)
        self.assertFalse(self.log.exists())

    def test_ctrl_c_at_a_prompt_exits_cleanly_and_changes_nothing(self):
        for interrupt in (KeyboardInterrupt, EOFError):
            with self.subTest(interrupt=interrupt.__name__):
                code, out, err = self.run_command('--name', 'gdrive', terminal=True,
                                                  typed=[interrupt()])
                self.assertEqual(code, 130)
                self.assertIn('Cancelled; your rclone configuration was not changed.', err)
                self.assertNotIn('Traceback', err)
                self.assertFalse(self.config.exists() and '[gdrive]' in self.config.read_text())

    def test_reconnect_steps_name_its_scope_and_do_not_offer_the_shared_client(self):
        lines = '\n'.join(configure_drive.steps('drive', shared_allowed=False))
        self.assertIn('https://www.googleapis.com/auth/drive\n', lines)
        self.assertNotIn('--shared-client', lines)

    def test_on_a_terminal_it_explains_the_steps_and_prompts_for_the_client(self):
        code, out, err = self.run_command('--name', 'gdrive', terminal=True,
                                          typed=['typed-client.apps.googleusercontent.com'],
                                          hidden=['TOPSECRET'])
        self.assertEqual(code, 0, err)
        self.assertIn("rclone's shared client", out)
        self.assertIn('stops working during 2026', out)
        self.assertIn('https://rclone.org/drive/#making-your-own-client-id', out)
        # Exact names and direct links, not "configure the consent screen" (Will, 2026-11-12).
        for step in ('project named "erawan-backup"',
                     'https://console.cloud.google.com/projectcreate',
                     'billing account, organization or parent resource',
                     'console stays on its previous project', 'pick "erawan-backup"',
                     'Click "Enable"', 'skip the "Create\n     credentials" button',
                     'https://console.cloud.google.com/apis/library/drive.googleapis.com',
                     'App name "Erawan backup"', 'audience "External"', 'also offers "Internal"', '/auth/branding', 'configuration on the Branding page', '"Application privacy policy link"', 'click "Add domain"', 'does not need verification', 'AI-powered agent" unticked', 'skip step 5',
                     'https://www.googleapis.com/auth/drive.readonly',
                     '"Publish app"', '"In production"', 'expires after 7 days', 'Before you start:', '--client-file PATH instead of these steps',
                     'Short path, with no website', 'under "Test users"',
                     '"Desktop app"', 'name "Erawan desktop"',
                     'https://console.cloud.google.com/auth/clients',
                     'Click "Download JSON"', 'give the path of the file',
                     'Client ID and then the Client secret', 'has not verified this app',
                     '--shared-client'):
            self.assertIn(step, out)
        self.assertNotIn('Reuse the Google API client', out)
        saved = self.config.read_text()
        self.assertIn('client_id = typed-client.apps.googleusercontent.com', saved)
        self.assertIn('client_secret = TOPSECRET', saved)
        self.secrets_absent(out, err, 'TOPSECRET', 'PRIVATE')

    def client_json(self, body=None):
        path = Path(self.directory.name) / 'client_secret_1234.json'
        path.write_text(json.dumps(body if body is not None else {'installed': {
            'client_id': 'file-client.apps.googleusercontent.com',
            'client_secret': 'TOPSECRET', 'project_id': 'erawan-backup'}}))
        return path

    def test_the_downloaded_client_file_needs_no_prompt_or_terminal(self):
        code, out, err = self.run_command('--name', 'gdrive', '--client-file',
                                          str(self.client_json()))
        self.assertEqual(code, 0, err)
        saved = self.config.read_text()
        self.assertIn('client_id = file-client.apps.googleusercontent.com', saved)
        self.assertIn('client_secret = TOPSECRET', saved)
        self.secrets_absent(out, err, 'TOPSECRET', 'PRIVATE')

    def test_the_prompt_accepts_the_path_of_the_downloaded_file(self):
        path = self.client_json()
        code, out, err = self.run_command('--name', 'gdrive', terminal=True,
                                          typed=[f"'{path}'"])
        self.assertEqual(code, 0, err)
        self.assertIn('Read the Google API client from', out)
        self.assertIn('client_secret = TOPSECRET', self.config.read_text())
        self.secrets_absent(out, err, 'TOPSECRET', 'PRIVATE')

    def test_a_file_that_is_not_a_client_file_is_refused_and_changes_nothing(self):
        for body in ({}, {'installed': {'client_id': 'only-an-id'}}, ['x']):
            with self.subTest(body=body):
                with self.assertRaisesRegex(SystemExit, 'not a Google API client file'):
                    self.run_command('--name', 'gdrive', '--client-file',
                                     str(self.client_json(body)))
        with self.assertRaisesRegex(SystemExit, 'Cannot read a Google API client'):
            self.run_command('--name', 'gdrive', '--client-file',
                             str(Path(self.directory.name) / 'missing.json'))
        self.assertFalse(self.log.exists())
        self.assertFalse(self.config.exists())

    def test_an_empty_client_id_at_the_prompt_is_refused(self):
        with self.assertRaisesRegex(SystemExit, 'client ID is required'):
            self.run_command('--name', 'gdrive', terminal=True, typed=[''])
        self.assertFalse(self.log.exists())

    def test_the_client_of_another_drive_remote_is_offered_and_copied_config_to_config(self):
        self.config.write_text(self.OWN)
        asked = []

        def typed(question):
            asked.append(question)
            return ''

        out, err = io.StringIO(), io.StringIO()
        stdin = io.StringIO()
        stdin.isatty = lambda: True
        with patch.object(sys, 'argv', ['configure_drive.py', '--name', 'gdrive']), \
             patch.object(configure_drive.getpass, 'getpass') as hidden, \
             patch.object(configure_drive, 'input', create=True, side_effect=typed), \
             patch.object(configure_drive.sys, 'stdin', stdin), \
             redirect_stdout(out), redirect_stderr(err):
            code = configure_drive.main()
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(asked, ['Reuse the Google API client from remote mine? [yes] '])
        hidden.assert_not_called()
        self.assertNotIn('Desktop app', out.getvalue())  # no setup steps when reusing
        saved = configparser_of(self.config)
        self.assertEqual(saved['gdrive']['client_id'], 'own-client')
        self.assertEqual(saved['gdrive']['client_secret'], 'REUSEDSECRET')
        self.assertEqual(saved['mine']['token'], '{"access_token":"MINE"}')
        self.secrets_absent(out.getvalue(), err.getvalue(), 'REUSEDSECRET', 'PRIVATE', 'MINE')

    def test_declining_the_offered_client_asks_for_a_new_one(self):
        self.config.write_text(self.OWN)
        code, out, err = self.run_command('--name', 'gdrive', terminal=True,
                                          typed=['no', 'new-client'], hidden=['NEWSECRET'])
        self.assertEqual(code, 0, err)
        self.assertIn('Desktop app', out)
        saved = configparser_of(self.config)
        self.assertEqual(saved['gdrive']['client_id'], 'new-client')
        self.assertEqual(saved['gdrive']['client_secret'], 'NEWSECRET')
        self.secrets_absent(out, err, 'NEWSECRET', 'REUSEDSECRET')

    def test_no_browser_with_a_reused_client_keeps_the_secret_out_of_arguments(self):
        self.config.write_text(self.OWN)
        token = '{"access_token":"PRIVATE"}'
        code, out, err = self.run_command('--name', 'gdrive', '--no-browser', terminal=True,
                                          typed=['yes'], hidden=[token])
        self.assertEqual(code, 0, err)
        self.assertIn('--drive-client-id own-client', out)
        self.assertIn('RCLONE_DRIVE_CLIENT_SECRET', out)
        self.secrets_absent(out, err, 'REUSEDSECRET', 'PRIVATE')

    def test_reconnect_switches_a_shared_client_remote_and_keeps_its_settings(self):
        self.config.write_text(self.OWN + '[old]\ntype = drive\nscope = drive\n'
                               'team_drive = 0AShared\ntoken = {"access_token":"STALE"}\n')
        code, out, err = self.run_command('--name', 'old', '--reconnect', terminal=True,
                                          typed=['yes'])
        self.assertEqual(code, 0, err)
        saved = configparser_of(self.config)
        self.assertEqual(dict(saved['old']), {
            'type': 'drive', 'scope': 'drive', 'team_drive': '0AShared',
            'client_id': 'own-client', 'client_secret': 'REUSEDSECRET',
            'token': '{"access_token":"PRIVATE"}'})
        self.assertEqual(saved['mine']['token'], '{"access_token":"MINE"}')
        sign_in = self.calls()[0]
        self.assertNotIn(str(self.config), sign_in)  # still a scratch config
        self.assertEqual(sign_in[sign_in.index('config'):],
                         ['config', 'update', 'old', 'scope', 'drive'])
        self.assertIn('Drive listing works: old: (scope drive)', out)
        self.assertIn('old now signs in with your own Google API client', out)
        self.secrets_absent(out, err, 'REUSEDSECRET', 'STALE', 'PRIVATE')

    def test_reconnect_on_a_remote_with_its_own_client_signs_in_again_without_asking(self):
        # The weekly sign-in of an app left in "Testing": no prompt, no terminal needed.
        self.config.write_text('[old]\ntype = drive\nscope = drive.readonly\n'
                               'client_id = kept-client\nclient_secret = KEPTSECRET\n'
                               'token = {"access_token":"STALE"}\n')
        code, out, err = self.run_command('--name', 'old', '--reconnect')
        self.assertEqual(code, 0, err)
        saved = configparser_of(self.config)
        self.assertEqual(dict(saved['old']), {
            'type': 'drive', 'scope': 'drive.readonly', 'client_id': 'kept-client',
            'client_secret': 'KEPTSECRET', 'token': '{"access_token":"PRIVATE"}'})
        self.assertIn('Keeping the Google API client old already uses', out)
        self.secrets_absent(out, err, 'KEPTSECRET', 'STALE', 'PRIVATE')

    def test_reconnect_with_a_client_id_and_a_failed_sign_in_changes_nothing(self):
        self.config.write_text('[old]\ntype = drive\nscope = drive.readonly\n'
                               'token = {"access_token":"STALE"}\n')
        before = self.config.read_text()
        os.environ['FAKE_RCLONE_FAIL'] = '1'
        code, out, err = self.run_command('--name', 'old', '--reconnect', '--client-id', 'c',
                                          hidden=['TOPSECRET'])
        self.assertEqual(code, 1)
        self.assertEqual(self.config.read_text(), before)
        self.secrets_absent(out, err, 'TOPSECRET')

    def test_reconnect_needs_an_existing_drive_remote_and_its_own_client(self):
        self.config.write_text('[r2]\ntype = s3\n')
        code, _, err = self.run_command('--name', 'r2', '--reconnect', '--client-id', 'c')
        self.assertEqual(code, 1)
        self.assertIn('No Google Drive remote named r2', err)
        for extra in (['--shared-client'], ['--shared-drive', 'X']):
            with self.assertRaises(SystemExit) as caught, redirect_stderr(io.StringIO()):
                self.run_command('--name', 'r2', '--reconnect', *extra)
            self.assertEqual(caught.exception.code, 2)
        self.assertFalse(self.log.exists())

    def test_invalid_names_and_help(self):
        with self.assertRaises(SystemExit) as caught, redirect_stderr(io.StringIO()):
            self.run_command('--name', 'bad name')
        self.assertEqual(caught.exception.code, 2)
        result = subprocess.run([str(CLI), 'drive', 'configure', '--help'],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--no-browser', result.stdout)


class CommandLineTests(unittest.TestCase):
    def test_new_command_and_option_are_listed(self):
        overview = subprocess.run([str(CLI), '--help'], capture_output=True, text=True,
                                  check=False)
        self.assertEqual(overview.returncode, 0)
        self.assertIn('drive configure', overview.stdout)
        group = subprocess.run([str(CLI), 'drive'], capture_output=True, text=True, check=False)
        self.assertEqual(group.returncode, 2)
        self.assertIn('Commands: configure', group.stdout)
        for command in (['backup', 'run'], ['backup', 'plan']):
            result = subprocess.run([str(CLI), *command, '--help'], capture_output=True,
                                    text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('--drive-docs', result.stdout)


if __name__ == '__main__':
    unittest.main()
