# Google Drive as a backup destination

**Status:** implemented and verified offline and live on 2026-11-13–14, including the runner, revision-quota measurement and wizard. Daily-limit handling is covered offline and by rclone source inspection; independent-client access isolation and shared-drive destinations remain unmeasured.

**Depends on:** [Google Drive as a backup source](2026-11-12-google-drive-source.md), which is implemented, merged, and verified with the real-account client-reuse check. This plan reuses that plan's `drive_folder_id` helper, its Drive entries in `IDENTITY_KEYS`, and its `erawan drive configure` command. The source measurements already established how folder IDs must be read.

## Original gap analysis — 2026-11-12

Before this implementation, Erawan already accepted any configured rclone remote as a destination, and rclone's `drive` backend can write. At that point, `erawan backup run /data/photos gdrive:photos-2026` passed [`destination_error`](../../bin/locations.py) and would start copying. That route had been built for SFTP, SMB, WebDAV and FTP and had not been run against Drive. The original code audit identified eight gaps:

| # | Drive behaviour | Before implementation | Evidence |
|---|---|---|---|
| D‑1 | A remote name does not say which account or folder it writes to. | The saved destination identity for a Drive remote is only `{"type": "drive"}`. A resumed job would copy, prune and verify against whatever account the remote now signs in to. | [`backup.py:1179`](../../bin/backup.py) |
| D‑2 | One folder can hold several files with the same name. An upload retried after an unclear failure can create one. | Nothing looks for them. rclone then copies, deletes and checks an arbitrary one of the copies. | no duplicate check in [`backup.py`](../../bin/backup.py) |
| D‑3 | Google refuses further uploads once an account passes a daily limit (about 750 GB, from memory; to be confirmed in Phase 0). | No handling. rclone retries the refused uploads, and the run looks stalled. | no `--drive-stop-on-upload-limit` at [`backup.py:2028`](../../bin/backup.py) |
| D‑4 | A delete moves the file to the Drive trash, where it stays for 30 days and counts against quota. | `plan` and `deletions` describe a prune as a deletion. The fidelity probe's test folder also lands in the trash on every run. | [`fidelity.py:239`](../../bin/fidelity.py) |
| D‑5 | Writing needs a token that can write. The full `drive` scope can change every file in the account. | No guided setup and no scope check. The source plan's setup command creates only read-only remotes. | source plan, Phase 2 |
| D‑6 | A Drive account has a storage quota. | No free-space check; the copy fails partway when Drive fills. | no `rclone about` call in `bin/` |
| D‑7 | Drive stores an MD5 for every file. | `--verify-mode auto` picks `content` for every non-S3 remote, so the whole backup is downloaded again to verify it. | [`backup.py:1775`](../../bin/backup.py) |
| D‑8 | Drive limits how fast files can be created. | Every remote destination defaults to 16 transfers and 32 checkers. | [`backup.py:382`](../../bin/backup.py) |

At the original planning date, a read-only test remote was configured and source measurements were complete. The write-side fixture subsequently ran as recorded below; D‑3 was not triggered live with the small fixture.

The outcome wanted: a person can back up to a dedicated Drive folder with a token that reaches only that backup, see before starting whether it fits, and have the job wait and resume across Google's daily limit without resending finished files.

## Approach

**Drive goes through rclone**, as in the source plan and for the same reasons. No Drive API client is added.

**Sign-in uses the user's own Google API client**, as for a source (`erawan drive configure`, which accepts `--client-file`). A client shipped inside Erawan, including one limited to the non-sensitive `drive.file` scope for destinations, was considered on 2026‑11‑13 and rejected: Google's daily allowance is per project, content verification reads every upload back as download, and the overage would be billed to the client's owner. See [the comparison](../investigations/2026-11-13-google-sign-in-options.md).

Drive-specific destination behaviour lives in one new module, `bin/drive_dest.py`, which `backup.py` calls at five points: binding, preflight, flag assembly, copy-error classification and verify-mode selection. The copy engine, catalog, exclusions, quarantine and run windows are unchanged.

### Implementation corrections and validation boundary (2026‑11‑13)

