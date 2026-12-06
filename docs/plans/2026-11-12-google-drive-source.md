# Google Drive as a backup source

**Status:** Phases 1 to 3 implemented and merged (2026‑11‑12, merge `6f18ba1`); **not verified against a real Drive**. Phase 0's measurements have not been run, so the code rests on the unmeasured rclone assumptions listed under **Implementation notes**.

## Context

Erawan already accepts any configured rclone remote as a backup source, so `erawan backup run gdrive:Photos r2:bucket/photos` parses today and reaches [`RemoteSource`](../../bin/remote_source.py). It is not safe to rely on, because Google Drive differs from the SFTP, SMB and S3 remotes that route was built and tested against. Reading the code shows five gaps:

| # | Drive behaviour | What Erawan does today | Evidence |
|---|---|---|---|
| G‑1 | Google Docs, Sheets and Slides have no size and no checksum. rclone lists them with `Size: -1` and downloads an export (`.docx`, `.xlsx`, `.pptx`). | The inventory stores `-1` as the size, so byte totals and progress are wrong. The browser stops with `Remote object has no valid size`. | [`remote_source.py:120`](../../bin/remote_source.py), [`size_tree.py:301`](../../bin/size_tree.py) |
| G‑2 | One Drive folder can hold several files with the same name. | The inventory raises `Duplicate path in remote source inventory` on the first one and the job cannot start. | [`remote_source.py:111`](../../bin/remote_source.py) |
| G‑3 | A remote name says nothing about which Google account, shared drive or root folder it points at. | The saved endpoint identity for a Drive remote is only `{"type": "drive"}`, because `IDENTITY_KEYS` holds no Drive field. Signing the same remote name into another account is not detected, and a resumed job would continue against a different Drive. | [`locations.py:15`](../../bin/locations.py), [`backup.py:1168`](../../bin/backup.py) |
| G‑4 | rclone follows Drive shortcuts by default. | Files outside the chosen folder enter the backup, and a file reachable by two shortcuts is copied twice. | no shortcut flag at [`backup.py:2028`](../../bin/backup.py) |
| G‑5 | A Drive token usually carries the full `drive` scope, which can change and delete files. | There is no guided setup. The wizard lists only remotes that already exist and does not look at the scope. | [`wizard.py:585`](../../bin/wizard.py) |

No Drive remote is configured on this machine (`rclone listremotes` prints only `r2:`), so the rclone behaviours in G‑1, G‑2 and G‑4 come from rclone's documentation and have not been measured here. Phase 0 measures them before any code is written.

The outcome wanted: a person can point Erawan at a Drive folder, see exactly what will and will not be copied, and trust that a resumed job is still reading the same folder. Erawan never writes to a remote source, and that stays true.

## Approach

**Drive goes through rclone, like every other remote.** Listing, copying and checking are `rclone lsjson`, `rclone copy` and `rclone check` against a Drive remote, and sign-in is rclone's OAuth flow with the token kept in rclone's config file. Erawan adds no Drive API client. This reuses the copy engine, resume, run windows, caps and quarantine unchanged, and keeps Erawan free of Python dependencies beyond the standard library. The cost is inheriting rclone's Drive behaviour: skipped shortcuts cannot be counted without a second listing, a Google document shows up only as a size of -1, and sign-in errors arrive as rclone's messages. Rejected alternative: a native Drive API client, which would mean a second transfer engine, Google client libraries or hand-written OAuth, and resume and verification re-implemented for one backend.

