"""Offline ownership checks for the disposable R2 storage-class fixture."""
import json
import subprocess

import pytest

import test_storage_class_live as live


@pytest.fixture
def fake_store(monkeypatch):
    class Store:
        provider = 'cloudflare'
        endpoint = 'https://offline.invalid'
        env = {}

        def __init__(self, root):
            self.root = root
            self.calls = []
            self.created = False

        def call(self, operation, *args):
            self.calls.append((operation, *args))
            if operation == 'create-bucket':
                self.created = True
            if operation == 'list-objects-v2':
                return {'Contents': [{'Key': 'fixture/generated.txt'}]} if len(
                    [c for c in self.calls if c[0] == operation]) == 1 else {}
            return {}

    stores = []
    def make(root):
        stores.append(Store(root))
        return stores[-1]
    monkeypatch.setattr(live, 'REMOTE', 'offline-fixture')
    monkeypatch.setattr(live, 'ConditionalStore', make)
    return stores


def test_inaccessible_account_does_not_create_or_clean_any_bucket(monkeypatch, tmp_path, fake_store):
    monkeypatch.setattr(live.subprocess, 'run', lambda *a, **kw:
                        subprocess.CompletedProcess([], 254, '', '403 Forbidden'))
    fixture = live.bucket.__wrapped__(tmp_path)
    with pytest.raises(pytest.fail.Exception, match='Account-wide bucket listing failed'):
        next(fixture)
    assert fake_store[0].calls == []


def test_existing_bucket_is_never_adopted_or_cleaned(monkeypatch, tmp_path, fake_store):
    class ID:
        hex = '0' * 32
    monkeypatch.setattr(live.uuid, 'uuid4', ID)
    name = 'erawan-classlive-' + '0' * 16
    monkeypatch.setattr(live.subprocess, 'run', lambda *a, **kw:
                        subprocess.CompletedProcess([], 0, json.dumps(
                            [{'Name': name}]), ''))
    fixture = live.bucket.__wrapped__(tmp_path)
    with pytest.raises(AssertionError, match='refusing to adopt'):
        next(fixture)
    assert fake_store[0].calls == []


def test_failed_create_never_enters_cleanup(monkeypatch, tmp_path, fake_store):
    monkeypatch.setattr(live.subprocess, 'run', lambda *a, **kw:
                        subprocess.CompletedProcess([], 0, '[]', ''))
    original = live.ConditionalStore
    def make(root):
        store = original(root)
        def fail(operation, *args):
            store.calls.append((operation, *args))
            raise RuntimeError('CreateBucket denied')
        store.call = fail
        return store
    monkeypatch.setattr(live, 'ConditionalStore', make)
    fixture = live.bucket.__wrapped__(tmp_path)
    with pytest.raises(RuntimeError, match='CreateBucket denied'):
        next(fixture)
    assert fake_store[0].calls == [('create-bucket',)]


def test_owned_bucket_is_cleaned_even_when_verification_fails(monkeypatch, tmp_path, fake_store):
    monkeypatch.setattr(live.subprocess, 'run', lambda *a, **kw:
                        subprocess.CompletedProcess([], 0, '[]', ''))
    fixture = live.bucket.__wrapped__(tmp_path)
    name, store, _ = next(fixture)
    assert store.created and store.root == f'offline-fixture:{name}/fixture'
    with pytest.raises(RuntimeError, match='verification failed'):
        fixture.throw(RuntimeError('verification failed'))
    assert store.calls == [('create-bucket',), ('list-objects-v2',),
                           ('delete-object', '--key', 'fixture/generated.txt'),
                           ('list-objects-v2',), ('delete-bucket',)]
