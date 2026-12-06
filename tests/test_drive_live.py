"""Opt-in rclone measurements against a disposable Google Drive (plan Phase 0, M-1 to M-7).

Runs only when ERAWAN_TEST_DRIVE_REMOTE names a configured rclone Google Drive remote;
otherwise every test is skipped. Never point it at a Drive that holds real data.

    ERAWAN_TEST_DRIVE_REMOTE=erawan-test-drive python3 -m pytest -q -s tests/test_drive_live.py

``-s`` shows the observed values, which print as ``M-n: ...`` lines. The one manual step
is signing in once in a browser: ``erawan drive configure --name erawan-test-drive`` on a
throwaway Google account (that also exercises the browser half of M-5). The remote should
be read-only (scope ``drive.readonly``); M-7 is skipped for a writable remote, because it
would then succeed in writing.

The tests read the remote's settings with ``rclone config show`` into a temporary
``RCLONE_CONFIG`` and run every command against that copy, so the real rclone
configuration is never modified. The only write to Drive is the single ``rclone touch`` of
M-7, and it is expected to fail. Everything else lists, or copies from Drive to a
temporary local directory.

Fixture, to be built by hand in the throwaway account (ERAWAN_TEST_DRIVE_FIXTURE names its
path from the remote root, default ``erawan-fixture``):

    erawan-fixture/
      regular/hello.txt             12 bytes: "hello drive" and a newline
      regular/nested/deep.txt       any text
      docs/Notes                    a Google Doc (any text)
      docs/Budget                   a Google Sheet (any cells)
      dupes/same.txt                two files of this name, different content (Drive allows it)
      shortcuts/link-to-outside     a shortcut to erawan-outside/outside.txt
      shortcuts/link-to-hello       a shortcut to erawan-fixture/regular/hello.txt
    erawan-outside/outside.txt      at the Drive root; reachable from the fixture only through
                                    the shortcut

Expected listing of ``erawan-fixture``: 3 regular files, 2 Google documents, 2 files named
``dupes/same.txt``, 2 shortcuts.
"""

import configparser
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))

import locations  # noqa: E402


REMOTE = os.environ.get('ERAWAN_TEST_DRIVE_REMOTE', '').rstrip(':')
FIXTURE = os.environ.get('ERAWAN_TEST_DRIVE_FIXTURE', 'erawan-fixture').strip('/')
SKIP_SHORTCUTS = '--drive-skip-shortcuts'
EXPORT_FORMATS = ['--drive-export-formats', 'docx,xlsx,pptx']


def observed(measurement, value):
    print(f'{measurement}: {value}')


@unittest.skipUnless(REMOTE, 'set ERAWAN_TEST_DRIVE_REMOTE to a disposable configured '
                             'Google Drive remote (see this file\'s docstring)')
class DriveMeasurementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name)
        shown = subprocess.run(['rclone', 'config', 'show', REMOTE], capture_output=True,
                               text=True, check=False)
        if shown.returncode:
            raise unittest.SkipTest(f'rclone has no remote named {REMOTE}')
        cls.settings = configparser.ConfigParser(interpolation=None)
        cls.settings.read_string(shown.stdout)
        if cls.settings[REMOTE].get('type') != 'drive':
            raise unittest.SkipTest(f'{REMOTE} is not an rclone drive remote')
        cls.config = cls.root / 'rclone.conf'
        cls.config.write_text(shown.stdout)
        cls.config.chmod(0o600)
        environment = patch.dict(os.environ, {'RCLONE_CONFIG': str(cls.config)})
        environment.start()
        cls.addClassCleanup(environment.stop)

    def rclone(self, *args, check=True):
        result = subprocess.run(['rclone', *args], stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=300, check=False)
        if check and result.returncode:
            self.fail(f'rclone {args[0]} exited {result.returncode}: {result.stderr[-400:]}')
        return result

    def lsjson(self, path, *flags):
        return json.loads(self.rclone('lsjson', '--recursive', *flags,
                                      f'{REMOTE}:{path}').stdout)

    def copy_to(self, name, path, *flags):
        target = self.root / name
        target.mkdir()
        self.rclone('copy', *flags, f'{REMOTE}:{path}', str(target))
        return target

    @staticmethod
    def digests(directory):
        return {str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(directory.rglob('*')) if path.is_file()}

    def test_m1_google_document_row(self):
        """M-1: a Google document lists with a Size below zero (and which name and type)."""
        documents = [row for row in self.lsjson(f'{FIXTURE}/docs') if not row['IsDir']]
        self.assertEqual(len(documents), 2, documents)
        for row in documents:
            observed('M-1', {key: row.get(key) for key in ('Path', 'Name', 'Size', 'MimeType')})
            self.assertLess(row['Size'], 0, 'a Google document should list without a size')

    def test_m2_same_name_files_list_as_repeated_paths(self):
        """M-2: two files of one name in one folder give two rows with the same Path."""
        rows = [row for row in self.lsjson(FIXTURE) if row['Path'] == 'dupes/same.txt']
        observed('M-2', [(row['Path'], row['Size'], row.get('ID')) for row in rows])
        self.assertEqual(len(rows), 2)

    def test_m3_folder_ids_come_from_listings_not_from_stat(self):
        """M-3: ``lsjson --stat`` prints no ID; a parent listing and a root query do.

        Measured 2026-11-12 on rclone 1.75.1. If ``--stat`` starts printing an ID
        this fails, and locations.drive_folder_id can be simplified.
        """
        stat = json.loads(self.rclone('lsjson', '--stat', f'{REMOTE}:{FIXTURE}').stdout)
        observed('M-3 stat keys', sorted(stat))
        self.assertNotIn('ID', stat)
        with patch.dict(os.environ, {'RCLONE_CONFIG': str(self.config)}):
            folder = locations.drive_folder_id(f'{REMOTE}:{FIXTURE}')
            child = locations.drive_folder_id(f'{REMOTE}:{FIXTURE}/regular')
            again = locations.drive_folder_id(f'{REMOTE}:{FIXTURE}')
            root = locations.drive_folder_id(f'{REMOTE}:')
        observed('M-3', {'folder': len(folder), 'child': len(child), 'root': len(root)})
        self.assertNotEqual(folder, child)
        self.assertEqual(folder, again, 'the ID should be stable between calls')
        self.assertNotIn(root, (folder, child))

    def test_m4_skip_shortcuts_hides_shortcuts_from_listing_and_copy(self):
        """M-4: ``--drive-skip-shortcuts`` removes shortcuts from both lsjson and copy."""
        followed = [row['Path'] for row in self.lsjson(f'{FIXTURE}/shortcuts')]
        skipped = [row['Path'] for row in self.lsjson(f'{FIXTURE}/shortcuts', SKIP_SHORTCUTS)]
        observed('M-4 lsjson', {'default': followed, 'skip': skipped})
        self.assertTrue(followed, 'by default the shortcuts should list')
        self.assertEqual(skipped, [])
        default_copy = self.digests(self.copy_to('shortcuts-default', f'{FIXTURE}/shortcuts'))
        skip_copy = self.digests(self.copy_to('shortcuts-skip', f'{FIXTURE}/shortcuts',
                                              SKIP_SHORTCUTS))
        observed('M-4 copy', {'default': sorted(default_copy), 'skip': sorted(skip_copy)})
        self.assertEqual(skip_copy, {})

    def test_m5_a_token_written_into_the_config_works(self):
        """M-5 (the part that needs no browser): a token written straight into a config.

        ``erawan drive configure --no-browser`` writes the pasted token into its
        private config and never passes it to rclone as an argument, so this
        replays the remote's token the same way. The browser half is checked by
        running ``erawan drive configure`` once by hand.
        """
        token = self.settings[REMOTE].get('token', '')
        if not token:
            self.skipTest('the remote has no OAuth token to replay')
        scratch = self.root / 'm5.conf'
        section = {'type': 'drive', 'scope': 'drive.readonly', 'token': token}
        for key in ('client_id', 'client_secret', 'team_drive', 'root_folder_id'):
            if self.settings[REMOTE].get(key):
                section[key] = self.settings[REMOTE][key]
        prepared = configparser.ConfigParser(interpolation=None)
        prepared['m5probe'] = section
        descriptor = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'w') as output:
            prepared.write(output)
        listing = subprocess.run(['rclone', '--config', str(scratch), 'lsf', 'm5probe:',
                                  '--max-depth', '1'], stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True, timeout=120, check=False)
        observed('M-5', f'listing with a written token exit {listing.returncode}')
        self.assertEqual(listing.returncode, 0, listing.stderr[-400:])

    def test_m6_two_exports_of_an_unchanged_document(self):
        """M-6: do two exports of one unchanged Google document differ byte for byte?"""
        first = self.digests(self.copy_to('export-1', f'{FIXTURE}/docs', *EXPORT_FORMATS))
        second = self.digests(self.copy_to('export-2', f'{FIXTURE}/docs', *EXPORT_FORMATS))
        observed('M-6', {name: 'identical' if first[name] == second.get(name) else 'differ'
                         for name in first})
        self.assertEqual(sorted(first), sorted(second))
        self.assertGreaterEqual(len(first), 2, 'both documents should export')

    def test_m7_a_read_only_token_cannot_write(self):
        """M-7: with a drive.readonly token a write attempt fails. The only write to Drive."""
        scope = self.settings[REMOTE].get('scope', '')
        if scope != 'drive.readonly':
            self.skipTest(f'{REMOTE} has scope {scope or "(unset)"}, not drive.readonly; '
                          'the probe would write to Drive')
        probe = 'erawan-write-probe.txt'
        touched = self.rclone('touch', f'{REMOTE}:{probe}', check=False)
        present = self.rclone('lsf', f'{REMOTE}:', '--max-depth', '1', '--files-only',
                              '--include', probe).stdout  # lsf lists folders despite --include
        observed('M-7', f'touch exit {touched.returncode}; file present: {bool(present.strip())}')
        if touched.returncode == 0 or present.strip():
            self.fail(f'the write probe succeeded: delete {probe} from the Drive by hand')
        self.assertNotEqual(touched.returncode, 0)

    def test_directories_roots_refuse_drive_traps(self):
        """2026-12-06: compare/consolidate name the Drive trap that stops them."""
        import folder_overlap
        with self.assertRaisesRegex(folder_overlap.FolderError, 'several files named'):
            folder_overlap.inventory(f'{REMOTE}:{FIXTURE}/dupes')
        with self.assertRaisesRegex(folder_overlap.FolderError, 'is a Google document'):
            folder_overlap.inventory(f'{REMOTE}:{FIXTURE}/docs')
        with self.assertRaisesRegex(folder_overlap.FolderError, 'empty or missing'):
            folder_overlap.inventory(f'{REMOTE}:{FIXTURE}/shortcuts')  # shortcuts skipped

    def test_directories_consolidate_drive_from_into_local_keep(self):
        """2026-12-06: a clean Drive folder consolidates into a local KEEP, read-only."""
        import folder_merge
        keep = self.root / 'consolidate-keep'
        keep.mkdir()
        inventories, plan = folder_merge.plan_from_roots(str(keep), [f'{REMOTE}:{FIXTURE}/regular'])
        with self.assertRaisesRegex(folder_merge.FolderError, 'Google Drive FROM is never removed'):
            folder_merge.apply_plan(inventories, plan, journal_path=self.root / 'refused.json',
                                    delete_sources=True, accept_metadata_loss=True)
        result = folder_merge.apply_plan(inventories, plan,
                                         journal_path=self.root / 'consolidate.json')
        observed('directories consolidate', {k: result[k] for k in ('copied', 'verified')})
        self.assertEqual(result['blockers'], [])
        self.assertEqual((keep / 'hello.txt').read_bytes(), b'hello drive\n')
        self.assertTrue((keep / 'nested' / 'deep.txt').is_file())


if __name__ == '__main__':
    unittest.main()
