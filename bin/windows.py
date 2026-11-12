"""Run windows: when a job may transfer, evaluated in the job's own IANA zone.

A schedule is ``[DAYS ]HH:MM-HH:MM`` parts joined by ``;`` on the 24-hour
clock, for example ``22:00-07:00`` or ``Mon-Fri 22:00-07:00; Sat-Sun
00:00-24:00``. A window may cross midnight and belongs to the day it starts.
Every answer is an epoch second, so the host's own zone never shifts it; the
job stores its zone once, at creation.
"""

from dataclasses import dataclass
from datetime import datetime, time as wall_time, timedelta
import os
import re
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


DAYS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')
END_MODES = ('soft', 'hard')
# Every weekly pattern repeats within a week, so a day before today to eight
# days ahead holds the current window and the next opening.
HORIZON_DAYS = range(-1, 9)
EXAMPLE = 'for example 22:00-07:00 or "Mon-Fri 22:00-07:00; Sat-Sun 00:00-24:00"'


@dataclass(frozen=True)
class Span:
    days: tuple
    start: int  # minutes after local midnight
    end: int    # minutes after local midnight; 1440 is 24:00; <= start crosses midnight

    def __str__(self):
        times = f'{clock_text(self.start)}-{clock_text(self.end)}'
        return times if len(self.days) == 7 else f'{days_text(self.days)} {times}'


def clock_text(minutes):
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def days_text(days):
    """Contiguous runs as ranges: (0, 1, 2, 3, 4) is Mon-Fri."""
    runs, ordered = [], sorted(days)
    for day in ordered:
        if runs and day == runs[-1][1] + 1:
            runs[-1][1] = day
        else:
            runs.append([day, day])
    return ','.join(DAYS[a] if a == b else f'{DAYS[a]}-{DAYS[b]}' for a, b in runs)


def parse_clock(text, *, end):
    match = re.fullmatch(r'([0-9]{2}):([0-9]{2})', text)
    if not match:
        raise ValueError(f'{text!r} is not a time; use HH:MM on the 24-hour clock, '
                         'for example 07:00')
    hours, minutes = int(match.group(1)), int(match.group(2))
    if end and (hours, minutes) == (24, 0):
        return 1440
    if hours > 23 or minutes > 59:
        raise ValueError(f'{text!r} is not a time; hours run 00 to 23'
                         + (' (24:00 may end a window)' if end else ''))
    return hours * 60 + minutes


def parse_day(text):
    for index, name in enumerate(DAYS):
        if text.lower() == name.lower():
            return index
    raise ValueError(f'{text!r} is not a day; use Mon, Tue, Wed, Thu, Fri, Sat or Sun')


def parse_days(text):
    days = set()
    for piece in text.split(','):
        if '-' in piece:
            first, _, last = piece.partition('-')
            start, stop = parse_day(first), parse_day(last)
            day = start
            days.add(day)
            while day != stop:  # Fri-Mon wraps through the weekend
                day = (day + 1) % 7
                days.add(day)
        else:
            days.add(parse_day(piece))
    return tuple(sorted(days))


def zone_info(name):
    """Load an IANA zone or refuse; a path or an empty name is never a zone."""
    if not name or name.startswith(('/', '.')) or '..' in name:
        raise ValueError(f'{name!r} is not an IANA time zone; use a name such as Asia/Bangkok')
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f'{name!r} is not an IANA time zone; use a name such as '
                         'Asia/Bangkok') from exc


