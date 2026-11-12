"""Opt-in live test of Erawan quarantine against one disposable AWS S3 bucket.

Skipped unless ``ERAWAN_S3_LIVE=1``. It uses the AWS CLI profile named by
``AWS_PROFILE`` (default ``wf-terraform``) and region ``us-east-2`` (override
with ``ERAWAN_S3_LIVE_REGION``), creates ONE bucket named
``erawan-s3live-<12 hex>``, writes a few KB, and deletes every object
version, every delete marker and then the bucket, in ``finally`` and again
via ``atexit``. No other bucket is listed, changed or deleted, and no IAM
user, key or policy is created.

rclone reaches S3 through a temporary config whose remotes use
``env_auth = true``, so no credential is written to disk or printed. A shim
named ``rclone`` on PATH logs each invocation's argv (never the environment)
and runs the real rclone under ``ulimit -c 0`` / ``ulimit -v 2000000`` with a
120 s wall-clock limit.

The record is written to ``ERAWAN_S3_LIVE_RESULTS`` (default: a file in
the system temporary directory, printed at the end).

Phases: A direct rclone ``copy --backup-dir`` with and without
``--s3-no-check-bucket`` and with and without a region; B the real Erawan
runner and ``backup quarantine list | restore | purge``; C a versioned bucket;
D ``lifecycle --print``.
"""

import atexit
import datetime
import io
import json
import os
from pathlib import Path
import re
import resource
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / 'bin'
ERAWAN = BIN / 'erawan'
sys.path.insert(0, str(BIN))
import backup  # noqa: E402

ENABLED = os.environ.get('ERAWAN_S3_LIVE') == '1'
PROFILE = os.environ.get('AWS_PROFILE') or 'wf-terraform'
REGION = os.environ.get('ERAWAN_S3_LIVE_REGION') or 'us-east-2'
CALL_TIMEOUT = 120
JOB = 'erawans3live'
RCLONE_VERBS = {'copy', 'copyto', 'move', 'moveto', 'sync', 'lsjson', 'lsf', 'ls', 'lsl',
                'lsd', 'purge', 'delete', 'deletefile', 'cat', 'check', 'cryptcheck',
                'backend', 'config', 'mkdir', 'rmdir', 'rmdirs', 'version', 'size',
                'hashsum', 'md5sum', 'sha1sum', 'about', 'touch', 'rcat', 'tree'}

SHIM = r'''#!{python} -I
# Erawan S3 live-test shim: log argv (never the environment), run the real rclone.
import json, os, resource, signal, subprocess, sys, time, uuid
REAL, LOG, LIMIT = {real!r}, {log!r}, {limit!r}
ident = uuid.uuid4().hex[:8]
with open(LOG, 'a', encoding='utf-8') as log:
    log.write(json.dumps({{'id': ident, 't': time.time(), 'argv': sys.argv[1:]}}) + '\n')
def limits():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (2000000 * 1024, 2000000 * 1024))
child = subprocess.Popen([REAL, *sys.argv[1:]], preexec_fn=limits)
def forward(signum, frame):
    child.send_signal(signum)
for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(number, forward)
try:
    code = child.wait(timeout=LIMIT)
except subprocess.TimeoutExpired:
    child.kill()
    child.wait()
    code = 124
with open(LOG, 'a', encoding='utf-8') as log:
    log.write(json.dumps({{'id': ident, 'rc': code}}) + '\n')
sys.exit(code if code >= 0 else 128 - code)
'''


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def limits():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (2000000 * 1024, 2000000 * 1024))


class Record:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open('w', encoding='utf-8')

    def w(self, text=''):
        self.file.write(text + '\n')
        self.file.flush()

    def hdr(self, text):
        self.w()
        self.w('=' * 78)
        self.w(f'{text}   [{now()}]')
        self.w('=' * 78)

    def verdict(self, tag, text):
        self.w(f'VERDICT {tag}: {text}')


