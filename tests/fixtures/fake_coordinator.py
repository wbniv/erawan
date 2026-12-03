#!/usr/bin/env python3
"""A stand-in for the device coordinator's CLI: ``devices`` with WF_CC_JSON=true.

FAKE_COORDINATOR_DEVICES names a JSON file holding the device records, and
FAKE_COORDINATOR_MODE is ``ok`` (default), ``fail`` (exit 1 with a message) or
``hang`` (never answers; the caller's timeout is the only way out). Every
invocation is appended to FAKE_COORDINATOR_LOG as one JSON line, so tests can
prove Erawan only ever asked for the device list.
"""

import json
import os
import sys
import time


def main():
    argv = sys.argv[1:]
    log = os.environ.get('FAKE_COORDINATOR_LOG')
    if log:
        with open(log, 'a', encoding='utf-8') as stream:
            stream.write(json.dumps({'argv': argv,
                                     'json': os.environ.get('WF_CC_JSON')}) + '\n')
    mode = os.environ.get('FAKE_COORDINATOR_MODE', 'ok')
    if mode == 'hang':
        time.sleep(3600)
    if mode == 'fail':
        print('chromecast: Coordinator connection failed; no direct ADB fallback',
              file=sys.stderr)
        return 1
    if argv != ['devices'] or os.environ.get('WF_CC_JSON') != 'true':
        print('chromecast: Unknown Task operation', file=sys.stderr)
        return 1
    path = os.environ.get('FAKE_COORDINATOR_DEVICES')
    sys.stdout.write(open(path, encoding='utf-8').read() if path else '[]')
    return 0


if __name__ == '__main__':
    sys.exit(main())
