# Plan: Android phones as Erawan endpoints

**Status:** all four open questions answered by Will on 2026‑12‑02. Phases 0 and 1 are built (commits `66130c6`, `8044311`, `48c6fa0`, 2026‑12‑02). Verification steps 1 to 9 pass. **Phase 1b (`kdeconnect://` and the KDE Connect section of `erawan phone list`) built 2026‑12‑03:** steps 10 to 13 pass with a fake daemon and mount; steps 14, 15 and 17 and the Wi‑Fi half of 16 pass on the real Pixel (2026‑12‑04, VPN off). Step 18 ran partly (the probe names a local reject rule; `phone list` itself did not, and hung once: two defects, see step 18). Step 16's adb cross‑check passed too (2026‑12‑04). **Step 18's two defects and step 14's stale mount error fixed 2026‑12‑04 in `8eae260`** (a blocked stat of the half‑dead sshfs mount was the hang; see *Phone doctor: deadline, bounded stat, probe for a reachable phone* under Design notes). The rerun on the Pixel is step 28 (partly passed) and then step 30, which PASSED the same day: the firewall is named at about 5 s and the command exits at once. **All of phase 1b is verified on the real Pixel.** **Phase 1c (`erawan phone receive`, a Quick Share receiver) designed and built 2026‑12‑04** in its own plan, [2026‑12‑04‑quickshare‑receiver.md](2026-12-04-quickshare-receiver.md): the licence gate chose quickshare-cli-py (MIT), run as a separately installed helper. Steps 19 to 23 use a fake helper; steps 24 to 27 passed on the real Pixel on 2026‑12‑04 (step 26 and the large‑file step 29 with a helper patched to send keep‑alives).
**Prompted by:** on 2026‑12‑02, getting finished torrent downloads off a Pixel 8 Pro took an hour of trial and error. Erawan already does the hard part of that job: catalog, copy in batches, verify both ends and report progress. It just can't reach a phone. The full story of that session is in [torrent-tv's Flud HOWTO](https://github.com/wbniv/torrent-tv/blob/main/HOWTO-flud.md).

> **Update 2026‑12‑06: the coordinator hands‑off rule and `--allow-managed` were removed.** Will, 2026‑12‑06: "Remove Erawan's coordinator lookup instead, so Erawan treats every phone the same and stays a separate tool." The rule (`03cd6ee`: `phone list` reads the coordinator's device list, marks matches `managed`, never connects; `adb://` refuses them) and its override (`2d7f238`: `--allow-managed SERIAL`, saved with the job) were added on 2026‑12‑03, when the coordinator held phones all the time. That is obsolete: since coordinator 0.1.315 to 0.1.317 the coordinator keeps away from personal phones itself. It disconnects, and its firewall blocks the coordinator's own UID from the phone. While a job borrows a phone, the host firewall refuses the user's adb ports, and `phone list` already names a blocking host firewall (`8eae260`, `0bb0256`). Over USB, the coordinator's adb server (UID 997, no extra groups) cannot claim a device: the nodes are root:root 0664, and the `uaccess` ACL goes only to the seat user. Erawan no longer runs the coordinator's CLI, has no `managed` state, no `coordinator` key in `phone list --json` and no `ERAWAN_COORDINATOR_CLI`. A job saved with `allow_managed` in its `options.json` still loads and runs; the old key is ignored and left in place. Every statement below about the hands‑off rule, `managed` or `--allow-managed` is history: struck through where it was still an open step or rule, and left as written where it records what a run showed at the time. Never `adb connect` and never reaching a phone another adb server holds stay.

## What went wrong on 2026‑12‑02, and what Erawan would have done

| Today, by hand | Why it hurt | With a phone endpoint |
|---|---|---|
| Drag and drop in Dolphin over MTP | A second MTP client (`go-mtpfs`) reset the session and the copy failed. MTP also drops timestamps. | One transport, chosen and owned by the job |
| "Is USB debugging on?" took four round trips | The phone exposed only an MTP interface (USB `18d1:4ee1`), because Wireless debugging had been mistaken for USB debugging | `erawan phone list` says *"USB debugging is off: only file transfer offered"* |
| All 30 episode files were full size; 16 were complete | Flud reserves files at full size, so size and mtime lie | `--include-from FILE`: an outside tool (torrent‑tv's `flud_status.py`) writes the list of finished files. Erawan stays app‑agnostic. |
| Hand‑rolled `md5sum` on both ends | Easy to skip, easy to get wrong | Erawan's normal full SHA‑256 verification, hashed on the phone |
| `find /sdcard` found nothing | `/sdcard` is a symlink and toybox `find` doesn't follow it | The endpoint normalises to `/storage/emulated/0` |

## Goal

Make an Android phone a first‑class Erawan **source**, and later a **destination**, as one more URL scheme next to `docker://` and `ssh://`:

```text
adb://3A131FDJG005WF/storage/emulated/0/Download/torrents
adb://usb/storage/emulated/0/DCIM          # the only USB phone attached
```

The aim isn't one phone. It's the phones like it: Will's Pixel, and family phones without developer mode. The device coordinator's phones are excluded: the two tools stay separate (Will, 2026‑12‑02). These phones differ in how they can be reached, which is why the option space is large.

## The option space

There are three independent choices: **how** to reach the phone (transport), **what** to take (selection), and **when** to run (trigger).

```mermaid
flowchart TB
    job[Erawan job<br/>adb://… source] --> t{Transport}
    t --> adbusb[adb over USB<br/>fast · needs USB debugging]
    t --> adbwifi[adb over Wi‑Fi<br/>no cable · pairing · slower]
    t --> mtp[MTP<br/>no developer mode · fragile]
    t --> sshp[SSH on the phone<br/>Termux sshd · works today via ssh://]
    t --> kdec[KDE Connect<br/>no cable · no developer mode<br/>typical users]
    job --> s{Selection}
    s --> paths[Paths + exclusion file<br/>as today]
    s --> incl[Include list from an outside tool<br/>--include-from FILE]
    s --> partial[Partial‑file guards<br/>.crdownload · .pending‑ · .part]
    job --> w{Trigger}
    w --> manual[Manual run]
    w --> plug[On plug‑in<br/>udev USB event]
    w --> sched[Schedule<br/>while reachable]
```

### Transports

| Transport | Needs on the phone | Speed seen or expected | Hash on the phone | Timestamps | Notes |
|---|---|---|---|---|---|
| **adb over USB** | USB debugging + one‑time Allow | **37 MB/s** measured (Pixel 8 Pro, `adb pull`) | yes: toybox `sha256sum` | yes (`pull -a`) | Recommended first. `adb -d` / `-s SERIAL`. |
| **adb over Wi‑Fi** | Wireless debugging, paired | Wi‑Fi bound, 10–40 MB/s expected, not measured | yes | yes | Port changes on every toggle. Pairing flow needed. |
| **MTP** (libmtp, `go-mtpfs`, kio‑mtp) | "File transfer" mode only | not measured | **no**: must hash after copy | no | The only route to phones without developer mode. **In scope for phase 5** (Will, 2026‑12‑02). One client at a time. |
| **SSH on the phone** (Termux `sshd` + `rsync`) | Termux, keys | Wi‑Fi bound | yes (rsync) | yes | **Works today** through Erawan's existing `ssh://` rsync transport. Documentation only, no code. |
| **sshfs or KDE Connect mount** | KDE Connect app | Wi‑Fi bound | no | partial | Works today as a "mounted local filesystem" source. Fragile on long jobs. **Measured 2026‑12‑03: about 3&nbsp;MB/s** (Pixel 8 Pro over Wi‑Fi, 4 parallel rclone transfers at about 0.7&nbsp;MB/s each), roughly a twelfth of adb over USB. **Becomes the wireless route for typical users:** see below. |

### Wireless for typical users: KDE Connect

Will, 2026‑12‑03: *"i'd prefer not to use a cable, but i'd also want typical users to be able to do, too"*. Every adb route needs developer mode and Termux needs a side‑loaded app, so neither fits a typical user. KDE Connect does:
- **On the phone:** one Play Store app, with no developer mode. Pairing takes one tap on each side.
- **On the computer:** built into KDE Plasma, available as GSConnect on GNOME, and with Windows and macOS builds too.
- **Underneath:** its file browsing is SFTP. The computer's daemon gets a per‑session password from the phone and mounts the phone's storage with `sshfs` at `/run/user/UID/DEVICE_ID/`.

A new endpoint, `kdeconnect://DEVICE/PATH`, names the phone by its KDE Connect name or id:
- **Mount:** the endpoint asks the daemon over D‑Bus to mount the phone (`/modules/kdeconnect/devices/ID/sftp`, `mountAndWait`) and reads through `mountPoint`.
- **Long jobs:** it checks that mount before every batch and asks for a remount when the phone drops off Wi‑Fi. That fixes the "fragile on long jobs" problem.
- **Verifying:** the phone's SFTP server is expected to offer no shell, which phase 1 should confirm. So copies are verified the way MTP copies will be, by hashing after the copy and re‑reading the staged file when in doubt. An include list or outside checksums, such as torrent piece hashes, make that a full proof.
- **Restore preflight and partial files** (found 2026‑12‑03, first real run): reading through the KDE Connect mount as a local source, the restore preflight paused, because sshfs reports `Operation not supported` for extended attributes. The phone's shared storage keeps no ownership, modes or extended attributes, so the endpoint skips the preflight, as `adb://` does. The same run found Flud's hidden `.HASH.fludparts` partial‑piece file next to the episodes, so the phase 2 partial‑file guards also cover dot‑files ending in `.fludparts`, `.part` and `.!qB`.
- **`erawan phone list`:** gains a KDE Connect section, showing each paired phone as reachable or not with one line of advice. An unreachable phone gets "open KDE Connect on the phone", or "blocked by this host's firewall" when a probe is rejected locally. From 2026‑12‑04 the probe also runs for a phone the daemon still calls reachable while its mount is dead, and the whole check has a deadline: see *Phone doctor: deadline, bounded stat, probe for a reachable phone* under Design notes.

### No app and no developer mode: Erawan as a Quick Share receiver

Will, 2026‑12‑03: *"can we support the phone directly without cable (and without developer support enabled)?"* Stock Android has no built‑in file server for a computer to pull from: MTP needs a cable, and wireless debugging is a developer option. Its one built‑in wireless route is **Quick Share**, which comes with Google Play services on every Android phone. So Erawan can't pull, but it can **receive**:
- **Advertising:** `erawan phone receive --job JOB` announces a Quick Share target on the local network (mDNS), named for example "Erawan on HOST".
- **Sending:** the person selects files on the phone, taps Share → Quick Share and picks Erawan. Erawan accepts only while the command is running, and shows the sender's PIN for confirmation.
- **Filing:** received files land in `DEST/.erawan-partial/JOB` and move into place after checks. Those are the announced size, plus an optional include list or outside checksums such as torrent piece hashes. Quick Share's encrypted and authenticated channel rejects corruption in transit. Each file gets `copy` and `verify` events like any other job.
- **Building it:** reuse an existing open‑source implementation of the protocol, such as [rquickshare](https://github.com/Martichou/rquickshare) (Rust, GPL‑3.0), as a helper process rather than reimplementing it. Phase 1 should confirm licence fit and LAN‑only operation. **Done 2026‑12‑04:** ten candidates were compared from their repositories. rquickshare is a GUI app, so the helper is [quickshare-cli-py](https://github.com/adityatelange/quickshare-cli-py) (MIT, headless, mDNS and TCP on the LAN only, no Bluetooth), installed separately and run as a subprocess. The licence table, the receive‑job model and what the receipt hash proves are in [2026‑12‑04‑quickshare‑receiver.md](2026-12-04-quickshare-receiver.md).
- **Limits:** the phone starts every transfer, so there's no unattended, scheduled or resumed pull. The phone and the computer must share a network. A phone managed by the device coordinator is blocked here too: the computer's replies to it hit the coordinator's firewall.

| Route | On the phone | Who starts it | Scheduled |
|---|---|---|---|
| Quick Share receiver | nothing extra | phone | no |
| KDE Connect (`kdeconnect://`) | one Play Store app | Erawan | yes |
| Cloud relay (Drive source, already supported) | Drive or Photos backup | automatic | yes, limited by Drive space |
| adb over Wi‑Fi | developer mode | Erawan | yes |

Alternatives considered:
- **Syncthing:** continuously mirrors whole folders. That's a different tool, and Erawan could already read the mirrored folder as a local source.

**A coordinator‑managed phone still needs the coordinator's consent.** Its firewall rejects all traffic to registered device addresses (see Design notes). For Will's Pixel, the narrowest fix is a per‑device exception in `refresh-network.py` that lets the desktop user reach that one address on KDE Connect's ports (TCP/UDP 1714–1764) and nothing else. That fix is also what restores KDE Connect's notifications and clipboard. Typical users have no coordinator, so this applies only here.

### Selection: knowing what is safe to take

Phones are full of files that look finished and aren't. **Erawan knows nothing about individual apps** (Will, 2026‑12‑02: no Flud in Erawan). It offers generic guards, plus an include list that any outside tool can write. The job intersects these with its exclusion file:

| Selector | Source of truth | Example |
|---|---|---|
| `--include-from FILE` | newline‑separated paths relative to the source, written by another tool. Erawan only checks that each path exists. | torrent‑tv's `flud_status.py --done-only --names` gave 16 of 30 Big Brother AU episodes on 2026‑12‑02 |
| `partial-guard` (default on) | Suffixes `.crdownload`, `.part`, `.tmp`, and the `.pending-*` / `.trashed-*` prefixes used by MediaStore | Chrome downloads in progress, photos being written |
| `camera` | `DCIM/Camera` with the `.pending-*` guard | phone photo backup |
| `quiet:MINUTES` | file mtime older than N minutes (weak, a fallback only) | folders with no better signal |

The Flud parser stays in torrent‑tv as [`tools/flud_status.py`](https://github.com/wbniv/torrent-tv/blob/main/tools/flud_status.py). Its `--names` output is exactly an `--include-from` file.

### Triggers

- **Manual** (`erawan backup run …`): phase 1.
- **On plug‑in:** a udev rule for the phone's USB serial starts a "drain" job. The serial is visible even in MTP‑only mode (`iSerial 3A131FDJG005WF`).
- **Scheduled while reachable**, for phones on Wi‑Fi.

## Recommendation

Build **adb over USB as a read‑only source first**, with the phone doctor. Document the **SSH‑on‑phone** route straight away, since it costs nothing. Leave selection, deletion, the destination direction (a real need but lower priority, per Will on 2026‑12‑02), MTP, Wi‑Fi and triggers for later phases. Each one is independent once the endpoint exists.

```mermaid
flowchart LR
    p0[Phase 0<br/>docs: ssh:// via Termux] --> p1[Phase 1<br/>adb:// source over USB<br/>phone doctor]
    p1 --> p2[Phase 2<br/>selection<br/>partial‑guard · --include-from]
    p2 --> p3[Phase 3<br/>delete after verify<br/>free phone space]
    p3 --> p4[Phase 4<br/>adb:// destination<br/>real need · lower priority]
    p1 --> p5[Phase 5<br/>MTP · Wi‑Fi]
    p3 --> p6[Phase 6<br/>drain on plug‑in]
```

### How a phone job runs (phase 1)

```mermaid
sequenceDiagram
    participant U as Will
    participant E as erawan
    participant A as adb server (user's own)
    participant P as Phone (shell user)
    participant D as Destination
    U->>E: erawan backup run adb://usb/…/torrents DEST
    E->>A: devices -l  (resolve "usb" to one serial)
    A-->>E: 3A131FDJG005WF  device  usb:3-1
    E->>P: find PATH -type f -printf (size, mtime, path)
    P-->>E: catalog
    E->>P: sha256sum (batched)
    P-->>E: source hashes
    loop each batch
        E->>A: exec-out tar / pull -a
        A->>D: bytes
    end
    E->>D: hash copies (or rclone check)
    E-->>U: verified N files · progress, remaining, logs as today
```

### Phone connection states (what the doctor reports)

```mermaid
stateDiagram-v2
    [*] --> absent: nothing on USB
    absent --> mtp_only: plugged in, USB debugging off<br/>(only an MTP interface)
    mtp_only --> unauthorized: USB debugging switched on
    unauthorized --> ready: Allow tapped on the phone
    ready --> busy: another MTP client holds it
    busy --> ready: client closed
    ready --> absent: unplugged
    absent --> wifi_ready: paired + Wireless debugging on
    wifi_ready --> absent: port changed / toggled off
```

Each state maps to one line of advice in `erawan phone list`, shown in the mockups below. **`mtp_only` is the state that cost the most time on 2026‑12‑02:** the switch Will had turned on was Wireless debugging, not USB debugging.

### Commands each phase produces

| Phase | New or changed command | What it does |
|---|---|---|
| 0 | none (docs) | `erawan backup run ssh://u0_a123@phone:8022/storage/emulated/0/DCIM DEST` via Termux |
| 1 | `erawan phone list` | every USB/Wi‑Fi phone, its state, and the one action that would make it ready |
| 1 | `erawan backup plan adb://SERIAL/PATH DEST` | catalog on the phone, show counts, sizes and the batches |
| 1 | `erawan backup run adb://SERIAL/PATH DEST` | copy and verify, with normal `status` / `watch` / `remaining` |
| 1 | `erawan wizard` | new "Android phone" source choice that lists phones in `ready` state |
| 1b | `kdeconnect://DEVICE/PATH` source, a KDE Connect section in `erawan phone list` | wireless copies for typical users through KDE Connect's SFTP mount, hashed after the copy (Will, 2026‑12‑03: no cable, typical users). **Built 2026‑12‑03.** |
| 1c | `erawan phone receive [DEST] [--job JOB]` | Quick Share receiver: wireless, no app, no developer mode, phone‑initiated. Files are staged, checked by exact size and a SHA‑256 taken on receipt (optionally `--expect-sha256`), and filed without overwriting. **Built 2026‑12‑04.** |
| 2 | `--include-from FILE`, `--select camera`, `--select quiet:MIN`, `--no-partial-guard` | generic guards, plus an include list written by any outside tool |
| 3 | `--delete-source-after-verify` for `adb://` | delete each verified file on the phone. Any app that tracks those files (a torrent client, a gallery) is the person's to tidy up. |
| 4 | `adb://` as `--dest` | push media to a phone, verified on the phone. **A real need, lower priority** (Will, 2026‑12‑02). |
| 5 | `mtp://SERIAL/…` (family phones, no developer mode), `adb://wifi:SERIAL/…` | other transports behind the same endpoint. MTP copies are hashed after the copy, because the phone can't hash over MTP. The job holds the MTP session for its whole run, and `phone list` names any other program holding it. |
| 6 | `erawan phone drain --install-udev` | run a saved job when that phone is plugged in |

## Design notes

- **Module.** A new `bin/adb_endpoint.py` mirrors `docker_endpoint.py`: `is_adb`, `split`, `normalize`, `join`, `parent`, the same refusal of `..`, empty or control‑character components, and a `PhoneEndpointChanged` error when the serial behind `adb://usb` changes mid‑job.
- **Which adb server.** Erawan uses the **user's own** adb server and always addresses one serial (`-s`). **Erawan and the device coordinator stay separate** (Will, 2026‑12‑02): Erawan never runs `adb connect` against, or otherwise reaches, a phone the coordinator manages. (2026‑12‑06: Erawan no longer looks the coordinator up; the rule is now "never `adb connect`, never reach a phone another adb server holds", and the coordinator keeps its own distance.) Two adb servers fighting over one wireless connection drop both. Connections that help without coupling the tools are tracked in the two projects' TODOs.
- **No wireless route reaches a coordinator‑managed phone** (found 2026‑12‑03). The coordinator's network policy (`config/device-coordinator/refresh-network.py` in chromecast-coordinator, refreshed every ~11&nbsp;s) has the host's nftables reject traffic from **every** UID except the coordinator's own, on every port, to every registered device address. So for the Pixel, KDE Connect ("paired device is not reachable"), Termux SFTP, sshfs and adb over Wi‑Fi all fail at this host, and only USB reaches it. The "works today" notes for the SSH and KDE Connect rows hold only for phones the coordinator doesn't manage. A wireless path for a managed phone needs a coordinator change, either a narrow port exception or a coordinator‑side export. That's Will's decision, tracked in both TODOs.
- **Catalog on the phone.** One `find … -printf` pass and batched `sha256sum`, so nothing is pulled twice. toybox on Android 17 has both. Older or OEM builds may lack `-printf`; fall back to `stat -c`.
- **Paths.** Normalise `/sdcard` and `/storage/self/primary` to `/storage/emulated/0`, and quote names safely (episode names carry spaces and brackets).
- **Copy.** Prefer `adb exec-out tar -c` per batch, streaming many small files at once; use `pull -a` for large files. Measure both in phase 1, since the 37 MB/s figure is for `pull -a` only.
- **Source safety.** Same rule as remote and Docker sources: **never delete from the phone** until phase 3, and even then only as an explicit flag after full verification.
- **Phone asleep.** adb keeps working with the screen off while USB is connected. Over Wi‑Fi, Android may drop Wireless debugging on sleep. That's a phase 5 problem.

### Phone doctor: deadline, bounded stat, probe for a reachable phone

Added 2026‑12‑04 for the TODO item "`erawan phone list` can hang on a dead KDE Connect mount, and names no firewall when the daemon still says reachable", from verification steps 14 and 18. Three defects: the first `phone list` with a reject rule for the phone ran past 60&nbsp;s; later calls showed `reachable … not mounted` with no firewall advice; and a stale `getMountError` gave a false "Fix, on the phone" hint.

**Why it hung: the evidence supports a blocked `stat` of the half‑dead sshfs mount (hypothesis a).** Two hypotheses were tested with fakes, no phone and no daemon:
- **(a) `is_live()` stat‑ing a half‑dead sshfs.** A stat of a FUSE mount waits in the kernel until the filesystem answers, and KDE Connect starts sshfs with `reconnect` and `ServerAliveInterval=30` (read from the installed `kdeconnect_sftp.so`). With every packet to the phone rejected, ssh notices only after three missed keepalives (ssh's default `ServerAliveCountMax`), about 90&nbsp;s. Reproduced on the old code by making `os.stat` of the mount point wait: `phones()` took exactly as long as the stat blocked (3.00&nbsp;s for 3&nbsp;s, 6.00&nbsp;s for 6&nbsp;s), so a 90&nbsp;s stall is a 90&nbsp;s `phone list`. Once ssh gives up, sshfs's reconnect fails at once (the rule makes `connect()` fail with `EPERM`) and the stat fails fast. That matches step 18's second call exactly: 1.2&nbsp;s, `mounted: False` and `address: 192.168.4.35`, so the kernel still listed the mount (the address comes from that row) while its root failed quickly.
- **(b) slow busctl calls adding up.** Reproduced with a fake busctl that waits before answering: `phones()` takes calls × delay (5 calls: 2.77&nbsp;s at 0.5&nbsp;s each, 5.34&nbsp;s at 1&nbsp;s each). But a daemon that doesn't answer at all stops the old code after one call, at busctl's own 15&nbsp;s timeout (measured: 15.07&nbsp;s, 1 call, `problem: … Connection timed out`). So (b) could pass 60&nbsp;s only if the daemon answered at least four calls in 12 to 15&nbsp;s each without ever timing out. The calls involved (`deviceNames`, the device properties, `hasPlugin`, `mountPoint`) are local getters that need no phone round trip. In step 18, `isMounted` answered just before the hang, and every later call took 1.2&nbsp;s in total with the same daemon state and the rule still in place.
- **Verdict:** (a) explains the hang and the timings around it; (b) was not observed and is implausible. It isn't strictly disproven, because the first call's per‑call timings weren't recorded. The fix bounds both.

```mermaid
sequenceDiagram
    participant E as erawan phone list
    participant K as kernel FUSE
    participant S as sshfs (started by kdeconnectd)
    participant P as phone 192.168.4.35
    Note over S,P: reject rule: every packet to the phone fails on this host
    E->>K: stat(/run/user/1000/ID)
    K->>S: GETATTR
    S-xP: SFTP stat over the ssh channel
    Note over S: ssh waits for keepalives:<br/>ServerAliveInterval=30, 3 missed, about 90 s
    Note over E: before the fix, blocked here:<br/>killed by timeout 60 (exit 143)
    S-->>K: error once ssh gives up (reconnect fails at once)
    K-->>E: stat fails fast from now on: later calls 1.2 s, not mounted
```

**Design.**
- **Bounded stat.** `is_live()` becomes `mount_state()` == `live`. The stat runs in a **child process** (`STAT_COMMAND`, `python3 -I -S -c`, exit 0 for a directory), started with `posix_spawn` with its standard streams on `/dev/null`, and waited for through a pidfd for at most `STAT_TIMEOUT` (5&nbsp;s: a healthy root answers from cache in microseconds, or in one SFTP round trip). A child that hasn't answered is sent `SIGKILL`, which takes effect only when its kernel wait ends, and is abandoned: never waited for, only reaped by a later stat once it has ended. So `phone list` exits as soon as it has printed, and the child ends when sshfs gives up. States: `live`, `dead` (listed, stat fails), `stalled` (listed, no answer), `absent` (not listed). This also bounds `mount()` and the batch checks of a running job, which share `is_live()`. (Changed 2026‑12‑04 after step 28's second cycle: the first version ran the stat in a daemon thread, and that thread kept the process alive after it had printed. See *Why the process lingered* below.)
- **Why the process lingered (step 28, second cycle): the abandoned stat thread, proven with a real FUSE mount.** Once a FUSE server has read a request, the kernel waits for the answer and not even `SIGKILL` ends that wait (`request_wait_answer` in `fs/fuse/dev.c`). A process can't finish exiting while one of its threads is in that wait. The stand‑in is `tests/fixtures/stall_fuse.py`, a FUSE filesystem mounted without root through the setuid `fusermount3` as sshfs is. It answers INIT, then holds every request unanswered for a set time, as sshfs does while its ssh link is dead. Against it, a process whose daemon thread stat'ed the mount printed at 0.53&nbsp;s and exited only when the 8&nbsp;s hold ended (8.04&nbsp;s). After `SIGKILL` at 2&nbsp;s its main thread was a zombie (`Z`) while the stat thread stayed in uninterruptible sleep (`D`), and it was gone only at 8.03&nbsp;s. That is the Pixel's "SIGABRT did not end it". The whole `erawan phone list` with a fake daemon and that mount (30&nbsp;s hold): before, it printed at 6.28&nbsp;s and exited at **31.32&nbsp;s**; with the child process it printed at 6.12&nbsp;s and exited at **6.36&nbsp;s**. (The extra second over the Pixel's 5.18&nbsp;s is this machine's own start‑up cost: the same command with no stall takes about 2&nbsp;s here, from the fake busctl's Python start‑ups.) No probe ran and busctl was a fake, so neither the probe nor busctl children kept the process alive. Regression tests: `StalledMountExitTests` (skipped where there is no `/dev/fuse` or `fusermount3`), which also checks that the stand‑in still holds a stat thread, and `StatChildTests` (a stand‑in stat that sleeps 30&nbsp;s is killed, abandoned without a `ResourceWarning`, and reaped by the next stat). Reads of files through the mount during a backup (`kdeconnect_transport.fetch`) run on the main thread, so a dead mount can stall a running job until sshfs gives up, but it can't hold a finished process open.
- **Overall deadline.** `phones()` runs within `DOCTOR_DEADLINE` (10&nbsp;s). A healthy listing takes about 1&nbsp;s; 10&nbsp;s leaves room for one stalled mount (5&nbsp;s) and one probe (2&nbsp;×&nbsp;1&nbsp;s), and is the usual limit for keeping a person's attention on a command that is working. A context variable holds the end time, and every busctl call (its `--timeout` and the wait for it), the stat and the probe are cut to what is left. Running out raises `DoctorDeadline`, which no per‑call handler catches; the section keeps the phones already checked and ends with *"note: KDE Connect was too slow: the check stopped after 10 seconds, so this list may be incomplete"*, without the "install KDE Connect" or "No phone paired" lines. The adb section keeps its own per‑call timeouts.
- **Probe for a reachable phone.** The probe runs whenever there is a known address (from the KDE Connect mount row) and the mount isn't live: the daemon calls the phone unreachable, or still calls it reachable while the mount is `dead` or `stalled`. A live mount is never probed, and an unreachable phone's leftover mount is never stat'ed. A `local` verdict means `firewall`, with the same advice, whatever the daemon says. A reachable phone with no mount row has no address, so it gets no probe and still shows as "not mounted": the limit is that KDE Connect reports no address over D‑Bus.
- **No stale mount error.** The doctor no longer reads `getMountError`. The doctor never mounts, so it can't know whether a mount attempt failed, and the daemon's value outlives a later good mount. `mount()` already puts the error into its `PhoneUnavailable` when `mountAndWait` fails, which is the only place it is shown now.

```mermaid
sequenceDiagram
    participant E as erawan phone list
    participant C as stat child (python3 -I -S)
    participant K as kernel FUSE
    participant S as sshfs, link dead
    E->>C: posix_spawn, streams on /dev/null
    C->>K: stat(mount root)
    K->>S: GETATTR (read, never answered)
    Note over E: waits on the child's pidfd, at most 5 s
    E->>C: SIGKILL (pending until the kernel wait ends)
    Note over E: prints the report, exits at once:<br/>nothing waits for the child
    Note over C,S: about 30 s later ssh gives up
    S-->>K: EIO
    K-->>C: the wait ends, SIGKILL takes effect
    Note over C: reaped by init (or by a later stat in a long job)
```

**Rejected, for the lingering process:** ending with `os._exit()` after printing. The kernel can't finish the process's exit either while a thread is in the FUSE wait, so only a stat outside the process helps.

**Rejected:** running all of `phones()` in a worker thread and abandoning it at the deadline. It would leave busctl children and a stuck thread running while `phone list` went on, and lose the phones already checked; passing the deadline down keeps every call bounded and keeps partial results. Also rejected, for the mount error: recording Erawan's own failed mounts in a state file for the doctor to show. That would mean plumbing in the backup path (out of scope here), and the job's own failure message already carries the error.

```mermaid
flowchart TD
    start([phone list]) --> dl[deadline: now + 10 s<br/>every call, stat and probe cut to what is left]
    dl --> names[deviceNames, then per phone:<br/>name, type, isPaired, isReachable]
    names --> r{daemon says<br/>reachable?}
    r -- no --> mp1[mountPoint, then the mount table row:<br/>address if listed, never stat'ed]
    r -- yes --> sftp{hasPlugin<br/>kdeconnect_sftp?}
    sftp -- no --> nosftp[no-sftp]
    sftp -- yes --> mp2[mountPoint, then the mount table row]
    mp2 --> st{stat of the mount root<br/>within 5 s, in a child process<br/>killed and abandoned if late}
    st -- answers --> live[reachable: mounted at ...<br/>never probed]
    st -- fails --> addr{address<br/>known?}
    st -- no answer --> addr
    mp1 --> addr
    addr -- no --> plain[reachable: not mounted<br/>unreachable: both pieces of advice]
    addr -- yes --> probe[probe TCP and UDP 1716<br/>at most 2 x 1 s]
    probe -- local --> fw[firewall:<br/>Allow TCP and UDP 1714-1764]
    probe -- remote or none --> keep[the daemon's state;<br/>a stalled mount says it does not answer]
    dl -. time runs out .-> stop[note: KDE Connect was too slow,<br/>the list may be incomplete]
```

**What it prints** (fake daemon, real defaults, an sshfs stall of 90&nbsp;s simulated by a blocking `os.stat`). The visible surface is these terminal lines, shown here as captured rather than as a separate mockup:

```text
--- stalled sshfs, probe verdict local: phones() took 5.19 s
📶 KDE Connect phones (Wi-Fi, no developer options)
  ✗ firewall     Pixel 8 Pro  3c0ced8d48eb48be817773b3034137a7
                 Blocked by this host's firewall: a probe to 192.168.4.35 port 1716
                 was rejected here (Operation not permitted).
  Fix, on this computer:
    Allow TCP and UDP 1714–1764 to and from 192.168.4.35 in its firewall.
--- stalled sshfs, probe verdict none: phones() took 5.27 s
📶 KDE Connect phones (Wi-Fi, no developer options)
  ● reachable    Pixel 8 Pro  3c0ced8d48eb48be817773b3034137a7
                 mounted at /run/user/1000/mnt/3c0ced8d48eb48be817773b3034137a7,
                 but the mount does not answer (a backup job remounts it)
  Use it:
    erawan backup plan 'kdeconnect://Pixel 8 Pro/storage/emulated/0/DCIM' DEST
--- 2 phones, daemon answers in 3.0 s: phones() took 10.00 s
📶 KDE Connect phones (Wi-Fi, no developer options)
  ● reachable    Phone 1  00000000000000000000000000000001
                 not mounted (a backup job mounts it)
  Use it:
    erawan backup plan 'kdeconnect://Phone 1/storage/emulated/0/DCIM' DEST
  note: KDE Connect was too slow: the check stopped after 10 seconds, so this list may be incomplete
```

**Tests** (`tests/test_kdeconnect_endpoint.py`, each written first and seen failing on the old code for its own reason): `DoctorDeadlineTests` covers a stat that never returns (old code: "phones() still running after 8 s"), the stalled‑mount line, `mount()` on a stat that never returns ("mount() still running after 8 s"), and a slow daemon across three phones (old code: still running after 8&nbsp;s; fixed: 1.51&nbsp;s against a 1.5&nbsp;s deadline). `PhoneDoctorTests` covers a reachable phone with a dead mount being probed and named (old code: "Expected 'probe' to be called once. Called 0 times."), a stale mount error never shown (old code: `getMountError` read), and a live mount never probed. The fake busctl gained a `delay` switch that honours `--timeout` like the real one. The real‑phone rerun is step 28.

**Not changed:** the backup run, remount logic, `adb://`, Quick Share. One user‑visible loss: the doctor no longer prints the "All files access" fix line. A failed mount's message still contains *"Permissions missing: filesystem access"*, and the user guide explains it. Adding the fix line to `mount()`'s message would change the backup run's output, which is out of scope here.

## Docs

Every phase updates the docs in the same commit as its code. Phase 1 is not done until all of these are:

| Doc | Phase 1 change |
|---|---|
| [`README.md`](../../README.md) | ~~Add Android phones to the source list in the opening paragraphs and to **Requirements** (`adb` on `PATH`, USB debugging). Add a phone node to the "How it works" Mermaid diagram.~~ Done in `48c6fa0`. |
| [`docs/user-guide.md`](../user-guide.md) | ~~New **Android phone paths** section beside *Docker container paths* and *Rsync over SSH*: the `adb://SERIAL/path` and `adb://usb/path` forms, turning on USB debugging (and that Wireless debugging is a different switch), what each `erawan phone list` state means and how to fix it, `/sdcard` normalisation, and the read‑only guarantee. Add a wizard sample session for the new "Android phone" choice under *Guided setup with the wizard*.~~ Done in `48c6fa0`. |
| [`docs/technical-spec.md`](../technical-spec.md) | ~~New **Android phone endpoints** section beside *Docker container endpoints*: the location grammar and refusals, serial binding and `PhoneEndpointChanged`, the user‑owned adb server (never the device coordinator's), the on‑phone catalog and SHA‑256,~~ and the copy method chosen from the phase 1 measurements. Done in `48c6fa0` except the measurement: the spec names the default method (tar below 8 MiB, `pull -a` above); measuring tar against `pull -a` needs the Pixel on USB. |
| [`man/man1/erawan.1`](../../man/man1/erawan.1) | ~~`phone list` (with `--wait` and `--json`), and `adb://` in the SOURCE description.~~ Done in `48c6fa0`. |
| [`docs/quick-start.md`](../quick-start.md) | ~~One short "back up a phone folder" example, if it fits the page's two use cases. Otherwise a link to the user guide section.~~ Done in `48c6fa0`. |
| Phase 0 | ~~A *Phone over SSH (Termux)* subsection in the user guide, showing the existing `ssh://` route. It ships before phase 1, since it is docs only.~~ Done in `66130c6`; the subsection uses an rclone SFTP source, because `ssh://` is a destination only. |

| Phase 1b (`kdeconnect://`) | Built 2026‑12‑03, in the same commit as the code: **README** (source list, a Wi‑Fi phone node in "How it works", a Requirements line); **user guide** (*Phone over Wi‑Fi (KDE Connect)* rewritten around `kdeconnect://`: setup, what Erawan does over D‑Bus, drops and remounts, what the hash proves and doesn't, the `phone list` states and the firewall probe, and the mounted‑folder route kept for GSConnect); **technical spec** (new *KDE Connect phone endpoints* section: grammar, the D‑Bus names read from kdeconnectd 25.12, binding, mount liveness, copy and verification, the probe); **man page** (`--source` grammar and paragraph, the `phone list` section, `ERAWAN_BUSCTL`, an example, `phone-verified.json`); **`--help`** of `backup run`, `backup plan` and `phone list`. |

| Phase 1c (`erawan phone receive`) | In the same commit as the command: **README** (a "no app" route in the source list and Requirements: the separately installed `quickshare` helper); **user guide** (*Phone without an app (Quick Share)*: install the helper, the phone‑side steps, PIN, what's checked and what isn't, drops, exit codes); **technical spec** (*Quick Share receive jobs*: adapter, the helper's lines, the job files, policy, reconciliation, the receipt hash); **man page** (`phone receive` section, `ERAWAN_QUICKSHARE`, an example, the job files); **`--help`** of `erawan` and `erawan phone receive`. |

Later phases add their own rows: `--include-from` and the guards (phase 2), source deletion (3), phone destinations (4), and MTP and Wi‑Fi (5). The landing page on indri.studio changes only once phones are released, and as a separate item.

## Open questions for Will

1. ~~**Where does the Flud parser live:** in Erawan or in torrent‑tv?~~ **Answered (Will, 2026‑12‑02): Flud isn't involved in Erawan.** The parser stays in torrent‑tv, and Erawan takes a generic `--include-from FILE`.
2. ~~**Family phones without developer mode.** Is MTP worth phase 5, or is the answer "install Termux"?~~ **Answered (Will, 2026‑12‑02): yes, MTP is in phase 5.** Family phones get `mtp://SERIAL/…` with no developer mode and no Termux.
3. ~~**Coordinator phones.** Should Erawan ever reach the coordinator's phones, or keep the two tools separate?~~ **Answered (Will, 2026‑12‑02): separate.** The coordinator transport and trigger are removed from the option space. Helpful, loosely coupled connections went to TODO: ~~Erawan's `phone list` marks coordinator‑managed phones as hands‑off,~~ and the coordinator gets an offsite backup of its exports through Erawan. ~~Will, 2026‑12‑03: a job may name one managed phone with `--allow-managed SERIAL` (saved with the job); `phone list` still marks it managed, and nothing else changes.~~ **Removed 2026‑12‑06** (see the update at the top).
4. ~~**Destination direction.** Is pushing media to a phone a real need, or just symmetry?~~ **Answered (Will, 2026‑12‑02): a real need, lower priority.** It stays as phase 4, after selection and deletion.
5. **Coordinator exception for the Pixel.** ~~Should the coordinator let the desktop user reach the Pixel on KDE Connect's ports only?~~ **Reframed (Will, 2026‑12‑03): "i don't like coordinator having exclusive control over my phone (especially) or any device".** The question moved to the coordinator's TODO as a T4 design item: scope its firewall to control channels, add a "release device" switch, and treat personal devices as guests. Once a phone is released, `kdeconnect://` and `adb://` work for it like any other phone.

## Mockups

Terminal output for the phone doctor and a phone backup plan. Each page shows the real states, not only the happy path.

[![erawan phone list: ready, MTP‑only, unauthorized, none attached](2026-12-02-android-phone-endpoints/phone-list.png)](2026-12-02-android-phone-endpoints/phone-list.html)

[![erawan backup plan with --include-from, plus a refused job](2026-12-02-android-phone-endpoints/phone-backup-plan.png)](2026-12-02-android-phone-endpoints/phone-backup-plan.html)

## Out of scope

- **iPhone.** libimobiledevice reaches DCIM only. That's a different project.
- **Root.** Nothing in this plan needs root or reads `/data/data`.
- **Any app‑specific knowledge.** Erawan never reads an app's private state, such as a torrent client's resume files. Outside tools do that and hand Erawan an `--include-from` list.
- **Syncthing‑style continuous sync.** Erawan runs reviewed, verified jobs, not a live mirror.

## Cost

None. No cloud resources. Everything runs on the local machine and the phone.

## Verification (phase 1)

1. `erawan phone list` with the Pixel unplugged prints the "none attached" state and exits 0.

    ```text
    $ lsusb | grep 18d1; echo "lsusb-18d1-exit=$?"
    lsusb-18d1-exit=1
    $ ERAWAN_ADB=/opt/wf-device-coordinator/bin/adb erawan phone list; echo "exit=$?"
    📱 Android phones
      No phone on USB.
      To add one:
        · Plug it in with a data cable (some cables only charge).
        · Turn on Developer options → USB debugging.
    exit=0
    ```

    **PASS.** Run with `ERAWAN_ADB` because `adb` is not on `PATH` on this machine; the only binary is `/opt/wf-device-coordinator/bin/adb`.

2. With the Pixel plugged in and USB debugging **off**, `erawan phone list` reports `mtp-only` and names the USB debugging switch.

    ```text
    $ lsusb -d 18d1:; ERAWAN_ADB=/opt/wf-device-coordinator/bin/adb erawan phone list; echo "exit=$?"
    Bus 003 Device 015: ID 18d1:4ee1 Google Inc. Nexus/Pixel Device (MTP)
    📱 Android phones
      ▲ mtp-only     Pixel 8 Pro  3A131FDJG005WF · USB 3-1 · 18d1:4ee1
                     The phone offers file transfer (MTP) only, no adb interface.
      Fix, on the phone:
        Settings → System → Developer options → USB debugging ON
        (Wireless debugging is a different switch and does not count.)
        Then tap Allow when "Allow USB debugging?" appears.
      Waiting for it?  erawan phone list --wait   (returns when ready)
    exit=0
    ```

    **PASS** (2026‑12‑03, USB debugging was off). Note: after turning the switch on, Android first shows a confirmation "Allow USB debugging? (Cancel) (OK)"; the phone stays `mtp-only` until OK is tapped.

3. With USB debugging on and not yet allowed, it reports `unauthorized`. After Allow it reports `ready`.

    ```text
    $ lsusb -d 18d1:; ERAWAN_ADB=/opt/wf-device-coordinator/bin/adb erawan phone list   # after revoking authorisations, debugging on
    Bus 003 Device 022: ID 18d1:4ee2 Google Inc. Nexus/Pixel Device (MTP + debug)
    📱 Android phones
      ✗ unauthorized Pixel 8 Pro  3A131FDJG005WF · USB 3-1
                     USB debugging is on, but this computer is not allowed yet.
      Fix, on the phone:
        Unlock it and tap Allow on "Allow USB debugging?".
        No prompt? Unplug and replug the cable, or toggle USB debugging off/on.
    exit=0
    (dialog fingerprint matched this machine: A9:A2:28:B3:8A:B7:4D:4A:39:99:AD:81:EB:EE:9B:F3; Allow tapped)
    $ ERAWAN_ADB=/opt/wf-device-coordinator/bin/adb erawan phone list
    Bus 003 Device 022: ID 18d1:4ee2 Google Inc. Nexus/Pixel Device (MTP + debug)
    📱 Android phones
      ● ready        Pixel 8 Pro  3A131FDJG005WF · USB 3-1
                     Android 17 · 23.1 GB free of 118 GB (80 % full)
      Use it:
        erawan backup plan adb://3A131FDJG005WF/storage/emulated/0/DCIM DEST
    exit=0
    ```

    **PASS** (2026‑12‑03).

4. `erawan backup plan adb://usb/storage/emulated/0/Download/torrents ~/tmp/phone-test` lists the same files as `adb -d shell ls /storage/emulated/0/Download/torrents`.

    ```text
    $ adb -d shell "find /storage/emulated/0/Download/torrents -type f | wc -l"
    182
    $ erawan backup plan adb://usb/storage/emulated/0/Download/torrents ~/tmp/phone-test   # head
    PHONE	📱 Pixel 8 Pro 3A131FDJG005WF · adb over USB · ready · Android 17
    COPY	182 files in 15 batches · 100 small files by adb exec-out tar, 82 by adb pull -a
    COPY_OR_SKIP	182 files	12,223,835,644 source bytes
    MISSING_SOURCE	0 files	0 source bytes
    ```

    **PASS on file count only** (2026‑12‑03): 182 = 182. Individual paths were not diffed.

5. `erawan backup run` of a 3‑file fixture folder on the phone copies all three, and the SHA‑256 on the phone equals the SHA‑256 of each copy.

    ```text
    $ erawan backup run adb://usb/storage/emulated/0/Download/erawan-fixture /run/media/will/worktrees/erawan-phone-fixture-dest --state-dir <scratch>
    ✓ Verified 3 files from 📱 adb://usb/storage/emulated/0/Download/erawan-fixture (SHA-256 on the phone equals each copy). The phone was not modified.
    run-exit=0
    copies:                                                                     phone (adb shell sha256sum):
    b6a98d9ce9a2d9149288fa3df42d377c3e42737afdcdaf714e33c0a100b51060  ./a.txt   (same)
    dea55137c992c3cb56cbbc37780a22799e24be75ef3fc02f9535f90b729b32fc  ./b.bin   (same)
    ae9a6306a205417afddd14316cc1d0d5e04a98f1be10865dce643925ee070ce2  ./sub/c.txt (same)
    ```

    **PASS** (2026‑12‑03) with a 3‑file fixture (6 B, 300 000 B, 6 B) pushed to `Download/erawan-fixture` and removed afterwards. The `adb exec-out tar` against `adb pull -a` measurement was run afterwards and is in the technical spec (small files: tar 2.5 to 4 times faster; 100 MB file: pull about 3 times faster).

6. `adb://sdcard/../etc` and other unsafe paths are refused with the same messages as `docker://`.

    ```text
    $ for loc in 'sdcard/../etc' 'usb/storage//emulated' 'usb/storage/./emulated' $'usb/storage/line\nfeed'; do
        for scheme in adb docker; do printf '%s://%q → ' "$scheme" "$loc"
        erawan backup plan "$scheme://$loc" /run/media/will/worktrees/x 2>&1 | tail -1; done; done
    adb://sdcard/../etc → erawan backup plan: error: Android phone location cannot contain empty, . or .. path components
    docker://sdcard/../etc → erawan backup plan: error: Docker location cannot contain empty, . or .. path components
    adb://usb/storage//emulated → erawan backup plan: error: Android phone location cannot contain empty, . or .. path components
    docker://usb/storage//emulated → erawan backup plan: error: Docker location cannot contain empty, . or .. path components
    adb://usb/storage/./emulated → erawan backup plan: error: Android phone location cannot contain empty, . or .. path components
    docker://usb/storage/./emulated → erawan backup plan: error: Docker location cannot contain empty, . or .. path components
    adb://$'usb/storage/line\nfeed' → erawan backup plan: error: Android phone location cannot contain control characters
    docker://$'usb/storage/line\nfeed' → erawan backup plan: error: Docker location cannot contain control characters
    ```

    **PASS.** Same rule and wording as `docker://`; only the endpoint name in the message differs.

7. The phone's file count and bytes are unchanged after the job (no source deletion in phase 1).

    ```text
    $ diff before.txt after.txt     # path, size, mtime and sha256sum of every fixture file on the phone
    (no output: identical, 6 lines)
    $ adb -d shell "find /storage/emulated/0/Download/torrents -type f | wc -l"
    182
    ```

    **PASS** (2026‑12‑03) for the fixture; the torrents folder still holds 182 files.

    **Rerun of steps 4, 5 and 7 on 2026‑12‑04** (Pixel on USB again, current code). The coordinator now manages this Pixel, so `phone list` shows it as `managed` and every job needs `--allow-managed 3A131FDJG005WF` (the run logs that it overrides the rule).

    ```text
    $ erawan backup plan adb://usb/storage/emulated/0/Download/torrents ~/tmp/phone-test --allow-managed 3A131FDJG005WF
    PHONE	📱 Pixel 8 Pro 3A131FDJG005WF · adb over USB · ready · Android 17
    COPY	182 files in 15 batches · 100 small files by adb exec-out tar, 82 by adb pull -a
    $ adb -d shell "find /storage/emulated/0/Download/torrents -type f | wc -l"      → 182
    $ erawan backup run adb://usb/storage/emulated/0/Download/erawan-fixture /dev/shm/adb-fixture-dest --allow-root-dest --allow-managed 3A131FDJG005WF
    ✓ Verified 3 files from 📱 adb://usb/storage/emulated/0/Download/erawan-fixture (SHA-256 on the phone equals each copy). The phone was not modified.
    run-exit=0
    $ adb -d shell "rm -rf …/erawan-fixture"  → fixture removed; torrents folder still 182 files
    ```

    **PASS** again. Steps 2 and 3 (debugging off, then unauthorized) were run on 2026‑12‑03 and need a phone state that only the owner can set; they are not repeated.

8. Unit tests for `adb_endpoint.split/normalize/join/parent` pass in the existing test suite.

    ```text
    $ python3 -m pytest -q tests/test_adb_endpoint.py -k SpellingTests
    ....                                                        [100%]
    4 passed, 20 deselected, 13 subtests passed in 0.10s
    $ python3 -m pytest -q tests
    503 passed, 14 skipped, 144 subtests passed in 780.28s (0:13:00)
    ```

    **PASS.**

9. Every row of the phase 1 table under **Docs** is done: `grep -n 'adb://' README.md docs/user-guide.md docs/technical-spec.md man/man1/erawan.1` finds the new sections, `man -l man/man1/erawan.1` shows `phone list`, and the user guide section renders with no warnings in `task md`.

    ```text
    $ grep -n 'adb://' README.md docs/user-guide.md docs/technical-spec.md man/man1/erawan.1 | cut -c1-90
    docs/technical-spec.md:13:`adb://SERIAL/absolute/path` and `adb://usb/absolute/path` are typed locations
    docs/technical-spec.md:17:**Serial binding.** `resolve(location, expected=None)` maps `usb` to the only US
    README.md:9:The source can be a readable local directory, a configured rclone remote (including a
    docs/user-guide.md:73:  Folder on the phone [adb://3A131FDJG005WF/storage/emulated/0/DCIM]:
    docs/user-guide.md:74:  ✓ Readable directory: adb://3A131FDJG005WF/storage/emulated/0/DCIM
    docs/user-guide.md:84:  --source adb://3A131FDJG005WF/storage/emulated/0/DCIM \
    docs/user-guide.md:316:An Android phone can be a backup **source** over USB, through `adb`. Write the fol
    docs/user-guide.md:320:erawan backup plan adb://usb/storage/emulated/0/DCIM /run/media/you/card/phone-dc
    docs/user-guide.md:321:erawan backup run adb://3A131FDJG005WF/storage/emulated/0/Download/torrents /run/
    docs/user-guide.md:322:erawan directories browse adb://usb/storage/emulated/0
    docs/user-guide.md:343:**One job, one phone.** `adb://usb` is resolved to a serial when a job starts, and
    man/man1/erawan.1:45:.BI --source " DIR|REMOTE:PATH|docker://CONTAINER/path|adb://SERIAL/path"
    man/man1/erawan.1:654:.BI --source " DIR|REMOTE:PATH|docker://CONTAINER/path|adb://SERIAL/path"
    man/man1/erawan.1:657:over USB, adb://SERIAL/absolute/path or adb://usb/absolute/path, to copy.
    man/man1/erawan.1:661:An adb:// source is read through the user's own adb server, always with
    man/man1/erawan.1:663:run. adb://usb means the only phone ready on USB; the job binds the serial it
    man/man1/erawan.1:664:resolved and stops (exit 4) when another phone answers for adb://usb or the
    man/man1/erawan.1:1012:erawan backup plan adb://usb/storage/emulated/0/DCIM \\
    man/man1/erawan.1:1014:erawan backup run adb://usb/storage/emulated/0/DCIM \\
    man/man1/erawan.1:1062:The adb client used for adb:// sources and phone list, when adb is not on
    $ man -l man/man1/erawan.1 | grep -n "phone list"
    44:       erawan phone list [--wait [--timeout SECONDS]] [--json]
    517:       phone list
    952:       erawan phone list
    $ ~/python-tui-lib/scripts/md-to-html.sh docs/user-guide.md
    Style: j-bladerunner
    /home/will/tmp/user-guide.html (1025 KB)
    ```

    **PASS.** Erawan has no Taskfile, so `task md` was run as the script it wraps, `md-to-html.sh`; it printed no warnings.

## Verification (phase 1b: `kdeconnect://`)

Built 2026‑12‑03. The endpoint is `bin/kdeconnect_endpoint.py` (grammar, D‑Bus through `busctl`, mount, catalog, firewall probe), the copy step `bin/kdeconnect_transport.py`, the source `KdeConnectSource` in `bin/remote_source.py` (a new `PhoneSource` base shared with `AdbSource`, so `bin/adb_transport.py` runs both), and the doctor section in `bin/phone.py`. Tests use `tests/fixtures/fake_busctl.py` (a daemon in a JSON file, writing a fake mount table) and a plain directory as the mount.

**Measured against the real daemon, read‑only (2026‑12‑03).** The design's D‑Bus names hold on kdeconnectd 25.12: `busctl --user introspect org.kde.kdeconnect /modules/kdeconnect/devices/ID/sftp` lists `mountAndWait → b`, `mountPoint → s`, `isMounted → b`, `getMountError → s`, `unmount`; the device object has properties `name`, `type`, `isPaired`, `isReachable` and `hasPlugin(s)`; the daemon has `deviceNames(bb) → a{ss}`. The mount is `fuse.sshfs` from `kdeconnect@192.168.4.35:/` at `/run/user/1000/ID`, and `getDirectories` names `/run/user/1000/ID/storage/emulated/0`. The daemon reports **no device address** over D‑Bus, so the firewall probe takes it from the phone's KDE Connect mount row and runs only when one exists. Nothing was mounted, browsed or copied from the phone.

**Findings that shaped the build.** (1) `kdeconnect://` parses as an rclone remote named `kdeconnect:` unless excluded, so `locations.is_remote` excludes it. (2) `select()` never reports a queued ICMP error; the probe waits with `poll()` for `POLLERR`. (3) GSConnect has its own D‑Bus interface, so `kdeconnect://` needs the KDE Connect daemon; the user guide keeps the mounted‑folder route for GSConnect.

10. The KDE Connect tests pass with fakes only, and the adb tests stay green.

    ```text
    $ python3 -m pytest -q tests/test_kdeconnect_endpoint.py
    ..............................                    [100%]
    30 passed, 23 subtests passed in 16.83s
    $ python3 -m pytest -q tests/test_adb_endpoint.py
    ....................................................                                               [100%]
    52 passed, 46 subtests passed in 23.85s
    $ python3 -m pytest -q tests
    581 passed, 14 skipped, 202 subtests passed in 646.16s (0:10:46)
    ```

    **PASS.** (The full run started before a last cosmetic change to the doctor's line wrapping in `bin/phone.py`; both targeted files above were rerun after it.) They cover the grammar and refusals (same wording as `adb://` and `docker://`), resolution by id, name and case, ambiguity and a changed phone, a missing daemon, the method allow‑list, mount, stale‑mount remount and each refusal, the doctor's states (it never calls `mountAndWait`), a whole job (copy, SHA‑256, mtime, read‑only phone files, rerun, exclusion prune), `--verify-mode content` reading twice, a differing copy never published, a dropped mount remounted and retried, a phone gone stopping with exit 4 and resuming, another phone answering for the name, refused options, and `backup plan`. The probe's kernel path (`IP_RECVERR`, `poll`) is exercised against loopback.

11. `--help` names the new source and section.

    ```text
    $ erawan backup run --help | tr -s ' \n' ' ' | grep -o 'kdeconnect://DEVICE/path ([^)]*)'
    kdeconnect://DEVICE/path (Android phone over Wi-Fi through KDE Connect, DEVICE its KDE Connect name or id)
    $ erawan backup plan --help | tr -s ' \n' ' ' | grep -o 'kdeconnect://DEVICE/path ([^)]*)'
    kdeconnect://DEVICE/path (Android phone over Wi-Fi through KDE Connect, DEVICE its KDE Connect name or id)
    $ erawan phone list --help | grep -n "KDE Connect\|ERAWAN_BUSCTL"
    3:List Android phones on USB and over KDE Connect, the state of each, and the one
    13:KDE Connect (Wi-Fi, no developer options): reads the paired phones from the
    14:user's own KDE Connect daemon over D-Bus. It never mounts, pairs or starts the
    17:ERAWAN_BUSCTL names the busctl client; empty switches this section off.
    ```

    **PASS.**

12. The doctor's KDE Connect section, as printed with the fake daemon (a reachable phone with a missing permission, and an unreachable one whose probe was rejected locally):

    ```text
    📶 KDE Connect phones (Wi-Fi, no developer options)
      ● reachable    Pixel 8 Pro  3c0ced8d48eb48be817773b3034137a7
                     not mounted (a backup job mounts it)
                     Last mount error: Permissions missing: filesystem access
      Fix, on the phone:
        Settings → Apps → Special app access → All files access → KDE Connect ON
      Use it:
        erawan backup plan 'kdeconnect://Pixel 8 Pro/storage/emulated/0/DCIM' DEST
      ✗ firewall     Moto G  9f00aa11bb22cc33dd44ee55ff667788
                     Blocked by this host's firewall: a probe to 192.168.4.61 port 1716
                     was rejected here (Operation not permitted).
      Fix, on this computer:
        Allow TCP and UDP 1714–1764 to and from 192.168.4.61 in its firewall.
    ```

    **PASS** (fake daemon; the real run is step 14). **Changed in `8eae260`:** the doctor no longer prints the last mount error or the All files access fix under a phone that isn't mounted (the daemon's error is stale after a good mount, see step 14).

13. Every phase 1b doc row is done: `grep -c 'kdeconnect://' README.md docs/user-guide.md docs/technical-spec.md man/man1/erawan.1` finds them, and the README and user guide render with no warnings.

    ```text
    $ grep -c 'kdeconnect://' README.md docs/user-guide.md docs/technical-spec.md man/man1/erawan.1
    README.md:3
    docs/user-guide.md:8
    docs/technical-spec.md:1
    man/man1/erawan.1:7
    $ ~/python-tui-lib/scripts/md-to-html.sh README.md docs/user-guide.md
    Style: l-vangogh
    /home/will/tmp/README.html (1119 KB)
    /home/will/tmp/user-guide.html (1165 KB)
    ```

    **PASS.** No `mermaid.ink render failed` warning.

14. `erawan phone list` shows the Pixel as `reachable` with a `backup plan` line, and never mounts it. Run 2026‑12‑04 (Pixel on Wi‑Fi, KDE Connect paired).

    ```text
    $ erawan phone list; echo "exit=$?"
    📶 KDE Connect phones (Wi-Fi, no developer options)
      ● reachable    Pixel 8 Pro  3c0ced8d48eb48be817773b3034137a7
                     mounted at /run/user/1000/3c0ced8d48eb48be817773b3034137a7
      Use it:
        erawan backup plan 'kdeconnect://Pixel 8 Pro/storage/emulated/0/DCIM' DEST
    exit=0
    $ erawan phone list --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["kdeconnect"]["phones"])'
    [{'id': '3c0ced8d48eb48be817773b3034137a7', 'name': 'Pixel 8 Pro', 'type': 'phone', 'paired': True, 'reachable': True, 'state': 'reachable', 'mounted': True, 'mount_point': '/run/user/1000/3c0ced8d48eb48be817773b3034137a7', 'address': '192.168.4.35', 'probe': None}]
    # never mounts: unmount through the daemon, list, check isMounted
    $ busctl ... sftp unmount; busctl ... sftp isMounted
    b false
    $ erawan phone list      (after the unmount)
      ● reachable    Pixel 8 Pro  3c0ced8d48eb48be817773b3034137a7
                     not mounted (a backup job mounts it)
                     Last mount error: Permissions missing: filesystem access
    $ busctl ... sftp isMounted
    b false
    ```

    **PASS.** The listing never mounted the phone (`isMounted` stayed false). **Finding:** the daemon's `getMountError` still returned "Permissions missing: filesystem access" after `mountAndWait` returned `true` and `/run/user/1000/<id>/storage` appeared. The error is stale, so `phone list` shows a misleading "Fix, on the phone" hint on an unmounted phone that mounts fine. To fix: show the error only when `mountAndWait` fails, or when `isMounted` is false after a mount attempt.

    **Fixed in `8eae260`:** `phone list` no longer reads `getMountError`; only a failed `mount()` (a backup job's `mountAndWait` returning false) reports it. Regression test: `test_a_stale_mount_error_is_never_shown_under_a_phone_that_is_not_mounted`.

15. `erawan backup plan` lists the same files as a listing through the mount. Run 2026‑12‑04 on `Documents` (3 files, an existing small folder: the step 5 fixture had been removed from the phone, and a read‑only source must not push one over Wi‑Fi).

    ```text
    $ erawan backup plan 'kdeconnect://Pixel 8 Pro/storage/emulated/0/Download/erawan-fixture' ~/tmp/kde-test --limit 0
    $ ID=3c0ced8d48eb48be817773b3034137a7; /usr/bin/find "/run/user/$(id -u)/$ID/storage/emulated/0/Documents" -type f | wc -l
    3
    $ erawan backup plan 'kdeconnect://Pixel 8 Pro/storage/emulated/0/Documents' ~/tmp/kde-test --limit 0; echo "exit=$?"
    SOURCE	kdeconnect://Pixel 8 Pro/storage/emulated/0/Documents
    PHONE	📱 Pixel 8 Pro 3c0ced8d48eb48be817773b3034137a7 · KDE Connect over Wi-Fi · mounted at /run/user/1000/3c0ced8d48eb48be817773b3034137a7
    COPY	3 files in 1 batches · read through KDE Connect's SFTP mount (about 3 MB/s over Wi-Fi)
    PHONE_VERIFY	SHA-256 of the bytes read through the mount vs SHA-256 of each copy
    PHONE_SOURCE	never modified (no --delete-source-after-verify for phones)
    COPY_OR_SKIP	3 files	820,489 source bytes
    VERIFY	3 files	820,489 source bytes
    693250	COPY_OR_SKIP	20240710 Spain hotel.pdf	remote equality unknown
    127239	COPY_OR_SKIP	Puesto de inspección fronterizo.pdf	remote equality unknown
    0	COPY_OR_SKIP	.19af23407bb8203dcc920c98bba56c32.obb	remote equality unknown
    exit=0
    ```

    **PASS.** The plan's 3 files (820 489 bytes) match the 3 files `find` sees through the mount.

16. `erawan backup run` of the fixture copies all three; the SHA‑256 of each copy equals the phone's own `sha256sum` over adb (a cross‑check `kdeconnect://` cannot make by itself), and the phone's listing is unchanged.

    ```text
    $ adb -d shell 'cd /storage/emulated/0/Download/erawan-fixture && find . -type f -exec stat -c "%n %s %Y" {} + && find . -type f -exec sha256sum {} +' > before.txt
    $ erawan backup run 'kdeconnect://Pixel 8 Pro/storage/emulated/0/Download/erawan-fixture' /run/media/will/worktrees/erawan-kde-fixture-dest --state-dir ~/tmp/kde-state; echo "run-exit=$?"
    $ (cd /run/media/will/worktrees/erawan-kde-fixture-dest && /usr/bin/find . -type f -exec sha256sum {} +)
    $ adb -d shell 'cd /storage/emulated/0/Download/erawan-fixture && find . -type f -exec stat -c "%n %s %Y" {} + && find . -type f -exec sha256sum {} +' > after.txt; diff before.txt after.txt
    ```

    Wi‑Fi half, run on `Documents` with a tmpfs destination (`/dev/shm/erawan-kde-dest`; the `worktrees` drive was not mounted, and the destination must be below a non‑root mounted filesystem):

    ```text
    $ erawan backup run 'kdeconnect://Pixel 8 Pro/storage/emulated/0/Documents' /dev/shm/erawan-kde-dest --state-dir <scratch>; echo "exit=$?"
    ✓ Verified 3 files from 📱 kdeconnect://Pixel 8 Pro/storage/emulated/0/Documents (SHA-256 of each copy equals the SHA-256 of the bytes read through KDE Connect). The phone was not modified.
    exit=0
    $ (cd /dev/shm/erawan-kde-dest && sha256sum -- * .[!.]*)
    df50c6039927a22f86d775d64da9935228a65c8509b88729c38303019b0bb347  20240710 Spain hotel.pdf
    0a2399ab59241394610da4c670302148d079707c78876ed464db55f37e3abe6d  Puesto de inspección fronterizo.pdf
    e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  .19af23407bb8203dcc920c98bba56c32.obb
    $ (cd "$MOUNT/Documents" && sha256sum -- * .[!.]*)     # identical three hashes
    $ find "$MOUNT/Documents" -type f | wc -l              # same listing as before the run
    3
    ```

    **PASS (Wi‑Fi half).** All three copies equal the bytes read through the mount, and the phone's listing is unchanged. **Not yet shown:** that those bytes equal what is stored on the phone; that needs `sha256sum` over adb with the Pixel on USB (adb is not on this machine's PATH, and the coordinator lists the Pixel, so the cross‑check needs `--allow-managed` or `ERAWAN_COORDINATOR_CLI=`).

    adb cross‑check, run 2026‑12‑04 with the Pixel on USB (serial `3A131FDJG005WF`, USB debugging on, VPN off), through the SDK's adb directly (`/home/will/android-sdk-local/platform-tools/adb`) and read‑only: Erawan's own `adb://` source refuses this phone because the coordinator lists it (`managed`), so the phone's `sha256sum` was taken with `adb shell` instead.

    ```text
    $ adb -s 3A131FDJG005WF shell 'cd /sdcard/Documents && for f in * .[!.]*; do sha256sum -- "$f"; done'
    df50c6039927a22f86d775d64da9935228a65c8509b88729c38303019b0bb347  20240710 Spain hotel.pdf
    0a2399ab59241394610da4c670302148d079707c78876ed464db55f37e3abe6d  Puesto de inspección fronterizo.pdf
    e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  .19af23407bb8203dcc920c98bba56c32.obb
    $ adb -s 3A131FDJG005WF shell 'cd /sdcard/Pictures/Screenshots && find . -type f -exec sha256sum {} +' | sort -k2 | wc -l
    1036
    $ diff <(sort -k2 copy-all.sha) <(sort -k2 phone-adb.sha); echo "diff rc=$?"      # step 17's 1,036 copies against the phone's own hashes
    diff rc=0
    ```

    **PASS.** The three `Documents` hashes over adb equal the copies from the Wi‑Fi run above, and all 1,036 `Pictures/Screenshots` hashes over adb equal step 17's copies. The bytes read through KDE Connect equal what the phone stores.

**Condition found afterwards (2026‑12‑04): the Pixel had a VPN on during the first runs of steps 14 to 17.** The computer had none (`ip -br addr` shows only `wlp0s20f3` 192.168.4.25 and a down `docker0`; `ip route get 192.168.4.35` goes straight out `wlp0s20f3`). The phone's own VPN routing was not inspected, and how KDE Connect reached the phone through it is unexplained. Steps 14 to 16 (Wi‑Fi half) were rerun with the VPN off:

```text
$ busctl ... sftp unmount; busctl ... sftp isMounted
b false
$ erawan phone list       → ● reachable  Pixel 8 Pro  …  not mounted (a backup job mounts it); exit=0
$ erawan phone list --json → 'state': 'reachable', 'mounted': False, 'mount_error': None
$ busctl ... sftp isMounted
b false
$ erawan backup plan 'kdeconnect://Pixel 8 Pro/storage/emulated/0/Documents' ~/tmp/kde-test --limit 0
COPY_OR_SKIP  3 files  820,489 source bytes ; exit=0       (find through the mount: 3)
$ erawan backup run 'kdeconnect://…/Documents' /dev/shm/erawan-kde-dest --state-dir <scratch>
✓ Verified 3 files … The phone was not modified.  exit=0
(sha256sum of the three copies equals sha256sum through the mount: df50c603…, 0a2399ab…, e3b0c442…; listing still 3 files)
```

**PASS** (steps 14, 15 and the Wi‑Fi half of 16, VPN off).

17. A dropped connection stops cleanly or remounts; rerunning the same command finishes, and every copy's SHA‑256 matches. Run 2026‑12‑04 on `Pictures/Screenshots` (1,036 files, 509 MB) to a tmpfs destination, Wi‑Fi switched off on the phone mid‑run for about 20 seconds.

    **First attempt (VPN on): FAIL, found a bug.** The daemon answered `KDE Connect org.kde.kdeconnect.device.sftp failed: Call failed: Connection timed out`. It escaped `mount()` as a bare `RuntimeError`: argparse‑style usage dump, exit 2, no advice. Fixed in `0bd89c8` (`mount()` turns a failed daemon call into `PhoneUnavailable`; regression test `test_a_daemon_call_that_times_out_mid_run_is_the_phone_being_away`, using a new `call_fails` switch in the fake busctl). A rerun while the phone was still away then printed the clean message and `exit=4`.

    **Second attempt (VPN off, after the fix):**

    ```text
    $ erawan backup run 'kdeconnect://Pixel 8 Pro/storage/emulated/0/Pictures/Screenshots' /dev/shm/erawan-kde-drop --state-dir <scratch>
    (Wi‑Fi off on the phone for about 20 s, then on; the run stopped at 08:54:26)
    ✗ … KDE Connect lost the phone (… Call failed: Connection timed out): open KDE Connect on the phone, on the same Wi-Fi, and rerun the same command
      Nothing was deleted. 320 files copied and verified so far.
      Open KDE Connect on the phone, on the same Wi-Fi (erawan phone list), and resume:
        erawan backup run kdeconnect://Pixel 8 Pro/storage/emulated/0/Pictures/Screenshots "/dev/shm/erawan-kde-drop" --job kde-drop-state
    (phone back on Wi‑Fi at once; KDE Connect listed it again a few minutes later)
    $ erawan backup run … (same command)
    ✓ Verified 1,036 files from 📱 kdeconnect://Pixel 8 Pro/storage/emulated/0/Pictures/Screenshots (SHA-256 of each copy equals the SHA-256 of the bytes read through KDE Connect). The phone was not modified.
    exit=0
    $ sha256sum of every copy vs every file read through the mount, sorted, diffed
    IDENTICAL: 1036 files
    $ find "$MOUNT/Pictures/Screenshots" -type f | wc -l
    1036
    ```

    **PASS.** The run stopped with the advice and without deleting anything, the same command finished, and all 1,036 copies equal the bytes the mount serves. Not captured: the exit code of the second attempt's stop (the run was started with `nohup`; the log shows the message). Those bytes also equal what the phone stores: the same 1,036 copies match the phone's own `sha256sum` over adb (step 16).

18. A local reject rule is named as this host's firewall. Mount the phone (step 15), add a reject rule for its address, check `phone list`, then remove the rule. Record whether the daemon kept the stale mount row (then `firewall` is expected) or unmounted it (then there is no address, no probe, and the plain `unreachable` advice is expected). Run 2026‑12‑04, VPN off, root through `pkexec` (`sudo` has no terminal in the agent's shell). **Closed by steps 28 and 30 (PASS).**

    ```text
    $ busctl … sftp mountAndWait  → b true ; phone list --json → 'state': 'reachable', 'mounted': True, 'address': '192.168.4.35'
    $ pkexec sh -c "nft add table inet erawan_step18 && nft add chain inet erawan_step18 out '{ type filter hook output priority 0; }' && nft add rule inet erawan_step18 out ip daddr 192.168.4.35 reject"
    $ ping -c1 192.168.4.35        → 1 packets transmitted, 0 received, +1 errors, 100% packet loss
    $ busctl … sftp isMounted      → b true          (the daemon kept its mount row, and kept it for the next 2 minutes)
    $ erawan phone list            (first call, 60 s limit)  → Terminated, exit 143: it HUNG
    $ erawan phone list --json     → 'state': 'reachable', 'mounted': False, 'address': '192.168.4.35', 'probe': None
    $ erawan phone list            → ● reachable  Pixel 8 Pro … not mounted (a backup job mounts it)   (1.2 s)
    $ (poll every 10 s for 2 minutes)  → still 'reachable', never 'unreachable', never 'firewall'
    $ python3 -c "import kdeconnect_endpoint as k; print(k.probe('192.168.4.35'))"
    {'address': '192.168.4.35', 'port': 1716, 'verdict': 'local', 'detail': 'Operation not permitted'}
    $ pkexec nft delete table inet erawan_step18 ; ping -c2 192.168.4.35 → 2 received ; table gone
    ```

    **PARTLY PASS.** The probe itself names the rule (`verdict: local`, EPERM), so detection works. But in this scenario `phone list` never printed the firewall advice: the daemon kept reporting the phone reachable for 2 minutes with the rule in place, and the probe only runs for an unreachable phone. Two defects found, neither fixed:

    1. **`phone list` hung for over 60 s** on its first call while the kernel still listed the now‑dead sshfs mount. The likeliest cause is `is_live()` (`os.stat` of the mount root blocking on a half‑dead sshfs); not proven, because the same call took 1.2 s once the kernel row had gone. A bounded stat would fix it.
    2. **A reachable phone that this host's firewall blocks is shown as `reachable … not mounted (a backup job mounts it)`**, with no firewall advice; the job then fails at mount time. The probe should also run when the daemon says reachable but there is a known address and the mount is not live.

    **Fixed in `8eae260`** (design and evidence: *Phone doctor: deadline, bounded stat, probe for a reachable phone* under Design notes). (1) The hang was the stat of the half‑dead sshfs mount, reproduced with fakes: the old `phones()` took exactly as long as that stat blocked, and sshfs (`ServerAliveInterval=30`) gives up only after about 90&nbsp;s. The 1.2&nbsp;s later calls still had the mount row (the JSON shows the address); their stat failed fast once ssh had given up. The stat is now bounded at 5&nbsp;s, and the whole KDE Connect check at 10&nbsp;s. (2) The probe now also runs for a reachable phone with a known address and a mount that isn't live. Regression tests: `DoctorDeadlineTests`, `test_a_reachable_phone_with_a_dead_mount_is_probed_and_the_firewall_named`. Real‑phone rerun: step 28.

    ```text
    $ PHONE=192.168.4.35
    $ sudo nft add table inet erawan_probe_test
    $ sudo nft add chain inet erawan_probe_test out '{ type filter hook output priority 0; policy accept; }'
    $ sudo nft add rule inet erawan_probe_test out ip daddr $PHONE reject
    $ grep kdeconnect /proc/self/mountinfo; erawan phone list
    $ sudo nft delete table inet erawan_probe_test
    ```

28. **RUN 2026‑12‑04: PARTLY PASSES, the firewall is named but the time bound was not met (see the result below). Closed by step 30, which passes.** (Pixel on the same Wi‑Fi, KDE Connect paired, VPN off; root through `pkexec`.) Step 18 again, with the fixes from `8eae260` (*Phone doctor: deadline, bounded stat, probe for a reachable phone*, under Design notes). Numbered after the phase 1c steps so their numbers stay. Expected: with the reject rule in place, every `phone list` returns within the KDE Connect deadline (10&nbsp;s for that section; the whole command well under 15&nbsp;s) and exits 0. While the kernel still lists the phone's mount row, each call shows `✗ firewall … Allow TCP and UDP 1714–1764 to and from 192.168.4.35`. Once the row has gone, there is no address left to probe, so the plain advice is expected: record when that happens. After the rule is removed, the table is gone and the phone is `reachable` again.

    ```text
    $ ID=3c0ced8d48eb48be817773b3034137a7; PHONE=192.168.4.35
    $ busctl --user call org.kde.kdeconnect /modules/kdeconnect/devices/$ID/sftp org.kde.kdeconnect.device.sftp mountAndWait
    $ erawan phone list --json | python3 -c 'import json,sys; p=json.load(sys.stdin)["kdeconnect"]["phones"][0]; print(p["state"], p["mounted"], p["address"])'
    $ pkexec sh -c "nft add table inet erawan_step18 && nft add chain inet erawan_step18 out '{ type filter hook output priority 0; policy accept; }' && nft add rule inet erawan_step18 out ip daddr $PHONE reject"
    $ ping -c1 $PHONE
    $ grep "$ID" /proc/self/mountinfo
    $ time erawan phone list; echo "exit=$?"
    $ time erawan phone list; echo "exit=$?"
    $ erawan phone list --json | python3 -c 'import json,sys; k=json.load(sys.stdin)["kdeconnect"]; p=k["phones"][0]; print(p["state"], p["reachable"], p["mounted"], p["mount_stalled"], p["address"], p["probe"], k["timed_out"])'
    $ grep "$ID" /proc/self/mountinfo
    $ pkexec nft delete table inet erawan_step18
    $ pkexec nft list tables | grep -c erawan_step18
    $ ping -c2 $PHONE
    $ erawan phone list; echo "exit=$?"
    ```


    Result, 2026‑12‑04 10:56 (VPN off, Pixel on `eero-th`, KDE Connect connected after the owner opened the app). The commands ran in the order above; raw output:

    ```text
    $ busctl … sftp mountAndWait          → b true
    $ erawan phone list --json | …        → reachable True 192.168.4.35
    $ grep "$ID" /proc/self/mountinfo     → 1 row: … fuse.sshfs kdeconnect@192.168.4.35:/ rw
    $ pkexec sh -c "nft add table … && nft add rule inet erawan_step18 out ip daddr 192.168.4.35 reject"   → rc=0
    $ ping -c1 192.168.4.35               → 1 packets transmitted, 0 received, +1 errors, 100% packet loss
    $ grep "$ID" /proc/self/mountinfo     → 1 row (the kernel still listed the mount)
    $ time erawan phone list
    📶 KDE Connect phones (Wi-Fi, no developer options)
      ✗ firewall     Pixel 8 Pro  3c0ced8d48eb48be817773b3034137a7
                     Blocked by this host's firewall: a probe to 192.168.4.35 port 1716
                     was rejected here (Operation not permitted).
      Fix, on this computer:
        Allow TCP and UDP 1714–1764 to and from 192.168.4.35 in its firewall.
    real    0m33.623s
    $ time erawan phone list              (the second call)
      ○ unreachable  Pixel 8 Pro …  Paired, but not reachable now.
      Fix, on the phone: Open KDE Connect, on the same Wi-Fi as this computer.
      Still unreachable? This host's firewall must let TCP and UDP 1714–1764 through, both ways.
    real    0m0.283s
    $ erawan phone list --json | …        → unreachable False False False None None False   (0.277 s)
    $ grep "$ID" /proc/self/mountinfo     → 0 rows ; the daemon's sftp object path no longer exists
    $ pkexec nft delete table inet erawan_step18 → rc=0 ; tables named erawan_step18: 0
    $ ping -c2 192.168.4.35               → 2 received, 0% packet loss
    $ erawan phone list                   → ○ unreachable (KDE Connect had not yet reconnected)
    ```

    **PARTLY PASS.** The stale mount row was kept at first, and then the first call named the firewall with the right advice, so the fix for defect 2 of the first run of step 18 works on the real phone. The second call, after the daemon had dropped the mount row, took the plain `unreachable` path the plan predicts (no address, no probe). **Not met:** the first call took **33.6 s**, not the 10 s `DOCTOR_DEADLINE`. The cause is not known. A fake blocked `stat` stays under 5.2 s (see Design notes), so something else on the real path waited, or the process was slow to exit after printing. Next: repeat with timestamps on the output and a stack dump (`PYTHONFAULTHANDLER=1`, `SIGABRT` after 15 s) to see when the output appears, when the process exits, and what is blocked.

    **Second cycle, 2026‑12‑04 11:05 to 11:07, with timestamps** (a wrapper prints each output line with its elapsed time and the exit time, with `PYTHONFAULTHANDLER=1` and a `SIGABRT` at 20 s if the process is still running). The phone was first reconnected by `busctl … daemon forceOnNetworkChange` (the daemon had listed it `unreachable` for minutes although it was on Wi‑Fi and the phone's TCP 1716 was open), then mounted, then the same reject rule was added. Raw output:

    ```text
    === run 0 (rule just added; the kernel still answered the stat from its attribute cache)
    [  0.15s] ● reachable    Pixel 8 Pro …  mounted at /run/user/1000/3c0ced8d48eb48be817773b3034137a7
    [  0.22s] exit=0
    === run 1 at 11:05:36  (mountinfo rows: 1)
    [  5.18s] 📱 Android phones on USB … 📶 KDE Connect phones …
    [  5.18s]   ✗ firewall     Pixel 8 Pro  3c0ced8d48eb48be817773b3034137a7
    [  5.18s]                  Blocked by this host's firewall: a probe to 192.168.4.35 port 1716
    [  5.18s]                  was rejected here (Operation not permitted).
    [  5.18s]   Fix, on this computer: Allow TCP and UDP 1714–1764 to and from 192.168.4.35 in its firewall.
    [ 20.00s] still running at 20 s: SIGABRT for a stack dump        (no stack dump appeared)
    [ 38.22s] exit=None                                              (killed at 35 s; the process was gone by 38 s)
    === run 2 at 11:06:20 (mountinfo rows: 0)  → [0.20s] ○ unreachable … plain advice, [0.28s] exit=0
    === run 3 at 11:06:26 (mountinfo rows: 0)  → [0.23s] ○ unreachable … plain advice, [0.27s] exit=0
    ```

    **What this shows.** The doctor itself now meets its bound: the output, with the firewall named, appears at **5.18 s** (the 5 s `STAT_TIMEOUT` plus the probe). But the process **stays alive for about 33 to 38 s**, and `SIGABRT` did not end it: `time erawan phone list` still reports 33 s. The most likely cause is the abandoned stat thread (`_is_dir_within`): a daemon thread in the kernel's wait on the dead sshfs keeps the whole process from exiting until sshfs gives up (ssh keepalives, about 30 s). A stack dump would prove it and none could be taken, because the process did not react to the signal either. The repeat runs 2 and 3 are fast because by then the kernel had dropped the mount row.

    **FAIL for the time bound as the user sees it** (the command returns only after about 35 s), **PASS for the firewall naming.** A fix that avoids a stuck thread in this process is needed: stat the mount in a separate child process that is abandoned, not waited for, so the CLI can exit at once. Logged as a TODO item.

    **Fixed in `0bb0256`:** the cause is proven with a real FUSE mount that holds requests the way the dead sshfs did (*Why the process lingered*, under Design notes). The stat now runs in a child process that is killed and abandoned on timeout; against a 30&nbsp;s stall `phone list` exited at 6.36&nbsp;s instead of 31.32&nbsp;s. The rerun on the Pixel is step 30.

**Coordinator.** ~~The hands‑off rule and `--allow-managed` stay `adb://`‑only. A phone can be both coordinator‑managed and paired with KDE Connect (the Pixel is), but KDE Connect doesn't use the adb connection the coordinator owns, and from coordinator 0.1.314 the coordinator blocks only adb's ports. KDE Connect ids and adb serials also differ, so a match would need a new mapping. No follow‑up is needed unless the coordinator's firewall widens again, in which case step 18's `firewall` state is the signal.~~ **Removed 2026‑12‑06:** there is no hands‑off rule or `--allow-managed` any more; `kdeconnect://` and `adb://` treat every phone alike.

## Verification (phase 1c: `erawan phone receive`)

Design and licence gate: [2026‑12‑04‑quickshare‑receiver.md](2026-12-04-quickshare-receiver.md). The adapter is `bin/quickshare_helper.py`, the job `bin/phone_receive.py`. Tests use `tests/fixtures/fake_quickshare.py`, which prints the helper's lines as read from quickshare-cli-py `891c73b` and writes files the way it does.

**Destination on the system disk: resolved.** The receiver plan's open point (receive needs a DEST on a mounted filesystem other than `/`, so a one‑partition laptop can't receive into the home folder; Will's call) is resolved: Will chose C on 2026‑12‑04, an explicit opt‑in flag, `--allow-root-dest`, for `backup run` and `phone receive`. See the new plan, [`--allow-root-dest`](2026-12-04-allow-root-dest.md). The steps below were written and run before it, with `/dev/shm` standing in for a mounted disk, and are kept as written.

19. The receive tests pass with the fake helper only, and the phone tests stay green.

    ```text
    $ python3 -m pytest -q tests/test_phone_receive.py tests/test_quickshare_helper.py
    ................................                                         [100%]
    32 passed in 6.71s
    $ python3 -m pytest -q tests/test_kdeconnect_endpoint.py tests/test_adb_endpoint.py
    83 passed, 72 subtests passed in 43.87s
    $ python3 -m pytest -q tests
    614 passed, 14 skipped, 205 subtests passed in 571.16s (0:09:31)
    ```

    **PASS** (2026‑12‑04). The full run started before `092fb4d` (a stray folder in the inbox is now removed rather than failing); both receive files were rerun after it, 32 passed. The receive tests cover: the parser against recorded lines; locating, an impostor and a missing helper; offers declined for paths (`../`, `/`, `..\`, `..`), text, unreadable output, both caps and the free‑space floor; the question at the terminal (yes, no, no terminal); control characters, a bidi override and a NUL truncation in names; a symlink in the inbox; collisions, an existing file never replaced, and duplicates filed once; a sender that sends more than it announced; a short file; a helper crash and a rerun; a phone drop and a file that ended early; a killed run filed by the next start, with a stray file kept; `--expect-sha256`; `--timeout`; a helper failing at start; Ctrl‑C while waiting; job binding; `backup status`; and `--help`.

20. With no helper, `erawan phone receive` prints the install hint, exits 2 and creates no job state.

    ```text
    $ command -v quickshare; echo "found=$?"
    found=1
    $ env -u ERAWAN_QUICKSHARE XDG_STATE_HOME=~/tmp/qs-state bin/erawan phone receive /dev/shm/erawan-qs/new --dest-mount /dev/shm; echo "exit=$?"
    ✗ Receiving with Quick Share needs the quickshare helper (quickshare-cli-py, MIT), which is not installed.
      Install it for your user; uv brings the Python 3.10 it needs:
        uv tool install git+https://github.com/adityatelange/quickshare-cli-py
      or with pipx:
        pipx install --python python3.10 git+https://github.com/adityatelange/quickshare-cli-py
      Then run this command again. ERAWAN_QUICKSHARE=/path/to/quickshare names the helper when it is not on PATH.
      Nothing was changed.
    exit=2
    $ ERAWAN_QUICKSHARE= XDG_STATE_HOME=~/tmp/qs-state bin/erawan phone receive /dev/shm/erawan-qs/new --dest-mount /dev/shm; echo "exit=$?"
    ✗ ERAWAN_QUICKSHARE is empty, which switches Quick Share receiving off.
      (same install lines)
      Nothing was changed.
    exit=2
    $ ls ~/tmp/qs-state /dev/shm/erawan-qs/new 2>&1
    ls: cannot access '/home/will/tmp/qs-state': No such file or directory
    ls: cannot access '/dev/shm/erawan-qs/new': No such file or directory
    ```

    **PASS** (2026‑12‑04). This machine has no mounted filesystem other than `/` (the card path in the step's draft doesn't exist), so `/dev/shm` stands in as the mounted disk the destination rule requires.

21. `--help` names the command, the helper and `ERAWAN_QUICKSHARE`.

    ```text
    $ bin/erawan --help | grep 'phone receive'
      phone receive            Receive files a phone sends with Quick Share (no app, no developer options)
    $ bin/erawan phone receive --help | grep -n 'quickshare-cli-py\|ERAWAN_QUICKSHARE\|--expect-sha256 FILE'
    4:                            [--max-bytes SIZE] [--expect-sha256 FILE]
    19:what is on the phone. --expect-sha256 FILE (sha256sum format, made some other
    23:quickshare-cli-py (MIT, https://github.com/adityatelange/quickshare-cli-py):
    24:  uv tool install git+https://github.com/adityatelange/quickshare-cli-py
    25:ERAWAN_QUICKSHARE names the helper when it is not on PATH; empty switches
    57:  --expect-sha256 FILE  sha256sum-format list made elsewhere; a listed file
    ```

    **PASS.**

22. A whole session through `bin/erawan` with the fake helper: one accepted transfer of two files, one offer declined for a path name, then `--once` ends it; `backup status` reads the job.

    ```text
    $ cat scenario.json
    {"transfers": [
      {"peer": "192.168.4.61", "pin": "0937", "files": [{"name": "../../.ssh/authorized_keys", "content": "ssh-ed25519 AAAA"}]},
      {"peer": "192.168.4.35", "pin": "4821", "files": [{"name": "IMG_20261203_181502.jpg", "size": 4123456, "type": "IMAGE"}, {"name": "notes.txt", "content": "hello phone\n"}]}
    ]}
    $ ERAWAN_QUICKSHARE=tests/fixtures/fake_quickshare.py FAKE_QUICKSHARE_SCENARIO=scenario.json bin/erawan phone receive /dev/shm/erawan-qs/phone --dest-mount /dev/shm --state-dir <scratch>/state --name 'Erawan on desktop' --yes --once; echo "exit=$?"
    📲 Receiving with Quick Share as "Erawan on desktop"
       job state · into /dev/shm/erawan-qs/phone
       helper quickshare-cli-py · listening on 192.168.4.20:41237

      On the phone: select the files, tap Share → Quick Share, and pick Erawan on desktop.
      Quick Share visibility on the phone must include this computer (Everyone for 10 minutes is the simplest).
      Waiting… Ctrl-C stops.
    📨 Offer from 192.168.4.61 · PIN 0937
         ../../.ssh/authorized_keys       16 B
       1 file · 16 B · 16.4 GB free on DEST
    ✗ Declined: "../../.ssh/authorized_keys" is a path, not a file name.
    📨 Offer from 192.168.4.35 · PIN 4821
         IMG_20261203_181502.jpg     4.1 MB
         notes.txt                     12 B
       2 files · 4.1 MB · 16.4 GB free on DEST
    ⬇ Receiving 2 files, 4.1 MB, from 192.168.4.35…
    ✓ Transfer finished: 2 files filed into /dev/shm/erawan-qs/phone
      IMG_20261203_181502.jpg     4.1 MB  SHA-256 e7af07…54d0
      notes.txt                     12 B  SHA-256 93a991…4c92
    ✓ Received 2 files (4.1 MB) in 1 transfer.
      Each SHA-256 was taken on receipt: it proves what arrived, not what is on the phone. The phone was not modified.
      Status: erawan backup status --state-dir <scratch>/state
    exit=0
    $ bin/erawan backup status --state-dir <scratch>/state
    📲 Quick Share receive job · Complete
      Into      /dev/shm/erawan-qs/phone
      Filed     2 files (3.9 MiB) · last run 2 files (3.9 MiB)
      Offers    1 declined · 0 files not filed
      Checked   SHA-256 on receipt (the phone cannot be asked for a hash)
      Helper    quickshare-cli-py
      Latest    IMG_20261203_181502.jpg, notes.txt
      Updated   2026-12-04 08:56:26 +07
    $ (cd /dev/shm/erawan-qs/phone && sha256sum *)      # equals received.json
    e7af0794a3ca63035a49fe43ac6421f90deabbdf50cd070129fc634232f254d0  IMG_20261203_181502.jpg
    93a991f07789ca544e67b1b7b4c1712afe7550bd415d2263b6c518d740004c92  notes.txt
    ```

    **PASS** (fake helper; the real one is steps 24 to 27).

23. Every phase 1c doc row is done: `grep -c 'phone receive' README.md docs/user-guide.md docs/technical-spec.md man/man1/erawan.1`, and the README, user guide and both plans render with no warnings.

    ```text
    $ grep -c 'phone receive' README.md docs/user-guide.md docs/technical-spec.md man/man1/erawan.1
    README.md:3
    docs/user-guide.md:5
    docs/technical-spec.md:1
    man/man1/erawan.1:5
    $ ~/python-tui-lib/scripts/md-to-html.sh README.md docs/user-guide.md docs/technical-spec.md
    Style: d-min
    /home/will/tmp/README.html (1404 KB)
    /home/will/tmp/user-guide.html (1255 KB)
    /home/will/tmp/technical-spec.html (286 KB)
    $ man -l man/man1/erawan.1 | grep -n 'phone receive'
    48:       erawan phone receive [DEST] [--job NAME|--state-dir  DIR]  [--dest-mount
    558:       phone receive
    1084:       erawan phone receive /run/media/user/CARD/phone-photos
    ```

    ```text
    $ ~/python-tui-lib/scripts/md-to-html.sh docs/plans/2026-12-02-android-phone-endpoints.md docs/plans/2026-12-04-quickshare-receiver.md
    Style: m-ukiyoe
    /home/will/tmp/2026-12-02-android-phone-endpoints.html (951 KB)
    /home/will/tmp/2026-12-04-quickshare-receiver.html (829 KB)
    ```

    **PASS.** No `mermaid.ink render failed` warning: the quickshare plan's flow, sequence and state diagrams all drew.

24. Install the helper at the tested commit for this user only, and check Erawan accepts it.

    ```text
    $ uv tool install git+https://github.com/adityatelange/quickshare-cli-py@891c73b88720587470cec602bfe5a9cc321ef25a
    $ quickshare receive --help | grep -c -- '--output-dir\|--yes\|--debug'
    3
    $ erawan phone receive --help >/dev/null && echo ok
    ```


    Run 2026‑12‑04 (the owner approved the install). `uv` installed 9 packages into `~/.local/share/uv/tools/quickshare-cli-py`, one executable `~/.local/bin/quickshare`.

    ```text
    $ uv tool install git+https://github.com/adityatelange/quickshare-cli-py@891c73b88720587470cec602bfe5a9cc321ef25a
     + quickshare-cli-py==0.1.0 (from git+https://github.com/adityatelange/quickshare-cli-py@891c73b88720587470cec602bfe5a9cc321ef25a)
     + cryptography==51.0.0   + protobuf==7.36.2   + zeroconf==0.152.1   (and cffi, ifaddr, pycparser, tqdm, typing-extensions)
    Installed 1 executable: quickshare
    $ quickshare receive --help | grep -n -- '--output-dir\|--yes\|--debug'
    1:usage: quickshare receive [-h] [-o OUTPUT_DIR] [-n NAME] [-i IFACE] [--yes]
    2:                          [--no-color] [--debug] [--debug-trace]
    6:  -o OUTPUT_DIR, --output-dir OUTPUT_DIR
    13:  --yes                 Auto-accept incoming transfers without prompting
    15:  --debug               Log the protocol frame sequence to stderr
    16:  --debug-trace         Even more verbose logging: per-chunk frames and key
    $ erawan phone receive --help >/dev/null && echo ok
    help ok
    ```

    **PASS.** All three flags exist and Erawan locates the helper. The command's `grep -c` prints 6, not the 3 written above, because the usage line, the descriptions and `--debug-trace` all match; the check is that each flag appears.

25. (phone on the same Wi‑Fi as this computer; Quick Share visibility "Everyone" for 10 minutes).** Receive one photo and compare the SHA‑256 taken on receipt with the phone's own, over USB when the phone has USB debugging (otherwise skip the `adb` line). If no offer reaches Erawan, check the host firewall lets inbound TCP to the port printed on the "listening on" line, and that `phone list` doesn't mark the phone as coordinator‑managed.

    ```text
    $ erawan phone receive /run/media/will/worktrees/qs-photo --once; echo "exit=$?"
      (on the phone: Photos → one photo → Share → Quick Share → "Erawan on HOST"; compare PIN; answer y)
    $ sha256sum /run/media/will/worktrees/qs-photo/*.jpg
    $ adb -d shell sha256sum /storage/emulated/0/DCIM/Camera/PXL_….jpg
    $ python3 -c 'import json,sys; print(json.load(open(sys.argv[1])))' ~/.local/state/erawan/receive-to-qs-photo-*/received.json
    ```


    Run 2026‑12‑04 09:24 to 09:31, VPN off, Pixel on `eero-th` (192.168.4.35), this computer 192.168.4.25. Deviations from the commands above: the destination was `/dev/shm/qs-photo` (nothing but `/` is mounted on this machine; the `worktrees` drive was not), and the run used `--yes --max-files 5 --max-bytes 200MiB` because the agent's shell has no terminal to answer the PIN prompt (the PIN was printed and is recorded in `received.json`). The file was a screenshot already on the phone, not a camera photo. The command's own exit status was not captured (it ran under `nohup`; the log ends with the success line below).

    ```text
    $ erawan phone receive /dev/shm/qs-photo --yes --once --timeout 600 --max-files 5 --max-bytes 200MiB --job qs-step25
    📲 Receiving with Quick Share as "Erawan on will-latitude5320"
       job qs-step25 · into /dev/shm/qs-photo
       helper quickshare-cli-py · listening on 192.168.4.25:37237
    (mDNS check from this machine: ('I1NTMjD8n14AAA._FC9F5ED42C8A._tcp.local.', ['192.168.4.25'], 37237))
    📨 Offer from 192.168.4.35 · PIN 2814
         Screenshot_20261203-201102.png   299.7 kB
       1 file · 299.7 kB · 16.7 GB free on DEST
    ⬇ Receiving 1 file, 299.7 kB, from 192.168.4.35…
    ✓ Transfer finished: 1 file filed into /dev/shm/qs-photo
      Screenshot_20261203-201102.png   299.7 kB  SHA-256 1c8f78…59bb
    ✓ Received 1 file (299.7 kB) in 1 transfer.
    $ sha256sum /dev/shm/qs-photo/Screenshot_20261203-201102.png
    1c8f78beba71f4a4fea561df13b38ccae098faa186d103b22e283ead745e59bb  /dev/shm/qs-photo/Screenshot_20261203-201102.png
    $ adb -s 3A131FDJG005WF shell "sha256sum /sdcard/Pictures/Screenshots/Screenshot_20261203-201102.png"
    1c8f78beba71f4a4fea561df13b38ccae098faa186d103b22e283ead745e59bb  /sdcard/Pictures/Screenshots/Screenshot_20261203-201102.png
    $ cat ~/.local/state/erawan/qs-step25/received.json
    {"Screenshot_20261203-201102.png": {"size": 299669, "sha256": "1c8f78be…e59bb", "received": "2026-12-04 09:31:00 +07", "offered_name": "Screenshot_20261203-201102.png", "peer": "192.168.4.35", "pin": "2814", "expected_sha256": false}}
    $ erawan backup status --job qs-step25
    📲 Quick Share receive job · Complete
      Filed     1 file (292.6 KiB) · last run 1 file (292.6 KiB)
      Offers    0 declined · 0 files not filed
    $ find /dev/shm/qs-photo/.erawan-partial -type f | wc -l       # the folder was removed on completion
    0
    ```

    **PASS.** The real Pixel's Quick Share reached Erawan; the file was filed with the announced size, and the SHA‑256 taken on receipt equals the phone's own `sha256sum` over adb. The agent's fake helper matched the real helper's output well enough for the offer and the file to be parsed. Two things this run did not show: the interactive PIN prompt (the receiver's terminal path), and the host firewall case, because the inbound port was reachable without a rule change.

26. **RUN 2026‑12‑04: PASS. The large transfer arrives whole with the patched helper, a deliberate 80 s Wi‑Fi drop ends cleanly, and the resend files the file.** A dropped transfer ends cleanly and a resend files the rest: share a video of a few hundred MB, switch Wi‑Fi off on the phone during the transfer. Expected: "The phone stopped sending", the files that did arrive filed, the rest listed as not received, exit 4, no `.part` left in `.erawan-partial`. Then run the same command and share the video again.

    ```text
    $ erawan phone receive /run/media/will/worktrees/qs-drop --once; echo "exit=$?"
    $ /usr/bin/find /run/media/will/worktrees/qs-drop/.erawan-partial -type f | wc -l
    0
    $ erawan phone receive /run/media/will/worktrees/qs-drop --once; echo "rerun-exit=$?"
    ```


    Run 2026‑12‑04 with the 815.4 MB `.mkv` that the owner shared from the phone (VPN off, phone on `eero-th` 192.168.4.35). **The transfers did not fail because of Wi‑Fi, so this step could not be run as written.**

    ```text
    $ erawan phone receive /dev/shm/qs-drop --yes --once --max-bytes 2GiB --timeout 900 --job qs-step26b     (09:35 to 09:36; the same again as qs-step26d at 10:34)
    📨 Offer from 192.168.4.35 · PIN 2123
         <video>.mkv   815.4 MB
    ⬇ Receiving 1 file, 815.4 MB, from 192.168.4.35…
    ✗ The phone stopped sending before the transfer finished.
      Not received: <video>.mkv
    ✗ Received 0 files (0 B) in 1 transfer; 1 accepted file did not arrive.
      Quick Share can't resume: run the same command again, then send the missing files from the phone:
        erawan phone receive --job qs-step26b
    $ ls -A /dev/shm/qs-drop ; find /dev/shm/qs-drop/.erawan-partial -type f | wc -l
    0
    ```

    The step 26 runs also stopped the same way when the owner had not switched Wi‑Fi off (asked at 09:36, answer "i don't know"; the second run was not asked to). To find the cause the helper was run **by itself, without Erawan** (`quickshare receive -o /dev/shm/qs-raw --yes --debug`), and the phone's own log was read over adb (`adb logcat -d`, read‑only):

    ```text
    helper (debug): [196.289s] receive offered '<video>.mkv' (815437060 bytes …) ; offer accepted
    helper (progress): 13%  98.0M/778M [00:35<04:09, 2.86MB/s]
    helper: [232.646s] server connection finished, outcome=sender_disconnected
            Sender stopped the transfer before it finished.
    phone logcat 10:39:02.514  NearbySharing [NS_PAYLOAD] Transferring(bytesSent=84934656, bytesTotal=815437060)
    phone logcat 10:39:03.335  NearbyConnections EndpointManager send a KEEP_ALIVE frame (seqNum:4) and sleep 5000 for endpoint SS20.
    phone logcat 10:39:08.354  NearbyConnections No incoming frames were processed within the KeepAlive timeout(30000 ms) for endpoint SS20.
    phone logcat 10:39:08.691  NearbyConnections java.io.EOFException … EndpointManager failed the next read/write for endpoint SS20
    $ grep -rniE 'keep_?alive' ~/.local/share/uv/tools/quickshare-cli-py/lib/python3.10/site-packages/quickshare --include=*.py | grep -v /proto/ | wc -l
    0
    ```

    **Cause (proved for the helper‑only run; the same pattern fits the two Erawan runs, which stopped after about 38 s and, for the second, after an unrecorded time):** the phone sends a KEEP_ALIVE frame every 5 s and hangs up when it has received no frame from the receiver for 30 s. `quickshare-cli-py` 0.1.0 (`891c73b`) has no keep‑alive code, so it never sends one. Any file that takes longer than about 30 s to send fails, which on this Wi‑Fi (2.86 MB/s) is about 90 to 100 MB. The 299.7 kB screenshot (step 25) and an 8.9 MB camera clip took seconds and arrived whole. This limit is in the helper, not in Erawan, and not in the phone.

    **FAIL** as specified: a video of a few hundred MB cannot be received with this helper. **PASS** for what Erawan does when a phone stops sending, observed on the real phone: the message names the file, the file is listed as not received, nothing partial is left in `.erawan-partial`, and the rerun hint is printed. Not shown: the exit status (the runs were under `nohup`), a Wi‑Fi drop caused on purpose, and the resend filling in the rest. The step needs the helper to send keep‑alives (or another helper), then a rerun.


    **Rerun through Erawan with the patched helper, 2026‑12‑04 11:56 to 12:03** (`ERAWAN_QUICKSHARE=$S/qs-patched-venv/bin/quickshare`, job `qs-step26e`, destination `/dev/shm/qs-drop`, `--yes --once --max-bytes 2GiB`, the exit status captured this time). The same 815.4 MB video, VPN off.

    ```text
    $ erawan phone receive /dev/shm/qs-drop --yes --once --max-bytes 2GiB --timeout 900 --job qs-step26e; echo "exit=$?"
    📨 Offer from 192.168.4.35 · PIN 3923
         <video>.mkv   815.4 MB
    ⬇ Receiving 1 file, 815.4 MB, from 192.168.4.35…
    (11:58:05  93 MB;  11:59:31  328 MB, the phone still answered ping in 60 ms)
    ✓ Transfer finished: 1 file filed into /dev/shm/qs-drop
      <video>.mkv   815.4 MB  SHA-256 4ee27e…f54d
    ✓ Received 1 file (815.4 MB) in 1 transfer.
    exit=0
    $ sha256sum /dev/shm/qs-drop/<video>.mkv        → 4ee27e8e27a01df271ed71a6c71a3cf943b53430085491de35b0ae32e664f54d   (815437060 bytes)
    $ erawan backup status --job qs-step26e
    📲 Quick Share receive job · Complete
      Filed     1 file (777.7 MiB) · last run 1 file (777.7 MiB)
      Offers    0 declined · 0 files not filed
    events.jsonl:  2026-12-04 12:02:44 +07 copy 815437060 confirmed ; verify 815437060 confirmed
    status.json:   phase complete, helper_exit -15 (Erawan ends the helper after --once), updated 12:03:04
    $ find /dev/shm/qs-drop -name '*.part' | wc -l  → 0
    ```

    **PASS** for what this step exists to protect: a video of a few hundred MB now arrives through `erawan phone receive` whole, in 5 min 9 s (about 2.6 MB/s), exit 0, with a SHA‑256 equal to the phone's own from step 29. **Still not shown:** the deliberate Wi‑Fi drop. "NOW" was sent at about 11:58; at 11:59:31 the phone still answered ping, the transfer then ran to its end at an unbroken pace (328 MB at 11:59:31, finished 12:02:44), and the owner's "back" reply arrived at 12:06, after it had finished. So no stall is visible: the drop either did not happen during the transfer or was too short to matter. The clean‑stop path (message, file listed as not received, nothing left in `.erawan-partial`) was observed on the real phone above, but caused by the keep‑alive timeout and not by a Wi‑Fi cut. A run that does cut the connection is still open.

    **Deliberate Wi‑Fi drop, 2026‑12‑04 12:10 to 12:14** (job `qs-step26f`, patched helper, the Pixel on USB so adb switched Wi‑Fi off and on at known times, a timestamped `ping` log beside it). The transfer was cut at about 129 MB; the phone stayed off the network for 80 s (ping: `no answer yet` from 12:11:31, answered again at 12:12:51). About a minute after it came back, at 12:13:53, the helper gave up.

    ```text
    $ erawan phone receive /dev/shm/qs-drop --yes --once --max-bytes 2GiB --timeout 900 --job qs-step26f; echo "exit=$?"
    📨 Offer from 192.168.4.35 · PIN 0170
         <video>.mkv   815.4 MB
    ⬇ Receiving 1 file, 815.4 MB, from 192.168.4.35…
    ✗ The transfer failed: [Errno 104] Connection reset by peer
      Not received: <video>.mkv
    ✗ Received 0 files (0 B) in 1 transfer; 1 accepted file did not arrive.
      Quick Share can't resume: run the same command again, then send the missing files from the phone:
        erawan phone receive --job qs-step26f
    exit=4
    $ ls -A /dev/shm/qs-drop ; find /dev/shm/qs-drop/.erawan-partial -type f | wc -l   (before the resend)
    0
    ```

    **PASS** for the drop: the receiver ended with exit 4, the message names the file and says Quick Share cannot resume, the rerun hint is printed, and nothing partial is left in staging. The wording is the socket's ("Connection reset by peer"), not "The phone stopped sending"; the step's expected text named the other case, where the phone hangs up first.

    **Resend of the same job, 2026‑12‑04 14:53 to 14:59** (job `qs-step26f` again; a first receiver had waited 900 s with no offer and timed out, so a second was started with `--timeout 3000`). No Wi‑Fi cut.

    ```text
    $ erawan phone receive /dev/shm/qs-drop --yes --once --max-bytes 2GiB --timeout 3000 --job qs-step26f; echo "exit=$?"
    📨 Offer from 192.168.4.35 · PIN 8449
         <video>.mkv   815.4 MB
    ⬇ Receiving 1 file, 815.4 MB, from 192.168.4.35…
    (14:55:31  153 MB; 14:55:48  197 MB)
    ✓ Transfer finished: 1 file filed into /dev/shm/qs-drop
      <video>.mkv   815.4 MB  SHA-256 4ee27e…f54d
    ✓ Received 1 file (815.4 MB) in 1 transfer.
    exit=0
    $ sha256sum /dev/shm/qs-drop/<video>.mkv   → 4ee27e8e27a01df271ed71a6c71a3cf943b53430085491de35b0ae32e664f54d   (815437060 bytes)
    $ erawan backup status --job qs-step26f
    📲 Quick Share receive job · Complete
      Filed     1 file (777.7 MiB) · last run 1 file (777.7 MiB)
    $ find /dev/shm/qs-drop -name '*.part' | wc -l  → 0
    ```

    **PASS** for the resend: the same job filed the whole file, exit 0, and the SHA‑256 equals the phone's own from step 29 and the earlier run. **Step 26 as a whole: PASS** (with the patched helper; with the installed helper the transfer fails after about 30 s, see the FAIL above).

27. Offers outside the policy are declined before any byte arrives: share a link from Chrome (declined: not a file), then a video with a 1&nbsp;MiB byte cap (declined: over `--max-bytes`). The phone shows the transfer as declined, and DEST stays empty.

    ```text
    $ erawan phone receive /run/media/will/worktrees/qs-declined --max-bytes 1MiB; echo "exit=$?"
    $ ls -A /run/media/will/worktrees/qs-declined
    ```


    Run 2026‑12‑04 09:32 to 09:33, VPN off, Pixel on the same Wi‑Fi. Deviations from the commands above: the destination was `/dev/shm/qs-declined` (nothing but `/` is mounted here), `--yes` was added so that the caps, not the missing terminal, make the decision, and the run was ended with Ctrl‑C after the second offer, so its exit status was not recorded. The video's file name is left out of this record.

    ```text
    $ erawan phone receive /dev/shm/qs-declined --yes --max-bytes 1MiB --timeout 900 --job qs-step27
    📨 Offer from 192.168.4.35 · PIN 1291
         (1 text or link item)
    ✗ Declined: text and links are not files; Erawan receives files.
    📨 Offer from 192.168.4.35 · PIN 3990
         <video>.mkv   815.4 MB
       1 file · 815.4 MB · 16.7 GB free on DEST
    ✗ Declined: 815.4 MB is over --max-bytes 1MiB for this run (0 B accepted so far). Send fewer files at a time, or raise --max-bytes.
    Stopping…
    ✓ Received 0 files (0 B) in 0 transfers.
    $ ls -A /dev/shm/qs-declined ; find /dev/shm/qs-declined -type f | wc -l
    0
    $ erawan backup status --job qs-step27
    📲 Quick Share receive job · Complete
      Filed     0 files (0 B) · last run 0 files (0 B)
      Offers    2 declined · 0 files not filed
    ```

    **PASS.** A link from Chrome was declined as not a file, and an 815.4 MB video was declined against the 1 MiB cap before any byte arrived. The destination stayed empty (the staging folder was removed on stop). Not shown: the phone's own display of the declined transfers, which the person at the phone did not report.

29. **RUN 2026‑12‑04: PASS.** The helper patched to send keep‑alives receives the 815.4&nbsp;MB video from step 26 whole. The patch is two commits on a local branch `keepalive` in a scratch clone of [quickshare-cli-py](https://github.com/adityatelange/quickshare-cli-py) at `891c73b`: `3dc5763` (*receive: send every encrypted frame through one locked method*) and `67224f9` (*receive: send KEEP_ALIVE frames while a connection is open*). It was not posted upstream; the draft description is `qs-upstream/PR.md` in the same scratch folder. The patched helper runs from its own virtualenv in that folder. The installed helper in `~/.local/share/uv/tools/quickshare-cli-py`, which Erawan uses, is not touched. Stop any running `erawan phone receive` first, because both advertise the same device. The scratch folder is cleared by a reboot: if it is gone, clone again, check out `891c73b` and ask for the two commits again.

    ```text
    $ S=/tmp/claude-1000/-home-will-erawan/4ff16dc9-05a5-4c57-9cca-4baccd4d5f55/scratchpad
    $ git -C $S/qs-upstream log --oneline -3
    $ cd $S && uv venv -p 3.10 qs-patched-venv && VIRTUAL_ENV=$S/qs-patched-venv uv pip install -e ./qs-upstream
    $ $S/qs-patched-venv/bin/quickshare receive -o /dev/shm/qs-patched --yes --debug --no-color -n "Erawan on will-latitude5320" 2>&1 | tee $S/qs-patched.log
      (on the phone: the 815.4 MB .mkv → Share → Quick Share → "Erawan on will-latitude5320"; when "Transfer finished. Saved:" appears, Ctrl+C)
    $ grep -E 'ConnectionRequest|KEEP_ALIVE|keep-alive|outcome=' $S/qs-patched.log
    $ F=$(ls /dev/shm/qs-patched); sha256sum "/dev/shm/qs-patched/$F"
    $ ADB=/home/will/android-sdk-local/platform-tools/adb
    $ P=$($ADB -s 3A131FDJG005WF shell "find /sdcard -name '$F' -type f" | head -1); echo "$P"
    $ $ADB -s 3A131FDJG005WF shell "sha256sum '$P'"
    $ ls -A /dev/shm/qs-patched; rm -rf /dev/shm/qs-patched
    ```

    Expected: the `ConnectionRequest` line records the keep‑alive interval and timeout the phone announces (`0` means none, and then the patch uses 5&nbsp;s). A `-> KEEP_ALIVE seq_num=N` line appears about every 5&nbsp;s from the offer to the end, which is about 55 lines for 815.4&nbsp;MB at 2.9&nbsp;MB/s. The log ends with `outcome=completed`, not `outcome=sender_disconnected`. The two SHA‑256 values are equal, and the folder holds only the video, with no `.part` file. `uv pip install -e` fetches `editables` from PyPI. Where PyPI can't be reached, `uv pip install ./qs-upstream` installs from the local cache (that worked on 2026‑12‑04).

    Run 2026‑12‑04 11:20 to 11:30 (VPN off, Pixel on `eero-th` with the cable in, Quick Share set to Everyone, phone unlocked), the **patched** helper from the scratch clone (`keepalive` at `67224f9`), run directly with `--debug` and no Erawan, in a separate virtualenv (`uv venv -p 3.10`, then `uv pip install ./qs-upstream`; the editable install in the commands above needs PyPI for `editables`). The installed helper at `891c73b` has no keep‑alive code (0 matches); the venv copy has 10.

    ```text
    $ $S/qs-patched-venv/bin/quickshare receive -o /dev/shm/qs-patched --yes --debug --no-color -n "Erawan on will-latitude5320"
    [186.882s] server    <- ConnectionRequest (keep-alive interval 0 ms, timeout 0 ms; 0 = not announced)
    [187.268s] receive   offered '<video>.mkv' (815437060 bytes, payload_id=-8154852773733986851, type=VIDEO)
    [191.980s] receive   -> KEEP_ALIVE seq_num=1
    [196.981s] receive   -> KEEP_ALIVE seq_num=2        (and so on every 5 s; the old helper was cut off at about 35 s, which is seq_num=7)
    [232.002s] receive   -> KEEP_ALIVE seq_num=9        (45 s into the transfer: the point where every earlier run died)
    [572.237s] receive   -> KEEP_ALIVE seq_num=77
    [572.381s] server    connection finished, outcome=completed
    <video>.mkv: 100%|██████████| 778M/778M [06:24<00:00, 2.12MB/s]
    Transfer finished. Saved: /dev/shm/qs-patched/<video>.mkv
    $ grep -c -- '-> KEEP_ALIVE' qs-patched.log
    77
    $ stat -c '%s bytes' /dev/shm/qs-patched/<video>.mkv        → 815437060 bytes   (the announced size)
    $ sha256sum /dev/shm/qs-patched/<video>.mkv                  → 4ee27e8e27a01df271ed71a6c71a3cf943b53430085491de35b0ae32e664f54d
    $ adb -s 3A131FDJG005WF shell "sha256sum '/storage/emulated/0/Download/torrents/<video>.mkv'"
    4ee27e8e27a01df271ed71a6c71a3cf943b53430085491de35b0ae32e664f54d       (815437060 bytes)
    ```

    Two notes. The phone announced **no** keep‑alive interval or timeout (`0 ms`, `0 = not announced`), so the patch used its 5 s default; it did not need the announced value. And `find /sdcard` finds nothing because `/sdcard` is a symlink that `find` does not follow: the file was found with `find /storage/emulated/0 -iname '*survivor*'`, so the `find /sdcard …` line in the commands above must use `/storage/emulated/0`.

    **PASS.** With keep‑alive frames the 815.4 MB video arrived whole in 6 min 24 s, more than ten times the 30 s that killed it before, and its SHA‑256 equals the phone's own over adb. This proves the cause given in step 26 and the patch. Not yet done: the optional run through Erawan with `ERAWAN_QUICKSHARE=…/qs-patched-venv/bin/quickshare` (step 26 itself, with a Wi‑Fi drop caused on purpose), and filing the patch upstream (the owner's call).

    Optional: step 26 itself through Erawan with the patched helper. This needs a mounted destination, or `/dev/shm` as in step 26.

    ```text
    $ ERAWAN_QUICKSHARE=$S/qs-patched-venv/bin/quickshare erawan phone receive /dev/shm/qs-drop --yes --once --max-bytes 2GiB --timeout 900 --job qs-step29; echo "exit=$?"
    ```

30. **RUN 2026‑12‑04: PASS (Pixel on the same Wi‑Fi, KDE Connect paired, VPN off; root through `pkexec`).** Step 28 again, with the stat moved into an abandoned child process (*Bounded stat* and *Why the process lingered*, under Design notes). Numbered after step 29 so every number stays. The wrapper is [`timed_list.py`](2026-12-02-android-phone-endpoints/timed_list.py), kept beside this plan (the copy used in step 28 lived in a scratch folder). It prints each line of `erawan phone list` with its elapsed time, then the exit time. Expected, on every run while the kernel still lists the phone's mount row: the firewall is named (`✗ firewall … Allow TCP and UDP 1714–1764 to and from 192.168.4.35`) at about 5&nbsp;s, and the `exit=0` line follows within a second or two. There is no "still running at 20 s" line. Once the row has gone, the plain `unreachable` advice is expected, as in step 28's runs 2 and 3: record which runs still had the row.

    ```text
    $ ID=3c0ced8d48eb48be817773b3034137a7; PHONE=192.168.4.35
    # only if the daemon lists the phone unreachable although it is on the Wi-Fi (as in step 28):
    $ busctl --user --auto-start=no call org.kde.kdeconnect /modules/kdeconnect org.kde.kdeconnect.daemon forceOnNetworkChange
    $ busctl --user call org.kde.kdeconnect /modules/kdeconnect/devices/$ID/sftp org.kde.kdeconnect.device.sftp mountAndWait
    $ pkexec sh -c "nft add table inet erawan_step18 && nft add chain inet erawan_step18 out '{ type filter hook output priority 0; policy accept; }' && nft add rule inet erawan_step18 out ip daddr $PHONE reject"
    $ cd ~/erawan; ulimit -c 0
    $ grep -c "$ID" /proc/self/mountinfo; python3 docs/plans/2026-12-02-android-phone-endpoints/timed_list.py
    $ grep -c "$ID" /proc/self/mountinfo; python3 docs/plans/2026-12-02-android-phone-endpoints/timed_list.py
    $ grep -c "$ID" /proc/self/mountinfo; python3 docs/plans/2026-12-02-android-phone-endpoints/timed_list.py
    $ pkexec nft delete table inet erawan_step18
    $ pkexec nft list tables | grep -c erawan_step18
    ```

    Leave a few seconds between the three runs. `grep -c` prints the number of mount rows for the phone before each run, so each result can be read against it.

    **Run 2026‑12‑04 16:59** (the phone mounted with `mountAndWait`, KDE Connect connected, the reject rule added with `pkexec`, three runs about 10 s apart; `ulimit -c 0`). The mount row was still listed on all three runs.

    ```text
    === run 1  rows=1  16:59:31
    [  5.16s] 📶 KDE Connect phones (Wi-Fi, no developer options)
    [  5.16s]   ✗ firewall     Pixel 8 Pro  3c0ced8d48eb48be817773b3034137a7
    [  5.16s]                  Blocked by this host's firewall: a probe to 192.168.4.35 port 1716
    [  5.16s]                  was rejected here (Operation not permitted).
    [  5.16s]   Fix, on this computer:
    [  5.16s]     Allow TCP and UDP 1714–1764 to and from 192.168.4.35 in its firewall.
    [  5.18s] exit=0
    === run 2  rows=1  16:59:41      …firewall named at 5.13 s, exit=0 at 5.19 s
    === run 3  rows=1  16:59:50      …firewall named at 5.13 s, exit=0 at 5.18 s
    $ pkexec nft delete table inet erawan_step18   → no output
    $ ping -c2 192.168.4.35 → 2 received ; bash -c 'echo > /dev/tcp/192.168.4.35/1716' → open
    ```

    **PASS:** on every run the firewall is named at about 5.1 s and the process exits within 0.07 s after, with no "still running at 20 s" line. Step 28's lingering of about 35 s is gone. Afterwards the daemon listed the phone as `unreachable` although ping and TCP 1716 worked; `kdeconnect-cli --refresh` made it `reachable` again within three polls of `erawan phone list --json` (about 30 s), which also confirms `--refresh` is the user‑facing form of the nudge. (A second `pkexec nft list tables` waited on a second password prompt and was skipped: the rule's removal was shown by the ping and the TCP check instead.)
