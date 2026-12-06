# Google Drive destination: live runner verification

Date: 2026‑11‑13. Related [implementation plan](../plans/2026-11-12-google-drive-destination.md).

Will explicitly approved live testing on `gdrive-backup`. This run used only newly generated `erawan-runner-fixture-<uuid>` and `erawan-write-fixture-<uuid>` folders and disposable local files. No existing user files were modified. No account-wide trash cleanup was performed.

This is a verification report, with no new interface or workflow design; no additional mockup is needed.

## End-to-end runner

Command: `PYTHONUNBUFFERED=1 ERAWAN_TEST_DRIVE_DEST_REMOTE=gdrive-backup python3 -m pytest -q -s tests/test_drive_runner_live.py`.

```text
RUNNER: read-only plan succeeded
RUNNER: upload and real checksum verification passed
RUNNER: exclusion prune moved its copy to Drive trash
RUNNER: duplicate pause, non-mutating preview, cleanup and resume passed
RUNNER: recreated destination folder refused before copying
RUNNER: fixture contents and trash removed; root no longer exists
.
1 passed in 414.29s (0:06:54)
```

**PASS.** The test executes the real backup runner, fidelity probe, Google Drive transfers, checksum verification, exclusion pruning, duplicate preview/cleanup, and folder binding. Only the exclusion-edit settling delay is shortened. It checks that duplicate preview makes no changes, that cleanup permits a verified resume, and that a deleted/recreated destination is refused before any file is copied. Its final cleanup permanently removes only this test's contents and trash, then confirms the fixture root is absent.

The test is opt-in through `ERAWAN_TEST_DRIVE_DEST_REMOTE`; ordinary offline test runs skip it. The existing remote remains configured for future backups.

## Backend measurements

Command: `ERAWAN_TEST_DRIVE_DEST_REMOTE=gdrive-backup python3 -m pytest -q -s tests/test_drive_dest_live.py`.

```text
W-1/W-2/W-6: folder ID, upload, listing and checksum check passed
W-8: move within fixture passed; backup-dir is checked separately
W-5: free bytes reported: 23032395261
W-2/W-7: recreated folder has a different ID; fixture purge bypasses trash
.W-3/W-4: three same-name objects; identical-only cleanup trashed one and retained differing content
.W-8: sibling backup-dir retains prior bytes and current folder holds new bytes
W-9: current content=4096 bytes; quotaBytesUsed after overwrite= None
s
2 passed, 1 skipped in 209.64s (0:03:29)
```

**Two cases passed; one skipped its revision-quota assertion.** Upload, listing, overwrite, MD5 check, move, trash, folder recreation, and duplicate cleanup passed. The sibling `--backup-dir` assertions passed before the revision-quota observation was skipped: rclone returned no `quotaBytesUsed`. Revision storage usage was unmeasured in this run; a direct API measurement followed on 2026-11-14 (implementation plan, verification step 5).

This backend run used the staged-move duplicate fixture correction already present in Will's checkout. That pre-existing edit was preserved. The new runner test contains its own staged-move setup and does not depend on that edit: it uploads to separate staging folders, then moves the files to the same destination name with `--no-check-dest`.

## Configuration and refusal checks

Only nonsecret fields were inspected. A temporary local source was used to invoke `backup plan` against the existing read-only source remote; its destination was refused before listing or writing there.

```text
Configured destination scope: drive.file
Token saved: True
Config mode: 0o600
Read-only destination refusal: PASS (exit 2, no destination listing or writes)
```

## Remaining limits

- [x] W‑9: the rclone assertion was skipped in this run, but a direct API measurement on 2026-11-14 recorded two revisions with only the current file size charged in `quotaBytesUsed`. See the [plan, verification step 5](../plans/2026-11-12-google-drive-destination.md); long-term charging was not observed.
- [ ] W‑10: the daily upload limit was not triggered; its retry behavior remains covered by offline simulation and rclone source inspection.
- [x] The interactive wizard was not tested in this run; it passed separately on 2026-11-14, as recorded in plan step 13.
- [ ] Access isolation between independently authorized Google applications remains unmeasured.

## Offline regression

Command: `python3 -m pytest -q tests` (live opt-in variables unset).

```text
................................................................... [ 13%]
.......................................sssssssssss................................................................ [ 37%]
.................................................................................................................................. [ 63%]
............................................ [ 72%]
......................................ss.....s.................... [ 86%]
........................................ [ 94%]
............................                                 [100%]
475 passed, 14 skipped, 127 subtests passed in 1063.30s (0:17:43)
```

**PASS.** CLI help smoke checks also passed for `drive configure`, `backup run`, `backup plan`, `backup duplicates`, and `wizard`.
