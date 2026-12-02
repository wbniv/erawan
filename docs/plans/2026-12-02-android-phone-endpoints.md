# Plan: Android phones as Erawan endpoints

**Status:** proposal, for review. Nothing built.
**Prompted by:** on 2026‑12‑02, getting finished torrent downloads off a Pixel 8 Pro took an hour of trial and error. Erawan already does the hard part of that job: catalog, copy in batches, verify both ends and report progress. It just can't reach a phone. The full story of that session is in [torrent-tv's Flud HOWTO](https://github.com/wbniv/torrent-tv/blob/main/HOWTO-flud.md).

## What went wrong on 2026‑12‑02, and what Erawan would have done

| Today, by hand | Why it hurt | With a phone endpoint |
|---|---|---|
| Drag and drop in Dolphin over MTP | A second MTP client (`go-mtpfs`) reset the session and the copy failed. MTP also drops timestamps. | One transport, chosen and owned by the job |
| "Is USB debugging on?" took four round trips | The phone exposed only an MTP interface (USB `18d1:4ee1`), because Wireless debugging had been mistaken for USB debugging | `erawan phone list` says *"USB debugging is off: only file transfer offered"* |
| All 30 episode files were full size; 16 were complete | Flud reserves files at full size, so size and mtime lie | An app‑aware selector: `--select flud:complete` |
| Hand‑rolled `md5sum` on both ends | Easy to skip, easy to get wrong | Erawan's normal full SHA‑256 verification, hashed on the phone |
| `find /sdcard` found nothing | `/sdcard` is a symlink and toybox `find` doesn't follow it | The endpoint normalises to `/storage/emulated/0` |

## Goal

Make an Android phone a first‑class Erawan **source**, and later a **destination**, as one more URL scheme next to `docker://` and `ssh://`:

```text
adb://3A131FDJG005WF/storage/emulated/0/Download/torrents
adb://usb/storage/emulated/0/DCIM          # the only USB phone attached
```

The aim isn't one phone. It's the phones like it: Will's Pixel, family phones without developer mode, the coordinator's test phones. Those differ in how they can be reached, which is why the option space is large.

## The option space

There are three independent choices: **how** to reach the phone (transport), **what** to take (selection), and **when** to run (trigger).

```mermaid
flowchart TB
    job[Erawan job<br/>adb://… source] --> t{Transport}
    t --> adbusb[adb over USB<br/>fast · needs USB debugging]
    t --> adbwifi[adb over Wi‑Fi<br/>no cable · pairing · slower]
    t --> broker[Through the device coordinator<br/>its phones · its leases]
    t --> mtp[MTP<br/>no developer mode · fragile]
    t --> sshp[SSH on the phone<br/>Termux sshd · works today via ssh://]
    job --> s{Selection}
    s --> paths[Paths + exclusion file<br/>as today]
    s --> app[App‑aware selectors<br/>flud:complete · camera · downloads]
    s --> partial[Partial‑file guards<br/>.crdownload · .pending‑ · .part]
    job --> w{Trigger}
    w --> manual[Manual run]
    w --> plug[On plug‑in<br/>udev USB event]
    w --> sched[Schedule<br/>while reachable]
    w --> coord[Coordinator event<br/>device came online]
```

### Transports

| Transport | Needs on the phone | Speed seen or expected | Hash on the phone | Timestamps | Notes |
|---|---|---|---|---|---|
| **adb over USB** | USB debugging + one‑time Allow | **37 MB/s** measured (Pixel 8 Pro, `adb pull`) | yes: toybox `sha256sum` | yes (`pull -a`) | Recommended first. `adb -d` / `-s SERIAL`. |
| **adb over Wi‑Fi** | Wireless debugging, paired | Wi‑Fi bound, 10–40 MB/s expected, not measured | yes | yes | Port changes on every toggle. Pairing flow needed. |
| **Coordinator broker** | nothing new for phones it manages | as Wi‑Fi | yes | yes | Its adb server is private (`/var/lib/wf-device-coordinator/adb.sock`, 0700). It would need a file pull/push job type with leases. Cross‑project. |
| **MTP** (libmtp, `go-mtpfs`, kio‑mtp) | "File transfer" mode only | not measured | **no**: must hash after copy | no | The only route to phones without developer mode. **In scope for phase 5** (Will, 2026‑12‑02). One client at a time. |
| **SSH on the phone** (Termux `sshd` + `rsync`) | Termux, keys | Wi‑Fi bound | yes (rsync) | yes | **Works today** through Erawan's existing `ssh://` rsync transport. Documentation only, no code. |
| **sshfs or KDE Connect mount** | KDE Connect app | Wi‑Fi bound | no | partial | Works today as a "mounted local filesystem" source. Fragile on long jobs. |

### Selection: knowing what is safe to take

Phones are full of files that look finished and aren't. Selectors produce an **include list** that the job intersects with its exclusion file:

| Selector | Source of truth | Example |
|---|---|---|
| `flud:complete` | Flud's libtorrent `.fastresume` + `.torrent` in `Android/data/com.delphicoder.flud.paid/files/`. A torrent is complete when every piece is present in the packed bitfield. | 16 of 30 Big Brother AU episodes on 2026‑12‑02 |
| `partial-guard` (default on) | Suffixes `.crdownload`, `.part`, `.tmp`, and the `.pending-*` / `.trashed-*` prefixes used by MediaStore | Chrome downloads in progress, photos being written |
| `camera` | `DCIM/Camera` with the `.pending-*` guard | phone photo backup |
| `quiet:MINUTES` | file mtime older than N minutes (weak, a fallback only) | apps nobody has written a selector for |

The Flud parser already exists as [`torrent-tv/tools/flud_status.py`](https://github.com/wbniv/torrent-tv/blob/main/tools/flud_status.py). Where it should live (Erawan as the owner with torrent‑tv importing it, or the other way round) is an open question below.

### Triggers

- **Manual** (`erawan backup run …`): phase 1.
- **On plug‑in:** a udev rule for the phone's USB serial starts a "drain" job. The serial is visible even in MTP‑only mode (`iSerial 3A131FDJG005WF`).
- **Scheduled while reachable**, for phones on Wi‑Fi.
- **Coordinator event:** the coordinator already knows when its phones come online.

## Recommendation

Build **adb over USB as a read‑only source first**, with the phone doctor and the Flud selector. Document the **SSH‑on‑phone** route straight away, since it costs nothing. Leave MTP, the coordinator broker, the destination direction and triggers for later phases. Each one is independent once the endpoint exists.

```mermaid
flowchart LR
    p0[Phase 0<br/>docs: ssh:// via Termux] --> p1[Phase 1<br/>adb:// source over USB<br/>phone doctor]
    p1 --> p2[Phase 2<br/>app selectors<br/>flud:complete · partial‑guard]
    p2 --> p3[Phase 3<br/>delete after verify<br/>free phone space]
    p1 --> p4[Phase 4<br/>adb:// destination]
    p1 --> p5[Phase 5<br/>Wi‑Fi · MTP · coordinator]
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
| 2 | `--select flud:complete`, `--select camera`, `--no-partial-guard` | an include list from app state |
| 3 | `--delete-source-after-verify` for `adb://` | delete each verified file on the phone. For Flud, print the torrents to remove in the app. |
| 4 | `adb://` as `--dest` | push media to a phone, verified on the phone |
| 5 | `mtp://SERIAL/…` (family phones, no developer mode), `adb://wifi:SERIAL/…`, `coordinator://DEVICE/…` | other transports behind the same endpoint. MTP copies are hashed after the copy, because the phone can't hash over MTP. The job holds the MTP session for its whole run, and `phone list` names any other program holding it. |
| 6 | `erawan phone drain --install-udev` | run a saved job when that phone is plugged in |

## Design notes

- **Module.** A new `bin/adb_endpoint.py` mirrors `docker_endpoint.py`: `is_adb`, `split`, `normalize`, `join`, `parent`, the same refusal of `..`, empty or control‑character components, and a `PhoneEndpointChanged` error when the serial behind `adb://usb` changes mid‑job.
- **Which adb server.** Erawan uses the **user's own** adb server and always addresses one serial (`-s`). It never runs `adb connect` against phones the device coordinator manages over Wi‑Fi, because two servers fighting over one wireless connection drops both. The coordinator route (phase 5) goes through the coordinator, never around it.
- **Catalog on the phone.** One `find … -printf` pass and batched `sha256sum`, so nothing is pulled twice. toybox on Android 17 has both. Older or OEM builds may lack `-printf`; fall back to `stat -c`.
- **Paths.** Normalise `/sdcard` and `/storage/self/primary` to `/storage/emulated/0`, and quote names safely (episode names carry spaces and brackets).
- **Copy.** Prefer `adb exec-out tar -c` per batch, streaming many small files at once; use `pull -a` for large files. Measure both in phase 1, since the 37 MB/s figure is for `pull -a` only.
- **Source safety.** Same rule as remote and Docker sources: **never delete from the phone** until phase 3, and even then only as an explicit flag after full verification.
- **Phone asleep.** adb keeps working with the screen off while USB is connected. Over Wi‑Fi, Android may drop Wireless debugging on sleep. That's a phase 5 problem.

## Open questions for Will

1. **Where does the Flud parser live:** in Erawan (selectors are Erawan's concern, and torrent‑tv imports it) or in torrent‑tv (Erawan vendors a copy)? Recommendation: Erawan owns it, with torrent‑tv depending on Erawan.
2. ~~**Family phones without developer mode.** Is MTP worth phase 5, or is the answer "install Termux"?~~ **Answered (Will, 2026‑12‑02): yes, MTP is in phase 5.** Family phones get `mtp://SERIAL/…` with no developer mode and no Termux.
3. **Coordinator phones.** Should Erawan ever reach the coordinator's phones, or keep the two tools separate?
4. **Destination direction.** Is pushing media to a phone a real need, or just symmetry?

## Mockups

Terminal output for the phone doctor and a phone backup plan. Each page shows the real states, not only the happy path.

[![erawan phone list: ready, MTP‑only, unauthorized, none attached](2026-12-02-android-phone-endpoints/phone-list.png)](2026-12-02-android-phone-endpoints/phone-list.html)

[![erawan backup plan with --select flud:complete, plus a refused job](2026-12-02-android-phone-endpoints/phone-backup-plan.png)](2026-12-02-android-phone-endpoints/phone-backup-plan.html)

## Out of scope

- **iPhone.** libimobiledevice reaches DCIM only. That's a different project.
- **Root.** Nothing in this plan needs root or reads `/data/data`.
- **Driving apps' own lists**, such as removing finished torrents from Flud. Erawan prints what to remove; the person does it in the app.
- **Syncthing‑style continuous sync.** Erawan runs reviewed, verified jobs, not a live mirror.

## Cost

None. No cloud resources. Everything runs on the local machine and the phone.

## Verification (phase 1)

1. `erawan phone list` with the Pixel unplugged prints the "none attached" state and exits 0.
2. With the Pixel plugged in and USB debugging **off**, `erawan phone list` reports `mtp-only` and names the USB debugging switch.
3. With USB debugging on and not yet allowed, it reports `unauthorized`. After Allow it reports `ready`.
4. `erawan backup plan adb://usb/storage/emulated/0/Download/torrents ~/tmp/phone-test` lists the same files as `adb -d shell ls /storage/emulated/0/Download/torrents`.
5. `erawan backup run` of a 3‑file fixture folder on the phone copies all three, and the SHA‑256 on the phone equals the SHA‑256 of each copy.
6. `adb://sdcard/../etc` and other unsafe paths are refused with the same messages as `docker://`.
7. The phone's file count and bytes are unchanged after the job (no source deletion in phase 1).
8. Unit tests for `adb_endpoint.split/normalize/join/parent` pass in the existing test suite.
