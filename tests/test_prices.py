"""Quarantine slice 4: dated cost estimate in plan, and lifecycle --print."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


BIN = Path(__file__).resolve().parents[1] / 'bin'
sys.path.insert(0, str(BIN))
import plan  # noqa: E402
import prices  # noqa: E402
import quarantine_cli as cli  # noqa: E402

CONFIG = ('[r2]\ntype = s3\nprovider = Cloudflare\n'
          '[aws]\ntype = s3\nprovider = AWS\nregion = us-east-2\n'
          '[west]\ntype = s3\nprovider = AWS\nregion = us-west-2\n'
          '[box]\ntype = sftp\nhost = example.invalid\n')


def no_subprocess(*args, **kwargs):
    raise AssertionError(f'unexpected subprocess call: {args[0] if args else kwargs}')


class PriceTests(unittest.TestCase):
    def test_worked_examples_to_the_cent(self):
        scenario = prices.estimate(57.4e9, 20_312, 30, 'r2')
        self.assertAlmostEqual(scenario['storage'], 0.8610, places=4)
        self.assertAlmostEqual(scenario['requests'], 0.0914, places=4)
        self.assertEqual(prices.dollars(scenario['total']), '$0.95')
        scenario = prices.estimate(57.4e9, 20_312, 30, 's3-us-east-2')
        self.assertAlmostEqual(scenario['storage'], 1.3202, places=4)
        self.assertAlmostEqual(scenario['requests'], 0.1016, places=4)
        self.assertEqual(prices.dollars(scenario['total']), '$1.42')
        self.assertEqual(prices.dollars(prices.estimate(50e9, 2_000, 30, 'r2')['total']),
                         '$0.76')
        self.assertEqual(prices.dollars(prices.estimate(50e9, 2_000, 30,
                                                        's3-us-east-2')['total']), '$1.16')
        self.assertEqual(prices.estimate(0, 0, 30, 'r2')['total'], 0)

    def test_only_r2_and_aws_us_east_2_are_priced(self):
        self.assertEqual(prices.backend_key('s3', {'provider': 'Cloudflare'}), 'r2')
        self.assertEqual(prices.backend_key('s3', {'provider': 'AWS', 'region': 'us-east-2'}),
                         's3-us-east-2')
        for kind, metadata in (('s3', {'provider': 'AWS', 'region': 'us-west-2'}),
                               ('s3', {'provider': 'AWS'}), ('s3', {'provider': 'Minio'}),
                               ('local', {}), ('sftp', {'type': 'sftp'})):
            self.assertIsNone(prices.backend_key(kind, metadata), (kind, metadata))

    def test_multipart_copies_count_one_request_per_part(self):
        cutoff = prices.COPY_CUTOFF
        self.assertEqual(cutoff, 4_999_341_932)
        self.assertEqual(prices.copy_requests([1, cutoff, cutoff + 1, int(12.5e9)]),
                         1 + 1 + 2 + 3)


class PlanCostTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.source = self.root / 'source'
        (self.source / 'cache').mkdir(parents=True)
        (self.source / 'keep.txt').write_text('k')
        self.excludes = self.root / 'exclude.txt'
        self.excludes.write_text('cache/\n')
        (self.root / 'rclone.conf').write_text(CONFIG)

    def tearDown(self):
        self.directory.cleanup()

    def sparse(self, count, size):
        for index in range(count):
            with (self.source / 'cache' / f'f{index:05d}.bin').open('wb') as stream:
                stream.truncate(size)

    def plan(self, dest, *extra):
        result = subprocess.run(
            [sys.executable, str(BIN / 'plan.py'), str(self.source), dest, '--exclude-file',
             str(self.excludes), '--limit', '1', *extra], capture_output=True, text=True,
            env={**os.environ, 'RCLONE_CONFIG': str(self.root / 'rclone.conf')}, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stderr

    def test_excluded_copies_of_the_worked_scenario_on_r2_and_s3(self):
        self.sparse(20_000, 2_500_000)  # 50.0 GB of excluded copies, 20,000 objects
        r2 = self.plan('r2:bucket/photos', '--quarantine-days', '30')
        lines = r2[r2.index('COST'):].splitlines()
        self.assertEqual(lines[:5], [
            'COST\tCloudflare R2 Standard · prices dated 2026-10-17',
            '  storage\tup to 50.0 GB held 30 days = 50.0 GB-months × $0.015\t$0.75',
            '  requests\tup to 20,000 server-side copies × $4.50 per million\t$0.09',
            '  deletes\tfree',
            '  extra for this pass\tup to $0.84\timmediate delete: $0.00'])
        self.assertEqual(lines[5], '  replaced versions\tnot known before the pass; they add '
                                   'storage in proportion to churn')
        self.assertTrue(lines[6].startswith('  Ignores the free tier (10 GB-month and 1 '
                                            'million Class A requests a month). Excluded '
                                            'copies are counted as if all are at the '
                                            'destination. Held objects are purged 20'))
        s3 = self.plan('aws:bucket/photos', '--quarantine-days', '30')
        lines = s3[s3.index('COST'):].splitlines()
        self.assertEqual(lines[:5], [
            'COST\tAWS S3 Standard us-east-2 · prices dated 2026-10-17',
            '  storage\tup to 50.0 GB held 30 days = 50.0 GB-months × $0.023\t$1.15',
            '  requests\tup to 20,000 server-side copies × $0.005 per 1,000\t$0.10',
            '  deletes\tno separate price',
            '  extra for this pass\tup to $1.25\timmediate delete: $0.00'])

    def test_unpriced_destinations_show_bytes_and_days_only(self):
        self.sparse(4, int(12.5e9))
        for dest, where in ((str(self.root / 'card' / 'dest'), 'a local destination'),
                            ('box:backups/photos', 'this sftp backend'),
                            ('west:bucket/photos', 'this s3 backend in us-west-2')):
            with self.subTest(dest=dest):
                output = self.plan(dest, '--quarantine-days', '30')
                lines = output[output.index('COST'):].splitlines()
                self.assertEqual(lines[:3], [
                    f'COST\tprice unknown for {where}: it is not in the price table, so this '
                    'is unpriced, not a sign of high cost',
                    '  storage\tup to 50.0 GB of excluded copies held 30 days = 50.0 GB-months',
                    '  copies\tup to 4 objects'])
                self.assertNotIn('$', output[output.index('COST'):])

    def test_multipart_objects_are_counted_per_part_and_said(self):
        self.sparse(4, int(12.5e9))
        output = self.plan('r2:bucket/photos', '--quarantine-days', '30')
        self.assertIn('  requests\tup to 12 server-side copies × $4.50 per million\t$0.00',
                      output)
        self.assertIn('  4 objects above 4.656 GiB are copied in parts; the request count '
                      'includes one per part', output)

    def test_replaced_holdings_are_quoted_from_the_index_not_priced(self):
        state = self.root / 'state'
        state.mkdir()
        import quarantine
        holder = quarantine.Quarantine(state, 'r2:bucket/photos', 'state', 30, kind='s3')
        holder.journal(state, 'copy_batches', holder.next_run(),
                       [('notes.txt', 7_400_000_000, None)])
        with patch.object(plan, 'remote_metadata', return_value={'provider': 'Cloudflare'}):
            lines = plan.cost_lines(30, 'r2:bucket/photos', [2_500_000] * 4, state)
        self.assertIn('  replaced versions\tnot known before the pass; they add storage in '
                      'proportion to churn (held now: 1 objects · 7.4 GB)', lines)
        self.assertIn('  extra for this pass\tup to $0.00\timmediate delete: $0.00', lines)

    def test_quarantine_off_plan_has_no_cost_lines(self):
        self.sparse(2, 1000)
        output = self.plan('r2:bucket/photos')
        self.assertIn('QUARANTINE\toff · excluded copies are deleted immediately · changed '
                      'files overwrite the old copy', output)
        self.assertNotIn('COST', output)
        self.assertNotIn('$', output)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        (self.root / 'rclone.conf').write_text(CONFIG)
        self.env = patch.dict(os.environ, {'RCLONE_CONFIG': str(self.root / 'rclone.conf')})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.directory.cleanup()

    def job(self, dest, days=30, name='photos'):
        state = self.root / name
        state.mkdir()
        (state / 'job.json').write_text(json.dumps({
            'source': str(self.root), 'destination': dest,
            'exclusion_file': str(self.root / 'exclude.txt'), 'require_mount': False}))
        (state / 'options.json').write_text(json.dumps(
            {'quarantine_days': days} if days else {}))
        return state

    def run_cli(self, *argv):
        out, err = [], []
        with patch('builtins.print', lambda *a, file=None, **k:
                   (err if file is sys.stderr else out).append(' '.join(map(str, a)))), \
             patch('subprocess.run', no_subprocess), patch('subprocess.Popen', no_subprocess):
            code = cli.main(list(argv))
        return code, '\n'.join(out), '\n'.join(err)

    def test_prints_a_prefix_scoped_rule_and_the_caveats_without_any_call(self):
        state = self.job('r2:will-backup/projects')
        code, out, err = self.run_cli('lifecycle', '--print', '--state-dir', str(state))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {'Rules': [{
            'ID': 'erawan-quarantine-photos',
            'Filter': {'Prefix': '.erawan-quarantine/photos/'},
            'Status': 'Enabled', 'Expiration': {'Days': 30}}]})
        for fact in ('Erawan never applies this rule. It expires '
                     'will-backup/.erawan-quarantine/photos/ after 30 days.',
                     "Putting a lifecycle configuration replaces the bucket's whole rule set.",
                     'aws s3api get-bucket-lifecycle-configuration --bucket will-backup',
                     'Age counts from LastModified, which a move resets (measured on R2 and '
                     'S3), so the 30 days run from quarantine time.',
                     'quarantine list can still show objects it has expired, and restoring '
                     'one fails its size check. Run erawan backup quarantine reindex '
                     f'--state-dir {state} to reconcile the index with the bucket.'):
            self.assertIn(fact, err)

    def test_refuses_when_off_local_or_not_s3(self):
        cases = ((self.job('r2:bucket/photos', days=None, name='off'),
                  '✗ Quarantine is off for off; nothing is held.'),
                 (self.job(str(self.root / 'card' / 'dest'), name='local'),
                  'is not a bucket; lifecycle rules apply to S3 and R2 destinations only.'),
                 (self.job('box:backups/photos', name='sftp'),
                  '✗ box:backups/photos is an rclone sftp remote; lifecycle rules apply to S3 '
                  'and R2 destinations only.'))
        for state, message in cases:
            with self.subTest(state=state.name):
                code, out, err = self.run_cli('lifecycle', '--print', '--state-dir', str(state))
                self.assertEqual((code, out), (1, ''))
                self.assertIn(message, err)

    def test_requires_print(self):
        with self.assertRaises(SystemExit):
            with patch('sys.stderr'):
                cli.main(['lifecycle', '--state-dir', str(self.job('r2:b/p'))])


if __name__ == '__main__':
    unittest.main()
