"""Docker path spelling and identity guards without a Docker daemon."""

from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import backup  # noqa: E402
import docker_endpoint as docker  # noqa: E402
import wizard  # noqa: E402


class DockerEndpointTests(unittest.TestCase):
    def test_exact_path_spelling_and_navigation(self):
        root = 'docker://app-1/var/été 100%'
        self.assertEqual(docker.normalize(root + '/'), root)
        self.assertEqual(docker.join(root, 'new file'), root + '/new file')
        self.assertEqual(docker.parent(root + '/new file'), root)
        self.assertEqual(docker.parent(root, root), root)
        for bad in ('docker://app-1/var/../etc', 'docker://app-1/var//etc',
                    'docker://app-1/var/./etc', 'docker://app-1/var/line\nfeed',
                    'docker://app-1'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                docker.split(bad)

    def test_identity_pid_and_symlink_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'data').mkdir()
            (root / 'escape').symlink_to(root / 'data', target_is_directory=True)
            name = 'docker://fixture' + str(root)
            details = {'context': 'fixture', 'daemon': 'daemon-1',
                       'endpoint': 'unix:///fixture.sock', 'container_id': 'a' * 64,
                       'pid': os.getpid(), 'running': True}
            with patch.object(docker, 'identity', return_value=details):
                self.assertTrue(docker.host_path(name + '/data').endswith('/data'))
                with self.assertRaisesRegex(ValueError, 'symlink'):
                    docker.host_path(name + '/escape/file', allow_missing=True)
                with self.assertRaisesRegex(RuntimeError, 'restarted'):
                    docker.host_path(name, expected_pid=os.getpid() + 1)
                with self.assertRaisesRegex(RuntimeError, 'identity changed'):
                    docker.host_path(name, expected={'container_id': 'b' * 64})
            with patch.object(docker, 'identity', return_value={**details, 'running': False}):
                with self.assertRaisesRegex(RuntimeError, 'stopped'):
                    docker.host_path(name)

    def test_saved_job_rejects_name_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'state'
            state.mkdir()
            source = root / 'source'
            source.mkdir()
            excludes = root / 'exclude.txt'
            excludes.touch()
            identity = {'context': 'fixture', 'daemon': 'daemon-1',
                        'endpoint': 'unix:///fixture.sock', 'container_id': 'a' * 64}
            dest = 'docker://app-1/backup/job'
            with patch.object(backup, 'docker_binding', return_value=identity):
                backup.bind_job(state, source, dest, excludes, False)
            with patch.object(backup, 'docker_binding', return_value={
                    **identity, 'container_id': 'b' * 64}):
                with self.assertRaises(backup.EndpointChanged):
                    backup.check_job_binding(state, source, dest, excludes, False)

    def test_wizard_offers_running_container_destination(self):
        details = {'context': 'fixture', 'container_id': 'a' * 64}
        values = {'provider': 'docker'}
        with patch('browser.running_containers', return_value=['app-1']), \
             patch.object(wizard, 'interactive_menu', return_value=0), \
             patch.object(wizard, 'ask', return_value='/backup/job'), \
             patch.object(wizard, 'docker_binding', return_value=details), \
             patch.object(wizard, 'docker_host_path', return_value='/proc/123/root/backup/job'), \
             patch.object(wizard, 'say'):
            wizard.choose_docker_destination(values)
        self.assertEqual(values['dest'], 'docker://app-1/backup/job')

    def test_positional_docker_source_preserves_url(self):
        source = 'docker://app-1/var/data'
        with patch.object(sys, 'argv', ['erawan backup run', source, '/mnt/backup']), \
             patch.object(backup, 'source_from_location', side_effect=RuntimeError('fixture')) as lookup, \
             patch.object(sys, 'stderr'):
            with self.assertRaises(SystemExit):
                backup.main()
        lookup.assert_called_once_with(source)


if __name__ == '__main__':
    unittest.main()
