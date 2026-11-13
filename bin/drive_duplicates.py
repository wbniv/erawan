#!/usr/bin/env python3
"""Review duplicate Drive paths. Cleanup requires --cleanup --apply."""
import argparse
import json
import sys
import backup
import drive_dest
from locations import destination_error
from quarantine_cli import job_lock


def main():
    parser = argparse.ArgumentParser(prog='erawan backup duplicates', description=__doc__)
    parser.add_argument('--job')
    parser.add_argument('--state-dir', type=backup.Path)
    parser.add_argument('--cleanup', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--keep', choices=('newest', 'oldest'))
    args = parser.parse_args()
    if args.apply and not args.cleanup:
        parser.error('--apply requires --cleanup')
    state = backup.resolve_state_dir(args.state_dir, args.job, auto_select=True)
    try:
        with job_lock(state):
            binding = json.loads((state / 'job.json').read_text())
            dest = binding['destination']
            if not drive_dest.is_drive(dest):
                raise ValueError('This command requires a Drive destination')
            issue = destination_error(dest)
            if issue:
                raise ValueError(issue)
            if binding.get('destination_drive_folder_id') != drive_dest.folder_id(dest):
                raise ValueError('Destination Drive folder changed; cleanup refused')
            before = drive_dest.duplicates(drive_dest.inventory(dest))
            for path, rows in sorted(before.items()):
                print(f'{len(rows)} copies: {path!r}')
                for row in rows:
                    print(f'  ID {row.get("ID")}  {row.get("Size")} bytes  {row.get("ModTime")}')
            if not before:
                print('No duplicate paths.')
                return 0
            if any(row.get('IsDir') for rows in before.values() for row in rows):
                raise ValueError('Duplicate folders must be renamed in Drive; automatic merging is refused')
            mode = args.keep or 'skip'
            print(f'Cleanup: identical copies; differing copies: {args.keep or "leave alone"}.')
            options_path = state / 'options.json'
            options = json.loads(options_path.read_text()) if options_path.exists() else {}
            mode_delete = options.get('drive_delete', 'trash')
            flags = drive_dest.delete_flags(mode_delete)
            print('Removed copies: ' + ('moved to Drive trash' if mode_delete == 'trash'
                                       else 'permanently deleted'))
            if not (args.cleanup and args.apply):
                print('Preview only. Add --cleanup --apply to remove reviewed copies.')
                return 0
            # Recheck identity and snapshot immediately before the mutating command.
            if drive_dest.folder_id(dest) != binding['destination_drive_folder_id'] or \
                    drive_dest.duplicates(drive_dest.inventory(dest)) != before:
                raise ValueError('Drive changed during review; retry the preview')
            backup.log(state, f'Drive duplicate cleanup: mode {mode}; {flags[0]}')
            try:
                drive_dest.run('dedupe', '--dedupe-mode', mode, '--drive-skip-shortcuts', *flags, dest)
            finally:
                after = drive_dest.inventory(dest)
                remaining = {row.get('ID') for row in after}
                for path, rows in before.items():
                    for row in rows:
                        if row.get('ID') and row['ID'] not in remaining:
                            with (state / 'events.jsonl').open('a') as output:
                                output.write(json.dumps({'time': backup.stamp(),
                                    'action': 'drive_duplicate_removed', 'path': path,
                                    'destination': dest, 'drive_id': row['ID'],
                                    'drive_delete': options.get('drive_delete', 'trash')}) + '\n')
            return 0
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    sys.exit(main())
