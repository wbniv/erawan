"""Tests for scripts/setup-r2-admin.sh, run against a fake rclone."""

import configparser
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / 'scripts/setup-r2-admin.sh'
ACCOUNT = 'b' * 32
SECRET = 'FAKESECRET-9f3c1d'

# "r2-admin" exists once $FAKE_RCLONE_STATE/configured does. A listing of the
# bucket (lsf, the check erawan runs after saving) creates it only when
# FAKE_ADMIN=1, standing in for a token that Cloudflare would let list buckets.
FAKE_RCLONE = f'''#!/usr/bin/env bash
state="$FAKE_RCLONE_STATE"
[[ "${{1:-}}" == --config ]] && shift 2
case "$1" in
  listremotes) echo "r2:"; [[ -f "$state/configured" ]] && echo "r2-admin:"; exit 0 ;;
  lsd) [[ -f "$state/configured" ]]; exit $? ;;
  lsf) [[ "${{FAKE_ADMIN:-}}" == 1 ]] && touch "$state/configured"; exit 0 ;;
  config) echo "endpoint = https://{ACCOUNT}.r2.cloudflarestorage.com"; exit 0 ;;
esac
exit 1
'''


class SetupR2AdminTests(unittest.TestCase):
    def run_script(self, *args, admin=True, configured=False):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / 'bin').mkdir()
        fake = root / 'bin/rclone'
        fake.write_text(FAKE_RCLONE)
        fake.chmod(0o755)
        state = root / 'state'
        state.mkdir()
        if configured:
            (state / 'configured').touch()
        env = dict(os.environ,
                   PATH=f'{root / "bin"}:{os.environ["PATH"]}',
                   FAKE_RCLONE_STATE=str(state),
                   RCLONE_CONFIG=str(root / 'rclone.conf'),
                   SETUP_LOG_DIR=str(root / 'logs'),
                   R2_ACCESS_KEY_ID='FAKEKEYID', R2_SECRET_ACCESS_KEY=SECRET,
                   R2_BUCKET='example-backup')
        env.pop('CLOUDFLARE_ACCOUNT_ID', None)
        if admin:
            env['FAKE_ADMIN'] = '1'
        result = subprocess.run(['bash', str(SCRIPT), '--yes', *args], env=env,
                                capture_output=True, text=True, timeout=60)
        logs = list((root / 'logs').glob('setup-r2-admin-*.log'))
        log = logs[0].read_text() if logs else ''
        return result, root, log

    def test_help_prints_the_header_comment(self):
        result = subprocess.run(['bash', str(SCRIPT), '-h'], capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, 0)
        self.assertIn('Usage:', result.stdout)
        self.assertIn('bash scripts/setup-r2-admin.sh', result.stdout)

    def test_existing_admin_remote_is_left_alone(self):
        result, root, _ = self.run_script(configured=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('already configured and lists buckets', result.stdout)
        self.assertFalse((root / 'rclone.conf').exists())

    def test_new_remote_is_written_from_the_existing_account_and_env_keys(self):
        result, root, log = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('the token is account-wide', result.stdout)
        self.assertIn('Admin Read & Write', result.stdout)
        config = configparser.ConfigParser(interpolation=None)
        config.read(root / 'rclone.conf')
        self.assertEqual(config['r2-admin']['endpoint'],
                         f'https://{ACCOUNT}.r2.cloudflarestorage.com')
        self.assertEqual(config['r2-admin']['access_key_id'], 'FAKEKEYID')
        self.assertEqual(os.stat(root / 'rclone.conf').st_mode & 0o777, 0o600)
        for text in (result.stdout, result.stderr, log):
            self.assertNotIn(SECRET, text)
        self.assertIn('Setup complete', log)

    def test_bucket_scoped_keys_are_reported(self):
        result, _, _ = self.run_script(admin=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('listing buckets was denied', result.stdout)

    def test_missing_bucket_is_an_error(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = {k: v for k, v in os.environ.items() if k != 'R2_BUCKET'}
        env.update(SETUP_LOG_DIR=directory.name, RCLONE_CONFIG=directory.name + '/c')
        result = subprocess.run(['bash', str(SCRIPT), '--yes', '--remote', 'no-such-r2'],
                                env=env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('bucket required', result.stdout)


if __name__ == '__main__':
    unittest.main()
