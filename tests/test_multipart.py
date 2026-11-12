"""Multipart controls and the memory guard (run-windows plan slice 3, Verification step 7).

S3-type runs use a remote named ``fx3`` of rclone type s3 for detection; every
rclone call is rewritten to the local ``fixture`` remote with the --s3-* flags
dropped, so the command lines are the runner's own and nothing leaves the host.
"""

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import backup  # noqa: E402
import multipart  # noqa: E402
from test_run_windows import COMMON_PREFIX, Fixture, limit_resources  # noqa: E402
import test_run_windows  # noqa: E402


MIB, GIB = 2 ** 20, 2 ** 30
VALUED = {'--s3-chunk-size', '--s3-upload-concurrency'}


class UnitTests(unittest.TestCase):
    def test_parsing_units_and_minimum(self):
        self.assertEqual(multipart.parse_chunk('16MiB', backup.parse_size), 16 * MIB)
        self.assertEqual(multipart.parse_chunk('5MiB', backup.parse_size), 5 * MIB)
        with self.assertRaisesRegex(ValueError, "below S3's 5 MiB minimum part size"):
            multipart.parse_chunk('4MiB', backup.parse_size)
        with self.assertRaisesRegex(ValueError, "below S3's 5 MiB minimum"):
            multipart.parse_chunk('5000000', backup.parse_size)  # bytes: 4.77 MiB
        self.assertEqual(multipart.parse_concurrency('8'), 8)
        for bad in ('0', '-1', 'lots', '2.5'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                multipart.parse_concurrency(bad)
        # Bytes with a B suffix: rclone reads a bare number as KiB.
        self.assertEqual(multipart.flags({'chunk_size': 16 * MIB, 'upload_concurrency': 8}),
                         ['--s3-chunk-size', '16777216B', '--s3-upload-concurrency', '8'])
        self.assertEqual(multipart.flags({}), [])

    def test_memory_for_the_plan_table_rows(self):
        for chunk, concurrency, shown in ((5, 4, '320 MiB'), (16, 8, '2.0 GiB'),
                                          (64, 4, '4.0 GiB')):
            options = {'chunk_size': chunk * MIB, 'upload_concurrency': concurrency}
            with self.subTest(chunk=chunk):
                self.assertEqual(multipart.size_text(multipart.implied(16, options)), shown)
        self.assertEqual(multipart.implied(16, {}), 320 * MIB)  # rclone's defaults
        self.assertEqual(multipart.implied(1, {'chunk_size': 64 * MIB}), 256 * MIB)

    def test_warning_refusal_override_and_unknown(self):
        big = {'chunk_size': 64 * MIB, 'upload_concurrency': 4}
        verdict, line, notes = multipart.assess(16, {'chunk_size': 16 * MIB,
                                                     'upload_concurrency': 8}, 64 * GIB)
        self.assertEqual((verdict, notes), ('warn', ['⚠ 2.0 GiB of upload buffers is above '
                                                     '1 GiB']))
        verdict, line, notes = multipart.assess(16, big, 12 * GIB)
        self.assertEqual(line, 'chunk 64 MiB × 4 parts at once × 16 files = 4.0 GiB of '
                               'memory · 12.0 GiB available')
        self.assertEqual((verdict, notes), ('refuse', [
            '✗ refused: 4.0 GiB is more than a quarter of the 12.0 GiB available (3.0 GiB); '
            'lower --chunk-size, --upload-concurrency or --transfers, or pass '
            '--accept-memory']))
        self.assertEqual(multipart.assess(16, big, 12 * GIB, accept=True)[0], 'warn')
        self.assertEqual(multipart.assess(16, big, 32 * GIB)[0], 'warn')  # above 1 GiB only
        verdict, line, notes = multipart.assess(16, big, None)
        self.assertEqual(verdict, 'warn')
        self.assertIn('available memory unknown', line)
        self.assertIn('not refused', notes[0])
        # rclone's defaults are shown, never judged.
        self.assertEqual(multipart.assess(16, {}, MIB)[0], 'ok')

    def test_mem_available_reads_proc_meminfo_or_none(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'meminfo'
            path.write_text('MemTotal:       32000000 kB\nMemAvailable:   12582912 kB\n')
            self.assertEqual(multipart.mem_available(str(path)), 12 * GIB)
            path.write_text('MemTotal:       32000000 kB\n')
            self.assertIsNone(multipart.mem_available(str(path)))
            self.assertIsNone(multipart.mem_available(str(Path(directory) / 'missing')))


class PlanTests(unittest.TestCase):
    def plan(self, *args, available=12 * GIB):
        import plan
        stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source'
            source.mkdir()
            argv = ['plan.py', str(source), *args]
            with patch.object(sys, 'argv', argv), patch.object(sys, 'stderr', stderr), \
                 patch.object(plan, 'memory_available', lambda: available), \
                 patch.object(sys, 'stdout', io.StringIO()):
                try:
                    plan.main()
                    code = 0
                except SystemExit as exc:
                    code = exc.code
        return code, stderr.getvalue()

    def test_step_7_sixteen_transfers_at_64_mib_by_4_refuses(self):
        code, text = self.plan('r2:bucket/photos', '--chunk-size', '64MiB',
                               '--upload-concurrency', '4')
        self.assertEqual(code, 0)  # printed, as the quarantine refusal is
        self.assertIn('MULTIPART\tchunk 64 MiB × 4 parts at once × 16 files = 4.0 GiB of '
                      'memory · 12.0 GiB available (set)\n', text)
        self.assertIn('  ✗ refused: 4.0 GiB is more than a quarter of the 12.0 GiB available '
                      '(3.0 GiB)', text)
        code, text = self.plan('r2:bucket/photos', '--chunk-size', '64MiB',
                               '--upload-concurrency', '4', '--accept-memory')
        self.assertIn('accepted with --accept-memory', text)
        self.assertNotIn('refused', text)

    def test_plan_warning_cap_defaults_and_non_s3(self):
        code, text = self.plan('r2:bucket/photos', '--chunk-size', '16MiB',
                               '--upload-concurrency', '8', available=64 * GIB)
        self.assertIn('  ⚠ 2.0 GiB of upload buffers is above 1 GiB', text)
        code, text = self.plan('r2:bucket/photos', '--chunk-size', '64MiB', '--daily-cap',
                               '1GiB', '--zone', 'UTC')
        self.assertIn('× 1 file = 256 MiB of memory', text)
        code, text = self.plan('r2:bucket/photos')
        self.assertIn('MULTIPART\tchunk 5 MiB × 4 parts at once × 16 files = 320 MiB of '
                      'memory · 12.0 GiB available (rclone defaults)', text)
        code, text = self.plan('/mnt/card/photos', '--chunk-size', '16MiB')
        self.assertEqual(code, 2)
        self.assertIn('apply only to S3-type destinations', text)
        code, text = self.plan('/mnt/card/photos')
        self.assertNotIn('MULTIPART', text)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        limit_resources()
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        (self.root / 'job').mkdir()
        self.fixture = Fixture(self.root / 'job')
        self.addCleanup(self.fixture.close)
        self.fixture.config.write_text('[fixture]\ntype = local\n\n'
                                       '[fx3]\ntype = s3\nprovider = Other\n')
        self.store = self.root / 'store'
        (self.store / 'bucket/dest').mkdir(parents=True)
        (self.fixture.source / 'a.txt').write_bytes(b'one')

    def tearDown(self):
        self.directory.cleanup()

    def local(self, command):
        """Run an fx3 command on the local fixture: map the paths, drop --s3-* flags."""
        result, skip = [], False
        for part in command:
            if skip:
                skip = False
                continue
            if part in VALUED:
                skip = True
                continue
            if isinstance(part, str) and part.startswith('--s3-'):
                continue
            if isinstance(part, str) and part.startswith('fx3:'):
                part = f'fixture:{self.store}/{part[4:]}'
            result.append(part)
        return result

    def run_s3(self, *extra, available=12 * GIB):
        # Patch the backup module the fixture runs: other test files may load
        # their own copy of backup.py under the same name.
        runner = test_run_windows.backup
        with patch.object(runner, 'memory_available', lambda: available):
            return self.fixture.run(*extra, clock=time.time, rewrite=self.local,
                                    dest='fx3:bucket/dest')

    def test_refusal_before_anything_and_accept_memory(self):
        stderr = io.StringIO()
        with patch.object(sys, 'stderr', stderr), self.assertRaises(SystemExit):
            self.run_s3('--chunk-size', '64MiB', '--upload-concurrency', '4')
        self.assertIn('Multipart memory: chunk 64 MiB × 4 parts at once × 16 files = 4.0 GiB',
                      stderr.getvalue())
        self.assertIn('--accept-memory', stderr.getvalue())
        self.assertEqual(self.fixture.runner_commands(), [])  # only a config read ran
        self.assertFalse((self.fixture.state / 'options.json').exists())
        code = self.run_s3('--chunk-size', '64MiB', '--upload-concurrency', '4',
                           '--accept-memory')
        self.assertEqual(code, 0, self.fixture.log())
        self.assertNotIn('accept', json.dumps(self.fixture.options()))  # not saved
        self.assertIn('accepted with --accept-memory', self.fixture.log())

    def test_flags_only_on_copies_and_off_removes_them(self):
        (self.fixture.source / 'c.log').write_bytes(b'three')
        (self.store / 'bucket/dest/c.log').write_bytes(b'old')
        self.fixture.excludes.write_text('c.log\n')
        code = self.run_s3('--chunk-size', '16MiB', '--upload-concurrency', '8',
                           '--quarantine-days', '30', available=64 * GIB)
        self.assertEqual(code, 0, self.fixture.log())
        self.assertEqual((self.fixture.options()['chunk_size'],
                          self.fixture.options()['upload_concurrency']), (16 * MIB, 8))
        seen = set()
        for command in self.fixture.commands:
            if command[:4] == COMMON_PREFIX and 'copy' in command:
                at = command.index('--s3-chunk-size')
                self.assertEqual(command[at:at + 4], ['--s3-chunk-size', '16777216B',
                                                      '--s3-upload-concurrency', '8'])
                seen.add('copy')
            else:
                self.assertNotIn('--s3-chunk-size', command)
                self.assertNotIn('--s3-upload-concurrency', command)
                seen.update(verb for verb in ('move', 'check', 'purge', 'lsjson')
                            if verb in command)
        self.assertEqual(seen, {'copy', 'move', 'check', 'purge', 'lsjson'})
        self.assertIn('⚠ 2.0 GiB of upload buffers is above 1 GiB', self.fixture.log())
        code = self.run_s3('--chunk-size', 'off', '--upload-concurrency', 'off')
        self.assertEqual(code, 0, self.fixture.log())
        self.assertFalse(set(multipart.KEYS) & set(self.fixture.options()))
        self.assertFalse(any('--s3-chunk-size' in command for command in self.fixture.commands))

    def test_unknown_memory_warns_and_a_cap_uses_one_transfer(self):
        code = self.run_s3('--chunk-size', '64MiB', '--upload-concurrency', '4',
                           available=None)
        self.assertEqual(code, 0, self.fixture.log())
        self.assertIn('available memory is unknown', self.fixture.log())
        code = self.run_s3('--daily-cap', '1GiB', '--zone', 'UTC', available=2 * GIB)
        self.assertEqual(code, 0, self.fixture.log())  # 64 MiB × 4 × 1 = 256 MiB

    def test_non_s3_destination_refuses_the_options(self):
        stderr = io.StringIO()
        with patch.object(sys, 'stderr', stderr), self.assertRaises(SystemExit):
            self.fixture.run('--chunk-size', '16MiB', clock=time.time)
        self.assertIn('apply only to S3-type destinations (rclone type s3, including R2); '
                      f'fixture:{self.fixture.dest} is local', stderr.getvalue())


if __name__ == '__main__':
    unittest.main()
