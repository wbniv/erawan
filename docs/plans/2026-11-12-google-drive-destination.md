# Google Drive as a backup destination

**Status:** plan, not started (2026‑11‑12). Nothing in `bin/` has changed for this plan.

**Depends on:** [Google Drive as a backup source](2026-11-12-google-drive-source.md), which is implemented and merged but not yet verified against a real Drive. This plan reuses that plan's `drive_folder_id` helper, its Drive entries in `IDENTITY_KEYS`, and its `erawan drive configure` command. Start this one after that plan's Phase 0 measurements pass.

## Context

Erawan already accepts any configured rclone remote as a destination, and rclone's `drive` backend can write. So `erawan backup run /data/photos gdrive:photos-2026` passes [`destination_error`](../../bin/locations.py) today and would start copying. That route was built for SFTP, SMB, WebDAV and FTP and has never been run against Drive. Reading the code shows eight gaps:

| # | Drive behaviour | What Erawan does today | Evidence |
|---|---|---|---|
| D‑1 | A remote name does not say which account or folder it writes to. | The saved destination identity for a Drive remote is only `{"type": "drive"}`. A resumed job would copy, prune and verify against whatever account the remote now signs in to. | [`backup.py:1179`](../../bin/backup.py) |
| D‑2 | One folder can hold several files with the same name. An upload retried after an unclear failure can create one. | Nothing looks for them. rclone then copies, deletes and checks an arbitrary one of the copies. | no duplicate check in [`backup.py`](../../bin/backup.py) |
| D‑3 | Google refuses further uploads once an account passes a daily limit (about 750 GB, from memory; to be confirmed in Phase 0). | No handling. rclone retries the refused uploads, and the run looks stalled. | no `--drive-stop-on-upload-limit` at [`backup.py:2028`](../../bin/backup.py) |
| D‑4 | A delete moves the file to the Drive trash, where it stays for 30 days and counts against quota. | `plan` and `deletions` describe a prune as a deletion. The fidelity probe's test folder also lands in the trash on every run. | [`fidelity.py:239`](../../bin/fidelity.py) |
| D‑5 | Writing needs a token that can write. The full `drive` scope can change every file in the account. | No guided setup and no scope check. The source plan's setup command creates only read-only remotes. | source plan, Phase 2 |
| D‑6 | A Drive account has a storage quota. | No free-space check; the copy fails partway when Drive fills. | no `rclone about` call in `bin/` |
| D‑7 | Drive stores an MD5 for every file. | `--verify-mode auto` picks `content` for every non-S3 remote, so the whole backup is downloaded again to verify it. | [`backup.py:1775`](../../bin/backup.py) |
| D‑8 | Drive limits how fast files can be created. | Every remote destination defaults to 16 transfers and 32 checkers. | [`backup.py:382`](../../bin/backup.py) |

No Drive remote is configured on this machine, so the Drive and rclone behaviours above come from documentation and memory, not measurement. Phase 0 measures them first, and D‑3 cannot be fully measured at all (see below).

The outcome wanted: a person can back up to a dedicated Drive folder with a token that reaches only that backup, see before starting whether it fits, and have the job wait and resume across Google's daily limit without resending finished files.

## Approach

**Drive goes through rclone**, as in the source plan and for the same reasons. No Drive API client is added.

**Sign-in uses the user's own Google API client**, as for a source (`erawan drive configure`, which accepts `--client-file`). A client shipped inside Erawan, including one limited to the non-sensitive `drive.file` scope for destinations, was considered on 2026‑11‑13 and rejected: Google's daily allowance is per project, content verification reads every upload back as download, and the overage would be billed to the client's owner. See [the comparison](../investigations/2026-11-13-google-sign-in-options.md).

Drive-specific destination behaviour lives in one new module, `bin/drive_dest.py`, which `backup.py` calls at five points: binding, preflight, flag assembly, copy-error classification and verify-mode selection. The copy engine, catalog, exclusions, quarantine and run windows are unchanged.

### Phase 0: measure rclone against a disposable Drive

Extend `tests/test_drive_live.py` from the source plan with write-side cases. They run only when `ERAWAN_TEST_DRIVE_DEST_REMOTE` names a writable remote on the throwaway account. Every case writes under one uniquely named folder and removes it afterwards with the trash bypassed.

