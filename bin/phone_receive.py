#!/usr/bin/env python3
"""Receive files from an Android phone with Quick Share: no app, no developer
options, no cable.

While this command runs, the computer appears on the phone as a Quick Share
target ("Erawan on HOST"). On the phone, select files, tap Share → Quick Share
and pick it. Erawan shows the PIN and the files, and accepts only what you
confirm (or, with --yes, what fits the caps). Received files are staged in
DEST/.erawan-partial/JOB/inbox. Each one is filed into DEST only if it is a
regular file with a safe name and exactly the announced size. Its SHA-256 is
taken on receipt, and nothing in DEST is ever overwritten.

The phone can't be asked for a hash, so that SHA-256 proves what arrived, not
what is on the phone. --expect-sha256 FILE (sha256sum format, made some other
way) makes it a full check. The phone is never written to.

Quick Share itself is spoken by a separately installed helper,
quickshare-cli-py (MIT, https://github.com/adityatelange/quickshare-cli-py):
  uv tool install git+https://github.com/adityatelange/quickshare-cli-py
ERAWAN_QUICKSHARE names the helper when it is not on PATH; empty switches
receiving off. The helper advertises over mDNS and listens on a random TCP
port, so the phone must be on the same network and this host's firewall must
let the connection in.

DEST must be on a mounted disk other than the system disk (the root
filesystem), as for every local job, so a missing drive cannot redirect the
files. On a one-partition laptop, --allow-root-dest lets DEST be a folder you
own inside your home folder; the job records it and needs the flag on every
run.

The job lives in ~/.local/state/erawan/JOB like a backup job; `erawan backup
status --job JOB` shows it. Exit status: 0 stopped normally, 1 no offer
before --timeout or a file not filed, 2 usage error or no helper, 4 a
transfer that did not finish (rerun and send again from the phone).
"""

from __future__ import annotations

import argparse
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import sys
import time
import unicodedata

import backup
import quickshare_helper
from quickshare_helper import (Activity, Answered, Connected, EndedEarly, Exited, Finalized,
                               Offer, Outcome, Ready)

SOURCE = 'quickshare://receive'
TRANSPORT = 'quickshare'
STAGING = '.erawan-partial'
OFFERS = 'offers.json'
RECEIVED = 'received.json'
GIB = 1024 ** 3
FREE_FLOOR = GIB
LIVE_FLOOR = 256 * 1024 ** 2
OVERSEND_SLACK = 1024 ** 2
DEFAULT_MAX_FILES = 1000
DEFAULT_MAX_BYTES = 50 * GIB
EXIT_OK, EXIT_PROBLEM, EXIT_USAGE, EXIT_INCOMPLETE = 0, 1, 2, 4


def human(value):
    if value < 1000:
        return f'{value:,} B'
    for unit, scale in (('kB', 1e3), ('MB', 1e6), ('GB', 1e9), ('TB', 1e12)):
        if value < scale * 1000 or unit == 'TB':
            return f'{value / scale:,.1f} {unit}'


def shown(name):
    """A name as it is safe to print: quoted with escapes when it has anything unusual."""
    return name if name.isprintable() and name.strip() == name and name else repr(name)


def name_problem(name):
    """Why a received file name may not be filed, or None. Checked on the inbox."""
    if not name:
        return 'empty name'
    if '\x00' in name:
        return 'NUL in the name'
    if any(unicodedata.category(ch) in ('Cc', 'Cf') for ch in name):
        return 'control character in the name'
    if '/' in name or '\\' in name:
        return 'path separator in the name'
    if name in ('.', '..'):
        return 'not a file name'
    if name.startswith('.'):
        return 'hidden name (starts with a dot)'
    if len(name.encode('utf-8', 'surrogateescape')) > 255:
        return 'name longer than 255 bytes'
    return None


def offer_name_problem(name):
    """Why an offered name declines the whole transfer, or None. Checked on the offer."""
    if not name.strip():
        return 'has no name'
    if name in ('.', '..') or '/' in name or '\\' in name:
        return 'is a path, not a file name'
    return None


