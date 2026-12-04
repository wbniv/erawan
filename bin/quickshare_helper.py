"""Quick Share receiver helpers: find one, run it, and read what it says.

Erawan doesn't speak the Quick Share protocol itself. A separately installed
helper program does, and this module is the only place that knows how to run
it and read its output. Erawan doesn't vendor or import the helper. The
receive job (``phone_receive``) sees the events below and nothing
helper-specific, so another helper is another adapter class with the same
``locate()`` / ``start()`` / session calls.

The one adapter is for quickshare-cli-py (MIT,
https://github.com/adityatelange/quickshare-cli-py), read and tested at commit
``891c73b``. It is run as ``quickshare receive -o INBOX -n NAME --no-color
--debug``, with stderr merged into stdout so their order is kept. Without its
own ``--yes``, it asks ``Accept? [y/N]`` for every offer, and Erawan answers on
its stdin. ``--debug`` adds the lines that carry each offered file's exact size
and payload id, and the inbox path of each file it finishes. It never adds key
material or file contents: only ``--debug-trace`` does, and Erawan never asks
for that.

The helper's output is a hint, never the truth. The receive job checks the
inbox itself before filing anything, so a line the parser misreads can stop a
file from being filed, but can never cause a bad one to be filed.
"""

from __future__ import annotations

import ast
import codecs
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import time

HELPER = 'quickshare-cli-py'
REPOSITORY = 'https://github.com/adityatelange/quickshare-cli-py'
TESTED_COMMIT = '891c73b'
ENVIRONMENT = 'ERAWAN_QUICKSHARE'
PROMPT = 'Accept? [y/N] '
REQUIRED_OPTIONS = ('--output-dir', '--yes', '--debug')
STOP_GRACE_SECONDS = 10.0
INSTALL_HINT = (
    'Install it for your user; uv brings the Python 3.10 it needs:',
    f'  uv tool install git+{REPOSITORY}',
    'or with pipx:',
    f'  pipx install --python python3.10 git+{REPOSITORY}',
    f'Then run this command again. {ENVIRONMENT}=/path/to/quickshare names the helper '
    'when it is not on PATH.',
)


class HelperMissing(RuntimeError):
    """No usable helper: the message says why, ``hint`` says how to install one."""

    hint = INSTALL_HINT


@dataclass(frozen=True)
class OfferedFile:
    payload_id: int
    name: str
    size: int
    kind: str


@dataclass(frozen=True)
class Ready:
    name: str
    address: str
    port: int
    inbox: str


@dataclass(frozen=True)
class Connected:
    peer: str


@dataclass(frozen=True)
class Offer:
    """One incoming transfer, waiting for ``session.answer``.

    ``files`` holds the exact sizes from the helper's debug lines; empty
    ``files`` with no ``texts`` means the helper said nothing Erawan can read."""

    peer: str | None
    pin: str
    files: tuple[OfferedFile, ...]
    texts: int

    @property
    def total(self):
        return sum(item.size for item in self.files)


@dataclass(frozen=True)
class Answered:
    accepted: bool


@dataclass(frozen=True)
class Finalized:
    payload_id: int
    path: str


@dataclass(frozen=True)
class EndedEarly:
    payload_id: int
    written: int
    size: int


@dataclass(frozen=True)
class Outcome:
    """A transfer ended: finished, declined, canceled, dropped, sender-canceled or failed."""

    kind: str
    detail: str = ''


@dataclass(frozen=True)
class Activity:
    """Any other output, including progress bars: a sign that bytes are moving."""

    line: str


@dataclass(frozen=True)
class Exited:
    code: int


DEBUG_LINE = re.compile(r'^\[\s*\d+(?:\.\d+)?s\] (?P<module>\S+)\s+(?P<message>.*)$')
OFFERED = re.compile(r"^offered (?P<name>'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\") "
                     r'\((?P<size>\d+) bytes, payload_id=(?P<id>-?\d+), type=(?P<kind>\w+)\)$')