| ID | Question | Design that depends on it |
|---|---|---|
| W‑1 | With a `drive.file` token, can rclone create a folder, upload, list, overwrite, move and delete inside it, and is everything else in the account invisible? | Phase 2 default scope |
| W‑2 | Does `rclone lsjson --stat` give the ID of a folder the job just created, and does deleting and recreating the folder give a new ID? | D‑1 binding |
| W‑3 | How does a duplicated name appear in `rclone lsjson -R`, and what do `copy`, `delete` and `check` do with it? | D‑2 detection and pause |
| W‑4 | Does `rclone dedupe --dedupe-mode skip` remove only byte-identical copies, and does it send them to the trash? | D‑2 cleanup command |
| W‑5 | Does `rclone about` report total and free bytes as JSON, and does the trash count as used? | D‑6 preflight |
| W‑6 | Does `rclone check` from a local source compare MD5 without downloading? | D‑7 default |
| W‑7 | Does `rclone purge --drive-use-trash=false` leave nothing in the trash? | D‑4 probe cleanup |
| W‑8 | Does quarantine's `rclone move` and `--backup-dir` into a sibling folder work server-side on Drive? | Quarantine support |
| W‑9 | Does overwriting a file keep the old content as a Drive revision that counts against quota? | D‑4 wording in `plan` |
| W‑10 | What exactly does rclone print and exit with under `--drive-stop-on-upload-limit` when Google refuses an upload? | D‑3 detection |

**W‑10 cannot be triggered in a test** without uploading about 750 GB. Phase 0 takes the exit code and the error text from rclone's Drive backend source for the installed version and records them, with the source reference, as the expected values. The first real job that reaches the limit is the only live confirmation, so the detection also treats any fatal rclone exit whose log names an upload or rate limit as this case, and logs the raw line.

If a measurement contradicts the **Context** table, update this plan before starting Phase 1.

### Phase 1: a Drive destination that is safe to resume

**Bind the folder (D‑1).** On the first run the job creates the destination folder if it is missing, reads its ID with `drive_folder_id`, and saves it as `destination_drive_folder_id` in `job.json`. Every later start compares it and raises `EndpointChanged` with both IDs on a mismatch. A folder that was deleted and recreated counts as changed, because its contents are gone and the saved progress no longer describes it.

**Pause on duplicate names (D‑2).** Before the first copy batch, before each prune pass and before verification, the runner lists the destination folder once and looks for repeated paths. If any exist it sets status `duplicates_paused` and exits with code 3, the same deliberate-pause code as `prune_paused`. A new command, `erawan backup duplicates --job NAME`, lists them. It follows the shape of `backup partials`: preview by default, `--cleanup --apply` to act. Byte-identical copies are reduced to one. Copies that differ are left alone unless `--keep newest` or `--keep oldest` is given. Removed copies go to the Drive trash and are journaled in `events.jsonl`.

**Wait across the daily upload limit (D‑3).** Copies to a Drive destination add `--drive-stop-on-upload-limit`, so rclone stops instead of retrying. The runner recognises that stop, sets status `waiting_for_upload_limit`, and tries again after a backoff of 1 h, then 2 h, then 4 h, capped at 6 h, until a copy succeeds. This is retry backoff, not a guessed readiness delay; success is a copy that completes. `status` shows the next attempt in local time and UTC. Files that finished are not sent again, as with a run window. `plan` states the limit and how many days the job needs at that rate. `--daily-cap` keeps working and is named as the way to stay under the limit by design, with its existing cost of one file at a time.

**Say where deletions go (D‑4).** A new job option, `--drive-delete trash|permanent`, defaults to `trash`. `plan`, `deletions` and `status` say "moved to Drive trash" for prunes under that setting. `permanent` adds `--drive-use-trash=false` to prune and cleanup commands. The fidelity probe always removes its own test folder permanently, since it is disposable by design. Quarantine is unaffected: its moves are not deletions.

**Check space first (D‑6).** `plan` and `run` call `rclone about --json` and compare free bytes with the eligible bytes still to copy. Short space is a refusal in `plan` and a stop before the first copy in `run`, overridable for one run with `--accept-low-space`. If Drive does not report a quota (a shared drive may not), the line reads `unknown` and nothing is refused, matching how the memory check treats an unreadable `MemAvailable`.

**Verify by checksum (D‑7).** For a Drive destination with a local or Docker source, `--verify-mode auto` selects `hash`. Google computes the MD5 from the bytes it stored, so a match proves the stored content without a download. A remote source keeps `content`, as today, because the two remotes may share no checksum type.