def inbox_name(offered):
    """The name quickshare-cli-py gives an offered file in its output directory."""
    return offered.split('\x00', 1)[0].replace('\\', '/').rsplit('/', 1)[-1].lstrip('.') or \
        'unnamed_file'


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def free_bytes(path):
    details = os.statvfs(path)
    return details.f_bavail * details.f_frsize


def read_expected(path):
    """sha256sum format: HASH, two spaces or ' *', NAME. Keyed by the name's last part."""
    expected = {}
    for number, line in enumerate(Path(path).expanduser().read_text().splitlines(), 1):
        if not line.strip() or line.startswith('#'):
            continue
        match = re.fullmatch(r'([0-9a-fA-F]{64}) [ *](.+)', line)
        if not match:
            raise ValueError(f'{path}:{number}: not a sha256sum line')
        expected[match[2].replace('\\', '/').rsplit('/', 1)[-1]] = match[1].lower()
    return expected


def ask(question):
    """Ask at the terminal; None when there is no terminal to ask on."""
    if not sys.stdin.isatty():
        return None
    try:
        return input(question)
    except EOFError:
        return None


def automatic_job(dest):
    matches = backup.matching_job_names(SOURCE, str(dest))
    if len(matches) > 1:
        raise ValueError('Several receive jobs use this destination; pass --job NAME')
    if matches:
        return matches[0]
    label = re.sub(r'[^a-z0-9]+', '-', dest.name.lower()).strip('-')[:20] or 'root'
    return f'receive-to-{label}-' + hashlib.sha256(f'{SOURCE}\0{dest}'.encode()).hexdigest()[:10]


def resolve_job(args):
    """(state, dest) for this run; DEST may come from the saved job."""
    dest = None
    if args.dest is not None:
        if not Path(args.dest).is_absolute():
            raise ValueError('DEST must be an absolute path to a directory on a mounted disk')
        dest = Path(args.dest).resolve()
    if args.state_dir is None and args.job is None:
        if dest is None:
            raise ValueError('Give DEST, or --job NAME of an existing receive job')
        state = backup.named_state_root() / automatic_job(dest)
    else:
        state = backup.resolve_state_dir(args.state_dir, args.job)
    binding = state / 'job.json'
    if binding.exists():
        saved = json.loads(binding.read_text())
        if saved.get('kind') != 'receive':
            raise ValueError(f'{state} belongs to a backup job, not a receive job; '
                             'use another --job')
        if dest is None:
            dest = Path(saved['destination'])
        elif str(dest) != saved['destination']:
            raise ValueError(f'Job {state.name} receives into {saved["destination"]}; '
                             'use another --job for another destination')
    elif dest is None:
        raise ValueError(f'No receive job at {state}; give DEST to start one')
    elif state.exists() and any(state.iterdir()):
        raise ValueError(f'{state} holds other job state; use a new --job or --state-dir')
    return state, dest


