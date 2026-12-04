# TODO — erawan

**Status markers:** `[ ]` open · `[wip]` in progress · `[verify]` implemented, verification
not yet run+recorded (run the linked plan's steps, paste raw output + PASS/FAIL back into
the plan, then promote) · `[x]` done (`## Done` only).

- ✅ 2026‑11‑14 — [drive-destination] Google Drive as a backup destination; live steps 3–14 verified on an app-files remote. See [plan](docs/plans/2026-11-12-google-drive-destination.md).
**Delegation tier:** the bracket also carries a `T0`–`T5` rank, tier last — `[T4]`,
`[wip T2]`, `[verify T3]`. It says how much *thinking* the item needs, and `/next` uses it
to dispatch to the cheapest model that can do the work:

| Tier | Work | Goes to |
|---|---|---|
| `T0` | Mechanical lookup — grep, count, "which file defines X" | haiku, read-only |
| `T1` | Mechanical edit with a known recipe | sonnet @ medium |
| `T2` | Bounded implementation — one module, clear spec | sonnet @ high |
| `T3` | Multi-file work against a settled plan — **default when unranked** | opus @ medium |
| `T4` | Design *and* implementation; unknown root cause | opus @ high |
| `T5` | Do it yourself inline — or it needs a human, hardware, or a vendor console | *(no agent)* |

Ranking is itself `T5`: the orchestrator assigns tiers inline and never delegates that
step, at any scale. Only `## Open` carries tiers — Watch, Parked and Done items are not
dispatchable, and an item returning from Watch or Parked is ranked fresh. Full rubric:
`~/CLAUDE.md` — Delegation.

Plan-first: non-trivial work gets a `docs/plans/YYYY-MM-DD-<topic>.md` and an entry here.
Check conformance with `task todo:lint`.

## Open