FINALIZED = re.compile(r'^payload_id=(?P<id>-?\d+) complete, finalized (?P<path>.+)$')
ENDED_EARLY = re.compile(r'^payload_id=(?P<id>-?\d+) ended early at (?P<written>\d+)/(?P<size>\d+) bytes$')
CONNECTED = re.compile(r'^Connection from (?P<peer>\S+) \(Ctrl\+C cancels this transfer\)$')
HEADER = re.compile(r'^Incoming transfer, confirmation code: (?P<pin>\S+)$')
ADVERTISING = re.compile(r"^Advertising as (?P<name>'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\") "
                         r'on (?P<address>[0-9.]+):(?P<port>\d+), saving to (?P<inbox>.+)$')
OUTCOMES = {
    'Transfer finished. Saved:': 'finished',
    'Transfer finished.': 'finished',
    'Transfer declined.': 'declined',
    'Transfer canceled.': 'canceled',
    'Sender stopped the transfer before it finished.': 'dropped',
    'Sender canceled the transfer.': 'sender-canceled',
}


def literal(text):
    try:
        value = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return None
    return value if isinstance(value, str) else None


class QuickshareCliParser:
    """Turn quickshare-cli-py's merged output into events. Pure: no I/O.

    The offer prompt is the one piece of output without a line end:
    ``input()`` writes ``Accept? [y/N] `` and waits. It counts only right after
    a confirmation-code header, and only as the whole unterminated tail of the
    output, so a file name can't fake it. Peer strings reach the output only
    after the helper strips control characters, so they can't start a line.
    """

    def __init__(self):
        self._buffer = ''
        self._peer = None
        self._pin = None
        self._files = []
        self._texts = 0

    def _reset(self):
        self._pin, self._files, self._texts = None, [], 0

    def feed(self, text):
        self._buffer += text
        events = []
        while True:
            match = re.search(r'[\r\n]', self._buffer)
            if match is None:
                break
            line, self._buffer = self._buffer[:match.start()], self._buffer[match.end():]
            if line:
                events.extend(self._line(line))
        if self._pin is not None and self._buffer == PROMPT:
            self._buffer = ''
            events.append(Offer(self._peer, self._pin, tuple(self._files), self._texts))
            self._reset()
        return events

    def finish(self):
        """Whatever was left without a line end when the helper exited."""
        rest, self._buffer = self._buffer, ''
        return [Activity(rest)] if rest.strip() else []

    def _line(self, line):
        debug = DEBUG_LINE.match(line)
        if debug:
            return self._debug(debug['module'], debug['message'], line)
        match = CONNECTED.match(line)
        if match:
            self._peer = match['peer']
            self._reset()
            return [Connected(match['peer'])]
        match = HEADER.match(line)
        if match:
            self._pin = match['pin']
            return []
        if line in ('Accepted.', 'Declined.', '(no input available -- declining)'):
            return [Answered(line == 'Accepted.')]
        if line in OUTCOMES:
            return [Outcome(OUTCOMES[line])]
        if line.startswith('Transfer failed: '):
            return [Outcome('failed', line[len('Transfer failed: '):])]
        match = ADVERTISING.match(line)
        if match and literal(match['name']) is not None:
            return [Ready(literal(match['name']), match['address'], int(match['port']),
                          match['inbox'])]
        return [Activity(line)]

    def _debug(self, module, message, line):
        if module != 'receive':
            return [Activity(line)]
        if message.startswith('offered text '):
            self._texts += 1
            return []
        match = OFFERED.match(message)
        if match:
            name = literal(match['name'])
            if name is not None:
                self._files.append(OfferedFile(int(match['id']), name, int(match['size']),
                                               match['kind']))
                return []
        match = FINALIZED.match(message)
        if match:
            return [Finalized(int(match['id']), match['path'])]
        match = ENDED_EARLY.match(message)
        if match:
            return [EndedEarly(int(match['id']), int(match['written']), int(match['size']))]
        return [Activity(line)]


