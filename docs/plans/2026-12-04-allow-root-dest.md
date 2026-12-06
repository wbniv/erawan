# Plan: `--allow-root-dest`, an opt‑in for local destinations on the system disk

**Status:** designed and built 2026‑12‑04 (`dcc1e00`, `6c02b4c`, `0e8a748`). All ten verification steps passed on 2026-12-04, including the real Pixel transfer in step 10 on this one-partition laptop.
**Completed TODO item:** "`--allow-root-dest`: let a local job write to the root filesystem when asked" (T4).
**Prompted by:** Will, 2026‑12‑04, choosing option C of the Quick Share receiver's open point ([receiver plan §4](2026-12-04-quickshare-receiver.md#4-open-points)): an explicit opt‑in flag, off by default, for `backup run` and `phone receive`.

## 1. The problem

A typical laptop has one partition. Everything, the home folder included, is on `/`. This machine is that case: `findmnt` lists `/` (ext4), `/boot/efi` and the usual tmpfs and fuse mounts, nothing else. On such a machine `erawan phone receive ~/Pictures/Phone` cannot run, and neither can any local backup, because every local destination resolves to the root filesystem and Erawan refuses that:

```text
erawan phone receive: error: Local --dest must be below a mounted filesystem, not the root filesystem
```

The refusal is deliberate and stays the default. It is in `infer_destination_mount()` and `check_local_destination()` in `bin/backup.py`, and `--dest-mount /` is refused too. Its reason, from the user guide: a removable drive that is not plugged in leaves its mount point as an ordinary empty folder on the system disk, and a backup that wrote there would silently fill the laptop's own disk instead of the drive. The user only finds out when the drive is needed.

The opt‑in has to lift the rule for someone who means it without reopening that hole for anyone else.

## 2. Design

### 2.1 Decisions

