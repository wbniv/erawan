# User guide

For a shorter first run through either main workflow, see the [Quick Start](quick-start.md).

Back up a local directory, configured rclone remote, or running Docker container path to Cloudflare R2, AWS S3, another rclone remote, a mounted local filesystem, or a running Docker container while you refine the exclusion list. A local source can also use rsync over pinned SSH to a Linux peer. The live dashboard shows file and byte progress, transfer speeds, an ETA, and the files currently moving.

This project grew out of a simple space problem: my 500 GB primary drive was enough until AI tools sped up my work and multiplied my worktrees. Some files also make more sense in long-term storage as a true archive, available for restoration without occupying the primary drive. The runner copies and verifies files while I decide what belongs in that archive; it leaves local cleanup to me after the backup is complete.

<img src="images/live-progress.png" alt="Example live backup dashboard with progress, transfer speeds, and recent uploads" width="900">

*Example `erawan backup watch` display during an upload.*

The commands below assume the provisional `erawan` executable is on `PATH`. The final command name and installation method are release decisions. For source-checkout testing, add that checkout's `bin` directory to `PATH`.

## Guided setup with the wizard

For an SSH rsync job, choose **Linux SSH peer (rsync)** or use `--destination ssh`. The wizard requires a local source and an independently verified host-key fingerprint, then prints the pinned run command. The direct SSH route does not browse the destination. See [Rsync over SSH](#rsync-over-ssh) for the command and limits.

On a terminal, the opening menu offers **Back up one source**, **Compare and consolidate directories**, or **Find duplicate files**. The backup route then offers its existing new-job and resume choices. See [Compare and consolidate selected directories](#compare-and-consolidate-selected-directories) for the second route and its repeatable `--workflow consolidate` form, and [Find duplicate files](#find-duplicate-files) for the third, which asks for roots and a minimum size and opens the review.

The wizard's **Browse…** menu choices select an existing local, remote, Docker or phone source or destination directory with arrow keys. The chosen exact path returns to the wizard for review. You can also type a new destination directory that does not yet contain files. For an SSH rsync destination, type its `ssh://` URL and review the offered host-key fingerprint; direct `ssh://` browsing is unavailable.

Run `erawan wizard`. In the backup route, the 🧙 wizard offers **new** or **resume** on a terminal. A new job can use Cloudflare R2, AWS S3, an existing rclone remote, a mounted local drive/card, a running Docker container path, or a Linux SSH peer with rsync. The source may be local, an existing rclone remote, a running Docker container path, or an Android phone over USB (**Android phone (USB)…**, with a local or mounted destination). It asks for the destination, readable source, job name, state directory, and exclusion file. The local destination route checks its mount and can pin it with `--dest-mount`. A folder on the system disk (the root filesystem) is refused unless you confirm *"Back up to the system disk anyway (adds --allow-root-dest)?"*, which defaults to no and is offered only for a folder the flag accepts; the printed commands then carry `--allow-root-dest`, and a resumed job reads it from `job.json`. Existing jobs load their saved source, destination, exclusion file, filesystem boundary, and catalog binding. The wizard offers optional advanced size and age rules, destination prune limits, transfer settings, verification level, and local-source deletion after full-content verification. Press ↑/↓ (or `j`/`k`) and Enter in a menu; press `q` to quit. Text fields support ←/→ editing. Type `:back` to revisit a step or `:quit` to stop; clear a preloaded suggestion with Ctrl+U first. It prints read-only action preview and backup commands without starting either. Menus and status marks use terminal color when available; `erawan wizard --color always` overrides `NO_COLOR`, and `--color never` disables color. Piped input retains the new-job flow; use `--destination remote` (or `local`, `r2`, `s3`, `docker`, `ssh`) or `--resume-job NAME`/`--resume-state-dir DIR` for a repeatable route.

```text
$ erawan wizard
🧙 Erawan wizard · 1/7 · Choose destination
Use ↑/↓ or j/k to choose; Enter confirms. q quits.

    Cloudflare R2
  ❯ AWS S3
...
  ✓ aws-s3 is configured for AWS S3.
  ✓ Bucket listing works: aws-s3:example-backup
  ⚠ Upload and delete permission remain unverified.
...
  Fidelity        restore probe before copy/prune (default on)
  A lost or unverified attribute pauses the backup; review its report before a per-run override.
  ✓ Ready to run after the read-only bucket check.
  Print command? (Enter/:retry) [yes]:
# Read-only action preview
erawan backup plan --source '/data/My Photos' --dest aws-s3:example-backup/photos-2026 --exclude-file /home/user/photos.exclude
# Backup starts with a destination restore probe. If it reports a gap the run pauses;
# review the report, then rerun with --accept-fidelity-loss to accept it for one run.
# Run command
erawan backup run --job photos \
  --source '/data/My Photos' \
  --dest aws-s3:example-backup/photos-2026 \
  --exclude-file /home/user/photos.exclude
```

The default cloud check lists the bucket without creating an object, so upload and deletion rights remain untested. The optional write probe asks before uploading 64 random bytes under the chosen prefix, reading them back, and issuing a delete; versioned buckets may retain versions or delete markers, and requests may incur charges. The wizard does not print credentials. If verification fails, it labels the generated backup command as a draft and explains what to fix. The `erawan backup plan` command reads source files and prints provisional actions without creating the exclusion file or job state. For a new job it carries the same `--job NAME` (or `--state-dir DIR`) as the run command, so the preview works however many other jobs share the source and destination, and never reads their state. For a resumed job, it uses `plan --job NAME` or `plan --state-dir DIR` to preview the saved catalog and cursor. A missing exclusion file is created empty only when the printed `erawan backup run` command is executed. When the executable is on `PATH`, the wizard prints bare `erawan` commands; a source checkout without it on `PATH` prints a local executable path.

For rclone verification, `auto` means full content for local storage and generic rclone remotes, and available hashes for R2/S3. `size`, `hash`, `content`, and `none` are also offered; hash mode is unavailable for FTP. SSH rsync always uses checksum verification and refuses other modes and `--no-verify`. Source deletion is offered only for supported local-source rclone jobs with full-content verification and remains off by default. Choosing it prints `--verify-mode content --delete-source-after-verify`; choosing no verification prints `--no-verify`. The review screen names the effective mode, source-retention choice, and default restore preflight before printing commands. The preflight runs only when the printed backup command is started.

For a phone, choose a mounted local drive or card as the destination, then **Android phone (USB)…** at the source step. The wizard lists the phones that are ready on USB, opens the browser on the chosen phone's `/storage/emulated/0` (press `q` to type a folder instead), and fixes verification at SHA‑256 on both ends. It skips the questions that do not apply to phones, such as the run window and the daily cap. If no phone is ready, it says so and points to `erawan phone list`. See [Android phone paths](#android-phone-paths).

```text
$ erawan wizard
🧙 Erawan wizard · 1/7 · Choose destination
  ❯ Mounted local drive or card
...
🧙 Erawan wizard · 3/7 · Source directory
    Enter or edit a local path
    Browse directories…
    Existing rclone remote directory
    Google Drive…
    Docker container path…
  ❯ Android phone (USB)…
🧙 Erawan wizard · 3/7 · Android phone
  ❯ 📱 Pixel 8 Pro  3A131FDJG005WF · USB 3-1
  ✓ 📱 Pixel 8 Pro  3A131FDJG005WF · USB 3-1 is ready.
  Folder on the phone [adb://3A131FDJG005WF/storage/emulated/0/DCIM]:
  ✓ Readable directory: adb://3A131FDJG005WF/storage/emulated/0/DCIM
  ✓ Source is an Android phone over USB; it is read, never changed.
...
  ✓ A phone job copies whenever it runs; run windows and the daily cap are not available for phones yet.
...
  ✓ SHA-256 on the phone compared with SHA-256 of each copy.
  The phone is never changed; source deletion is unavailable for phones.
...
# Run command
erawan backup run --job DCIM \
  --source adb://3A131FDJG005WF/storage/emulated/0/DCIM \
  --dest /run/media/you/card/phone-dcim \
  --exclude-file /home/user/DCIM.exclude
```

You can also use the provider setup commands below directly.

## Catalog revisions

A saved job uses one fixed catalog at a time. Files added after that catalog was scanned are not included automatically. To update the same job and destination, wait until its runner stops and preview a new revision:

```sh
erawan backup rescan --job photos
erawan backup rescan --job photos --adopt
erawan backup run --job photos --source /data/photos --dest "$BACKUP_DEST"
```

Use `--state-dir DIR` instead of `--job NAME` for a job with an explicit state directory. The first command saves a proposal and shows added, changed, missing, and unknown paths, eligible file and byte totals, and `DEST_DELETE?` paths selected out by the job's saved rules. Review those candidates: an existing destination object on one of those paths may be pruned when the job runs. `--limit N` controls how many names are shown per category. Changes are detected from saved size and modification time; local symlink targets also use a target hash. An older job without saved scan metadata labels existing paths **UNKNOWN** rather than claiming they are unchanged. A remote source without modification times can likewise leave unchanged-size paths unknown.

`--adopt` scans again and refuses a proposal if the source, exclusions, or catalog changed since review. Adoption keeps the earlier catalog, cursor, status, and options under `catalog-revisions/`, resets the active cursor to zero, and invalidates progress caches. The age-rule reference time advances to the reviewed rescan time. Rerun the job to copy and verify the revised selection. Missing source paths are removed from the active catalog but **do not delete destination objects**. Destination deletion still follows the existing exclusion and saved size/age rules, prune review, and limits. Rescans are unavailable while a runner is active and for jobs that delete source files after verification. An interrupted adoption is completed before the next `backup run` or `backup rescan`; read-only catalog views ask for that recovery first.

The source is not snapshotted. A file may change after the review or while it is copied, so use a filesystem snapshot or pause source writes when a consistent point-in-time backup is required.

## Filesystem fidelity preflight

Each `backup run` scans the selected local source paths and their parent directories, then copies a tiny representative fixture to a uniquely named directory inside the actual destination and restores it to a temporary local directory. The rclone route uses `--links --metadata`; the SSH route uses `rsync -aHAXsS`. Both remove the probe directory afterward. The report at `JOB_STATE/fidelity-report.json` records observed modes, ownership, symlinks, hard-link groups, sparse files, empty directories, ACLs, and extended attributes where the source exposes them. It labels restore outcomes **preserved**, **lost**, or **unverified**. Use `erawan backup fidelity --job photos` or `erawan backup fidelity --state-dir DIR` to read the last report.

If any selected attribute is lost or unverified, the runner stops in `fidelity_paused` before its copy and destination-prune phases. A remote source (an rclone remote such as Google Drive) is the exception for its own attributes: its listing carries no mode, owner, extended attributes or links, which no option can change, so the run logs a `Fidelity note` and proceeds instead of pausing. Gaps found by the destination probe still pause it. Review the report and rerun with `--accept-fidelity-loss` only when those differences are acceptable. The override applies to one invocation and is not saved as a job preference. On the rclone route, hard-link relationships and empty directories are usually lost by its file-oriented copy. Symlink targets can round-trip with `--links`; link ownership and times remain unverified. ACLs, non-user extended attributes, and attributes of a configured remote source remain unverified by this preflight. Unsupported special files still stop catalog creation.

Probe execution or cleanup failures and exclusion edits during the preflight also pause the run; the loss override does not bypass those errors. Resolve the cause and rerun so the backup does not proceed with an incomplete probe or leave an unexplained temporary directory.

The probe requires destination write, read, and delete access and may incur remote requests. A versioned object store can retain versions or delete markers after probe cleanup. This is a representative restore test, not a per-file audit of existing destination objects. For local and running-Docker sources, Erawan saves per-file attribute signatures in `JOB_STATE/attribute-state.sqlite3`. A changed mode, owner, extended attribute, symlink target, size, or file timestamp triggers an exact-path reupload with `--metadata --ignore-times`, even when the file's bytes and modification time are unchanged. A saved job without signatures refreshes its selected files once to establish that baseline; this may transfer substantial data. Unchanged files use ordinary copy behavior. The runner checks signatures again before completing and asks for a new preflight if they changed during copy or verification.

Changing an existing source directory's mode, owner, or extended attributes is different: reuploading its child files may leave that directory's restored attributes stale. When Erawan detects such a change after a saved run, it pauses before copy or prune and records `directory_updates` in the fidelity report. `--accept-fidelity-loss` can accept the finding for one run, but the warning returns on the next run. Directory modification-time losses are reported by the representative restore probe. Configured remote sources do not expose enough attributes for the local signature check and remain marked unverified. External edits to destination object metadata are not audited by this source-side check.

## Configure a destination

### Use an existing rclone remote

Configure an SFTP, SMB, WebDAV, FTP, or other backend with `rclone config`, then choose **Existing rclone remote** in the wizard or provide `REMOTE:PATH` directly. For example, `erawan backup plan --source /data/photos --dest sftp-home:/srv/backups/photos` previews an SFTP job; `erawan backup run --source /data/photos --dest sftp-home:/srv/backups/photos --verify-mode content` starts it. `sftp-home:photos` is relative to the account's home; `sftp-home:/srv/photos` is an absolute server path. Keep a dedicated destination directory for each job. For SMB, use a share and a directory below it, such as `nas:share/photos-backup`. The runner creates a missing generic remote destination directory before its first prune pass. The wizard lists the selected directory or its nearest listable ancestor without writing; a separate optional write/read/delete probe checks write permission.

To back up from a remote, choose **Existing rclone remote directory** for the source or pass `--source sftp-home:/srv/photos`. The runner inventories the source through rclone, stores the catalog for resume, and binds the job to the remote's nonsecret endpoint identity. It does not stage the whole source locally. Remote-source deletion is disabled. Full-content verification reads both endpoints and can take time or incur download charges. FTP supplies no backend checksums, so use `--verify-mode content` to check content; `--verify-mode hash` is rejected.

A Google Drive source needs extra care; see [Google Drive as a source](#google-drive-as-a-source).

For a first SFTP job, configure the endpoint with `rclone config`, then list the exact source path before running a read-only plan:

```sh
rclone lsf sftp-home:/srv/photos --max-depth 1
erawan backup plan --source sftp-home:/srv/photos \
  --dest sftp-home:/srv/backups/photos
erawan backup run --source sftp-home:/srv/photos \
  --dest sftp-home:/srv/backups/photos --verify-mode content
```

The source and destination must be separate trees. For a local source, use its local path instead of the remote `--source`. The plan is read-only; the run creates a saved source inventory and resumes from it with the same job binding. If the rclone remote is reconfigured to another endpoint during a run, the runner stops the active copy, records an incomplete status, and exits; restore the original endpoint before resuming, or create a new job for the new one. Changing credentials for the same endpoint does not change that identity. A full-content readback of a large remote source can consume bandwidth and, for a billed service, incur charges. No cost estimate is currently calculated. Disposable SFTP, SMB, WebDAV, and FTP servers have passed content-readback fixtures. SMB was exercised as both source and destination; an interrupted SFTP transfer resumed and completed verification.

### Google Drive as a destination

Create a separate remote with `erawan drive configure --name gdrive-backup --access app-files`. Setup can reuse your existing Google API client, but obtains a fresh token for the requested access. The wizard also offers **Google Drive** as a destination (`erawan wizard --destination gdrive`).

| Access | Scope | Intended use |
|---|---|---|
| `read-only` (default) | `drive.readonly` | Sources; refused for destinations |
| `app-files` | `drive.file` | Files created or authorized for this Google API application |
| `full` | `drive` | Explicit full access, including existing folders |

Access is associated with the Google application, **not an individual rclone remote name**. Remotes sharing a client may see the same app-authorized files. `app-files` refuses `--root-folder-id` and shared drives during setup. Shared drives are not supported as destinations in this release. `--reconnect` preserves scope; use another remote name to request different access.

Preview with `erawan backup plan /data/photos gdrive-backup:photos`, then run `erawan backup run /data/photos gdrive-backup:photos --job photos-drive`. Both check storage; the estimate excludes local files whose size and MD5 already match the destination. Remote-source estimates remain conservative. Unknown quota is reported as unknown. `--accept-low-space` overrides a low-space refusal for that invocation only.

The first run creates the folder and saves its Google folder ID. A different ID, including deletion and recreation of the same path, stops resumption. Use a dedicated folder and avoid concurrent changes from other applications. The runner checks for repeated paths before copy batches, prunes and verification. Duplicate folders must be renamed in Drive; Erawan does not merge them.

For repeated files, preview `erawan backup duplicates --job photos-drive`. Add `--cleanup --apply` to remove identical extras. Differing copies remain unless `--keep newest` or `--keep oldest` is explicitly supplied. Cleanup locks the job, checks its folder ID again, and journals removed IDs. A repeated-path pause uses status `duplicates_paused` and exit code 3.

Prunes and duplicate cleanup use Drive trash by default. `--drive-delete permanent` permanently deletes those copies instead; this preference is saved with the job. Trash and retained revisions may consume storage. Erawan never empties the account's trash. Disposable fidelity and wizard probes bypass trash when removing their own files. `backup partials` reports no visible Drive partial files.

The default is 4 transfers and 8 checkers; explicit overrides still work. Local and Docker sources use checksum verification with `--verify-mode auto`; other remote sources retain full-content readback. Files remain ordinary files: Erawan does not request Google document import conversion. A Drive-to-Drive backup should use separate source and destination remotes; cross-config server-side copying is disabled.

When rclone reports the daily upload limit, the job enters `waiting_for_upload_limit` and retries after 1, 2, 4, then at most 6 hours. The wait is persisted across runner restarts. Confirmed completed files remain recorded; a failed batch does not advance its cursor. This is a retry schedule, not a promised reset time. `backup status` shows the next attempt; `--daily-cap` can budget uploads in advance, using one transfer at a time. A storage-full response pauses for action instead of waiting for a daily reset. [rclone's Drive documentation](https://rclone.org/drive/#drive-stop-on-upload-limit) describes its string-based limit detection; the limit cannot be exercised by a small fixture test.

Drive cannot reproduce all filesystem attributes. Review the fidelity report before choosing `--accept-fidelity-loss`; symlinks are stored as `.rclonelink` files. Restore ordinary files into a new local directory with `rclone copy --links gdrive-backup:photos /path/to/restored-photos`, then compare their contents. Do not restore over your only good copy.

### Google Drive as a source

Drive works through rclone like any other remote, and Erawan never writes to it. Create a read-only remote once:

```sh
erawan drive configure --name gdrive
```

The command asks rclone for the `drive.readonly` scope and nothing else, then lists the remote root to prove the token works. It signs in against a scratch configuration, so a failed or cancelled sign-in leaves `~/.config/rclone/rclone.conf` untouched; on success the new remote is added to it with mode `0600`. It refuses a name that already exists, unless `--reconnect` is given (below).

The remote signs in with your own Google API client. rclone's shared client, the one used when no client ID is set, is being retired: Google will start charging for its requests later in 2026, so rclone will disable it, and it is already heavily rate-limited (see [rclone's announcement](https://forum.rclone.org/t/google-drive-and-google-photos-users-action-required/54005/)). Without `--client-id`, on a terminal, the command first looks for another Drive remote in the rclone configuration that has a `client_id` and `client_secret` and offers to reuse it (`Reuse the Google API client from remote mine? [yes]`); one client can serve all of your remotes. Otherwise it prints the steps from [rclone's guide to making your own client ID](https://rclone.org/drive/#making-your-own-client-id) and prompts for the client ID, then the client secret with hidden input:

Before you start:

- **Someone may already have a client.** One client can serve a household or a small team: whoever made it passes on the JSON file from step 7, and each person runs `erawan drive configure --client-file PATH` and skips the steps below. An unverified client is limited to 100 users in total, each sees Google's unverified-app warning at sign-in, and the person who made it is the one billed if its daily allowance is exceeded. Only share the file with people you trust: it lets its holder sign people in as that client.
- **Publishing (step 5) needs a website.** Google asks for a home page and a privacy policy on a domain you add as authorized. Without one, take the short path in step 5 and sign in again every 7&nbsp;days.

1. Create a project named `erawan-backup` on the [new project page](https://console.cloud.google.com/projectcreate). Any Google account works. If the form shows a billing account, organization or parent resource, leave them as offered and click **Create**. The console stays on its previous project afterwards: click the project name at the top left and pick `erawan-backup` before going on.
2. With `erawan-backup` showing at the top left, enable the [Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com): click **Enable**. When the status reads **Enabled**, skip the **Create credentials** button it offers.
3. Set up the consent screen: click **Get started** on the [Auth Platform overview](https://console.cloud.google.com/auth/overview). Use app name `Erawan backup`, your own address as support email, audience **External**, and your own address as contact. Agree to the policy and click **Create**. A project inside an organization also offers **Internal**, which only lets accounts of that organization sign in: keep **External** unless the Drive belongs to one of them (with **Internal**, skip step 5).
4. On the [Data Access page](https://console.cloud.google.com/auth/scopes), click **Add or remove scopes**, paste the scope the command prints (for a backup source, the `drive.readonly` scope) into **Manually add scopes**, then **Add to table**, **Update** and **Save**.
5. On the [Audience page](https://console.cloud.google.com/auth/audience), click **Publish app** and confirm, so the status reads **In production**. rclone's guide warns that while an app stays in **Testing**, its grants expire after a week, so the remote would need a new sign-in every 7&nbsp;days. That is the short path if you have no website: leave the app in **Testing**, add your own Google address under **Test users** on the same page, go on to step 6, and run `erawan drive configure --name NAME --reconnect` each week; on a remote that already has its own client, `--reconnect` keeps it and only signs in again. If the button is greyed out and the page says you must complete your configuration on the Branding page, open the [Branding page](https://console.cloud.google.com/auth/branding), fill in **Application home page** and **Application privacy policy link** with pages on a website of your own, and if **Missing domain** appears under **Authorized domains**, click **Add domain** and enter that site's domain. Save, then come back and publish. Once the status reads **In production**, go on to step 6. A banner says **Your app requires verification**, and the Verification Center repeats it; a personal client does not need verification, so do not submit it for review.
6. On the [Clients page](https://console.cloud.google.com/auth/clients), click **Create client**, choose application type **Desktop app** and name it `Erawan desktop`. Leave **Use this client for an AI-powered agent** unticked and click **Create**. Google notes that a new client can take 5&nbsp;minutes to a few hours to take effect, so if sign-in is refused straight away, try again later.
7. Click **Download JSON** and keep that file: Google shows the client secret only this once. At the prompt, give the path of the file, or paste the Client ID and then the Client secret instead. `--client-file PATH` passes the file without any prompt.

The browser then opens for the sign-in. When its page says **Success! All done. Please go back to rclone.**, return to the terminal: rclone is the tool Erawan signs in with. During sign-in Google warns that it has not verified the app. That is expected for a personal client: choose **Advanced**, then **Go to Erawan backup (unsafe)**. Ctrl‑C at any prompt cancels without changing the rclone configuration.

Google allows each client's project 1&nbsp;TB of download and 400,000,000 quota units a day before charges apply, and says it will publish the charges later in 2026 ([Drive API usage limits](https://developers.google.com/workspace/drive/api/guides/limits)). With your own client that allowance is yours alone. A Drive source larger than 1&nbsp;TB is best spread over several days, and `--verify-mode hash` avoids the second download that content verification makes. Erawan does not ship a client of its own, because every user would then share one allowance; [the comparison](investigations/2026-11-13-google-sign-in-options.md) gives the reasoning.

Without a terminal and without `--client-file` or `--client-id`, the command stops with an error that names `--client-file`, `--client-id` and `--shared-client`.

Options: `--client-file PATH` for the JSON file downloaded from the Google console (nothing is prompted for), `--client-id ID` for your own Google API client (the client secret is then prompted for with hidden input), `--shared-client` to use rclone's shared client anyway (it prints a warning; it cannot be combined with `--client-file` or `--client-id`), `--shared-drive ID` for a shared drive, `--root-folder-id ID` to limit the remote to one folder, `--no-browser` to print the `rclone authorize "drive" --drive-scope drive.readonly` command for another machine and read the token it prints with hidden input, `--reconnect` (below), and `--config-file PATH`. The client secret and token are written to that private scratch configuration and are never passed to rclone as command-line arguments, so other local users cannot see them in the process list; a reused secret is copied from one configuration file to the other and never printed. With `--no-browser` and your own client, the printed instructions for the other machine read the secret into `RCLONE_DRIVE_CLIENT_SECRET` for the same reason.

An existing remote that still uses the shared client keeps working until rclone disables it, and Erawan warns about it wherever it reports the remote's access (the wizard and `erawan backup plan`). Switch it with `erawan drive configure --name NAME --reconnect`: the command asks for your own client (or reuses one) in the same way, signs in again in a scratch configuration with the remote's own scope and settings, checks that the remote lists, and only then replaces the remote's section. This does what rclone's announcement asks for by hand: set `client_id` and `client_secret`, then sign in again with `rclone config reconnect NAME:`.

In the wizard, choose **Google Drive…** in the source step; with no Drive remote it asks the same questions and runs this command, with your own client as the default and rclone's shared client only as an explicit choice. A remote authorized with a writable scope (`drive`) is accepted after a warning, with a default answer of **no**.

```sh
erawan backup plan gdrive:Photos/2026 r2:example-backup/photos-2026
erawan backup run gdrive:Photos/2026 r2:example-backup/photos-2026
```

What differs from other remote sources:

- **The job is bound to the folder.** The saved job records the folder's Google ID (`source_drive_folder_id`) and the remote's `root_folder_id` and `team_drive` settings. A resume that finds a different ID, from another account, another shared drive or a moved path, stops with `Source Drive folder changed` and prints both IDs. A saved Drive job without this field is refused as a different job.
- **Google documents and repeated names are not copied.** Docs, Sheets and Slides list without a size or checksum. One Drive folder can hold several files with the same name. `plan` shows both as `SKIP_SOURCE` rows (`google document, not copied`, `duplicate name in folder (N files)`); every copy of a repeated name is omitted, because choosing one would be a guess. Rename the duplicates in Drive to include them. The omitted paths are saved in `source-omitted.json`, never enter the catalog, and `status` keeps a `Skipped at source` line after the run.
- **`--drive-docs export`** copies Google documents as `docx`, `xlsx` and `pptx` files. They stay out of byte totals, are not verified against Drive because an export is regenerated on every download, and are checked only for presence and a size above zero at the destination. `run` and `status` report them on an `Exported docs` line (`copied · present at destination · unverified`), never in the verified count. The choice is fixed for the job; a rerun without the flag keeps it.
- **Shortcuts are not followed and trashed files are not listed.** Every inventory, copy and check adds `--drive-skip-shortcuts`, so a shortcut's target outside the folder never enters the backup and a file reachable by two shortcuts is not copied twice. The plan says so in one line; skipped shortcuts are not counted.
- **Verification downloads again.** `--verify-mode auto` selects `content` for a remote source, which reads each file from Drive a second time. `plan` prints the extra download in bytes and names `--verify-mode hash`, which compares the checksums Drive already holds.
- **The browser** shows `no size` for a Google document and counts it as 0 B in a size scan.

Not covered: Drive as a destination, "Shared with me", following shortcuts, resolving duplicate names, and Drive download quota errors (they surface as rclone errors and the job resumes later; `--daily-cap` limits a day's copy). Directory comparison, duplicates and consolidation have not been tested with a Drive root.

The optional `tests/test_drive_live.py` measures rclone's Drive behaviour against a disposable Google account. It runs only when `ERAWAN_TEST_DRIVE_REMOTE` names a read-only Drive remote and is skipped otherwise; its docstring describes the fixture folder to build. All seven of its measurements passed on 2026‑11‑12 with rclone 1.75.1: a Google document lists with size -1, duplicate names appear as repeated `Path` rows, `--drive-skip-shortcuts` keeps shortcuts out of listings and copies, a read-only token cannot write, and two exports of one unchanged document differ byte for byte. `lsjson --stat` gives no folder ID, so Erawan reads it from the parent folder's listing.

The optional `tests/test_sftp_live.py` integration test writes and removes a uniquely named fixture directory on the configured remote. Run it only with a disposable SFTP endpoint by setting `ERAWAN_TEST_SFTP_REMOTE` to that remote's name. In the 2026-10-14 run, it **completed successfully** against a localhost server; the full Python suite then finished with **124 passed and 0 skipped**. The disposable server was stopped after the run. AWS and Cloudflare accounts are not needed for this SFTP check.

Mounted NFS, CIFS, SSHFS, and other FUSE paths use the local-path route. A mounted destination must pass the usual mount and writable checks. A disposable SFTP-backed `fuse.rclone` mount passed backup as both source and destination. Detaching it during a copy stopped the runner with an incomplete status. Local consolidation KEEP apply checks exclusive creation, hard-link no-clobber behavior, and synchronization support before writing; that same FUSE provider rejected hard-link publication, so the merge was refused before writing. Configured AWS S3 and Cloudflare R2 KEEP prefixes have a separate conditional object-create route.

Choose either provider. Follow one column to set up a bucket and rclone remote, then use its `BACKUP_DEST` value in the shared backup commands below. Run the commands from any directory once the executable is on `PATH`.

<table width="100%" style="width:100%;table-layout:fixed">
<colgroup><col width="50%"><col width="50%"></colgroup>
<thead><tr><th width="50%">Cloudflare R2</th><th width="50%">AWS S3</th></tr></thead>
<tbody>
<tr><td><strong>Bucket:</strong> Enable <a href="https://developers.cloudflare.com/r2/get-started/">R2</a> and create a private bucket in the <a href="https://dash.cloudflare.com/?to=/:account/r2/overview">R2 dashboard</a> or with the <a href="https://developers.cloudflare.com/api/resources/r2/subresources/buckets/methods/create/">Cloudflare API</a> through the optional CLI command:<br><pre><code>BUCKET=example-backup&#10;erawan r2 create-bucket "$BUCKET"</code></pre>The command prompts for an account ID and a management API token.</td><td><strong>Bucket:</strong> Choose a region and a <a href="https://docs.aws.amazon.com/AmazonS3/latest/userguide/bucketnamingrules.html">unique bucket name</a>. If it does not exist, create it with <a href="https://docs.aws.amazon.com/cli/latest/reference/s3/mb.html"><code>aws s3 mb</code></a>:<br><pre><code>AWS_PROFILE=your-aws-profile&#10;AWS_REGION=us-east-2&#10;AWS_BUCKET=your-bucket-name&#10;aws s3 mb "s3://$AWS_BUCKET" --region "$AWS_REGION" --profile "$AWS_PROFILE"</code></pre>Skip the last command for an existing bucket.</td></tr>
<tr><td><strong>Access:</strong> Create a bucket-scoped <strong>Object Read &amp; Write</strong> token at <a href="https://dash.cloudflare.com/?to=/:account/r2/api-tokens">R2 API Tokens</a>. Save its Access Key ID and Secret Access Key.</td><td><strong>Access:</strong> Use a named <a href="https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-files.html">AWS CLI profile</a> permitted to list, read, upload, and delete objects in the bucket. Check it with <code>aws sts get-caller-identity --profile "$AWS_PROFILE"</code>.</td></tr>
<tr><td><strong>Configure rclone:</strong><br><pre><code>erawan r2 configure --bucket "$BUCKET"&#10;BACKUP_DEST="r2:$BUCKET/photos-2026"</code></pre></td><td><strong>Configure rclone:</strong><br><pre><code>rclone config create aws-s3 s3 provider AWS env_auth true &#92;&#10;  profile "$AWS_PROFILE" region "$AWS_REGION" &#92;&#10;  location_constraint "$AWS_REGION" no_check_bucket true&#10;BACKUP_DEST="aws-s3:$AWS_BUCKET/photos-2026"</code></pre></td></tr>
</tbody>
</table>

### Cloudflare R2 details

1. Sign in at [Cloudflare R2 Overview](https://dash.cloudflare.com/?to=/:account/r2/overview) and enable R2 if the account has not used it. Cloudflare requires an R2 subscription before R2 API credentials can be created. See [Get started with R2](https://developers.cloudflare.com/r2/get-started/).
2. Create a private bucket from [R2 Overview](https://dash.cloudflare.com/?to=/:account/r2/overview), or run `erawan r2 create-bucket "$BUCKET"`. The command calls Cloudflare's [Create Bucket API](https://developers.cloudflare.com/api/resources/r2/subresources/buckets/methods/create/) using `curl`. It prompts for the account ID and a Cloudflare API token with [**Workers R2 Storage Write** permission](https://developers.cloudflare.com/r2/api/tokens/#permission-groups). The token is passed to `curl` on standard input, not as a command argument, and is not saved by this command. This account-scoped management token is separate from the bucket-scoped S3 Access Key ID and Secret Access Key used by rclone. Bucket names must be 3–63 lowercase letters, digits, or hyphens; buckets are [private by default](https://developers.cloudflare.com/r2/buckets/create-buckets/).
3. Open [R2 API Tokens](https://dash.cloudflare.com/?to=/:account/r2/api-tokens), reached from **R2 Overview → Account Details → API Tokens → Manage**. Follow [Cloudflare's R2 authentication steps](https://developers.cloudflare.com/r2/api/tokens/) to create an **Account API token** or **User API token** with **Object Read & Write**, scoped to `$BUCKET`. Copy the **Access Key ID** and **Secret Access Key** when Cloudflare shows them. The secret cannot be viewed again. A `cfat_...` token value is not either S3 credential.
4. [Copy the account ID](https://developers.cloudflare.com/fundamentals/account/find-account-and-zone-ids/#copy-your-account-id) from Cloudflare. Run `erawan r2 configure --bucket "$BUCKET"`. The script prompts for the account ID and both S3 credentials, stores them in rclone's config with mode `0600`, and checks access to the bucket. It does not start a backup service.

For a different rclone remote name, add `--remote NAME` during configuration and use `NAME:bucket/prefix` as the destination. For an EU, US, or FedRAMP jurisdictional bucket, add `--jurisdiction eu`, `us`, or `fedramp`; [Cloudflare requires the matching endpoint](https://developers.cloudflare.com/r2/api/tokens/). The script also accepts `--account-id ID` and `--config-file PATH`. Add `--admin` for a short-lived account-wide **Admin Read & Write** token, for example to check versioning or lifecycle rules; the prompts then describe that token and remind you to revoke it. If you use a nondefault rclone config file when running the backup, set `RCLONE_CONFIG` to that same path in the backup process or service.

The configuration command is `erawan r2 configure --bucket "$BUCKET"`. Credentials are entered through hidden prompts, not command arguments or shell history. The script persists the Access Key ID and Secret Access Key in plaintext in the private rclone configuration file, normally `~/.config/rclone/rclone.conf`; the account ID is part of the endpoint. Use `RCLONE_CONFIG` or `--config-file PATH` to choose another location. See [rclone's configuration file reference](https://rclone.org/docs/#config-config-file) and [Cloudflare's rclone guide](https://developers.cloudflare.com/r2/examples/rclone/).

Cloudflare issues the S3 credentials in the dashboard; the configuration command stores them for rclone:

```mermaid
flowchart LR
    enable[Enable R2 in Cloudflare] --> bucket[Create private bucket]
    bucket --> token[Create bucket-scoped R2 token in dashboard]
    token --> keys[Copy Access Key ID and Secret Access Key]
    keys --> configure[Run erawan r2 configure]
    configure --> verify[Script verifies bucket access]
    verify --> backup[Run erawan backup run]
```

### AWS S3 details

You need a bucket and a named [AWS CLI profile](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-files.html). The profile must be able to list, upload, read, and delete objects in the chosen bucket; the live exclusion feature deletes only matching objects under this job's dedicated prefix.

Set these example values for your account and bucket. An S3 prefix may look like a directory, but every object must belong to a bucket. If your bucket does not exist yet, create it with the optional `aws s3 mb` command below; otherwise skip that command. Choose a bucket name available in [Amazon S3's bucket namespace](https://docs.aws.amazon.com/AmazonS3/latest/userguide/bucketnamingrules.html).

```sh
AWS_PROFILE=your-aws-profile
AWS_REGION=us-east-2
AWS_BUCKET=your-bucket-name
aws sts get-caller-identity --profile "$AWS_PROFILE"
```

Only if the bucket does not exist yet, create it:

```sh
aws s3 mb "s3://$AWS_BUCKET" --region "$AWS_REGION" --profile "$AWS_PROFILE"
```

Now create an rclone remote that reads the named profile. The remote stores the profile name and region, not a copy of its access keys. [Rclone's S3 authentication guide](https://rclone.org/s3/#authentication) describes `env_auth` and named profiles.

```sh
rclone config create aws-s3 s3 provider AWS env_auth true \
  profile "$AWS_PROFILE" region "$AWS_REGION" \
  location_constraint "$AWS_REGION" no_check_bucket true
rclone lsf "aws-s3:$AWS_BUCKET"
```

`no_check_bucket` keeps rclone from trying to create the bucket implicitly. [AWS documents `aws s3 mb`](https://docs.aws.amazon.com/cli/latest/reference/s3/mb.html) for bucket creation. Keep the backup destination below a dedicated prefix; the runner rejects a bucket root.

```sh
erawan backup run --job aws-photos --source /data/photos \
  --dest "aws-s3:$AWS_BUCKET/photos-2026" --exclude-file ~/photos-aws.exclude
erawan backup watch --job aws-photos
```

The exclusion file is created empty if it does not already exist. For a one-job setup, `erawan backup watch` selects it automatically. The [S3 test plan](aws-s3-test-plan.md) shows an isolated live-exclusion check. AWS charges for S3 storage and requests according to its [pricing](https://aws.amazon.com/s3/pricing/).

### Docker container paths

For a directory bind mounted into a container, use its host source path as a normal local endpoint when you can access it. Check the mapping with `docker inspect CONTAINER`. For a path in the container's writable layer, use `docker://CONTAINER/absolute/path`. The container must be running and the current user must have access to its Docker daemon and merged filesystem through `/proc/PID/root`. A stopped container returns an error; this route does not start it or read a stopped container's archive.

```sh
erawan directories browse docker://app-1/var/lib/app/data
erawan backup plan --source docker://app-1/var/lib/app/data --dest sftp-home:/srv/backups/app-1
erawan backup run --source /data/exports --dest docker://app-1/var/lib/app/imports --verify-mode content
erawan wizard --destination docker
```

Choose a dedicated Docker destination directory. The browser can list, preview, and scan a running container path; its size tree appears after the background scan. The wizard lists running containers, shows the active context and container ID, and offers an optional write/read/delete probe. Backup state remains on the host. A saved job binds to the Docker context, daemon, immutable container ID, and path; a stopped, replaced, or changed container interrupts a running job without marking it verified. Restarting the same container can resume the saved job with a new process ID. Use a new job for a different container.

Docker sources retain their files; `--delete-source-after-verify` is unavailable for them. Directory comparison and read-only consolidation plans accept Docker roots, and Docker FROM can consolidate into a local KEEP. Applying into a Docker KEEP is blocked until an atomic no-clobber write mechanism is proven. The current route rejects symlinked endpoint components, special source files, and source links that escape the chosen root. It preserves ordinary file content and relative paths; it does not promise exact UID/GID, sparse-file layout, device nodes, or hard-link topology.

### Android phone paths

An Android phone can be a backup **source** over USB, through `adb`, or over Wi‑Fi through KDE Connect (`kdeconnect://`, [below](#phone-over-wifi-kde-connect)), which needs no developer options. A phone with no app at all can still send files with Quick Share to `erawan phone receive` ([below](#phone-without-an-app-quick-share)). Over USB, write the folder as `adb://SERIAL/absolute/path`, or as `adb://usb/absolute/path` for the only phone that is ready on USB. Run `erawan phone list` first: it shows each phone's state and the one step that makes it ready.

```sh
erawan phone list
erawan backup plan adb://usb/storage/emulated/0/DCIM /run/media/you/card/phone-dcim
erawan backup run adb://3A131FDJG005WF/storage/emulated/0/Download/torrents /run/media/you/card/torrents
erawan directories browse adb://usb/storage/emulated/0
```

**What you need.** Install `adb` (Debian and Ubuntu: `apt install adb`), or point `ERAWAN_ADB` at an `adb` binary that is not on `PATH`, for example `ERAWAN_ADB=/opt/platform-tools/adb erawan phone list`. On the phone, turn on **USB debugging** and allow this computer once.

**Turn on USB debugging.** Open Settings → About phone and tap **Build number** seven times to show Developer options. Then open Settings → System → Developer options and switch on **USB debugging**. Plug the phone in with a data cable (some cables only charge), unlock it, and tap **Allow** on "Allow USB debugging?". **Wireless debugging is a different switch and does not count.** With only Wireless debugging on, the phone offers file transfer (MTP) over USB and nothing else, and `erawan phone list` reports `mtp-only`.

| State | What it means | What to do |
| --- | --- | --- |
| `ready` | Your adb server can use the phone over USB. | Nothing. `phone list` prints a `backup plan` command for it. |
| `unauthorized` | USB debugging is on, but this computer is not allowed yet. | Unlock the phone and tap **Allow**. No prompt? Replug the cable, or switch USB debugging off and on. |
| `mtp-only` | The phone offers file transfer (MTP) only, with no adb interface. This is what you see with USB debugging off. | Switch on **USB debugging** (not Wireless debugging), then tap **Allow**. |
| `no-permissions` | This user may not open the phone's USB device. | Install the Android udev rules (Debian and Ubuntu: `apt install android-sdk-platform-tools-common`) and replug. |
| `offline` | adb sees the phone, but the phone does not answer. | Replug the cable, or switch USB debugging off and on. |
| `busy` | The phone offers adb, but your adb server does not list it: another adb server holds its USB interface. | Nothing: Erawan never touches a phone that another adb server holds. |
| `wifi` | Your adb server reaches the phone over Wi‑Fi. | Plug it in: Erawan copies from phones over USB only for now. |
| `managed` | The device coordinator lists this phone (matched by serial), so it is hands-off: `phone list` shows "Managed by the coordinator" and Erawan never connects to it. | Nothing: the two tools stay separate. Use another phone, or name this one for a single job with `--allow-managed SERIAL` (below). |

`erawan phone list --wait` returns as soon as a phone is ready on USB. It waits on adb's own `wait-for-usb-device` event, not on a timer; add `--timeout SECONDS` to give up and exit 1. `erawan phone list --json` prints the same list for scripts.

**Phones the device coordinator manages.** If a device coordinator is installed, `phone list` asks its command line for its device list, read-only (`/opt/wf-device-coordinator/bin/chromecast devices`; set `ERAWAN_COORDINATOR_CLI` to another path, or to an empty value to skip the lookup). A phone whose serial is on that list is marked `managed`, gets no shell, pull or `backup plan` line, and an `adb://` location that names it (or `adb://usb` when it is the only phone ready) is refused with a message naming the coordinator, unless the job names that serial with `--allow-managed` (below). With no coordinator installed nothing changes. If the coordinator's command exists but fails or does not answer within 15 seconds, `phone list` prints a one-line note on standard error and marks nothing. The answer is reused for 60 seconds.

**Letting one job use a managed phone.** `erawan backup run adb://3A131FDJG005WF/... DEST --allow-managed 3A131FDJG005WF` lets that job use that phone although the coordinator lists it. It is a deliberate, per-job override and nothing more:

- The serial must match exactly (copy it from `erawan phone list`). There is no wildcard, and `usb`, `all`, an empty value, whitespace, control characters and `/` are refused. One serial per flag; repeat the flag for more phones.
- It is saved in the job's `options.json`, so a resume, `backup plan --job NAME` and the other commands that read the job keep working without the flag. A later `--allow-managed` adds a serial to the saved ones; `--allow-managed off` removes them all, at once, even when the run is then refused because the phone is managed.
- `adb://usb` counts an allowed managed phone as ready. If another phone is ready too, `adb://usb` is ambiguous as always: use `adb://SERIAL/...`.
- `erawan phone list` ignores the override and keeps showing the phone as `managed`. Any job without the flag still refuses it.
- `backup plan` prints one line, `ALLOW_MANAGED  SERIAL is managed by the device coordinator (ID); this job overrides that`. A serial that is not this job's phone, or that the coordinator does not list, is accepted without comment, and the plan marks it `unused`. The run also records the override in `runner.log`.
- Only `backup run` and `backup plan` take the flag (not the wizard); the wizard resumes a saved job with its saved serials. Other sources refuse it.

The override changes only whether Erawan may open the phone. It still only lists, hashes and reads, and still never runs `adb connect`.

**Paths.** `/sdcard` and `/storage/self/primary` are rewritten to `/storage/emulated/0`, because `/sdcard` is a symlink that the phone's `find` does not follow. A location with an empty, `.` or `..` component, or a control character, is refused, with the same rules and wording as `docker://`. File names with spaces, brackets and other punctuation are quoted safely.

**One job, one phone.** `adb://usb` is resolved to a serial when a job starts, and the job is bound to that serial. Before every batch the runner resolves it again. If another phone now answers for `adb://usb`, the job stops with "the phone behind adb://usb changed", names both serials and keeps every file it has already verified. Replug the original phone and rerun the same command. Unplugging stops a job the same way, and a rerun resumes it. Use `adb://SERIAL/...` to bind a job to one phone from the start.

**How a phone job runs.** One `find` pass on the phone catalogs every file's size and time. For each batch of up to 64 files or 1 GiB, the phone computes SHA‑256 with its own `sha256sum`. Files below 8 MiB travel together in one `adb exec-out tar` stream; larger files use `adb pull -a`. Copies land in `DEST/.erawan-partial/JOB` and move into place only when their SHA‑256 equals the phone's, keeping the phone's modification time. A rerun skips files that are already verified. The exclusion file and `--min-size`, `--max-size`, `--min-age` and `--max-age` work as for any source. When you exclude a file that was already copied, the runner deletes that copy from the destination only if this job wrote it.

**The phone is never changed.** Erawan only lists, hashes and reads files on the phone. Phone jobs refuse `--delete-source-after-verify`, and no phone job writes to or deletes from the phone.

**Limits for now.** The destination must be a dedicated local directory on a mounted filesystem, as for local sources (or, with `--allow-root-dest`, a dedicated folder inside your home folder on the system disk; see [Copy to a mounted local filesystem](#copy-to-a-mounted-local-filesystem)). Phone jobs refuse `--quarantine-days`, `--window`, `--daily-cap`, `--bwlimit`, `--max-prune-files`, `--max-prune-bytes`, `--transfers`, `--checkers`, `--verify-mode size` and `--no-verify`. They run no restore preflight: the phone's shared storage has no ownership, modes or extended attributes to keep, and content and modification time are checked directly. The browser lists phone folders but does not preview or size‑scan them. MTP, adb over Wi‑Fi, include lists written by other tools, and phones as destinations are later phases.

**Which adb server.** Erawan uses your own adb server and always addresses one phone with `-s SERIAL`, after checking that it is a USB connection. It never runs `adb connect`. If Erawan has to start the server, it starts it with Wi‑Fi discovery off (`ADB_MDNS=0`, `ADB_MDNS_AUTO_CONNECT=0`), so it cannot take over a phone that another adb server holds over Wi‑Fi, such as a device coordinator's.

#### Phone over SSH (Termux)

A phone with Termux can be read over Wi‑Fi today, with no USB cable and no developer options. Erawan's `ssh://` route is a destination only (it takes a local source), so read the phone through an rclone SFTP remote, which works as a source. In Termux on the phone:

```sh
pkg install openssh
termux-setup-storage   # grant Termux access to /storage/emulated/0
passwd                 # a password, used once to copy your key
sshd                   # listens on port 8022
whoami                 # the user name, for example u0_a123
```

On the computer, copy your key, create the remote and run an ordinary remote-source job:

```sh
ssh-copy-id -p 8022 u0_a123@PHONE-IP
rclone config create phone sftp host PHONE-IP port 8022 user u0_a123 key_file ~/.ssh/id_ed25519
erawan backup plan phone:/storage/emulated/0/DCIM /run/media/you/card/phone-dcim
erawan backup run phone:/storage/emulated/0/DCIM /run/media/you/card/phone-dcim --verify-mode content
```

The runner saves an inventory of the phone folder, binds the job to the remote's endpoint and never deletes from the phone (remote-source deletion is disabled). Full-content verification reads every file back over Wi‑Fi. Use the real `/storage/emulated/0` path rather than `/sdcard`. Android may stop Termux in the background, so keep the phone awake and charging during a long job, or run `termux-wake-lock` first.

#### Phone over Wi‑Fi (KDE Connect)

[KDE Connect](https://kdeconnect.kde.org/) reads a phone over Wi‑Fi with **no cable, no developer options and no Termux**. It's a free app on the phone, and it's built into KDE Plasma on the computer (on other desktops, install the `kdeconnect` package, which runs the same daemon). Erawan names the phone directly, as `kdeconnect://DEVICE/absolute/path`, where DEVICE is the phone's KDE Connect name or its id:

```sh
erawan phone list
erawan backup plan 'kdeconnect://Pixel 8 Pro/storage/emulated/0/Download' /run/media/you/card/phone-downloads
erawan backup run  'kdeconnect://Pixel 8 Pro/storage/emulated/0/Download' /run/media/you/card/phone-downloads
```

Quote the location when the name has spaces. `kdeconnect://3c0ced8d48eb48be817773b3034137a7/...` names the same phone by its id (`kdeconnect-cli -l` lists both).

**One‑time setup on the phone.**

1. Install **KDE Connect** from the Play Store or F‑Droid, open it and pair it with the computer. Accept the pairing request on both sides.
2. Let KDE Connect read your files. Android calls this **All files access**. Until it's on, the computer reports *"Permissions missing: filesystem access"*, and the phone shows a permission popup every time something tries to browse it. The easiest way in is from KDE Connect itself:
    1. In the KDE Connect app, tap your **computer's name** to open its page.
    2. Under **"Some Plugins need permissions to work (tap for more info)"**, tap **Filesystem access**.
    3. In the box that pops up, tap the button that opens settings.
    4. Android's own screen opens with **KDE Connect** at the top. Turn on **Allow access to manage all files**.

    [![KDE Connect's page for the computer: "Some Plugins need permissions to work", with Filesystem access highlighted](images/kde-connect/01-plugins-need-permissions.png)](images/kde-connect/01-plugins-need-permissions.png)

    The same switch is also in the phone's **Settings** app (the grey gear, *not* KDE Connect's own Settings screen): **Apps → Special app access → All files access → KDE Connect**. You can also type **all files** into the search bar at the top of Settings.

**What Erawan does.** It asks your own KDE Connect daemon, over D‑Bus, to mount the phone (the same mount as **Browse this device**), then reads the folder through that mount at `/run/user/UID/ID`. It uses systemd's `busctl` for that, and never starts the daemon, pairs, unpairs, shares files or changes KDE Connect's settings; set `ERAWAN_BUSCTL` to a `busctl` that is not on `PATH`. The job is bound to the phone's id when it starts: if the name later belongs to another paired phone, the job stops with "the phone behind kdeconnect://NAME changed" and keeps every verified file. Paths follow the `adb://` rules: `/sdcard` becomes `/storage/emulated/0`, and empty, `.` and `..` components and control characters are refused.

**Long jobs and Wi‑Fi drops.** Before every batch the runner checks that the mount is live, and asks the daemon to mount the phone again if it is not. A copy that fails because the mount dropped is retried once after a remount. If the phone is still out of reach, the job stops (exit 4) with "Open KDE Connect on the phone, on the same Wi‑Fi", keeps every verified file, and the same command resumes it later. Keep the phone awake and charging during a long job. Expect about 3&nbsp;MB/s over Wi‑Fi, roughly a twelfth of `adb://` over USB.

**What the check proves.** The phone's SFTP server has no shell, so the phone can't hash its own files the way `adb://` does with the phone's `sha256sum`. Instead, Erawan hashes the bytes as it reads them through the mount, writes them to `DEST/.erawan-partial/JOB`, hashes that copy again from the destination disk, and moves it into place only when both SHA‑256 values are equal, keeping the phone's modification time. That proves the copy holds exactly the bytes that came through KDE Connect. It does **not** prove those bytes equal the file in the phone's storage: only a hash computed on the phone could. SSH's own integrity checks protect the bytes on the way. `--verify-mode content` also reads each file through the mount a second time and requires the same SHA‑256 (twice the Wi‑Fi time), which catches a file that changed or read differently. For a full proof against the original, compare with checksums from elsewhere, such as a torrent's piece hashes.

**The phone is never changed.** Files are only opened for reading. `kdeconnect://` jobs refuse `--delete-source-after-verify`, and have the same limits as `adb://` jobs (above), plus `--require-mount`, because Erawan manages the mount itself. There is no restore preflight, so `--accept-fidelity-loss` is not needed.

**`erawan phone list`** has a KDE Connect section below the USB phones. It reads the paired phones from the daemon and never mounts one:

| State | What it means | What to do |
| --- | --- | --- |
| `reachable` | Paired, on the network and offering file browsing. | Nothing. `phone list` prints a `backup plan` command. A mount whose folder doesn't answer within 5 seconds is shown as *"the mount does not answer"*; a backup job remounts it. |
| `no-sftp` | Paired and reachable, but the phone does not offer file browsing. | In KDE Connect on the phone, open this computer's page → Plugin settings → **Filesystem expose** on. |
| `unreachable` | Paired, but KDE Connect cannot reach the phone now. | Open KDE Connect on the phone, on the same Wi‑Fi as this computer. On the same Wi‑Fi but still unreachable? Run `kdeconnect-cli --refresh` on this computer to make KDE Connect look again. Still unreachable? This host's firewall must let TCP and UDP 1714–1764 through, both ways. |
| `firewall` | A probe to the phone's last known address was rejected by **this host's own firewall**. KDE Connect may still call the phone reachable: its mount then fails or stops answering. | Allow TCP and UDP 1714–1764 to and from the phone in this host's firewall. |

The probe sends one TCP connection attempt and one empty UDP datagram to KDE Connect's port 1716. It reports `firewall` only on evidence that this computer itself refused them: `connect()` failing with "Operation not permitted", or an ICMP rejection sent from this computer's own address. KDE Connect doesn't report a phone's address over D‑Bus, so Erawan probes only when it can read one from the phone's (possibly stale) KDE Connect mount in the kernel's mount table, and only when that mount isn't working: KDE Connect calls the phone unreachable, or still calls it reachable while the mount fails or doesn't answer. (With a rule rejecting this computer's traffic to the phone, KDE Connect went on calling the phone reachable for minutes.) A working mount is never probed. With no known address an unreachable phone gets both pieces of advice, and a reachable one just shows as not mounted. Rules that drop traffic coming **in** to this computer can't be seen from here. The whole KDE Connect check stops after 10 seconds; when KDE Connect is slower, the section ends with a note that the list may be incomplete. Set `ERAWAN_BUSCTL` to an empty value to leave the section out. `phone list --json` adds the same facts under `kdeconnect`.

`phone list` doesn't show KDE Connect's last mount error, because the daemon goes on reporting an old error after a later mount has worked. A backup job that can't mount the phone prints the error itself; *"Permissions missing: filesystem access"* means All files access is off (above).

**Unfinished downloads:** apps leave partial files beside finished ones, and some are hidden. Flud, for example, writes `.HASH.fludparts`. Look for dot‑files in the plan output (`erawan backup plan … --limit 0`) and add them to the exclusion file.

**Without `kdeconnect://`.** GSConnect on GNOME is a separate implementation with its own D‑Bus interface, which `kdeconnect://` doesn't use. Its mount, like KDE Connect's, can still be backed up as an ordinary local folder. Mount the phone from the tray applet or Dolphin (**Browse this device**), then:

```sh
SRC="/run/user/$(id -u)/$ID/storage/emulated/0/Download"
erawan backup run "$SRC" /run/media/you/card/phone-downloads --job phone-downloads --require-mount --accept-fidelity-loss
```

The restore preflight can't read extended attributes through the mount (`Operation not supported`), so it pauses the first run; the phone's shared storage keeps none, so `--accept-fidelity-loss` loses nothing. `--require-mount` stops the job if the mount goes away, rather than seeing an empty folder. This route verifies like any local source and doesn't remount on its own.

**A phone managed by the device coordinator.** Releases of the chromecast-coordinator before 0.1.314 blocked every connection from this computer to a registered phone, so KDE Connect said *"paired device is not reachable"* (a rule of that kind is what the `firewall` state in `phone list` looks for, when it knows the phone's address). From 0.1.314 the coordinator blocks only adb's own ports, and KDE Connect works. The coordinator's hands‑off rule and `--allow-managed` apply to `adb://` only: KDE Connect doesn't share the adb connection the coordinator owns.

#### Phone without an app (Quick Share)

Every Android phone can already **send** files over Wi‑Fi with Quick Share, the "Share → Quick Share" button, with no app to install and no developer options. `erawan phone receive` makes this computer a Quick Share target while it runs, and files what the phone sends into a destination folder. The phone starts each transfer, so this suits "get these photos off the phone now", not scheduled backups. For those, use `kdeconnect://` or `adb://`.

**One‑time setup on the computer.** Erawan doesn't speak Quick Share itself. A small, separately installed helper does: [quickshare-cli-py](https://github.com/adityatelange/quickshare-cli-py), open source under the MIT licence. Install it for your user. `uv` fetches the Python 3.10 it needs:

```bash
uv tool install git+https://github.com/adityatelange/quickshare-cli-py
# or
pipx install --python python3.10 git+https://github.com/adityatelange/quickshare-cli-py
```

If the `quickshare` command isn't on your `PATH`, set `ERAWAN_QUICKSHARE=/path/to/quickshare`. Without the helper, `erawan phone receive` prints these install lines, exits 2 and changes nothing; the rest of Erawan doesn't need it.

**Receive.** Start the receiver with a destination folder on a mounted disk, the same rule as other phone jobs:

```bash
erawan phone receive /run/media/you/card/phone-photos
```

```text
📲 Receiving with Quick Share as "Erawan on desktop"
   job receive-to-phone-photos-3f2a9c41d0 · into /run/media/you/card/phone-photos
   helper quickshare-cli-py · listening on 192.168.4.20:41237

  On the phone: select the files, tap Share → Quick Share, and pick Erawan on desktop.
  Quick Share visibility on the phone must include this computer (Everyone for 10 minutes is the simplest).
  Waiting… Ctrl-C stops.
```

**No second disk?** On a one‑partition laptop the home folder is on the system disk, which is refused so a missing drive can't redirect the files. Add `--allow-root-dest` to receive into a folder you own inside your home folder; it may already hold files, since a receive job never deletes or replaces anything:

```bash
erawan phone receive ~/Pictures/Phone --allow-root-dest
```

The receiver then says `on the system disk (--allow-root-dest)` under the job line. The job records the choice and needs the flag on every run, including the rerun it suggests after an interrupted transfer, which carries the flag for you. The folder rules are those of [Copy to a mounted local filesystem](#copy-to-a-mounted-local-filesystem).

**On the phone:**
1. Connect to the same Wi‑Fi as the computer.
2. If the computer doesn't appear in step 4, open Settings → Google → Devices & sharing → Quick Share (the path varies by phone), and set **Who can share with you** to **Everyone** for 10 minutes.
3. Open Photos or Files, and select the photos, videos or files to send.
4. Tap **Share → Quick Share**, and pick **Erawan on HOST** (your computer's name).
5. The phone shows a four‑digit PIN. Check that the computer shows the same PIN, then answer `y` at the computer.

```text
📨 Offer from 192.168.4.35 · PIN 4821
     IMG_20261203_181502.jpg     4.1 MB
     PXL_20261203_181733.mp4   402.6 MB
   2 files · 406.7 MB · 912.4 GB free on DEST
  Check that the phone shows the same PIN 4821.
  Accept? [y/N] y
⬇ Receiving 2 files, 406.7 MB, from 192.168.4.35…
✓ Transfer finished: 2 files filed into /run/media/you/card/phone-photos
  IMG_20261203_181502.jpg     4.1 MB  SHA-256 9b1c2f…e04a
  PXL_20261203_181733.mp4   402.6 MB  SHA-256 51d0a3…aa17
  Waiting for the next transfer… Ctrl-C stops.
```

Send as many batches as you like. Press Ctrl‑C when you're done. `--once` stops after the first transfer, and `--timeout SECONDS` gives up if nothing arrives in time.

**The PIN is your protection.** While the receiver runs, any device on the same network can see "Erawan on HOST" and offer it files. Comparing the PIN makes sure the offer you accept is the one from your phone. `--yes` accepts offers without asking. Use it only on a network you trust, together with `--once` or `--timeout`.

**What Erawan turns down on its own**, before any byte arrives:
- text and links, which are not files
- a name that is really a path, such as `../../.ssh/authorized_keys`
- more than `--max-files` (default 1,000) or `--max-bytes` (default 50&nbsp;GiB) in one run
- anything that would leave less than 1&nbsp;GiB free on the destination. With `--once`, when DEST already has less than 1 GiB free, that ends the run with exit status 4 and the message "DEST has less than 1 GiB free: free some space, then run this again.", because the next offer would be declined too. An offer that is only too big for the space left, and other declines (a name, text, `--max-bytes`), keep waiting.

While a transfer runs, Erawan stops it if the phone sends more than it announced, or if the disk is nearly full.

**Where files go.** The helper writes into `DEST/.erawan-partial/JOB/inbox`. A file moves into DEST only when it meets all of these:
- It is a regular file, never a link.
- Its name has no control characters and no path in it.
- It has exactly the size the phone announced.
- Its SHA‑256 has been taken.

Nothing in DEST is ever replaced. If `photo.jpg` already exists with different contents, the new one becomes `photo (1).jpg`. If it's the same file again, it isn't filed twice.

**What the check proves, and what it doesn't.** A phone with no app can't be asked for a hash. The SHA‑256 that Erawan records (in the job's `received.json` and `events.jsonl`) is taken **on receipt**. It proves what arrived and lets later checks catch damage on the disk. Quick Share encrypts and authenticates every piece in transit, so a file corrupted on the way is rejected. But nothing here proves the file equals the one stored on the phone: a gallery app can hand Quick Share a converted or stripped copy. For a full check, make a `sha256sum` list some other way and pass it as `--expect-sha256 FILE`. A listed file that doesn't match is held in `DEST/.erawan-partial/JOB/rejected/` instead of being filed.

**If the phone drops off.** Quick Share can't resume a transfer. If the phone leaves Wi‑Fi, locks or cancels:
- Erawan files the files that arrived complete and lists the ones that didn't.
- With `--once`, it exits with status 4.
- Run the same command again and send the missing files from the phone.

**Large files fail.** The Quick Share helper doesn't send the keep-alive frames the phone expects, so the phone hangs up after about 30 seconds of silence and Erawan reports "The phone stopped sending". Over ordinary home Wi‑Fi (about 3 MB/s on the test phone) that limits a file to roughly 90 to 100 MB. Send smaller files, or copy large ones with a [`kdeconnect://` or `adb://` job](#android-phone-paths) instead. This was found on 2026‑12‑04 with a Pixel 8 Pro and `quickshare-cli-py` `891c73b`; the cause and the phone's own log are in plan step 26. A helper patched to send keep-alive frames received an 815 MB video whole on the same phone (plan steps 26 and 29); that patch is not in the helper you install from upstream yet, and Erawan never patches the helper itself.

Leftovers from a run that was killed are filed, or cleaned away, when the job next starts.

**Exit status.**

| Status | Meaning |
|---|---|
| 0 | Stopped normally, and every accepted file was filed |
| 1 | No offer arrived before `--timeout`, or a file wasn't filed (wrong size, checksum mismatch, unsafe name) |
| 2 | Usage error, or the helper is missing |
| 4 | A transfer didn't finish. Run the command again and resend |

**The job.** Like a backup job, a receive job has a name (`--job NAME`, or one chosen from DEST), lives in `~/.local/state/erawan/JOB`, and holds one destination. `erawan phone receive --job NAME` alone reuses that destination, and `erawan backup status --job NAME` summarises it.

**If no offer reaches the computer:**
- Check that both devices are on the same network (not a guest network that isolates devices).
- Check the phone's Quick Share visibility.
- Check that this computer's firewall lets the helper's connection in. It listens on the TCP port printed on the "listening on" line, which changes on every run, and announces itself with mDNS (UDP 5353).
- A phone managed by the device coordinator may be blocked by the coordinator's firewall.

### Rsync over SSH

For a Linux peer, use `ssh://[user@]host[:port]/absolute/dedicated/directory` as the destination. This route takes a local source and uses rsync's block delta transfer; an rclone `sftp:` destination remains available if you prefer the existing rclone engine. Install `rsync`, `ssh`, `ssh-keyscan`, and `ssh-keygen` locally and `rsync` on the peer. SSH uses a key or agent and never prompts for a password.

First run `erawan backup run --source /data/images --dest ssh://user@host/srv/backups/images --job images`. The command prints the offered `SHA256:` host-key fingerprint and stops before copying. Verify that fingerprint independently with the peer's administrator or console, then rerun with `--accept-ssh-host-key SHA256:...`. The job saves a private `known_hosts` pin; a changed host key blocks subsequent connections. A resumed job does not need the accept flag.

The default copy uses `-aHAXsS`, a NUL-separated selected-file list, a dedicated `.erawan-partial` folder, and checksums on existing files so an equal-size, equal-time content change still transfers. It does not mirror unrelated destination paths. Exact excluded file paths are removed using rsync's `--delete-missing-args`; the source files remain. A final `rsync --dry-run --checksum --itemize-changes` must produce no differences. This is a hash-level check computed on both peers, not a separate full-content readback. `erawan backup plan --job images` reports the changed files' total size once the host key is pinned. Rsync dry runs report zero literal and matched bytes even for a changed file; the actual copy records those values in job status and `rsync.log`.

The SSH route currently requires checksum verification and refuses source deletion, quarantine, a daily cap, prune-budget flags, and rclone bandwidth timetables. One fixed `--bwlimit` is accepted. A run window requires `--window-end hard`; in the default write mode, interrupted files remain in `.erawan-partial` and can resume on the next run. Before copy or prune, a disposable round trip checks content, mode, ownership, time, hard links, symlinks, empty directories, sparse layout, xattrs, and ACLs on the actual peer, then removes its probe directory. Loss or uncertainty pauses the job for review. The location browser and directory comparison still use rclone remotes rather than `ssh://` paths.

#### Optional write mode and compression

| Option | Effect |
| --- | --- |
| `--rsync-inplace` | Update existing destination files directly, avoiding the temporary replacement copy. Requires `python3` on the peer for a pre-copy guard. |
| `--no-rsync-inplace` | Restore the default temporary-file publication, including on a saved job. |
| `--ssh-compress zstd` or `--ssh-compress lz4` | Enable the named rsync compressor over SSH; both peers must advertise support. |
| `--ssh-compress off` | Disable rsync compression, including on a saved job. |

For example, add `--rsync-inplace --ssh-compress zstd` to the run command above, or preview those settings with `erawan backup plan --job images --rsync-inplace --ssh-compress zstd`. Settings are saved per job. Omitting them on a later run preserves the saved values. Old jobs default to in-place off and compression off. The wizard offers these choices for new and resumed SSH jobs and prints explicit settings in its review command.

An in-place update exposes partly written destination content while copying. A stop, crash or failed comparison leaves `verification_required` set in job status; the watcher displays it until a complete copy and checksum comparison succeed. Resume the saved job to repair the destination. Keep sources quiescent or use caller-managed snapshots, and give the backup exclusive use of its destination. This is unsuitable for a VM image that another process is using on the destination.

In-place mode resumes from the destination file itself. Switching modes does not remove partial files retained by an earlier temporary-file run.

Before each in-place copy, the runner refuses existing multiply linked destination files and symlink destination paths, including symlink ancestors. A hard-link alias outside the selected files could otherwise change too. This conservative check also refuses a repeat in-place run over hard links created by an earlier backup; use temporary-file mode for such trees. The guard is not a lock against external writers. Peer Python, capability, guard and probe execution errors cannot be overridden by accepting fidelity loss.

The fidelity probe uses the chosen write mode and compressor, checks allocated space on the peer for both new and updated sparse files, and restores the resulting bytes. Localhost ext4 measurements preserved a 512 MiB sparse file using 128 KiB of allocated space and recovered every tested SIGTERM/SIGKILL interruption. Sparse allocation and hole reclamation depend on the peer filesystem; the probe does not promise identical physical layouts on every filesystem.

SSH stream compression is explicitly disabled so data is not compressed twice. The compression option selects rsync's algorithm. Generated text benefited in the localhost measurements; random and already-compressed data did not show meaningful byte savings. These measurements establish functionality, not performance over a separate network peer.

## Choose a job's paths

Each job uses these paths and names:

| Setting | Example | Role |
| --- | --- | --- |
| `--source` | `/data/photos` | Directory to read. It need not be a mount point. |
| `--dest` | `$BACKUP_DEST` or `/run/media/user/CARD/photos` | A dedicated bucket prefix or directory on a mounted filesystem. |
| `--dest-mount` | `/run/media/user/CARD` | Optional explicit mount point for a local destination; otherwise discovered automatically. |
| `--job` | `photos` | Optional short name for this job's persistent state and logs; otherwise reused or generated from the two paths. |
| `--state-dir` | `~/.local/state/erawan/photos` | Optional explicit state location instead of `--job`. |
| `--exclude-file` | `~/photos.exclude` | Optional editable rules. New jobs default to `exclude.txt` in the job state directory; existing jobs reuse their bound file. |

Named jobs store state under `${XDG_STATE_HOME:-$HOME/.local/state}/erawan/JOB`. The state directory and exclusion file must be outside the source directory. Reuse a job name only with the same resolved source, destination, and exclusion file. The runner rejects a mismatched job. Use a new destination prefix and job name for another source.

If the source is a mounted filesystem or a directory inside one, add `--require-mount`. The runner finds the containing mount and stops if it disappears or changes identity, instead of reading the empty mount directory.

## Copy to a mounted local filesystem

Use an absolute destination below a mounted card or drive. The runner discovers the containing mount, requires it to be writable, and checks that the same filesystem remains there during the job. It refuses the root filesystem so a missing removable drive cannot silently redirect the copy to the laptop's system disk.

```sh
erawan backup run /data/photos /run/media/user/CARD/photos
```

**On a one‑partition laptop**, everything, the home folder included, is on the root filesystem, so every local destination is refused. Add `--allow-root-dest` to back up to the system disk on purpose:

```sh
erawan backup run ~/Documents ~/Backups/documents --allow-root-dest
```

Remember that such a copy is lost with the disk; it guards against deleting or overwriting a file, not against the laptop failing. The flag accepts only a **dedicated folder inside your home folder** that you own and can write: never `/` itself, a system folder such as `/etc`, `/usr` or `/var`, the home folder itself, or a folder outside it such as `/media/you/DRIVE` (where a missing drive's empty mount point would be). A folder where `/etc/fstab` mounts a drive that isn't mounted now is refused too, and a new job needs a new or empty folder, because a backup job deletes destination files that you exclude later. Symlinks are judged by where they lead. The job records the choice (`allow_root_dest` in `job.json`) and needs the flag on **every** run, so a command without it never writes to the system disk. The flag never moves a job that was set up on a drive: with that drive missing, the run is refused with or without it. If a drive is later mounted at or above the folder, the run is refused too, since that is a different filesystem; start a new job for it. `backup plan` prints an `ALLOW_ROOT_DEST` line, and `backup status` ends the destination line with `system disk (--allow-root-dest)`. On a destination that is on a mounted drive, the flag is unused; it is refused for a destination that isn't local.

The destination directory is dedicated to this job because new exclusions can delete matching destination files. Without `--exclude-file`, a new job creates an empty `exclude.txt` in its state directory; an existing job uses the exclusion file already bound to it. Add `--dest-mount /run/media/user/CARD` only if you want to state the expected mount explicitly. The wizard can prepare a mounted local destination.

<table width="100%"><tr><td width="62%" valign="top"><img src="images/model-transfer-progress.png" alt="Earlier live model transfer dashboard showing the source path, copy and verify route, Ventoy destination, progress bars, and four GGUF transfers" width="620"></td><td width="38%" valign="top"><strong>Source → destination at a glance.</strong><p>This earlier screenshot shows a four-file copy from the workstation to a mounted Ventoy card. The current dashboard puts meters and phase first, then the cyan source, amber action arrow, and green destination. It places selected-source or source-cleanup work on the source branch and destination checks below the destination path.</p><p>Run <code>erawan backup watch</code> to see the only running job. With no job running, it waits for one to start.</p></td></tr></table>

## Start and resume

Run:

```sh
erawan backup run /data/photos "$BACKUP_DEST"
```

The first path is the source and the second is the destination, as with `cp`. For scripts, `erawan backup run --source /data/photos --dest "$BACKUP_DEST"` remains valid. Provide both flags or exactly two positional paths; do not mix them. `--job photos` is optional. When omitted, the runner reuses a job already bound to the same resolved source and destination. Otherwise, it generates a name from their last path components plus the first ten hexadecimal digits of a SHA-256 hash of both full paths. This keeps the name stable across restarts and distinguishes similarly named directories. If several existing jobs match the same pair, specify `--job` to choose one.

The runner creates an empty exclusion file if needed. If you omit `--exclude-file`, it uses `exclude.txt` in the job's state directory, or reuses the file previously bound to that job. Run the same command to resume after an interruption. Only one runner can use a state directory at a time. The state directory preserves the source catalog and the processed cursor. A systemd user service can run the same command in `ExecStart`; use absolute paths in the unit and add `--require-mount` for a source that is itself a mount point.

The initial catalog is a snapshot of file names. Additions or removals in the source after that scan are not incorporated into this job's catalog. Keep the source stable while it runs. For a changed source tree, start a new job with a new state directory and destination prefix.

## Edit exclusions while copying

The exclusion file is UTF-8 text with one rule per line. Blank lines and lines beginning with `#` are inactive. Exact paths are relative to `--source`, use `/` separators, and preserve spaces literally. A trailing `/` selects a directory and its descendants. An exact path naming an existing directory also selects its descendants.

`glob:` enables slash-aware wildcards. `*` and `?` match within one path component; `**` must occupy a complete component and can span directories. Examples:

```text
downloads/incomplete/
glob:**/node_modules/
glob:**/.DS_Store
glob:**/*.part
#videos/large-file-to-review.mp4
```

The final example is disabled. Remove its leading `#` when you decide to exclude that file.

Copy a file's path from `erawan backup remaining --paths-only` when possible. Spaces can appear directly in an exclusion rule. If you paste a URL-encoded path such as `holiday%20photos.jpg`, the runner treats `%20` as a space only when there is no file literally named `holiday%20photos.jpg`. Keep every rule relative to the source: do not start it with `/` or include a `..` path component.

The runner checks the file every three seconds. If a new rule matches an active batch file, it interrupts and retries that batch with the new rules. Before the next batch, it deletes matching remote objects that were already uploaded, and the deletion appears in the log and dashboard. It never deletes local source files. It does not remove unrelated objects from the destination; use a dedicated prefix so the job has a clear boundary.

For an interactive review, press `m` in `erawan backup watch`. The file list uses the same size-sorted catalog as `erawan backup remaining`. Move with ↑/↓, `j`/`k`, PgUp/PgDn, Home/End; use ←/→ for long paths. Space marks files, Enter appends all marked paths to the job's exclusion file, and `1` appends the highlighted file at once. `r` refreshes the list; `m`, `q`, or Esc returns to the dashboard while keeping unsubmitted marks for this viewer session. The dashboard requires a second `q` before discarding those marks. The list displays the actual exclusion-file path and reports how many rules it wrote. It does not remove local source files.

On a wide terminal, the exclusion screen also shows the largest catalog directories beside the file rows. Press `t` to focus the directory tree, press `t` again for the proportional treemap, and press `t` once more to return to files. In a narrow terminal the tree and map use the full width. Enter opens a selected directory; `h` returns to its parent. Press `f` on a directory to preview its exact file count, source bytes, BATCH/QUEUED stages, and number of selectable file rules. `y` marks those existing exact files, then return to file focus and press Enter to write the rules. A directory mark does not add a wildcard or future-file rule. An offline saved symlink remains unselectable. These totals are eligible catalog bytes, not the browser's on-disk size scan.

With a truecolor terminal, the exclusion treemap shades each directory in a distinct color; direct files use slate. Rectangle area still shows the directory's share of the current catalog bytes. The directory names, byte counts, and glyph bars remain readable when truecolor is unavailable.

![Actual running exclusion review with a gradient catalog-byte treemap beside the file list](images/size-tree-gradient-exclusion-running.png)

This running example has 18 MiB in the current catalog: 7 MiB in `Videos/`, 3 MiB in `RAW/`, 2 MiB in `Exports/`, and 6 MiB in files directly under the root. The treemap reads that saved catalog; opening it does not rescan the source.

```text
📋 Remaining files · largest first
2,400 files · 180.0 GiB · 2 checked
Exclusion file: /home/user/photos.exclude
   SIZE       STAGE   EXCLUDE  PATH
›   6.2 GiB   BATCH   [ ]      camera/holiday/video-01.mov
    4.1 GiB   QUEUED  [x]      downloads/old-installer.iso
Enter exclude checked  r refresh  ←→ path  ? help
```

`BATCH` may already be transferring; a newly excluded remote copy is removed only after the runner processes the edit. On a completed job, the screen instead lists `INCLUDED` paths from the saved catalog. That label records backup selection, not independent proof that the remote object exists. You can mark paths while the source is offline, but the runner will apply those rules only when the source is mounted and the job runs again. Saved symlink entries cannot be selected while their source is offline because their original path cannot be confirmed.

```mermaid
sequenceDiagram
    actor User
    participant Rules as Exclusion file
    participant Runner as Backup runner
    participant Remote as R2 or S3 destination
    User->>Rules: Add or uncomment a rule
    Runner->>Rules: Poll for changes
    Runner->>Runner: Rebuild eligible file list
    Runner->>Remote: Delete matching uploaded objects
    Runner->>Remote: Continue copying eligible files
    Runner-->>User: Show deletions and revised progress
```

## Browse a source or destination during a backup

<table width="100%" style="width:100%;table-layout:fixed"><colgroup><col width="58%"><col width="42%"></colgroup><tr><td valign="top"><img src="images/location-browser.png" alt="Read-only live backup browser showing invented photo directories and files" width="600"></td><td valign="top"><strong>Inspect without stopping the copy.</strong><p>This example uses invented filenames. The browser shows one directory or object prefix at a time, with the exact selected path at the bottom. Open it from the running watcher or in a second terminal.</p></td></tr></table>

The browser is read-only. It lists one local directory or configured rclone remote directory immediately (a Google document in a Drive folder shows `no size`). Local paths also start a recursive metadata scan in a separate worker; the size tree and treemap appear when it finishes. Opening the browser does not pause the copy. Remote locations receive only the ordinary one-level listing until you explicitly start a recursive size scan or mark that remote unmetered. Run:

```sh
erawan directories browse /data/photos
erawan directories browse r2:example-backup/photos-2026
erawan directories browse aws-s3:example-backup/photos-2026
erawan directories browse --job photos --endpoint dest
```

With no location, `erawan directories browse` opens the sole active job if there is one; otherwise it shows a picker for local starting locations, configured remotes, and known jobs. `--job NAME` opens SOURCE and DEST tabs even for a stopped job. `--state-dir DIR` opens a job stored outside the named-job directory. Quote paths with spaces in the shell.

While `erawan backup watch` is open, press `s` to inspect SOURCE, `d` to inspect DEST, or `b` to open the job browser. The backup continues while the browser is open. Press Tab to switch endpoints, ↑/↓ or PgUp/PgDn to scroll, Enter or → to open a directory/prefix, and ← to go to its parent. Use `/` to filter the current listing; `n`, `S`, and `M` sort by name, size, and modification time. Press `p` only when you want a bounded text preview, `y` to copy the exact selected path if a clipboard tool is installed, `r` to refresh, and Esc to return to the watcher. In a standalone browser, `q` quits. A remote directory is an object-key prefix; an empty listing does not mean a physical directory was created. The browser does not edit exclusions or delete files.

The size scan shows a visible directory/file count and elapsed time while it runs; press `x` to cancel it. Completed local scans show directory sizes, a keyboard navigable size tree, and a treemap whose area follows logical bytes. Press `t` to move focus between the ordinary list, tree, and map. The selected item's exact path, byte count, and scan time appear above the footer. On a narrow terminal, `t` switches between the list and a full-width size tree. A link is not followed, and scanning stays on the selected filesystem. If a child cannot be read, the worker continues through readable siblings and labels the result **partial**; its sizes are lower bounds and the treemap covers reachable bytes only.

On a truecolor terminal, each top-level directory has a stable hue and a light-to-dark shaded tile; its descendants keep that hue. An amber border marks the selected tile. Tree bars show each item's share of its parent, while the printed percentage remains its share of the scanned root. Tile area and byte labels keep their existing meanings. Without truecolor, the browser keeps its Unicode-shaded map and bars.

On R2, S3, or another rclone remote, press `z` to review the exact prefix and the possible LIST request cost, then Enter to start the recursive metadata scan. The scan downloads no object content. Each remote prefix needs its own choice; `r` refreshes only the one-level remote listing. `x` cancels a running scan. The scanner limits its in-memory inventory to 250,000 entries and reports an error if a remote prefix exceeds that limit.

If an rclone remote is unmetered, run `erawan settings size-scan nas on` to make its recursive metadata scan automatic; use `off` to return to explicit scans and `show` to inspect the setting. This is stored per remote under `${XDG_CONFIG_HOME:-$HOME/.config}/erawan/size-scans.json`. `ERAWAN_AUTO_SIZE_REMOTES` remains an environment override for known unmetered remote names. R2 and S3 still require `z`, even if named in either setting.

![Actual running size tree and gradient treemap on a sparse-file fixture](images/size-tree-gradient-running.png)

This capture is from the running browser. Its fixture files have logical sizes of 72, 30, 12, and 6 GiB; the 120 GiB total and rectangles come from the metadata scan.

## Watch progress and review large files

```sh
erawan backup status
erawan backup watch
erawan backup remaining --limit 25
```

These shortened examples use invented filenames. A `erawan backup status` snapshot looks like this:

```text
Eligible paths  ████████████████████████▎░░░░░ 80.6%  1,000/1,240
Eligible bytes  ██████████████████▊░░░░░░░░░░░ 62.5%  25.0 GiB/40.0 GiB
Excluded: 12 paths; catalog cursor: 1,000/1,252
Byte ETA: ⏱ ~10m (⏲ around 2026-10-12 18:30; batch average 25.0 MiB/s)
Transferring now (1 active):
  ↑  64%  ▁▂▃▄          2.0 MiB/s  camera/video-001.mov
```

The path meter counts files only after rclone reports a successful transfer or a matching check of an existing destination file. A file that disappears from the active list after an error has not completed; the current batch retries it. The byte meter includes work in progress, so it can move while the path count stays still or fall back when a failed batch restarts.

When the destination already has a file, rclone may read both copies to decide whether any copying is needed. During that check, the transfer meter can stay at zero and the runner's terminal may print nothing until the batch finishes. `erawan backup watch` puts these files below the destination branch and shows a per-file bar for the current source or card read on Linux. That bar is the open file's read position, not a promise that the whole job is that far along. For example:

```text
Eligible paths  ██████████████████████████████ 100.0%  2/2
Phase: Final reconciliation · checking destination and copying changed files
╭─ 📁 SOURCE  /data/models
│  ╰─ Selected source paths ready
│       ╰──────────────→  RECONCILE
╰─ 💾 DEST    /run/media/user/CARD/models
   ╰─ ⌕ Checking 2 existing destination files against source:
      ⌕ DEST  47%  ████████▍░░░░░░░░░  dest read  model-14b.gguf
      ⌕ DEST  90%  ████████████████▏░  dest read  model-7b.gguf
```

`erawan backup watch` updates the same information in a terminal dashboard. The screenshot near the top of this guide shows the full layout; its footer looks like this:

```text
Live backup progress
...progress bars, ETA, active files, and recent uploads...
Updated 18:20:30  Lines 1-18/18  Col 1  arrows/PgUp/PgDn scroll  s source  d dest  b browse  m files  q quit
```

Start `erawan backup watch`. With one active job, it attaches automatically. Press `q` and start it again after installing viewer changes; an already open terminal keeps running the old code. Quitting the viewer leaves the copy running. With no active job, it waits for a new one rather than replaying an old completed dashboard. When several completed jobs exist, inspect one with `erawan backup status --job NAME`. During `verify_content`, the viewer shows successful checks as a verified-file meter and both sides' reads as a content-read meter. Source deletion, when requested, begins only after that check succeeds.

After the initial batches, the runner waits for 120 seconds without exclusion-file edits before its final reconciliation pass. During that phase, `watch` shows a one-second countdown and the expected reconciliation time. Another edit restarts the window. Use `--job NAME` or `--state-dir DIR` to select a specific saved job.

```text
Phase: Waiting for final exclusion edits
⏳ Final edit window  ████████▊░░░░░░░░░░░░░░░░░░░░░ 01:25 left · reconcile ~21:49:00 if unchanged
```

`erawan backup remaining --limit 25` starts with a summary and then lists the largest pending files. This is an abbreviated example; the actual rows use tab characters between columns:

```text
1,500 eligible files at or beyond cursor 1,000/2,752; 6.5 GiB of source data
Showing the 25 largest files.
SIZE       STAGE   PATH
   4.0 GiB QUEUED  camera/archive-2024.zip
   2.0 GiB BATCH   camera/video-001.mov
...
```

Use `erawan backup remaining --group-by-directory --limit 5` for top-level directory totals and proportional bars. That opt-in view reports all remaining catalog bytes in its header; `--limit` caps only displayed directory rows. The ordinary TSV and `--paths-only` output remain unchanged. The watch dashboard also shows the three largest pending directories when its saved size cache is available; that summary is prepared in a background worker and labelled with its saved catalog cursor.

These commands select the sole running job automatically, even when stopped jobs remain in state. With no active job, `erawan backup watch` displays a waiting screen and attaches when a job starts; it keeps waiting for another job after one stops. If several jobs are running, choose one with `erawan backup watch --job photos` (and likewise for `status`, `remaining`, `history`, or `deletions`). An explicit `--state-dir DIR` remains available for jobs stored elsewhere.

The watcher uses `q` or Ctrl+C to exit without stopping the backup. It shows eligible path and byte progress, a rough ETA, current file percentages and speed sparklines, recent uploads, and remote deletions. All active transfers are listed; scroll with the arrow keys or Page Up/Down when they exceed the terminal height. ETA uses the current batch average and can change substantially. Use `m` to edit exclusions from the watcher or edit the job's exclusion file in another terminal. For an existing job, `job.json` in its state directory records the exact exclusion-file path.

The remaining-file table is tab-separated: size is field 1, stage is field 2, and path is field 3. Its summary and header go to stderr. `BATCH` means rclone may already be transferring the file; `QUEUED` means it has not reached that batch. `--limit N` shows the N largest, while the summary still totals all eligible remaining files. `--paths-only` emits one relative path per line. `--checksums` adds SHA-256 as field 4 and reads the full contents of the displayed files; combine it with `--limit` before hashing large queues. `--paths-only` and `--checksums` are mutually exclusive.

For shell extraction, run `erawan backup remaining --limit 25 --paths-only`. To get only the last path component, append `| awk -F/ '{print $NF}'`. Filenames containing literal tabs or newlines are escaped in the table, so those rows need manual review before copying them into an exclusion file.

## Preview and selection limits

Run `erawan backup plan SOURCE DEST` before a new backup (add `--job NAME` to name the new job, as for `backup run`; the name shows in the quarantine path, and no saved state is read, so other jobs on the same source and destination do not matter; without it the command reuses the job already bound to the pair and refuses when several are), or `erawan backup plan --job NAME` for an existing catalog. The command reads the source, catalog, exclusion file, and job options without writing to the source, destination, or state directory. Its summary counts files and source bytes for `COPY_OR_SKIP`, `SKIP_SOURCE`, `DESTINATION_DELETE_CANDIDATE`, `VERIFY`, and optional `SOURCE_DELETE_CANDIDATE`. The TSV rows show the largest 50 actions by default; `--limit 0` prints all. Copy versus remote equality, and whether a destination deletion is needed, remain provisional until rclone checks the destination. A missing source file in an older catalog is shown as `MISSING_SOURCE` with a cached size when available.

`--one-file-system` skips nested directories on a different device in both the Python scan and rclone. The plan lists mount points skipped while a new catalog is built. Linux bind mounts on the same device are not detected by this option.

Set source selection limits on `run` with sizes such as `--min-size 10MiB --max-size 5GiB` and ages such as `--min-age 7d --max-age 12w`. Age is measured against the current catalog revision's saved reference time; `s`, `m`, `h`, `d`, and `w` mean seconds through weeks. A path outside a limit is treated like an exclusion: it is omitted from copy and verification, removed from eligible progress totals and `remaining`, and its already-uploaded destination object is selected for cleanup. `plan` shows the first rule that excludes each path. Once a selection limit is set for a catalog, use a new job to change it.

If an exclusion could delete many destination objects, start with `--max-prune-files N` and/or `--max-prune-bytes 10GiB`. Before each prune pass the runner inventories matching destination objects and logs the proposed count and byte total. It reserves them in a durable budget across retries and both prune phases; if either limit would be exceeded, status becomes `prune_paused` and the runner exits with code 3 without running that deletion pass. Review `erawan backup plan`, then rerun the same job with a larger limit if the deletion is intended. The limits are optional and remain off for existing jobs until set. Rclone's own per-invocation deletion caps provide an additional guard. If a systemd unit uses `Restart=on-failure`, add `RestartPreventExitStatus=3` so this deliberate pause does not restart automatically.

### Quarantine of replaced and excluded copies

By default Erawan deletes immediately: a changed source file overwrites its destination copy, and an excluded copy is deleted at the next prune pass. Nothing can undo either. Quarantine holds both for a period you choose.

`erawan backup run --quarantine-days 30` keeps each replaced version and each excluded copy for 30 days instead. Choose any whole number from 1 to 365; there is no default, and the wizard suggests 30. The value is saved with the job. Each rclone copy gets its own run folder named in UTC, such as `20261017T120412Z-0001`, and the old bytes land under `RUN/replaced/` at their original relative path. Both prune passes move excluded copies with `rclone move` into `RUN/excluded/`, again at their original relative path, using the same list of excluded catalog paths that the delete would use; nothing else under the destination prefix is moved. `--max-prune-files` and `--max-prune-bytes` cap these moves exactly as they cap deletions and pause before any move. A move is a copy followed by a delete, so an interruption can leave an object in both places; the next pass reuses the same run folder, skips the copy that already landed and finishes the delete. The folder sits beside the destination so rclone's overlap rule is met:

| Destination | Quarantine folder |
| --- | --- |
| `r2:will-backup/projects` | `r2:will-backup/.erawan-quarantine/JOB` |
| `/run/media/will/CARD/models` | `/run/media/will/CARD/.erawan-quarantine-JOB` |
| `sftp-box:backups/photos` | `sftp-box:backups/.erawan-quarantine-JOB` |

A destination at a bucket root, such as `r2:archive`, has no sibling and is refused: use a prefix such as `r2:archive/photos`. Docker destinations are refused too. Before copying, the restore preflight moves a disposable object into the quarantine folder and purges it. It pauses if the backend cannot move server-side, and on S3 it pauses on a versioned bucket, because a move then leaves the old version behind as well and holding can cost up to twice the storage; a noncurrent-version expiry rule is the better tool there, or rerun with `--accept-fidelity-loss` to proceed. At the end of each pass the runner purges whole run folders older than N days and journals each purge first. `status` reads a local index and prints, for example, `Quarantine: 30 days · replaced versions held: 312 objects · 7.4 GB · excluded copies held: 20,000 objects · 50.0 GB · oldest run 20261017T120412Z-0001`. `plan` lists what moves where, and marks excluded rows `DEST_QUARANTINE?` instead of `DEST_DELETE?`. `backup history` and `backup deletions` leave out the copy and delete lines of quarantine moves.

On a local or Docker source, a file whose size, timestamp, mode, owner or extended attributes changed joins the attribute refresh. With quarantine on, that refresh runs an ordinary copy first, which uploads content changes and holds their previous versions, and then re-sends with `--ignore-times` only the paths the first pass did not copy. Those have unchanged bytes, so they are not held, and no file is uploaded twice. The cost is one extra check per refreshed path.

#### List, restore and purge

`erawan backup quarantine list --job NAME` prints the held runs from the local index, newest first, and makes no request to the destination:

```
RUN                    REASON       OBJECTS      BYTES   HELD  EXPIRES (UTC)
20261017T120412Z-0002  excluded           2     2.0 KB    0 d  2026-11-16
20260921T120412Z-0001  replaced           1     1.5 KB   26 d  2026-10-21
2 runs · 3 objects · 3.5 KB · next purge 2026-10-21 (1 objects)
```

Add a glob in the exclusion file's syntax, such as `'notes/**'`, to list the matching held objects with their runs.

`erawan backup quarantine restore --job NAME [--run RUN] 'GLOB'` moves matching excluded copies back to their original paths in the destination, checks each by size, and reports `✓ N objects (SIZE) moved back to DEST/ · checked by size`. It changes nothing and explains why when:

| Situation | Message |
| --- | --- |
| A rule in the exclusion file still matches | `✗ models/llama-7b.gguf still excluded by rule exclude.txt:14 models/` followed by `The next pass would move it straight back into quarantine. Edit the rule, then rerun.` and `restored 0 of 61 objects · nothing changed`. A size or age limit is named the same way. |
| A replaced version matches and `--to` is missing | `✗ 1 replaced versions match. Replaced versions are never moved back in place: the next pass would overwrite them with the current source file. Add --to DIR to copy them out; nothing changed.` |
| The same path is held in several runs and `--run` is missing | `✗ drop.log is held in 2 runs: RUN1 (excluded), RUN2 (excluded)` followed by `Choose one with --run RUN; erawan backup quarantine list GLOB shows every copy. Nothing changed.` |
| The job's backup pass is running | `✗ A backup pass for NAME is running. Restore and purge wait until it stops; nothing changed.` |

A live object already at the target is skipped with `! N skipped: a live object already exists there. --force quarantines the live copy first`; `--force` moves that live copy into a new run's `replaced/` tree, then restores. `--to DIR` copies held files out instead, replaced versions and excluded copies alike, and leaves the quarantine copies to expire on their date.

`erawan backup quarantine purge --job NAME --run RUN`, `--older-than DAYS` or `--all` lists the run folders it would delete and changes nothing; add `--apply` to delete them permanently. Restore and purge hold the job's runner lock, so a backup cannot start until they finish. If `JOB_STATE/quarantine.sqlite3` is missing or unreadable, all three commands stop, say so and print the command that rebuilds it:

```
✗ The quarantine index ~/.local/state/erawan/photos/quarantine.sqlite3 is missing or unreadable (no such file).
Held objects are still under the quarantine folder on the remote. Rebuild the index with:
  erawan backup quarantine reindex --job photos --apply
```

#### Reindex

`list`, `restore`, `purge` and `status` read only the local index. `erawan backup quarantine reindex --job NAME` lists the quarantine folder once, read-only, and compares it with the index. Nothing is moved, copied or deleted on the destination. It reports four outcomes:

| Outcome | Meaning | With `--apply` |
| --- | --- | --- |
| adopted | in the bucket, not in the index | added with the listed size |
| expired | in the index, gone from the bucket (a lifecycle rule or a manual delete) | dropped; a run with nothing left is closed |
| resized | in both, sizes differ | the index takes the bucket's size |
| unrecognized | not under `RUN/replaced` or `RUN/excluded`, such as a probe leftover or a stray file | counted, never indexed, never touched |

Without `--apply` it prints a preview and leaves the index unchanged. With `--apply` it writes the index and journals one `reindex` event, printing for example `✓ index updated: expired 3 · adopted 2 · resized 1 · unrecognized 4 (journaled as one reindex event)`. A missing index is created. An unreadable one is renamed to `quarantine.sqlite3.corrupt-STAMP`, never deleted, and a new index is built from the listing. A run the index marks purged but whose files are still in the bucket, for example after a purge that failed halfway, is held again. Past move lines are not rebuilt, so `backup history` and `backup deletions` may show the delete half of an old quarantine move, and a prune move retried after a lost index starts a new run folder, holding that object twice until both expire. Reindex refuses while the job's backup pass runs, and it never runs on its own. A noncurrent version on a versioned bucket is not listed, so it is not adopted. The listing costs one LIST request per 1,000 held objects.

#### Cost and provider expiry

With quarantine on, `erawan backup plan` adds a dated estimate after the what-moves-where lines, for example on R2:

```
COST	Cloudflare R2 Standard · prices dated 2026-10-17
  storage	up to 50.0 GB held 30 days = 50.0 GB-months × $0.015	$0.75
  requests	up to 20,000 server-side copies × $4.50 per million	$0.09
  deletes	free
  extra for this pass	up to $0.84	immediate delete: $0.00
  replaced versions	not known before the pass; they add storage in proportion to churn
  Ignores the free tier (10 GB-month and 1 million Class A requests a month). Excluded copies are counted as if all are at the destination. Held objects are purged 2026-11-17.
```

Only Cloudflare R2 Standard and AWS S3 Standard in `us-east-2` are priced, from a table dated 2026‑10‑17 with 1 GB taken as 10^9 bytes and no free tier. Any other AWS region, any other backend and a local destination show bytes and days only, marked unpriced, which is not a sign of high cost. The excluded figure is an upper bound because `plan` does not look at the destination. Replaced versions cannot be known until rclone compares files, so `plan` does not price them; it quotes what the index already holds. An object larger than 4.656 GiB is copied in parts, and the request count includes one request per part.

`erawan backup quarantine lifecycle --job NAME --print` prints an S3 lifecycle rule that expires `.erawan-quarantine/JOB/` after the retention period, for R2 and S3 destinations only. Erawan never applies it and makes no network call. Putting a lifecycle configuration replaces the bucket's whole rule set, so save the existing rules with `aws s3api get-bucket-lifecycle-configuration` and merge first. Age counts from `LastModified`, which a quarantine move resets, so the period runs from quarantine time. The provider then deletes held objects on its own: `quarantine list` can still show an object the provider has expired, and restoring it fails its size check with a message saying so. Run `erawan backup quarantine reindex --job NAME --apply` to drop expired objects from the index.

Local destinations such as an SD card default to 4 transfers and 8 checkers. R2 and S3 default to 16 transfers and 32 checkers. `--transfers N`, `--checkers N`, and `--bwlimit 8M` (or a [rclone bandwidth timetable](https://rclone.org/docs/#--bwlimit-bwtimetable)) override these settings; the active values appear in `status` and `watch` and are saved with the job. `events.jsonl` in the job state records confirmed per-file copies, destination deletions, quarantined replaced versions, quarantine purges, completed verification, and source deletions with endpoint paths and byte counts when known. Deletion byte counts may be unknown when rclone does not report them and the source file is gone.

### Run windows

`--window` limits when a job copies and verifies, on the 24‑hour clock:

```bash
erawan backup run --job photos --window "22:00-07:00"
erawan backup run --job photos --window "Mon-Fri 22:00-07:00; Sat-Sun 00:00-24:00" --zone Asia/Bangkok
```

- A window may cross midnight; it belongs to the day it starts, so `Fri 22:00-07:00` runs Friday night into Saturday morning. Days are `Mon` to `Sun`, as ranges (`Mon-Fri`) or lists (`Mon,Wed`). `24:00` may end a window.
- The window is read in the job's IANA zone. `--zone` sets it; otherwise the host's zone (from `TZ` or the `/etc/localtime` link) is saved when the window is first set, and a later change of the machine's zone does not move it. If the host's zone cannot be read, the run refuses and asks for `--zone`.
- Outside the window no rclone copy or check starts. `status` and `watch` show `waiting_for_window`, the next opening in local time with UTC beside it, and what stopped the last run. Restarting the runner computes the same answer from the saved options.
- Inside the window each copy gets `--max-duration` for the time left. `--window-end soft`, the default, starts no new files after the close and lets the running ones finish; `--window-end hard` stops them at once. rclone's exit 10 then means the window ended, not a failure, and the job waits instead of retrying after 60 seconds.
- Verification is stopped by the runner at the window's end; the next window repeats the final copy and the verification. A window that closes during verification leaves the source untouched.
- Stopping ends the running files, and they restart from the beginning in the next window; finished files are never sent again.
- Pruning, the journal and quarantine moves and purges are not gated.
- `plan` prints a `WINDOW` line and, with a window, an `OVERSHOOT` line: the largest remaining file divided by a fixed `--bwlimit`. With no fixed rate it prints *unknown* and says why.
- `--window off` removes a saved window. The wizard asks for the window, zone and end mode in its "When may this job transfer?" step.

### Daily cap

`--daily-cap SIZE` limits how much a job copies per local calendar day in its zone:

```bash
erawan backup run --job photos --daily-cap 50GiB --zone Asia/Bangkok
```

- The day is the job's `--zone` calendar day; the zone is chosen as for a window and saved with the job. `--daily-cap off` removes the cap.
- The runner sums the bytes of confirmed copies in `events.jsonl` for today, from the copy batches and the final copy. Quarantine's held copies and verification do not count. A restart counts again from the journal.
- Each copy gets `--max-transfer` for what is left, with `--cutoff-mode cautious`: rclone does not start a file that would not fit. rclone's exit 8 then means the cap is used, not a failure; `status` and `watch` show `cap_reached`, today's use, and when copying resumes in local time and UTC.
- While a cap is set, copies run one file at a time (`--transfers 1`); the saved `--transfers` is kept and `plan` and `status` show the override. Measured on rclone 1.75.1 with the local backend, `cautious` holds the cap only that way: with 4 transfers it sent 16 MiB against a 6 MiB cap and exited 0. Cloud backends are not measured.
- Copying resumes at the next local midnight, or, with a window, at the first moment that is both a new day and inside the window. Changing the cap takes effect immediately; an unchanged cap stays spent until local midnight, across restarts.
- A file larger than the whole cap never transfers, and rclone ends the pass there. `plan` names such a file, and a day that ends `cap_reached` with nothing copied says "the next file does not fit the daily cap". Raise the cap or exclude the file.
- **Limit:** the sum counts completed files only, so bytes sent for a file later cut off are not counted. With a metered link, prefer `--window-end soft`. A window that crosses midnight draws on two days' caps.
- With a window, a soft end passes `--max-duration` as before; a hard end is enforced by the runner, which stops rclone at the window's end, because rclone has one cutoff mode for both limits.
- Verification, pruning and quarantine moves and purges are not capped. An `ssh://` destination refuses the cap.
- After a window or cap stop, files already copied are not re-sent on the next day.

### Multipart uploads to S3 and R2

For a destination of rclone type `s3` (AWS S3, R2 and other S3-compatible stores), two job options shape multipart uploads:

```bash
erawan backup run --job photos --chunk-size 16MiB --upload-concurrency 8
```

- `--chunk-size SIZE` is the part size, 5 MiB or more (S3's minimum part size; rclone also refuses less). `--upload-concurrency N` is how many parts of one file are sent at once, 1 or more. Unset, rclone's defaults apply (5 MiB and 4) and no flag is passed. `off` removes a saved value. Any other destination refuses both options.
- They reach copies only, as `--s3-chunk-size <bytes>B` and `--s3-upload-concurrency N`: rclone reads a bare `--s3-chunk-size` number as KiB (measured: `5000` is 4.883 MiB), so Erawan passes bytes. Quarantine moves and purges, listings and verification never get them.
- rclone buffers that many chunks for each file it uploads in parts, so the extra memory is transfers × chunk × concurrency. With 16 transfers: 5 MiB × 4 is 320 MiB, 16 MiB × 8 is 2.0 GiB, 64 MiB × 4 is 4.0 GiB. Under a daily cap copies run one file at a time, so the figure uses 1 transfer.
- `plan` prints a `MULTIPART` line with the figure and `MemAvailable` from `/proc/meminfo`, the wizard shows the same line and repeats it in its review, and `backup run` checks it before it writes or starts anything. Above 1 GiB is a warning. Above a quarter of `MemAvailable` the run refuses unless `--accept-memory` is passed; that override applies to one run and is not saved. `plan` prints the refusal and still exits 0. If `MemAvailable` cannot be read, the figure says so and nothing is refused. rclone's defaults are shown but never refused.
- `rclone help flags` lists `--s3-max-upload-parts` (default 10000), and the [rclone S3 page](https://rclone.org/s3/) says rclone raises the chunk size for a large file of known size to stay under that many parts. Erawan does not measure or change that.
- A larger chunk means fewer requests, but a failed part sends more bytes again. Nothing here makes a stopped upload resume.

### Storage class: Infrequent Access on S3 and R2

```bash
erawan backup plan --job archive --storage-class STANDARD_IA
erawan backup run --job archive --storage-class STANDARD_IA
```

- `--storage-class` takes `STANDARD`, `STANDARD_IA` or `off`, and is saved with the job like `--chunk-size`, so a later run without the flag keeps it. `off` removes it. Unset, no flag is passed and objects take the remote's or the bucket's default, which for R2 is Standard. Any other destination refuses the option.
- It reaches copies only, as `--s3-storage-class <class>`. Quarantine moves, listings and verification never get it.
- R2 Infrequent Access is $0.01 per GB-month against $0.015 for Standard, with no free tier, a 30-day minimum storage duration and $0.01 per GB retrieved ([R2 pricing](https://developers.cloudflare.com/r2/pricing/), checked 2026-10-30). `plan` prints a `STORAGE_CLASS` line with the monthly cost of the selected bytes and a warning for each of these:
    - `--verify-mode content` reads every selected byte back, once per verification, at the retrieval price; `hash` and `size` read nothing. With `--delete-source-after-verify` content is required, and the warning says so.
    - Objects replaced or pruned within 30 days are billed for 30: shown when `--quarantine-days` is unset or under 30.
    - A job under 10 GB on R2 costs more than in Standard, which has a free 10 GB-month.
- Dollar figures are given for Cloudflare R2 only; another S3 provider gets the same warnings without prices.
- Changing a saved class does not rewrite what is already uploaded: the destination holds both, and nothing reports which is which. `plan` and the run log say so. `run` logs `Storage class: …` and records it in `status.json`.

### Interrupted uploads: `backup partials`

`erawan backup partials --job photos` lists what interrupted uploads left behind. It is read-only unless `--cleanup --apply` is given.

Live tests on S3 and R2 with rclone 1.75.1 and a 2 GiB file found no cross-process upload resume. `SIGKILL` left parts even with default settings. `SIGTERM` and hard duration cutoff aborted parts by default; `--s3-leave-parts-on-error` retained them, but every rerun still sent the full file and left those parts behind. Soft cutoff finished the object before stopping, so its rerun sent zero bytes. The original 16-case measurement record remains in the private home-workspace archive.

- **R2 and S3** (rclone type `s3`): unfinished multipart uploads under the job's destination, from `rclone backend list-multipart-uploads`, with key, start time (UTC) and age. rclone reports no part count or size for them, so held bytes are shown as not reported and are not priced; held parts are billed as stored. If the credentials cannot list uploads (for example AccessDenied), the report says **unknown** and that this is not a statement that none exist.
- **Local folders, SFTP and other rclone remotes**: rclone's temp files, `<final name>.<8 hex digits>.partial` beside where the file would land, older than `--older-than`, with count and bytes. Measured on the local backend: a copy killed with `SIGKILL` leaves one; `SIGTERM` and a clean failure leave none, and rclone never leaves a partial file under the final name.
- `--older-than DURATION` (default `24h`, at least `1h`) sets which ones count. `--cleanup` previews what would go, with the count; `--cleanup --apply` removes it, as `backup quarantine purge` does with `--apply`. Cleanup waits while a backup pass for the job runs, and journals one `partials_cleanup` event in `events.jsonl`.
- On an object store, cleanup runs `rclone backend cleanup -o max-age=…`. A live S3 test with rclone 1.75.1 showed that targeting `photos` also aborted `photosynth`, while preserving `other`: the match is a string prefix, not a directory boundary. Erawan therefore retains its conservative guard: it first lists the whole bucket and refuses when any upload older than the threshold lies outside the job's destination.
- Cleanup success requires a follow-up listing confirming that the selected uploads are gone. A failed listing reports removal as unverified; remaining uploads report incomplete cleanup. Only confirmed removals are journaled.
- Removing an upload or a temp file means that file starts again from the beginning on the next pass; finished files are never sent again. Nothing here resumes a stopped upload.
- Cloudflare documents an automatic abort after 7 days **by default**, with custom lifecycle policies able to change it. S3 retains unfinished uploads until completion, explicit abort, or an applicable abort lifecycle rule. These are provider policies, not a claim that this test waited seven days. [R2 multipart lifecycle](https://developers.cloudflare.com/r2/objects/upload-objects/#incomplete-upload-lifecycles), [S3 incomplete-upload lifecycle](https://docs.aws.amazon.com/AmazonS3/latest/userguide/mpu-abort-incomplete-mpu-lifecycle-config.html).

## Completion and restore

After the catalog batches, the runner waits about two minutes for exclusion edits to settle. It then performs a full eligible-file copy, deletes excluded catalog objects from the destination, and verifies eligible files by default. `--verify-mode auto` (the default) uses `rclone check --download --one-way` for local destinations, reading and comparing both copies. R2 and S3 use `rclone check --one-way`, comparing sizes and available hashes without downloading all objects. `--no-verify` skips the check and labels completion accordingly. [Rclone's check reference](https://rclone.org/commands/rclone_check/) describes these modes.

| Verification mode | What is compared | Typical use |
| --- | --- | --- |
| `auto` | Full content locally; size and available hashes in cloud | Default |
| `size` | File lengths only | Fastest check, but cannot detect same-size corruption |
| `hash` | File lengths and hashes where the backend supplies usable hashes | Cloud check without a full download; may fall back to size |
| `content` | Every byte of both copies via `--download` | Strongest comparison; cloud reads can take time and incur charges |
| `--no-verify` | No final comparison | Only when intentionally accepting an unchecked copy |

Choose a level with `--verify-mode content`, for example. Source deletion requires `content`; `--delete-source-after-verify` automatically selects it from `auto` and rejects an explicit `size` or `hash` choice.

The verification phase has its own progress meters. For a local copy, the display looks like this while the four files are being read:

```text
Eligible paths   ██████████████████████████████ 100.0%  4/4
Eligible bytes   ██████████████████████████████ 100.0%  15.7 GiB/15.7 GiB
✓ Verified files ███████▌░░░░░░░░░░░░░░░░░░░░░░ 25.0%  1/4
↔ Content read   █████████░░░░░░░░░░░░░░░░░░░░░ 30.0%  9.4 GiB/31.5 GiB
🔍 Verifying by full content comparison; current check is in progress
```

For cloud hash checks, the verified-file meter appears without the content-read meter. Wait for `complete` before relying on the backup. Check the runner and rclone logs in the state directory if the job retries or reports an error.

To reclaim workstation space automatically, add `--delete-source-after-verify` to `erawan backup run ...`. It is off by default. This option forces the full content comparison even for R2 or S3, writes a deletion journal in the job state, then removes the verified source files. A restart resumes an interrupted deletion from that journal. The option removes files in the selected source tree; other hard links outside that tree still occupy space. Use it only when the destination is intended to be the retained copy and account for cloud download time and charges. The source directory itself is preserved.

To restore into an empty directory, use `rclone copy --links --metadata "$BACKUP_DEST" /restore/photos`, then inspect the result before replacing any live files. The `--links` option restores symlinks from `.rclonelink` objects; `--metadata` requests supported file and directory attributes. Check the saved fidelity report first and review the restored permissions, links, and ownership.

## Compare and consolidate selected directories

This workflow exposes duplicate-content opportunities within the directories you choose. The comparison proves matches with complete SHA-256 hashes, including files stored under different relative paths. You can then choose one KEEP location, review what still needs copying, and decide whether fully accounted-for local FROM directories should be removed after verification. The displayed logical byte coverage is not an estimate of physical space reclaimed. To find identical files anywhere under one or more roots, use [Find duplicate files](#find-duplicate-files).

Choose at least two directory roots. `erawan directories compare` opens a picker: highlight a directory and press `c` to add it, repeat for the other roots, then press `g` to compare. In `erawan directories browse` or the watcher's browser, `c` also collects roots and `g` starts the comparison. Use `x` to remove a selected root. The summary shows a classified byte map for each root and offers `t` for its navigable directory tree and larger map, `1` for relative paths, `2` for same content at different paths, `3` for directional pairwise coverage, `4` for gaps, and `k` to choose a KEEP root. In the size view, Tab changes roots, Enter opens a directory, and `h` returns to its parent. In relative paths, use `/` to filter and Enter to inspect complete root paths and hashes. The map distinguishes covered elsewhere, unique or unverified, and same-path conflict bytes; it does not estimate reclaim. A remote comparison reads complete object content where needed and may incur read or transfer charges; there is no advance cost estimate yet. Press Esc during the progress screen to cancel the scan.

On a truecolor terminal, green means verified coverage, blue means unique/unverified or planned copy, amber means a peer or keep-both copy, and red means conflict. The category words and glyphs carry the same meaning without color. The subtle shade inside each tile is decorative; only the tile's area and displayed byte total encode size.

![Actual running comparison size view showing covered and conflict bytes for a KEEP root](images/size-tree-gradient-compare-running.png)

This running comparison shows a 6 MiB KEEP root: 5 MiB covered elsewhere and 1 MiB in conflict. The map is a classification of the completed comparison, not a new scan or a space-saving estimate.

Supply roots directly to print results without using the picker when output is piped. `--json` saves exact paths, full SHA-256 values that were calculated, coverage, and conflicts; its output path must be outside all selected local roots. `--no-content-matches` skips the moved or renamed content pass; reported coverage may then be understated. An empty remote prefix is rejected because a missing prefix can produce the same empty listing.

```sh
erawan directories compare /data/photos /mnt/old-disk/photos
erawan directories compare /data/photos r2:example-backup/old-photos --json /tmp/photos-compare.json
erawan wizard --workflow consolidate --root /data/photos --root /mnt/old-disk/photos --keep /data/photos
```

Choose one KEEP root and pass each other root as `--from`. The default consolidation command only prints a plan. It identifies entries already in KEEP, entries shared by FROM roots, missing paths to copy, conflicts, and low overlap with KEEP. Existing KEEP entries are never replaced. `--apply` copies missing paths into a local KEEP, or ordinary files into a configured AWS S3 or Cloudflare R2 KEEP prefix, and re-reads complete retained content for SHA-256 verification. The object-store route uses a conditional single-request create, stages one source file at a time in private journal-adjacent state, and accepts files up to 5 GB. It requires an existing nonempty KEEP prefix for inventory. Empty directories, symlinks, special files, Docker sources, and other remote KEEP backends stay blocked on this route. Unresolved conflicts keep their FROM root in place.

```sh
erawan directories consolidate --keep /data/photos --from /mnt/old-disk/photos
erawan directories consolidate --keep /data/photos --from /mnt/old-disk/photos --apply
```

The interactive merge summary shows the gross bytes in each FROM root, split into already in KEEP, planned copy, copy supplied by another FROM, keep-both copy, and unresolved conflict. Press `t` for its directory tree and larger map. These are logical source bytes, not verified space savings. Conflict resolution, full apply verification, and the separate removal gate still decide whether a FROM root can be deleted.

![Actual running merge impact view showing planned copy, already in KEEP, and unresolved conflict bytes](images/size-tree-gradient-merge-running.png)

In this running example, the 18 MiB FROM root contains 12 MiB planned copy, 5 MiB already in KEEP, and 1 MiB unresolved conflict. Source removal is OFF; the blue copy tile does not mean the copy has completed.

For a reviewed file, symlink, or directory conflict, press `2` on the interactive merge plan, choose the conflict, and press Enter to assign a fresh keep-both path. A directory choice moves its entire incoming subtree. For a repeatable CLI run, save a JSON list of keep-both paths and pass it to both plan and apply. `source` is the one-based FROM index shown in the plan, `path` is its original relative path, and `target` is a **new** relative path inside KEEP. The tool rejects an occupied, colliding, or unsafe target.

```json
[{"source": 1, "path": "video/final.mov", "target": "video/final-from-old-disk.mov"}]
```

```sh
erawan directories consolidate --keep /data/photos --from /mnt/old-disk/photos --resolution-file /tmp/photos-resolutions.json
erawan directories consolidate --keep /data/photos --from /mnt/old-disk/photos --resolution-file /tmp/photos-resolutions.json --apply
```

Source removal is a separate option. Local FROM removal into a local KEEP runs only after every entry has a verified retained counterpart and identity checks pass. Metadata differences block removal unless you explicitly add `--accept-metadata-loss` after reviewing the plan. A versioned AWS S3 FROM can remove only the exact current object versions whose bytes match the inventory and the retained KEEP objects; it also requires `--accept-metadata-loss`. Older S3 versions and any newly written version remain; if either makes the source key visible after deletion, the command reports a blocker instead of claiming that source removal finished. Cloudflare R2, other remote FROM backends, Docker FROM, and local FROM removal into object-store KEEP remain blocked. An apply journal is written under `~/.local/state/erawan/merges/` by default; `--journal PATH` selects a path outside all roots. If local per-entry removal stops, rerun the same consolidation command, resolution file, and journal path. If local root completion or AWS version deletion is interrupted, `--recover-journal PATH` rechecks retained bytes and closes or continues the recorded operation. Keep the journal until all removals and recovery are complete.

```sh
erawan directories consolidate --keep /data/photos --from /mnt/old-disk/photos --apply --delete-sources-after-verify
erawan directories consolidate --recover-journal /path/to/journal.json
```

After `--apply`, the CLI prints the run ID and durable journal path. The interactive result screen offers **Generate report**, then **HTML** or **JSON**. From the CLI, use the printed journal path:

```sh
erawan directories report --journal /path/to/journal.json --format html
erawan directories report --journal /path/to/journal.json --format json
erawan directories report --journal /path/to/journal.json --run RUN_ID --format json --output /path/to/outcome.json
```

The default is HTML. Each invocation creates a new private mode-0600 file beside the journal and prints its path; an explicit `--output` must be outside all selected local roots and cannot replace an existing file. `--run` selects an earlier apply attempt from a journal that holds several runs. The report lists each FROM root, actual copied and verified entries, blockers, source-removal results, and entry-level outcomes. **Complete** means the selected attempt returned without blockers, **partial** means it returned with blockers, and **interrupted** means it has no durable end record. Verification describes retained content at apply time; it is not a fresh integrity check or a physical-space-savings estimate. Metadata removal checks and an accepted loss override are reported separately from content verification. Reports require the new run-scoped journal format; an older journal cannot provide an outcome report and cannot be reused for a new apply. Choose a fresh `--journal` path for a new consolidation.

`erawan directories consolidate --json FILE` writes the **pre-apply plan**. It does not record actual copying or removal. For automation, use `directories report --format json` to export observed outcomes.

The wizard's consolidation route reviews the same plan and prints shell-quoted apply and later HTML/JSON report commands. It does not start a consolidation or generate a report itself.

## Find duplicate files

`erawan directories duplicates` looks for files with identical content anywhere under the local directories you name, not only at matching paths across a pair of roots. The scan is read-only: it never deletes, moves or links anything. A reviewed report can then link or delete marked copies, as described in [Link reviewed copies](#link-reviewed-copies). Name at least one root; a whole disk is scanned only when you name `/` yourself.

```sh
erawan directories duplicates ~ --text --limit 20
erawan directories duplicates ~ --json /tmp/home-duplicates.json
erawan directories duplicates /data/photos /mnt/old-disk/photos --prefer /data/photos --text
```

The scan is a funnel, and only its last stage reads whole files:

1. **Walk.** Each root is listed with `os.scandir` without following symlinks or entering another device. Each inode is recorded once with every path that reaches it, so hard-linked paths are aliases of one file. Files smaller than `--min-size` (default 1 MiB; `64K`, `1M` and `1G` use binary units) are counted but not kept.
2. **Size groups.** Sizes held by fewer than two inodes are dropped.
3. **Sample.** A BLAKE2b digest of the first and last 64 KiB of each remaining file drops those whose sample matches nothing.
4. **Complete SHA-256.** Every file that still matches is read in full, with the same identity checks as the comparison. A file that changes while it is read is left out and listed as skipped. Only groups whose complete digests match are reported.

Each group keeps one copy by a fixed policy: the earliest listed root, then a path under the first matching `--prefer PREFIX`, then the oldest modification time, then the fewest path components, then lexical order. A group's reclaimable bytes are its size times the number of other inodes; hard-linked aliases already share their blocks and are never counted. A directory's total is the size of the non-kept copies below it, so the top-level totals add up to the headline figure. A duplicate file stored directly in a root is listed as its own top-level entry. All figures are logical bytes; the space actually freed later depends on the filesystem.

`--text` prints the funnel counts, the directories holding the most reclaimable bytes, the largest groups with the kept copy marked `★` and hard-linked aliases marked `=`, the hard-link and skipped counts, and the pair of sibling directories that share the most verified bytes, with the `directories consolidate` command that would review them. `--limit N` sets how many groups are printed (default 10; 0 prints all) and `--show-skipped` lists unreadable entries and files that changed while hashing. Long paths are shortened in the middle to the terminal width.

Without `--text` or `--json` on a terminal, the command opens an interactive review. While the scan runs, the screen lists the four stages with their counts and times, and during the complete hash it shows bytes read, the read rate, the time left and the file being read. Esc cancels the scan and discards the partial result. The result screen shows a map whose tile areas are the reclaimable bytes under each top-level directory, the largest groups with their kept copies, and the biggest sibling pair. Its keys are:

| Key | Action |
| --- | --- |
| ↑ ↓ | Select a group |
| Enter or `1` | List every member path with its inode, link count and modification time |
| `a` | Cycle the selected group's action: none → link → delete → none, skipping unavailable deletion. Container image layers are never offered, and the reason shows on the group's line |
| `L` | Mark every `store` group for link |
| `2`, `3` | Reclaimable bytes for every directory, where `a` cycles actions for groups with a copy under the selected directory (again clears them); sibling pairs by shared bytes |
| `t` | Navigable directory tree and larger map of reclaimable bytes |
| `k` | Choose the kept copy for the selected group; totals are recomputed |
| `p` | Set a prefer prefix and re-apply the policy without rescanning; copies chosen with `k` stay |
| `w` | Write the reviewed JSON with its marks, under the same rules as `--json`, and show its `--apply --dry-run` command |
| `c` | Print the `directories consolidate --keep A --from B` command for the pair that shares the most verified bytes; it is printed again when you quit |
| Esc | Quit |

The wizard's **Find duplicate files** route asks for the roots and a minimum size, then opens the same review. `erawan wizard --workflow duplicates --root ~/docs --min-size 1M` skips the menus for the roots.

`--json FILE` writes every group and member: `version` (2), `roots`, `min_size`, `policy`, `stages`, `groups` with `sha256`, `size`, `reclaimable`, `keeper`, `action` (`link` or `null`), `tag` and `members` (each with its path, device, inode, link count, mtime, ctime and tag), `directories` with `path`, `kind`, `reclaimable` and `groups`, `pairs`, and `skipped`. The file must be outside every root. It is created with mode 0600 and the command refuses to replace an existing file.

Remote and Docker roots are not supported by this scan, and nested or overlapping roots are refused. There is no hash cache, so each run reads the candidate files again. To reclaim space between two directories, review the printed `directories consolidate` command; whether two trees should become one is your decision.

### Link reviewed copies

Mark groups in the review, write the report with `w`, preview it, then apply it:

```sh
erawan directories duplicates ~
erawan directories duplicates --apply /tmp/dups.json --dry-run
erawan directories duplicates --apply /tmp/dups.json
erawan directories duplicates --undo JOURNAL --run RUN_ID
```

Each group carries a tag computed from its paths during the scan: `store` for git objects, Terraform providers, package caches and other content that tools never rewrite in place; `build` for untracked `build/`, `.scratch/`, `target/` and similar output; `tracked` for files tracked by git in their work tree, from one `git ls-files` per repository; `container` for container runtime storage; and `other`. In the review, `a` cycles the selected group's action through none, link, delete and none, `L` marks every `store` group for link, and in the by-directory view (`2`) `a` cycles actions for groups with a copy under the selected directory. The header shows the marked totals by tag. Nothing is marked by default, and nothing changes until `--apply`.

`--apply REVIEWED.json` checks every marked copy in a preflight over all marked groups, and again immediately before that copy changes:

| Rule | Link | Delete |
| --- | --- | --- |
| Keeper and copy still have their scan identity: device, inode, size, mtime and ctime | required | required |
| The complete SHA-256 of the keeper and of the copy, read just before the change, equals the report's digest | required | required |
| Every path of the copy's inode is in the group, so the link count equals the paths found | required, otherwise nothing is freed | required |
| Same filesystem, owner and group, mode apart from write bits, and extended attributes | required | not required |
| The copy differs from the keeper only in mtime | allowed; the path takes the keeper's mtime | allowed; original mtime journaled |
| Inside container runtime storage (`containerd/`, `containers/storage/`, `overlay2/`) | refused | refused |
| Copy is tracked by Git or in a Git object store | allowed | refused |

A copy that fails a rule is refused with its reason, such as `changed since the scan`, `execute bit differs` or `links outside the group`, and nothing happens at its paths. A hand-edited report can only narrow what happens. `--dry-run` prints the plan and changes nothing: the copies to link or delete and their bytes, each refusal, the copies whose mtime will change, the keepers that become read-only, how much the run reads, and the free space now and after.

**Linked files are read-only.** Before a group's first link, the keeper's write bits are cleared and its original mode is journaled, so every path linked to it is read-only from the moment it appears. A plain `cp` or an in-place save onto a linked path fails with `Permission denied` instead of silently changing every copy. `cp -f`, `git checkout` and compilers that write a new file replace the path and end its sharing; the other copies keep their bytes. Each copy is linked to a temporary `.erawan-link-RUN-N` name in its own directory and renamed over its path, so the path always exists and always holds the same bytes. A copy with several hard-linked paths in the group has each path relinked.

The journal is an append-only `events.jsonl` with one `fsync` per event, beside a snapshot of the reviewed report, under `~/.local/state/erawan/duplicates/<roots digest>/` (under `$XDG_STATE_HOME` when it is set; `--journal FILE` chooses another file). While a run is in progress, Ctrl-C stops it after the current copy. Rerunning the same `--apply` resumes the run, removes temporary link names it left behind, and prints `Nothing left to do` once every copy is done. The summary ends with the run ID, the journal path and the exact undo command.

`--undo JOURNAL` reverses one run, last change first; `--run RUN_ID` chooses the run, and the latest run is the default. Each linked path becomes an independent copy again: the shared bytes are copied to a temporary file in the same directory and fsynced, the original mode, owner, group, mtime and extended attributes are restored, the SHA-256 is checked against the journal, and the file is renamed over the path. Each keeper gets its original mode back. Undo needs as much free space as the run freed, and refuses before changing anything when that space is short. `--undo JOURNAL --dry-run` prints what it would restore. A second `--undo` of the same run reports nothing left to restore.

A version-1 report, or one with no marked group, is refused with a message to mark groups in the review. A group marked `delete` removes eligible copies after the same identity and digest checks. Deletion refuses Git object stores, Git-tracked copies, container storage and inodes with paths outside the group. Git tracking is checked again at apply time; an unsuccessful query refuses deletion. Copies may differ from the keeper in filesystem, mode, owner or extended attributes. The keeper is left unchanged. Undo recreates missing paths from any surviving group member with the recorded digest, restores each copy’s metadata and hard-link aliases, and refuses to overwrite an occupied path. Keep a surviving copy until undo is no longer needed.

## Example output from each command

These are abbreviated examples with invented photo filenames. Counts, times, and messages from Cloudflare and rclone vary by run. No credentials are shown.

| Command | Representative output or display |
| --- | --- |
| `erawan wizard` | Prepares a new or resumed local, R2, or S3 job, checks its mount or bucket access, then prints read-only plan and run commands. |
| `erawan r2 create-bucket "$BUCKET"` | Prompts for account ID and hidden management token, then prints `✓ Created R2 bucket example-backup (default jurisdiction).` |
| `erawan r2 configure --bucket "$BUCKET"` | Prompts for account ID and hidden S3 keys, then prints `Saved private rclone configuration to /home/user/.config/rclone/rclone.conf` and `Bucket access verified: r2:example-backup`. |
| `erawan drive configure --name gdrive` | Offers to reuse another Drive remote's Google API client, or explains how to create one and prompts for its ID and hidden secret; opens a browser sign-in with read-only access, then prints `✓ Saved private rclone configuration to /home/user/.config/rclone/rclone.conf` and `✓ Drive listing works: gdrive: (read-only)`. |
| `erawan drive configure --name gdrive --reconnect` | Switches an existing remote to your own Google API client and signs in again, keeping its scope and settings; prints `✓ gdrive now signs in with your own Google API client`. |
| `erawan backup plan gdrive:Photos/2026 "$BACKUP_DEST"` | Adds `SKIP_SOURCE` rows such as `-<TAB>SKIP_SOURCE<TAB>trip/Itinerary.docx<TAB>google document, not copied`, a breakdown by reason, and the lines `Shortcuts are not followed. Trashed files are not listed.` and, for content verification, the extra download in bytes. |
| `erawan backup run /data/photos "$BACKUP_DEST"` | Prints time-stamped runner events such as `Batch catalog: 1,240 paths; resuming at 0`, `Pruning remote copies of 0 excluded catalog paths before next batch`, and `Batch progress: 1,000/1,240 paths processed`. It keeps running until the final copy and check finish. |
| `erawan backup plan /data/photos "$BACKUP_DEST"` | Prints action totals on stderr and TSV rows on stdout, such as `2097152<TAB>COPY_OR_SKIP<TAB>camera/video.mov<TAB>remote equality unknown`. |
| `erawan backup status` | Prints one snapshot: `Eligible paths ... 80.6% 1,000/1,240`, `Eligible bytes ... 62.5% 25.0 GiB/40.0 GiB`, plus ETA, active transfers, and recent uploads. |
| `erawan backup watch` | Waits for the sole running job, then shows a live terminal view with the source → destination route, color bars, and a footer such as `Updated 14:20:30  Lines 1-18/18  Col 1  arrows/PgUp/PgDn scroll  s source  d dest  b browse  m files  q quit`. Press `m` for the file exclusion list shown above. |
| `erawan directories browse /data/photos` | Opens a directory view like the invented-file screenshot above: `📂 Browse · LOCAL`, `/data/photos`, file and directory rows, and `Selected: /data/photos/2026 trip`. |
| `erawan directories compare /data/photos /mnt/old-disk/photos` | Prints verified directional file and byte coverage, pairwise coverage, relative-path statuses, and any same-path conflicts. |
| `erawan directories duplicates ~ --text --limit 3` | Prints the funnel, such as `296,446 files ≥ 64.0 KiB → 39,067 same-size groups → 8,766 sample matches → 27,418 verified copies`, reclaimable bytes by directory, the largest groups with `★` on each kept copy, and `No files were changed. Nothing is deleted or linked by this command.` |
| `erawan directories duplicates --apply /tmp/dups.json --dry-run` | Prints the plan, such as `Will link 399 copies 18.1 GiB every path stays; 74 shared files become read-only (write bits cleared)`, each refusal with its reason, the cost in bytes read and free space, and ends `Dry run: nothing was changed.` |
| `erawan directories consolidate --keep /data/photos --from /mnt/old-disk/photos` | Prints a read-only KEEP/FROM action plan, copy estimate, overlap warning if needed, and unresolved conflicts. |
| `erawan backup remaining --limit 2` | Prints a summary and TSV rows like `4.0 GiB<TAB>QUEUED<TAB>camera/archive-2024.zip` and `2.0 GiB<TAB>BATCH<TAB>camera/video-001.mov`. `<TAB>` represents one actual tab character. |
| `erawan backup history` | Prints recent uploads, for example `14:18  camera/IMG_0001.jpg`. |
| `erawan backup quarantine list` | Prints held runs from the local index, as in [List, restore and purge](#list-restore-and-purge). |
| `erawan backup deletions` | Prints remote removals caused by exclusions, for example `14:19  camera/cache/preview.jpg`; before any removal it says `No per-file deletion history has been recorded yet.` |
| `man -l man/man1/erawan.1` | Opens the local `ERAWAN(1)` manual page in a terminal pager. |
| `python3 -m unittest discover -s tests -v` | Runs the focused unit tests and ends with `OK` when they pass. |

If more than one job is running, add `--job photos` to the read-only commands. `erawan backup watch` exits with `q`; this closes only the viewer.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| R2 bucket access check fails | Confirm the R2 subscription, bucket name, token scope, account ID, and jurisdiction endpoint. Use the Access Key ID and Secret Access Key, not the `cfat_...` token value. |
| S3 bucket access check fails | Confirm the AWS profile, bucket name, region, and permissions for that bucket. Check `aws sts get-caller-identity --profile "$AWS_PROFILE"` and `rclone lsf "aws-s3:$AWS_BUCKET"`. |
| Source is not mounted | Remove `--require-mount` for a normal directory, or mount the intended filesystem before starting. |
| `Local --dest must be below a mounted filesystem, not the root filesystem` | The destination is on the system disk. Mount the drive the job is meant for, or, on a one‑partition laptop, add `--allow-root-dest` with a dedicated folder inside your home folder ([details](#copy-to-a-mounted-local-filesystem)). |
| `Job … writes to … on the system disk (root filesystem); add --allow-root-dest` | The job was set up with `--allow-root-dest`, which every run needs. Add it to the command. |
| `Job … which is not mounted now; mount it and run again` | The job's drive is missing. Mount it; `--allow-root-dest` never moves a drive job onto the system disk. |
| State directory belongs to another job | Give the new source/destination pair its own state directory. Do not delete an active job's state. |
| Progress total is recalculating | The exclusion file changed and the scope cache is rebuilding. The upload can continue. |
| An excluded object remains at the destination | Let the current batch finish or restart, then inspect `rclone.log` and the deletion history; a failed prune phase retries. |
| A file repeatedly fails | Verify the source remains readable and unchanged. The runner retries failures; its catalog is not rebuilt automatically. |

The local [manual page](../man/man1/erawan.1) lists every command and option. The [technical specification](technical-spec.md) describes the state machine and limits.