**Gentler defaults (D‑8).** `transfer_parallelism` returns 4 transfers and 8 checkers for a Drive destination. `--transfers` and `--checkers` still override.

**Refused options.** `--chunk-size` and `--upload-concurrency` are already refused for non-S3 destinations. `backup partials` reports that Drive keeps no visible partial files. Nothing ever passes `--drive-import-formats`, so an uploaded `.docx` stays a `.docx` and is not converted to a Google Doc.

### Phase 2: guided setup with the narrowest token (D‑5)

Extend the source plan's `erawan drive configure` with `--access`:

| `--access` | rclone scope | Use |
|---|---|---|
| `read-only` (default) | `drive.readonly` | Sources. Unchanged from the source plan. |
| `app-files` | `drive.file` | Destinations. The token reaches only files and folders Erawan created through this remote. |
| `full` | `drive` | Destinations inside an existing folder. Asked for by name, never a default. |

`--root-folder-id` is refused with `app-files`, because that token cannot open a folder it did not create.

The wizard's destination menu gains **Google Drive**. With no writable Drive remote it runs the setup with `app-files`. With one, it lists the writable Drive remotes and their access level, asks for the folder, and shows the bound-folder note, the free-space check and the Drive defaults. A `full` remote gets a warning and a default answer of **no**. A read-only remote is refused as a destination everywhere, with the command to create a writable one. A folder that already holds files Erawan did not create gets a warning.

A consequence worth stating: with `app-files`, the destination remote cannot be the source remote, and cannot see the source's files. A Drive-to-Drive job therefore uses two remotes and passes through this machine.

### Phase 3: fidelity and documentation

The fidelity probe already reports what a destination cannot hold. For Drive that will be mode, owner, extended attributes, ACLs and hard links, with symlinks stored as `.rclonelink` files. No code change is planned beyond the probe's permanent cleanup in Phase 1; `plan` prints one line saying the run will pause for review unless `--accept-fidelity-loss` is given. The user guide gets a **Google Drive details** section beside the R2 and S3 ones, covering setup, the three access levels, the daily limit, the trash, duplicates and restore.

### Critical files

- `bin/drive_dest.py` (new): duplicate listing, upload-limit classification, `about` parsing, flag assembly
- [`bin/backup.py`](../../bin/backup.py): destination binding, the five call sites, `--drive-delete`, `--accept-low-space`, new statuses, `transfer_parallelism`, verify-mode selection
- `bin/drive_duplicates.py` (new), [`bin/erawan`](../../bin/erawan): `backup duplicates` command
- [`bin/configure_drive.py`](../../bin/configure_drive.py): `--access`
- [`bin/wizard.py`](../../bin/wizard.py): destination menu and `choose_remote_destination`
- [`bin/fidelity.py`](../../bin/fidelity.py): permanent probe cleanup on Drive
- [`bin/progress.py`](../../bin/progress.py), [`bin/plan.py`](../../bin/plan.py), [`bin/partials.py`](../../bin/partials.py): new status lines and plan rows
- `tests/test_drive_dest.py` (new, no network), `tests/test_drive_live.py` (write-side cases, opt-in)
- [`README.md`](../../README.md), [`docs/user-guide.md`](../user-guide.md), [`docs/technical-spec.md`](../technical-spec.md), [`man/man1/erawan.1`](../../man/man1/erawan.1)

**Cost:** no infrastructure. The Drive API carries no charge. The fixture uses a free account's 15 GB; a real job uses whatever Google storage plan the destination account has, which this plan does not change.

## Diagrams

How a run to a Drive destination proceeds from the command line:

```mermaid
flowchart TD
    A["erawan backup run SOURCE gdrive-backup:PATH"] --> B{"remote scope<br/>can write?"}
    B -- no --> X1["refuse: read-only remote"]
    B -- yes --> C["create folder if missing<br/>read folder ID"]
    C --> D{"job.json has a<br/>different folder ID?"}
    D -- yes --> X2["EndpointChanged<br/>both IDs shown"]
    D -- "no, or new job" --> E["rclone about<br/>free space check"]
    E -- "short, no override" --> X3["stop before copying"]
    E -- enough --> F["fidelity probe<br/>cleanup bypasses trash"]
    F --> G["list destination<br/>look for duplicate names"]
    G -- found --> P["duplicates_paused<br/>exit code 3"]
    G -- none --> H["rclone copy batch<br/>--drive-stop-on-upload-limit"]
    H -- "upload limit" --> W["waiting_for_upload_limit<br/>backoff 1, 2, 4, 6 h"]
    W --> H
    H -- done --> I["prune excluded paths<br/>to trash or permanent"]
    I --> J["rclone check by MD5"]
    J --> K["complete"]
```