| Question | Decision | Why | Rejected |
|---|---|---|---|
| Flag name | `--allow-root-dest`, on `backup run`, `backup plan` and `phone receive` | It names the rule it lifts, in the words of the refusal ("not the root filesystem"), and sits beside `--allow-managed`. Prose calls the place "the system disk (root filesystem)". | `--system-disk`: friendlier, but it doesn't say it lifts a guard. |
| Does the job remember it? | The **fact** is recorded in `job.json` (`"allow_root_dest": true`); the **permission** is not. Every `backup run` and `phone receive` of such a job needs the flag again. | Will's TODO: "what the job records so a later run without the flag refuses". A command copied from shell history or a doc without the flag then never writes to the system disk, and the flag stays visible in every command line that does. | Saving it in `options.json` like `--allow-managed`: safe, because the binding pins the job to `/`, but a run without the flag would then write to the system disk, which is what "everyone who does not pass it keeps the guard" rules out. |
| Where it is recorded | `job.json`, beside `destination_mount`, and `status.json` for display | It is part of the destination's identity, which `job.json` holds and every run compares. `options.json` holds settings a rerun may change. | `options.json`: it would make a filesystem switch look like an option change. |
| Which folders are acceptable | A dedicated folder **inside the home folder**, owned by and writable for the user, outside every system tree, and not at or below a mount point that `/etc/fstab` declares but is not mounted. See §2.3. | The home folder is where a one‑partition user's own space is. The paths that are dangerous on the root filesystem are exactly the empty mount points of absent drives (`/media/USER/DRIVE`, `/mnt/x`, `/run/media/...`, an fstab `nofail` point): a home‑only rule refuses the first three by construction and the fstab check refuses the fourth, wherever it is. | A denylist of system trees with an ownership test, and nothing else: it accepts `/backup` owned by the user, which is a typical `nofail` USB mount point, and no list can name every custom mount point. |
| A job first run on a drive, now with the flag while the drive is missing | Refused: "was set up on /media/…, which is not mounted now … mount it". | The flag must never move an existing job onto the system disk. The job's record (`destination_mount`, or the absence of `allow_root_dest`) says where it belongs. | Treating the flag as permission for any job: it would turn the missing‑drive hole into a one‑flag hole. |
| A mount that appears later at or above DEST | Refused: "is now on /home … start a new job for it". | The job was set up for the system disk; a different filesystem is a different job. This reuses the nearest‑mount inference and `target.is_mount()` already in `check_local_destination()`. | Following the new mount silently. |
| The same filesystem during a run | The existing device check: `check_local_destination(dest, '/', device)` before every batch and rclone phase, as for any mount. | Reuse, as the TODO asks. A device number is only trusted within one run, as today: on btrfs it can differ after a reboot, so it is not persisted. | Persisting `st_dev`: false refusals after a reboot on btrfs. |
| The flag on a destination that is not on the root filesystem | Accepted and **unused**; `backup plan` says so. | The binding already protects such a job (it records its own mount), and a script that always passes the flag keeps working when the drive is present. Same model as an unused `--allow-managed` serial. | Refusing it: a habitual script would fail exactly when the drive is plugged in. |
| The flag on a non‑local destination (S3, R2, Drive, SSH, Docker, any rclone remote) | Refused: "applies only to a local destination (an absolute path)". | Those have no mount rule; an odd value is refused, as `--allow-managed` refuses a non‑phone source. | Ignoring it. |
| A new backup job on the system disk into a folder that already holds files | Refused: a new job there needs a new or empty folder. `phone receive` is exempt. | A backup job prunes its destination; a home folder is full of the user's own files, and `~/Documents` typed as DEST would lose them. A receive job never deletes anything, so `~/Pictures/Phone` with photos in it is fine. | No emptiness rule: one typo away from pruning a user folder. |
| The refusal without the flag | Unchanged, with a hint appended: "…not the root filesystem; to write to the system disk on purpose, add --allow-root-dest". For a job that was set up on a drive, the job‑specific "mount it" message instead, with no hint. | Discoverability for the one‑partition user, while the missing‑drive case gets the advice that is right for it. | No hint: the flag would only be found in the docs. |
| Commands that reopen a job (`rescan`, `quarantine`, `remaining`, `scope`, the exclusion editor) | They follow the job's record and take no flag. `rescan` and `quarantine` check the destination binding: `check_job_binding()` derives `allow_root_dest` from `destination_mount == "/"`, and the quarantine guard passes the saved value to `check_local_destination()`. `remaining`, `scope` and the exclusion editor never touch the destination mount, so they need nothing. | The guard is about a run writing where the user did not mean. These commands act on an existing job whose filesystem the binding already pins. | Threading the flag through every command like `--allow-managed`: that flag opens a *source*, which they all do; this one is about the destination, which only two of them check. |

### 2.2 How a run decides

One function, `backup.local_destination(dest, dest_mount, allow_root, state, require_empty)`, is the only entry point. `backup run` (rclone and phone sources), `phone receive` and the wizard call it; it returns the mount and its device for the in‑run check.

```mermaid
flowchart TD
    A["backup run or phone receive<br/>with an absolute DEST"] --> B{"job.json records<br/>allow_root_dest?"}
    B -- "yes, flag absent" --> R1["refuse: job writes to the system disk;<br/>add the flag to run it"]
    B -- "yes, flag given" --> N
    B -- "no, or no job yet" --> N["nearest mount of DEST's parents"]
    N -- "a real mount" --> M{"recorded job?"}
    M -- "yes" --> R2["refuse: now on that mount;<br/>start a new job"]
    M -- "no" --> OK1["normal local rules<br/>(flag unused)"]
    N -- "root filesystem" --> F{"flag given?"}
    F -- "no" --> J{"job set up<br/>on a drive?"}
    J -- "yes" --> R3["refuse: drive not mounted;<br/>mount it"]
    J -- "no" --> R4["refuse as today,<br/>plus the flag hint"]
    F -- "yes" --> K{"job set up<br/>on a drive?"}
    K -- "yes" --> R5["refuse: the flag does not move<br/>an existing job"]
    K -- "no" --> S{"acceptable folder?<br/>(see 2.3)"}
    S -- "no" --> R6["refuse with the rule it breaks"]
    S -- "yes" --> OK2["write; job.json gets<br/>allow_root_dest: true"]
```

