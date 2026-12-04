"""erawan phone receive: the Quick Share receive job, end to end, with a fake helper.

No phone, no network and no real helper: tests/fixtures/fake_quickshare.py plays
quickshare-cli-py from a JSON scenario (see its docstring) and writes into the
job's inbox the way the real helper does. The "card" is a temporary directory
the tests present as a mount point.
"""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

BIN = Path(__file__).resolve().parents[1] / 'bin'
FAKE = Path(__file__).resolve().parent / 'fixtures' / 'fake_quickshare.py'
sys.path.insert(0, str(BIN))
import backup  # noqa: E402
import phone_receive  # noqa: E402
import progress  # noqa: E402
import quickshare_helper  # noqa: E402


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pattern(name, size):
    """The bytes fake_quickshare writes for a file without "content"."""
    block = (name.encode('utf-8', 'replace') + b'|') * 8
    return (block * (size // len(block) + 1))[:size]


class ReceiveCase(unittest.TestCase):
    # The "card" is a temporary directory, so its real free space is the host disk's.
    # When that fell below 1 GiB during a full run (2026-12-04), the policy declined
    # every offer, and under --once a declined offer keeps the session waiting for
    # the next one (by design), so a test hung for hours. The card's free space is
    # part of the fixture instead; a test that needs it low patches free_bytes itself.
    CARD_FREE = 64 * 1024 ** 3
    # A failure guard only: a run that hasn't ended by then has its helper killed and
    # the test fails, naming the hang, instead of stalling the suite.
    RUN_GUARD = 60.0

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.card = self.root / 'card'
        self.card.mkdir()
        self.dest = self.card / 'phone'
        self.state = self.root / 'state'
        self.scenario = self.root / 'scenario.json'
        self.log = self.root / 'helper.log'
        self.environment = patch.dict(os.environ, {
            'ERAWAN_QUICKSHARE': str(FAKE), 'FAKE_QUICKSHARE_SCENARIO': str(self.scenario),
            'FAKE_QUICKSHARE_LOG': str(self.log),
            'XDG_STATE_HOME': str(self.root / 'xdg')})
        self.environment.start()
        self.card_free = patch.object(phone_receive, 'free_bytes',
                                      lambda path: self.CARD_FREE)
        self.card_free.start()

    def tearDown(self):
        self.card_free.stop()
        self.environment.stop()
        self.directory.cleanup()

    def receive(self, scenario, *extra, state=True, dest=True):
        self.scenario.write_text(json.dumps(scenario))
        arguments = ([str(self.dest)] if dest else []) + \
            (['--state-dir', str(self.state)] if state else []) + \
            ['--dest-mount', str(self.card), '--name', 'Erawan on test', *extra]
        output, errors = io.StringIO(), io.StringIO()
        sessions, hung = [], threading.Event()
        real_start = quickshare_helper.QuickshareCli.start

        def start(helper, *args, **kwargs):
            session = real_start(helper, *args, **kwargs)
            sessions.append(session)
            return session

        def end_the_hang():
            hung.set()
            for session in sessions:
                try:
                    os.killpg(session.pid, signal.SIGKILL)  # the helper leads its own group
                except ProcessLookupError:
                    pass
        guard = threading.Timer(self.RUN_GUARD, end_the_hang)
        guard.daemon = True
        with patch.object(Path, 'is_mount', lambda path: path in (self.card, Path('/'))), \
             patch.object(quickshare_helper.QuickshareCli, 'start', start), \
             redirect_stdout(output), redirect_stderr(errors):
            guard.start()
            try:
                code = phone_receive.main(arguments)
            finally:
                guard.cancel()
        self.output, self.errors = output.getvalue(), errors.getvalue()
        self.assertFalse(hung.is_set(),
                         f'erawan phone receive did not end within {self.RUN_GUARD:g} s, so its '
                         'helper was killed. Output:\n' + self.output + self.errors)
        return code

    def answers(self):
        if not self.log.exists():
            return []
        return [record['answer'] for record in map(json.loads, self.log.read_text().splitlines())
                if 'answer' in record]

    def received(self):
        path = self.state / 'received.json'
        return json.loads(path.read_text()) if path.exists() else {}

    def events(self):
        path = self.state / 'events.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def dest_names(self):
        return sorted(path.name for path in self.dest.iterdir()) if self.dest.exists() else []

    def assert_clean_staging(self):
        self.assertFalse((self.dest / '.erawan-partial').exists(),
                         list((self.dest / '.erawan-partial').rglob('*'))
                         if (self.dest / '.erawan-partial').exists() else None)


class ReceiveTests(ReceiveCase):

    def test_accepts_stages_hashes_and_files(self):
        code = self.receive({'transfers': [{'pin': '4821', 'files': [
            {'name': 'IMG_1.jpg', 'size': 70000, 'type': 'IMAGE'},
            {'name': 'notes (draft).txt', 'content': 'hello phone\n'}]}]}, '--yes', '--once')
        self.assertEqual(code, 0, self.output + self.errors)
        self.assertEqual(self.dest_names(), ['IMG_1.jpg', 'notes (draft).txt'])
        self.assertEqual((self.dest / 'IMG_1.jpg').read_bytes(), pattern('IMG_1.jpg', 70000))
        received = self.received()
        self.assertEqual(received['notes (draft).txt']['sha256'], sha(b'hello phone\n'))
        self.assertEqual(received['IMG_1.jpg']['size'], 70000)
        self.assertEqual(received['IMG_1.jpg']['pin'], '4821')
        events = self.events()
        self.assertEqual(sorted((event['action'], event['phase']) for event in events),
                         [('copy', 'receive')] * 2 + [('verify', 'verify_receipt')] * 2)
        self.assertTrue(all(event['source_path'].startswith('quickshare://192.168.4.35/')
                            for event in events))
        self.assert_clean_staging()
        self.assertEqual(self.answers(), ['y'])
        status = json.loads((self.state / 'status.json').read_text())
        self.assertEqual((status['phase'], status['transport'], status['run_received_files'],
                          status['verification_mode']), ('complete', 'quickshare', 2, 'receipt'))
        binding = json.loads((self.state / 'job.json').read_text())
        self.assertEqual(binding, {'source': 'quickshare://receive', 'destination': str(self.dest),
                                   'transport': 'quickshare', 'kind': 'receive'})
        self.assertIn('PIN 4821', self.output)
        self.assertIn('proves what arrived, not what is on the phone', self.output)
        self.assertEqual(json.loads((self.state / 'offers.json').read_text()), {})

    def test_paths_in_offered_names_decline_before_any_byte(self):
        code = self.receive({'transfers': [
            {'files': [{'name': '../../escape.txt', 'content': 'x'}]},
            {'files': [{'name': '/etc/cron.d/evil', 'content': 'x'}]},
            {'files': [{'name': '..\\..\\evil.txt', 'content': 'x'}]},
            {'files': [{'name': 'ok.jpg', 'content': 'good'}, {'name': '..', 'content': 'x'}]},
            {'files': [{'name': 'ok.jpg', 'content': 'good'}]}]}, '--yes', '--once')
        self.assertEqual(code, 0, self.output + self.errors)
        self.assertEqual(self.answers(), ['n', 'n', 'n', 'n', 'y'])
        self.assertIn('"../../escape.txt" is a path, not a file name', self.errors)
        self.assertEqual(self.errors.count('✗ Declined'), 4)
        written = sorted(str(path.relative_to(self.root)) for path in self.root.rglob('*')
                         if path.is_file() and path.parent != self.state)
        self.assertEqual([name for name in written if 'escape' in name or 'evil' in name], [])
        self.assertEqual(self.dest_names(), ['ok.jpg'])

    def test_control_characters_and_nul_never_reach_dest(self):
        code = self.receive({'transfers': [{'files': [
            {'name': 'clip\x1b[2J.mp4', 'content': 'a'},
            {'name': 'tab\there.txt', 'content': 'b'},
            {'name': 'a\x00b.txt', 'content': 'c'},
            {'name': 'bidi‮gpj.exe', 'content': 'd'},
            {'name': 'fine.txt', 'content': 'e'}]}]}, '--yes', '--once')
        self.assertEqual(code, 1, self.output + self.errors)
        self.assertEqual(self.dest_names(), ['fine.txt'])
        self.assertIn("'clip\\x1b[2J.mp4': control character in the name (removed)", self.errors)
        self.assertIn("'tab\\there.txt': control character in the name", self.errors)
        self.assertIn("'bidi\\u202egpj.exe': control character in the name", self.errors)
        self.assertIn('a: the name on disk differs from the offered name ab.txt', self.errors)
        self.assert_clean_staging()

    def test_a_symlink_in_the_inbox_is_removed_and_never_followed(self):
        outside = self.root / 'outside.txt'
        outside.write_text('keep me')
        code = self.receive({'transfers': [{'files': [
            {'name': 'link.txt', 'size': 7, 'symlink': str(outside)}]}]}, '--yes', '--once')
        self.assertEqual(code, 1)
        self.assertIn('link.txt: a symlink (removed, never followed)', self.errors)
        self.assertEqual(outside.read_text(), 'keep me')
        self.assertEqual(self.dest_names(), [])
        self.assert_clean_staging()

    def test_collisions_never_overwrite_and_duplicates_are_filed_once(self):
        self.dest.mkdir()
        (self.dest / 'photo.jpg').write_bytes(b'mine, not from the phone')
        (self.dest / 'same.jpg').write_bytes(b'identical')
        # No --once: two transfers in one run, then Ctrl-C while waiting ends it.
        code = self.receive_until_ctrl_c({'transfers': [
            {'files': [{'name': 'photo.jpg', 'content': 'phone photo 1'},
                       {'name': 'same.jpg', 'content': 'identical'}]},
            {'files': [{'name': 'photo.jpg', 'content': 'phone photo 2'},
                       {'name': 'photo.jpg', 'content': 'phone photo 2'}]}]}, '--yes')
        self.assertEqual(code, 0, self.output + self.errors)
        self.assertEqual((self.dest / 'photo.jpg').read_bytes(), b'mine, not from the phone')
        self.assertEqual((self.dest / 'photo (1).jpg').read_text(), 'phone photo 1')
        self.assertEqual((self.dest / 'photo (2).jpg').read_text(), 'phone photo 2')
        self.assertEqual(self.dest_names(), ['photo (1).jpg', 'photo (2).jpg', 'photo.jpg',
                                             'same.jpg'])
        self.assertIn('same.jpg is already in DEST as same.jpg (same SHA-256)', self.output)
        self.assertIn('(a different photo.jpg was already there)', self.output)

    def receive_until_ctrl_c(self, scenario, *extra):
        """Run with a fake Ctrl-C once Erawan says it waits for the next transfer
        after the last scenario transfer, or for the first one if there are none."""
        transfers = len(scenario.get('transfers', []))
        real = phone_receive.Receiver.say
        seen = {'waiting': 0}

        def say(receiver, text=''):
            real(receiver, text)
            if 'Ctrl-C stops' in text:
                seen['waiting'] += 1
                if seen['waiting'] == transfers + 1:
                    raise KeyboardInterrupt
        with patch.object(phone_receive.Receiver, 'say', say):
            return self.receive(scenario, *extra)

    def test_ctrl_c_while_waiting_stops_cleanly(self):
        code = self.receive_until_ctrl_c({'transfers': [
            {'files': [{'name': 'a.txt', 'content': 'a'}]}]}, '--yes')
        self.assertEqual(code, 0, self.output + self.errors)
        self.assertIn('Stopping…', self.output)
        self.assertEqual(self.dest_names(), ['a.txt'])
        self.assertNotIn('stopped unexpectedly', self.errors)

    def test_caps_and_free_space_decline_offers(self):
        code = self.receive({'transfers': [
            {'files': [{'name': f'f{index}.txt', 'content': 'x' * 10} for index in range(3)]},
            {'files': [{'name': 'big.bin', 'size': 2000}]},
            {'files': [{'name': 'small.txt', 'content': 'x' * 100}]}]},
            '--yes', '--once', '--max-files', '2', '--max-bytes', '1500B')
        self.assertEqual(code, 0, self.output + self.errors)
        self.assertEqual(self.answers(), ['n', 'n', 'y'])
        self.assertIn('3 files is over --max-files 2', self.errors)
        self.assertIn('2.0 kB is over --max-bytes 1500B', self.errors)
        self.assertEqual(self.dest_names(), ['small.txt'])
        with patch.object(phone_receive, 'free_bytes', lambda path: 1024 ** 3 + 500):
            code = self.receive({'transfers': [{'files': [{'name': 'x.bin', 'size': 1000}]}],
                                 'after': {'exit': 0}}, '--yes', '--once')
        self.assertIn('would leave less than 1 GiB free on DEST', self.errors)
        self.assertEqual(self.answers()[-1], 'n')

    def test_once_keeps_waiting_after_a_decline_for_a_name(self):
        # Plan step 22: only a decline for free space ends --once; a name does not.
        self.RUN_GUARD = 10.0
        code = self.receive({'transfers': [
            {'files': [{'name': '../escape.txt', 'content': 'x'}]},
            {'files': [{'name': 'a.txt', 'content': 'a'}]}]}, '--yes', '--once')
        self.assertEqual((code, self.answers()), (0, ['n', 'y']), self.output + self.errors)
        self.assertEqual(self.dest_names(), ['a.txt'])

    def test_once_ends_when_an_offer_is_declined_for_free_space(self):
        # Below the 1 GiB floor every later offer is declined too, so --once ends with
        # exit 4 and a message instead of waiting for them. The guard is a failure
        # deadline only: the run ends on the decline, not on a delay.
        self.RUN_GUARD = 10.0
        self.CARD_FREE = 1024 ** 3 - 1000  # below the floor: every offer is declined
        code = self.receive({'transfers': [
            {'files': [{'name': 'x.bin', 'size': 1000}]},
            {'files': [{'name': 'b.txt', 'content': 'b'}]}]}, '--yes', '--once')
        self.assertEqual(code, 4, self.output + self.errors)
        self.assertEqual(self.answers(), ['n'])
        self.assertIn('would leave less than 1 GiB free on DEST', self.errors)
        self.assertIn('DEST has less than 1 GiB free: free some space, then run this again.',
                      self.errors)
        self.assertNotIn('stopped unexpectedly', self.errors)
        self.assertEqual(self.dest_names(), [])
        self.assertEqual(json.loads((self.state / 'status.json').read_text())['phase'], 'stopped')
        self.assert_clean_staging()

    def test_once_keeps_waiting_after_one_offer_too_big_for_the_space_left(self):
        # DEST has plenty of room, so a smaller offer can still pass: only a disk already
        # below the floor ends --once.
        self.RUN_GUARD = 10.0
        self.CARD_FREE = 3 * 1024 ** 3
        code = self.receive({'transfers': [
            {'files': [{'name': 'big.bin', 'size': 2 * 1024 ** 3 + 1}]},
            {'files': [{'name': 'a.txt', 'content': 'a'}]}]}, '--yes', '--once')
        self.assertEqual((code, self.answers()), (0, ['n', 'y']), self.output + self.errors)
        self.assertEqual(self.dest_names(), ['a.txt'])

    def test_without_once_a_space_decline_keeps_waiting(self):
        self.RUN_GUARD = 2.0
        self.CARD_FREE = 1024 ** 3 + 500
        with self.assertRaisesRegex(AssertionError, 'did not end within 2 s'):
            self.receive({'transfers': [{'files': [{'name': 'x.bin', 'size': 1000}]}]}, '--yes')
        self.assertEqual(self.answers(), ['n'])

    def test_texts_and_unreadable_offers_are_declined(self):
        code = self.receive({'transfers': [
            {'files': [], 'texts': [{'title': 'a link', 'type': 'URL'}]},
            {'files': [{'name': 'a.txt', 'content': 'a'}]}]}, '--yes', '--once')
        self.assertEqual(code, 0, self.output + self.errors)
        self.assertEqual(self.answers(), ['n', 'y'])
        self.assertIn('text and links are not files', self.errors)
        offer = phone_receive.quickshare_helper.Offer('1.2.3.4', '1', (), 0)
        receiver = phone_receive.Receiver(
            phone_receive.parse_args([str(self.dest)]), self.state, self.dest,
            phone_receive.quickshare_helper.QuickshareCli(FAKE), out=io.StringIO())
        self.assertIn('could not be read', receiver.policy(offer))

    def test_asks_at_the_terminal_without_yes(self):
        replies = iter(['y', 'n', None])
        with patch.object(phone_receive, 'ask', lambda question: next(replies)):
            code = self.receive({'transfers': [
                {'pin': '1111', 'files': [{'name': 'a.txt', 'content': 'a'}]},
                {'pin': '2222', 'files': [{'name': 'b.txt', 'content': 'b'}]},
                {'pin': '3333', 'files': [{'name': 'c.txt', 'content': 'c'}]}],
                'after': {'exit': 0}})
        self.assertEqual(self.answers(), ['y', 'n', 'n'])
        self.assertIn('Check that the phone shows the same PIN 1111', self.output)
        self.assertIn('Declined: declined here', self.errors)
        self.assertIn('Declined: no --yes, and no terminal to ask on', self.errors)
        self.assertEqual(self.dest_names(), ['a.txt'])
        self.assertEqual(code, 4)  # the fake then exits on its own: the helper stopped

    def test_a_sender_lying_about_size_is_stopped(self):
        code = self.receive({'transfers': [{'files': [{'name': 'big.bin', 'size': 1000}],
                                            'end': {'oversend': True}}]}, '--yes')
        self.assertEqual(code, 4, self.output + self.errors)
        self.assertIn('more than the 1.0 kB it announced', self.errors)
        self.assertEqual(self.dest_names(), [])
        self.assert_clean_staging()
        self.assertNotIn('stopped unexpectedly', self.errors)

    def test_a_short_file_is_not_filed(self):
        code = self.receive({'transfers': [{'files': [
            {'name': 'short.bin', 'size': 4096, 'actual_size': 3112}]}]}, '--yes', '--once')
        self.assertEqual(code, 1)
        self.assertIn('short.bin: 3,112 bytes received, 4,096 announced', self.errors)
        self.assertEqual(self.dest_names(), [])

    def test_helper_missing_or_impostor_changes_nothing(self):
        with patch.dict(os.environ, {'ERAWAN_QUICKSHARE': ''}):
            code = self.receive({})
        self.assertEqual(code, 2)
        self.assertIn('uv tool install git+https://github.com/adityatelange/quickshare-cli-py',
                      self.errors)
        self.assertIn('Nothing was changed.', self.errors)
        self.assertFalse(self.state.exists())
        self.assertFalse(self.dest.exists())
        code = self.receive({'help': 'impostor'})
        self.assertEqual(code, 2)
        self.assertIn('is not quickshare-cli-py', self.errors)
        self.assertFalse(self.state.exists())

    def test_helper_crash_files_what_finished_and_a_rerun_takes_the_rest(self):
        code = self.receive({'transfers': [{'files': [
            {'name': 'a.txt', 'content': 'first'}, {'name': 'b.bin', 'size': 5000}],
            'end': {'crash_after': 1}}]}, '--yes')
        self.assertEqual(code, 4, self.output + self.errors)
        self.assertIn('The helper stopped unexpectedly (exit 1)', self.errors)
        self.assertIn('Not received: b.bin', self.output)
        self.assertIn(f'erawan phone receive --state-dir {self.state}', self.errors)
        self.assertEqual(self.dest_names(), ['a.txt'])
        self.assert_clean_staging()
        code = self.receive({'transfers': [{'files': [{'name': 'b.bin', 'size': 5000}]}]},
                            '--yes', '--once', dest=False)
        self.assertEqual(code, 0, self.output + self.errors)
        self.assertEqual(self.dest_names(), ['a.txt', 'b.bin'])
        self.assertEqual(sorted(self.received()), ['a.txt', 'b.bin'])

    def test_phone_drop_and_a_file_that_ended_early(self):
        code = self.receive({'transfers': [{'files': [
            {'name': 'a.txt', 'content': 'first'}, {'name': 'b.bin', 'size': 5000},
            {'name': 'c.bin', 'size': 10}], 'end': {'drop_after': 1}}]}, '--yes', '--once')
        self.assertEqual(code, 4, self.output + self.errors)
        self.assertIn('The phone stopped sending before the transfer finished', self.errors)
        self.assertIn('Not received: b.bin, c.bin', self.output)
        self.assertIn('2 accepted files did not arrive', self.errors)
        self.assertEqual(self.dest_names(), ['a.txt'])
        self.assert_clean_staging()
        code = self.receive({'transfers': [{'files': [
            {'name': 'd.bin', 'size': 5000}, {'name': 'e.txt', 'content': 'e'}],
            'end': {'ended_early_after': 0}}]}, '--yes', '--once')
        self.assertEqual(code, 4, self.output + self.errors)
        self.assertIn('A file ended early: 2,500 of 5,000 bytes arrived', self.errors)
        self.assertEqual(self.dest_names(), ['a.txt', 'e.txt'])
        self.assert_clean_staging()

    def test_a_killed_run_is_filed_by_the_next_one(self):
        inbox = self.dest / '.erawan-partial' / self.state.name / 'inbox'
        inbox.mkdir(parents=True)
        (inbox / 'kept.jpg').write_bytes(b'complete before the kill')
        (inbox / 'half.mp4.part').write_bytes(b'half')
        (inbox / 'stray.bin').write_bytes(b'nobody offered this')
        (inbox / 'adir').mkdir()
        (inbox / 'adir' / 'inner.txt').write_text('a helper should never make folders')
        self.state.mkdir()
        (self.state / 'job.json').write_text(json.dumps(
            {'source': 'quickshare://receive', 'destination': str(self.dest),
             'transport': 'quickshare', 'kind': 'receive'}))
        (self.state / 'offers.json').write_text(json.dumps({
            '5': {'name': 'kept.jpg', 'size': 24, 'peer': '192.168.4.35', 'pin': '1', 'path': None},
            '6': {'name': 'half.mp4', 'size': 900, 'peer': '192.168.4.35', 'pin': '1',
                  'path': None}}))
        code = self.receive({'transfers': [{'files': [{'name': 'new.txt', 'content': 'n'}]}]},
                            '--yes', '--once')
        self.assertIn('Filing what an earlier run received', self.output)
        self.assertIn('Not received: half.mp4', self.output)
        self.assertIn('stray.bin: no accepted offer matches it', self.errors)
        self.assertIn('adir: not a regular file (removed, never followed)', self.errors)
        self.assertEqual(code, 1, self.output + self.errors)
        self.assertEqual(self.dest_names(), ['.erawan-partial', 'kept.jpg', 'new.txt'])
        self.assertEqual(sorted(path.name for path in inbox.iterdir()), ['stray.bin'])

    def test_the_hosts_free_space_never_reaches_these_tests(self):
        # 2026-12-04: a full run hung 3 h 36 min in the test above. The host disk had
        # dipped below 1 GiB free, the card (a temporary directory) reported that, the
        # policy declined new.txt, and --once went on waiting for an offer that never came.
        nearly_full = os.statvfs_result((4096, 4096, 1000, 10, 10, 1000, 10, 10, 0, 255))
        with patch('os.statvfs', return_value=nearly_full):
            code = self.receive({'transfers': [{'files': [{'name': 'new.txt', 'content': 'n'}]}]},
                                '--yes', '--once')
        self.assertEqual(code, 0, self.output + self.errors)
        self.assertEqual(self.answers(), ['y'])
        self.assertEqual(self.dest_names(), ['new.txt'])

    def test_a_run_that_never_ends_fails_loudly_instead_of_hanging(self):
        # Under --once a declined offer keeps the session waiting for the next one, and
        # this scenario never sends one: the guard must end it and fail the test.
        self.RUN_GUARD = 2.0
        with self.assertRaisesRegex(AssertionError, 'did not end within 2 s'):
            self.receive({'transfers': [{'files': [], 'texts': [{'title': 'a link'}]}]},
                         '--yes', '--once')
        self.assertEqual(self.answers(), ['n'])
        self.assertIn('Declined: text and links are not files', self.errors)

    def test_expect_sha256_confirms_or_holds_back(self):
        listing = self.root / 'episodes.sha256'
        listing.write_text(f'{sha(b"episode one")}  S17E01.mkv\n'
                           f'{sha(b"what the phone should have")} *dir/S17E02.mkv\n')
        code = self.receive({'transfers': [{'files': [
            {'name': 'S17E01.mkv', 'content': 'episode one'},
            {'name': 'S17E02.mkv', 'content': 'something else'},
            {'name': 'extra.txt', 'content': 'unlisted'}]}]},
            '--yes', '--once', '--expect-sha256', str(listing))
        self.assertEqual(code, 1, self.output + self.errors)
        self.assertEqual(self.dest_names(), ['.erawan-partial', 'S17E01.mkv', 'extra.txt'])
        held = self.dest / '.erawan-partial' / self.state.name / 'rejected' / 'S17E02.mkv'
        self.assertEqual(held.read_text(), 'something else')
        self.assertIn('S17E01.mkv', self.output)
        self.assertIn('SHA-256 matches --expect-sha256', self.output)
        received = self.received()
        self.assertEqual((received['S17E01.mkv']['expected_sha256'],
                          received['extra.txt']['expected_sha256']), (True, False))
        listing.write_text('not a hash line\n')
        self.assertEqual(self.receive({}, '--yes', '--expect-sha256', str(listing)), 2)
        self.assertIn('not a sha256sum line', self.errors)

    def test_timeout_without_an_offer(self):
        code = self.receive({'transfers': []}, '--timeout', '0.2')
        self.assertEqual(code, 1)
        self.assertIn('No offer arrived within 0.2 seconds', self.errors)

    def test_helper_failing_at_start_is_reported(self):
        code = self.receive({'exit_at_start': 3})
        self.assertEqual(code, 4)
        self.assertIn('The helper stopped unexpectedly (exit 3)', self.errors)
        self.assertIn('helper: Error: no usable network interface', self.errors)


class JobTests(ReceiveCase):

    def test_named_jobs_bind_one_destination(self):
        code = self.receive({'transfers': [{'files': [{'name': 'a.txt', 'content': 'a'}]}]},
                            '--yes', '--once', state=False)
        self.assertEqual(code, 0, self.output + self.errors)
        jobs = list((self.root / 'xdg' / 'erawan').iterdir())
        self.assertEqual(len(jobs), 1)
        self.assertTrue(jobs[0].name.startswith('receive-to-phone-'))
        # The same DEST finds the same job; --job alone reuses its DEST.
        code = self.receive({'transfers': [{'files': [{'name': 'b.txt', 'content': 'b'}]}]},
                            '--yes', '--once', '--job', jobs[0].name, state=False, dest=False)
        self.assertEqual(code, 0, self.output + self.errors)
        self.assertEqual(self.dest_names(), ['a.txt', 'b.txt'])
        self.assertEqual(len(list((self.root / 'xdg' / 'erawan').iterdir())), 1)
        other = self.card / 'other'
        self.dest, original = other, self.dest
        code = self.receive({}, '--job', jobs[0].name, state=False)
        self.assertEqual(code, 2)
        self.assertIn(f'receives into {original}', self.errors)
        self.dest = original
        backup_job = self.root / 'backup-state'
        backup_job.mkdir()
        (backup_job / 'job.json').write_text(json.dumps({'source': '/x', 'destination': '/y'}))
        self.assertEqual(self.receive({}, '--state-dir', str(backup_job), state=False), 2)
        self.assertIn('belongs to a backup job', self.errors)
        self.assertEqual(self.receive({}, dest=False, state=False), 2)
        self.assertIn('Give DEST, or --job NAME', self.errors)

    def test_destination_rules_and_backup_status(self):
        with self.assertRaises(SystemExit):
            with redirect_stderr(io.StringIO()):
                phone_receive.parse_args([str(self.dest), '--max-bytes', 'lots'])
        self.dest = Path('relative/phone')
        self.assertEqual(self.receive({}), 2)
        self.assertIn('DEST must be an absolute path', self.errors)
        self.dest = self.card / 'phone'
        code = self.receive({'transfers': [{'files': [{'name': 'a.txt', 'content': 'a'}]}]},
                            '--yes', '--once')
        self.assertEqual(code, 0)
        status = json.loads((self.state / 'status.json').read_text())
        lines = progress.route_lines(status)
        self.assertIn('📲 SOURCE  quickshare://receive', lines[0])
        with patch.object(Path, 'is_mount', lambda path: path in (self.card, Path('/'))), \
             redirect_stdout(io.StringIO()) as shown, redirect_stderr(io.StringIO()):
            with patch.object(sys, 'argv', ['progress.py', '--state-dir', str(self.state)]):
                progress.main()
        text = shown.getvalue()
        self.assertIn('📲 Quick Share receive job · Complete', text)
        self.assertIn('Filed     1 file (1 B) · last run 1 file (1 B)', text)
        self.assertIn('SHA-256 on receipt (the phone cannot be asked for a hash)', text)
        self.assertNotIn('catalog', text)
        self.assertFalse(progress.scope_is_stale(self.state))

    def test_help(self):
        cli = BIN / 'erawan'
        listing = subprocess.run([str(cli), '--help'], capture_output=True, text=True, timeout=60)
        self.assertIn('phone receive', listing.stdout)
        result = subprocess.run([str(cli), 'phone', 'receive', '--help'], capture_output=True,
                                text=True, timeout=60)
        self.assertEqual(result.returncode, 0)
        for text in ('ERAWAN_QUICKSHARE', 'quickshare-cli-py', '--expect-sha256', '--once',
                     'proves what arrived'):
            self.assertIn(text, ' '.join(result.stdout.split()))


class RootDestTests(ReceiveCase):
    """--allow-root-dest: receiving into the home folder on a one-partition laptop."""

    def setUp(self):
        super().setUp()
        self.home = self.root.resolve() / 'home'
        (self.home / 'Pictures' / 'Phone').mkdir(parents=True)
        self.dest = self.home / 'Pictures' / 'Phone'
        (self.dest / 'old.jpg').write_bytes(b'already here')
        self.home_patch = patch.dict(os.environ, {'HOME': str(self.home)})
        self.home_patch.start()

    def tearDown(self):
        self.home_patch.stop()
        super().tearDown()

    def receive_root(self, scenario, *extra, dest=True):
        self.scenario.write_text(json.dumps(scenario))
        arguments = ([str(self.dest)] if dest else []) + \
            ['--state-dir', str(self.state), '--name', 'Erawan on test', *extra]
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(Path, 'is_mount', lambda path: path == Path('/')), \
             patch.object(backup, 'FSTAB', self.root / 'no-fstab'), \
             redirect_stdout(output), redirect_stderr(errors):
            code = phone_receive.main(arguments)
        self.output, self.errors = output.getvalue(), errors.getvalue()
        return code

    def test_refused_without_the_flag_and_nothing_created(self):
        code = self.receive_root({'transfers': [{'files': [{'name': 'a.txt', 'content': 'a'}]}]},
                                 '--yes', '--once')
        self.assertEqual(code, 2)
        self.assertIn('not the root filesystem; to write to the system disk on purpose, add '
                      '--allow-root-dest', self.errors)
        self.assertFalse(self.state.exists())
        self.assertEqual(self.dest_names(), ['old.jpg'])

    def test_receives_into_the_home_folder_with_the_flag_and_needs_it_again(self):
        code = self.receive_root({'transfers': [{'files': [
            {'name': 'IMG_1.jpg', 'content': 'photo'}]}]}, '--yes', '--once',
            '--allow-root-dest')
        self.assertEqual(code, 0, self.output + self.errors)
        self.assertEqual(self.dest_names(), ['IMG_1.jpg', 'old.jpg'])
        self.assertIn('on the system disk (--allow-root-dest)', self.output)
        binding = json.loads((self.state / 'job.json').read_text())
        self.assertIs(binding['allow_root_dest'], True)
        status = json.loads((self.state / 'status.json').read_text())
        self.assertIs(status['allow_root_dest'], True)
        shown = progress.receive_display(self.state, status)
        self.assertIn(f'Into      {self.dest} · system disk (--allow-root-dest)', shown)
        self.assert_clean_staging()
        # The same job without the flag, by DEST or by job: refused, nothing filed.
        for dest in (True, False):
            with self.subTest(dest=dest):
                code = self.receive_root({'transfers': [{'files': [
                    {'name': 'IMG_2.jpg', 'content': 'second'}]}]}, '--yes', '--once',
                    dest=dest)
                self.assertEqual(code, 2)
                self.assertIn(f'Job state writes to {self.dest} on the system disk (root '
                              'filesystem); add --allow-root-dest to run it', self.errors)
        self.assertEqual(self.dest_names(), ['IMG_1.jpg', 'old.jpg'])

    def test_rerun_hint_carries_the_flag(self):
        code = self.receive_root({'transfers': [{'files': [
            {'name': 'a.txt', 'content': 'first'}, {'name': 'b.bin', 'size': 5000}],
            'end': {'crash_after': 1}}]}, '--yes', '--allow-root-dest')
        self.assertEqual(code, 4, self.output + self.errors)
        self.assertIn(f'erawan phone receive --state-dir {self.state} --allow-root-dest',
                      self.errors)
        code = self.receive_root({'transfers': [{'files': [{'name': 'b.bin', 'size': 5000}]}]},
                                 '--yes', '--once', '--allow-root-dest', dest=False)
        self.assertEqual(code, 0, self.output + self.errors)
        self.assertEqual(self.dest_names(), ['a.txt', 'b.bin', 'old.jpg'])

    def test_unsafe_destinations_stay_refused_with_the_flag(self):
        for dest, message in ((self.home, 'is your home folder'),
                              (self.root.resolve() / 'elsewhere', 'inside your home folder'),
                              (Path('/var/tmp/erawan-receive'), 'inside /var, a system folder')):
            with self.subTest(dest=dest):
                self.dest = dest
                code = self.receive_root({}, '--yes', '--once', '--allow-root-dest')
                self.assertEqual(code, 2)
                self.assertIn(message, self.errors)
                self.assertFalse(self.state.exists())

    def test_a_card_job_with_the_flag_while_the_card_is_missing_is_refused(self):
        self.dest = self.card / 'phone'
        code = self.receive({'transfers': [{'files': [{'name': 'a.txt', 'content': 'a'}]}]},
                            '--yes', '--once')
        self.assertEqual(code, 0, self.output + self.errors)
        code = self.receive_root({}, '--yes', '--once', '--allow-root-dest', dest=False)
        self.assertEqual(code, 2)
        self.assertIn('does not move an existing job onto the system disk', self.errors)


if __name__ == '__main__':
    unittest.main()
