"""The Quick Share helper adapter: finding the helper, reading its lines, running it.

No phone, no network and no real helper: tests/fixtures/fake_quickshare.py prints
quickshare-cli-py's lines (upstream 891c73b) and writes files the way it does.
"""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

BIN = Path(__file__).resolve().parents[1] / 'bin'
FAKE = Path(__file__).resolve().parent / 'fixtures' / 'fake_quickshare.py'
sys.path.insert(0, str(BIN))
import quickshare_helper as qs  # noqa: E402

# Lines as quickshare-cli-py 891c73b prints them with --no-color --debug, stderr
# and stdout merged (server.py, receive.py and debug.py's "[%7.3fs] %-9s" prefix).
RECORDED = (
    'Minimal Quick Share CLI client for Linux\n\n'
    "Advertising as 'Erawan on desktop' on 192.168.4.20:41237, saving to /card/phone/.erawan-partial/j/inbox\n"
    'Waiting for an incoming transfer (Ctrl+C to stop)...\n'
    '[  3.101s] server    accepted connection from 192.168.4.35:52144\n'
    'Connection from 192.168.4.35 (Ctrl+C cancels this transfer)\n'
    "[  3.402s] receive   offered 'IMG_20261203_181502.jpg' (4123456 bytes, payload_id=-812, type=IMAGE)\n"
    "[  3.402s] receive   offered \"it's a clip.mp4\" (402600000 bytes, payload_id=77, type=VIDEO)\n"
    "[  3.402s] receive   offered 'Accept? [y/N] ' (5 bytes, payload_id=78, type=UNKNOWN)\n"
    '\nIncoming transfer, confirmation code: 4821\n'
    'Confirm this code matches what your phone shows before accepting.\n'
    '  IMG_20261203_181502.jpg  (3.9 MiB)\n'
    "  it's a clip.mp4  (383.9 MiB)\n"
    '  Accept? [y/N]   (5.0 B)\n'
    'Accept? [y/N] '
)
AFTER_ANSWER = (
    'Accepted.\n'
    '\rIMG_20261203_181502.jpg:  52%|#####     | 2.0M/3.9M\r'
    '[  4.900s] receive   payload_id=-812 complete, finalized /card/phone/.erawan-partial/j/inbox/IMG 2026 (1).jpg\n'
    '[  9.000s] receive   payload_id=77 ended early at 1000/402600000 bytes\n'
    '\nTransfer finished. Saved:\n'
    '  /card/phone/.erawan-partial/j/inbox/IMG 2026 (1).jpg\n'
    '\nSender stopped the transfer before it finished.\n'
    '\nTransfer failed: unexpected frame type 7\n'
)


def kinds(events):
    return [type(event).__name__ for event in events]


