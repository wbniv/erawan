"""--storage-class for S3-type destinations (plan docs/plans/2026-11-14-s3-storage-class.md).

Mirrors test_multipart.py: runner tests use a remote named ``fx3`` of rclone
type s3 for detection, and every rclone call is rewritten to the local
``fixture`` remote with the --s3-* flags dropped, so nothing leaves the host.
The opt-in live check (verification step 3) is not here.
"""

import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import storage_class  # noqa: E402
from test_run_windows import COMMON_PREFIX, Fixture, limit_resources  # noqa: E402
import test_run_windows  # noqa: E402


GB = 10 ** 9
FLAG = '--s3-storage-class'
CLOUDFLARE = {'provider': 'Cloudflare'}


class UnitTests(unittest.TestCase):
    def test_parse_accepts_the_two_classes_case_insensitively(self):
        self.assertEqual(storage_class.parse('standard_ia'), 'STANDARD_IA')
        self.assertEqual(storage_class.parse(' STANDARD '), 'STANDARD')
        for bad in ('GLACIER', 'IA', '', 'off'):
            with self.subTest(bad=bad), self.assertRaisesRegex(
                    ValueError, '--storage-class .* is not one of STANDARD, STANDARD_IA'):
                storage_class.parse(bad)

    def test_flags_only_when_a_class_is_saved(self):
        self.assertEqual(storage_class.flags({'storage_class': 'STANDARD_IA'}),
                         [FLAG, 'STANDARD_IA'])
        self.assertEqual(storage_class.flags({'chunk_size': 1}), [])
        self.assertEqual(storage_class.flags({}), [])

    def lines(self, chosen='STANDARD_IA', **kwargs):
        defaults = dict(key='r2', copy_bytes=75 * GB, read_back_bytes=0, quarantine_days=30)
        return storage_class.plan_lines({'storage_class': chosen} if chosen else {},
                                        **{**defaults, **kwargs})

    def test_standard_and_unset_print_no_warning(self):
        self.assertEqual(self.lines('STANDARD', read_back_bytes=75 * GB, quarantine_days=None,
                                    copy_bytes=GB), ['STORAGE_CLASS\tSTANDARD'])
        (line,) = self.lines(None)
        self.assertTrue(line.startswith('STORAGE_CLASS\tnot set'))

    def test_the_plans_mockup_for_a_75_gb_job(self):
        lines = self.lines(read_back_bytes=75 * GB, quarantine_days=None)
        self.assertEqual(lines, [
            'STORAGE_CLASS\tSTANDARD_IA (Infrequent Access): 75.0 GB ≈ $0.75/month',
            '  ⚠ verify-mode content reads 75.0 GB back: ≈ $0.75 retrieval per verification; '
            'hash mode reads nothing',
            '  ⚠ objects replaced or pruned within 30 days are billed for 30 days: without '
            '--quarantine-days they are deleted at once'])

    def test_each_warning_alone(self):
        self.assertEqual(len(self.lines()), 1)  # 30 days held, nothing read, over 10 GB
        self.assertIn('--quarantine-days 7 is under 30', self.lines(quarantine_days='7')[1])
        self.assertEqual(len(self.lines(quarantine_days=45)), 1)
        small = self.lines(copy_bytes=4 * GB)
        self.assertIn('4.0 GB is under 10 GB', small[1])
        self.assertIn('costs more', small[1])
        read = self.lines(read_back_bytes=2 * GB)
        self.assertEqual(len(read), 2)
        self.assertIn('≈ $0.02 retrieval', read[1])

    def test_source_deletion_explains_why_content_is_not_optional(self):
        lines = self.lines(read_back_bytes=GB, delete_source=True)
        self.assertIn('--delete-source-after-verify requires it', lines[1])
        self.assertNotIn('hash mode reads nothing', lines[1])

    def test_an_unpriced_backend_gets_warnings_but_no_dollars(self):
        lines = self.lines(key=None, copy_bytes=GB, read_back_bytes=GB, quarantine_days=None)
        self.assertNotIn('$', ' '.join(lines))
        self.assertIn('Infrequent Access bills retrieval per GB', lines[1])
        self.assertEqual(len(lines), 3)  # no free-tier claim for a provider we do not price

    def test_a_changed_class_says_the_destination_now_holds_both(self):
        lines = self.lines('STANDARD', previous='STANDARD_IA')
        self.assertIn('objects already uploaded stay STANDARD_IA', lines[1])
        self.assertEqual(len(self.lines('STANDARD_IA', previous='STANDARD_IA')), 1)