class Receiver:
    """One run of a receive job: policy, filing and reconciliation."""

    def __init__(self, args, state, dest, helper, out=None, err=None):
        self.args, self.state, self.dest, self.helper = args, state, dest, helper
        self.out = sys.stdout if out is None else out
        self.err = sys.stderr if err is None else err
        self.staging = dest / STAGING / state.name
        self.inbox = self.staging / 'inbox'
        self.rejected = self.staging / 'rejected'
        self.expected = read_expected(args.expect_sha256) if args.expect_sha256 else {}
        self.offers = self.load(OFFERS)
        self.received = self.load(RECEIVED)
        self.accepted_files = self.accepted_bytes = 0
        self.run_files = self.run_bytes = 0
        self.transfers = self.declined = 0
        self.problems = 0
        self.unmatched = 0
        self.incomplete = 0
        self.current = None
        self.peer = None
        self.stop_reason = None
        self.space_declined = False
        self.recent = []

    def say(self, text=''):
        print(text, file=self.out, flush=True)

    def warn(self, text):
        print(text, file=self.err, flush=True)

    def load(self, name):
        path = self.state / name
        return json.loads(path.read_text()) if path.exists() else {}

    def save(self, name, value):
        backup.atomic_json(self.state / name, value)

    def status(self, **values):
        backup.status(self.state, **values)

    def event(self, action, phase, record, target, size):
        entry = {'time': backup.stamp(), 'action': action, 'phase': phase,
                 'source_path': f"quickshare://{record.get('peer') or 'phone'}/{record['name']}",
                 'destination_path': str(target), 'bytes': size, 'outcome': 'confirmed'}
        with (self.state / 'events.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(entry, ensure_ascii=True) + '\n')

    # ---- offers -----------------------------------------------------------------

    def policy(self, offer):
        """None to accept, or the reason to decline."""
        if offer.texts:
            return 'text and links are not files; Erawan receives files'
        if not offer.files:
            return (f"the helper's offer could not be read (is {self.helper.name} newer than "
                    f'the tested {self.helper.tested_commit}?)')
        for item in offer.files:
            problem = offer_name_problem(item.name)
            if problem:
                return f'"{item.name}" {problem}'
        if self.accepted_files + len(offer.files) > self.args.max_files:
            return (f'{len(offer.files):,} files is over --max-files {self.args.max_files:,} '
                    f'for this run ({self.accepted_files:,} accepted so far)')
        if self.accepted_bytes + offer.total > self.args.max_bytes:
            return (f'{human(offer.total)} is over --max-bytes {self.args.max_bytes_text} for '
                    f'this run ({human(self.accepted_bytes)} accepted so far). Send fewer files '
                    'at a time, or raise --max-bytes')
        free = free_bytes(self.dest)
        if free - offer.total < FREE_FLOOR:
            # Only a disk already below the floor ends --once: then no later offer can pass.
            # A single offer that is merely too big for the space left does not.
            self.space_declined = free < FREE_FLOOR
            return (f'{human(offer.total)} would leave less than 1 GiB free on DEST '
                    f'({human(free)} free)')
        return None

    def show_offer(self, offer):
        self.say(f'📨 Offer from {offer.peer or "an unknown address"} · PIN {offer.pin}')
        if len(offer.files) <= 12:
            width = min(40, max([len(shown(item.name)) for item in offer.files] + [8]))
            for item in offer.files:
                self.say(f'     {shown(item.name):<{width}} {human(item.size):>10}')
        if offer.texts:
            self.say(f'     ({offer.texts} text or link item{"s" if offer.texts > 1 else ""})')
        if offer.files:
            self.say(f'   {len(offer.files):,} file{"s" if len(offer.files) != 1 else ""} · '
                     f'{human(offer.total)} · {human(free_bytes(self.dest))} free on DEST')

    def decide(self, offer):
        self.show_offer(offer)
        reason = self.policy(offer)
        if reason is None and not self.args.yes:
            self.say(f'  Check that the phone shows the same PIN {offer.pin}.')
            answer = ask('  Accept? [y/N] ')
            if answer is None:
                reason = 'no --yes, and no terminal to ask on'
            elif answer.strip().lower() not in ('y', 'yes'):
                reason = 'declined here'
        if reason is not None:
            self.warn(f'✗ Declined: {reason}.')
            self.declined += 1
            return False
        for item in offer.files:
            self.offers[str(item.payload_id)] = {
                'name': item.name, 'size': item.size, 'kind': item.kind, 'pin': offer.pin,
                'peer': offer.peer, 'path': None, 'accepted': backup.stamp()}
        self.save(OFFERS, self.offers)
        self.accepted_files += len(offer.files)
        self.accepted_bytes += offer.total
        self.current = offer
        self.say(f'⬇ Receiving {len(offer.files):,} file{"s" if len(offer.files) != 1 else ""}, '
                 f'{human(offer.total)}, from {offer.peer or "the phone"}…')
        self.status(phase='receiving', offer_files=len(offer.files), offer_bytes=offer.total)
        return True

    def inbox_bytes(self):
        total = 0
        try:
            with os.scandir(self.inbox) as entries:
                for entry in entries:
                    try:
                        total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
        return total

    def watch(self, session, baseline):
        """While receiving: stop a sender that sends more than it announced, or a full disk."""
        if self.current is None or session.stopping:
            return
        arrived = self.inbox_bytes() - baseline
        if arrived > self.current.total + OVERSEND_SLACK:
            self.stop_reason = (f'the phone sent {human(arrived)}, more than the '
                                f'{human(self.current.total)} it announced')
        elif free_bytes(self.dest) < LIVE_FLOOR:
            self.stop_reason = 'DEST is nearly full'
        if self.stop_reason:
            self.warn(f'✗ Stopping: {self.stop_reason}.')
            session.stop()
        elif self.out.isatty():
            total = max(self.current.total, 1)
            print(f'\r  {human(arrived)} of {human(self.current.total)} '
                  f'({min(100, 100 * arrived // total)} %)  ', end='', file=self.out, flush=True)

    # ---- filing -----------------------------------------------------------------

    def target_for(self, name, digest, size):
        """(target, None) for a free name, or (None, existing) for a duplicate: a file
        this job filed before with the same SHA-256, or one with the same name and contents."""
        for filed, record in self.received.items():
            if record.get('sha256') == digest and record.get('size') == size:
                existing = self.dest / filed
                try:
                    if stat.S_ISREG(existing.lstat().st_mode) and \
                            existing.lstat().st_size == size and sha256(existing) == digest:
                        return None, existing
                except FileNotFoundError:
                    pass
        stem, ext = os.path.splitext(name)
        number = 0
        candidate = self.dest / name
        while True:
            try:
                details = candidate.lstat()
            except FileNotFoundError:
                return candidate, None
            if stat.S_ISREG(details.st_mode) and details.st_size == size and \
                    sha256(candidate) == digest:
                return None, candidate
            number += 1
            candidate = self.dest / f'{stem} ({number}){ext}'

    def place(self, staged, name, digest, size):
        """Link into DEST without ever replacing a name; rename where links don't exist."""
        while True:
            target, duplicate = self.target_for(name, digest, size)
            if duplicate is not None:
                staged.unlink()
                return None, duplicate
            try:
                os.link(staged, target)
            except FileExistsError:
                continue
            except OSError as exc:
                if exc.errno not in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EMLINK,
                                     errno.EXDEV):
                    raise
                if target.exists() or target.is_symlink():
                    continue
                os.rename(staged, target)
                return target, None
            staged.unlink()
            return target, None

    def match(self, entries):
        """Pair inbox entries with accepted offers: by the helper's own report, then by name."""
        by_path = {Path(record['path']).name: key for key, record in self.offers.items()
                   if record.get('path') and Path(record['path']).parent == self.inbox}
        pairs, used = {}, set()
        for name in entries:
            key = by_path.get(name)
            if key is not None and key not in used:
                pairs[name] = key
                used.add(key)
        for name in entries:
            if name in pairs:
                continue
            for key, record in self.offers.items():
                if key in used or record.get('path'):
                    continue
                stem, ext = os.path.splitext(inbox_name(record['name']))
                if name == inbox_name(record['name']) or \
                        re.fullmatch(re.escape(stem) + r' \(\d+\)' + re.escape(ext), name):
                    pairs[name] = key
                    used.add(key)
                    break
        return pairs

    def reconcile(self, context):
        """File what the inbox holds; return the offered names that never arrived."""
        self.status(phase='filing')
        try:
            entries = sorted(os.listdir(self.inbox))
        except FileNotFoundError:
            entries = []
        pairs = self.match(entries)
        filed = []
        for name in entries:
            path = self.inbox / name
            details = path.lstat()
            if not stat.S_ISREG(details.st_mode):
                kind = 'a symlink' if stat.S_ISLNK(details.st_mode) else 'not a regular file'
                self.reject(f'{shown(name)}: {kind} (removed, never followed)')
                (shutil.rmtree if stat.S_ISDIR(details.st_mode) else os.unlink)(path)
                self.offers.pop(pairs.get(name), None)
                continue
            problem = name_problem(name)
            if problem:
                self.reject(f'{shown(name)}: {problem} (removed)')
                path.unlink()
                self.offers.pop(pairs.get(name), None)
                continue
            key = pairs.get(name)
            if key is None:
                if name.endswith('.part'):
                    path.unlink()
                    continue
                self.unmatched += 1
                self.problems += 1
                self.warn(f'✗ Not filed: {shown(name)}: no accepted offer matches it (kept in '
                          f'{self.inbox})')
                continue
            record = self.offers.pop(key)
            expected_name = inbox_name(record['name'])
            stem, ext = os.path.splitext(expected_name)
            if name_problem(expected_name) or name != expected_name and not re.fullmatch(
                    re.escape(stem) + r' \(\d+\)' + re.escape(ext), name):
                self.reject(f'{shown(name)}: the name on disk differs from the offered name '
                            f'{shown(record["name"])} (removed)')
                path.unlink()
                continue
            if details.st_size != record['size']:
                self.reject(f'{shown(name)}: {details.st_size:,} bytes received, '
                            f'{record["size"]:,} announced (removed; send it again)')
                path.unlink()
                continue
            if details.st_size > self.args.max_bytes:
                self.reject(f'{shown(name)}: over --max-bytes (removed)')
                path.unlink()
                continue
            digest = sha256(path)
            wanted = self.expected.get(inbox_name(record['name'])) or self.expected.get(name)
            if wanted is not None and wanted != digest:
                self.rejected.mkdir(parents=True, exist_ok=True)
                held = self.rejected / name
                number = 0
                while held.exists():
                    number += 1
                    held = self.rejected / f'{name}.{number}'
                os.rename(path, held)
                self.reject(f'{shown(name)}: SHA-256 {digest[:12]}… differs from --expect-sha256 '
                            f'(kept in {held.parent})')
                continue
            target, duplicate = self.place(path, expected_name, digest, details.st_size)
            if duplicate is not None:
                self.say(f'  = {shown(name)} is already in DEST as {shown(duplicate.name)} '
                         '(same SHA-256); not filed twice')
                continue
            self.received[target.name] = {
                'size': details.st_size, 'sha256': digest, 'received': backup.stamp(),
                'offered_name': record['name'], 'peer': record.get('peer'),
                'pin': record.get('pin'), 'expected_sha256': wanted is not None}
            self.save(RECEIVED, self.received)
            self.event('copy', 'receive', record, target, details.st_size)
            self.event('verify', 'verify_receipt', record, target, details.st_size)
            self.run_files += 1
            self.run_bytes += details.st_size
            filed.append((target.name, details.st_size, digest, wanted is not None,
                          expected_name))
        missing = [record['name'] for record in self.offers.values()]
        self.offers = {}
        self.save(OFFERS, self.offers)
        if filed:
            self.say(f'✓ {context}: {len(filed):,} file{"s" if len(filed) != 1 else ""} filed '
                     f'into {self.dest}')
            width = min(36, max(len(shown(item[0])) for item in filed))
            for target_name, size, digest, confirmed, staged_name in filed:
                proof = ('SHA-256 matches --expect-sha256' if confirmed else
                         f'SHA-256 {digest[:6]}…{digest[-4:]}')
                self.say(f'  {shown(target_name):<{width}} {human(size):>10}  {proof}')
                if target_name != staged_name:
                    self.say(f'    (a different {shown(staged_name)} was already there)')
        if missing:
            self.say('  Not received: ' + ', '.join(shown(name) for name in missing))
        self.status(phase='waiting', received_files=len(self.received),
                    run_received_files=self.run_files, run_received_bytes=self.run_bytes,
                    rejected_files=self.problems, declined_offers=self.declined)
        return missing

    def reject(self, text):
        self.problems += 1
        self.warn(f'✗ Not filed: {text}')


