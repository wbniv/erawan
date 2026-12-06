"""Opt-in storage-class verification in a newly created, disposable R2 bucket.

Set ERAWAN_TEST_R2_STORAGE_CLASS_REMOTE to an account-scoped Cloudflare rclone
remote that can create/delete buckets. No existing bucket is used. All inputs
are generated locally; cleanup deletes only the bucket this fixture created.
Credentials stay in the configured remote and subprocess environments.

    ERAWAN_TEST_R2_STORAGE_CLASS_REMOTE=r2-admin python3 -m pytest -q -s \
        tests/test_storage_class_live.py
"""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bin'))
from s3_conditional import ConditionalStore  # noqa: E402

REMOTE = os.environ.get('ERAWAN_TEST_R2_STORAGE_CLASS_REMOTE', '').rstrip(':')
pytestmark = pytest.mark.skipif(not REMOTE, reason='R2 storage-class live test requires explicit opt-in')


@pytest.fixture
def bucket(tmp_path):
    assert REMOTE and ':' not in REMOTE and '/' not in REMOTE
    name = 'erawan-classlive-' + uuid.uuid4().hex[:16]
    store = ConditionalStore(f'{REMOTE}:{name}/fixture')
    assert store.provider == 'cloudflare', 'This verification requires Cloudflare R2'
    store.env['AWS_DEFAULT_OUTPUT'] = 'json'
    # Prove the generated name is absent using account-wide bucket metadata.
    # A bucket-scoped token cannot perform this check. Do not rely on HeadBucket:
    # a 403 there cannot distinguish a missing bucket from insufficient access.
    probe = subprocess.run(['rclone', 'lsjson', REMOTE + ':', '--dirs-only',
                            '--contimeout', '10s', '--timeout', '30s'], env=store.env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=40)
    if probe.returncode:
        pytest.fail('Account-wide bucket listing failed; use an R2 Admin Read & Write remote')
    names = {entry['Name'] for entry in json.loads(probe.stdout)}
    assert name not in names, 'Generated name exists; refusing to adopt an existing bucket'
    store.call('create-bucket')
    print('LIVE bucket created:', name, flush=True)
    try:
        yield name, store, tmp_path
    finally:
        listing = store.call('list-objects-v2')
        for item in listing.get('Contents', []):
            store.call('delete-object', '--key', item['Key'])
        assert not store.call('list-objects-v2').get('Contents'), 'Fixture bucket is not empty'
        store.call('delete-bucket')
        print('CLEANUP PASS: generated objects and disposable bucket deleted:', name, flush=True)


def test_real_runner_storage_classes_and_saved_resume(bucket):
    name, store, local = bucket
    source = local / 'source'
    (source / 'nested').mkdir(parents=True)
    payloads = {'alpha.txt': b'Erawan generated storage-class fixture\n',
                'nested/beta.bin': bytes(range(64))}
    for relative, payload in payloads.items():
        (source / relative).write_bytes(payload)
    excludes = local / 'exclude.txt'
    excludes.write_text('')
    env = dict(os.environ, RCLONE_CONTIMEOUT='10s', RCLONE_TIMEOUT='30s',
               RCLONE_RETRIES='1', RCLONE_LOW_LEVEL_RETRIES='1')

    def run(case, *options):
        state = local / ('state-' + case)
        command = [str(ROOT / 'bin/erawan'), 'backup', 'run', str(source),
                   f'{REMOTE}:{name}/fixture/{case}', '--state-dir', str(state),
                   '--exclude-file', str(excludes), '--verify-mode', 'hash',
                   '--accept-fidelity-loss', *options]
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=240)
        assert result.returncode == 0, result.stderr[-8000:]
        status = json.loads((state / 'status.json').read_text())
        assert status['phase'] == 'complete', status
        assert status['verification_mode'] == 'hash', status
        return json.loads((state / 'options.json').read_text()), status

    def inspect(case, expected):
        prefix = 'fixture/' + case + '/'
        rows = store.call('list-objects-v2', '--prefix', prefix).get('Contents', [])
        assert {row['Key'][len(prefix):] for row in rows} == set(payloads)
        observed = []
        for relative, payload in payloads.items():
            head = store.call('head-object', '--key', prefix + relative)
            # S3 omits StorageClass for Standard; an omitted field means STANDARD.
            actual = head.get('StorageClass', 'STANDARD')
            assert actual == expected, (case, relative, actual, expected)
            assert head['ContentLength'] == len(payload)
            assert head['ETag'].strip('"') == hashlib.md5(payload).hexdigest()
            observed.append({'key': prefix + relative, 'storage_class': actual,
                             'bytes': head['ContentLength'], 'etag_matches': True})
        print('HEAD PASS:', json.dumps(observed, sort_keys=True), flush=True)

    options, status = run('ia', '--storage-class', 'STANDARD_IA')
    assert options['storage_class'] == status['storage_class'] == 'STANDARD_IA'
    inspect('ia', 'STANDARD_IA')

    # Force a real replacement on resume. Without the saved IA flag this object
    # would be recreated in the new bucket's default Standard class.
    store.call('delete-object', '--key', 'fixture/ia/nested/beta.bin')
    options, status = run('ia')
    assert options['storage_class'] == status['storage_class'] == 'STANDARD_IA'
    inspect('ia', 'STANDARD_IA')
    print('RESUME PASS: missing object restored in saved STANDARD_IA without repeating the flag',
          flush=True)

    options, status = run('standard', '--storage-class', 'STANDARD')
    assert options['storage_class'] == status['storage_class'] == 'STANDARD'
    inspect('standard', 'STANDARD')

    options, status = run('unset')
    assert 'storage_class' not in options and 'storage_class' not in status
    inspect('unset', 'STANDARD')

    # Removing a saved class also affects actual replacement uploads.
    store.call('delete-object', '--key', 'fixture/ia/nested/beta.bin')
    options, status = run('ia', '--storage-class', 'off')
    assert 'storage_class' not in options and status.get('storage_class') is None
    head = store.call('head-object', '--key', 'fixture/ia/nested/beta.bin')
    assert head.get('StorageClass', 'STANDARD') == 'STANDARD'
    assert head['ETag'].strip('"') == hashlib.md5(payloads['nested/beta.bin']).hexdigest()
    assert store.call('head-object', '--key', 'fixture/ia/alpha.txt').get('StorageClass') == 'STANDARD_IA'
    print('OFF PASS: replacement uses Standard; an existing IA object keeps its class', flush=True)