class PlanTests(unittest.TestCase):
    def plan(self, *args, size=0, metadata=CLOUDFLARE):
        import plan
        stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source'
            source.mkdir()
            if size:
                with (source / 'big.bin').open('wb') as big:
                    big.truncate(size)  # sparse: plan only stats
            argv = ['plan.py', str(source), *args]
            with patch.object(sys, 'argv', argv), patch.object(sys, 'stderr', stderr), \
                 patch.object(plan, 'memory_available', lambda: 12 * 2 ** 30), \
                 patch.object(plan, 'remote_metadata', return_value=metadata), \
                 patch.object(sys, 'stdout', io.StringIO()):
                try:
                    plan.main()
                    code = 0
                except SystemExit as exc:
                    code = exc.code
        return code, stderr.getvalue()

    def test_step_2_infrequent_access_prints_class_and_each_warning(self):
        code, text = self.plan('r2:bucket/photos', '--storage-class', 'STANDARD_IA',
                               '--verify-mode', 'content', size=75 * GB)
        self.assertEqual(code, 0, text)
        self.assertIn('STORAGE_CLASS\tSTANDARD_IA (Infrequent Access): 75.0 GB ≈ $0.75/month\n',
                      text)
        self.assertIn('  ⚠ verify-mode content reads 75.0 GB back: ≈ $0.75 retrieval per '
                      'verification; hash mode reads nothing\n', text)
        self.assertIn('  ⚠ objects replaced or pruned within 30 days are billed for 30 days',
                      text)
        self.assertNotIn('under 10 GB', text)

    def test_step_2_hash_verification_and_a_long_quarantine_warn_of_nothing(self):
        code, text = self.plan('r2:bucket/photos', '--storage-class', 'STANDARD_IA',
                               '--quarantine-days', '30', size=75 * GB)
        self.assertEqual(code, 0, text)
        lines = [line for line in text.splitlines() if 'STORAGE_CLASS' in line or '⚠' in line]
        self.assertEqual(len(lines), 1, lines)  # local source to S3 resolves to hash
        code, text = self.plan('r2:bucket/photos', '--storage-class', 'STANDARD_IA',
                               '--quarantine-days', '7', size=75 * GB)
        self.assertIn('--quarantine-days 7 is under 30', text)

    def test_step_2_a_small_job_and_source_deletion(self):
        code, text = self.plan('r2:bucket/photos', '--storage-class', 'STANDARD_IA',
                               '--quarantine-days', '30', size=GB)
        self.assertIn('⚠ 1.0 GB is under 10 GB', text)
        code, text = self.plan('r2:bucket/photos', '--storage-class', 'STANDARD_IA',
                               '--quarantine-days', '30', '--delete-source-after-verify',
                               size=75 * GB)
        self.assertIn('verify-mode content reads 75.0 GB back', text)
        self.assertIn('--delete-source-after-verify requires it', text)

    def test_step_2_no_warning_for_standard_or_an_unset_class(self):
        for args in (('--storage-class', 'STANDARD'), ()):
            with self.subTest(args=args):
                code, text = self.plan('r2:bucket/photos', *args, '--verify-mode', 'content',
                                       size=GB)
                self.assertEqual(code, 0, text)
                self.assertNotIn('⚠', text)
                self.assertIn('STORAGE_CLASS\t', text)

    def test_off_removes_the_class_and_bad_input_is_refused(self):
        code, text = self.plan('r2:bucket/photos', '--storage-class', 'off')
        self.assertIn('STORAGE_CLASS\tnot set', text)
        code, text = self.plan('r2:bucket/photos', '--storage-class', 'GLACIER')
        self.assertEqual(code, 2)
        self.assertIn('--storage-class GLACIER is not one of STANDARD, STANDARD_IA', text)

    def test_local_destinations_refuse_it_and_print_nothing(self):
        code, text = self.plan('/mnt/card/photos', '--storage-class', 'STANDARD_IA')
        self.assertEqual(code, 2)
        self.assertIn('apply only to S3-type destinations', text)
        code, text = self.plan('/mnt/card/photos')
        self.assertNotIn('STORAGE_CLASS', text)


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
            if part == FLAG:
                skip = True
                continue
            if isinstance(part, str) and part.startswith('fx3:'):
                part = f'fixture:{self.store}/{part[4:]}'
            result.append(part)
        return result

    def run_s3(self, *extra):
        runner = test_run_windows.backup
        return self.fixture.run(*extra, clock=time.time, rewrite=self.local,
                                dest='fx3:bucket/dest')

    def copies(self):
        return [command for command in self.fixture.commands
                if command[:4] == COMMON_PREFIX and 'copy' in command]

    def test_step_1_flag_reaches_copies_only_and_is_saved(self):
        (self.fixture.source / 'c.log').write_bytes(b'three')
        (self.store / 'bucket/dest/c.log').write_bytes(b'old')
        self.fixture.excludes.write_text('c.log\n')
        code = self.run_s3('--storage-class', 'standard_ia', '--quarantine-days', '30')
        self.assertEqual(code, 0, self.fixture.log())
        self.assertEqual(self.fixture.options()['storage_class'], 'STANDARD_IA')
        self.assertTrue(self.copies())
        seen = set()
        for command in self.fixture.commands:
            if command in self.copies():
                at = command.index(FLAG)
                self.assertEqual(command[at:at + 2], [FLAG, 'STANDARD_IA'])
                seen.add('copy')
            else:
                self.assertNotIn(FLAG, command)
                seen.update(verb for verb in ('move', 'check', 'purge', 'lsjson')
                            if verb in command)
        self.assertEqual(seen, {'copy', 'move', 'check', 'purge', 'lsjson'})
        self.assertIn('Storage class: STANDARD_IA', self.fixture.log())
        status = json.loads((self.fixture.state / 'status.json').read_text())
        self.assertEqual(status['storage_class'], 'STANDARD_IA')

    def test_step_4_a_resumed_run_keeps_the_class_without_the_flag(self):
        self.assertEqual(self.run_s3('--storage-class', 'STANDARD_IA'), 0, self.fixture.log())
        (self.fixture.source / 'b.txt').write_bytes(b'two')
        self.assertEqual(self.run_s3(), 0, self.fixture.log())
        self.assertEqual(self.fixture.options()['storage_class'], 'STANDARD_IA')
        copies = self.copies()
        self.assertTrue(copies)
        for command in copies:
            self.assertIn('STANDARD_IA', command[command.index(FLAG):][:2])

    def test_step_1_off_removes_it_and_changing_it_is_logged(self):
        self.assertEqual(self.run_s3('--storage-class', 'STANDARD_IA'), 0, self.fixture.log())
        self.assertEqual(self.run_s3('--storage-class', 'STANDARD'), 0, self.fixture.log())
        self.assertEqual(self.fixture.options()['storage_class'], 'STANDARD')
        self.assertIn('Storage class: STANDARD (was STANDARD_IA: objects already uploaded '
                      'keep it)', self.fixture.log())
        self.assertEqual(self.run_s3('--storage-class', 'off'), 0, self.fixture.log())
        self.assertNotIn('storage_class', self.fixture.options())
        self.assertFalse(any(FLAG in command for command in self.fixture.commands))
        status = json.loads((self.fixture.state / 'status.json').read_text())
        self.assertIsNone(status['storage_class'])

    def test_an_unset_class_adds_no_flag_and_no_status_key(self):
        self.assertEqual(self.run_s3(), 0, self.fixture.log())
        self.assertFalse(any(FLAG in command for command in self.fixture.commands))
        self.assertNotIn('storage_class', self.fixture.options())
        status = json.loads((self.fixture.state / 'status.json').read_text())
        self.assertNotIn('storage_class', status)

    def test_step_1_non_s3_destination_and_unknown_class_refuse(self):
        stderr = io.StringIO()
        with patch.object(sys, 'stderr', stderr), self.assertRaises(SystemExit):
            self.fixture.run('--storage-class', 'STANDARD_IA', clock=time.time)
        self.assertIn('apply only to S3-type destinations (rclone type s3, including R2); '
                      f'fixture:{self.fixture.dest} is local', stderr.getvalue())
        stderr = io.StringIO()
        with patch.object(sys, 'stderr', stderr), self.assertRaises(SystemExit):
            self.run_s3('--storage-class', 'GLACIER')
        self.assertIn('--storage-class GLACIER is not one of STANDARD, STANDARD_IA',
                      stderr.getvalue())
        self.assertFalse((self.fixture.state / 'options.json').exists())


if __name__ == '__main__':
    unittest.main()
