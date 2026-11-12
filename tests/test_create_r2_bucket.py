"""The R2 bucket shortcut keeps credentials out of process arguments."""

from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import create_r2_bucket  # noqa: E402


class CreateR2BucketTests(unittest.TestCase):
    def test_curl_receives_token_only_on_stdin(self):
        calls = []

        def fake_run(argv, **kwargs):
            calls.append((argv, kwargs))
            return subprocess.CompletedProcess(
                argv, 0, stdout='{"success":true,"result":{"name":"example-backup"}}')

        with patch.object(create_r2_bucket.subprocess, 'run', side_effect=fake_run):
            result = create_r2_bucket.create_bucket('a' * 32, 'example-backup',
                                                    'PRIVATE_TOKEN', 'eu')
        argv, kwargs = calls[0]
        self.assertEqual(result['name'], 'example-backup')
        self.assertEqual(argv[0], 'curl')
        self.assertIn('--config', argv)
        self.assertNotIn('PRIVATE_TOKEN', repr(argv))
        self.assertIn('Authorization: Bearer PRIVATE_TOKEN', kwargs['input'])
        self.assertIn('cf-r2-jurisdiction: eu', argv)

    def test_api_failure_is_reported_without_token(self):
        failure = subprocess.CompletedProcess(
            ['curl'], 22,
            stdout='{"success":false,"errors":[{"message":"permission denied"}]}')
        with patch.object(create_r2_bucket.subprocess, 'run', return_value=failure):
            with self.assertRaisesRegex(RuntimeError, 'permission denied') as error:
                create_r2_bucket.create_bucket('a' * 32, 'example-backup', 'PRIVATE_TOKEN')
        self.assertNotIn('PRIVATE_TOKEN', str(error.exception))


if __name__ == '__main__':
    unittest.main()
