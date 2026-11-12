"""Type-based defaults are decided in one place and shared by runner and wizard."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))

import endpoint_defaults  # noqa: E402
import wizard  # noqa: E402

TYPES = {'r2:bucket/p': 's3', 'gdrive:folder': 'drive', 'ftp:dir': 'ftp',
         'unknown:dir': '', 'ssh://host/abs/path': '', '/mnt/backup/job': 'local'}


def fake_type(location):
    return TYPES[str(location)]


class VerificationModeTests(unittest.TestCase):
    def resolve(self, requested='auto', **kwargs):
        with patch.object(endpoint_defaults, 'backend_type', side_effect=fake_type):
            return endpoint_defaults.verification_mode(requested, **kwargs)

    def test_auto_follows_the_destination_type(self):
        self.assertEqual(self.resolve(dest='r2:bucket/p'), 'hash')
        self.assertEqual(self.resolve(dest='ssh://host/abs/path'), 'hash')
        self.assertEqual(self.resolve(dest='unknown:dir'), 'hash')
        self.assertEqual(self.resolve(dest='gdrive:folder'), 'content')
        self.assertEqual(self.resolve(dest='ftp:dir'), 'content')
        self.assertEqual(self.resolve(dest='/mnt/backup/job', local_mount=True), 'content')

    def test_auto_reads_content_back_for_any_non_local_source(self):
        self.assertEqual(self.resolve(dest='r2:bucket/p', source_remote=True), 'content')

    def test_explicit_choices_and_overrides(self):
        self.assertEqual(self.resolve('size', dest='gdrive:folder'), 'size')
        self.assertEqual(self.resolve('hash', dest='r2:bucket/p', delete_source=True), 'content')
        self.assertEqual(self.resolve('content', dest='r2:bucket/p', verify=False), 'none')

    def test_wizard_shows_what_the_runner_will_use(self):
        # The wizard used to say "content" for every existing remote, while the
        # runner resolved an s3-type remote to "hash".
        cases = (({'provider': 'remote', 'dest': 'r2:bucket/p', 'source': '/data'}, 'hash'),
                 ({'provider': 'remote', 'dest': 'gdrive:folder', 'source': '/data'}, 'content'),
                 ({'provider': 'r2', 'dest': 'r2:bucket/p', 'source': 'gdrive:folder'}, 'content'),
                 ({'provider': 'ssh', 'dest': 'ssh://host/abs/path', 'source': '/data'}, 'hash'),
                 ({'provider': 'local', 'dest': '/mnt/backup/job', 'source': '/data'}, 'content'))
        with patch.object(endpoint_defaults, 'backend_type', side_effect=fake_type):
            for values, expected in cases:
                with self.subTest(values=values):
                    self.assertEqual(wizard.effective_verification(values, 'auto'), expected)
                    self.assertEqual(wizard.effective_verification(values, 'size'), 'size')


if __name__ == '__main__':
    unittest.main()
