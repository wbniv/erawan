"""Conditional object-store operations for folder consolidation.

Only AWS S3 and Cloudflare R2 contracts are accepted. Credentials are passed
through the child environment, never through command arguments or diagnostics.
"""

from __future__ import annotations

import configparser
import json
import os
from pathlib import Path
import re
import subprocess

from folder_overlap import FolderError
from locations import split_remote


MAX_SINGLE_PUT = 5_000_000_000


class ConditionalStore:
    def __init__(self, root: str):
        name, tail = split_remote(root)
        bucket, separator, prefix = tail.partition('/')
        if not bucket or not separator or not prefix:
            raise FolderError('Object-store KEEP needs a bucket and dedicated prefix')
        result = subprocess.run(['rclone', 'config', 'show', name],
                                stdin=subprocess.DEVNULL, capture_output=True,
                                check=False)
        if result.returncode:
            raise FolderError('Cannot read configured object-store identity')
        config = configparser.ConfigParser(interpolation=None)
        try:
            config.read_string(result.stdout.decode('utf-8'))
            settings = config[name]
        except (UnicodeError, configparser.Error, KeyError) as exc:
            raise FolderError('Invalid object-store configuration') from exc
        provider = settings.get('provider', '').lower()
        if settings.get('type', '').lower() != 's3' or provider not in ('aws', 'cloudflare'):
            raise FolderError('Conditional publication supports configured AWS S3 or Cloudflare R2 only')
        endpoint = settings.get('endpoint', '')
        if provider == 'cloudflare' and not re.fullmatch(
                r'https://[0-9a-fA-F]{32}(?:\.(?:eu|us|fedramp))?\.r2\.cloudflarestorage\.com',
                endpoint):
            raise FolderError('R2 endpoint is not a recognized Cloudflare endpoint')
        if provider == 'aws' and endpoint:
            raise FolderError('Custom AWS S3 endpoints need a separate conditional-operation audit')
        self.provider = provider
        self.bucket = bucket
        self.prefix = prefix.rstrip('/') + '/'
        self.endpoint = endpoint
        self.env = dict(os.environ)
        self.env['AWS_PAGER'] = ''
        self.env['AWS_IGNORE_CONFIGURED_ENDPOINT_URLS'] = 'true'
        self.env.pop('AWS_ENDPOINT_URL', None)
        self.env.pop('AWS_ENDPOINT_URL_S3', None)
        self.env['AWS_REGION'] = settings.get('region', '') or 'us-east-1'
        access = settings.get('access_key_id', '')
        secret = settings.get('secret_access_key', '')
        if bool(access) != bool(secret):
            raise FolderError('Object-store access key configuration is incomplete')
        if provider == 'cloudflare' and not access:
            raise FolderError('R2 conditional publication requires this remote’s access keys')
        if access:
            self.env.pop('AWS_PROFILE', None)
            self.env['AWS_ACCESS_KEY_ID'] = access
            self.env['AWS_SECRET_ACCESS_KEY'] = secret
            if settings.get('session_token', ''):
                self.env['AWS_SESSION_TOKEN'] = settings['session_token']
        elif settings.get('profile', ''):
            for key in ('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN'):
                self.env.pop(key, None)
            self.env['AWS_PROFILE'] = settings['profile']
        elif not settings.get('profile', '') and settings.get('env_auth', '').lower() != 'true':
            raise FolderError('Object-store credential source is not bound to this rclone remote')

    def key(self, relative: str) -> str:
        from folder_overlap import safe_relative
        return self.prefix + safe_relative(relative)

    def call(self, operation: str, *options: str, output: Path | None = None) -> dict:
        command = ['aws']
        if self.endpoint:
            command += ['--endpoint-url', self.endpoint]
        command += ['s3api', operation, '--bucket', self.bucket, *options]
        if output is not None:
            command.append(str(output))
        try:
            result = subprocess.run(command, env=self.env, stdin=subprocess.DEVNULL,
                                    capture_output=True, check=False)
        except OSError as exc:
            raise FolderError(f'Could not run AWS CLI for {operation}: {exc}') from exc
        if result.returncode:
            # AWS CLI diagnostics can include endpoint information or request
            # headers. Give the caller only a structured error class.
            error = result.stderr.decode('utf-8', 'replace')
            if 'PreconditionFailed' in error or '412' in error:
                raise FolderError(f'{operation}: precondition failed')
            if 'NoSuchKey' in error or '404' in error:
                raise FolderError(f'{operation}: object missing')
            raise FolderError(f'{operation} failed (exit {result.returncode})')
        if not result.stdout.strip():
            return {}
        try:
            return json.loads(result.stdout)
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise FolderError(f'{operation} returned invalid JSON') from exc

    def put_new(self, relative: str, staged: Path) -> bool:
        if staged.stat().st_size > MAX_SINGLE_PUT:
            raise FolderError('Single-request conditional PUT limit is 5 GB')
        try:
            self.call('put-object', '--key', self.key(relative), '--body', str(staged),
                      '--if-none-match', '*')
            return True
        except FolderError as exc:
            if str(exc) == 'put-object: precondition failed':
                return False
            raise

    def versioning_enabled(self) -> bool:
        if self.provider != 'aws':
            return False
        return self.call('get-bucket-versioning').get('Status') == 'Enabled'

    def head(self, relative: str, version: str | None = None) -> dict:
        args = ['--key', self.key(relative)]
        if version:
            args += ['--version-id', version]
        return self.call('head-object', *args)

    def get_version(self, relative: str, version: str, path: Path) -> None:
        self.call('get-object', '--key', self.key(relative), '--version-id', version,
                  output=path)

    def delete_version(self, relative: str, version: str) -> None:
        if self.provider != 'aws':
            raise FolderError('Version-bound deletion is available only on AWS S3')
        # S3 rejects If-Match together with versionId (NotImplemented). The
        # caller has already read and hashed this exact immutable version and
        # checked it is current. versionId limits deletion to that version.
        self.call('delete-object', '--key', self.key(relative), '--version-id', version)