### 2.3 What is acceptable on the root filesystem

Checked on the fully resolved path, so a symlink anywhere in the chain is judged by where it leads. In order, each with its own message:

1. Not `/` and not inside a system tree: `/bin`, `/boot`, `/dev`, `/etc`, `/lib`, `/lib32`, `/lib64`, `/libx32`, `/opt`, `/proc`, `/run`, `/sbin`, `/snap`, `/srv`, `/sys`, `/usr`, `/var`. This list is a second guard; rule 2 already excludes all of them unless the home folder itself is odd.
2. Strictly inside the home folder (`Path.home()`, resolved), and not the home folder itself. A home folder that is `/` or inside a system tree (a service account) accepts nothing.
3. Not at or below a mount point declared in `/etc/fstab` (swap and `none` skipped, octal escapes such as `\040` decoded) that is not mounted now: that is a drive that is missing, wherever its mount point is.
4. The folder, or the nearest folder above it that exists, is a directory owned by the current user and writable by them.
5. For a **new backup job** only: the folder does not exist yet or is empty.

The existing rules still apply on top: DEST must be separate from the source, the job state and the exclusion file, and must not be a mount point itself.

### 2.4 What the job records

| File | Key | Written when | Read by |
|---|---|---|---|
| `job.json` (backup job, rclone) | `"destination_mount": "/"` and `"allow_root_dest": true` | first run with the flag | every run (binding compare), `rescan`, `quarantine` |
| `job.json` (phone backup job) | `"allow_root_dest": true` | first run with the flag | every run (`adb_transport.check_binding`) |
| `job.json` (receive job) | `"allow_root_dest": true` | first run with the flag | every run (`local_destination`) |
| `status.json` (all three) | `"allow_root_dest": true` | each run | `backup status` |

Jobs that never use the flag keep byte‑identical bindings: the key is added only when true, so no existing job sees a binding change.

A job's destination moves between these states. The flag is the only way in to "on the system disk", and nothing moves a job from one filesystem to another:

```mermaid
stateDiagram-v2
    [*] --> NoJob
    NoJob --> OnDrive: run, DEST below a mounted drive
    NoJob --> OnSystemDisk: run with the flag, acceptable folder
    NoJob --> Refused: run without the flag, DEST on root
    OnDrive --> OnDrive: run, drive mounted
    OnDrive --> Refused: drive missing, with or without the flag
    OnSystemDisk --> OnSystemDisk: run with the flag
    OnSystemDisk --> Refused: run without the flag
    OnSystemDisk --> Refused: a mount appears at or above DEST
    Refused --> OnDrive: drive mounted again
    Refused --> OnSystemDisk: run again with the flag
```

### 2.5 The receive case, three runs

```mermaid
sequenceDiagram
    participant U as User
    participant R as erawan phone receive
    participant B as backup.local_destination
    participant J as job.json
    U->>R: phone receive ~/Pictures/Phone
    R->>B: allow_root = false
    B-->>R: refuse: root filesystem, add the flag
    R-->>U: exit 2, nothing written
    U->>R: phone receive ~/Pictures/Phone, with the flag
    R->>B: allow_root = true
    B->>B: inside home, owned, writable, no absent fstab mount
    B-->>R: mount /, device D
    R->>J: write binding with allow_root_dest true
    R-->>U: receiving, "on the system disk"
    U->>R: phone receive --job NAME
    R->>J: read binding
    J-->>R: allow_root_dest true
    R->>B: allow_root = false
    B-->>R: refuse: job writes to the system disk, add the flag
    R-->>U: exit 2
```

### 2.6 Where the flag goes