class ParserTests(unittest.TestCase):

    def test_recorded_offer_gives_exact_sizes_names_and_pin(self):
        parser = qs.QuickshareCliParser()
        events = parser.feed(RECORDED)
        self.assertEqual(events[0], qs.Activity('Minimal Quick Share CLI client for Linux'))
        ready = events[1]
        self.assertEqual(ready, qs.Ready('Erawan on desktop', '192.168.4.20', 41237,
                                         '/card/phone/.erawan-partial/j/inbox'))
        self.assertIn(qs.Connected('192.168.4.35'), events)
        offer = events[-1]
        self.assertIsInstance(offer, qs.Offer)
        self.assertEqual((offer.peer, offer.pin, offer.texts), ('192.168.4.35', '4821', 0))
        self.assertEqual([(item.payload_id, item.name, item.size, item.kind) for item in offer.files],
                         [(-812, 'IMG_20261203_181502.jpg', 4123456, 'IMAGE'),
                          (77, "it's a clip.mp4", 402600000, 'VIDEO'),
                          (78, 'Accept? [y/N] ', 5, 'UNKNOWN')])
        self.assertEqual(offer.total, 4123456 + 402600000 + 5)
        # A file named like the prompt is a whole line, so only the real prompt counts.
        self.assertEqual(kinds(events).count('Offer'), 1)

    def test_after_the_answer(self):
        parser = qs.QuickshareCliParser()
        parser.feed(RECORDED)
        events = [event for event in parser.feed(AFTER_ANSWER)
                  if not isinstance(event, qs.Activity)]
        self.assertEqual(events, [
            qs.Answered(True),
            qs.Finalized(-812, '/card/phone/.erawan-partial/j/inbox/IMG 2026 (1).jpg'),
            qs.EndedEarly(77, 1000, 402600000),
            qs.Outcome('finished'),
            qs.Outcome('dropped'),
            qs.Outcome('failed', 'unexpected frame type 7')])

    def test_prompt_split_across_reads_and_only_after_a_header(self):
        parser = qs.QuickshareCliParser()
        self.assertEqual(parser.feed('Accept? [y/N] '), [])  # no header yet: not an offer
        parser = qs.QuickshareCliParser()
        text = RECORDED
        events = []
        for start in range(0, len(text), 7):
            events += parser.feed(text[start:start + 7])
        self.assertEqual(kinds(events).count('Offer'), 1)
        self.assertEqual(events[-1].pin, '4821')

    def test_text_offers_and_unreadable_offers(self):
        parser = qs.QuickshareCliParser()
        events = parser.feed(
            'Connection from 10.0.0.9 (Ctrl+C cancels this transfer)\n'
            "[  1.000s] receive   offered text 'a link' (12 bytes, payload_id=9, type=URL)\n"
            'Incoming transfer, confirmation code: 0001\nAccept? [y/N] ')
        self.assertEqual(events[-1], qs.Offer('10.0.0.9', '0001', (), 1))
        # A future helper whose debug lines changed: the offer arrives with nothing readable.
        parser = qs.QuickshareCliParser()
        events = parser.feed('Connection from 10.0.0.9 (Ctrl+C cancels this transfer)\n'
                             '[  1.0s] receive   offering a.jpg size=5\n'
                             'Incoming transfer, confirmation code: 0002\nAccept? [y/N] ')
        self.assertEqual(events[-1], qs.Offer('10.0.0.9', '0002', (), 0))

    def test_each_connection_starts_a_fresh_offer(self):
        parser = qs.QuickshareCliParser()
        parser.feed("Connection from 1.1.1.1 (Ctrl+C cancels this transfer)\n"
                    "[  1.000s] receive   offered 'old.jpg' (5 bytes, payload_id=1, type=IMAGE)\n")
        events = parser.feed("Connection from 2.2.2.2 (Ctrl+C cancels this transfer)\n"
                             "[  1.000s] receive   offered 'new.jpg' (6 bytes, payload_id=2, type=IMAGE)\n"
                             'Incoming transfer, confirmation code: 9\nAccept? [y/N] ')
        self.assertEqual([item.name for item in events[-1].files], ['new.jpg'])
        self.assertEqual(events[-1].peer, '2.2.2.2')

    def test_leftover_without_a_line_end(self):
        parser = qs.QuickshareCliParser()
        parser.feed('Traceback (most recent call last):\n  boom')
        self.assertEqual(parser.finish(), [qs.Activity('  boom')])


class Scenario:
    def __init__(self, root, value):
        self.path = root / 'scenario.json'
        self.log = root / 'helper.log'
        self.path.write_text(json.dumps(value))
        self.environ = {'FAKE_QUICKSHARE_SCENARIO': str(self.path),
                        'FAKE_QUICKSHARE_LOG': str(self.log),
                        'PATH': os.environ.get('PATH', '/usr/bin')}

    def records(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] \
            if self.log.exists() else []


class LocateTests(unittest.TestCase):

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def test_missing_switched_off_not_executable_and_impostor(self):
        with self.assertRaisesRegex(qs.HelperMissing, 'not installed'):
            qs.locate({'PATH': str(self.root)})
        with self.assertRaisesRegex(qs.HelperMissing, 'switches Quick Share receiving off'):
            qs.locate({'ERAWAN_QUICKSHARE': '', 'PATH': os.environ['PATH']})
        plain = self.root / 'quickshare'
        plain.write_text('not a program')
        with self.assertRaisesRegex(qs.HelperMissing, 'not an executable'):
            qs.locate({'ERAWAN_QUICKSHARE': str(plain), 'PATH': os.environ['PATH']})
        scenario = Scenario(self.root, {'help': 'impostor'})
        with patch.dict(os.environ, scenario.environ):
            with self.assertRaisesRegex(qs.HelperMissing, 'is not quickshare-cli-py'):
                qs.locate({'ERAWAN_QUICKSHARE': str(FAKE), 'PATH': os.environ['PATH']})
        self.assertTrue(any('uv tool install' in line for line in qs.HelperMissing.hint))

    def test_found_on_path_or_by_variable(self):
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'quickshare').symlink_to(FAKE)
        helper = qs.locate({'PATH': str(bin_dir) + os.pathsep + os.environ['PATH']})
        self.assertEqual(Path(helper.executable).name, 'quickshare')
        helper = qs.locate({'ERAWAN_QUICKSHARE': str(FAKE), 'PATH': os.environ['PATH']})
        self.assertEqual(helper.command(Path('/in box'), 'Erawan on x'),
                         [str(FAKE), 'receive', '--output-dir', '/in box', '--name',
                          'Erawan on x', '--no-color', '--debug'])