- [T5] **Create Erawan’s logo, icon, mascot, and graphics** — five marks and three mascot sketches are drawn; waiting for Will to pick a mark, a mascot and one of the 13 backgrounds (12 patterns + None). T5: the pick is Will's. [plan](docs/plans/2026-11-13-erawan-identity.md)
- [ ] **Make the Erawan repository public.**
- [ ] **Add Erawan to biohack.net.**
- [verify T2] **S3/R2 destinations can't choose a storage class.** Everything lands in R2 Standard ($0.015/GB‑mo); Infrequent Access ($0.01) suits backups, but retrieval fees and the 30‑day minimum interact with content verify and pruning. T2: mirrors `--chunk-size` end to end, plus plan warnings. [plan](docs/plans/2026-11-14-s3-storage-class.md) <!-- agent:a33f9c4f943b5e00d -->
- [verify T3] **Wireless phone copies for typical users: `kdeconnect://DEVICE/PATH` source (phase 1b).** Will, 2026‑12‑03: "i'd prefer not to use a cable, but i'd also want typical users to be able to do, too". Mount through the KDE Connect daemon over D‑Bus, remount on drop, hash after copy, and add a KDE Connect section to `erawan phone list` that names a host‑firewall rejection. T3: the design is in the plan; a new endpoint module, transport and doctor section. [plan](docs/plans/2026-12-02-android-phone-endpoints.md#wireless-for-typical-users-kde-connect) Real Pixel, 2026‑12‑04: steps 14 to 17 pass and step 16's adb cross‑check passes; step 18 found two `phone list` defects, fixed in `8eae260`, and reruns as step 28. <!-- agent:ace6962dd3216957d -->
- [T5] **Quick Share receive fails for any file that takes over 30 s (about 100 MB over home Wi‑Fi): make the helper send keep‑alives.** Found 2026‑12‑04 on the real Pixel (plan step 26): the phone hangs up when it has had no frame from the receiver for 30 s, and `quickshare-cli-py` `891c73b` has no keep‑alive code (phone log and helper run are in the plan). Fix upstream: a patch that sends a `KeepAliveFrame` every 5 s, proved with the 815 MB file on the Pixel, filed as a small reviewable series to [adityatelange/quickshare-cli-py](https://github.com/adityatelange/quickshare-cli-py) (it is MIT; Erawan never vendors or patches it). Meanwhile decide whether Erawan should warn when an offer is larger than about 90 MB. T3: the cause is shown and the fix is a known frame; the real‑phone proof and the upstream shaping are the work. [plan](docs/plans/2026-12-02-android-phone-endpoints.md) Built and proven 2026‑12‑04: two local commits (`67224f9`, `3dc5763`) in the scratch clone, 5 tests pass, and plan step 29 passes (the 815 MB video arrives whole, SHA‑256 equal to the phone's own). Two mock PRs (locked‑send refactor first, then the receive keep‑alive rebased after it merges; no third PR, a 150 MB send to the Pixel arrived intact) are in `~/tmp/quickshare-keepalive-mock-prs.html`, with trailer‑free commits on the scratch branches `pr1-locked-send` and `pr2-receive-keepalive`; filing upstream is Will's call. Will declined an Erawan‑side warning for offers over about 90 MB (2026‑12‑04). When each upstream PR is filed (Will, 2026‑12‑04: two PRs, maybe three): add its URL to `github.include` in `../wald3n.com/scripts/open-source-sources.json`, run `task open-source:refresh` there, then `task open-source:publish` (it commits the data files and deploys) so [wald3n.com/open-source](https://wald3n.com/open-source) lists it. Details: `../wald3n.com/docs/howto/refresh-open-source-inventory.md`.
- [verify T4] **`erawan phone list` can hang on a dead KDE Connect mount, and names no firewall when the daemon still says reachable.** Found 2026‑12‑04 in plan step 18: with a reject rule for the phone's address, the first `phone list` ran past 60 s (likely `is_live()` stat-ing a half‑dead sshfs), and later calls said `reachable … not mounted` with no firewall advice, because the probe runs only for an unreachable phone. The daemon's stale `getMountError` also shows a false "Fix, on the phone" hint on an unmounted phone that mounts fine. Fix: bound the stat, run the probe for a reachable but unmounted phone with a known address, show the mount error only after a failed mount. T4: the hang's cause is unproven, so reproduce it with fakes first; three small fixes, each with a fake‑busctl test. [plan](docs/plans/2026-12-02-android-phone-endpoints.md) Fixed 2026‑12‑04 (`8eae260`, `93909a8`); the real‑phone rerun of step 18, as step 28, is pending. <!-- agent:a81735f4a86240cba -->
- [verify T4] **`erawan phone list` prints at 5 s but the command lingers about 35 s on a dead KDE Connect mount.** Found 2026‑12‑04 in plan step 28 (second cycle, timestamps in the plan): with the reject rule, the firewall is named at 5.18 s, then the process stays alive until about 38 s, and `SIGABRT` did not end it. Likely cause: the abandoned stat thread in `_is_dir_within` (`bin/kdeconnect_endpoint.py`) sits in the kernel's wait on the half‑dead sshfs and holds the process open until ssh gives up; not proven (no stack dump was possible). Fix to design and prove: stat the mount in a separate child process that is abandoned, not waited for, so the CLI exits at once; a fake `stat` that blocks 30 s gives the regression test, and the real Pixel gives the proof (rerun step 28 with the timed wrapper). Also decide whether `phone list` should print the daemon nudge (`forceOnNetworkChange`) as advice when the phone answers ping but is listed unreachable: Erawan's D‑Bus calls are read‑only today. T4: the mechanism is unproven and a wrong turn costs another real‑phone cycle. [plan](docs/plans/2026-12-02-android-phone-endpoints.md) Fixed 2026‑12‑04 in `0bb0256` (the stat runs in an abandoned child process; the suite is green, 656 passed); the real‑Pixel rerun is plan step 30, pending.
- [T4] **An intermittent hang in `tests/test_phone_receive.py::test_a_killed_run_is_filed_by_the_next_one`.** Found 2026‑12‑04: one full run stalled 3 h 36 min with the test blocked in `bin/quickshare_helper.py` `events()` (line 310) while the fake helper sat in `pause()` and the test held `runner.lock`; alone it passed 5 of 5. Cause unproven: find the interleaving, then fix and add a regression test. T4: unknown root cause. [plan](docs/plans/2026-12-02-android-phone-endpoints.md)


## Watch

_Nothing being watched. Entries here are plain bullets: what to check, how often, and the
trigger that promotes it back to Open._

## Parked

_Nothing parked. Entries here are plain bullets — intentionally shelved work, with the
condition that would unpark it. A parked bullet may keep its tier (`- [T3] …`) so the
ranking work is not thrown away; re-check it when the item is unparked._

## Done

- ✅ 2026‑12‑04 — [quickshare-receive] `erawan phone receive` verified on the real Pixel (steps 24–27, 29): an 815 MB video arrives whole with the patched helper. See [plan](docs/plans/2026-12-02-android-phone-endpoints.md).

- ✅ 2026‑12‑04 — [allow-root-dest] `--allow-root-dest` lets a local backup or Quick Share job use the system disk; verified on the real Pixel. See [plan](docs/plans/2026-12-04-allow-root-dest.md).
- ✅ 2026‑12‑03 — [allow-managed] `--allow-managed SERIAL` lets one job use a coordinator‑managed phone; saved with the job, `phone list` still shows it managed (`2d7f238`). See [plan](docs/plans/2026-12-02-android-phone-endpoints.md).
- ✅ 2026‑12‑03 — [phone-coordinator-handsoff] `phone list` marks phones the coordinator lists as managed and never connects to them (`03cd6ee`); the Pixel is one, so `adb://` now refuses it. See [plan](docs/plans/2026-12-02-android-phone-endpoints.md).
- ✅ 2026‑12‑03 — [adb-phase1] `adb://` read‑only source and `erawan phone list` verified on the Pixel 8 Pro; tar vs pull measured, in the spec. See [plan](docs/plans/2026-12-02-android-phone-endpoints.md#verification-phase-1).
- ✅ 2026‑12‑03 — [status-watch-hang] `status`/`watch` no longer wait on a held `scope.lock` (`scope.py --no-wait`); a second `scope.py` scan held it, not the runner. `790dda4`.
- ✅ 2026‑11‑14 — [wizard-plan-preview] The wizard's `plan` preview now carries `--job`/`--state-dir`; `backup plan SOURCE DEST` accepts them. See [plan](docs/plans/2026-11-12-google-drive-destination.md).
- [x] **Verify own-client Google Drive setup** — real-account client reuse passed on 2026-11-13; fresh tokens and all 8 fixture files verified. The separate 7-day Testing-expiry check remains unrun as documented. [plan](docs/plans/2026-11-12-google-drive-source.md#verification-own-client)

- [x] **Publish Erawan on indri.studio**, with its landing page and background selector. [Live page](https://indri.studio/apps/erawan/) · [Plan](docs/plans/2026-11-12-erawan-landing-page.md).

- ✅ 2026-11-12 — [drive-source] Google Drive as a read-only backup source, verified on a real Drive. See [plan](docs/plans/2026-11-12-google-drive-source.md).
- ✅ 2026-11-12 — [drive-secrets] `erawan drive configure` keeps the client secret and token out of rclone's arguments. See [plan](docs/plans/2026-11-12-google-drive-source.md).


## Inbox — auto-captured plan deferrals

_Auto-added from plan "Out of scope"/"Deferred" sections at commit time. Triage each into M1/M2/etc. and delete it here — it will not come back._

<!-- BEGIN auto-captured-deferrals (managed by audit-plan-deferrals.sh — triage these into the curated sections above; the fingerprint ledger means a deleted item is NOT re-added) -->
- [ ] **(triage)** **"Shared with me" as a source.** `--drive-shared-with-me` changes the remote's root and has no stable folder ID to bind. Add a shortcut-free copy into My Drive, or use a shared drive. — _from [2026-11-12-google-drive-source.md](docs/plans/2026-11-12-google-drive-source.md)_  <!-- fp:2fe3e0682b1459c3 -->
- [ ] **(triage)** **Following shortcuts on request.** Needs a rule for targets outside the chosen folder and for double counting. — _from [2026-11-12-google-drive-source.md](docs/plans/2026-11-12-google-drive-source.md)_  <!-- fp:c594c933006314d4 -->
- [ ] **(triage)** **A smarter `--verify-mode auto` for Drive.** Choosing `hash` automatically needs a per-destination table of shared checksum types; `content` stays the default. — _from [2026-11-12-google-drive-source.md](docs/plans/2026-11-12-google-drive-source.md)_  <!-- fp:9c26fa50d9dfec74 -->
- [ ] **(triage)** **Resolving duplicate names.** `rclone dedupe` writes to Drive, which a read-only remote cannot do. Erawan reports them; the owner renames them in Drive. — _from [2026-11-12-google-drive-source.md](docs/plans/2026-11-12-google-drive-source.md)_  <!-- fp:93e83718b98f5ca5 -->
- [ ] **(triage)** **Files Google flags as abusive.** rclone needs `--drive-acknowledge-abuse` to download them; they fail and are reported as copy errors. — _from [2026-11-12-google-drive-source.md](docs/plans/2026-11-12-google-drive-source.md)_  <!-- fp:1e8d4a0915adb1e7 -->
- [ ] **(triage)** **Drive in `directories compare`, `duplicates` and `consolidate`.** Not tested with a Drive root in this plan. — _from [2026-11-12-google-drive-source.md](docs/plans/2026-11-12-google-drive-source.md)_  <!-- fp:82688a414e0d99aa -->
- [ ] **(triage)** **Reacting to Drive download quota errors.** No special pause; they surface as rclone errors and the job resumes later. `--daily-cap` already limits a day's copy. — _from [2026-11-12-google-drive-source.md](docs/plans/2026-11-12-google-drive-source.md)_  <!-- fp:fadca62fbee43a50 -->
- [ ] **(triage)** **Shared drives as a destination.** Their quota, trash and `drive.file` behaviour differ from My Drive and are not measured here. — _from [2026-11-12-google-drive-destination.md](docs/plans/2026-11-12-google-drive-destination.md)_  <!-- fp:96d6d96a8320aada -->
- [ ] **(triage)** **Server-side Drive-to-Drive copies.** A job between two Drive remotes passes through this machine; `--server-side-across-configs` is not used. — _from [2026-11-12-google-drive-destination.md](docs/plans/2026-11-12-google-drive-destination.md)_  <!-- fp:9679023ec25f4644 -->
- [ ] **(triage)** **Emptying the Drive trash from Erawan.** `rclone cleanup` empties the whole account's trash, not one folder's, so it stays a manual step. — _from [2026-11-12-google-drive-destination.md](docs/plans/2026-11-12-google-drive-destination.md)_  <!-- fp:60456c3c84a7efed -->
- [ ] **(triage)** **Removing old Drive revisions of overwritten files.** If W‑9 shows they hold quota, that needs its own cleanup design. — _from [2026-11-12-google-drive-destination.md](docs/plans/2026-11-12-google-drive-destination.md)_  <!-- fp:eca3e5abb4571bf6 -->
- [ ] **(triage)** **Conditional writes and version-bound deletes on Drive for `directories consolidate`.** Those exist only for S3 and R2. — _from [2026-11-12-google-drive-destination.md](docs/plans/2026-11-12-google-drive-destination.md)_  <!-- fp:1b817bf182ad3838 -->
- [ ] **(triage)** **A service account or workspace-wide delegation.** Sign-in is one person's OAuth token. — _from [2026-11-12-google-drive-destination.md](docs/plans/2026-11-12-google-drive-destination.md)_  <!-- fp:b200181d12e5ae12 -->
- [ ] **(triage)** **Raising the upload limit by rotating accounts or tokens.** Not supported and not planned. — _from [2026-11-12-google-drive-destination.md](docs/plans/2026-11-12-google-drive-destination.md)_  <!-- fp:b251e230f8443d88 -->
- [verify] **2026-11-13-erawan-simulation-refactor** — Verification section present but no PASS recorded — run + record the steps. _from [2026-11-13-erawan-simulation-refactor.md](docs/plans/2026-11-13-erawan-simulation-refactor.md)_  <!-- fp:0022e01cf36987ea -->
- [ ] **(triage)** **iPhone.** libimobiledevice reaches DCIM only. That's a different project. — _from [2026-12-02-android-phone-endpoints.md](docs/plans/2026-12-02-android-phone-endpoints.md)_  <!-- fp:556ac8f5fe94100f -->
- [ ] **(triage)** **Root.** Nothing in this plan needs root or reads `/data/data`. — _from [2026-12-02-android-phone-endpoints.md](docs/plans/2026-12-02-android-phone-endpoints.md)_  <!-- fp:95d435a1deb1dfba -->
- [ ] **(triage)** **Any app‑specific knowledge.** Erawan never reads an app's private state, such as a torrent client's resume files. Outside tools do that and hand Erawan an `--include-from` list. — _from [2026-12-02-android-phone-endpoints.md](docs/plans/2026-12-02-android-phone-endpoints.md)_  <!-- fp:a371d1de5e8b54c2 -->
- [ ] **(triage)** **Syncthing‑style continuous sync.** Erawan runs reviewed, verified jobs, not a live mirror. — _from [2026-12-02-android-phone-endpoints.md](docs/plans/2026-12-02-android-phone-endpoints.md)_  <!-- fp:703612383cc15ff8 -->
<!-- END auto-captured-deferrals -->
