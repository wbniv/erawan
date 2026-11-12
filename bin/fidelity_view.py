#!/usr/bin/env python3
"""Show the last restore preflight for a saved backup job."""

import argparse
import json
from pathlib import Path

from backup import resolve_state_dir


def main():
    parser = argparse.ArgumentParser(prog='erawan backup fidelity')
    parser.add_argument('--job', help='saved job name')
    parser.add_argument('--state-dir', type=Path, help='saved job state directory')
    args = parser.parse_args()
    try:
        state = resolve_state_dir(args.state_dir, args.job, auto_select=True)
        path = state / 'fidelity-report.json'
        report = json.loads(path.read_text())
    except (OSError, ValueError, KeyError) as exc:
        parser.error(f'No saved fidelity report: {exc}')
    print(f'Source: {report["source"]}')
    print(f'Destination: {report["destination"]}')
    observed = report.get('observed', {})
    print(f'Selected files: {observed.get("selected_files", "unknown")}')
    for kind, modes in observed.get('modes', {}).items():
        if modes:
            print(f'{kind.title()} modes: ' + ', '.join(
                f'{mode} × {count}' for mode, count in sorted(modes.items())))
    if observed.get('identities'):
        print('Ownership: ' + ', '.join(
            f'UID {item["uid"]}/GID {item["gid"]} × {item["count"]}'
            for item in observed['identities']))
    for key, count in sorted(observed.get('counts', {}).items()):
        if count:
            example = observed.get('examples', {}).get(key)
            print(f'  {key.replace("_", " ")}: {count}' +
                  (f' (example: {example})' if example else ''))
    print('Restore test:')
    for key, finding in sorted(report.get('restore', {}).items()):
        print(f'  {key.replace("_", " ")}: {finding}')
    if observed.get('unverified_count', len(observed.get('unverified', []))):
        print('Source inspection limits:')
        for finding in observed.get('unverified', []):
            print(f'  {finding}')
    if report.get('blockers'):
        if report.get('accepted'):
            print('Result: accepted for this run')
        elif report.get('probe_error'):
            print('Result: backup paused; resolve the probe or selection error and rerun')
        else:
            print('Result: backup paused; review and rerun with --accept-fidelity-loss')
    else:
        print('Result: preflight passed')
    print(f'Saved report: {path}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
