"""Storage class for S3-type destinations, and what Infrequent Access costs.

``--storage-class`` is saved with the job like ``--chunk-size`` and reaches
rclone as ``--s3-storage-class`` on copies only. Only the AWS names that R2
also accepts are allowed: STANDARD and STANDARD_IA. Erawan sets no class
unless the job asks, so objects take the remote's or the bucket's default.

Prices are Cloudflare R2 (https://developers.cloudflare.com/r2/pricing/, page
updated 2026-10-30; plan docs/plans/2026-11-14-s3-storage-class.md). 1 GB is
10^9 bytes. Only R2 is priced here: another S3 provider gets the same warnings
without a dollar figure, and says nothing about its own prices.
"""

CLASSES = ('STANDARD', 'STANDARD_IA')
INFREQUENT = 'STANDARD_IA'
MINIMUM_DAYS = 30           # Infrequent Access bills at least this long per object
FREE_TIER_GB = 10           # R2 Standard's free GB-month; Infrequent Access has none
R2_IA_STORAGE = 0.01        # dollars per GB-month
R2_IA_RETRIEVAL = 0.01      # dollars per GB read back
KEYS = ('storage_class',)


def parse(text):
    """The canonical class name for ``text``; ``off`` is the caller's to handle."""
    value = str(text).strip().upper()
    if value not in CLASSES:
        raise ValueError(f'--storage-class {text} is not one of {", ".join(CLASSES)}; '
                         'off removes a saved class')
    return value


def flags(options):
    """rclone flags for the saved class; none when the job sets no class."""
    return ['--s3-storage-class', options['storage_class']] if options.get('storage_class') else []


def dollars(value):
    return f'${value:,.2f}'


def gb_text(byte_count):
    return f'{byte_count / 1e9:,.1f} GB'


def plan_lines(options, *, key, copy_bytes, read_back_bytes, quarantine_days, delete_source=False,
               previous=None):
    """STORAGE_CLASS line and its warnings, ready to print.

    ``key`` is the price-table key from ``prices.backend_key`` (only ``r2`` is
    priced), ``copy_bytes`` the selected source bytes, ``read_back_bytes`` what
    a content verification reads from the destination (0 when the effective
    mode reads nothing). ``previous`` is the class already saved with the job.
    """
    chosen = options.get('storage_class')
    if not chosen:
        return ['STORAGE_CLASS\tnot set: the remote\'s or the bucket\'s default applies '
                '(R2 Standard unless the bucket says otherwise)']
    priced = key == 'r2'
    lines = []
    if chosen != INFREQUENT:
        lines.append(f'STORAGE_CLASS\t{chosen}')
    else:
        cost = (f': {gb_text(copy_bytes)} ≈ {dollars(copy_bytes / 1e9 * R2_IA_STORAGE)}/month'
                if priced else f': {gb_text(copy_bytes)} selected')
        lines.append(f'STORAGE_CLASS\t{chosen} (Infrequent Access){cost}')
    if previous and previous != chosen:
        lines.append(f'  ⚠ the job was saved with {previous}: objects already uploaded stay '
                     f'{previous}, only files copied from now on are {chosen}; nothing reports '
                     'which is which')
    if chosen != INFREQUENT:
        return lines
    if read_back_bytes:
        reading = (f'reads {gb_text(read_back_bytes)} back: ≈ '
                   f'{dollars(read_back_bytes / 1e9 * R2_IA_RETRIEVAL)} retrieval per '
                   'verification' if priced else
                   f'reads {gb_text(read_back_bytes)} back: Infrequent Access bills retrieval '
                   'per GB, every verification')
        lines.append(f'  ⚠ verify-mode content {reading}; ' +
                     ('--delete-source-after-verify requires it' if delete_source else
                      'hash mode reads nothing'))
    quarantine_days = int(quarantine_days) if quarantine_days else None
    if quarantine_days is None:
        lines.append(f'  ⚠ objects replaced or pruned within {MINIMUM_DAYS} days are billed for '
                     f'{MINIMUM_DAYS} days: without --quarantine-days they are deleted at once')
    elif quarantine_days < MINIMUM_DAYS:
        lines.append(f'  ⚠ --quarantine-days {quarantine_days} is under {MINIMUM_DAYS}: objects '
                     f'replaced or pruned are billed for {MINIMUM_DAYS} days anyway')
    if priced and copy_bytes < FREE_TIER_GB * 1e9:
        lines.append(f'  ⚠ {gb_text(copy_bytes)} is under {FREE_TIER_GB} GB: Standard\'s free '
                     f'tier covers it and Infrequent Access has none, so Infrequent Access '
                     'costs more')
    return lines