| Surface | Behaviour |
|---|---|
| `backup run` | `--allow-root-dest`. Rclone and phone sources both pass it to `local_destination`. With it in force, one warning line at the start and in the log: the copy is on the same disk as the system and is lost with it. |
| `backup plan` | `--allow-root-dest`, and one `ALLOW_ROOT_DEST` line, compare `ALLOW_MANAGED`: **in force** (DEST is on the system disk, by choice), **unused** (DEST is on another mount), **refused** (the rule it breaks), or **needed** (DEST is on the root filesystem, or the job records it, and the flag is absent). Nothing is printed for a local DEST on a real mount without the flag. |
| wizard | When the chosen folder is on the root filesystem and acceptable, it explains the rule and asks "Back up to the system disk anyway (adds --allow-root-dest)? [y/N]", default no. Yes adds the flag to the run command, skips the mount pin, and the summary shows it. An unacceptable folder is refused with its reason and asked again. Reopening a job reads `allow_root_dest` from `job.json`. |
| `phone receive` | `--allow-root-dest`; the rerun hints it prints (`erawan phone receive --job NAME`) carry the flag when the job has it. |
| `backup status` | The DEST line (backup jobs) and the Into line (receive jobs) end in `· system disk (--allow-root-dest)`. |

### 2.7 Output

The first mockup shows the four run states: flag absent and refused on a one‑partition laptop, flag given and accepted, the same job run without the flag, and the folders that stay refused with the flag. The second shows `backup plan`, the wizard, `backup status`, and a drive job whose drive is missing.

[![Runs: refused without the flag, accepted with it, refused again without it, unsafe folders refused](2026-12-04-allow-root-dest/root-dest-runs.png)](2026-12-04-allow-root-dest/root-dest-runs.html)

[![backup plan, the wizard offer, backup status, and a missing drive with the flag](2026-12-04-allow-root-dest/root-dest-surfaces.png)](2026-12-04-allow-root-dest/root-dest-surfaces.html)

This is terminal output, so there is no narrow layout to show; the lines wrap as any other Erawan error does.

## 3. Tests

A new `tests/test_root_dest.py` covers the rules and the backup side; `tests/test_phone_receive.py` gains the receive cases. `Path.is_mount` is patched so only `/` (and, where a drive is simulated, the drive) is a mount, `HOME` points into the test's temporary folder, and `backup.FSTAB` points at a test file.

- flag absent: refused exactly as today (every existing refusal test stays green), and the message carries the hint
- flag present: a dedicated folder inside the home folder is accepted, with `allow_root_dest` in `job.json` and `status.json`
- refused with the flag: `/`, a system tree, the home folder itself, a folder outside home, a folder the user cannot write, a folder owned by someone else, a symlink in the parent chain that leads into a system tree, an absent fstab mount point, a non‑empty folder for a new backup job
- saved jobs: a root job without the flag refuses on rerun; a drive job with the flag while the drive is missing refuses; a drive job without the flag gets the "mount it" message
- a mount that appears later, above DEST or at DEST, is detected
- the flag on an S3, SSH or Docker destination is refused; on a destination on a real mount it is unused and the run proceeds
- `backup plan`: the four `ALLOW_ROOT_DEST` states
- wizard: the offer, yes and no, and the flag in the generated command
- `backup status`: the DEST suffix
- `phone receive --allow-root-dest` end to end with the fake helper, the rerun refusal without the flag, and the hint lines carrying the flag

## 4. Commits

One concern per commit, tests and docs with their code:

1. ~~This plan and its mockups.~~ `dcc1e00`.
2. ~~`backup run` and `backup plan`: `--allow-root-dest` (rules, record, plan line, status suffix, quarantine and rescan follow the record), phone sources included.~~
3. ~~`phone receive --allow-root-dest`.~~ Items 2, 3 and 5 landed together in `6c02b4c`: they share `backup.local_destination()` and one set of doc paragraphs, so splitting them would have left a commit whose docs describe the other's flag.
4. ~~The wizard offer.~~ `0e8a748`.
5. ~~Docs not tied to one of the above, and the resolved note in the receiver and parent plans.~~ In `6c02b4c`.

## 5. Docs

README (destinations), user guide (the destination paragraph, the troubleshooting table, "Phone without an app (Quick Share)"), technical spec (local destinations, "Quick Share receive jobs"), `man/man1/erawan.1`, `--help`, and the receiver plan's open point marked resolved. The parent plan [Android phones as Erawan endpoints](2026-12-02-android-phone-endpoints.md) gets a one‑line resolved note; its numbered verification steps are not touched.

