"""Dated storage and request prices for estimating what quarantine holds.

Prices verified 2026-10-17 against https://developers.cloudflare.com/r2/pricing/
and the AWS S3 price list for us-east-2 (published 2026-10-15). 1 GB is 10^9
bytes, a GB-month is GB x days / 30, and no free tier is applied. A backend
not in this table is unpriced, which says nothing about whether it is dear.
"""

from __future__ import annotations

import math


PRICES_DATED = '2026-10-17'
# rclone's default --s3-copy-cutoff: a larger object is server-side copied in
# parts of this size, one Class A (COPY) request per part.
COPY_CUTOFF = int(4.656 * 2 ** 30)

TABLE = {
    'r2': {'label': 'Cloudflare R2 Standard', 'storage': 0.015,
           'request': 4.50 / 1_000_000, 'request_text': '$4.50 per million',
           'deletes': 'free',
           'note': 'Ignores the free tier (10 GB-month and 1 million Class A requests a month).'},
    's3-us-east-2': {'label': 'AWS S3 Standard us-east-2', 'storage': 0.023,
                     'request': 0.005 / 1_000, 'request_text': '$0.005 per 1,000',
                     'deletes': 'no separate price',
                     'note': 'Storage priced at the first-50 TB tier.'},
}


def backend_key(kind, metadata):
    """The price-table key for a destination, or None when it is unpriced.

    Only R2 and AWS S3 in us-east-2 are priced; another AWS region is never
    given the us-east-2 price.
    """
    if kind != 's3':
        return None
    provider = (metadata.get('provider') or '').lower()
    if provider == 'cloudflare':
        return 'r2'
    if provider == 'aws' and (metadata.get('region') or '').lower() == 'us-east-2':
        return 's3-us-east-2'
    return None


def copy_requests(sizes):
    """Server-side copy requests: one per object, one per part above the cutoff."""
    return sum(max(1, math.ceil(size / COPY_CUTOFF)) if size > COPY_CUTOFF else 1
               for size in sizes)


def estimate(byte_count, requests, days, key):
    """Unrounded storage, request and total dollars for holding BYTE_COUNT."""
    price = TABLE[key]
    gb_months = byte_count / 1e9 * days / 30
    storage = gb_months * price['storage']
    request_cost = requests * price['request']
    return {'gb_months': gb_months, 'storage': storage, 'requests': request_cost,
            'total': storage + request_cost}


def dollars(value):
    return f'${value:,.2f}'
