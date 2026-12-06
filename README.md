# Erawan

**New here?** Start with the [Quick Start](docs/quick-start.md) for backup and directory consolidation.

Erawan shows live copy progress and helps find duplicate content across directories you select. It compares complete SHA-256 hashes even when matching files have different paths, then lets you choose one KEEP location, consolidate missing files, and optionally remove a fully accounted-for local source directory after verification. Its backup workflow copies a directory to a dedicated remote path or mounted local filesystem while you edit an exclusion file. It catalogs the source for each reviewed revision, copies files in batches, removes newly excluded files from the destination, then reconciles and checks the eligible files. The source stays intact unless you explicitly enable deletion after full verification.

The selected-directory comparison reveals opportunities to avoid repeated copies and reclaim space. It never removes duplicate files automatically. To look beyond the directories you pair up, `erawan directories duplicates ROOT` finds identical files anywhere under the roots you name, proves each group with complete SHA-256 reads, and shows which directories hold the reclaimable bytes, without changing anything. After you mark groups in its review, `--apply` links or deletes copies according to their reviewed marks, with a journal, resume and `--undo`.

The source can be a readable local directory, a configured rclone remote (including a read-only Google Drive), a path inside a running Docker container, or a folder on an Android phone, over USB (`adb://SERIAL/path`, read only, hashed on the phone) or over Wi‑Fi through KDE Connect with no developer options (`kdeconnect://DEVICE/path`, read only, hashed after the copy). A phone with no app and no developer options can also **send** files to Erawan with Quick Share: `erawan phone receive DEST` stages what the phone sends, checks each file's exact size, takes its SHA‑256 on receipt and files it without overwriting anything. Destinations include Google Drive, Cloudflare R2, Amazon S3, SFTP, SMB, WebDAV, FTP, mounted local filesystems, running Docker container paths, and a Linux machine over pinned SSH with rsync. Use a host path for container bind mounts when possible; `docker://CONTAINER/absolute/path` also reaches a running container's writable layer. Each source and destination pair needs its own state directory and exclusion file. FTP has no backend checksum, so choose full-content verification for it. Remote, Docker and phone source jobs never delete source files. Disposable live SMB and Docker fixtures passed content verification. See the [Docker endpoint guide](docs/user-guide.md#docker-container-paths) and [Android phone paths](docs/user-guide.md#android-phone-paths).

## Why I built this

My 500 GB primary drive used to be enough. AI tools sped up my work and multiplied my worktrees until that space started to run out. I also realized that some files belong in long-term storage as a true archive: I want to be able to restore them when needed without keeping every copy on the primary drive.

This tool lets me choose what to preserve while a long upload is already running. It also lets me compare selected directories, see which content is repeated, and choose one location to keep before consolidating. It copies and verifies selected files; removing local copies after an archive or consolidation is a separate decision.

## How it works

```mermaid
flowchart LR
    source[Source directory] --> runner[Backup runner]
    phone[Android phone over USB<br/>adb, hashed on the phone] --> adbcopy[adb copy and SHA-256 check]
    adbcopy --> local[Dedicated mounted directory]
    runner --> adbcopy
    wphone[Android phone over Wi‑Fi<br/>KDE Connect mount, no developer options] --> kdecopy[read through the mount,<br/>hash while reading, re-hash the copy]
    kdecopy --> local
    runner --> kdecopy
    qphone[Android phone, no app<br/>Share → Quick Share] --> qhelper[quickshare helper<br/>separately installed]
    qhelper --> receive[erawan phone receive<br/>stage, size check, SHA‑256 on receipt]
    receive --> local
    rules[Editable exclusion file] --> runner
    runner <--> state[Job state and logs]
    runner --> rclone[rclone copy and check]
    rclone <--> remote[Dedicated remote path or mounted directory]
    runner --> rsync[rsync over pinned SSH]
    rsync <--> peer[Dedicated directory on Linux peer]
    viewer[Status, watch, remaining] --> state
    viewer --> user[The user reviews progress and files]
    user --> rules
    roots[Selected directory roots] --> compare[Full-hash comparison]
    compare --> overlap[Verified matches, gaps, and conflicts]
    overlap --> keep[Choose KEEP and review consolidation]
    keep --> copies[Copy missing files and verify]
    copies --> cleanup[Optional local source removal]
```

The runner reads the exclusion file throughout the job. A newly excluded file that reached the destination is removed there; its local copy remains in the source directory.

## Requirements

- Linux with Python 3.10 or newer. Rclone destinations need `rclone` on `PATH`; for Cloudflare R2, [Cloudflare recommends rclone 1.59 or newer](https://developers.cloudflare.com/r2/examples/rclone/).
- The `erawan` command on `PATH`. For source-checkout testing, add the checkout's `bin` directory to `PATH`.
- A configured rclone remote, a writable mounted filesystem, or access to a running Docker container. The user guide covers [Cloudflare R2](docs/user-guide.md#cloudflare-r2-details), [AWS S3](docs/user-guide.md#aws-s3-details), [existing rclone remotes](docs/user-guide.md#use-an-existing-rclone-remote), [local mounts](docs/user-guide.md#copy-to-a-mounted-local-filesystem), and [Docker container paths](docs/user-guide.md#docker-container-paths).
- For an Android phone source over USB (`adb://`), `adb` on `PATH` (Debian and Ubuntu: `apt install adb`) or the `ERAWAN_ADB` variable naming the binary, and **USB debugging** switched on in the phone's Developer options (Wireless debugging is a different switch). `erawan phone list` reports what is missing. See [Android phone paths](docs/user-guide.md#android-phone-paths).
- For a phone over Wi‑Fi (`kdeconnect://`), the KDE Connect app on the phone, paired with the KDE Connect daemon on the computer (built into KDE Plasma; elsewhere `apt install kdeconnect`), and systemd's `busctl` (or `ERAWAN_BUSCTL`). No developer options. `erawan phone list` shows each paired phone and names a firewall on this computer that blocks it. See [Phone over Wi‑Fi (KDE Connect)](docs/user-guide.md#phone-over-wifi-kde-connect).
- For receiving from a phone with Quick Share (`erawan phone receive`), the separately installed helper [quickshare-cli-py](https://github.com/adityatelange/quickshare-cli-py) (MIT; installed for your user with `uv tool install` or `pipx`, as the user guide shows, or named by `ERAWAN_QUICKSHARE`), the phone on the same network, and a host firewall that lets the helper's connection in. Nothing on the phone and no developer options. Without the helper, only this command is unavailable. See [Phone without an app (Quick Share)](docs/user-guide.md#phone-without-an-app-quick-share).
- For an `ssh://` destination, `rsync`, `ssh`, `ssh-keyscan`, and `ssh-keygen` locally, plus `rsync` on the Linux peer. Key or agent authentication is required; verify the peer's host-key fingerprint independently before pinning it.
- `curl` only if creating an R2 bucket with `erawan r2 create-bucket`. You can also create the bucket in the [R2 dashboard](https://developers.cloudflare.com/r2/buckets/create-buckets/).

## Quick start

For guided setup, run `erawan wizard`. The 🧙 wizard can prepare a new job on a mounted local drive, Cloudflare R2, AWS S3, another configured rclone remote, a running Docker container, or a Linux SSH peer using rsync. It can choose a local, remote, Docker or Android phone (USB) source where the destination supports it; a `kdeconnect://` source is given on the command line; SSH rsync requires a local source, and a phone source needs a mounted local destination. It checks the source and destination, then prints read-only `erawan backup plan ...` and paste-ready `erawan backup run ...` commands. For SSH it shows the offered host-key fingerprint and requires you to enter the independently verified value. It does not start the backup. The [user guide](docs/user-guide.md#guided-setup-with-the-wizard) shows a sample session.

Choose either provider. Follow one column to set `BACKUP_DEST`, then run the same backup command for both.

<table width="100%" style="width:100%;table-layout:fixed">
<colgroup><col width="50%"><col width="50%"></colgroup>
<thead><tr><th width="50%">Cloudflare R2</th><th width="50%">AWS S3</th></tr></thead>
<tbody>
<tr><td>Enable <a href="https://developers.cloudflare.com/r2/get-started/">R2</a> and create a private bucket in the <a href="https://dash.cloudflare.com/?to=/:account/r2/overview">dashboard</a> or through the <a href="https://developers.cloudflare.com/api/resources/r2/subresources/buckets/methods/create/">API</a> with the optional CLI command:<br><pre><code>BUCKET=example-backup&#10;erawan r2 create-bucket "$BUCKET"</code></pre>The command prompts for an account ID and account-scoped management token.</td><td>Choose an AWS profile, region, and bucket. If the bucket is new, create it with <a href="https://docs.aws.amazon.com/cli/latest/reference/s3/mb.html"><code>aws s3 mb</code></a>:<br><pre><code>AWS_PROFILE=your-aws-profile&#10;AWS_REGION=us-east-2&#10;AWS_BUCKET=your-bucket-name&#10;aws s3 mb "s3://$AWS_BUCKET" --region "$AWS_REGION" --profile "$AWS_PROFILE"</code></pre>Skip the last command for an existing bucket.</td></tr>
<tr><td>Create a bucket-scoped <strong>Object Read &amp; Write</strong> token at <a href="https://dash.cloudflare.com/?to=/:account/r2/api-tokens">R2 API Tokens</a>. Save its Access Key ID and Secret Access Key.</td><td>Use a named <a href="https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-files.html">AWS CLI profile</a> with bucket object access.</td></tr>
<tr><td><pre><code>erawan r2 configure --bucket "$BUCKET"&#10;BACKUP_DEST="r2:$BUCKET/photos-2026"</code></pre></td><td><pre><code>rclone config create aws-s3 s3 provider AWS env_auth true &#92;&#10;  profile "$AWS_PROFILE" region "$AWS_REGION" &#92;&#10;  location_constraint "$AWS_REGION" no_check_bucket true&#10;BACKUP_DEST="aws-s3:$AWS_BUCKET/photos-2026"</code></pre></td></tr>
</tbody>
</table>

Cloudflare's setup command prompts for the account ID and S3 credentials, then stores them in plaintext in the private rclone config, normally `~/.config/rclone/rclone.conf` (mode `0600`). The AWS remote uses the named profile without copying its keys. The [user guide](docs/user-guide.md#configure-a-destination) explains both setups in detail.

Substitute your source path and start a job:

```sh
erawan backup run /data/photos "$BACKUP_DEST"
```

The first path is the source; the second is the destination. `--source`, `--dest`, `--job`, and `--exclude-file` remain available. Without `--job`, the runner reuses a job already bound to this source and destination, or creates a stable readable name with a short path hash. The source does not have to be a mount point. Add `--require-mount` if it is one and you want the runner to stop if it is unmounted.

To include files added after a job's catalog scan, stop the runner and review a new revision with `erawan backup rescan --job photos`. The command lists added, changed, and missing paths without changing the active catalog. After review, run `erawan backup rescan --job photos --adopt`, then rerun the saved backup job. Adoption preserves the prior catalog and resets progress for a full copy and verification pass. Missing source paths do not delete destination files. See [Catalog revisions](docs/user-guide.md#catalog-revisions).

Every backup run tests a small disposable copy and restore through the destination before copying or pruning the job, and saves `fidelity-report.json` in the job state. The rclone engine requests supported attributes with `--metadata`; the SSH rsync engine tests content, mode, ownership, time, hard links, symlinks, empty directories, sparse layout, xattrs, and ACLs with `-aHAXsS`. A lost or unverified attribute pauses the job; review with `erawan backup fidelity --job photos` and use `--accept-fidelity-loss` for that run only if the reported difference is acceptable. Probe or cleanup errors remain hard pauses. The probe writes and removes a temporary destination directory; a versioned object store may retain prior versions or delete markers. See [Filesystem fidelity preflight](docs/user-guide.md#filesystem-fidelity-preflight).

For local and running-Docker sources, a saved attribute signature makes a later mode or xattr-only file edit trigger an exact-path reupload. Older jobs without signatures refresh selected files once. Changed directory attributes produce a recurring fidelity warning because reuploading child files may not update an existing directory. See the [user guide](docs/user-guide.md#filesystem-fidelity-preflight).

An existing rclone remote uses `REMOTE:PATH`, for example `sftp-home:/srv/backups/photos` or `nas:photos-archive`. For SFTP, the leading slash means an absolute server path; without it the path is relative to the account's home. Use a dedicated destination directory. A remote source also works: `erawan backup run sftp-home:/srv/photos nas:archive/photos`. The runner saves a remote source inventory and checks its configured endpoint identity on resume. Use `--verify-mode content` for a full readback; remote-source deletion is disabled.

A Google Drive folder is a remote source too, but Drive needs its own care, so Erawan treats it separately. Run `erawan drive configure --name gdrive` to sign in once with read-only access (`drive.readonly`) through your own Google API client, which the command helps you create or reuses from another Drive remote; rclone's shared client stops working during 2026 (see [rclone's guide](https://rclone.org/drive/#making-your-own-client-id)). Then run `erawan backup run gdrive:Photos/2026 r2:example-bucket/photos-2026`. Erawan never writes to a Drive source. The job is bound to the Drive folder's ID, so signing the same remote name into another account or pointing it at another folder stops a resumed job. Google Docs, Sheets and Slides have no size or checksum, and a Drive folder can hold several files with one name; the plan lists both kinds as `SKIP_SOURCE` with the reason and the run copies neither. Pass `--drive-docs export` to copy Google documents as `docx`, `xlsx` and `pptx` exports, which cannot be verified against Drive and are reported on their own line. Shortcuts are not followed and trashed files are not listed. The default content verification downloads each file from Drive a second time; `--verify-mode hash` compares Drive's checksums instead. See [Google Drive as a source](docs/user-guide.md#google-drive-as-a-source).

For a Drive **destination**, create a separate writable remote with `erawan drive configure --name gdrive-backup --access app-files`, then preview `erawan backup plan /data/photos gdrive-backup:photos`. The job binds that folder's ID, checks remaining storage, pauses on duplicate paths, and verifies local uploads by checksum. Deletions go to Drive trash by default. See [Google Drive as a destination](docs/user-guide.md#google-drive-as-a-destination) for access scopes, retry limits, and cleanup.


To copy to a mounted card or drive, give `--dest` an absolute directory below its mount point. The runner finds that mount, checks that it is writable, and stops if it disappears or changes:

```sh
erawan backup run /data/photos /run/media/user/CARD/photos
```

A destination on the system disk (the root filesystem) is refused, so a missing drive can't redirect the copy there. On a one‑partition laptop, where the home folder is on the system disk too, add `--allow-root-dest` to use a new or empty folder inside your home folder on purpose; the job records it and needs the flag on every run ([details](docs/user-guide.md#copy-to-a-mounted-local-filesystem)). `erawan phone receive` takes the same flag.

`--exclude-file` is optional. New jobs create an empty `exclude.txt` in their state directory; existing jobs reuse their bound file. `--dest-mount` remains available when you want to name the expected mount explicitly. The wizard can prepare this local job too: choose **Mounted local drive or card**.

In another terminal, watch the job:

```sh
erawan backup watch
erawan backup remaining --limit 25
```

The viewer selects the sole running job automatically, even when old jobs remain in state. If nothing is running, `erawan backup watch` waits and attaches when a job starts; it does not replay a completed job. If several jobs are running, use `erawan backup watch --job photos`. After an update to the viewer, press `q` in an already open dashboard and run `erawan backup watch` again to load the new version. Leaving the viewer does not stop the backup. To inspect a completed job when several old jobs exist, use `erawan backup status --job photos`. Each job's state stays under `~/.local/state/erawan/JOB` by default.

The dashboard places progress and the current phase first. Below them, a colored route names both endpoints and shows source work on the source branch:

```text
Eligible paths  ██████████████████████████████ 100.0%  2/2
Phase: Final reconciliation · checking destination and copying changed files
╭─ 📁 SOURCE  /data/photos
│  ╰─ Selected source paths ready
│       ╰──────────────→  RECONCILE
╰─ 💾 DEST    /run/media/user/CARD/photos
   ╰─ ⌕ Checking 2 existing destination files against source
```

![Live terminal dashboard with eligible path and byte progress, transfer speeds, active files, and recent uploads](docs/images/live-progress.png)

*The `watch` dashboard during a live backup.*

While rclone checks files already present at the destination, the dashboard nests them under the destination branch and names the source comparison. On Linux, each open source or destination file gets a read-position bar where the kernel reports an offset. The bar describes that file read, while the overall path and byte meters describe the job. A later `verify_content` phase displays verified-file and content-read meters before any requested source deletion.

Press `m` in `erawan backup watch` to review the largest pending files and their catalog-size directory tree. On a wide terminal the tree appears beside the file list; `t` cycles file, tree, and proportional-map focus. Select a directory and press `f` to review the exact files and bytes that would be marked, then `y` to mark them. In file focus, Space marks individual paths and Enter appends all marked exact rules; `1` excludes the highlighted file immediately. The backup continues while the list is open. You can also edit the exclusion file directly. Put one relative path per line. For example:

```text
cache/
glob:**/node_modules/
glob:**/*.part
#large-file-to-review.iso
```

Removing `#` from the last line activates that exclusion. If the file has already reached the destination, the runner logs and deletes its remote copy on the next exclusion pass.

**Use a dedicated destination prefix**, such as the selected `$BACKUP_DEST`. The runner deliberately refuses a bucket root. Keep the state directory and exclusion file outside the source directory; the CLI enforces this so its own changing files cannot enter the backup.

## Commands and documentation

| Command | Purpose |
| --- | --- |
| `erawan wizard` | Prepare a backup or directory consolidation without starting it. |
| `erawan backup run SOURCE DEST` | Start or resume a backup job. |
| `erawan backup plan SOURCE DEST` | Preview selection and possible actions without endpoint writes. |
| `erawan backup rescan --job NAME` | Review a new catalog; add `--adopt` after review. |
| `erawan backup fidelity --job NAME` | Show the last restore preflight and any accepted losses. |
| `erawan backup status` / `erawan backup watch` | Print progress or open the live view. |
| `erawan backup remaining` | List eligible unprocessed files; `--group-by-directory` shows directory shares. |
| `erawan backup history` / `erawan backup deletions` | Show recent uploads or destination deletions. |
| `erawan backup quarantine list` / `restore GLOB` / `purge` / `reindex` / `lifecycle --print` | Show what quarantine holds from the local index, move excluded copies back or copy held files out with `--to`, delete whole run folders with `--apply`, rebuild or reconcile the index from one read-only listing of the quarantine folder, or print an S3 lifecycle rule that Erawan never applies. Quarantine is off by default, and the default deletes immediately. |
| `erawan directories browse LOCATION` | Browse local or remote locations with an optional size map. |
| `erawan settings size-scan REMOTE on|off|show` | Control automatic recursive size scans for an unmetered remote. R2/S3 remain opt-in. |
| `erawan directories compare ROOT_A ROOT_B` | Find verified matching content, gaps, and conflicts across selected roots, including matches at different paths. |
| `erawan directories duplicates ROOT [ROOT ...]` | Find identical files anywhere under chosen local roots, verified by complete SHA-256, with reclaimable bytes by directory. The scan is read-only; `--json FILE` writes every group, and `a`, `L` and `w` in the review write a report with marked groups. |
| `erawan directories duplicates --apply REVIEWED.json [--dry-run]` | Link or delete marked copies after re-checking every rule; `--undo JOURNAL --run RUN_ID` restores them from surviving verified content. |
| `erawan directories consolidate --keep KEEP --from FROM` | Review one retained location and the copies it still needs; `--apply` copies and verifies, and source deletion requires a further explicit flag. |
| `erawan directories report --journal PATH` | Generate an HTML outcome report from a completed or partial apply; add `--format json` for structured output. |
| `erawan r2 create-bucket NAME` / `erawan r2 configure --bucket NAME` | Create and configure an R2 bucket. |
| `erawan backup duplicates --job NAME` | Review repeated paths in a Drive destination; `--cleanup --apply` removes identical extras, and `--keep newest` or `--keep oldest` also resolves differing copies. |
| `erawan drive configure --name NAME` | Sign in to Google Drive with read-only access through your own Google API client and save a private rclone remote; `--client-file PATH`, `--client-id ID`, `--shared-client`, `--shared-drive ID`, `--root-folder-id ID` and `--no-browser` adjust it, `--access app-files` creates a writable destination remote, `--access full` explicitly grants full access, and `--reconnect` keeps the existing scope. |
| `man -l man/man1/erawan.1` | Read the CLI reference. |

Completed size maps use restrained gradients on truecolor terminals: directory hues identify branches in the browser and exclusion review, while green, blue, amber, and red identify coverage, copy candidates, peer/keep-both copies, and conflicts in comparison and merge. Rectangle area remains proportional to logical bytes; selection has an amber outline. The same names, values, and glyphs remain available without truecolor. The browser still waits for a completed size scan before showing aggregate tiles, and simply drawing a catalog or comparison map adds no source or remote scan.

- [Quick Start](docs/quick-start.md): first backup and directory consolidation.
- [User guide](docs/user-guide.md): R2 and S3 setup, exclusions, monitoring, restore, and troubleshooting.
- [AWS S3 test plan](docs/aws-s3-test-plan.md): isolated backup and live-exclusion validation.
- [Technical specification](docs/technical-spec.md): state files, algorithms, safety rules, and limitations.
- [Manual page](man/man1/erawan.1): CLI reference. Read directly with `man -l man/man1/erawan.1`.

Run windows and the daily cap are available for rclone destinations. The rsync SSH route supports hard-ending run windows, checksum verification, exact-path exclusion pruning, and partial-file resume. It currently refuses quarantine, a daily cap, source deletion, and prune budget flags. Reviewed duplicate copies can be linked or deleted with journaled undo. See the [SSH destination guide](docs/user-guide.md#rsync-over-ssh) and [duplicate apply guide](docs/user-guide.md#link-reviewed-copies).

SSH jobs also offer `--rsync-inplace` and `--ssh-compress off|zstd|lz4`. Defaults remain temporary-file publication and compression off. In-place writes can leave an incomplete destination after interruption; the job remains unverified until recovery and checksum verification finish. Existing hard-linked files and symlink destination paths are refused in this mode, which requires `python3` on the peer. Compression runs inside rsync, with SSH stream compression disabled. The wizard, preview and saved-job resume expose both settings; `--no-rsync-inplace --ssh-compress off` resets them.

The 2026-10-14 full Python suite **finished** with **124 tests passed and no skips** when its opt-in SFTP integration case used a disposable localhost server. That server was stopped after the run; no integration test remains in progress. To repeat the test, configure a disposable SFTP remote and set `ERAWAN_TEST_SFTP_REMOTE` to its name before running `pytest -q tests`; the test writes and purges a uniquely named fixture directory on that remote. The original live-backend evidence remains in the private home-workspace archive.

The wizard's **Find duplicate files** route asks for roots and a minimum size, then opens the duplicate review. Its **Compare and consolidate directories** route prints read-only, apply, and later HTML/JSON report commands. Conflicting paths remain untouched unless a reviewed `--resolution-file` assigns fresh keep-both paths, including whole directory subtrees. Conditional writes are available for configured AWS S3 and Cloudflare R2 KEEP prefixes; version-bound deletion is available for AWS S3 FROM objects with an explicit removal request. See [comparison and merge instructions](docs/user-guide.md#compare-and-consolidate-selected-directories) for limits and recovery.

## Privacy and verification

The state directory and logs contain file paths. Keep them private and out of published repositories, along with the exclusion file and rclone credentials. The Cloudflare configuration script writes credentials to an rclone config file with mode `0600`; it never prints them.

For a mounted local destination such as an SD card, a new job defaults to **4 transfers and 8 checkers**. R2 and S3 default to **16 transfers and 32 checkers**. Override either with `--transfers` and `--checkers`, or set a rclone bandwidth schedule with `--bwlimit`. `--one-file-system` keeps both the source catalog and rclone traversal on the source filesystem. Size and age selection (`--min-size`, `--max-size`, `--min-age`, `--max-age`) uses the same rules for copying, progress totals, verification, and deletion of previously uploaded files. A `plan` preview shows why each file is omitted. Optional `--max-prune-files` and `--max-prune-bytes` pause destination pruning if a job-wide limit would be exceeded. The state directory also contains `events.jsonl`, a confirmed per-file operation journal.

**The default deletes immediately:** a changed source file overwrites its destination copy, and an excluded copy is deleted at the next prune pass. `--quarantine-days N` (1 to 365; no default) instead holds each replaced version and each excluded copy for N days in a sibling folder, `BUCKET/.erawan-quarantine/JOB` on R2 or S3 and `PARENT/.erawan-quarantine-JOB` beside a local or other rclone destination, then purges it at the end of a later pass. A destination at a bucket root is refused. On a local or Docker source a changed file reaches the attribute refresh, which then runs as two passes: an ordinary copy that holds content changes, then `--ignore-times` only for the metadata-only rest, whose bytes match the destination and are not held. Excluded copies are moved there with `rclone move` instead of deleted, under the same `--max-prune-files` and `--max-prune-bytes` ceilings; other objects under the destination prefix are never touched. `plan` shows what moves where, and `status` counts replaced and excluded holdings separately.

**Run windows** limit when a job copies and verifies: `--window "22:00-07:00"` or `--window "Mon-Fri 22:00-07:00; Sat-Sun 00:00-24:00"`, on the 24‑hour clock, in the job's IANA `--zone` (default: the host's zone when the job is created, saved with the job so a later change of the machine's zone does not move it). A window may cross midnight and belongs to the day it starts. Outside it no rclone copy or check starts; `status` shows `waiting_for_window` with the next opening in local time and UTC. Inside it each copy gets `--max-duration` for the time left: `--window-end soft` (default) lets running files finish, `hard` stops them at once. Verification is stopped by the runner at the window's end. Stopping ends the running files and they restart from the beginning; finished files are never sent again. Pruning and journaling are not gated. `plan` prints the expected overshoot of a soft close (largest remaining file ÷ a fixed `--bwlimit`, or *unknown* without one), and `--window off` removes the window.

**A daily cap** limits how much a job copies per local calendar day in its `--zone`: `--daily-cap 50GiB` (`off` removes it). The runner sums the bytes of confirmed copies in `events.jsonl` for today (quarantine's held copies and verification do not count) and gives each copy `--max-transfer` for the rest, with `--cutoff-mode cautious`, so rclone does not start a file that would not fit. While a cap is set copies run **one file at a time** (`--transfers 1`; the saved value is kept): measured on rclone 1.75.1 with the local backend, `cautious` holds the cap only that way, and with 4 transfers it sent 16 MiB against a 6 MiB cap. Cloud backends are not measured. When the cap is used, `status` shows `cap_reached` and the job waits for the next local midnight, or the first window after it. A file larger than the whole cap never transfers; `plan` names it, and a day that ends with nothing copied says the next file does not fit. **Limit:** the sum counts completed files only, so bytes sent for a file later cut off are not counted; with a metered link prefer `--window-end soft`. A window that crosses midnight draws on two days' caps. Under a cap a hard window end is enforced by the runner, which stops rclone at the window's end. An `ssh://` destination refuses the cap.

**Multipart shape** for S3-type destinations (rclone type `s3`, including R2): `--chunk-size 16MiB` (5 MiB or more) and `--upload-concurrency 8` are passed to copies as `--s3-chunk-size` and `--s3-upload-concurrency`; `off` removes either, and other destinations refuse them. rclone buffers that many chunks per file, so the extra memory is transfers × chunk × concurrency (1 transfer under a daily cap): 16 transfers at 64 MiB × 4 is 4.0 GiB. `plan`, the wizard and `run` compare it with `MemAvailable`: a warning above 1 GiB, and a refusal above a quarter of it unless `--accept-memory` is passed for that run. If `MemAvailable` cannot be read the figure is shown as unknown and nothing is refused. A larger chunk means fewer requests, but a failed part re-sends more bytes.

**Storage class** for S3-type destinations: `--storage-class STANDARD_IA` (or `STANDARD`; `off` removes it) is saved with the job and passed to copies as `--s3-storage-class`, and other destinations refuse it. Unset, the remote's or bucket's default applies, which is R2 Standard. Infrequent Access costs $0.01 per GB-month against $0.015, but $0.01 per GB to read back and each object is billed for at least 30 days, so `plan` prints a `STORAGE_CLASS` line and warns when `--verify-mode content` would read the job back, when objects are replaced or pruned within 30 days (no `--quarantine-days`, or under 30), and when an R2 job is under 10 GB, where Standard's free tier makes it dearer. `run` logs the class and records it in `status.json`; changing a saved class leaves the objects already uploaded in the old one.

**Interrupted uploads**: `erawan backup partials` lists unfinished multipart uploads under the destination on R2 and S3 (key, start time, age; rclone reports no size, so none is shown or priced, and a token that cannot list reads *unknown*), or rclone's `<name>.<8 hex>.partial` temp files on local and SFTP destinations (a `SIGKILL`ed copy leaves one). `--cleanup` previews and `--cleanup --apply` removes those older than `--older-than` (default `24h`, at least `1h`). Object-store cleanup first checks the whole bucket and refuses if an old upload lies outside the job's destination. Live S3 measurements with rclone 1.75.1 show why: cleaning `photos` also matches `photosynth`. Cleanup requires a successful follow-up listing and journals only confirmed removals; unknown or incomplete results report failure. R2's default expiry is seven days and can be overridden by bucket lifecycle rules; S3 needs an abort lifecycle rule for age-based expiry. All 12 forced-interruption reruns in the S3/R2 matrix resent the full file, even when parts were retained; soft cutoffs finished the file and reruns skipped it. The original cloud measurements remain in the private home-workspace archive.

Verification runs automatically after the final copy and exclusion cleanup. `--verify-mode auto` (the default) uses a full content read for local and generic remote destinations, and sizes plus available hashes for R2, S3 and Google Drive when the source is local. Remote and Docker sources always select full content in auto mode. Choose `--verify-mode size`, `hash`, or `content` explicitly, or `--no-verify` to skip the final check. Size-only is the weakest level; `hash` can fall back to size where a usable hash is unavailable and is rejected for FTP. The dashboard shows verified-file progress and, for full content checks, a separate content-read meter. `--delete-source-after-verify` is off by default and available only for local sources; when enabled, it forces a full content check, then journals and removes only verified source files. Other hard links to those files are not removed. [Rclone's S3 hash behavior](https://rclone.org/s3/#hashes) explains the cloud default. The `remaining --checksums` option calculates SHA-256 values for displayed files only.

## Development

Run `python3 -m pytest -q tests` from the checkout. Live cloud and SFTP tests require explicit opt-in; see the test modules for their environment variables.

For the disposable R2 storage-class check, explicitly set `ERAWAN_TEST_R2_STORAGE_CLASS_REMOTE` to a configured, account-scoped Cloudflare R2 Admin Read & Write remote, then run `python3 -m pytest -q -s tests/test_storage_class_live.py`. It creates a new bucket for generated files and deletes that bucket afterward; it never adopts an existing bucket. The check covers Standard, Infrequent Access, the unset default, saved-class resume and `off`. Without the environment variable it is skipped. See the [storage-class verification plan](docs/plans/2026-11-14-s3-storage-class.md#verification-record--2026-12-06).

Erawan was previously developed under the provisional name Keepspan (Visual Sync) in a home workspace. This repository begins with a fresh, project-only history. Screenshots and historical measurements may show the former name. Existing saved jobs and remote quarantine folders are not migrated by this rename; retain the prior tool when managing those artifacts.

This project is independent of [dgorley/erawan](https://github.com/dgorley/erawan), a separate PostgreSQL backup-verification project.

The product name is settled. Logo studies remain exploratory; no official logo has been selected.