class Live:
    """The bucket, the rclone config, the shim, and every external call."""

    def __init__(self, record, work):
        self.rec = record
        self.work = work
        self.bucket = 'erawan-s3live-' + uuid.uuid4().hex[:12]
        self.created = False
        self.cleaned = False
        self.real = shutil.which('rclone')
        if not self.real:
            raise unittest.SkipTest('rclone is not on PATH')
        self.config = work / 'rclone.conf'
        self.config.write_text(
            '[s3live]\ntype = s3\nprovider = AWS\nenv_auth = true\n'
            f'region = {REGION}\n\n'
            '[s3noregion]\ntype = s3\nprovider = AWS\nenv_auth = true\n\n'
            '[s3lc]\ntype = s3\nprovider = AWS\nenv_auth = true\n'
            f'region = {REGION}\nlocation_constraint = {REGION}\n')
        self.shim_dir = work / 'shim'
        self.shim_dir.mkdir()
        self.shim_log = work / 'rclone-argv.jsonl'
        self.shim_log.touch()
        shim = self.shim_dir / 'rclone'
        shim.write_text(SHIM.format(python=sys.executable, real=self.real,
                                    log=str(self.shim_log), limit=CALL_TIMEOUT))
        shim.chmod(0o755)
        base = {key: value for key, value in os.environ.items()
                if key not in ('AWS_REGION', 'AWS_DEFAULT_REGION', 'RCLONE_CONFIG')}
        base.update(AWS_PROFILE=PROFILE, AWS_PAGER='', RCLONE_CONFIG=str(self.config),
                    XDG_STATE_HOME=str(work / 'xdg-state'))
        self.env = base
        self.erawan_env = dict(base, PATH=f'{self.shim_dir}{os.pathsep}{base["PATH"]}')

    # -- calls ---------------------------------------------------------------

    def run(self, command, show=True, env=None, maxlines=12, label=None):
        started = now()
        try:
            result = subprocess.run(command, capture_output=True, text=True,
                                    env=env or self.env, preexec_fn=limits,
                                    timeout=CALL_TIMEOUT, stdin=subprocess.DEVNULL)
            code, out, err = result.returncode, result.stdout, result.stderr
        except subprocess.TimeoutExpired as exc:
            code = 'TIMEOUT'
            out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or '')
            err = f'killed after {CALL_TIMEOUT} s'
        if show:
            shown = label or shlex.join(str(part) for part in command)
            self.rec.w(f'[{started}] $ {shown}')
            self.rec.w(f'  exit={code}')
            lines = (err + out).splitlines()
            key = [line for line in lines
                   if re.search(r'ERROR|NOTICE|CRITICAL|Failed|rror|INFO', line)]
            for line in (key or lines)[:maxlines]:
                self.rec.w('  | ' + line[:220])
        return code, out, err

    def rclone(self, *args, show=True, **kw):
        return self.run([self.real, *args], show=show, **kw)

    def aws(self, *args, show=True):
        if '--bucket' in args:
            assert args[args.index('--bucket') + 1] == self.bucket, 'foreign bucket refused'
        return self.run(['aws', '--profile', PROFILE, '--region', REGION, *args], show=show)

    def p(self, *parts, remote='s3live'):
        return f'{remote}:{self.bucket}/' + '/'.join(parts)

    def cat(self, path):
        result = subprocess.run([self.real, 'cat', path], capture_output=True, env=self.env,
                                preexec_fn=limits, timeout=CALL_TIMEOUT)
        return result.returncode, result.stdout

    def lsf(self, path):
        code, out, err = self.rclone('lsf', '-R', '--files-only', path, show=False)
        if code not in (0, 3):
            raise AssertionError(f'lsf {path} exit {code}: {err[:200]}')
        return sorted(line for line in out.splitlines() if line)

    def shim_calls(self):
        calls = []
        for line in self.shim_log.read_text().splitlines():
            entry = json.loads(line)
            if 'argv' in entry:
                calls.append(entry['argv'])
        return calls

    def shim_codes(self):
        codes = {}
        for line in self.shim_log.read_text().splitlines():
            entry = json.loads(line)
            if 'rc' in entry:
                codes[entry['id']] = entry['rc']
        return codes

    # -- bucket lifecycle ----------------------------------------------------

    def create(self):
        self.rec.w(f'disposable bucket: {self.bucket}  (profile {PROFILE}, region {REGION})')
        code, _, _ = self.aws('s3api', 'create-bucket', '--bucket', self.bucket,
                              '--create-bucket-configuration', f'LocationConstraint={REGION}')
        if code != 0:
            raise AssertionError('CreateBucket failed; nothing else ran')
        self.created = True

    def cleanup(self):
        """Delete every version and delete marker, then the bucket; prove it is gone."""
        if self.cleaned or not self.created:
            return self.cleaned or not self.created
        self.rec.hdr('CLEANUP')
        try:
            removed = 0
            for _ in range(200):
                code, out, err = self.aws('s3api', 'list-object-versions', '--bucket',
                                          self.bucket, '--max-items', '500', '--output',
                                          'json', show=False)
                if code != 0:
                    raise RuntimeError(f'list-object-versions exit {code}: {err[:200]}')
                page = json.loads(out) if out.strip() else {}
                rows = [{'Key': row['Key'], 'VersionId': row['VersionId']}
                        for row in (page.get('Versions') or []) +
                        (page.get('DeleteMarkers') or [])]
                if not rows:
                    break
                body = self.work / 'delete.json'
                body.write_text(json.dumps({'Objects': rows, 'Quiet': True}))
                code, out, err = self.aws('s3api', 'delete-objects', '--bucket', self.bucket,
                                          '--delete', f'file://{body}', show=False)
                errors = (json.loads(out).get('Errors') if code == 0 and out.strip()
                          else [err] if code else None)
                if code != 0 or errors:
                    raise RuntimeError(f'delete-objects errors: {str(errors)[:300]}')
                removed += len(rows)
            else:
                raise RuntimeError('more than 200 pages of versions')
            self.rec.w(f'  deleted {removed} object versions and delete markers by exact VersionId')
            code, out, _ = self.aws('s3api', 'list-object-versions', '--bucket', self.bucket,
                                    '--output', 'json', show=False)
            page = json.loads(out) if code == 0 and out.strip() else {}
            self.rec.w(f'  final list-object-versions: versions={len(page.get("Versions") or [])} '
                       f'delete_markers={len(page.get("DeleteMarkers") or [])}')
            code, _, err = self.aws('s3api', 'delete-bucket', '--bucket', self.bucket)
            if code != 0:
                raise RuntimeError(f'delete-bucket exit {code}: {err[:200]}')
            code, _, err = self.aws('s3api', 'head-bucket', '--bucket', self.bucket)
            gone = code != 0 and ('404' in err or 'Not Found' in err)
            code2, out2, _ = self.run(['aws', '--profile', PROFILE, '--region', REGION, 's3api',
                                       'list-buckets', '--query',
                                       "Buckets[?starts_with(Name,'erawan-s3live-')].Name",
                                       '--output', 'json'])
            listed = json.loads(out2) if code2 == 0 and out2.strip() else None
            self.rec.w(f'  head-bucket 404={gone}; erawan-s3live-* buckets still listed: {listed}')
            if not gone or listed is None or self.bucket in listed:
                raise RuntimeError('bucket still exists or the proof is ambiguous')
            self.cleaned = True
            self.rec.verdict('cleanup', f'OBSERVED: {removed} versions/markers deleted, bucket '
                                        f'{self.bucket} deleted; head-bucket 404; list-buckets '
                                        f"erawan-s3live-* = {listed}")
        except Exception as exc:  # noqa: BLE001 - must report, never hide
            banner = f'!!! CLEANUP FAILED: bucket {self.bucket} LEFT IN PLACE: {exc}'
            self.rec.w(banner)
            self.rec.verdict('cleanup', f'BLOCKED ({banner})')
            print('\n' + '!' * 78 + f'\n{banner}\n' + '!' * 78, file=sys.stderr)
        return self.cleaned


