# Plan: `erawan phone receive`, a Quick Share receiver (phase 1c)

**Status:** designed and built 2026‑12‑04: design `d97ad95`, adapter and fake helper `67bb54a`, command `1624961`, then the docs. Verification is in the parent plan, [Android phones as Erawan endpoints](2026-12-02-android-phone-endpoints.md#verification-phase-1c-erawan-phone-receive), steps 19 to 27. Steps 24 to 27 passed on a real Pixel on 2026‑12‑04; files that take over about 30 s need a helper that sends keep‑alives (parent plan, steps 26 and 29).
**TODO item:** "No app, no developer mode, no cable: `erawan phone receive` as a Quick Share receiver (phase 1c)" (T4).
**Prompted by:** Will, 2026‑12‑03: *"can we support the phone directly without cable (and without developer support enabled)?"* Stock Android's only built‑in wireless route is Quick Share, and the phone starts every transfer. So Erawan receives into a job, stages the files, checks them and files them.

## 1. Licence and provenance gate

Erawan is MIT. A GPL or AGPL implementation could only be used as a **separately installed** program that Erawan runs as a subprocess, never vendored or linked. Every row below was read from the project's own repository on 2026‑12‑04: its licence file or manifest, its commit history, its README and, for the chosen helper, its source.

| Candidate | Licence | Maintained | How it runs | Headless receiver? | Needs from the host | Security posture | Verdict |
|---|---|---|---|---|---|---|---|
| [quickshare-cli-py](https://github.com/adityatelange/quickshare-cli-py) (Aditya Telange) | **MIT** (`LICENSE`, `pyproject.toml`); its `proto/` files are Apache‑2.0, copied from google/nearby | v0.1.0. Last commit `891c73b`, 2026‑08‑30; repository pushed 2026‑10‑31; one maintainer; one open issue | Python CLI: `quickshare receive -o DIR -n NAME [--yes] [--debug]`. Python 3.10 only (`requires-python >=3.10,<3.11`), so it's installed with `uv tool install` or `pipx` | **Yes.** No GUI, one transfer at a time. The accept question is read from stdin, so a parent program can answer it. | Same LAN with mDNS (UDP 5353 multicast). Inbound TCP on a **random** port, with no option to fix it. No Bluetooth, no root | Offered names cut to their last component (google/nearby's `SanitizeFileName`, plus leading dots stripped). No overwrite (`name (1).ext`). Writes to `NAME.part` and renames when complete. Peer strings are stripped of control characters before printing. A file that ends early keeps its `.part`. No independent review | **Chosen.** Run as a separately installed subprocess. MIT would allow importing it, but Erawan doesn't (see 2.1) |
| [qs](https://github.com/sorenmat/qs) (also [martinalderson/qs](https://github.com/martinalderson/qs)) | GPL‑3.0‑or‑later ("matching rquickshare") | Last push 2026‑08‑27 and 2026‑07‑23; one star and none | Rust CLI: `qs receive --yes --out DIR --once`. Prompts never block without a TTY, and it has exit codes | Yes | BlueZ and a Bluetooth adapter; LAN | Built on an rquickshare fork; no review | Not now. Allowed only as a separate subprocess helper. A second adapter could target it |
| [quickshare-daemon](https://github.com/LXK-98/quickshare-daemon) | GPL‑3.0‑or‑later (adapts Packet and `rqs_lib`) | Created 2026‑11‑08; v0.1.0 "personal project"; no stars | Rust systemd user daemon; D‑Bus `org.quickshare.Daemon1` | Headless, but only desktop notifications accept a transfer, or `auto_accept_from`, which matches a sender name nobody verifies. One global `download_dir`. D‑Bus has no accept method | `protobuf` and `libdbus` to build; LAN; random port unless `port =` | Explicit about what it can't verify | Not chosen: not job‑scoped, and nothing can accept a transfer programmatically |
| [rquickshare](https://github.com/Martichou/rquickshare) | GPL‑3.0 | Release v0.11.5, 2025‑02‑23; last push 2026‑05‑01 | Tauri desktop app plus the `rqs_lib` Rust library. `core_lib/src/bin.rs` is a demo runner with no receive options | No (GUI). The library is reachable only by Rust linking, which GPL rules out here | BlueZ, mDNS, random port by default | Marked WIP upstream | Not chosen |
| [Packet](https://github.com/nozwock/packet) | GPL‑3.0 | Last push 2026‑10‑02 | GTK4 app; its D‑Bus API covers visibility | No | Bluetooth on, Wi‑Fi with mDNS; static‑port preference | n/a | Not chosen: GUI |
| [NearShare](https://github.com/Dhiva-Labs/NearShare) (Dhiva Labs) | MIT | Last push 2026‑11‑13 | GTK4 app, a background service and a control CLI (`on`, `off`, `status`, `peers`, `send`): no foreground `receive` | Receives through its service, with desktop prompts | mDNS; optional BLE through BlueZ | Hardened receive: basename, `O_EXCL\|O_NOFOLLOW`, free‑space check, caps, security tests. No review | Not now. A good second adapter if it gains a receive command |
| [NearDrop](https://github.com/grishka/NearDrop) | Unlicense | Last push 2026‑09‑19 | macOS app | No (macOS only) | n/a | n/a | Not applicable |
| [google/nearby](https://github.com/google/nearby) | Apache‑2.0 | Active | C++ libraries (Nearby Connections, Presence). No Quick Share receiver program for Linux | No | n/a | Google's own code | Not chosen: a program would have to be built from it, which is a project in itself |
| [rustdrop](https://github.com/bagel897/rustdrop) | **No licence file**, so all rights reserved | Last push 2024‑05‑06 | Rust | n/a | n/a | n/a | Not usable |
| [CrossDrop](https://github.com/Medformatik/CrossDrop) | MIT | Last push 2026‑06‑23 | Flutter GUI | No | n/a | n/a | Not chosen: GUI |

**Decision.** Use **quickshare-cli-py** as the helper:
- **Fit:** it is the only candidate that is permissively licensed, runs headless as a receiver, lets a parent process decide each offer, and needs no Bluetooth.
- **Not vendored, not imported:** the user installs it with `uv tool install` from its [repository](https://github.com/adityatelange/quickshare-cli-py) (the exact command is in the user guide), and Erawan finds `quickshare` on `PATH` or through `ERAWAN_QUICKSHARE`.
- **Its weak spots, and how Erawan handles them:**
  - It is young, has one maintainer and pins Python 3.10. `uv` brings its own Python, so the pin only affects how it's installed.
  - Its output is meant for people, with no machine‑readable mode. Erawan's adapter is pinned to the tested commit `891c73b` and fails safe: an offer it can't read is declined, and a file it can't match is never filed.
  - It listens on a random TCP port. On a host whose firewall blocks unsolicited inbound connections, a transfer will fail until the firewall allows it (step 25).

**Rejected alternative:** reimplementing the protocol in Erawan (UKEY2, SecureMessage, the Nearby frames). That is about 1,500 lines of security‑critical, reverse‑engineered crypto and framing that would need tracking against Google's changes. A helper behind a narrow adapter keeps that work upstream and keeps it swappable.

## 2. Design

### 2.1 Pieces

```mermaid
flowchart LR
    U[Person at the computer] -->|erawan phone receive DEST| R[phone_receive.py<br/>receive job]
    R -->|adapter interface| A[quickshare_helper.py<br/>QuickshareCli adapter]
    A -->|subprocess: stdin answers,<br/>merged stdout+stderr lines| H[quickshare receive<br/>separately installed helper]
    H -->|mDNS advert + TCP| P[Phone<br/>Share → Quick Share]
    H -->|writes NAME.part, renames| I["DEST/.erawan-partial/JOB/inbox"]
    R -->|lstat, name and size checks,<br/>SHA‑256, no‑clobber link| D[DEST]
    R --> S["state: job.json, status.json,<br/>events.jsonl, offers.json, received.json"]
```

- **`bin/quickshare_helper.py`**, the adapter. It turns a helper's output into events: `Ready`, `Connected`, `Offer` (PIN, files with exact sizes, number of text items), `Finalized` (payload id → path), `EndedEarly`, `Outcome` (finished, declined, canceled, dropped, sender‑canceled, failed), `Activity` and `Exited`. It answers an offer with `session.answer(accept)` and stops the helper with `session.stop()`. The parser is a pure class (`QuickshareCliParser.feed(text) → events`), so recorded lines can test it. A second helper would be a second class with the same three calls: `locate()`, `start(inbox, name)` and the session's `events/answer/stop`.
- **`bin/phone_receive.py`**, the job: arguments, job state, accept policy, filing, reconciliation and the terminal output.
- **Why a subprocess, even for an MIT helper:** the same boundary works for any GPL helper, a helper crash can't take Erawan down, and Erawan's own process never parses protocol frames from the network.

### 2.2 What a receive job is

A receive job is a named Erawan job, like a backup job, kept in the same place (`~/.local/state/erawan/JOB`, or `--state-dir`). `erawan backup status --job JOB` shows it.

| File | Contents |
|---|---|
| `job.json` | `{"source": "quickshare://receive", "destination": DEST, "transport": "quickshare", "kind": "receive"}`. A later run with `--job JOB` alone reuses DEST; a different DEST is refused, as for backup jobs. |
| `status.json` | `phase` (`waiting`, `offer`, `receiving`, `filing`, `complete`, `stopped`), `transport`, `device_name`, `helper`, `received_files`, `received_bytes`, `declined_offers`, `rejected_files`, `pid` |
| `events.jsonl` | one `copy` (phase `receive`) and one `verify` (phase `verify_receipt`) event per filed file, with `source_path` `quickshare://PEER/NAME` |
| `offers.json` | every accepted file not yet filed: payload id → offered name, exact size, PIN, peer, and the inbox path once the helper reports it complete. This is what lets a rerun file what an earlier, interrupted run received. |
| `received.json` | every filed file: name in DEST → size, SHA‑256, time, offered name, peer, and whether an outside checksum confirmed it |
| `runner.lock`, `runner.log` | the same exclusive lock and log as other jobs; a second receiver on the same job is refused |

A job name is optional: without `--job` or `--state-dir`, the job is the one already bound to `quickshare://receive` and DEST, or a new one named `receive-to-LABEL-HASH`.

**Staging.** The helper writes into `DEST/.erawan-partial/JOB/inbox`, on the destination's own filesystem, so filing is a link or rename and never a copy. Files that fail the outside‑checksum check go to `DEST/.erawan-partial/JOB/rejected/` for inspection. Nothing else is ever written.

**Destination rule.** DEST follows the rule for every other phone job: an absolute path to a dedicated directory below a mounted, writable filesystem (`--dest-mount` to name it). Reusing that rule keeps phone jobs consistent. It also means a laptop with one partition can't receive into its home folder. That's the same limit `kdeconnect://` has today, and lifting it for all phone jobs is a separate decision (see Open points).

### 2.3 A transfer, start to finish

```mermaid
sequenceDiagram
    participant U as Person
    participant E as erawan phone receive
    participant H as quickshare (helper)
    participant P as Phone
    U->>E: erawan phone receive DEST
    E->>E: find helper (else install hint, exit 2)<br/>lock job, file leftovers from an earlier run
    E->>H: start: receive -o inbox -n "Erawan on HOST" --no-color --debug
    H-->>E: Advertising as ... saving to inbox
    E-->>U: Waiting. On the phone: Share → Quick Share → Erawan on HOST
    P->>H: TCP connect, UKEY2 handshake
    H-->>E: offered NAME (N bytes, payload_id=P) ...<br/>confirmation code: PIN, Accept? [y/N]
    E->>E: policy: no text items, safe names,<br/>count and bytes within caps and free space
    E-->>U: PIN 4821 · 3 files · 412 MB. Accept? [y/N]
    U->>E: y (after comparing the PIN with the phone)
    E->>H: y
    P->>H: encrypted chunks (AES‑256‑CBC + HMAC‑SHA256)
    H->>H: NAME.part → NAME when all bytes arrived
    H-->>E: payload_id=P complete, finalized PATH
    E->>E: lstat regular file, name check, size == N,<br/>SHA‑256, link into DEST without overwriting
    E-->>U: ✓ filed NAME (SHA‑256 on receipt)
```

### 2.4 Accepting and rejecting

The helper always runs **without** its own `--yes`. Every offer comes to Erawan, which answers on the helper's stdin, so one place decides. An offer is **declined automatically**, with the reason printed, when any of these holds:
1. It contains text, links or Wi‑Fi credentials rather than files. Erawan receives files only.
2. An offered name is empty, `.` or `..`, contains `/` or `\`, or starts with `/`.
3. Accepting it would pass `--max-files` (default 1,000 per run) or `--max-bytes` (default 50&nbsp;GiB per run).
4. Its total size would leave less than 1&nbsp;GiB free on DEST.
5. The helper's output didn't include the offered files' exact sizes. That means the helper isn't the version the adapter knows.

Otherwise, with `--yes`, Erawan accepts. Without `--yes`, it shows the PIN, the sender's address and each file with its size, and asks `Accept? [y/N]`. With no terminal to ask on, it declines. The PIN check is the person's protection against another device on the same network posing as the phone.

**While receiving**, after every burst of helper output, Erawan totals the inbox's real file sizes. If they pass the accepted total plus 1&nbsp;MiB (a sender lying about sizes), or free space drops below 256&nbsp;MiB, Erawan stops the helper, and the run ends with exit 4.

### 2.5 Names, collisions and caps when filing

The helper's own name handling is the first layer. Erawan doesn't rely on it: the **inbox is the truth**, and the helper's output is only a hint. After each transfer, after a helper crash, and at the start of every run, Erawan reconciles the inbox:

| Inbox entry | What Erawan does |
|---|---|
| Not a regular file (a symlink, directory, device or FIFO) | Removes it without following it, and reports it |
| Name contains NUL, a control or format character, `/` or `\`; is `.` or `..`; starts with `.`; is longer than 255 bytes | Removes it and reports the name with escapes (`repr`) |
| No helper record says it's complete (`.part`, or a file the helper never reported) | A `.part` file is removed as unfinished. Any other file stays in staging, and the run exits 1 |
| Size differs from the offer's exact size | Removed as incomplete; the person is asked to send it again (exit 1) |
| `--expect-sha256 FILE` lists the name and the hash differs | Moved to `rejected/` (exit 1) |
| Otherwise | SHA‑256 taken, then filed |

**Filing never overwrites.** The target is `DEST/NAME`, created with `link()`, which fails if the name exists, and the staged name is then removed. On a filesystem without hard links (FAT and exFAT memory cards), Erawan renames instead, after checking the name is free; the destination is a directory this job owns. When `DEST/NAME` exists:
- **Same SHA‑256:** the arrival is a duplicate. The staged copy is removed and logged.
- **Different contents:** the file is filed as `NAME (1).ext`, `NAME (2).ext`, and so on, the helper's own convention.

### 2.6 The helper's life cycle

```mermaid
stateDiagram-v2
    [*] --> missing: no quickshare on PATH<br/>or not quickshare-cli-py
    missing --> [*]: install hint, exit 2
    [*] --> reconcile: helper found, job locked
    reconcile --> waiting: leftovers filed, helper started
    waiting --> offer: phone picked Erawan
    offer --> waiting: declined (policy or person)
    offer --> receiving: accepted
    receiving --> filing: transfer finished
    receiving --> filing: phone dropped (helper drops .part)
    receiving --> stopping: cap passed or Ctrl‑C
    filing --> waiting: more transfers welcome
    filing --> stopping: --once
    waiting --> stopping: Ctrl‑C or --timeout
    waiting --> crashed: helper exited on its own
    receiving --> crashed: helper exited on its own
    stopping --> reconcile_end: SIGINT, then SIGTERM, then SIGKILL
    crashed --> reconcile_end
    reconcile_end --> [*]: summary and exit code
```

- **Discovery:** `ERAWAN_QUICKSHARE` (a path; empty switches receiving off), else `quickshare` on `PATH`. Erawan runs `quickshare receive --help` once and requires `--output-dir`, `--yes` and `--debug` in it, so another program called `quickshare` counts as missing.
- **Start:** a new session (`start_new_session`), so Ctrl‑C at the terminal reaches Erawan alone. Erawan sets `PYTHONUNBUFFERED=1` and `QUICKSHARE_DEBUG=1` (never `trace`, which can print key material), and merges stderr into stdout so their order is kept.
- **Stop:** SIGINT. The helper cancels a transfer in progress, telling the phone, and stops when waiting, so Erawan sends SIGINT up to twice. If the helper hasn't exited 10&nbsp;s after a signal, Erawan escalates to SIGTERM, then SIGKILL. That deadline is a failure guard; the success path is the helper's `exit`.
- **Waiting:** blocking reads on the helper's output with `selectors`. The only deadlines are `--timeout` (no offer arrived) and the stop guard above. No sleeps.

### 2.7 When the phone drops, and resuming

Quick Share has no resume: the phone starts every transfer, and a dropped one is sent again from the phone.
- **Phone drops mid‑transfer** (Wi‑Fi off, phone locked, out of range): the helper reports "Sender stopped the transfer" and removes unfinished `.part` files. Files it completed before the drop are complete, and Erawan files them. Erawan lists the names that didn't arrive. The run keeps waiting, or with `--once` ends with exit 4.
- **The helper crashes:** Erawan reconciles the inbox, files what's complete, says "the helper stopped unexpectedly (exit N)", and exits 4 with the command to run again.
- **Erawan itself is killed:** the next run of the same job starts by reconciling. `offers.json` still holds the exact sizes and inbox paths, so complete files are filed and the rest removed, before the helper starts.

### 2.8 What the check proves, and what it doesn't

The phone can't be asked for a hash: stock Android with no app and no developer mode runs nothing Erawan can call. So:
- **Proved:** each filed file has exactly the byte count the phone announced, and its SHA‑256 was taken **on receipt**, before filing. That hash is recorded in `received.json` and `events.jsonl`, so later checks can catch decay or tampering on DEST. Quick Share's channel encrypts and authenticates every frame (UKEY2 key agreement, then AES‑256‑CBC with HMAC‑SHA256), so a corrupted or forged frame in transit is rejected rather than written. That protection depends on the PIN having been compared, or on a trusted network when `--yes` is used.
- **Not proved:** that the bytes equal the file in the phone's storage. Android's share sheet or the app could hand Quick Share a different or re‑encoded file (some galleries strip location data or convert HEIC). The helper's byte counter could also count an overlapping chunk twice; the exact size check limits that but doesn't rule it out. The receipt hash proves what arrived, not what was sent.
- **Full proof** needs a hash from outside: `--expect-sha256 FILE`, in `sha256sum` format, made on the phone some other way (Termux, or adb when it's available) or from torrent piece hashes. With it, each listed file is either confirmed or held in `rejected/`.

### 2.9 Security posture

- **When Erawan is reachable:** only while `erawan phone receive` runs. The helper's advertisement is visible to every device on the network, so anyone there can offer files. Without `--yes`, the person accepts each offer after comparing PINs. With `--yes`, the caps, the free‑space floor and the name rules still apply. `--yes` is meant for a home network, used together with `--once` or `--timeout`.
- **Where Erawan writes:** only inside DEST and its own staging. Names are checked twice, symlinks are never followed, and nothing is overwritten.
- **Never written:** the phone. A receive job only accepts what the phone sends.
- **What the host needs:** inbound TCP on the helper's random port, and mDNS. Erawan opens no firewall ports itself.
- **Coordinator‑managed phones:** the coordinator's firewall may reject the helper's replies to such a phone, as the parent plan describes. Erawan can't tell which phone is sending until it connects.

### 2.10 Command and output

`erawan phone receive [DEST] [--job NAME | --state-dir DIR] [--dest-mount PATH] [--name TEXT] [--yes] [--once] [--timeout SECONDS] [--max-files N] [--max-bytes SIZE] [--expect-sha256 FILE]`

| Exit | Meaning |
|---|---|
| 0 | Stopped normally (Ctrl‑C while waiting, or `--once` after a complete transfer); everything accepted was filed |
| 1 | `--timeout` passed with no offer; or a file was rejected (size, checksum) or left unmatched in staging |
| 2 | Usage error, a job conflict, or the helper is missing (the install hint is printed) |
| 4 | A transfer didn't finish (the phone dropped it, the helper crashed, or a cap was passed mid‑transfer). Run the same command again and resend from the phone |

The mockups show each state: waiting, an offer with its PIN, receiving, done, declined and rejected, a dropped phone, and a missing helper.

[![erawan phone receive: waiting, offer with PIN, receiving, done](2026-12-04-quickshare-receiver/receive-states.png)](2026-12-04-quickshare-receiver/receive-states.html)

[![erawan phone receive: declined offer, rejected file, phone dropped, helper missing](2026-12-04-quickshare-receiver/receive-problems.png)](2026-12-04-quickshare-receiver/receive-problems.html)

## 3. Tests

These use `tests/fixtures/fake_quickshare.py`, a stand‑in that prints the real helper's lines, as read from commit `891c73b`, and writes files the way it does. A JSON scenario says what each transfer offers and how it ends: complete, phone dropped, `.part` left behind, a crash, a lying size, a symlink, or a control character in a name. It records each answer it got. The tests cover:
- the parser against recorded lines
- names with path traversal and control characters, collisions and duplicates, and both caps
- the free‑space floor, a missing or impostor helper, a helper crash, and a dropped transfer
- resuming after a crash, and after Erawan itself was killed
- `--expect-sha256`, `--once` and `--timeout`
- `backup status` on a receive job, and the help text

Deadlines appear only as failure guards. Every test waits for the fake's exit or for its output.

## 4. Open points

- ~~**Destination on the root filesystem.** Phone jobs, this one included, refuse a DEST on the root filesystem. For typical laptop users, receiving into `~/Pictures/Phone` would be the natural choice. Lifting the rule for all phone jobs, or for receiving only, is Will's call.~~ **Resolved:** Will chose C on 2026‑12‑04, an explicit opt‑in flag for every local job. `erawan phone receive ~/Pictures/Phone --allow-root-dest` receives into a folder inside the home folder; see [`--allow-root-dest`](2026-12-04-allow-root-dest.md).
- **A fixed port.** quickshare-cli-py picks a random port, which is awkward with a host firewall. A `--port` option upstream would let Erawan document one firewall rule. If wanted, that's a small upstream pull request.
- **Second adapter.** `qs` (GPL, needs Bluetooth, can receive without a shared Wi‑Fi network) or NearShare (MIT, once it can receive headless).

## Cost

None. No cloud resources.