@dataclass
class HelperSession:
    """A running helper. Read ``events()`` until ``Exited``; meanwhile ``answer``
    each ``Offer`` and call ``stop()`` to end it.

    ``deadline`` (a ``time.monotonic()`` value or None) makes ``events()``
    yield None when it passes with no output; the caller decides what that
    means. Stopping escalates SIGINT, SIGINT, SIGTERM, SIGKILL. The next signal
    goes the moment a transfer ends (the helper is waiting again) or, as a
    failure guard, ``STOP_GRACE_SECONDS`` after the last one.
    """

    process: subprocess.Popen
    parser: QuickshareCliParser = field(default_factory=QuickshareCliParser)
    deadline: float | None = None
    stopping: bool = False
    _signals: list = field(default_factory=lambda: [signal.SIGINT, signal.SIGINT,
                                                     signal.SIGTERM, signal.SIGKILL])
    _escalate_at: float | None = None

    @property
    def pid(self):
        return self.process.pid

    def answer(self, accept):
        try:
            self.process.stdin.write(b'y\n' if accept else b'n\n')
            self.process.stdin.flush()
        except (BrokenPipeError, ValueError):
            pass

    def stop(self):
        if self.process.poll() is not None:
            return
        self.stopping = True
        self._signal_next()

    def _signal_next(self):
        if not self._signals or self.process.poll() is not None:
            return
        sent = self._signals.pop(0)
        try:
            self.process.send_signal(sent)
        except ProcessLookupError:
            return
        self._escalate_at = time.monotonic() + STOP_GRACE_SECONDS

    def events(self):
        stream = self.process.stdout
        decoder = codecs.getincrementaldecoder('utf-8')('replace')
        with selectors.DefaultSelector() as selector:
            selector.register(stream, selectors.EVENT_READ)
            while True:
                limits = [value for value in (self.deadline,
                                              self._escalate_at if self.stopping else None)
                          if value is not None]
                timeout = max(0.0, min(limits) - time.monotonic()) if limits else None
                if not selector.select(timeout):
                    if self.stopping and self._escalate_at is not None and \
                            time.monotonic() >= self._escalate_at:
                        self._signal_next()
                    if self.deadline is not None and time.monotonic() >= self.deadline:
                        yield None
                    continue
                data = os.read(stream.fileno(), 65536)
                if not data:
                    break
                for event in self.parser.feed(decoder.decode(data)):
                    if self.stopping and isinstance(event, Outcome):
                        self._signal_next()
                    yield event
        yield from self.parser.finish()
        try:
            self.process.stdin.close()
        except OSError:
            pass
        yield Exited(self.process.wait())


class QuickshareCli:
    """The quickshare-cli-py adapter."""

    name = HELPER
    tested_commit = TESTED_COMMIT

    def __init__(self, executable):
        self.executable = str(executable)

    @classmethod
    def locate(cls, environ=None):
        environ = os.environ if environ is None else environ
        configured = environ.get(ENVIRONMENT)
        if configured is not None:
            if not configured.strip():
                raise HelperMissing(f'{ENVIRONMENT} is empty, which switches Quick Share '
                                    'receiving off')
            path = shutil.which(configured, path=environ.get('PATH', os.defpath))
            if path is None:
                raise HelperMissing(f'{ENVIRONMENT} names {configured!r}, which is not an '
                                    'executable program')
        else:
            path = shutil.which('quickshare', path=environ.get('PATH', os.defpath))
            if path is None:
                raise HelperMissing(f'Receiving with Quick Share needs the quickshare helper '
                                    f'({HELPER}, MIT), which is not installed')
        try:
            result = subprocess.run([path, 'receive', '--help'], capture_output=True,
                                    text=True, timeout=60, stdin=subprocess.DEVNULL)
            text = result.stdout + result.stderr
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise HelperMissing(f'{path} did not answer "receive --help" ({exc})') from exc
        missing = [option for option in REQUIRED_OPTIONS if option not in text]
        if result.returncode != 0 or missing:
            raise HelperMissing(f'{path} is not {HELPER}: its "receive --help" lacks '
                                f'{", ".join(missing) or "a clean exit"}')
        return cls(path)

    def command(self, inbox, device_name):
        return [self.executable, 'receive', '--output-dir', str(inbox), '--name', device_name,
                '--no-color', '--debug']

    def start(self, inbox, device_name, environ=None):
        environment = dict(os.environ if environ is None else environ)
        environment.update(PYTHONUNBUFFERED='1', QUICKSHARE_DEBUG='1')
        process = subprocess.Popen(self.command(Path(inbox), device_name),
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, env=environment,
                                   start_new_session=True)
        return HelperSession(process)


def locate(environ=None):
    """The helper to use, or ``HelperMissing``."""
    return QuickshareCli.locate(environ)