- [x] Reuse parent listings for folder IDs; source measurement M‑3 established that `lsjson --stat` does **not** return a folder ID. Check each ancestor as well, so an ambiguous parent cannot silently redirect a job.
- [x] Treat `drive.file` as application-authorized access, not isolation by rclone remote name. Remotes reusing a Google client may share access to app-created files. Do not promise that another remote is invisible solely because its name differs.
- [x] Refuse automatic cleanup of duplicate folders. [rclone dedupe](https://rclone.org/commands/rclone_dedupe/) merges duplicate directories before resolving files, even in skip mode; Erawan must not do this implicitly.
- [x] Classify the installed rclone 1.75.1 response from [its Drive backend source](https://github.com/rclone/rclone/blob/v1.75.1/backend/drive/drive.go#L886-L924): `Received upload limit error` wraps a fatal error. The runner uses exit 7 plus the current invocation's response. `storageQuotaExceeded` is a separate actionable pause, since waiting cannot free storage. Live daily-limit confirmation remains impossible with a small fixture.
- [x] Persist upload backoff in `drive-upload-limit.json`; restarting preserves the deadline. Save confirmed attribute-copy events on an upload-limit stop as on a run-window stop.
- [x] Estimate remaining storage by subtracting matching local/Docker sizes and MD5s. Remote-source estimates stay conservative. Unknown quota is allowed; a failed quota query is not treated as unknown.
- [x] Run write-side measurements on an explicitly approved disposable account/folder. Run on 2026‑11‑13 against Will's own account with an app-files (`drive.file`) remote, at his choice; results are under **Verification**. The new isolated write suite is `tests/test_drive_dest_live.py`; existing source measurements remain in `tests/test_drive_live.py`.
- [x] Measure W‑9 revision quota effects: direct API measurement on 2026-11-14 is recorded in step 5, with limits on what the snapshot establishes.
- [ ] Confirm W‑1 isolation with a separate client/app authorization. The app-files remote listed none of the account's existing files on 2026-11-13 (step 4), but this does not prove isolation between independently authorized clients. Remotes sharing one client are not separate application boundaries.

Live verification ran on 2026‑11‑13 (steps 3 to 12 and 14 under **Verification**). W‑9 (revision quota) was measured by hand on 2026‑11‑14; see step 5. The wizard step passed on 2026‑11‑14. Existing mockups and diagrams remain the interface contract; the corrections above supersede their obsolete `--stat` and remote-isolation assumptions.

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
| `app-files` | `drive.file` | Destinations. The token reaches files and folders created or authorized for the Google application. |
| `full` | `drive` | Destinations inside an existing folder. Asked for by name, never a default. |

`--root-folder-id` is refused with `app-files`, because that token cannot open a folder it did not create.

The wizard's destination menu gains **Google Drive**. With no writable Drive remote it runs the setup with `app-files`. With one, it lists the writable Drive remotes and their access level, asks for the folder, and shows the bound-folder note, the free-space check and the Drive defaults. A `full` remote gets a warning and a default answer of **no**. A read-only remote is refused as a destination everywhere, with the command to create a writable one. A folder that already holds files Erawan did not create gets a warning.

A consequence worth stating: an `app-files` destination should use a separate writable remote from a read-only source. Files authorized to the same client may still be visible to both. A Drive-to-Drive job therefore uses two remotes and passes through this machine.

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
| Read or create the folder and its ID | `rclone mkdir REMOTE:PATH`, then `drive_folder_id` using the parent listing |
| Free space | `rclone about --json REMOTE:` |
| Duplicate listing | `rclone lsjson --recursive --hash --drive-skip-shortcuts REMOTE:PATH` (directories included) |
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

```text
................................................................... [ 13%]
..................................sssssssss....................................................................... [ 37%]
................................................................. [ 51%]
................................................................. [ 64%]
............................................ [ 73%]
...............................ss.....s........................... [ 87%]
.................................... [ 94%]
.........................                                        [100%]
470 passed, 12 skipped, 127 subtests passed in 457.68s (0:07:37)
```

PASS — offline suite, with live-test opt-in variables unset. The existing read-only remote was left untouched; this run did not remove its configuration. No account-backed cases ran.
2. Run the offline tests: `python3 -m pytest -q tests/test_drive_dest.py -v`. They cover the destination folder binding and a changed ID, a repeated destination path causing `duplicates_paused` with exit code 3, the upload-limit stop entering `waiting_for_upload_limit` and resuming without resending finished files, the low-space refusal and its override, `auto` selecting `hash` for a local source and `content` for a remote one, the 4 and 8 parallelism default, and the trash and permanent prune flags.

```text
============================= test session starts ==============================
platform linux -- Python 3.14.4, pytest-9.0.2, pluggy-1.6.0
rootdir: /home/will/erawan-drive-destination
plugins: typeguard-4.4.4
collected 18 items

tests/test_drive_dest.py ..................                              [100%]

============================== 18 passed in 4.14s ==============================
```

PASS — offline tests include actual local-rclone transfer and checksum verification, with the Drive identity/quota and upload-limit responses simulated. This is not a live Drive result.
3. Create a writable remote on the fixture account: `erawan drive configure --name erawan-test-drive-dest --access app-files`, then `rclone config show erawan-test-drive-dest | grep scope`. The scope is `drive.file`.


    ```text
    $ rclone config show gdrive-backup | grep scope
    scope = drive.file
    ```

    **PASS** (2026‑11‑13), with two differences from the step as written. Will created the remote himself and named it `gdrive-backup`; every later step uses that name. The account is Will's real one, at his choice, as in the source plan; the `drive.file` token can reach only files Erawan itself creates, and every write below stayed under `erawan-dest-check`, `erawan-dest-check-stage` or an `erawan-write-fixture-<uuid>` folder.
4. Show the token sees nothing it did not create: `rclone lsf erawan-test-drive-dest: --max-depth 1`. The fixture account's existing files are absent.


    ```text
    $ rclone lsf gdrive-backup: --max-depth 1
    lines=0
    ```

    **PASS** (2026‑11‑13). The account holds Will's own files and the `erawan-fixture` folder that another application created; none is listed.
5. Run the live measurements: `ERAWAN_TEST_DRIVE_DEST_REMOTE=erawan-test-drive-dest python3 -m pytest -q tests/test_drive_live.py -v`. W‑1 to W‑9 each print their observed value and pass, and W‑10 prints the expected exit code and error text with its rclone source reference.


    ```text
    $ ERAWAN_TEST_DRIVE_DEST_REMOTE=gdrive-backup python3 -m pytest -q tests/test_drive_dest_live.py -v -s
    collected 3 items

    tests/test_drive_dest_live.py W-1/W-2/W-6: folder ID, upload, listing and checksum check passed
    W-8: move within fixture passed; backup-dir is checked separately
    W-5: free bytes reported: 23032413055
    W-2/W-7: recreated folder has a different ID; fixture purge bypasses trash
    .W-3/W-4: three same-name objects; identical-only cleanup trashed one and retained differing content
    .W-8: sibling backup-dir retains prior bytes and current folder holds new bytes
    W-9: current content=4096 bytes; quotaBytesUsed after overwrite= None
    s

    =================== 2 passed, 1 skipped in 120.70s (0:02:00) ===================
    ```

    **FAIL as written: W‑9 is not measured.** `rclone backend query` returns no `quotaBytesUsed`, so whether an overwritten file's old revision counts against quota is still unknown. W‑1 to W‑8 pass. Three differences from the step as written: the write suite is `tests/test_drive_dest_live.py`; W‑10 is recorded under **Implementation corrections** from rclone's source and is not printed by the suite; and the first run failed in the duplicate case. The cause was the test, not Erawan: with rclone 1.75.1 an upload, a server-side copy and `backend copyid` each replace an existing file of the same name, with or without `--no-check-dest`. Only a server-side `moveto` with `--no-check-dest` leaves two files of one name, and the test now makes its duplicates that way.

    W‑9 was then measured by hand on 2026‑11‑14, by asking the Drive API directly with the remote's own token (never printed). A 64&nbsp;MiB file was uploaded to `erawan-write-fixture-w9`, overwritten with different content of the same size, and removed afterwards with the trash bypassed:

    ```text
    file: size 67108864 quotaBytesUsed 67108864 version 2
    revisions: [('67108864', False, '2026-11-14T02:25:21.061Z'), ('67108864', False, '2026-11-14T02:30:42.578Z')]
    rclone about, used: before 75150200202; after first upload 75217309066; after overwrite 75217309066
    ```

    **W‑9 measured: Drive keeps the replaced content as a revision (not marked keep-forever), and it is not charged to the file.** `quotaBytesUsed` equals the current size alone, with two 64&nbsp;MiB revisions present. The account's used figure also did not rise on the overwrite, but that figure lags (it had not fallen straight after the file was deleted, and had about five minutes later), so it is supporting evidence only. Measured once, minutes after the overwrite; whether Google charges revisions later was not observed. The suite still skips W‑9, because rclone exposes no per-file quota. The plan preview's wording, "retained revisions can consume storage", is left as it is: it errs on the cautious side.
6. Preview a small local job: `erawan backup plan tests/fixtures erawan-test-drive-dest:erawan-dest-check`. The summary shows Drive free space, the daily limit line, the trash line, `4 transfers, 8 checkers` and checksum verification.


    ```text
    $ erawan backup plan tests/fixtures gdrive-backup:erawan-dest-check
    SOURCE	/home/will/erawan/tests/fixtures
    DEST	gdrive-backup:erawan-dest-check
    DRIVE_DELETE	moved to Drive trash
    DRIVE_DEFAULTS	4 transfers, 8 checkers; folder ID bound on first run
    DRIVE_UPLOAD_LIMIT	approximately 750 GiB/day; at least 1 days at that ceiling. Use --daily-cap to budget; uploads wait with 1, 2, 4, 6 hour retry backoff.
    DRIVE_FIDELITY	Run pauses for restore review unless --accept-fidelity-loss is given. Trash and retained revisions can consume storage.
    DRIVE_SPACE	free: 23032413084; conservative copy estimate: 17794
    VERIFICATION_MODE	hash
    COPY_OR_SKIP	3 files	17,794 source bytes
    VERIFY	3 files	17,794 source bytes
    rc=0
    ```

    **PASS** (2026‑11‑13; other rows omitted). The line read "1 days"; it now reads "1 day".
7. Run it: `erawan backup run tests/fixtures erawan-test-drive-dest:erawan-dest-check --job drive-dest-check --accept-fidelity-loss`. It ends verified by checksum, and `rclone lsf -R --files-only erawan-test-drive-dest:erawan-dest-check | wc -l` equals `find tests/fixtures -type f | wc -l`.


    ```text
    [2026-11-13 15:37:37 +07] Batch progress: 3/3 paths processed
    [2026-11-13 15:39:57 +07] final_copy: rclone exited 0
    [2026-11-13 15:40:11 +07] verify_hashes: rclone exited 0
    [2026-11-13 15:40:12 +07] Copy and exclusion pruning complete; verification passed by available hashes and sizes
    rc=0
    remote files: 3
    local files: 3
    ```

    **PASS** (2026‑11‑13).
8. Exclude one copied file in the job's `exclude.txt`, rerun the job, then `erawan backup deletions --job drive-dest-check`. The file is reported as moved to Drive trash, and `rclone lsf --drive-trashed-only -R erawan-test-drive-dest:erawan-dest-check` lists it.


    ```text
    [2026-11-13 15:41:49 +07] Pruning remote copies of 1 excluded catalog paths before next batch
    [2026-11-13 15:42:12 +07] prune_new_exclusions: rclone exited 0
    [2026-11-13 15:45:09 +07] Copy and exclusion pruning complete; verification passed by available hashes and sizes
    rc=0
    $ erawan backup deletions --job drive-dest-check
    Drive prunes: moved to Drive trash
    15:42  quarantine-object-store.log
    $ rclone lsf --drive-trashed-only -R gdrive-backup:erawan-dest-check
    quarantine-object-store.log
    ```

    **PASS** (2026‑11‑13). `quarantine-object-store.log` was the excluded file.
9. Create a duplicate on purpose with `rclone copyto tests/fixtures/quarantine-object-store.log erawan-test-drive-dest:erawan-dest-check/dup.log` run twice with `--no-check-dest`, then `erawan backup run tests/fixtures erawan-test-drive-dest:erawan-dest-check --job drive-dest-check --accept-fidelity-loss; echo "rc=$?"`. It prints the duplicates pause and `rc=3`.


    ```text
    (copyto twice with --no-check-dest, as written)
    dup.log count: 1
    (second copy uploaded to erawan-dest-check-stage/dup.log, then: rclone moveto … erawan-dest-check/dup.log --no-check-dest)
    dup.log count: 2
    [2026-11-13 15:46:39 +07] Drive has 1 repeated paths; run erawan backup duplicates --job NAME. Rename duplicate folders in Drive before continuing.
    rc=3
    ```

    **PASS** (2026‑11‑13) for the pause and `rc=3`. The recipe as written makes no duplicate with rclone 1.75.1 (see step 5), so the second copy was added by a server-side move.
10. Preview and apply the cleanup: `erawan backup duplicates --job drive-dest-check`, then the same with `--cleanup --apply`, then rerun the job. The preview changes nothing, the apply leaves one `dup.log`, and the rerun completes.


    ```text
    $ erawan backup duplicates --job drive-dest-check
    2 copies: 'dup.log'
      ID 1cj7mjdZH8c6bPuWa8VmOJagbBOcUDzuo  1567 bytes  2026-11-12T08:15:09.104Z
      ID 1eXggClD29d5LV8pPTMv-1PHxkULYSTiL  1567 bytes  2026-11-12T08:15:09.104Z
    Cleanup: identical copies; differing copies: leave alone.
    Removed copies: moved to Drive trash
    Preview only. Add --cleanup --apply to remove reviewed copies.
    rc=0; dup.log count: 2
    $ erawan backup duplicates --job drive-dest-check --cleanup --apply
    [2026-11-13 15:47:49 +07] Drive duplicate cleanup: mode skip; --drive-use-trash=true
    rc=0; dup.log count: 1
    (rerun)
    [2026-11-13 15:51:58 +07] Copy and exclusion pruning complete; verification passed by available hashes and sizes
    rc=0
    ```

    **PASS** (2026‑11‑13).
11. Delete and recreate the destination folder with `rclone purge` and `rclone mkdir`, then `erawan backup run tests/fixtures erawan-test-drive-dest:erawan-dest-check --job drive-dest-check --accept-fidelity-loss; echo "rc=$?"`. It stops with `Destination Drive folder changed`, prints both IDs and copies nothing.


    ```text
    erawan backup run: error: Destination Drive folder changed: saved 1gmluPbhT0pQCKpc09KmFinuhBEP5I20R; current 1HnhGr2zhPSyekapemUuCABSvjV5s3z6o
    rc=2
    files after: 0
    ```

    **PASS** (2026‑11‑13).
12. Refuse a read-only remote: `erawan backup plan tests/fixtures erawan-test-drive:erawan-dest-check; echo "rc=$?"`. It names the scope, prints the configure command, and the exit code is not 0.


    ```text
    erawan backup plan: error: Drive scope drive.readonly cannot write backups. Create a writable remote: erawan drive configure --name erawan-test-drive-backup --access app-files
    rc=2
    ```

    **PASS** (2026‑11‑13).
13. Open the wizard, `erawan wizard`, choose **Google Drive** as the destination and the test remote. The printed `plan` and `run` commands match steps 6 and 7.


    ```text
    ✓ Remote listing works: gdrive-backup:
    ⚠ The destination does not exist yet; creation permission is untested.
    Run optional write probe? (y/N) [no]:
    Erawan wizard · 8/8 · Review and print command
    Source          /home/will/erawan/tests/fixtures
    Destination     gdrive-backup:erawan-dest-check
    Job             drive-dest-wizard
    Exclusions      /home/will/drive-dest-wizard.exclude
    State           /home/will/.local/state/erawan/drive-dest-wizard
    Verification    hash (auto)
    ✓ Ready to run after the read-only endpoint check.
    # Read-only action preview
    ./bin/erawan backup plan --source /home/will/erawan/tests/fixtures --dest gdrive-backup:erawan-dest-check --exclude-file /home/will/drive-dest-wizard.exclude
    # Run command
    ./bin/erawan backup run --job drive-dest-wizard \
      --source /home/will/erawan/tests/fixtures \
      --dest gdrive-backup:erawan-dest-check \
      --exclude-file /home/will/drive-dest-wizard.exclude
    ```

    **PASS** (2026‑11‑14), transcribed from Will's screenshot of his own run. The commands name the same source and destination as steps 6 and 7; they differ in the `--source`/`--dest` form, the wizard's own job name and `--exclude-file`, and the run command leaves out `--accept-fidelity-loss`, as the wizard explains above it. The printed `plan` command was then run and exited 0 with the same Drive lines as step 6. It first failed with `Several jobs use this source and destination; pass --job NAME`, because the two job states left by steps 7 and 14 named the same pair; they were removed. The recorded preview carried no `--job`, so it failed whenever an earlier job shared its source and destination; that defect was fixed on 2026-11-14 by carrying the job selector in the preview (see the completed wizard-plan-preview entry in `TODO.md`).
14. Remove the fixture folder permanently: `rclone purge --drive-use-trash=false erawan-test-drive-dest:erawan-dest-check`, then `rclone lsf --drive-trashed-only -R erawan-test-drive-dest: | wc -l` prints 0.


    ```text
    $ rclone purge --drive-use-trash=false gdrive-backup:erawan-dest-check
    rc=0
    trashed lines: 7
    (after rclone delete --rmdirs --drive-trashed-only --drive-use-trash=false on erawan-dest-check, and rmdir on both folders)
    trashed lines: 0
    live: 0
    ```

    **FAIL as written, then cleaned.** The purge left nothing live, but the trash still held 7 entries: the folder that step 11 purged with rclone's default (to trash), with the files trashed in steps 8 and 10, and the empty staging folder from step 9. All were this verification's own; they were deleted permanently by name, and the remote now lists nothing live or trashed. The step's expectation holds only if step 11 purges with `--drive-use-trash=false`.

    Rerun the same day with a fresh job (`drive-dest-check2`) and step 11's purge given `--drive-use-trash=false`:

    ```text
    [2026-11-13 18:34:02 +07] Copy and exclusion pruning complete; verification passed by available hashes and sizes
    rc=0
    (rclone purge --drive-use-trash=false, rclone mkdir, rerun)
    erawan backup run: error: Destination Drive folder changed: saved 1cw1xkNJGFFA4ukMgVGS1o1qaeVowLYOx; current 105t5ewvvrnY8ftOOhYCT2Dt_RdPxQRaY
    rc=2
    files after: 0
    $ rclone purge --drive-use-trash=false gdrive-backup:erawan-dest-check
    rc=0
    trashed: 0
    live: 0
    ```

    **PASS** on the rerun, with that one change to step 11's command.

### Additional CLI and regression checks (2026‑11‑13)

```text
PASS: erawan drive configure --help
PASS: erawan backup run --help
PASS: erawan backup plan --help
PASS: erawan backup duplicates --help
PASS: erawan wizard --help
PASS: erawan backup status --help
PASS: erawan backup partials --help
```

Final focused regression command: `python3 -m pytest -q tests/test_drive_dest.py tests/test_backup.py tests/test_wizard.py tests/test_endpoint_defaults.py`.

```text
.................................................................. [ 77%]
...................                                           [100%]
85 passed, 17 subtests passed in 23.73s
```

PASS — the subsequent Drive-only run above also includes the final log-classification check. The opt-in write suite was collected separately and reported three skipped cases because `ERAWAN_TEST_DRIVE_DEST_REMOTE` is unset. W‑1 access isolation, W‑8 sibling backup-dir behavior and W‑9 revision accounting remain live measurement gaps, not assumed passes.

Opt-in write-suite collection: `python3 -m pytest -q tests/test_drive_dest_live.py`.

```text
sss                                                                      [100%]
3 skipped in 0.05s
```

EXPECTED SKIP — no writable-account authorization was supplied. The UUID fixture tests include sibling `--backup-dir` and revision quota observation; these have been authored, not run against Google. Repository visibility was not changed.