class SessionTests(unittest.TestCase):

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.inbox = self.root / 'inbox'

    def tearDown(self):
        self.directory.cleanup()

    def run_session(self, scenario_value, decide, environ_extra=None):
        scenario = Scenario(self.root, scenario_value)
        environ = {**os.environ, **scenario.environ, **(environ_extra or {})}
        session = qs.QuickshareCli(FAKE).start(self.inbox, 'Erawan on test', environ=environ)
        seen = []
        for event in session.events():
            seen.append(event)
            if isinstance(event, qs.Offer):
                session.answer(decide(event))
            elif isinstance(event, qs.Outcome):
                session.stop()
        return seen, scenario

    def test_accept_writes_the_inbox_and_stop_ends_the_helper(self):
        seen, scenario = self.run_session(
            {'transfers': [{'pin': '1234', 'files': [{'name': 'a.jpg', 'size': 70000},
                                                     {'name': 'sub/b.txt', 'content': 'hi'}]}]},
            lambda offer: True, {'QUICKSHARE_DEBUG': 'trace'})
        finalized = [event for event in seen if isinstance(event, qs.Finalized)]
        self.assertEqual([Path(event.path).name for event in finalized], ['a.jpg', 'b.txt'])
        self.assertEqual((self.inbox / 'b.txt').read_text(), 'hi')
        self.assertEqual(seen[-1], qs.Exited(0))
        start, answer = scenario.records()
        self.assertEqual(start['debug_env'], '1')  # never 'trace', which can print keys
        self.assertTrue(start['session_leader'])   # Ctrl-C at the terminal reaches Erawan only
        self.assertEqual(answer, {'transfer': 1, 'pin': '1234', 'answer': 'y'})

    def test_decline_and_crash(self):
        seen, scenario = self.run_session(
            {'transfers': [{'files': [{'name': 'a.jpg'}]}], 'after': {'exit': 0}},
            lambda offer: False)
        self.assertIn(qs.Answered(False), seen)
        self.assertIn(qs.Outcome('declined'), seen)
        self.assertEqual(list(self.inbox.iterdir()), [])
        seen, _ = self.run_session(
            {'transfers': [{'files': [{'name': 'a.jpg'}, {'name': 'b.jpg', 'size': 5000}],
                            'end': {'crash_after': 1}}]}, lambda offer: True)
        self.assertEqual(seen[-1], qs.Exited(1))
        self.assertEqual(sorted(path.name for path in self.inbox.iterdir()),
                         ['a.jpg', 'b.jpg.part'])

    def test_deadline_yields_none_and_stop_escalates_on_a_stubborn_helper(self):
        stubborn = self.root / 'stubborn.py'
        stubborn.write_text('import signal, sys\n'
                            'signal.signal(signal.SIGINT, signal.SIG_IGN)\n'
                            'signal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
                            'print("ready", flush=True)\n'
                            'while True:\n    signal.pause()\n')
        import subprocess
        process = subprocess.Popen([sys.executable, str(stubborn)], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        session = qs.HelperSession(process)
        seen = []
        with patch.object(qs, 'STOP_GRACE_SECONDS', 0.05):
            for event in session.events():
                seen.append(event)
                if event == qs.Activity('ready'):
                    import time
                    session.deadline = time.monotonic()  # already passed: yields None next
                elif event is None:
                    session.deadline = None
                    session.stop()
        self.assertIn(None, seen)
        self.assertEqual(seen[-1], qs.Exited(-9))  # SIGINT, SIGINT, SIGTERM ignored; SIGKILL


if __name__ == '__main__':
    unittest.main()