def verb_of(argv):
    return next((part for part in argv if part in RCLONE_VERBS), None)


def quarantine_related(argv):
    verb = verb_of(argv)
    return (verb in ('move', 'backend') or '--backup-dir' in argv or
            any('.erawan-quarantine' in part for part in argv))


def touches(argv, remote='s3live:'):
    return any(part.startswith(remote) for part in argv)


@unittest.skipUnless(ENABLED, 'live AWS S3 test: set ERAWAN_S3_LIVE=1 (and AWS_PROFILE, '
                              'default wf-terraform) to create, use and delete one bucket')
class S3LiveQuarantineTests(unittest.TestCase):
    def test_quarantine_against_a_real_s3_bucket(self):
        results = os.environ.get('ERAWAN_S3_LIVE_RESULTS') or os.path.join(
            tempfile.gettempdir(), 'erawan-s3-live-results.txt')
        rec = Record(results)
        with tempfile.TemporaryDirectory(prefix='erawan-s3live-') as directory:
            work = Path(directory)
            live = Live(rec, work)
            atexit.register(live.cleanup)
            rec.w('Erawan quarantine: live AWS S3 test (tests/test_s3_live.py)')
            rec.w(f'started {now()}  rclone: '
                  f'{subprocess.run([live.real, "version"], capture_output=True, text=True).stdout.splitlines()[0]}')
            rec.w(f'aws cli: {subprocess.run(["aws", "--version"], capture_output=True, text=True).stdout.strip()}')
            rec.w(f'AWS CLI profile {PROFILE} (by name); region {REGION}. Credentials are never '
                  'read, written or printed: rclone remotes use env_auth = true.')
            rec.w('rclone remotes (temporary RCLONE_CONFIG, no secrets): '
                  f's3live (region={REGION}), s3noregion (no region), '
                  f's3lc (region={REGION}, location_constraint={REGION}). AWS_REGION and '
                  'AWS_DEFAULT_REGION are removed from the environment of every call.')
            rec.w('Every rclone/aws process ran with ulimit -c 0 and ulimit -v 2000000 and a '
                  f'{CALL_TIMEOUT} s limit.')
            failure = None
            self.defects = []
            try:
                live.create()
                self.phase_a(live, rec)
                self.phase_b(live, rec, work)
                self.phase_c(live, rec, work)
                self.phase_d(live, rec, work)
            except BaseException as exc:  # noqa: BLE001 - recorded, then re-raised
                failure = exc
                rec.w(f'STOP: {exc!r}')
            finally:
                cleaned = live.cleanup()
                for defect in self.defects:
                    rec.w(f'DEFECT (not patched here; bin/ is out of scope): {defect}')
                rec.w()
                rec.w(f'finished {now()}')
                print(f'\nresults: {results}', file=sys.stderr)
            if failure is not None:
                raise failure
            self.assertTrue(cleaned, f'ESCALATE: bucket {live.bucket} was not removed')
            self.assertEqual(self.defects, [], 'defects observed against the live bucket')

    # -- A ---------------------------------------------------------------------

    def phase_a(self, live, rec):
        rec.hdr('A  direct rclone copy --backup-dir (backup dir outside the live prefix)')
        variants = [
            ('A1', 's3live', 'configured remote, region set', []),
            ('A2', 's3live', 'configured remote, region set, WITH --s3-no-check-bucket',
             ['--s3-no-check-bucket']),
            ('A3', f':s3,provider=AWS,env_auth=true,region={REGION}',
             'connection string, region set (the spike form)', []),
            ('A4', 's3noregion', 'configured remote, NO region', []),
            ('A5', 's3lc', 'configured remote, region and location_constraint set', []),
        ]
        outcome = {}
        for tag, remote, description, extra in variants:
            rec.w()
            rec.w(f'-- {tag}: {description}')
            old = {'d.txt': f'OLD-{tag}-d\n'.encode() * 20,
                   'sub/e.txt': f'OLD-{tag}-e\n'.encode() * 30}
            new = {'d.txt': f'NEW-{tag}-d-longer\n'.encode() * 25,
                   'sub/e.txt': f'NEW-{tag}-e-longer\n'.encode() * 35}
            src_old, src_new = live.work / f'{tag}-old', live.work / f'{tag}-new'
            for root, files in ((src_old, old), (src_new, new)):
                for name, data in files.items():
                    (root / name).parent.mkdir(parents=True, exist_ok=True)
                    (root / name).write_bytes(data)
            # Seed the old bytes through the known-good remote so only the
            # --backup-dir call differs between variants.
            code, _, _ = live.rclone('copy', '--stats', '0', str(src_old),
                                     live.p('phaseA', tag, 'live'))
            self.assertEqual(code, 0, 'seed upload failed')
            target = f'{remote}:{live.bucket}/phaseA/{tag}/live'
            backup_dir = f'{remote}:{live.bucket}/phaseA/{tag}/q/run1/replaced'
            command = ['copy', '-v', '--stats', '0', '--retries', '1', '--backup-dir',
                       backup_dir, *extra, str(src_new), target]
            code, out, err = live.rclone(*command)
            text = out + err
            createbucket = 'CreateBucket' in text
            codes = []
            if code != 0:
                _, o, e = live.rclone(*command, '--dump', 'bodies', show=False)
                codes = sorted(set(re.findall(r'<Code>([^<]*)</Code>\s*<Message>([^<]*)</Message>',
                                              o + e)))
                rec.w(f'  S3 error code/message seen in response bodies (rerun with --dump bodies): '
                      f'{codes}')
            held = live.lsf(live.p('phaseA', tag, 'q', 'run1', 'replaced'))
            good = all(live.cat(live.p('phaseA', tag, 'q', 'run1', 'replaced', name))[1] == data
                       for name, data in old.items()) if held else False
            rec.w(f'  held under q/run1/replaced/: {held}; old bytes intact={good}')
            outcome[tag] = (code, createbucket, codes, good)
        a1, a2, a3, a4, a5 = (outcome[tag] for tag in ('A1', 'A2', 'A3', 'A4', 'A5'))

        def said(result):
            code, createbucket, codes, good = result
            names = ','.join(code_name for code_name, _ in codes) or 'none'
            return (f'exit={code} CreateBucket-in-stderr={createbucket} S3-code={names} '
                    f'old-bytes-held={good}')
        rec.verdict('A-negative-control', f'OBSERVED: without --s3-no-check-bucket, configured '
                                          f'remote with region: {said(a1)}; WITH the flag: {said(a2)}')
        rec.verdict('A-region', f'OBSERVED: without the flag, connection string with region: '
                                f'{said(a3)}; configured remote with NO region: {said(a4)}; '
                                f'configured remote with region AND location_constraint: {said(a5)}')
        self.assertEqual(a2[0], 0, 'copy --backup-dir WITH --s3-no-check-bucket must succeed')
        self.assertTrue(a2[3], 'old bytes must be held under the backup dir')

    # -- B ---------------------------------------------------------------------

    def erawan_run(self, live, rec, state, source, excludes, *extra, label):
        """The real runner (backup.main, as `erawan backup run` invokes it)."""
        argv = ['backup.py', '--source', str(source), '--dest', live.p('live'),
                '--state-dir', str(state), '--exclude-file', str(excludes), *extra]
        actual_sleep = time.sleep

        def fast_sleep(seconds):
            if seconds >= 60:
                raise AssertionError('the runner entered a 60 s retry wait')
            actual_sleep(min(seconds, 0.05))

        before = len(live.shim_calls())
        started = now()
        err, out = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, live.erawan_env, clear=True), \
             patch.object(sys, 'argv', argv), \
             patch.object(backup, 'POLL_SECONDS', 0), patch.object(backup, 'QUIET_POLLS', 0), \
             patch.object(backup.time, 'sleep', side_effect=fast_sleep), \
             redirect_stderr(err), redirect_stdout(out):
            try:
                code = backup.main()
            except SystemExit as exc:
                code = exc.code
        shown = ' '.join(shlex.quote(part) for part in
                         ['erawan', 'backup', 'run', *argv[1:]]).replace(str(live.work), '$WORK')
        rec.w(f'[{started}] $ {shown}   ({label})')
        rec.w(f'  exit={code}; rclone calls through the shim: {len(live.shim_calls()) - before}')
        for line in err.getvalue().splitlines()[:14]:
            rec.w('  | ' + line[:220].replace(str(live.work), '$WORK'))
        report = state / 'fidelity-report.json'
        fidelity = json.loads(report.read_text()) if report.exists() else {}
        return code, fidelity

    def cli(self, live, rec, *argv, label=None):
        """`erawan backup quarantine ...` as a real subprocess."""
        before = len(live.shim_calls())
        command = [str(ERAWAN), 'backup', 'quarantine', *argv]
        code, out, err = live.run(command, env=live.erawan_env, show=False)
        shown = shlex.join(['erawan', 'backup', 'quarantine', *argv]).replace(
            str(live.work), '$WORK')
        rec.w(f'[{now()}] $ {shown}')
        calls = len(live.shim_calls()) - before
        rec.w(f'  exit={code}; rclone calls through the shim: {calls}')
        for line in (out + err).splitlines()[:12]:
            rec.w('  | ' + line[:220].replace(str(live.work), '$WORK'))
        return code, out, err, calls

    def held(self, state):
        connection = sqlite3.connect(state / 'quarantine.sqlite3')
        try:
            return connection.execute(
                'SELECT items.run, items.reason, items.path, items.bytes FROM items JOIN runs '
                'ON runs.name = items.run WHERE runs.purged IS NULL ORDER BY items.run').fetchall()
        finally:
            connection.close()

    def phase_b(self, live, rec, work):
        rec.hdr('B  real Erawan runner and quarantine CLI against s3live:BUCKET/live')
        source, state = work / 'source', work / JOB
        excludes = work / 'exclude.txt'
        excludes.write_text('')
        self.files = {'a.txt': b'alpha-original\n' * 40, 'sub/b.txt': b'bravo\n' * 60,
                      'drop.log': b'drop-me-later\n' * 30, 'gone.txt': b'gone-in-phase-c\n' * 20}
        for name, data in self.files.items():
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_bytes(data)
        qroot = live.p('.erawan-quarantine', JOB)
        rec.w(f'job {JOB}; destination {live.p("live")}; quarantine root {qroot}')

        # B1: first run. Learn whether the S3 fidelity preflight needs the override.
        code, fidelity = self.erawan_run(live, rec, state, source, excludes,
                                           '--quarantine-days', '30', label='B1 first run')
        blockers = fidelity.get('blockers', {})
        quarantine_finding = fidelity.get('restore', {}).get('quarantine', '')
        rec.w(f'  fidelity blockers: {sorted(blockers)}; quarantine finding: {quarantine_finding}')
        rec.w(f'  quarantine_versioning finding: '
              f'{fidelity.get("restore", {}).get("quarantine_versioning")}')
        self.assertNotIn('quarantine', blockers, f'probe failed: {blockers.get("quarantine")}')
        self.assertTrue(quarantine_finding.startswith('ok:'), quarantine_finding)
        self.accept = []
        if code == 3:
            self.accept = ['--accept-fidelity-loss']
            rec.w('  the S3 fidelity preflight paused on non-quarantine findings; every later run '
                  'passes --accept-fidelity-loss')
            code, fidelity = self.erawan_run(live, rec, state, source, excludes,
                                               *self.accept, label='B1 rerun with override')
        self.assertEqual(code, 0)
        probe_ok = fidelity.get('restore', {}).get('quarantine', '').startswith('ok:')
        self.assertEqual(sorted(live.lsf(live.p('live'))), sorted(self.files))

        # B2: change a.txt; the old version is held under Q/RUN/replaced.
        new_a = b'alpha-CHANGED-longer\n' * 45
        (source / 'a.txt').write_bytes(new_a)
        code, _ = self.erawan_run(live, rec, state, source, excludes, *self.accept,
                                    label='B2 a.txt changed')
        self.assertEqual(code, 0)
        replaced = [row for row in self.held(state) if row[1] == 'replaced']
        rec.w(f'  index replaced rows: {replaced}')
        self.assertEqual([row[2] for row in replaced], ['a.txt'])
        replaced_run = replaced[0][0]
        held_code, held_bytes = live.cat(f'{qroot}/{replaced_run}/replaced/a.txt')
        live_code, live_bytes = live.cat(live.p('live', 'a.txt'))
        b2 = held_bytes == self.files['a.txt'] and live_bytes == new_a
        rec.w(f'  rclone cat Q/{replaced_run}/replaced/a.txt == old bytes: '
              f'{held_bytes == self.files["a.txt"]} (exit {held_code}); live a.txt == new bytes: '
              f'{live_bytes == new_a} (exit {live_code})')
        self.assertTrue(b2)

        # B3: exclude drop.log; the prune moves it into Q/RUN/excluded.
        unrelated = b'not in the catalog\n' * 10
        (work / 'unrelated').mkdir()
        (work / 'unrelated' / 'unrelated.bin').write_bytes(unrelated)
        code, _, _ = live.rclone('copy', '--stats', '0', str(work / 'unrelated'), live.p('live'),
                                 label='rclone copy $WORK/unrelated s3live:BUCKET/live  '
                                       '(an object Erawan did not write)')
        self.assertEqual(code, 0)
        excludes.write_text('drop.log\n')
        code, _ = self.erawan_run(live, rec, state, source, excludes, *self.accept,
                                    '--max-prune-files', '10', label='B3 drop.log excluded')
        self.assertEqual(code, 0)
        excluded = [row for row in self.held(state) if row[1] == 'excluded']
        rec.w(f'  index excluded rows: {excluded}')
        self.assertEqual([row[2] for row in excluded], ['drop.log'])
        excluded_run = excluded[0][0]
        listing = live.lsf(live.p('live'))
        _, held_drop = live.cat(f'{qroot}/{excluded_run}/excluded/drop.log')
        _, still = live.cat(live.p('live', 'unrelated.bin'))
        b3 = ('drop.log' not in listing and held_drop == self.files['drop.log'] and
              still == unrelated)
        rec.w(f'  live listing after prune: {listing}')
        rec.w(f'  held drop.log bytes intact={held_drop == self.files["drop.log"]}; '
              f'unrelated.bin untouched={still == unrelated}')
        self.assertTrue(b3)

        # B4: list reads only the local index.
        code, out, _, calls = self.cli(live, rec, 'list', '--state-dir', str(state))
        self.assertEqual(code, 0)
        self.assertEqual(calls, 0, 'quarantine list must make no rclone call')
        self.assertIn(replaced_run, out)
        self.assertIn(excluded_run, out)
        list_calls = calls

        # B5: restore the excluded object (the rule removed first, as the CLI requires).
        code, _, err, _ = self.cli(live, rec, 'restore', 'drop.log', '--state-dir', str(state))
        refused_while_excluded = code == 1 and 'still excluded' in err
        rec.w(f'  restore refused while the rule stands: {refused_while_excluded}')
        excludes.write_text('')
        code, _, _, _ = self.cli(live, rec, 'restore', 'drop.log', '--state-dir', str(state))
        self.assertEqual(code, 0)
        _, back = live.cat(live.p('live', 'drop.log'))
        restored = back == self.files['drop.log']
        rec.w(f'  live drop.log bytes after restore intact={restored}')
        self.assertTrue(restored)
        self.assertTrue(refused_while_excluded)

        # B6: restore --to DIR the replaced version.
        out_dir = work / 'restored'
        code, _, _, _ = self.cli(live, rec, 'restore', 'a.txt', '--run', replaced_run,
                                 '--to', str(out_dir), '--state-dir', str(state))
        self.assertEqual(code, 0)
        copied_out = (out_dir / 'a.txt').read_bytes() == self.files['a.txt']
        rec.w(f'  $WORK/restored/a.txt == the replaced (old) bytes: {copied_out}')
        self.assertTrue(copied_out)

        # B7: purge --all --apply.
        code, _, _, _ = self.cli(live, rec, 'purge', '--all', '--state-dir', str(state))
        self.assertEqual(code, 0)
        code, _, _, _ = self.cli(live, rec, 'purge', '--all', '--apply', '--state-dir', str(state))
        self.assertEqual(code, 0)
        left = live.lsf(qroot)
        rec.w(f'  objects under {JOB} quarantine root after purge: {left}')
        self.assertEqual(left, [])
        listing = live.lsf(live.p('live'))
        rec.w(f'  live listing after purge: {listing}')
        self.assertFalse([name for name in listing if '.erawan' in name])

        self.flag_verdicts(live, rec, 'B')
        rec.verdict('B-end-to-end', f'OBSERVED: probe ok={probe_ok}; replaced a.txt held with old '
                                    f'bytes={b2}; drop.log moved to excluded with unrelated object '
                                    f'untouched={b3}; list rclone calls={list_calls}; restore refused '
                                    f'while excluded={refused_while_excluded}; restore moved back '
                                    f'intact={restored}; restore --to intact={copied_out}; purge '
                                    f'--apply left {len(left)} objects')

    def flag_verdicts(self, live, rec, tag):
        calls = [argv for argv in live.shim_calls() if touches(argv)]
        related = [argv for argv in calls if quarantine_related(argv)]
        missing = [argv for argv in related if '--s3-no-check-bucket' not in argv]
        moves = [argv for argv in calls if verb_of(argv) == 'move']
        capped = [argv for argv in moves if any(part.startswith('--max-delete') for part in argv)]
        failed = sum(1 for code in live.shim_codes().values() if code)
        verbs = {}
        for argv in related:
            verbs[verb_of(argv)] = verbs.get(verb_of(argv), 0) + 1
        other = {}
        for argv in calls:
            if argv not in related:
                key = (verb_of(argv), '--s3-no-check-bucket' in argv)
                other[key] = other.get(key, 0) + 1
        rec.w(f'  shim: {len(calls)} Erawan rclone calls on s3live:; quarantine-related '
              f'{len(related)} by verb {verbs}; other calls (verb, has-flag): '
              f'{ {f"{verb}/{flag}": count for (verb, flag), count in sorted(other.items(), key=str)} }; '
              f'non-zero exits {failed}')
        for argv in missing[:5]:
            rec.w('  MISSING FLAG: ' + shlex.join(argv)[:300])
        examples = {}
        for argv in calls:
            if argv not in related:
                examples.setdefault(verb_of(argv), argv)
        for verb, argv in sorted(examples.items(), key=str):
            rec.w(f'  example non-quarantine {verb}: ' +
                  shlex.join(argv).replace(str(live.work), '$WORK')[:260])
        for argv in capped[:5]:
            rec.w('  CAPPED MOVE: ' + shlex.join(argv)[:300])
        rec.verdict(f'{tag}-flags', f'OBSERVED: {len(related) - len(missing)}/{len(related)} '
                                    'quarantine-related Erawan rclone calls on the S3 remote carry '
                                    '--s3-no-check-bucket (related = move, backend, --backup-dir, '
                                    'or a .erawan-quarantine path)')
        rec.verdict(f'{tag}-max-delete', f'OBSERVED: {len(capped)}/{len(moves)} move calls carry '
                                         '--max-delete or --max-delete-size')
        self.assertTrue(related)
        self.assertEqual(missing, [])
        self.assertTrue(moves)
        self.assertEqual(capped, [])

    # -- C ---------------------------------------------------------------------

    def phase_c(self, live, rec, work):
        rec.hdr('C  versioned bucket: preflight warning, then what a quarantine move leaves')
        source, state, excludes = work / 'source', work / JOB, work / 'exclude.txt'
        code, _, _ = live.aws('s3api', 'put-bucket-versioning', '--bucket', live.bucket,
                              '--versioning-configuration', 'Status=Enabled')
        self.assertEqual(code, 0)
        time.sleep(5)
        excludes.write_text('gone.txt\n')
        code, fidelity = self.erawan_run(live, rec, state, source, excludes,
                                           '--max-prune-files', '10',
                                           label='C1 versioned, no override')
        blockers = fidelity.get('blockers', {})
        warning = blockers.get('quarantine_versioning', '')
        finding = fidelity.get('restore', {}).get('quarantine_versioning')
        soft = not fidelity.get('probe_error')
        rec.w(f'  exit={code}; blockers {sorted(blockers)}; probe_error={fidelity.get("probe_error")}')
        rec.w(f'  fidelity-report restore.quarantine_versioning: {finding}')
        rec.w(f'  fidelity-report blockers.quarantine_versioning: {warning or "(absent)"}')
        # What Quarantine.versioning() parses: the raw stdout of the same command.
        raw_code, raw_out, _ = live.rclone('backend', 'versioning', '--s3-no-check-bucket',
                                           f's3live:{live.bucket}', show=False)
        rec.w(f'  $ rclone backend versioning --s3-no-check-bucket s3live:{live.bucket}   '
              f'exit={raw_code}; stdout={raw_out!r}')
        rec.verdict('C-preflight', f'OBSERVED: versioned bucket, no --accept-fidelity-loss: '
                                   f'exit={code}; quarantine_versioning blocker present='
                                   f'{bool(warning)}; restore finding={finding!r}; raw rclone '
                                   f'backend versioning stdout={raw_out!r}; probe_error (hard '
                                   f'fail)={not soft}')
        self.assertEqual(code, 3)
        if 'versioning enabled' not in warning:
            self.defects.append(
                f'versioned bucket not reported: finding {finding!r}; rclone backend versioning '
                f'prints {raw_out!r}, which Quarantine.versioning() compares to the bare word '
                "'Enabled'")
        self.assertTrue(soft, 'the versioning warning must be a soft blocker')
        self.assertIn('gone.txt', live.lsf(live.p('live')), 'nothing may move while paused')
        code, fidelity = self.erawan_run(live, rec, state, source, excludes,
                                           '--accept-fidelity-loss', '--max-prune-files', '10',
                                           label='C2 versioned, --accept-fidelity-loss')
        self.assertEqual(code, 0)
        self.assertTrue(fidelity.get('accepted'))
        excluded = [row for row in self.held(state) if row[1] == 'excluded' and
                    row[2] == 'gone.txt']
        self.assertEqual(len(excluded), 1)
        run = excluded[0][0]
        code, out, _ = live.aws('s3api', 'list-object-versions', '--bucket', live.bucket,
                                '--output', 'json', show=False)
        self.assertEqual(code, 0)
        page = json.loads(out)
        rows = [('v', row) for row in page.get('Versions') or []] + \
               [('m', row) for row in page.get('DeleteMarkers') or []]
        rec.w(f'$ aws --profile {PROFILE} --region {REGION} s3api list-object-versions '
              f'--bucket {live.bucket}   exit={code}')
        per_key = {}
        for kind, row in rows:
            if row['Key'].startswith('phaseA/'):
                continue
            mark = kind + ('*' if row.get('IsLatest') else '')
            per_key.setdefault(row['Key'], []).append(mark)
        for key in sorted(per_key):
            rec.w(f'    {key}: {" ".join(sorted(per_key[key]))}')
        rec.w('  (v = version, m = delete marker, * = latest; objects written before versioning '
              'carry the null version)')
        live_key, held_key = 'live/gone.txt', f'.erawan-quarantine/{JOB}/{run}/excluded/gone.txt'
        size = len(self.files['gone.txt'])
        noncurrent = [row for kind, row in rows if kind == 'v' and row['Key'] == live_key and
                      not row['IsLatest']]
        markers = [row for kind, row in rows if kind == 'm' and row['Key'] == live_key and
                   row['IsLatest']]
        held = [row for kind, row in rows if kind == 'v' and row['Key'] == held_key]
        probe_left = sorted(key for key in per_key if 'erawan-quarantine-probe' in key or
                            '/probe/' in key)
        rec.verdict('C-versions', f'OBSERVED: with --accept-fidelity-loss the run exited 0; '
                                    f'moving gone.txt ({size} B) left at {live_key}: '
                                    f'{len(noncurrent)} noncurrent version(s) of '
                                    f'{sum(row.get("Size", 0) for row in noncurrent)} B and '
                                    f'{len(markers)} latest delete marker(s); at the quarantine key '
                                    f'{len(held)} version(s) of {sum(row.get("Size", 0) for row in held)} B. '
                                    f'Probe keys still holding versions or markers: {len(probe_left)}')
        self.assertEqual(len(markers), 1)
        self.assertEqual(len(held), 1)
        self.flag_verdicts(live, rec, 'C')

    # -- D ---------------------------------------------------------------------

    def phase_d(self, live, rec, work):
        rec.hdr('D  lifecycle --print')
        state = work / JOB
        code, out, err, calls = self.cli(live, rec, 'lifecycle', '--print',
                                         '--state-dir', str(state))
        self.assertEqual(code, 0, err)
        rule = json.loads(out)
        prefix = rule['Rules'][0]['Filter']['Prefix']
        days = rule['Rules'][0]['Expiration']['Days']
        rec.verdict('D-lifecycle', f'OBSERVED: exit={code}; rclone calls={calls}; Filter.Prefix='
                                   f'{prefix!r}; Expiration.Days={days}')
        self.assertEqual(prefix, f'.erawan-quarantine/{JOB}/')
        self.assertEqual(days, 30)
        self.assertEqual(calls, 0)


if __name__ == '__main__':
    unittest.main()
