#!/usr/bin/env python3
"""Compare selected directories and plan or apply a verified keeper-centered merge."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import time

import duplicates
import duplicates_apply
from folder_overlap import FolderError, is_remote, normalize_location, scan
from folder_merge import apply_plan, plan_from_roots, recover_removed_roots
from folder_report import write_report


def human(value: int) -> str:
    amount = float(value)
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if amount < 1024 or unit == 'TiB':
            return f'{amount:,.0f} {unit}' if unit == 'B' else f'{amount:,.1f} {unit}'
        amount /= 1024
    return str(value)


def _save_json(path: Path, value: dict, *, exclusive: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_EXCL if exclusive else os.O_TRUNC)
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        raise FolderError(f'Refusing to overwrite an existing file: {path}') from None
    with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=True, indent=2)
        stream.write('\n')


def _outside_roots(path: Path, roots: list[str], label: str) -> None:
    target = path.expanduser().resolve()
    for root in roots:
        if not is_remote(root) and target.is_relative_to(Path(normalize_location(root))):
            raise FolderError(f'{label} must be outside selected directories: {target}')


def show_compare(report: dict, *, limit: int) -> None:
    print(f'Directory overlap · {len(report["roots"])} locations · read-only')
    for index, (root, coverage) in enumerate(zip(report['roots'], report['coverage'])):
        file_percent = 100 * coverage['covered_files'] / coverage['files'] if coverage['files'] else 100
        byte_percent = 100 * coverage['covered_bytes'] / coverage['bytes'] if coverage['bytes'] else 100
        print(f'{chr(65 + index)}  {root}')
        print(f'   {coverage["files"]:,} files · {human(coverage["bytes"])} · '
              f'verified in another selected root: {file_percent:.1f}% files, '
              f'{byte_percent:.1f}% bytes')
        for pair in coverage['pairwise']:
            fraction = 100 * pair['bytes'] / coverage['bytes'] if coverage['bytes'] else 100
            print(f'   → {chr(65 + pair["root"])}: {fraction:.1f}% bytes')
    if report['nested_roots']:
        print('Nested selections: ' + ', '.join(
            f'{chr(65+i)}/{chr(65+j)}' for i, j in report['nested_roots']))
    counts = {}
    for row in report['rows']:
        counts[row['status']] = counts.get(row['status'], 0) + 1
    print('Relative paths: ' + ', '.join(f'{count:,} {kind}' for kind, count in
                                      sorted(counts.items())))
    if not report['content_matches']:
        print('Cross-path content match pass: skipped; directional coverage may be understated.')
    for row in report['rows'][:limit if limit else None]:
        label = ','.join(chr(65 + index) for index in row['locations'])
        print(f'{row["status"]:17} {label:8} {json.dumps(row["path"], ensure_ascii=True)}')
    if limit and len(report['rows']) > limit:
        print(f'... {len(report["rows"]) - limit:,} more rows; use --limit 0 or --json FILE')
    print('No files or exclusions changed.')


def show_duplicates(report: dict, *, limit: int, show_skipped: bool = False) -> None:
    width = shutil.get_terminal_size((100, 24)).columns if sys.stdout.isatty() else 100
    for line in duplicates.render_text(report, limit=limit, width=max(60, width),
                                       show_skipped=show_skipped):
        print(line)


READ_ONLY_LINES = (
    'Linked files are read-only. A plain cp or an in-place save onto one of them fails with '
    '"Permission denied".',
    'cp -f, git checkout and compilers that write a new file replace the path and end its '
    'sharing; the other copies keep their bytes.')


def _apply_width() -> int:
    return shutil.get_terminal_size((120, 24)).columns if sys.stdout.isatty() else 120


def refusal_lines(report: dict, refused: list, width: int, *, per_reason: int = 3) -> list[str]:
    """Refusals grouped by reason, a few paths each, fitted to the width."""
    by_reason: dict[str, list] = {}
    for item in refused:
        by_reason.setdefault(item.reason, []).append(item)
    order = [reason for reason in duplicates_apply.REASON_ORDER if reason in by_reason]
    order += sorted(set(by_reason) - set(order))
    lines = []
    for reason in order:
        items = by_reason[reason]
        lead = f'   {reason:<29}{len(items):>3}   '
        for position, item in enumerate(items[:per_reason]):
            tail = f'  ({item.detail})' if item.detail else ''
            room = max(10, width - len(lead) - len(tail) - 1)
            path = duplicates.shorten(duplicates.relative_label(report, item.path), room)
            lines.append((lead if position == 0 else ' ' * len(lead)) + path + tail)
        if len(items) > per_reason:
            lines.append(' ' * len(lead) + f'… {len(items) - per_reason:,} more')
    return lines


def _copies(count: int) -> str:
    return f'{count:,} cop{"y" if count == 1 else "ies"}'


def apply_plan_lines(report: dict, plan: dict, report_path: Path, *, dry_run: bool,
                     state=None, width: int = 120) -> list[str]:
    """The preflight screen that --apply --dry-run prints."""
    roots = report['roots']
    written = time.strftime('%Y-%m-%d %H:%M', time.localtime(report_path.expanduser().stat().st_mtime))
    root_text = (f'1 root {duplicates.safe_display(roots[0])}' if len(roots) == 1 else
                 f'{len(roots)} roots')
    lines = [f'Duplicate apply · {"dry run · " if dry_run else ""}report written {written} · '
             f'{root_text}',
             f'Preflight of {plan["marked_groups"]:,} marked '
             f'group{"s" * (plan["marked_groups"] != 1)}, '
             f'{_copies(plan["marked_copies"])}: identities checked against the scan, '
             'rules checked, nothing read in full yet']
    if state is not None:
        lines.append(f'Resumes run {state.run_id}: {_copies(plan["done_copies"])} already '
                     'applied in this run')
    keepers = plan['write_keepers']
    lines.append(f'Will link   {plan["link_copies"]:>5,} copies {human(plan["link_bytes"]):>10}   '
                 'every path stays' +
                 (f'; {keepers:,} shared file{"s become" if keepers != 1 else " becomes"} read-only '
                  '(write bits cleared)' if keepers else ''))
    lines.append(f'Will delete {plan["delete_copies"]:>5,} copies {human(plan["delete_bytes"]):>10}')
    refused = plan['refused']
    lines.append(f'Refused     {len(refused):>5,} copies {human(plan["refused_bytes"]):>10}')
    lines += refusal_lines(report, refused, width)
    extra = []
    if plan['mtime_copies']:
        extra.append(f'   modification time    {plan["mtime_copies"]:>10,} copies take their '
                     "keeper's mtime; a build tool may rebuild them once")
    if keepers:
        extra += [f'   write bits           {keepers:>10,} keeper{"s" * (keepers != 1)} and every path linked to them '
                  'become read-only:',
                  '                                    a plain cp or an in-place save onto them '
                  'fails with "Permission denied";',
                  '                                    cp -f, git checkout and compilers that '
                  'write a new file replace the path and end its sharing']
    if extra:
        lines += ['Also changes', *extra]
    free = plan['free']
    lines += ['Cost',
              f'   reads {human(plan["read_bytes"])} to hash each keeper once and each copy '
              'again just before it changes',
              f'   free space now {human(free)} · about {human(free + plan["link_bytes"] + plan["delete_bytes"])} after, '
              'if nothing else on the disk changes',
              'Undo is available for every change: the journal records each path\'s mode, owner, '
              'mtime and extended attributes.']
    command = shlex.join(['erawan', 'directories', 'duplicates', '--apply', str(report_path)])
    if dry_run:
        lines.append(f'Dry run: nothing was changed.  Apply with:  {command}')
    return lines


class ApplyMeter:
    """A three-line live area on a terminal; silent otherwise."""

    SPIN = '◐◓◑◒'

    def __init__(self, plan: dict):
        self.enabled = sys.stdout.isatty()
        self.plan = plan
        self.started = time.monotonic()
        self.lines = 0
        self.state = {'group': 0, 'groups': 0, 'linked': 0, 'deleted': 0, 'freed': 0, 'now': '',
                      'keeper': ''}
        self.tick = 0

    def __call__(self, kind: str, **values) -> None:
        if kind == 'keeper':
            self.state.update(group=values['group'], groups=values['groups'])
            self.state['now'] = f'now  {values["path"]}  hashing the keeper'
        elif kind == 'keeper-ready':
            self.state['keeper'] = (f'✓ keeper {values["path"]} verified, write bits cleared, '
                                    f'mode {values["mode"]:04o} recorded')
        elif kind == 'copy':
            self.state['now'] = f'now  {values["path"]}  hashing, then link and rename'
        elif kind == 'delete-copy':
            self.state['now'] = f'now  {values["path"]}  hashing, then deleting'
        elif kind == 'deleted':
            self.state.update(deleted=values['deleted'], freed=values['freed'])
        elif kind == 'linked':
            self.state.update(linked=values['linked'], freed=values['freed'])
        elif kind == 'undo-copy':
            self.state['now'] = f'now  {values["path"]}  copying the shared bytes back'
        self.draw()

    def draw(self) -> None:
        if not self.enabled:
            return
        width = shutil.get_terminal_size((120, 24)).columns - 1
        self.tick += 1
        state = self.state
        rows = [f'{self.SPIN[self.tick % 4]}  Applying · group {state["group"]:,} of '
                f'{state["groups"]:,} · {state["linked"] + state["deleted"]:,} of {self.plan["link_copies"] + self.plan.get("delete_copies", 0):,} '
                f'copies · {human(state["freed"])} of {human(self.plan["link_bytes"] + self.plan.get("delete_bytes", 0))} freed · '
                f'{duplicates.duration(time.monotonic() - self.started)}',
                '   ' + state['now'], '   ' + state['keeper']]
        out = ('\x1b[F' * self.lines) + ''.join(
            '\x1b[2K' + duplicates.shorten(row, width) + '\n' for row in rows)
        sys.stdout.write(out)
        sys.stdout.flush()
        self.lines = len(rows)

    def clear(self) -> None:
        if self.enabled and self.lines:
            sys.stdout.write('\x1b[F\x1b[2K' * self.lines)
            sys.stdout.flush()
            self.lines = 0


def show_apply(outcome: dict, report_path: Path, *, width: int = 120) -> list[str]:
    """The summary after --apply: totals, refusals, read-only note, run ID and undo."""
    report = outcome['report']
    run_id = outcome['run_id']
    if outcome['nothing_left']:
        return [f'Duplicate apply · run {run_id}',
                f'Nothing left to do: all {outcome["done"]:,} applied copies are',
                'already recorded as done in this run\'s journal.']
    lines = ['Stopped after the current copy; rerun the same command to resume.'
             if outcome['stopped'] else 'Finished',
             f'Applied: {outcome["linked"]:,} linked · {outcome["deleted"]:,} deleted · '
             f'{len(outcome["refused"]):,} refused · {duplicates.duration(outcome["seconds"])}',
             f'Freed {human(outcome["freed"])} · free space {human(outcome["free_before"])} '
             f'before, {human(outcome["free_after"])} after']
    if outcome['removed_temps']:
        lines.append(f'Resumed run {run_id}: removed {outcome["removed_temps"]:,} temporary '
                     'link names left by the interrupted run')
    if outcome['refused']:
        lines += ['Refused or interrupted (partial changes are recorded in the journal)',
                  *refusal_lines(report, outcome['refused'], width)]
    if outcome['linked']:
        lines += list(READ_ONLY_LINES)
    journal = outcome['journal']
    undo = shlex.join(['erawan', 'directories', 'duplicates', '--undo', journal, '--run', run_id])
    linked_bytes = duplicates_apply.undo_preview(Path(journal), run_id)['needs']
    lines += [f'Run ID   {run_id}', f'Journal  {journal}', f'Undo     {undo}',
              f'         needs {human(linked_bytes)} free; restores separate copies with their '
              'original mode, owner and mtime']
    return lines


def undo_lines(outcome: dict) -> list[str]:
    run_id = outcome['run_id']
    if outcome.get('nothing_left'):
        return [f'Duplicate undo · run {run_id}',
                'Nothing left to restore: every change of this run is already undone.']
    lines = [f'{"✓" if not outcome["errors"] else "✗"} {outcome["restored"]:,} '
             f'cop{"y is a separate file" if outcome["restored"] == 1 else "ies are separate files"}'
             f' again · {human(outcome["bytes"])} in use again · '
             f'{duplicates.duration(outcome["seconds"])}']
    if outcome['restored']:
        lines += [f'✓ modes, owners, mtimes and extended attributes restored on '
                  f'{_copies(outcome["restored"])} and {outcome["keepers"]:,} '
                  f'keeper{"s" * (outcome["keepers"] != 1)}',
                  '✓ every restored copy re-hashed: SHA-256 equals the report']
    if outcome['skipped']:
        lines.append(f'  {len(outcome["skipped"]):,} copies were no longer linked to their '
                     'keeper and were left as they are')
    for path, reason in outcome['errors']:
        lines.append(f'✗ not restored: {duplicates.safe_display(path)}: {reason}')
    if outcome['stopped']:
        lines.append('Stopped after the current copy; rerun the same command to finish the undo.')
    elif not outcome['errors']:
        lines.append('  Journal records the undo; a second --undo of this run reports nothing '
                     'left to restore.')
    return lines


def main_apply(args: argparse.Namespace) -> int:
    width = _apply_width()
    if args.undo:
        if args.dry_run:
            preview = duplicates_apply.undo_preview(args.undo, args.run)
            print(f'Duplicate undo · dry run · run {preview["run_id"]} · '
                  f'{preview["copies"]:,} copies, last change first')
            print(f'Free space {human(preview["free"])} · needs {human(preview["needs"])}')
            command = ['erawan', 'directories', 'duplicates', '--undo', str(args.undo),
                       '--run', preview['run_id']]
            print(f'Dry run: nothing was changed.  Undo with:  {shlex.join(command)}')
            return 0
        meter = None

        def on_event(kind, **values):
            nonlocal meter
            if kind == 'undo-start':
                plan = values['plan']
                print(f'Duplicate undo · run {plan["run_id"]} · {plan["copies"]:,} '
                      'copies, last change first')
                print(f'Free space {human(plan["free"])} · needs {human(plan["needs"])}')
                meter = ApplyMeter({'link_copies': plan['copies'], 'link_bytes': plan['needs']})
            elif meter is not None:
                meter(kind, **values)

        outcome = duplicates_apply.undo(args.undo, args.run, on_event=on_event)
        if meter is not None:
            meter.clear()
        for line in undo_lines(outcome):
            print(line)
        return 1 if outcome['errors'] else 130 if outcome['stopped'] else 0
    report, digest = duplicates_apply.load_report(args.apply)
    if args.dry_run:
        journal = (args.journal or duplicates_apply.default_journal_path(report['roots'])).expanduser()
        state = duplicates_apply.find_run(duplicates_apply.read_events(journal), digest)
        plan = duplicates_apply.preflight(report, state)
        for line in apply_plan_lines(report, plan, args.apply, dry_run=True, state=state,
                                     width=width):
            print(line)
        return 0
    meter = None

    def on_event(kind, **values):
        nonlocal meter
        if kind == 'start':
            plan = values['plan']
            print(f'Duplicate apply · run {values["run_id"]} · journal {values["journal"]}')
            print(f'Preflight: {plan["link_copies"]:,} copies will be linked, '
                  f'{plan["delete_copies"]:,} deleted, '
                  f'{len(plan["refused"]):,} refused' +
                  (' (listed at the end)' if plan['refused'] else ''))
            meter = ApplyMeter(plan)
        elif meter is not None:
            meter(kind, **values)

    outcome = duplicates_apply.apply(args.apply, journal_path=args.journal, on_event=on_event)
    if meter is not None:
        meter.clear()
    for line in show_apply(outcome, args.apply, width=width):
        print(line)
    if outcome['stopped']:
        return 130
    return 1 if any(item.reason == 'link failed' for item in outcome['refused']) else 0


def show_merge(plan: dict, *, limit: int) -> None:
    print(f'Consolidate · KEEP {plan["keep"]}')
    for source in plan['sources']:
        counts = source['counts']
        print(f'FROM {source["source"]}: {source["root"]}')
        print(f'   {counts["identical"]:,} already in KEEP · '
              f'{counts["shared"]:,} supplied by another FROM · {counts["new"]:,} new · '
              f'{counts["resolved"]:,} keep-both · '
              f'{counts["directory"]:,} directories · {counts["conflict"]:,} conflicts')
        print(f'   planned copy {human(source["copy_bytes"])} · '
              f'pre-merge verified coverage {source["already_covered_files"]:,}/'
              f'{source["files"]:,} files, {human(source["already_covered_bytes"])}/'
              f'{human(source["bytes"])}')
        if source['low_overlap']:
            print('   ⚠ Low verified overlap with KEEP; review these exact roots.')
    print(f'Total planned copy: {human(plan["copy_bytes"])} · '
          f'{plan["conflicts"]:,} unresolved conflicts')
    if plan['remote_keep_blocker']:
        print('Apply blocked: ' + plan['remote_keep_blocker'])
    elif is_remote(plan['keep']):
        print('KEEP publication: conditional PutObject, 5 GB/file, full SHA-256 read-back.')
    if any(is_remote(root) for root in plan['from']):
        print('Remote FROM removal: versioned AWS S3 objects only, with metadata-loss opt-in.')
    if is_remote(plan['keep']) and any(not is_remote(root) for root in plan['from']):
        print('Local FROM removal into object-store KEEP is unavailable.')
    for action in plan['actions'][:limit if limit else None]:
        print(f'{action["status"]:10} FROM {action["source"]} '
              f'{json.dumps(action["path"], ensure_ascii=True)} → '
              f'{json.dumps(action["target"], ensure_ascii=True)} '
              f'({action["reason"]})')
    if limit and len(plan['actions']) > limit:
        print(f'... {len(plan["actions"]) - limit:,} more actions; use --limit 0 or --json FILE')
    print('Full-content SHA-256 verification is required for every retained source entry.')
    print('No existing KEEP entry will be overwritten. Source removal is off by default.')


def parser_for(mode: str) -> argparse.ArgumentParser:
    if mode == 'report':
        parser = argparse.ArgumentParser(prog='erawan directories report',
                                         description='Generate a historical consolidation outcome report')
        parser.add_argument('--journal', type=Path, required=True,
                            help='journal path printed by directories consolidate --apply')
        parser.add_argument('--run', help='run ID to report (default: latest run)')
        parser.add_argument('--format', choices=('html', 'json'), default='html',
                            help='output format (default: html)')
        parser.add_argument('--output', type=Path,
                            help='new output file outside all selected roots')
        parser.add_argument('--text', action='store_true', help=argparse.SUPPRESS)
        return parser
    if mode == 'duplicates':
        parser = argparse.ArgumentParser(
            prog='erawan directories duplicates',
            description='Read-only scan for identical files under one or more local roots; '
                        'only groups verified by complete SHA-256 are reported')
        parser.add_argument('roots', nargs='*', metavar='ROOT',
                            help='local directories to scan; a whole disk is never the default')
        parser.add_argument('--min-size', default='1M', metavar='SIZE',
                            help='ignore files smaller than this, e.g. 64K, 1M, 1G '
                                 '(binary units; default 1M)')
        parser.add_argument('--prefer', action='append', default=[], metavar='PREFIX',
                            help='keep the copy under this path when roots tie; repeat in order')
        parser.add_argument('--show-skipped', action='store_true',
                            help='list unreadable entries and files that changed while hashing')
        parser.add_argument('--progress', type=Path, help=argparse.SUPPRESS)
        parser.add_argument('--apply', type=Path, metavar='REVIEWED.json',
                            help='link or delete copies as marked in a reviewed '
                                 'report; every rule is checked again first')
        parser.add_argument('--undo', type=Path, metavar='JOURNAL',
                            help='restore copies linked or deleted by one run')
        parser.add_argument('--dry-run', action='store_true',
                            help='with --apply or --undo, print the plan and change nothing')
        parser.add_argument('--journal', type=Path, metavar='FILE',
                            help='with --apply, the events journal (default: '
                                 '$XDG_STATE_HOME/erawan/duplicates/<roots digest>/events.jsonl)')
        parser.add_argument('--run', metavar='RUN_ID',
                            help='with --undo, the run to reverse (default: the latest)')
    elif mode == 'compare':
        parser = argparse.ArgumentParser(prog='erawan directories compare',
                                         description='Read-only comparison of two or more directories')
        parser.add_argument('roots', nargs='*', metavar='ROOT',
                            help='local directories or rclone REMOTE:BUCKET/PREFIX locations')
        parser.add_argument('--no-content-matches', action='store_true',
                            help='skip the cross-path hash pass (same-path equality still uses full SHA-256)')
    else:
        parser = argparse.ArgumentParser(prog='erawan directories consolidate',
                                         description='Plan a KEEP/FROM union; apply copies only when requested')
        parser.add_argument('--keep', help='chosen retained local directory or remote prefix')
        parser.add_argument('--from', dest='sources', action='append',
                            metavar='ROOT', help='incoming directory; repeat for each source')
        parser.add_argument('--apply', action='store_true',
                            help='copy missing paths into KEEP and verify complete content')
        parser.add_argument('--delete-sources-after-verify', action='store_true',
                            help='after --apply, remove verified local FROM or exact versioned AWS S3 objects')
        parser.add_argument('--accept-metadata-loss', action='store_true',
                            help='allow source removal when metadata differs after content verification')
        parser.add_argument('--journal', type=Path,
                            help='durable merge journal path (default: named state directory)')
        parser.add_argument('--recover-journal', type=Path,
                            help='recheck retained content and finish interrupted local root or AWS version removal')
        parser.add_argument('--resolution-file', type=Path,
                            help='JSON list of explicit conflict keep-both targets')
    parser.add_argument('--json', type=Path, metavar='FILE',
                        help=('write the pre-apply action plan as JSON' if mode == 'merge' else
                              'write every group and member as a new 0600 JSON file '
                              'outside the roots' if mode == 'duplicates' else
                              'write the read-only comparison as JSON'))
    limit = 10 if mode == 'duplicates' else 30
    parser.add_argument('--limit', type=int, default=limit,
                        help=f'detail rows to print (0 means all; default {limit})')
    parser.add_argument('--text', action='store_true',
                        help='print a report instead of opening the interactive review')
    return parser


def main_duplicates(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    if args.apply and args.undo:
        parser.error('--apply and --undo are separate operations')
    if args.apply or args.undo:
        if args.roots:
            parser.error('--apply and --undo take no ROOT; the report or journal names them')
        if args.json:
            parser.error('--json writes a scan; it does not combine with --apply or --undo')
        if args.run and not args.undo:
            parser.error('--run selects a run to undo; use it with --undo')
        if args.journal and not args.apply:
            parser.error('--journal is for --apply; --undo takes the journal itself')
        try:
            return main_apply(args)
        except (FolderError, OSError, ValueError) as exc:
            print(f'duplicates: {exc}', file=sys.stderr)
            return 1
    if args.dry_run or args.journal or args.run:
        parser.error('--dry-run, --journal and --run need --apply or --undo')
    if not args.roots:
        parser.error('Choose at least one local root; a whole-disk scan is never the default')
    try:
        min_size = duplicates.parse_size(args.min_size)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        roots = duplicates.validate(args.roots)
        if args.json:
            _outside_roots(args.json, roots, 'JSON report')
            if args.json.expanduser().exists() or args.json.expanduser().is_symlink():
                raise FolderError(f'Refusing to overwrite an existing file: {args.json}')
        if (sys.stdin.isatty() and sys.stdout.isatty() and not args.text and
                not args.json and not args.progress):
            from folder_ui import launch_duplicates
            launch_duplicates(roots, args.min_size, args.prefer)
            return 0
        report = duplicates.scan(roots, min_size=min_size, prefer=args.prefer,
                                 progress_path=args.progress)
        if args.json:
            _save_json(args.json.expanduser(), report, exclusive=True)
        show_duplicates(report, limit=args.limit, show_skipped=args.show_skipped)
    except (FolderError, OSError, ValueError) as exc:
        print(f'duplicates: {exc}', file=sys.stderr)
        return 1
    return 0


def main(mode: str, argv: list[str] | None = None) -> int:
    parser = parser_for(mode)
    args = parser.parse_args(argv)
    if mode == 'report':
        try:
            path, report = write_report(args.journal, run_id=args.run,
                                        format=args.format, output=args.output)
        except (FolderError, OSError, ValueError, KeyError, TypeError) as exc:
            print(f'report: {exc}', file=sys.stderr)
            return 1
        print(f'Report: {path}')
        print(f'Status: {report["status"]}')
        print(f'Run ID: {report["run_id"]}')
        return 0
    if args.limit < 0:
        parser.error('--limit must be nonnegative')
    if mode == 'duplicates':
        return main_duplicates(parser, args)
    if mode == 'compare' and not args.roots:
        if (sys.stdin.isatty() and sys.stdout.isatty() and not args.text and
                not args.json and not args.no_content_matches):
            from folder_ui import launch_compare
            launch_compare()
            return 0
        parser.error('Choose two or more roots, or run interactively to select them')
    if mode == 'compare' and len(args.roots) < 2:
        parser.error('Choose at least two roots')
    if mode == 'merge' and args.delete_sources_after_verify and not args.apply:
        parser.error('--delete-sources-after-verify requires --apply')
    if mode == 'merge' and args.accept_metadata_loss and not args.delete_sources_after_verify:
        parser.error('--accept-metadata-loss requires --delete-sources-after-verify')
    if mode == 'merge' and args.recover_journal:
        if args.keep or args.sources or args.apply or args.delete_sources_after_verify:
            parser.error('--recover-journal is a separate recovery operation')
        try:
            outcome = recover_removed_roots(args.recover_journal)
        except (FolderError, OSError, ValueError, KeyError) as exc:
            print(f'merge recovery: {exc}', file=sys.stderr)
            return 1
        print(f'Recovered source-root completion for FROM indexes: {outcome["recovered"]}')
        print(f'Remote source versions completed by FROM index: {outcome["remote_recovered"]}')
        print(f'Journal: {outcome["journal"]}')
        return 0
    if mode == 'merge' and (not args.keep or not args.sources):
        parser.error('Choose --keep and at least one --from root')
    try:
        if mode == 'compare':
            if args.json:
                _outside_roots(args.json, args.roots, 'JSON report')
            if (sys.stdin.isatty() and sys.stdout.isatty() and not args.text and
                    not args.json and not args.no_content_matches):
                from folder_ui import launch_compare
                launch_compare(args.roots)
                return 0
            _, report = scan(args.roots, content_matches=not args.no_content_matches)
            if args.json:
                _save_json(args.json, report)
            show_compare(report, limit=args.limit)
        else:
            roots = [args.keep, *args.sources]
            if args.json:
                _outside_roots(args.json, roots, 'JSON report')
            if args.resolution_file:
                _outside_roots(args.resolution_file, roots, 'Resolution file')
            if args.json and args.journal and args.json.resolve() == args.journal.resolve():
                raise FolderError('JSON report and merge journal must use different files')
            if args.json and args.resolution_file and (
                    args.json.resolve() == args.resolution_file.resolve()):
                raise FolderError('JSON report and resolution file must use different files')
            if (sys.stdin.isatty() and sys.stdout.isatty() and not args.text and
                    not args.apply and not args.json):
                from folder_ui import merge_screen
                import curses
                curses.wrapper(lambda screen: merge_screen(screen, args.keep, args.sources))
                return 0
            resolutions = (json.loads(args.resolution_file.read_text())
                           if args.resolution_file else None)
            inventories, plan = plan_from_roots(args.keep, args.sources, resolutions)
            if args.json:
                _save_json(args.json, plan)
            show_merge(plan, limit=args.limit)
            if args.apply:
                outcome = apply_plan(inventories, plan, journal_path=args.journal,
                                     delete_sources=args.delete_sources_after_verify,
                                     accept_metadata_loss=args.accept_metadata_loss)
                print(f'Applied: {outcome["copied"]} copied, '
                      f'{outcome["verified"]} verified, {outcome["deleted"]} removed')
                print(f'Run ID: {outcome["run_id"]}')
                print(f'Journal: {outcome["journal"]}')
                print('Generate report: ' + shlex.join([
                    'erawan', 'directories', 'report', '--journal', outcome['journal'],
                    '--run', outcome['run_id']]))
                for source, path, reason in outcome['blockers']:
                    print(f'BLOCKED FROM {source} {json.dumps(path)}: {reason}', file=sys.stderr)
                if outcome['blockers']:
                    return 1
            else:
                print('Read-only plan. Add --apply to copy and verify.')
    except (FolderError, OSError, ValueError) as exc:
        print(f'{mode}: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] not in ('compare', 'duplicates', 'merge', 'report'):
        raise SystemExit('Run through erawan directories compare, duplicates, consolidate, '
                         'or report')
    raise SystemExit(main(sys.argv[1], sys.argv[2:]))