The runner's statuses for a Drive destination. The two new ones are `duplicates_paused` and `waiting_for_upload_limit`:

```mermaid
stateDiagram-v2
    [*] --> preflight
    preflight --> fidelity_paused: attribute loss not accepted
    preflight --> duplicates_paused: repeated names found
    preflight --> copying
    copying --> waiting_for_upload_limit: Google refuses uploads
    waiting_for_upload_limit --> copying: next attempt succeeds
    copying --> waiting_for_window: window closes
    waiting_for_window --> copying: window opens
    copying --> pruning
    pruning --> duplicates_paused: repeated names found
    pruning --> prune_paused: budget exceeded
    pruning --> verifying
    verifying --> duplicates_paused: repeated names found
    verifying --> complete
    duplicates_paused --> [*]: exit 3, rerun after cleanup
    fidelity_paused --> [*]
    prune_paused --> [*]: exit 3
    complete --> [*]
```

Order of calls when the daily limit is reached, and when duplicates are cleaned up:

```mermaid
sequenceDiagram
    actor U as User
    participant E as erawan runner
    participant R as rclone
    participant G as Google Drive
    E->>R: copy --files-from0 --drive-stop-on-upload-limit
    R->>G: upload
    G-->>R: refused, daily upload limit
    R-->>E: fatal exit
    E->>E: status waiting_for_upload_limit, next attempt in 1 h
    E->>R: copy (attempt 1)
    R-->>E: fatal exit again
    E->>E: next attempt in 2 h
    E->>R: copy (attempt 2)
    R->>G: upload
    G-->>R: accepted
    R-->>E: batch done
    E->>R: lsjson -R destination
    R-->>E: listing with a repeated path
    E-->>U: duplicates_paused, exit 3
    U->>E: erawan backup duplicates --job NAME --cleanup --apply
    E->>R: dedupe identical copies
    R->>G: move extra copies to trash
    E->>E: journal removals in events.jsonl
    U->>E: erawan backup run SOURCE DEST (rerun)
```

Commands each step runs:

| Step | Command |
|---|---|
| Create a writable remote | write the section to a private scratch config, then `rclone config update NAME scope drive.file` |
| Read or create the folder and its ID | `rclone mkdir REMOTE:PATH`, then `rclone lsjson --stat REMOTE:PATH` |
| Free space | `rclone about --json REMOTE:` |
| Duplicate listing | `rclone lsjson --recursive --files-only REMOTE:PATH` |
| Copy | existing `rclone copy --files-from0 …` plus `--drive-stop-on-upload-limit` |
| Prune | existing `rclone delete --files-from0 …`, plus `--drive-use-trash=false` when `--drive-delete permanent` |
| Verify | existing `rclone check` without `--download` |
| Clean identical duplicates | `rclone dedupe --dedupe-mode skip REMOTE:PATH` |
| Probe cleanup | `rclone purge --drive-use-trash=false PROBE` |

## Mockups

[![Wizard destination step with the Google Drive route in four states](2026-11-12-google-drive-destination/wizard-drive-destination.png)](2026-11-12-google-drive-destination/wizard-drive-destination.html)

The wizard's destination step: no writable Drive remote yet, a remote limited to Erawan's own files with a folder named and space checked, a full-access remote with too little space, and three refusals. New lines are highlighted. Decision to make here: whether `app-files` is the right default, given that it cannot write into a folder that already exists.
[Open the interactive mockup](2026-11-12-google-drive-destination/wizard-drive-destination.html).

[![Plan, run and status output for a Drive destination in four states](2026-11-12-google-drive-destination/run-drive-destination.png)](2026-11-12-google-drive-destination/run-drive-destination.html)

`plan`, `run`, `status` and the new `backup duplicates` command: a plan for a new job, a job waiting on the daily upload limit, a pause for duplicate names with the cleanup preview and a low-space refusal, and the 80‑column watch view with a changed-folder stop. Decisions to make here: whether the runner should wait in-process on the upload limit or exit, and whether trash is the right default for deletions.
[Open the interactive mockup](2026-11-12-google-drive-destination/run-drive-destination.html).

## Out of scope