def parse_args(argv):
    parser = argparse.ArgumentParser(prog='erawan phone receive', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('dest', nargs='?', metavar='DEST',
                        help='absolute directory to file received files into, on a mounted '
                             'disk, or with --allow-root-dest inside your home folder (optional '
                             'with --job of an existing receive job)')
    parser.add_argument('--job', help='named job (default: the job for DEST, or a new one)')
    parser.add_argument('--state-dir', type=Path, help='explicit job state directory')
    parser.add_argument('--dest-mount', type=Path,
                        help='the mounted filesystem DEST must stay on (default: inferred)')
    parser.add_argument('--allow-root-dest', action='store_true',
                        help='let DEST be on the system disk (the root filesystem), refused by '
                             'default so a missing drive cannot redirect files there; only a '
                             'folder you own inside your home folder; needed on every run of '
                             'such a job')
    parser.add_argument('--name', help='name shown on the phone (default: "Erawan on HOST")')
    parser.add_argument('--yes', action='store_true',
                        help='accept offers within the caps without asking (for a trusted '
                             'network; pair with --once or --timeout)')
    parser.add_argument('--once', action='store_true',
                        help='stop after the first transfer that is accepted and ends, or, with '
                             'exit 4, when an offer is declined for lack of free space')
    parser.add_argument('--timeout', type=float, metavar='SECONDS',
                        help='give up, with exit 1, if no offer arrives within SECONDS')
    parser.add_argument('--max-files', type=int, default=DEFAULT_MAX_FILES, metavar='N',
                        help=f'files to accept per run (default {DEFAULT_MAX_FILES})')
    parser.add_argument('--max-bytes', default='50GiB', metavar='SIZE',
                        help='bytes to accept per run, e.g. 2GiB (default 50GiB)')
    parser.add_argument('--expect-sha256', type=Path, metavar='FILE',
                        help='sha256sum-format list made elsewhere; a listed file must match '
                             'or it is held in .erawan-partial/JOB/rejected')
    args = parser.parse_args(argv)
    try:
        args.max_bytes_text = args.max_bytes
        args.max_bytes = backup.parse_size(args.max_bytes)
    except (ValueError, argparse.ArgumentTypeError) as exc:
        parser.error(f'--max-bytes: {exc}')
    if args.max_files < 1 or args.max_bytes < 1:
        parser.error('--max-files and --max-bytes must be positive')
    if args.timeout is not None and args.timeout <= 0:
        parser.error('--timeout must be positive')
    if args.name is None:
        args.name = f'Erawan on {socket.gethostname().split(".")[0]}'
    if not args.name.strip() or not args.name.isprintable() or len(args.name) > 64:
        parser.error('--name must be 1 to 64 printable characters')
    return args


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        helper = quickshare_helper.locate()
    except quickshare_helper.HelperMissing as exc:
        print(f'✗ {exc}.', file=sys.stderr)
        for line in exc.hint:
            print(f'  {line}', file=sys.stderr)
        print('  Nothing was changed.', file=sys.stderr)
        return EXIT_USAGE
    try:
        state, dest = resolve_job(args)
        if args.expect_sha256:
            read_expected(args.expect_sha256)
        # A receive job never deletes, so DEST may already hold files.
        mount, _ = backup.local_destination(dest, args.dest_mount, args.allow_root_dest, state,
                                            require_empty=False)
        args.root_dest = mount == backup.ROOT
        if state.is_relative_to(dest):
            raise ValueError('The job state must be outside DEST')
        if not dest.parent.is_dir():
            raise ValueError(f'The folder that would hold DEST does not exist: {dest.parent}')
        dest.mkdir(exist_ok=True)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f'erawan phone receive: error: {exc}', file=sys.stderr)
        return EXIT_USAGE
    state.mkdir(parents=True, exist_ok=True)
    with (state / 'runner.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f'erawan phone receive: error: job {state.name} is already receiving',
                  file=sys.stderr)
            return EXIT_USAGE
        return run(args, state, dest, helper)