## 6. Residual risk

- **The home‑only rule may be narrower than someone wants**, for example `/data` on a one‑partition server. Widening it is one line in `check_root_destination()`; the rule errs towards refusing.
- **Mount points that live outside `/etc/fstab`** (a systemd `.mount` unit, a udisks path inside home) are not checked by rule 3. Udisks mounts under `/media` or `/run/media`, which rule 2 refuses; a `.mount` unit pointing into home is the remaining gap.
- **A habitual flag on a new job** while a drive that would have been inside home is missing, and not declared in fstab, would write to the system disk. The run's warning line and `backup status` both say "system disk".

## Verification

Run on this machine, which has only `/` mounted (plus `/boot/efi` and tmpfs). Tests run with `ulimit -v 4000000`.

1. The new and affected test files pass.

    ```
    $ ulimit -v 4000000; python3 -m pytest -q tests/test_root_dest.py tests/test_phone_receive.py tests/test_backup.py tests/test_wizard.py tests/test_adb_endpoint.py tests/test_kdeconnect_endpoint.py tests/test_quarantine_cli.py tests/test_remote_backends.py
    ```

    ```text
    226 passed, 97 subtests passed in 108.60s (0:01:48)
    ```

    **PASS** (2026‑12‑04), after `0e8a748`. Before the wizard commit, the staged `6c02b4c` alone was tested in a clean worktree of HEAD plus that diff: 229 passed, 102 subtests passed (that list also held `test_catalog_revision.py` and `test_cli.py`).

2. The full suite passes.

    ```
    $ ulimit -v 4000000; python3 -m pytest -q
    ```

    ```text
    652 passed, 14 skipped, 218 subtests passed in 824.33s (0:13:44)
    exit=0
    ```

    **PASS** (2026‑12‑04), after `0e8a748`. The 14 skips are in the files that skip by design (live Drive, S3 and SFTP tests without credentials, and a baseline comparison in `test_run_windows.py`); this change adds no skip besides the root‑user guard in `test_root_dest.py`.

3. Without the flag, a local backup into the home folder is refused as before, with the hint, and nothing is created.

    ```
    $ mkdir -p ~/tmp/rd/src && echo hello > ~/tmp/rd/src/a.txt
    $ XDG_STATE_HOME=~/tmp/rd/state bin/erawan backup run ~/tmp/rd/src ~/tmp/rd/dest --job rd-check; echo "exit=$?"; ls ~/tmp/rd
    ```

    ```text
    erawan backup run: error: Local --dest must be below a mounted filesystem, not the root filesystem; to write to the system disk on purpose, add --allow-root-dest
    exit=2
    src
    ```

    **PASS** (2026‑12‑04). The usage block argparse prints above the error is left out. Only `src` exists: no destination, no job state.

4. With the flag, the same backup runs, and the job records it.

    ```
    $ XDG_STATE_HOME=~/tmp/rd/state bin/erawan backup run ~/tmp/rd/src ~/tmp/rd/dest --job rd-check --allow-root-dest; echo "exit=$?"
    $ python3 -c "import json,os; print({k: v for k, v in json.load(open(os.path.expanduser('~/tmp/rd/state/erawan/rd-check/job.json'))).items() if k in ('destination_mount', 'allow_root_dest')})"
    $ cat ~/tmp/rd/dest/a.txt
    ```

    ```text
    [2026-12-04 10:01:02 +07] ⚠ /home/will/tmp/rd/dest is on the system disk (--allow-root-dest): this copy is lost if that disk fails.
    …
    [2026-12-04 10:01:07 +07] Waiting 120 s for exclusion-file edits to settle before the final copy
    [2026-12-04 10:03:07 +07] final_copy: starting
    [2026-12-04 10:03:10 +07] final_copy: rclone exited 0
    [2026-12-04 10:03:10 +07] verify_content: starting
    [2026-12-04 10:03:13 +07] verify_content: rclone exited 0
    [2026-12-04 10:03:13 +07] Copy and exclusion pruning complete; verification passed by full content read
    exit=0
    {'destination_mount': '/', 'allow_root_dest': True}
    hello
    ```

    **PASS** (2026‑12‑04), on this laptop's real ext4 root filesystem, with no mocks. The warning line is from `runner.log`; the run's own output is cut to its last lines.