Add a `GoogleDriveSource` subclass of `RemoteSource`, selected when the source remote's rclone type is `drive`. That value is rclone's own name for its Google Drive backend (`type = drive` in the remote's config), read through `backend_type` in [`locations.py`](../../bin/locations.py) in the same way `s3` is recognised today; it is not a name Erawan chooses. Everything Drive-specific lives there and in one new setup command. The copy engine, catalog, exclusions, quarantine, windows and caps are unchanged.

The work is four phases. Each one is useful alone, and the order lets Phase 0 change the design before code exists.

### Phase 0: measure rclone against a disposable Drive

A new opt-in test, `tests/test_drive_live.py`, runs only when `ERAWAN_TEST_DRIVE_REMOTE` names a remote, in the same way as [`tests/test_sftp_live.py`](../../tests/test_sftp_live.py). It needs a throwaway Google account holding a small fixture folder. **This is the one manual step:** sign in once in a browser. The fixture and its expected listing are described in the test's docstring so the folder can be rebuilt.

It records these facts, and each one names the design decision that depends on it:

| ID | Question | Design that depends on it |
|---|---|---|
| M‑1 | What does `rclone lsjson -R` print for a Google Doc: `Size`, `MimeType`, and the name with or without the export extension? | How G‑1 detects a Google document |
| M‑2 | For two same-named files in one folder, does `lsjson` print two rows with the same `Path`? | How G‑2 finds duplicates |
| M‑3 | Does `rclone lsjson --stat REMOTE:PATH` print the folder's `ID`, including for the remote root? | The G‑3 folder binding |
| M‑4 | Does `--drive-skip-shortcuts` remove shortcuts from both `lsjson` and `copy`? | G‑4 |
| M‑5 | Does `rclone config update NAME scope drive.readonly`, run on a prepared section, complete the browser sign-in, and does a token pasted from `rclone authorize` work when written straight into the config? | Phase 2 setup command |
| M‑6 | Do two exports of one unchanged Google Doc differ byte for byte? | Whether Phase 3 exports can ever be verified |
| M‑7 | With a `drive.readonly` token, does a write attempt (`rclone touch`) fail? | The read-only claim shown to the user |

If a measurement contradicts the table in **Context**, update this plan before starting Phase 1.

### Phase 1: a Drive source that is correct and visible

**Bind the folder (G‑3).** Add `root_folder_id` and `team_drive` to `IDENTITY_KEYS` in [`locations.py`](../../bin/locations.py). Add `drive_folder_id(location)`, which runs `rclone lsjson --stat` and returns the `ID`. `job_binding` in [`backup.py`](../../bin/backup.py) saves it as `source_drive_folder_id` and compares it on every start. A Drive folder ID is unique across Google, so one check catches another account, another shared drive and a moved path. A mismatch raises `EndpointChanged` and prints both IDs. A saved Drive job that lacks the field is refused as a different job. Erawan is unreleased and [`AGENTS.md`](../../AGENTS.md) rules out legacy compatibility, so there is no migration.

**Classify instead of failing (G‑1, G‑2).** `GoogleDriveSource.load_inventory` reads the whole listing and sorts every row into one of three sets:

- a regular file goes into the inventory as now;
- a Google document (`Size` below 0, as M‑1 confirms) is omitted with the reason `google document, not copied`;
- every file whose path occurs more than once is omitted with the reason `duplicate name in folder (N files)`. All copies are omitted, because picking one would be a guess.

Omitted paths are saved beside the inventory as `source-omitted.json` and reported by `plan` as `SKIP_SOURCE` rows with their reason. This reuses the existing "first rule that omits each path" display. They never enter the catalog, so `--files-from0` never names them and rclone never copies them. The job finishes normally and `status` keeps a `Skipped at source` line, so the omission stays visible after the run. Rejected alternative: stopping the job on any duplicate, which makes one stray file in a 200 GB Drive block the whole backup.

**Do not follow shortcuts (G‑4).** `GoogleDriveSource.source_flags()` returns `['--drive-skip-shortcuts']`. The inventory listing, the copy command at [`backup.py:2028`](../../bin/backup.py) and the check at [`backup.py:339`](../../bin/backup.py) all add it. `plan` prints one line saying shortcuts are not followed, since a skipped shortcut cannot be counted without a second full listing.

**Browser (G‑1).** [`size_tree.py`](../../bin/size_tree.py) accepts a negative size only for a Drive location, counts the file as 0 B, shows `no size` on its row and a footer count.

**Verification.** `--verify-mode auto` already selects `content` for every remote source, and that stays. For Drive it means each file is downloaded a second time, so `plan` prints the extra download in bytes and names `--verify-mode hash`, which compares the checksums Drive already holds.

### Phase 2: guided, read-only setup (G‑5)

`erawan drive configure --name gdrive` is a new [`bin/configure_drive.py`](../../bin/configure_drive.py), registered in [`bin/erawan`](../../bin/erawan) next to `r2 configure`. It creates the remote with `scope drive.readonly` and nothing else.

| Option | Effect |
|---|---|
| `--name NAME` | Remote name; refuses a name that already exists |
| `--shared-drive ID` | Sets `team_drive` |
| `--root-folder-id ID` | Limits the remote to one folder |
| `--client-id ID` | Own Google API client; the secret is prompted for with hidden input |
| `--no-browser` | Prints the `rclone authorize` command for another machine and reads the token with hidden input |

It then lists the remote root to prove the token works, and prints the same "saved private rclone configuration" line as the R2 command. If sign-in fails, nothing is left in the rclone config.

The wizard's source step gains a **Google Drive…** entry. With no Drive remote it runs the setup above. With one, it lists the Drive remotes and their scope, shows the bound folder ID, and states that Google documents are listed but not copied, naming `--drive-docs export` as the way to include them. It does not ask (Will, 2026‑11‑12: "seems weird it asks about google docs"); the first implementation did, with the explanation printed after the prompt. A remote with a writable scope gets a warning and a default answer of **no**, with the command for a read-only remote.

### Phase 3: opt-in export of Google documents

`--drive-docs skip|export` is a job option saved in the binding; `skip` is the default. With `export`, Google documents enter the catalog with an unknown size, are copied as `docx`, `xlsx` and `pptx` exports, and stay out of byte totals. They are **not** verified against Drive, because an export is regenerated on each download (M‑6). After the copy Erawan confirms each export exists at the destination with a size above zero, and `run` and `status` report them on their own line as `copied, not verified`. They are never added to the verified count. If M‑6 shows exports are stable, this phase switches to ordinary content verification and the separate line goes away.

### Critical files

- [`bin/remote_source.py`](../../bin/remote_source.py): `GoogleDriveSource`, `source_flags()`, classification, `source-omitted.json`
- [`bin/locations.py`](../../bin/locations.py): identity keys, `drive_folder_id`
- [`bin/backup.py`](../../bin/backup.py): binding, source flags on copy and check, `--drive-docs`, omitted rows in the plan, status fields
- [`bin/wizard.py`](../../bin/wizard.py): `choose_source` Drive route
- [`bin/configure_drive.py`](../../bin/configure_drive.py) (new), [`bin/erawan`](../../bin/erawan): setup command
- [`bin/size_tree.py`](../../bin/size_tree.py), [`bin/progress.py`](../../bin/progress.py): unsized files, `Skipped at source` line
- `tests/test_drive_source.py` (new, no network: patches `json_array_items` and `remote_metadata`), `tests/test_drive_live.py` (new, opt-in)
- [`README.md`](../../README.md), [`docs/user-guide.md`](../user-guide.md), [`docs/technical-spec.md`](../technical-spec.md), [`man/man1/erawan.1`](../../man/man1/erawan.1)

**Cost:** none. No infrastructure is created; the Drive API and Drive downloads carry no charge, and the fixture account is a free one.

## Diagrams

How a Drive source moves from the command line to a finished job:

```mermaid
flowchart TD
    A["erawan backup plan or run<br/>gdrive:PATH DEST"] --> B{"rclone type<br/>is drive?"}
    B -- no --> R["RemoteSource<br/>unchanged"]
    B -- yes --> C["GoogleDriveSource"]
    C --> D["lsjson --stat<br/>read folder ID"]
    D --> E{"job.json has a<br/>different folder ID?"}
    E -- yes --> X["EndpointChanged<br/>run stops, both IDs shown"]
    E -- "no, or new job" --> F["lsjson -R<br/>--drive-skip-shortcuts"]
    F --> G["classify every row"]
    G --> H["source-inventory.json<br/>regular files"]
    G --> I["source-omitted.json<br/>documents and duplicates"]
    H --> J["catalog, batches,<br/>rclone copy --files-from0"]
    I --> K["plan: SKIP_SOURCE rows<br/>status: Skipped at source"]
    J --> L["verify, then complete"]
```

How one listed row is classified, including the `--drive-docs` mode:

```mermaid
flowchart TD
    A["row from lsjson"] --> B{"path occurs<br/>more than once?"}
    B -- yes --> O1["omit: duplicate name<br/>in folder"]
    B -- no --> C{"Size below 0?"}
    C -- no --> F["inventory: regular file<br/>copied and verified"]
    C -- yes --> D{"--drive-docs"}
    D -- skip --> O2["omit: google document,<br/>not copied"]
    D -- export --> E["catalog: size unknown<br/>copied, presence checked,<br/>reported as not verified"]
```

Order of calls for setup, a first run and a resume:

```mermaid
sequenceDiagram
    actor U as User
    participant E as erawan
    participant R as rclone
    participant G as Google Drive
    U->>E: erawan drive configure --name gdrive
    E->>R: config update gdrive scope drive.readonly (scratch config)
    R->>G: browser sign-in
    G-->>R: read-only token
    E->>R: lsf gdrive: --max-depth 1
    R-->>E: listing works
    U->>E: erawan backup run gdrive:Photos DEST
    E->>R: lsjson --stat gdrive:Photos
    R-->>E: folder ID
    E->>E: save source_drive_folder_id in job.json
    E->>R: lsjson -R --drive-skip-shortcuts
    R-->>E: rows
    E->>E: write inventory and omitted list
    E->>R: copy --files-from0, then check
    U->>E: erawan backup run gdrive:Photos DEST (resume)
    E->>R: lsjson --stat gdrive:Photos
    R-->>E: folder ID
    alt same ID
        E->>R: continue copy from saved inventory
    else different ID
        E-->>U: EndpointChanged, nothing copied
    end
```

Commands each step runs:

| Step | Command |
|---|---|
| Create the remote | write the section to a private scratch config, then `rclone config update NAME scope drive.readonly` |
| Sign in without a browser | `rclone authorize "drive" --drive-scope drive.readonly` on another machine |
| Read the folder ID | `rclone lsjson --dirs-only PARENT` and match the folder's row; for the root, the configured ID or `rclone backend query` |
| Inventory | `rclone lsjson --recursive --links --drive-skip-shortcuts REMOTE:PATH` |
| Copy | existing `rclone copy --files-from0 …` plus `--drive-skip-shortcuts` |
| Verify | existing `rclone check` plus `--drive-skip-shortcuts` |

## Mockups

[![Wizard source step with the Google Drive route in four states](2026-11-12-google-drive-source/wizard-drive-source.png)](2026-11-12-google-drive-source/wizard-drive-source.html)

The wizard's source step: no Drive remote yet, a read-only remote with a folder chosen, an existing remote that can write, and the setup command's own-client prompts and error paths. Lines that are new are highlighted. Panels A and D were redrawn on 2026‑11‑12 for the own-client default: A shows the wizard's `own/shared` question and `erawan drive configure` reusing another remote's client; D shows the setup steps when there is no client to reuse, a failed sign-in, and the error without a terminal. Decision to make here: the default of **no** for a writable remote. The Google-documents question was removed from the wizard on 2026‑11‑12; it is a flag only.
[Open the interactive mockup](2026-11-12-google-drive-source/wizard-drive-source.html).

[![Plan, run and status output for a Drive source in four states](2026-11-12-google-drive-source/plan-drive-source.png)](2026-11-12-google-drive-source/plan-drive-source.html)

`plan`, `run`, `status` and the browser: a plan with omitted documents and duplicate names, a run with exports reported apart from verified files, three error cases (folder changed on resume, a folder with nothing to copy, an expired sign-in), and the 80‑column watch view. Decision to make here: whether omitting every copy of a duplicated name is right, or whether the job should refuse to start.
[Open the interactive mockup](2026-11-12-google-drive-source/plan-drive-source.html).

## Implementation notes

Recorded when the work merged on 2026‑11‑12. The full suite on the branch gave `424 passed, 10 skipped, 111 subtests passed`; 7 of the skips are the live Drive tests.

**First live measurements, 2026‑11‑12, rclone 1.75.1.** After a browser sign-in through `erawan drive configure`, these were read from the signed-in account as counts only (no file names were recorded). The fixture folder does not exist yet, so the live test file itself has still not run.

| ID | Result |
|---|---|
| M‑1 | **Confirmed.** Google documents list with `Size` exactly -1 and with the export extension already in the name (`docx`, `xlsx`, `pptx`; a Drawing lists as `svg`). 360 of 3,793 files at depth 2. |
| M‑2 | **Confirmed.** Duplicate names come back as repeated `Path` rows: 29 names across 113 rows. |
| M‑3 | **Contradicted, fixed.** `lsjson --stat` prints no `ID` for a Drive folder or for the root. Each row of a listing does carry one. `drive_folder_id` now reads a folder's ID from its parent's listing, and the root's from `root_folder_id`, `team_drive`, or `rclone backend query` on the root's children. Two folders with the same name in one parent are refused. |
| M‑4 | **Confirmed.** `--drive-skip-shortcuts` removes shortcuts from both the listing and a copy; without it rclone follows them, including to a file outside the chosen folder. |
| M‑5 | **Browser half confirmed.** `rclone config update NAME scope drive.readonly` on the prepared section completed the sign-in and saved the token. |
| M‑6 | **Confirmed.** Two exports of the same unchanged Doc and Sheet differ byte for byte. |
| M‑7 | **Confirmed.** `rclone touch` failed with `insufficientPermissions`, exit code 1, and created nothing. |

**Found during the sign-in:** rclone prints `This remote uses rclone's shared Google Drive client_id, which is being retired and will stop working during 2026`. The default route (no `--client-id`) therefore has a short life. The reason, from rclone's author on 2026‑07‑06: Google told the project it will start charging for API requests made through rclone's built-in client ID, "later in 2026, following 90 days of notice"; rclone is many hundreds of times over the free quota, so it will disable and then remove the shared ID rather than pay ([announcement](https://forum.rclone.org/t/google-drive-and-google-photos-users-action-required/54005/)). Remotes with their own client ID, and service accounts, are unaffected. Making an own Google API client the expected route is designed and built in the section **Own Google API client as the default** at the end of this plan.

**The rest of Phase 0 is still open.** It needs a browser sign-in to a throwaway Google account. The live test `tests/test_drive_live.py` exists and has never run. Each unmeasured assumption is kept in one place:

| Assumption | Where it lives |
|---|---|
| M‑1: a Google document lists with a size below 0 | `GoogleDriveSource.is_document`, `bin/remote_source.py` |
| M‑2: duplicate names come back as repeated `Path` rows | `GoogleDriveSource.admit`, `bin/remote_source.py` |
| M‑3 (measured): folder IDs come from listings and a root query, not `--stat` | `drive_folder_id`, `bin/locations.py` |
| M‑4: `--drive-skip-shortcuts` hides shortcuts from listing, copy and check | `GoogleDriveSource.SKIP_SHORTCUTS` |
| M‑5: `config update NAME scope drive.readonly` on a prepared section completes the browser sign-in | `sign_in_command`, `bin/configure_drive.py` |
| M‑6: two exports of one document differ byte for byte | `EXPORT_NOTE`, `bin/backup.py` |
| M‑7: a `drive.readonly` token cannot write | only in the live test |
| `--drive-export-formats docx,xlsx,pptx` keeps listed names equal to copied names | `GoogleDriveSource.EXPORT_FORMATS` |
| `rclone lsjson --files-from0` works on the destination | `confirm_exports`, `bin/backup.py` |

**Differences from the plan as first written:**

- This plan's verification steps and resume diagram used `erawan backup run --job NAME` alone. The runner rejects that (`Provide SOURCE DEST or both --source and --dest`), so a resume repeats the same `SOURCE DEST`. The steps and diagram now say so.
- `erawan drive configure` signs in against a scratch rclone config and merges the remote into the real one only after a listing works. That is how a failed sign-in leaves nothing behind.
- The shortcut flag is not passed by `directories browse` or the size scan, only by backup jobs. Adding it changed command lines that existing tests pin.
- ~~With `--client-id` or `--no-browser`, the client secret and the token reach rclone as command-line arguments, so other local users can see them while rclone runs.~~ Fixed 2026‑11‑12: the command writes them into its private scratch config and runs `rclone config update NAME scope drive.readonly` to sign in, so no secret is an argument. With a pasted token rclone's sign-in is not run at all, which removes the `config_token` half of M‑5. Measured offline on rclone 1.75.1: `config update` on a section with no token enters the sign-in steps and keeps the section's `client_secret`.
- An exported Google Drawing, or any document with no `docx`, `xlsx` or `pptx` form, is untested.

## Out of scope

- **Drive as a destination.** Writing needs a writable scope, upload quota handling and duplicate-safe uploads; a separate plan.
- **"Shared with me" as a source.** `--drive-shared-with-me` changes the remote's root and has no stable folder ID to bind. Add a shortcut-free copy into My Drive, or use a shared drive.
- **Following shortcuts on request.** Needs a rule for targets outside the chosen folder and for double counting.
- **A smarter `--verify-mode auto` for Drive.** Choosing `hash` automatically needs a per-destination table of shared checksum types; `content` stays the default.
- **Resolving duplicate names.** `rclone dedupe` writes to Drive, which a read-only remote cannot do. Erawan reports them; the owner renames them in Drive.
- **Files Google flags as abusive.** rclone needs `--drive-acknowledge-abuse` to download them; they fail and are reported as copy errors.
- **Drive in `directories compare`, `duplicates` and `consolidate`.** Not tested with a Drive root in this plan.
- **Reacting to Drive download quota errors.** No special pause; they surface as rclone errors and the job resumes later. `--daily-cap` already limits a day's copy.

## Verification

1. Run the full suite with no Drive remote configured: `python3 -m pytest -q tests`. Every existing test passes and the live Drive test is reported as skipped.

    ```
    $ python3 -m pytest -q tests
    428 passed, 10 skipped, 113 subtests passed in 299.08s (0:04:59)
    ```

    **PASS** (2026‑11‑12), with one difference from the step as written: a Drive remote is now configured on this machine, but the live tests still skip because `ERAWAN_TEST_DRIVE_REMOTE` is unset.

2. Run the offline Drive tests: `python3 -m pytest -q tests/test_drive_source.py -v`. They cover a Google document row, a duplicated path, a changed folder ID on resume, the shortcut flag on the inventory, copy and check commands, and a negative size in the browser tree.

    ```
    $ python3 -m pytest -q tests/test_drive_source.py
    57 passed, 14 subtests passed in 34.50s
    ```

    **PASS** (2026‑11‑12). Includes the regression tests added during live verification.

3. Configure a read-only remote for the fixture account: `erawan drive configure --name erawan-test-drive`, then `rclone config show erawan-test-drive | grep scope`. The scope is `drive.readonly`.

    ```
    $ bin/erawan drive configure --name erawan-test-drive
    Opening a browser to sign in to Google (read-only access)…
    NOTICE: Waiting for code...
      ✓ Drive listing works: erawan-test-drive: (read-only)
    $ rclone config show erawan-test-drive | grep scope
    scope = drive.readonly
    ```

    **PASS** (2026‑11‑12). The account is Will's real one, not a throwaway, at his choice. The fixture was created in it through the Google Drive connector.

4. Prove the token cannot write: `rclone touch erawan-test-drive:erawan-write-probe.txt; echo "rc=$?"`. The exit code is not 0 and the file does not exist.

    ```
    $ rclone touch erawan-test-drive:erawan-write-probe.txt; echo "rc=$?"
    Reason: insufficientPermissions, Message: Insufficient Permission
    touch rc=1
    $ rclone lsf erawan-test-drive: --max-depth 1 --files-only | grep -c erawan-write-probe
    0
    ```

    **PASS** (2026‑11‑12).

5. Run the live measurements: `ERAWAN_TEST_DRIVE_REMOTE=erawan-test-drive python3 -m pytest -q tests/test_drive_live.py -v`. M‑1 to M‑7 each print their observed value and pass.

    ```
    $ ERAWAN_TEST_DRIVE_REMOTE=erawan-test-drive python3 -m pytest -q -s tests/test_drive_live.py
    M-1: {'Path': 'Budget.xlsx', 'Name': 'Budget.xlsx', 'Size': -1, 'MimeType': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}
    M-1: {'Path': 'Notes.docx', 'Name': 'Notes.docx', 'Size': -1, 'MimeType': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}
    .M-2: [('dupes/same.txt', 31, '1BghU-…'), ('dupes/same.txt', 11, '1fNKJ…')]
    .M-3 stat keys: ['IsDir', 'MimeType', 'ModTime', 'Name', 'Path', 'Size']
    M-3: {'folder': 33, 'child': 33, 'root': 19}
    .M-4 lsjson: {'default': [], 'skip': []}
    FM-5: listing with a written token exit 0
    .M-6: {'Budget.xlsx': 'differ', 'Notes.docx': 'differ'}
    .M-7: touch exit 1; file present: False
    .
    1 failed, 6 passed
    ```

    **FAIL: M‑4 only.** The fixture has no shortcuts yet; the connector that built it cannot create them, and the read-only token cannot either. M‑1, M‑2, M‑3, M‑5, M‑6 and M‑7 pass. (File IDs shortened here. The M‑7 line is from the rerun after its own check was fixed to pass `--files-only`; the first run misread folder names as the probe file.)

    Rerun after Will added the two shortcuts by hand:

    ```
    $ rclone lsf erawan-test-drive:erawan-fixture/shortcuts
    link-to-hello
    link-to-outside
    $ rclone lsf --drive-skip-shortcuts erawan-test-drive:erawan-fixture/shortcuts
    $ ERAWAN_TEST_DRIVE_REMOTE=erawan-test-drive python3 -m pytest -q -s tests/test_drive_live.py
    .M-4 lsjson: {'default': ['link-to-hello', 'link-to-outside'], 'skip': []}
    M-4 copy: {'default': ['link-to-hello', 'link-to-outside'], 'skip': []}
    7 passed in 106.14s (0:01:46)
    ```

    **PASS** (2026‑11‑12). All seven measurements pass. Without the flag rclone lists and copies both shortcut targets, including the file outside the fixture; with it, neither is listed or copied.

6. Preview the fixture: `erawan backup plan erawan-test-drive:erawan-fixture /tmp/erawan-drive-dest/fixture`. The summary shows the fixture's known counts for `google document, not copied` and `duplicate name in folder`, and no shortcut target appears in the rows.

    ```
    $ bin/erawan backup plan erawan-test-drive:erawan-fixture DEST/fixture
    SOURCE	erawan-test-drive:erawan-fixture (Google Drive, read-only)
    COPY_OR_SKIP	2 files	36 source bytes
    SKIP_SOURCE	4 files	0 source bytes	size unknown for 2
      google document, not copied	2 files	(no size or hash in Drive)
      duplicate name in folder	2 files	(1 names; Drive allows repeats)
    VERIFY	2 files	36 source bytes
    ⚠ content verification reads the source again: about 0.0 MiB more download from Drive. --verify-mode hash compares Drive's checksums.
    Shortcuts are not followed. Trashed files are not listed.
    SIZE_BYTES	ACTION	PATH	REASON
    42	SKIP_SOURCE	dupes/same.txt	duplicate name in folder (2 files)
    24	COPY_OR_SKIP	regular/nested/deep.txt	remote equality unknown
    12	COPY_OR_SKIP	regular/hello.txt	remote equality unknown
    -	SKIP_SOURCE	docs/Budget.xlsx	google document, not copied
    -	SKIP_SOURCE	docs/Notes.docx	google document, not copied
    plan rc=0
    ```

    **PASS** for documents and duplicate names (2026‑11‑12; unrelated header and `VERIFY` rows omitted). The fixture had no shortcuts at that point, so the shortcut part was rerun later:

    ```
    $ bin/erawan backup plan erawan-test-drive:erawan-fixture /dev/shm/erawan-drive-verify/plan-check
    COPY_OR_SKIP	2 files	36 source bytes
    SKIP_SOURCE	4 files	0 source bytes	size unknown for 2
      google document, not copied	2 files	(no size or hash in Drive)
      duplicate name in folder	2 files	(1 names; Drive allows repeats)
    Shortcuts are not followed. Trashed files are not listed.
    SIZE_BYTES	ACTION	PATH	REASON
    42	SKIP_SOURCE	dupes/same.txt	duplicate name in folder (2 files)
    24	VERIFY	regular/nested/deep.txt	after copy or remote equality check
    24	COPY_OR_SKIP	regular/nested/deep.txt	remote equality unknown
    12	VERIFY	regular/hello.txt	after copy or remote equality check
    12	COPY_OR_SKIP	regular/hello.txt	remote equality unknown
    -	SKIP_SOURCE	docs/Budget.xlsx	google document, not copied
    -	SKIP_SOURCE	docs/Notes.docx	google document, not copied
    ```

    **PASS** for shortcuts (2026‑11‑12; header rows omitted). With `shortcuts/link-to-outside` and `shortcuts/link-to-hello` in the fixture, the counts are unchanged and no `shortcuts/` row appears.

7. Run it to a local destination: `erawan backup run erawan-test-drive:erawan-fixture /tmp/erawan-drive-dest/fixture --job drive-fixture`. It ends verified, and `find /tmp/erawan-drive-dest/fixture -type f | wc -l` equals the fixture's regular-file count.

    ```
    $ bin/erawan backup run erawan-test-drive:erawan-fixture /dev/shm/erawan-drive-verify/fixture --state-dir STATE/skip --accept-fidelity-loss
    [2026-11-12 19:29:37 +07] Remote source inventory: 6 objects
    [2026-11-12 19:29:37 +07] Skipped at source: 2 files, google document (2 names)
    [2026-11-12 19:29:37 +07] Skipped at source: 2 files, duplicate name (1 names)
    [2026-11-12 19:44:51 +07] Copy and exclusion pruning complete; verification passed by full content read
    run rc=0
    $ find /dev/shm/erawan-drive-verify/fixture -type f -printf '%s %P\n'
    24 regular/nested/deep.txt
    12 regular/hello.txt
    ```

    **PASS** (2026‑11‑12), on the second attempt. Three things differ from the step as written: `/tmp` is on the root filesystem and is refused as a local destination, so a tmpfs path was used; `--state-dir` replaced `--job`; and a remote source always needs `--accept-fidelity-loss`. The first attempt crashed with a `TimeoutExpired` traceback when Drive took over 30 s to list one folder; that is fixed (see below).

8. Point the same remote name at another folder with `rclone config update erawan-test-drive root_folder_id OTHER_ID`, then `erawan backup run erawan-test-drive:erawan-fixture /tmp/erawan-drive-dest/fixture --job drive-fixture; echo "rc=$?"`. It stops with `Source Drive folder changed`, prints both IDs, and copies nothing. Restore the setting afterwards.

    ```
    $ RCLONE_CONFIG=ALT bin/erawan backup run erawan-test-drive:erawan-fixture /dev/shm/erawan-drive-verify/fixture --state-dir STATE/skip --accept-fidelity-loss; echo "rc=$?"
    erawan backup run: error: Source Drive folder changed; STATE/skip belongs to a different backup job.
      Saved folder ID   1Ka3…
      Current folder ID 1Dm6…  (erawan-test-drive:erawan-fixture)
      The remote now points at another account, shared drive or folder.
      Restore the original sign-in, or create a new job for this one.
    rc=2
    ```

    **PASS** (2026‑11‑12). Done with a temporary copy of the rclone config whose `root_folder_id` pointed at a second folder holding its own `erawan-fixture`, so the real config was never edited. Nothing was copied.

9. Run the fixture with exports: `erawan backup run erawan-test-drive:erawan-fixture /tmp/erawan-drive-dest/export --job drive-export --drive-docs export`, then `erawan backup status --job drive-export`. The exports exist at the destination and status shows them as copied and not verified, outside the verified count.

    ```
    $ bin/erawan backup run erawan-test-drive:erawan-fixture /dev/shm/erawan-drive-verify/export --state-dir STATE/export --drive-docs export --accept-fidelity-loss
    [2026-11-12 19:40:54 +07] Exported documents: 2 copied, 0 failed; not verified against Drive (each export differs byte for byte)
    [2026-11-12 19:41:33 +07] Copy and exclusion pruning complete; verification passed by full content read
    run rc=0
    $ find /dev/shm/erawan-drive-verify/export -type f -printf '%s %P\n'
    5251 docs/Budget.xlsx
    6852 docs/Notes.docx
    24 regular/nested/deep.txt
    12 regular/hello.txt
    $ bin/erawan backup status --state-dir STATE/export
    Exported docs   2 copied · present at destination · unverified
    Phase: Complete
    ```

    **PASS** (2026‑11‑12), on the second attempt. The first attempt copied both exports and then reported them missing; that is fixed (see below).

10. Open the wizard, `erawan wizard`, choose **Google Drive…** and pick the fixture folder. The printed `plan` and `run` commands match steps 6 and 7.

    ```
    ╭─ 🧙 Erawan wizard · 3/8 · Source directory ────────
      Google Drive remotes: erawan-test-drive (read-only)
      Configured source remote [erawan-test-drive]:
      ✓ Readable directory: erawan-test-drive:erawan-fixture
      ✓ Source is a configured remote.
      ✓ Google Drive access is read-only (drive.readonly).
      ✓ Bound to Drive folder ID 1Ka3L…G8s; a different account or
        folder under the same remote name will stop a resumed job.
      Google Docs, Sheets and Slides (skip/export) [skip]:
      Shortcuts are not followed. Trashed files are not listed.
    …
    ╭─ 🧙 Erawan wizard · 8/8 · Review and print command ────────
      Source          erawan-test-drive:erawan-fixture
      Destination     /dev/shm/erawan-drive-verify/wizard
      Job             erawan-fixture
      ✓ Ready to run after the local mount check.
      Print command? (Enter/:retry) [yes]:
      Run from this directory: /home/will/erawan
    # Read-only action preview
    ./bin/erawan backup plan --source erawan-test-drive:erawan-fixture --dest /dev/shm/erawan-drive-verify/wizard --exclude-file /home/will/erawan-fixture.exclude --drive-docs skip
    # Run command
    ./bin/erawan backup run --job erawan-fixture \
      --source erawan-test-drive:erawan-fixture \
      --dest /dev/shm/erawan-drive-verify/wizard \
      --exclude-file /home/will/erawan-fixture.exclude \
      --dest-mount /dev/shm \
      --drive-docs skip
    ```

    **PASS** (2026‑11‑12), transcribed from Will's screenshots of his own run. The commands name the same source as steps 6 and 7 and carry `--drive-docs skip`; they differ in the destination (a tmpfs path, as in step 7) and in the wizard's own `--job`, `--exclude-file` and `--dest-mount`. Two things came out of the walk-through and are fixed: the wizard asked whether to skip or export Google documents (shown above; removed in `1831431`, it now states the default and names `--drive-docs export`), and the selected menu row was unreadable in Konsole (`7b7a1b0`).

11. Check the help smoke tests: `erawan drive configure --help; erawan backup run --help | grep drive-docs`. Both exit 0 and show the new options.

    ```
    $ bin/erawan drive configure --help; echo "rc=$?"
    usage: erawan drive configure [-h] [--name NAME] [--shared-drive ID]
                                  [--root-folder-id ID] [--client-id ID]
                                  [--no-browser] [--config-file CONFIG_FILE]
    rc=0
    $ bin/erawan backup run --help | grep drive-docs
      --drive-docs {skip,export}
    ```

    **PASS** (2026‑11‑12).

### Changed after verification (2026‑11‑12)

- **A remote source no longer pauses for its own missing attributes.** Steps 7 to 9 above needed `--accept-fidelity-loss` because every remote source reported `source_attributes: unverified` and paused. Will ran the wizard's printed command, hit that pause, and asked whether defaults should follow the source type. They now do: the gap is inherent to a remote listing, so it is recorded as `not applicable`, logged as a `Fidelity note`, and the run proceeds. Destination probe findings still pause. Covered by `tests/test_remote_backends.py`; not yet rerun against the real Drive.
- **The two-minute wait before the final copy is now logged.** It is the existing settle period for exclusion-file edits (40 polls of 3 s), not Drive throttling; the log said nothing during it.

### Bugs found by running against a real Drive, all fixed with tests

| Bug | Fix |
|---|---|
| `lsjson --stat` returns no folder ID, so every Drive job stopped at binding | Read the ID from the parent's listing or a root query (`29a1a08`) |
| Exported documents in a subfolder were copied, then reported missing | `confirm_exports` listed the destination without `--recursive` |
| A one-level Drive listing that took over 30 s crashed the run with a traceback | Drive listings get 180 s, and a timeout is reported as a slow or rate-limited remote |
| The live write-probe check reported a file that did not exist | `rclone lsf --include` still lists folders; the check now passes `--files-only` |
| Status said "2 duplicate names" for one name held by two files | Now reads "2 files with a duplicate name" |
| The wizard asked skip or export for Google documents, and explained the choices after the prompt | The question is gone; the wizard states the default and names the flag |
| The wizard sat silent for up to a minute while reading the folder ID | It now prints a line before the Drive call |

**Speed.** With rclone's shared client ID, a six-object job took about four minutes per run, most of it Drive throttling. This is one more reason for the own client, now the default (next section).

## Own Google API client as the default (2026‑11‑12)

**Why.** rclone's author announced on 2026‑07‑06 that Google will start charging for requests made through rclone's shared Drive client ID "later in 2026, following 90 days of notice", so rclone will disable and remove it ([announcement](https://forum.rclone.org/t/google-drive-and-google-photos-users-action-required/54005/)). The shared ID is also throttled hard already (see **Speed** above). Remotes with their own client ID, and service accounts, are unaffected, and one client can serve all of a user's remotes. So the route Erawan expects is the user's own client, made by following [rclone's guide](https://rclone.org/drive/#making-your-own-client-id).

**Decision confirmed (2026‑11‑13).** After Will's live run of the console steps, a client shipped inside Erawan was considered and rejected: Google's daily allowance (1&nbsp;TB of download, 400,000,000 quota units) is per project, so every user would share it and the overage would be billed to the client's owner, which is the position rclone is leaving. The own client stays the only Drive sign-in. See [Google sign-in for Erawan: own client or built-in client](../investigations/2026-11-13-google-sign-in-options.md). Follow-ups from that report, done the same day: the printed steps open with what is needed before starting, offer the **Testing** short path for a user with no website, and accept a shared client's JSON file (`--client-file`); the user guide states the daily allowance.

**Design** (decided; this is what was built):

1. **Own client is the default route.** `erawan drive configure` with no `--client-id`:
    - On a terminal, it says in three lines why an own client is needed, then looks for another `type = drive` remote in the rclone config that has both `client_id` and `client_secret`. If it finds one, it asks `Reuse the Google API client from remote NAME? [yes]`. The secret is copied from one config file to the scratch config, never through argv, and never printed.
    - Otherwise, or if the user declines, it prints the guide link and seven steps, each with the direct console link and the exact names to type (project `erawan-backup`, app **Erawan backup**, audience **External**, the scope to add, **Publish app**, a **Desktop app** client named **Erawan desktop**, copy the ID and secret). The first version only named the stages; Will asked for "more precise instructions (what to name things, eg)" on 2026‑11‑12. The console links follow rclone's guide and Google's current Auth Platform pages and have not yet been checked against a live console. Ctrl‑C or Ctrl‑D at any prompt exits with code 130 and one line, never a traceback, then prompts for the client ID (visible) and the secret (hidden, `getpass`).
    - Without a terminal it exits 2 with a message that names `--client-id` and `--shared-client`.
2. **`--shared-client`** is the explicit opt-out. It keeps rclone's shared ID and warns that it stops working during 2026 and is rate-limited. It cannot be combined with `--client-id`.
3. **`--client-id ID`** works as before: the secret is prompted for with hidden input. Neither the secret nor the token appears in any rclone argv, on every path including reuse and `--reconnect` (regression tests in `tests/test_drive_source.py`).
4. **Existing remotes on the shared client.** `locations.drive_shared_client(NAME)` is true for a Drive remote with no `client_id` and no service account. The wizard's remote list (`gdrive (read-only, shared client)`), its Drive confirmation, and `erawan backup plan` print `NAME uses rclone's shared Google client, which stops working during 2026.` and the fix. None of them blocks. The fix is `erawan drive configure --name NAME --reconnect`: it copies the existing section without its token into a scratch config, sets the new client (reused or prompted), signs in with the section's own scope (rclone's default `drive` when unset), lists the remote, and only then replaces the section in the real config. This is the announcement's manual procedure (set `client_id` and `client_secret`, then `rclone config reconnect NAME:`) done in a scratch config; see the deviation note below.
5. **Wizard.** The Drive setup asks `Google API client (own/shared) [own]`. `own` runs `erawan drive configure` without a client flag, so it reuses or prompts on the same terminal; `shared` adds `--shared-client`.
6. **Consent screen in Testing.** rclone's guide says: "Keeping the application in 'Testing' will work as well, but the limitation is that any grants will expire after a week", and recommends publishing the app instead. The printed steps and the user guide therefore say to publish the app (**In production**), because a remote of an app left in **Testing** needs a new sign-in every 7 days.

**Deviation, on purpose.** `--reconnect` does not run `rclone config reconnect NAME:` against the real config. It reuses the measured scratch sign-in (`config update NAME scope SCOPE` on a section without a token, M‑5), so a cancelled or failed sign-in leaves the old remote working and the real config untouched. Writing the new client into the real section first and then running `config reconnect` would leave a remote whose old token no longer matches its client if the sign-in failed. `config reconnect` also asks "Already have a token - refresh?", which is unmeasured here.

How `erawan drive configure` picks the client:

```mermaid
flowchart TD
    A["erawan drive configure<br/>--name NAME"] --> R{"--reconnect?"}
    R -- yes --> RS{"NAME is a<br/>Drive remote?"}
    RS -- no --> RX["exit 1<br/>no such Drive remote"]
    RS -- yes --> RC["copy its section<br/>without the token"]
    R -- no --> NE{"NAME already<br/>exists?"}
    NE -- yes --> NX["exit 1<br/>choose another name<br/>or add --reconnect"]
    NE -- no --> NC["new section<br/>scope drive.readonly"]
    RC --> C{"client flag?"}
    NC --> C
    C -- "--client-id ID" --> S["prompt for the secret<br/>(hidden)"]
    C -- "--shared-client" --> W["warn: stops working<br/>during 2026"]
    C -- none --> T{"stdin is<br/>a terminal?"}
    T -- no --> TX["exit 2<br/>names --client-id<br/>and --shared-client"]
    T -- yes --> F{"another Drive remote<br/>has client_id and<br/>client_secret?"}
    F -- yes --> Q{"Reuse the client<br/>from remote X?"}
    Q -- yes --> U["copy ID and secret<br/>config to config"]
    Q -- no --> P["print guide link and steps<br/>prompt for ID, then secret"]
    F -- no --> P
    S --> Z["scratch config, mode 0600<br/>sign in, list the root"]
    W --> Z
    U --> Z
    P --> Z
    Z --> OK{"token and<br/>listing?"}
    OK -- no --> ZX["exit 1<br/>real config untouched"]
    OK -- yes --> M["merge the section<br/>into the real config"]
```

### Verification (own client)

1. Run the full suite: `python3 -m pytest -q tests`. Every test passes.

    ```
    $ python3 -m pytest -q tests
    446 passed, 10 skipped, 117 subtests passed in 337.13s (0:05:37)
    ```

    **PASS** (2026‑11‑12), at commit `e775abe`; the 10 skips are the opt-in live tests.

2. Run the offline Drive tests: `python3 -m pytest -q tests/test_drive_source.py`. They cover the terminal prompt and its steps, reuse (accepted, declined, with `--no-browser`), the error without a terminal, `--shared-client` and its warning, mutual exclusion, `--reconnect` (success keeps scope and settings, failure leaves the config unchanged, refusals), the shared-client warning in the wizard and in `plan`, and the wizard's `own/shared` question. Each configure test asserts that no secret or token reaches an rclone argv or the output.

    ```
    $ python3 -m pytest -q tests/test_drive_source.py
    74 passed, 18 subtests passed in 45.79s
    ```

    **PASS** (2026‑11‑12).

3. Check the help: `bin/erawan drive configure --help` lists `--shared-client` (exclusive with `--client-id`) and `--reconnect`.

    ```
    $ bin/erawan drive configure --help | grep -E -- "--shared-client|--reconnect|--client-id"
                                  [--root-folder-id ID] [--client-id ID |
                                  --shared-client] [--reconnect] [--no-browser]
    stops working during 2026 and is heavily rate-limited. Without --client-id the
    create one and prompts for it. --shared-client opts out explicitly.
                            --reconnect is given (default: gdrive)
      --client-id ID        your own Google API client ID; the client secret is
      --shared-client       use rclone's shared client ID, which stops working
      --reconnect           switch the existing Drive remote --name to your own
    rc=0
    ```

    **PASS** (2026‑11‑12).

4. Without a terminal and without a client flag, against an empty scratch config: `bin/erawan drive configure --name gdrive --config-file $SCRATCH/empty.conf < /dev/null`. It exits 2, names both options, and writes nothing.

    ```
    $ bin/erawan drive configure --name gdrive --config-file $SCRATCH/empty.conf < /dev/null; echo "rc=$?"
      ✗ Google Drive needs a Google API client, and there is no terminal to ask for one.
        Pass --client-id ID for your own client (https://rclone.org/drive/#making-your-own-client-id),
        or --shared-client for rclone's shared one, which stops working during 2026.
    rc=2
    $ ls $SCRATCH/empty.conf
    ls: cannot access '$SCRATCH/empty.conf': No such file or directory
    ```

    **PASS** (2026‑11‑12). The command stops before any rclone call.

5. `--shared-client` with `--client-id` is refused: `bin/erawan drive configure --shared-client --client-id x --config-file $SCRATCH/empty.conf`.

    ```
    $ bin/erawan drive configure --shared-client --client-id x --config-file $SCRATCH/empty.conf
    erawan drive configure: error: argument --client-id: not allowed with argument --shared-client
    rc=2
    ```

    **PASS** (2026‑11‑12).

6. Render this plan: `~/python-tui-lib/scripts/md-to-html.sh docs/plans/2026-11-12-google-drive-source.md` prints no `Warning: mermaid.ink render failed`, and the mockup PNG is 1440×900.

    ```
    $ ~/python-tui-lib/scripts/md-to-html.sh docs/plans/2026-11-12-google-drive-source.md
    Style: c-gem
    /home/will/tmp/2026-11-12-google-drive-source.html (3576 KB)
    $ python3 -c "import struct; d=open('docs/plans/2026-11-12-google-drive-source/wizard-drive-source.png','rb').read(24); print(struct.unpack('>II', d[16:24]))"
    (1440, 900)
    ```

    **PASS** (2026‑11‑12): no mermaid warning; the PNG was regenerated with headless Chrome at `--window-size=1440,900`.

7. With a real Google Cloud project: create an own client by following the printed steps, run `erawan drive configure --name erawan-test-own`, and check that `rclone config show erawan-test-own` has `client_id` and `client_secret` and that the remote lists.

    **PASS** (2026‑11‑13): real-account client reuse verified against clean commit `4318ac8ca18aea8e7fcc68d3bd671a6a36a51153`. Used an isolated mode-0600 config containing the existing `erawan-test-drive` client ID/secret, without copying its token. Added `--root-folder-id` for the existing `erawan-fixture` test folder so all listing stayed within test data. Will completed browser consent. No backup, upload, deletion, or real-user-file test was run.

    ```text
    $ ./bin/erawan drive configure --name erawan-test-own --config-file /tmp/erawan-client-reuse-state/rclone.conf --root-folder-id TEST_FIXTURE_ID
    Observed: Reuse the Google API client from remote erawan-test-drive? [yes]
    Answer: yes
    Google authorization callback received.
    Observed: Drive listing works: erawan-test-own: (read-only)
    PASS: configure exited 0; reuse accepted; stored client ID and secret match; fresh access/refresh tokens present; read-only fixture scope; config mode 0600.
    PASS: real-account fixture listing; file count: 8
    ```

    Credential presence and equality were checked in memory rather than printing `rclone config show`, which would expose credentials. Raw authentication output was not retained. The temporary config, tokens, test runner and clean checkout were removed after verification. The regular rclone config gained no test remote.

8. On a remote that still uses the shared client: `erawan drive configure --name NAME --reconnect`, accept the offered client, sign in, and check that the remote keeps its scope and settings and lists. Then confirm that the wizard and `erawan backup plan NAME:PATH DEST` no longer warn.

    Will ran `./bin/erawan drive configure --name erawan-test-drive --reconnect` on 2026‑11‑13 with a client created from the printed steps (no other remote had a client to offer, so the client was entered at the prompt). The browser ended on rclone's "Success! All done. Please go back to rclone." page. Checked afterwards, printing no secret:

    ```
    $ python3 (reads ~/.config/rclone/rclone.conf, section erawan-test-drive; booleans only)
    mode 0o600
    type drive | scope drive.readonly
    own client_id set: True | ends with apps.googleusercontent.com: True
    client_secret set: True
    token present: True | refresh token present: True | expiry 2026-11-13T11:01:26.213554815+07:00
    $ rclone lsf erawan-test-drive:erawan-fixture --files-only -R | wc -l
    8
    rc=0
    $ python3 -c "import locations; print(locations.drive_shared_client('erawan-test-drive'), locations.drive_scope('erawan-test-drive'))"
    drive_shared_client: False | scope: drive.readonly
    $ ./bin/erawan backup plan --job erawan-fixture   (lines without a tab, cut to 110 columns)
    rc=0
    ⚠ content verification reads the source again: about 0.0 MiB more download from Drive. --verify-mode hash comp
    Shortcuts are not followed. Trashed files are not listed.
    Remote copy/skip equality and destination deletion are provisional until rclone checks them.
    shared-client warning lines: 0
    ```

    **PASS** (2026‑11‑13) for the reconnect, the kept scope, the listing and the plan preview. Two parts were not exercised: the "accept the offered client" branch (covered offline by step 3 only), and the wizard, which was not rerun after the reconnect; it prints the same `locations.shared_client_lines` that is now empty for this remote.

    The live console differed from the printed steps in several places; each was corrected in `steps()` and the user guide on 2026‑11‑13: the Internal audience choice, the greyed-out **Publish app** and the Branding fields with **Authorized domains**, the "requires verification" banner, the AI-agent tick box and activation delay on the client form, **Download JSON** (now accepted through `--client-file` and at the prompt), and rclone's "go back to rclone" page. The Branding page needs a public home page and privacy policy on a domain the user controls; Erawan's are [indri.studio/apps/erawan/](https://indri.studio/apps/erawan/) and its [privacy policy](https://indri.studio/apps/erawan/privacy/).

9. Leave a new client's consent screen in **Testing** and check that the remote needs a new sign-in after 7 days.

    **CLOSED — not required for the current setup (2026-12-06).** This was an optional check of Google’s Testing-mode policy, not an observed Erawan defect. The client used in step 8 is recorded as published (**In production**) on 2026-11-13, and both configured Drive remotes use that same client. Both existing refresh grants succeeded when checked directly on 2026-12-06. No authentication repair or new seven-day wait is needed for these working grants.

    Google’s [refresh-token expiration documentation](https://developers.google.com/identity/protocols/oauth2#expiration) confirms the seven-day rule for external clients left in Testing with Drive scopes. Keep that warning in the user guide. **Testing-mode expiry itself was not observed and is not marked PASS.** Reopen this optional experiment only if a real Testing-mode deployment needs it or an expiry/reconnect defect is reported.

### Existing-grant verification — 2026-12-06

Checked the saved grants through a direct HTTPS refresh-token request to `oauth2.googleapis.com/token`, without browser authorization or reconnecting. Client secrets and token values stayed in memory and were not printed. Both remotes were confirmed to share the same own client; its recorded publishing status is Production. The cloud publishing status was not independently rechecked in this run.

```text
Checked at UTC: 2026-12-06T16:26:50.990955+00:00
remote: gdrive-backup
stored access-token expiry: 2026-11-14T10:08:55.501092527+07:00
refresh response: HTTP 200; access token returned; expires_in=3599
scope: https://www.googleapis.com/auth/drive.file

remote: erawan-test-drive
stored access-token expiry: 2026-12-06T21:21:30.711928419+07:00
refresh response: HTTP 200; access token returned; expires_in=3599
scope: https://www.googleapis.com/auth/drive.readonly

No Drive file requests, browser sign-in, consent changes or rclone config writes.
```

**PASS for current grant validity.** The stored access-token expiry is not a refresh-token issuance timestamp, and these results do not establish Testing-mode expiry. Elapsed calendar time was not a reason to postpone checking the existing grants. There is no observed authentication defect to fix; the stale mandatory verification TODO is closed with this scope explicit.

Reviewed the user guide’s Google Drive setup and reconnect instructions: the Testing-mode warning remains correct and is retained. No application code, credentials or user-facing behavior changed.

Closure checks: `python3 -m pytest -q tests -x --tb=short -o faulthandler_timeout=60` — **651 passed, 17 skipped, 188 subtests passed** in 614.53 seconds (exit 0; live opt-ins unset). CLI help smoke checks passed for `erawan`, `drive configure`, `backup run` and `backup plan`; `git diff --check` passed.

## Drive roots in compare, duplicates and consolidate (2026‑12‑06)

Closes the out-of-scope line "Drive in `directories compare`, `duplicates` and `consolidate`". Run on rclone 1.75.1 against `erawan-test-drive:erawan-fixture` (scope `drive.readonly`), and nothing outside it. Every write went to a scratch folder `S=/dev/shm/erawan-drive-roots.3PmARH` with `XDG_STATE_HOME=$S/state`. The local copy of the fixture was made read-only from Drive:

```text
$ rclone copy --drive-skip-shortcuts erawan-test-drive:erawan-fixture $S/local-fixture
NOTICE: dupes/same.txt: Duplicate object found in source - ignoring
copy rc=0
docs/Budget.xlsx 5251 · docs/Notes.docx 6852 · dupes/same.txt 31 · regular/hello.txt 12 · regular/nested/deep.txt 24
```

**Found and fixed** (regression tests `DriveRootTests` in `tests/test_folder_overlap.py`, which fake a read-only Drive `rclone`; live tests `test_directories_*` in `tests/test_drive_live.py`):

1. **Shortcuts were followed.** The directories inventory listed without `--drive-skip-shortcuts`, so `shortcuts/link-to-outside` was a 20-byte file of the root. A content pass or a consolidate would have read `erawan-outside/outside.txt` through it and copied it into KEEP. Measured with a listing-only run, so nothing outside the fixture was read:

    ```text
    $ erawan directories compare --text --no-content-matches erawan-test-drive:erawan-fixture/shortcuts $S/empty-local
    A  erawan-test-drive:erawan-fixture/shortcuts
       2 files · 32 B · verified in another selected root: 0.0% files, 0.0% bytes
    only              A        "link-to-hello"
    only              A        "link-to-outside"
    ```

    Now a Drive root lists with `GoogleDriveSource.SKIP_SHORTCUTS`, like a backup job.
2. **Messages did not name the Drive cause.** Duplicate names gave `Remote returned a repeated path`, Google documents `Remote object has no valid size`, a Drive KEEP `Conditional publication is unavailable for this remote KEEP`. Each now says what it is and what to do.
3. **FROM removal was refused late and with the wrong reason.** `--apply --delete-sources-after-verify` with a Drive FROM copied first, then reported `BLOCKED FROM 1 ".": Conditional publication supports configured AWS S3 or Cloudflare R2 only` (exit 1). Nothing on Drive was asked to change: `_delete_aws_source` stopped in `ConditionalStore` before any rclone write. It is now refused before the journal and any copy.

**Results after the fix** (output trimmed):

1. `directories compare`, Drive against the local copy of the whole fixture.

    ```text
    $ erawan directories compare --text erawan-test-drive:erawan-fixture $S/local-fixture
    compare: Google Drive folder holds several files named 'dupes/same.txt'; rename them in Drive and run again (Erawan never writes to a Drive root)
    rc=1
    ```

    **REFUSED**, correctly: two files share one path, so either could be the one compared. Before the fix: `compare: Remote returned a repeated path: 'dupes/same.txt'`.

2. `directories compare`, Drive against Drive on the same fixture.

    ```text
    $ erawan directories compare --text erawan-test-drive:erawan-fixture erawan-test-drive:erawan-fixture
    compare: The same location was selected more than once
    rc=1
    ```

    **REFUSED**, correctly (unchanged). Two different Drive folders do compare:

    ```text
    $ erawan directories compare --text erawan-test-drive:erawan-fixture/regular erawan-test-drive:erawan-fixture/regular/nested
    Nested selections: A/B
    Relative paths: 4 only
    only              B        "deep.txt"
    only              A        "hello.txt"
    rc=0
    ```

    **PASS**.

3. `directories compare`, a clean Drive folder against its local copy.

    ```text
    $ erawan directories compare --text erawan-test-drive:erawan-fixture/regular $S/local-fixture/regular
    A  erawan-test-drive:erawan-fixture/regular
       2 files · 36 B · verified in another selected root: 100.0% files, 100.0% bytes
    Relative paths: 1 directory, 2 identical
    identical         A,B      "hello.txt"
    identical         A,B      "nested/deep.txt"
    rc=0
    ```

    **PASS**. Drive lists no MD5 unless asked, and compare does not use one: equality is full SHA-256 over `rclone cat`.

4. `directories compare`, Google documents.

    ```text
    $ erawan directories compare --text erawan-test-drive:erawan-fixture/docs $S/local-fixture/docs
    compare: 'Budget.xlsx' is a Google document (Docs, Sheets or Slides): it has no fixed size or checksum, so it cannot be compared or consolidated. Choose a folder without Google documents, or copy it with erawan backup run --drive-docs export
    rc=1
    ```

    **REFUSED**, correctly: an export differs on every download (M‑6). Before the fix: `compare: Remote object has no valid size: 'Budget.xlsx'`.

5. `directories compare`, shortcuts.

    ```text
    $ erawan directories compare --text erawan-test-drive:erawan-fixture/shortcuts $S/local-fixture
    compare: Remote prefix is empty or missing; cannot establish its identity: erawan-test-drive:erawan-fixture/shortcuts
    rc=1
    ```

    **PASS**: both shortcuts are skipped, so a folder of shortcuts only is empty.

6. `directories duplicates` on the Drive fixture.

    ```text
    $ erawan directories duplicates --text erawan-test-drive:erawan-fixture
    duplicates: Remote and Docker roots are not supported by the duplicate scan: erawan-test-drive:erawan-fixture
    rc=1
    ```

    **REFUSED**, correctly (unchanged): the scan is local by design. Repeated Drive paths in a Drive *destination* are `erawan backup duplicates`; repeated names in a Drive source are reported by `backup run` in `source-omitted.json`.

7. `directories consolidate`, Drive FROM with duplicates and documents.

    ```text
    $ erawan directories consolidate --text --keep $S/keep2 --from erawan-test-drive:erawan-fixture
    merge: Google Drive folder holds several files named 'dupes/same.txt'; rename them in Drive and run again (Erawan never writes to a Drive root)
    rc=1
    ```

    **REFUSED**, correctly.

8. `directories consolidate`, clean Drive FROM into a local KEEP: plan, then `--apply`.

    ```text
    $ erawan directories consolidate --text --keep $S/keep2 --from erawan-test-drive:erawan-fixture/regular --apply
    new        FROM 1 "hello.txt" → "hello.txt" (copy into a missing KEEP path)
    directory  FROM 1 "nested" → "nested" (create directory in KEEP)
    new        FROM 1 "nested/deep.txt" → "nested/deep.txt" (copy into a missing KEEP path)
    Applied: 2 copied, 3 verified, 0 removed
    rc=0
    $ rclone lsf -R erawan-test-drive:erawan-fixture/regular
    nested/
    hello.txt
    nested/deep.txt
    ```

    **PASS**. KEEP holds `hello.txt` with the same SHA-256 as the Drive copy (`b05e264b…d4d7`); the Drive folder is unchanged.

9. `directories consolidate`, Drive FROM with `--delete-sources-after-verify`.

    ```text
    $ erawan directories consolidate --text --keep $S/keep2 --from erawan-test-drive:erawan-fixture/regular --apply --delete-sources-after-verify
    merge: Google Drive FROM is never removed: remote FROM removal needs a versioned AWS S3 bucket. Run --apply without --delete-sources-after-verify: erawan-test-drive:erawan-fixture/regular
    rc=1
    $ ls -A $S/keep2
    (empty)
    ```

    **REFUSED** before any copy or journal, correctly. Drive was never asked to write.

10. `directories consolidate`, Drive as KEEP: plan only.

    ```text
    $ erawan directories consolidate --text --keep erawan-test-drive:erawan-fixture/regular --from $S/local-fixture/regular
    3 already in KEEP · 0 supplied by another FROM · 0 new · 0 keep-both · 0 directories · 0 conflicts
    Apply blocked: Google Drive cannot be a KEEP: conditional writes and version-bound deletes exist only for AWS S3 and Cloudflare R2
    Read-only plan. Add --apply to copy and verify.
    rc=0
    ```

    **REFUSED** (blocked in the plan). `--apply` with a Drive KEEP was **NOT RUN** live: there is no writable Drive test remote, and Drive must not be asked to write. By reading the code, `apply_plan` now raises `DRIVE_KEEP_BLOCKER` as its first remote check, before `ConditionalStore`, the journal or any rclone call; before the fix `ConditionalStore` raised (`Conditional publication supports configured AWS S3 or Cloudflare R2 only`, or `Object-store KEEP needs a bucket and dedicated prefix` for a top-level folder), also before any write. The fake-rclone test `test_drive_keep_is_blocked_in_the_plan_and_refused_on_apply` checks that only `lsjson`, `cat` and `config show` are ever run.

11. Live tests behind the gate:

    ```text
    $ ERAWAN_TEST_DRIVE_REMOTE=erawan-test-drive python3 -m pytest -q -s tests/test_drive_live.py -k directories
    directories consolidate: {'copied': 2, 'verified': 3}
    2 passed, 7 deselected in 57.71s
    ```

    **PASS**. Only `-k directories` was run: `test_m3` lists the Drive root, outside the fixture.

**Left open:** a folder that holds any Google document, or any repeated name, refuses as a whole. Skipping them and listing them as omitted, as `backup run` does, would make compare coverage and a consolidate plan silently partial; choosing that is a design decision for a later plan.