def run(args, state, dest, helper):
    binding = {'source': SOURCE, 'destination': str(dest), 'transport': TRANSPORT,
               'kind': 'receive'}
    root_dest = getattr(args, 'root_dest', False)
    if root_dest:
        binding['allow_root_dest'] = True
    if not (state / 'job.json').exists():
        backup.atomic_json(state / 'job.json', binding)
    receiver = Receiver(args, state, dest, helper)
    staging_root = dest / STAGING
    for directory in (staging_root, receiver.staging, receiver.inbox):
        if directory.is_symlink():
            print(f'erawan phone receive: error: {directory} is a symlink; refusing to use it',
                  file=sys.stderr)
            return EXIT_USAGE
        directory.mkdir(mode=0o700, exist_ok=True)
    backup.status(state, source=SOURCE, destination=str(dest), transport=TRANSPORT,
                  phase='starting', pid=os.getpid(), device_name=args.name,
                  helper=helper.name, helper_path=helper.executable,
                  verification_mode='receipt+expected' if receiver.expected else 'receipt',
                  verification_required=False, completed=None, allow_root_dest=root_dest)
    if os.listdir(receiver.inbox) or receiver.offers:
        receiver.say('Filing what an earlier run received…')
        missing = receiver.reconcile('Earlier run')
        if missing:
            receiver.say('  Send those again from the phone.')
    session = helper.start(receiver.inbox, args.name)
    session.deadline = time.monotonic() + args.timeout if args.timeout else None
    timed_out = False
    exit_code = None
    baseline = 0
    events = session.events()
    while True:
        try:
            for event in events:
                if event is None:
                    if not session.stopping:
                        timed_out = True
                        receiver.warn(f'✗ No offer arrived within {args.timeout:g} seconds.')
                        session.deadline = None
                        session.stop()
                    continue
                if not isinstance(event, (Activity, Exited)):
                    receiver.recent.clear()
                if isinstance(event, Ready):
                    if Path(event.inbox) != receiver.inbox.resolve():
                        receiver.warn(f'✗ The helper saves to {event.inbox}, not {receiver.inbox}; '
                                      'stopping.')
                        receiver.stop_reason = 'the helper ignored its output directory'
                        session.stop()
                        continue
                    receiver.say(f'📲 Receiving with Quick Share as "{args.name}"')
                    receiver.say(f'   job {state.name} · into {dest}')
                    if root_dest:
                        receiver.say('   on the system disk (--allow-root-dest)')
                    receiver.say(f'   helper {helper.name} · listening on '
                                 f'{event.address}:{event.port}')
                    receiver.say()
                    receiver.say('  On the phone: select the files, tap Share → Quick Share, '
                                 f'and pick {args.name}.')
                    receiver.say('  Quick Share visibility on the phone must include this '
                                 'computer (Everyone for 10 minutes is the simplest).')
                    receiver.say('  Waiting… Ctrl-C stops.')
                    backup.status(state, phase='waiting', listening=f'{event.address}:{event.port}')
                elif isinstance(event, Connected):
                    receiver.peer = event.peer
                elif isinstance(event, Offer):
                    session.deadline = None
                    backup.status(state, phase='offer')
                    baseline = receiver.inbox_bytes()
                    session.answer(receiver.decide(event))
                elif isinstance(event, Finalized):
                    record = receiver.offers.get(str(event.payload_id))
                    if record is not None:
                        record['path'] = event.path
                        receiver.save(OFFERS, receiver.offers)
                elif isinstance(event, EndedEarly):
                    receiver.warn(f'✗ A file ended early: {event.written:,} of {event.size:,} '
                                  'bytes arrived.')
                elif isinstance(event, Outcome):
                    if receiver.current is None:
                        continue
                    if receiver.out.isatty():
                        receiver.say()
                    labels = {'finished': 'Transfer finished', 'dropped': 'Transfer ended',
                              'canceled': 'Transfer canceled', 'failed': 'Transfer failed',
                              'sender-canceled': 'Transfer ended'}
                    if event.kind == 'dropped':
                        receiver.warn('✗ The phone stopped sending before the transfer finished.')
                    elif event.kind == 'sender-canceled':
                        receiver.warn('✗ The phone canceled the transfer.')
                    elif event.kind == 'failed':
                        receiver.warn(f'✗ The transfer failed: {event.detail}')
                    missing = receiver.reconcile(labels.get(event.kind, 'Transfer ended'))
                    receiver.incomplete += len(missing)
                    receiver.transfers += 1
                    receiver.current = None
                    if args.once and not session.stopping:
                        session.stop()
                    elif not session.stopping:
                        receiver.say('  Waiting for the next transfer… Ctrl-C stops.')
                elif isinstance(event, Answered):
                    # The helper has read the decline. With DEST already below the floor every
                    # later offer is declined too, so --once ends here instead of waiting.
                    if args.once and receiver.space_declined and not session.stopping:
                        receiver.stop_reason = 'DEST has less than 1 GiB free'
                        receiver.warn('✗ DEST has less than 1 GiB free: free some space, then '
                                      'run this again.')
                        session.stop()
                elif isinstance(event, Activity):
                    receiver.recent = (receiver.recent + [event.line])[-12:]
                    receiver.watch(session, baseline)
                elif isinstance(event, Exited):
                    exit_code = event.code
            break
        except KeyboardInterrupt:
            receiver.say('\nStopping…')
            session.stop()
            events = session.events()
    crashed = not session.stopping
    if crashed:
        receiver.warn(f'✗ The helper stopped unexpectedly (exit {exit_code}).')
        for line in receiver.recent[-6:]:
            receiver.warn(f'  helper: {line}')
    if receiver.current is not None or os.listdir(receiver.inbox) or receiver.offers:
        missing = receiver.reconcile('Transfer ended')
        if receiver.current is not None:
            receiver.incomplete += len(missing)
        receiver.current = None
    for leftover in (receiver.inbox, receiver.staging, staging_root):
        try:
            leftover.rmdir()
        except OSError:
            pass
    incomplete = crashed or receiver.incomplete or receiver.stop_reason
    code = (EXIT_INCOMPLETE if incomplete else
            EXIT_PROBLEM if receiver.problems or (timed_out and receiver.transfers == 0 and
                                                  receiver.declined == 0) else EXIT_OK)
    backup.status(state, phase='complete' if code == EXIT_OK else 'stopped',
                  completed=backup.stamp() if code == EXIT_OK else None,
                  received_files=len(receiver.received), run_received_files=receiver.run_files,
                  run_received_bytes=receiver.run_bytes, rejected_files=receiver.problems,
                  declined_offers=receiver.declined, transfers=receiver.transfers,
                  helper_exit=exit_code, pid=None)
    summary = (f'{receiver.run_files:,} file{"s" if receiver.run_files != 1 else ""} '
               f'({human(receiver.run_bytes)}) in {receiver.transfers:,} '
               f'transfer{"s" if receiver.transfers != 1 else ""}')
    if code == EXIT_OK:
        receiver.say(f'✓ Received {summary}.')
        if receiver.run_files:
            receiver.say('  Each SHA-256 was taken on receipt: it proves what arrived, not what is '
                         'on the phone. The phone was not modified.')
    elif code == EXIT_INCOMPLETE:
        receiver.warn(f'✗ Received {summary}; '
                      + (f'{receiver.incomplete:,} accepted file'
                         f'{"s" if receiver.incomplete != 1 else ""} did not arrive.'
                         if receiver.incomplete else f'stopped: {receiver.stop_reason}.'
                         if receiver.stop_reason else 'the session did not end cleanly.'))
        receiver.warn('  Quick Share can\'t resume: run the same command again, then send the '
                      'missing files from the phone:')
        receiver.warn((f'    erawan phone receive --job {state.name}'
                       if state.parent == backup.named_state_root() else
                       f'    erawan phone receive --state-dir {state}') +
                      (' --allow-root-dest' if root_dest else ''))
    else:
        receiver.warn(f'✗ Received {summary}; {receiver.problems:,} not filed.'
                      if receiver.problems else f'✗ Received {summary}.')
    if receiver.run_files or code != EXIT_OK:
        status_flag = (f'--job {state.name}' if state.parent == backup.named_state_root()
                       else f'--state-dir {state}')
        receiver.say(f'  Status: erawan backup status {status_flag}')
    return code


if __name__ == '__main__':
    sys.exit(main())