5. Run again without the flag: refused, naming the flag.

    ```
    $ XDG_STATE_HOME=~/tmp/rd/state bin/erawan backup run ~/tmp/rd/src ~/tmp/rd/dest --job rd-check; echo "exit=$?"
    ```

    ```text
    erawan backup run: error: Job rd-check writes to /home/will/tmp/rd/dest on the system disk (root filesystem); add --allow-root-dest to run it
    exit=2
    ```

    **PASS** (2026‑12‑04).

6. Unsafe folders are refused even with the flag.

    ```
    $ for d in / /var/tmp/rd /etc/rd ~ /media/rd; do XDG_STATE_HOME=~/tmp/rd/state bin/erawan backup run ~/tmp/rd/src "$d" --job rd-bad --allow-root-dest 2>&1 | tail -1; done
    ```

    ```text
    erawan backup run: error: --allow-root-dest: on the system disk, DEST must be a folder inside your home folder (/home/will); / is not
    erawan backup run: error: --allow-root-dest: /var/tmp/rd is inside /var, a system folder
    erawan backup run: error: --allow-root-dest: /etc/rd is inside /etc, a system folder
    erawan backup run: error: --allow-root-dest: /home/will is your home folder; give a dedicated folder inside it, such as /home/will/Backups
    erawan backup run: error: --allow-root-dest: on the system disk, DEST must be a folder inside your home folder (/home/will); /media/rd is not
    ```

    **PASS** (2026‑12‑04).

7. `backup plan` names it.

    ```
    $ XDG_STATE_HOME=~/tmp/rd/state bin/erawan backup plan ~/tmp/rd/src ~/tmp/rd/dest --job rd-check --allow-root-dest 2>&1 | grep ALLOW_ROOT_DEST
    $ XDG_STATE_HOME=~/tmp/rd/state bin/erawan backup plan ~/tmp/rd/src ~/tmp/rd/dest --job rd-check 2>&1 | grep ALLOW_ROOT_DEST
    ```

    ```text
    ALLOW_ROOT_DEST	/home/will/tmp/rd/dest is on the system disk (root filesystem); this job writes there by choice
    ALLOW_ROOT_DEST	needed: job rd-check writes to /home/will/tmp/rd/dest on the system disk; backup run refuses it without --allow-root-dest
    ```

    **PASS** (2026‑12‑04).

8. `backup status` shows the system disk on the DEST line.

    ```
    $ XDG_STATE_HOME=~/tmp/rd/state bin/erawan backup status --job rd-check | grep DEST
    ```

    ```text
    ╰─ 💾 DEST    /home/will/tmp/rd/dest · system disk (--allow-root-dest)
    ```

    **PASS** (2026‑12‑04).

