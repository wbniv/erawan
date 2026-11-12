"""Multipart upload shape for S3-type destinations, and the memory it implies.

rclone buffers ``--s3-upload-concurrency`` chunks of ``--s3-chunk-size`` for
each file it uploads in parts, so the extra memory is transfers x chunk x
concurrency (the rclone S3 page). Erawan passes the options only when a job
sets them, as bytes with a ``B`` suffix: rclone reads a bare number as KiB
(measured 2026-10-18: ``--s3-chunk-size 5000`` is 4.883 MiB).
"""

import re


MIB = 2 ** 20
GIB = 2 ** 30
MIN_CHUNK = 5 * MIB   # S3's minimum part size; rclone refuses less at startup
RCLONE_CHUNK = 5 * MIB  # rclone's defaults when the options are unset
RCLONE_CONCURRENCY = 4
WARN_ABOVE = GIB
KEYS = ('chunk_size', 'upload_concurrency')


def parse_chunk(text, parse_size):
    """A chunk size in bytes, at least 5 MiB; ``parse_size`` is the runner's parser."""
    size = parse_size(text)
    if size < MIN_CHUNK:
        raise ValueError(f'--chunk-size {text} is below S3\'s 5 MiB minimum part size; '
                         'use 5MiB or more')
    return size


def parse_concurrency(text):
    if not re.fullmatch(r'[0-9]+', str(text).strip()):
        raise ValueError(f'--upload-concurrency must be a whole number, not {text!r}')
    value = int(text)
    if value < 1:
        raise ValueError('--upload-concurrency must be 1 or more')
    return value


def flags(options):
    """rclone flags for the saved options; none when neither is set."""
    result = []
    if options.get('chunk_size'):
        result += ['--s3-chunk-size', f'{options["chunk_size"]}B']
    if options.get('upload_concurrency'):
        result += ['--s3-upload-concurrency', str(options['upload_concurrency'])]
    return result


def implied(transfers, options):
    """Bytes of upload buffers: transfers x chunk x concurrency, rclone's defaults
    standing in for an unset option."""
    chunk = options.get('chunk_size') or RCLONE_CHUNK
    concurrency = options.get('upload_concurrency') or RCLONE_CONCURRENCY
    return transfers * chunk * concurrency


def mem_available(path='/proc/meminfo'):
    """MemAvailable in bytes, or None when it cannot be read."""
    try:
        with open(path) as stream:
            for line in stream:
                match = re.fullmatch(r'MemAvailable:\s+([0-9]+) kB\s*', line)
                if match:
                    return int(match.group(1)) * 1024
    except OSError:
        return None
    return None


def size_text(value):
    if value >= GIB:
        return f'{value / GIB:,.1f} GiB'
    return f'{value / MIB:,.0f} MiB'


def assess(transfers, options, available, *, accept=False):
    """(verdict, line, notes): verdict is ok, warn or refuse.

    Refusal is above a quarter of MemAvailable unless ``accept``; an unknown
    MemAvailable warns and never refuses. Only jobs that set an option are
    judged; rclone's own defaults are shown but never refused.
    """
    chunk = options.get('chunk_size') or RCLONE_CHUNK
    concurrency = options.get('upload_concurrency') or RCLONE_CONCURRENCY
    total = implied(transfers, options)
    files = 'file' if transfers == 1 else 'files'
    line = (f'chunk {size_text(chunk)} × {concurrency} parts at once × {transfers} {files} = '
            f'{size_text(total)} of memory · ' +
            (f'{size_text(available)} available' if available is not None
             else 'available memory unknown'))
    if not any(options.get(key) for key in KEYS):
        return 'ok', line, []
    notes = []
    verdict = 'ok'
    if available is None:
        notes.append('⚠ available memory is unknown (no MemAvailable in /proc/meminfo); '
                     'not refused')
        verdict = 'warn'
    elif total > available / 4:
        if accept:
            notes.append(f'⚠ {size_text(total)} is more than a quarter of the '
                         f'{size_text(available)} available; accepted with --accept-memory')
            verdict = 'warn'
        else:
            notes.append(f'✗ refused: {size_text(total)} is more than a quarter of the '
                         f'{size_text(available)} available ({size_text(available / 4)}); '
                         'lower --chunk-size, --upload-concurrency or --transfers, or pass '
                         '--accept-memory')
            return 'refuse', line, notes
    if total > WARN_ABOVE and verdict == 'ok':
        notes.append(f'⚠ {size_text(total)} of upload buffers is above 1 GiB')
        verdict = 'warn'
    return verdict, line, notes