- **Shared drives as a destination.** Their quota, trash and `drive.file` behaviour differ from My Drive and are not measured here.
- **Server-side Drive-to-Drive copies.** A job between two Drive remotes passes through this machine; `--server-side-across-configs` is not used.
- **Emptying the Drive trash from Erawan.** `rclone cleanup` empties the whole account's trash, not one folder's, so it stays a manual step.
- **Removing old Drive revisions of overwritten files.** If W‑9 shows they hold quota, that needs its own cleanup design.
- **Conditional writes and version-bound deletes on Drive for `directories consolidate`.** Those exist only for S3 and R2.
- **A service account or workspace-wide delegation.** Sign-in is one person's OAuth token.
- **Raising the upload limit by rotating accounts or tokens.** Not supported and not planned.

## Verification

1. Run the full suite with no Drive remote configured: `python3 -m pytest -q tests`. Every existing test passes and the live Drive cases are reported as skipped.
2. Run the offline tests: `python3 -m pytest -q tests/test_drive_dest.py -v`. They cover the destination folder binding and a changed ID, a repeated destination path causing `duplicates_paused` with exit code 3, the upload-limit stop entering `waiting_for_upload_limit` and resuming without resending finished files, the low-space refusal and its override, `auto` selecting `hash` for a local source and `content` for a remote one, the 4 and 8 parallelism default, and the trash and permanent prune flags.
3. Create a writable remote on the fixture account: `erawan drive configure --name erawan-test-drive-dest --access app-files`, then `rclone config show erawan-test-drive-dest | grep scope`. The scope is `drive.file`.
4. Show the token sees nothing it did not create: `rclone lsf erawan-test-drive-dest: --max-depth 1`. The fixture account's existing files are absent.
5. Run the live measurements: `ERAWAN_TEST_DRIVE_DEST_REMOTE=erawan-test-drive-dest python3 -m pytest -q tests/test_drive_live.py -v`. W‑1 to W‑9 each print their observed value and pass, and W‑10 prints the expected exit code and error text with its rclone source reference.
6. Preview a small local job: `erawan backup plan tests/fixtures erawan-test-drive-dest:erawan-dest-check`. The summary shows Drive free space, the daily limit line, the trash line, `4 transfers, 8 checkers` and checksum verification.
7. Run it: `erawan backup run tests/fixtures erawan-test-drive-dest:erawan-dest-check --job drive-dest-check --accept-fidelity-loss`. It ends verified by checksum, and `rclone lsf -R --files-only erawan-test-drive-dest:erawan-dest-check | wc -l` equals `find tests/fixtures -type f | wc -l`.
8. Exclude one copied file in the job's `exclude.txt`, rerun the job, then `erawan backup deletions --job drive-dest-check`. The file is reported as moved to Drive trash, and `rclone lsf --drive-trashed-only -R erawan-test-drive-dest:erawan-dest-check` lists it.
9. Create a duplicate on purpose with `rclone copyto tests/fixtures/quarantine-object-store.log erawan-test-drive-dest:erawan-dest-check/dup.log` run twice with `--no-check-dest`, then `erawan backup run tests/fixtures erawan-test-drive-dest:erawan-dest-check --job drive-dest-check --accept-fidelity-loss; echo "rc=$?"`. It prints the duplicates pause and `rc=3`.
10. Preview and apply the cleanup: `erawan backup duplicates --job drive-dest-check`, then the same with `--cleanup --apply`, then rerun the job. The preview changes nothing, the apply leaves one `dup.log`, and the rerun completes.
11. Delete and recreate the destination folder with `rclone purge` and `rclone mkdir`, then `erawan backup run tests/fixtures erawan-test-drive-dest:erawan-dest-check --job drive-dest-check --accept-fidelity-loss; echo "rc=$?"`. It stops with `Destination Drive folder changed`, prints both IDs and copies nothing.
12. Refuse a read-only remote: `erawan backup plan tests/fixtures erawan-test-drive:erawan-dest-check; echo "rc=$?"`. It names the scope, prints the configure command, and the exit code is not 0.
13. Open the wizard, `erawan wizard`, choose **Google Drive** as the destination and the test remote. The printed `plan` and `run` commands match steps 6 and 7.
14. Remove the fixture folder permanently: `rclone purge --drive-use-trash=false erawan-test-drive-dest:erawan-dest-check`, then `rclone lsf --drive-trashed-only -R erawan-test-drive-dest: | wc -l` prints 0.