class Schedule:
    def __init__(self, spans, zone):
        self.spans = tuple(spans)
        self.zone = zone
        self.tz = zone_info(zone)

    @property
    def text(self):
        return '; '.join(str(span) for span in self.spans)

    def __str__(self):
        return self.text

    def intervals(self, now):
        """Merged (start, end) epoch pairs around ``now``; edges are local wall times.

        A time skipped by a DST change resolves to the later wall time, and a
        repeated one to its first occurrence (``fold=0``).
        """
        today = datetime.fromtimestamp(now, self.tz).date()
        found = []
        for offset in HORIZON_DAYS:
            day = today + timedelta(days=offset)
            for span in self.spans:
                if day.weekday() not in span.days:
                    continue
                start = self.epoch(day, span.start)
                end_day = day if span.end > span.start else day + timedelta(days=1)
                end = self.epoch(end_day, span.end)
                if end > start:
                    found.append((start, end))
        merged = []
        for start, end in sorted(found):
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        return [tuple(pair) for pair in merged]

    def epoch(self, day, minutes):
        if minutes == 1440:
            day, minutes = day + timedelta(days=1), 0
        moment = datetime.combine(day, wall_time(minutes // 60, minutes % 60), tzinfo=self.tz)
        # fold=0: a skipped wall time takes the pre-change offset, landing after the gap.
        return moment.timestamp()

    def current(self, now):
        for start, end in self.intervals(now):
            if start <= now < end:
                return start, end
        return None

    def is_open(self, now):
        return self.current(now) is not None

    def time_left(self, now):
        """Seconds until the open window closes; 0 when closed."""
        window = self.current(now)
        return window[1] - now if window else 0

    def next_open(self, now):
        """``now`` when open, else the epoch at which the next window opens."""
        if self.is_open(now):
            return now
        upcoming = [start for start, _ in self.intervals(now) if start > now]
        return min(upcoming) if upcoming else None

    def closes_at(self, now):
        window = self.current(now)
        return window[1] if window else None


def parse(text, zone):
    """Parse a schedule; errors name the part that is wrong and show an example."""
    if text is None or not text.strip():
        raise ValueError(f'--window is empty; {EXAMPLE}')
    spans = []
    for part in text.split(';'):
        part = part.strip()
        if not part:
            raise ValueError(f'--window has an empty part between semicolons; {EXAMPLE}')
        tokens = part.split()
        if len(tokens) > 2:
            raise ValueError(f'{part!r}: write days then one time range, {EXAMPLE}')
        days = parse_days(tokens[0]) if len(tokens) == 2 else tuple(range(7))
        range_text = tokens[-1]
        if range_text.count('-') != 1:
            raise ValueError(f'{part!r}: write the times as HH:MM-HH:MM, {EXAMPLE}')
        first, last = range_text.split('-')
        try:
            start, end = parse_clock(first, end=False), parse_clock(last, end=True)
        except ValueError as exc:
            raise ValueError(f'{part!r}: {exc}') from exc
        if start == end:
            raise ValueError(f'{part!r} is empty; for a whole day write 00:00-24:00')
        spans.append(Span(days, start, end))
    return Schedule(spans, zone)


def from_options(options):
    """The saved schedule of a job, or None when it has no window."""
    if not options.get('window'):
        return None
    return parse(options['window'], options['zone'])


def host_zone(environ=None, localtime='/etc/localtime'):
    """The host's IANA zone name, or a ValueError asking for --zone. Never a guess.

    ``TZ`` wins when set, as it does for the C library. Otherwise
    ``/etc/localtime`` must be a link into a zoneinfo tree. ``/etc/timezone``
    is not read: it can disagree with ``/etc/localtime``, which is what the
    clock actually uses.
    """
    environ = os.environ if environ is None else environ
    refusal = ('Cannot determine this host\'s IANA time zone ({}); pass --zone, '
               'for example --zone Asia/Bangkok')
    if environ.get('TZ') is not None:
        name = environ['TZ'][1:] if environ['TZ'].startswith(':') else environ['TZ']
        try:
            zone_info(name)
        except ValueError:
            raise ValueError(refusal.format(f'TZ={environ["TZ"]!r} is not a zone name')) from None
        return name
    if not os.path.islink(localtime):
        raise ValueError(refusal.format(f'{localtime} is not a link into a zoneinfo tree'))
    target = os.path.realpath(localtime)
    if '/zoneinfo/' not in target:
        raise ValueError(refusal.format(f'{localtime} points to {target}'))
    name = target.split('/zoneinfo/', 1)[1]
    for prefix in ('posix/', 'right/'):
        if name.startswith(prefix):
            name = name[len(prefix):]
    try:
        zone_info(name)
    except ValueError:
        raise ValueError(refusal.format(f'{target} is not a known zone')) from None
    return name


def local_day(now, zone):
    """(start, end) epochs of the job zone's calendar day holding ``now``.

    A DST day is 23 or 25 hours long; both edges are local midnights.
    """
    tz = zone_info(zone)
    day = datetime.fromtimestamp(now, tz).date()
    start = datetime.combine(day, wall_time(0), tzinfo=tz).timestamp()
    end = datetime.combine(day + timedelta(days=1), wall_time(0), tzinfo=tz).timestamp()
    return start, end


def resume_after_cap(now, zone, schedule=None):
    """First moment after the cap is used up that is a new local day and inside the window."""
    midnight = local_day(now, zone)[1]
    if schedule is None or schedule.is_open(midnight):
        return midnight
    return schedule.next_open(midnight)


def utc_iso(epoch):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(round(epoch)))


def offset_text(zone, epoch, *, short=False):
    """``+07`` (short) or ``UTC+07:00`` for the zone's offset at ``epoch``."""
    seconds = int(datetime.fromtimestamp(epoch, zone_info(zone)).utcoffset().total_seconds())
    sign = '-' if seconds < 0 else '+'
    hours, minutes = divmod(abs(seconds) // 60, 60)
    if short:
        return f'{sign}{hours:02d}' + (f':{minutes:02d}' if minutes else '')
    return f'UTC{sign}{hours:02d}:{minutes:02d}'


def local_text(epoch, zone, *, with_date=True):
    """``2026-10-18 01:00 +07``: the job's wall time with its offset."""
    moment = datetime.fromtimestamp(epoch, zone_info(zone))
    shown = moment.strftime('%Y-%m-%d %H:%M' if with_date else '%H:%M')
    return f'{shown} {offset_text(zone, epoch, short=True)}'


def span_text(seconds):
    """``8 h 12 min``; minutes round up so a wait never reads as zero early."""
    minutes = max(0, int(-(-seconds // 60)))
    days, minutes = divmod(minutes, 1440)
    hours, minutes = divmod(minutes, 60)
    parts = ([f'{days} d'] if days else []) + ([f'{hours} h'] if hours else [])
    return ' '.join(parts + ([f'{minutes} min'] if minutes or not parts else []))


def describe(options, now=None):
    """One line naming the window, its zone and end mode, or that there is none."""
    if not options.get('window'):
        return 'off · transfers may run at any time'
    now = time.time() if now is None else now
    zone = options['zone']
    return (f'{options["window"]} · {zone} ({offset_text(zone, now)}) · '
            f'end {options.get("window_end") or "soft"}')


def state_text(options, now=None):
    """Open with its closing time, or closed with the next opening in both clocks."""
    schedule = from_options(options)
    if schedule is None:
        return None
    now = time.time() if now is None else now
    if schedule.is_open(now):
        closes = schedule.closes_at(now)
        return (f'open now · closes {local_text(closes, schedule.zone)} '
                f'({utc_iso(closes)}) · in {span_text(closes - now)}')
    opens = schedule.next_open(now)
    return (f'closed now · next opens {local_text(opens, schedule.zone)} '
            f'({utc_iso(opens)}) · in {span_text(opens - now)}')