9. `phone receive --allow-root-dest` with the fake helper files into the home folder; a rerun without the flag is refused.

    ```
    $ echo '{"transfers": [{"pin": "4821", "files": [{"name": "IMG_1.jpg", "content": "photo"}]}]}' > ~/tmp/rd/scenario.json
    $ ERAWAN_QUICKSHARE=$PWD/tests/fixtures/fake_quickshare.py FAKE_QUICKSHARE_SCENARIO=~/tmp/rd/scenario.json XDG_STATE_HOME=~/tmp/rd/state bin/erawan phone receive ~/tmp/rd/phone --job rd-recv --allow-root-dest --yes --once; echo "exit=$?"; ls ~/tmp/rd/phone
    $ ERAWAN_QUICKSHARE=$PWD/tests/fixtures/fake_quickshare.py FAKE_QUICKSHARE_SCENARIO=~/tmp/rd/scenario.json XDG_STATE_HOME=~/tmp/rd/state bin/erawan phone receive --job rd-recv --yes --once; echo "exit=$?"
    ```

    ```text
    📲 Receiving with Quick Share as "Erawan on will-latitude5320"
       job rd-recv · into /home/will/tmp/rd/phone
       on the system disk (--allow-root-dest)
       helper quickshare-cli-py · listening on 192.168.4.20:41237
    …
    ✓ Transfer finished: 1 file filed into /home/will/tmp/rd/phone
      IMG_1.jpg        5 B  SHA-256 55c64d…04e8
    ✓ Received 1 file (5 B) in 1 transfer.
    exit=0
    IMG_1.jpg
    erawan phone receive: error: Job rd-recv writes to /home/will/tmp/rd/phone on the system disk (root filesystem); add --allow-root-dest to run it
    exit=2
    ```

    **PASS** (2026‑12‑04), with the fake helper (the address and port are the fake's). `backup status --job rd-recv` shows `Into      /home/will/tmp/rd/phone · system disk (--allow-root-dest)`. The offer said `3.1 GB free on DEST`: this laptop's root filesystem is 100&nbsp;% full (2.9&nbsp;GB free by `df`), and that is the disk a system‑disk job writes to.

10. **Real phone, real single partition (Will).** On this laptop, with the phone on the same Wi‑Fi, `erawan phone receive ~/Pictures/Phone --allow-root-dest`, send one photo by Quick Share, and check that it is filed in `~/Pictures/Phone` and that `erawan backup status --job <the job>` shows "system disk".

    Run 2026‑12‑04 10:45 to 10:47 on this laptop (one partition, `/` at 100 % with 2.3 GB free), phone on `eero-th` (192.168.4.35). Used `--yes` (the agent's shell has no terminal to answer the PIN prompt), `--once` and `--max-bytes 50MiB`. The phone listed the receiver only after about 90 s of the share sheet being open; its log shows `WIFI_LAN discovered service name:I1NTMjD8n14AAA type:._FC9F5ED42C8A._tcp at ip:/192.168.4.25 port:36927` at 10:47:14, and the transfer followed.

    ```text
    $ erawan phone receive ~/Pictures/Phone --allow-root-dest --yes --once --timeout 900 --max-bytes 50MiB --job qs-step10
    📲 Receiving with Quick Share as "Erawan on will-latitude5320"
       job qs-step10 · into /home/will/Pictures/Phone
       on the system disk (--allow-root-dest)
    📨 Offer from 192.168.4.35 · PIN 5063
         Screenshot_20261202-145737.png     1.7 MB
       1 file · 1.7 MB · 2.5 GB free on DEST
    ✓ Transfer finished: 1 file filed into /home/will/Pictures/Phone
    $ sha256sum ~/Pictures/Phone/Screenshot_20261202-145737.png
    56145e4ad04dd2b94cb8c043521ea00201c290bee8be65d0720b5dbb67f9f843
    $ adb -s 3A131FDJG005WF shell "sha256sum /sdcard/Pictures/Screenshots/Screenshot_20261202-145737.png"
    56145e4ad04dd2b94cb8c043521ea00201c290bee8be65d0720b5dbb67f9f843
    $ erawan backup status --job qs-step10
    📲 Quick Share receive job · Complete
      Into      /home/will/Pictures/Phone · system disk (--allow-root-dest)
      Filed     1 file (1.6 MiB) · last run 1 file (1.6 MiB)
    $ job.json → {'kind': 'receive', 'destination': '/home/will/Pictures/Phone', 'allow_root_dest': True}
    $ erawan phone receive ~/Pictures/Phone --job qs-step10 --once --timeout 5; echo "exit=$?"
    erawan phone receive: error: Job qs-step10 writes to /home/will/Pictures/Phone on the system disk (root filesystem); add --allow-root-dest to run it
    exit=2
    ```

    **PASS.** On a one-partition laptop the flag lets `erawan phone receive` file a real phone's photo into the home folder; the file is there, its SHA-256 equals the phone's own over adb, `backup status` shows "system disk", the job records the opt-in, and a rerun without the flag is refused.

## Cost

None. No cloud resources.
