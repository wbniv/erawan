# TODO — erawan

**Status markers:** `[ ]` open · `[wip]` in progress · `[verify]` implemented, verification
not yet run+recorded (run the linked plan's steps, paste raw output + PASS/FAIL back into
the plan, then promote) · `[x]` done (`## Done` only).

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
- [T3] **Add Erawan to biohack.net.**
- [verify T2] **S3/R2 destinations can't choose a storage class.** Everything lands in R2 Standard ($0.015/GB‑mo); Infrequent Access ($0.01) suits backups, but retrieval fees and the 30‑day minimum interact with content verify and pruning. T2: mirrors `--chunk-size` end to end, plus plan warnings. [plan](docs/plans/2026-11-14-s3-storage-class.md) <!-- agent:a33f9c4f943b5e00d -->
- [T5] **Quick Share receive fails for any file that takes over 30 s (about 100 MB over home Wi‑Fi): make the helper send keep‑alives.** Found 2026‑12‑04 on the real Pixel (plan step 26): the phone hangs up when it has had no frame from the receiver for 30 s, and `quickshare-cli-py` `891c73b` has no keep‑alive code (phone log and helper run are in the plan). Fix upstream: a patch that sends a `KeepAliveFrame` every 5 s, proved with the 815 MB file on the Pixel, filed as a small reviewable series to [adityatelange/quickshare-cli-py](https://github.com/adityatelange/quickshare-cli-py) (it is MIT; Erawan never vendors or patches it). Meanwhile decide whether Erawan should warn when an offer is larger than about 90 MB. T3: the cause is shown and the fix is a known frame; the real‑phone proof and the upstream shaping are the work. [plan](docs/plans/2026-12-02-android-phone-endpoints.md) Built and proven 2026‑12‑04: two local commits (`67224f9`, `3dc5763`) in the scratch clone, 5 tests pass, and plan step 29 passes (the 815 MB video arrives whole, SHA‑256 equal to the phone's own). Two mock PRs (locked‑send refactor first, then the receive keep‑alive rebased after it merges; no third PR, a 150 MB send to the Pixel arrived intact) are in `~/tmp/quickshare-keepalive-mock-prs.html`, with trailer‑free commits on the scratch branches `pr1-locked-send` and `pr2-receive-keepalive`; filing upstream is Will's call. Will declined an Erawan‑side warning for offers over about 90 MB (2026‑12‑04). When each upstream PR is filed (Will, 2026‑12‑04: two PRs, maybe three): add its URL to `github.include` in `../wald3n.com/scripts/open-source-sources.json`, run `task open-source:refresh` there, then `task open-source:publish` (it commits the data files and deploys) so [wald3n.com/open-source](https://wald3n.com/open-source) lists it. Details: `../wald3n.com/docs/howto/refresh-open-source-inventory.md`. **PR 1 filed 2026‑12‑04:** [adityatelange/quickshare-cli-py#3](https://github.com/adityatelange/quickshare-cli-py/pull/3) (locked send, `2861c0d`); its URL is in `github.include` and the inventory commit `2c06237` is local in `../wald3n.com` (not published: `task open-source:publish` deploys, Will's go). **Next:** PR 2 (`pr2-receive-keepalive` on the fork, trimmed to 260 added lines and re‑proven on the Pixel) after PR 1 merges, then its URL the same way.
- [verify T5] **Check Google Drive OAuth Testing expiry after seven days.** Leave a new client in Testing, then confirm the remote needs a new sign-in after seven days. [plan step 9](docs/plans/2026-11-12-google-drive-source.md#verification-own-client)
- [T3] **Google Drive roots in `directories compare`, `duplicates` and `consolidate` are untested.** The Drive source plan left them out of scope. Run each against a real Drive remote (the test remotes from the Drive plans), record what works and what must be refused, and fix or document the gaps. T3: several commands against a settled design; needs Will's Drive test remote. [plan](docs/plans/2026-11-12-google-drive-source.md)
- [verify T2] **Landing-page simulation refactor: verification steps 1 to 4 are still open.** Diff the built page before and after, run `verify-live-sims.py` on the local build and on the live page, and check reduced motion and no‑JavaScript. T2: scripted checks against one page. [plan](docs/plans/2026-11-13-erawan-simulation-refactor.md#verification)


## Watch

_Nothing being watched. Entries here are plain bullets: what to check, how often, and the
trigger that promotes it back to Open._

## Parked

_Intentionally shelved work, each with the condition that would unpark it. The tier is the rank at parking time: re-check it on unpark._

- [T3] **Google Drive "Shared with me" as a source.** `--drive-shared-with-me` changes the remote's root and has no stable folder ID to bind. Unpark when someone needs a shared folder that a My Drive shortcut or a shared drive can't cover. [plan](docs/plans/2026-11-12-google-drive-source.md)
- [T3] **Following Drive shortcuts on request.** Needs a rule for targets outside the chosen folder and for double counting. Unpark when a real source folder relies on shortcuts. [plan](docs/plans/2026-11-12-google-drive-source.md)
- [T2] **A smarter `--verify-mode auto` for Drive.** Choosing `hash` needs a per-destination table of shared checksum types; `content` stays the default. Unpark when a content verify of a real Drive job is too slow. [plan](docs/plans/2026-11-12-google-drive-source.md)
- [T2] **An opt-in for files Google flags as abusive** (`--drive-acknowledge-abuse`). Today they fail and are reported as copy errors. Unpark when a real job hits one. [plan](docs/plans/2026-11-12-google-drive-source.md)
- [T3] **Pausing on Drive download quota errors.** They surface as rclone errors and the job resumes later; `--daily-cap` already limits a day's copy. Unpark when a real job stalls on the quota. [plan](docs/plans/2026-11-12-google-drive-source.md)
- [T3] **Shared drives as a Drive destination.** Their quota, trash and `drive.file` behaviour differ from My Drive and are not measured. Unpark when a shared drive is available to measure. [plan](docs/plans/2026-11-12-google-drive-destination.md)
- [T3] **Server-side Drive-to-Drive copies.** A job between two Drive remotes passes through this machine. Unpark when such a job is slow enough to matter. [plan](docs/plans/2026-11-12-google-drive-destination.md)
- [T4] **Conditional writes and version-bound deletes on Drive for `directories consolidate`.** Those exist only for S3 and R2. Unpark if consolidating onto Drive is wanted. [plan](docs/plans/2026-11-12-google-drive-destination.md)
- [T3] **A Drive service account or workspace-wide delegation.** Sign-in is one person's OAuth token. Unpark for unattended or team use. [plan](docs/plans/2026-11-12-google-drive-destination.md)

## Done

- ✅ 2026‑12‑06 — [drop-coordinator-lookup] Erawan no longer reads the device coordinator: no `managed` state, no `adb://` refusal, no `--allow-managed`; saved jobs still run. See [plan](docs/plans/2026-12-02-android-phone-endpoints.md).
- ✅ 2026‑12‑05 — [repo-public] The Erawan repository is public (MIT) and the indri.studio page says so, with the phone sources added (`02a4720`, v0.1.304).
- ✅ 2026‑12‑04 — [once-disk-full] `phone receive --once` now ends with exit 4 when DEST is already below the 1 GiB floor (`97d8f4e`, `f333e93`). See [plan](docs/plans/2026-12-02-android-phone-endpoints.md).
- ✅ 2026‑12‑04 — [receive-test-hang] The intermittent receive-test hang was the test reading the host's nearly full disk (`706a1e0`); free space is fixed and a hang now fails loudly.
- ✅ 2026‑12‑04 — [kdeconnect-source] `kdeconnect://` source and the KDE Connect doctor verified on the real Pixel (steps 10–18, 28, 30). See [plan](docs/plans/2026-12-02-android-phone-endpoints.md).
- ✅ 2026‑12‑04 — [phone-list-firewall] `erawan phone list` names a blocking host firewall and exits at once on a dead mount (`8eae260`, `0bb0256`); real Pixel step 30 passes. See [plan](docs/plans/2026-12-02-android-phone-endpoints.md).
- ✅ 2026‑12‑04 — [quickshare-receive] `erawan phone receive` verified on the real Pixel (steps 24–27, 29): an 815 MB video arrives whole with the patched helper. See [plan](docs/plans/2026-12-02-android-phone-endpoints.md).

- ✅ 2026‑12‑04 — [allow-root-dest] `--allow-root-dest` lets a local backup or Quick Share job use the system disk; verified on the real Pixel. See [plan](docs/plans/2026-12-04-allow-root-dest.md).
- ✅ 2026‑12‑03 — [allow-managed] `--allow-managed SERIAL` lets one job use a coordinator‑managed phone; saved with the job, `phone list` still shows it managed (`2d7f238`). See [plan](docs/plans/2026-12-02-android-phone-endpoints.md).
- ✅ 2026‑12‑03 — [phone-coordinator-handsoff] `phone list` marks phones the coordinator lists as managed and never connects to them (`03cd6ee`); the Pixel is one, so `adb://` now refuses it. See [plan](docs/plans/2026-12-02-android-phone-endpoints.md).
- ✅ 2026‑12‑03 — [adb-phase1] `adb://` read‑only source and `erawan phone list` verified on the Pixel 8 Pro; tar vs pull measured, in the spec. See [plan](docs/plans/2026-12-02-android-phone-endpoints.md#verification-phase-1).
- ✅ 2026‑12‑03 — [status-watch-hang] `status`/`watch` no longer wait on a held `scope.lock` (`scope.py --no-wait`); a second `scope.py` scan held it, not the runner. `790dda4`.
- ✅ 2026‑11‑14 — [erawan-landing-v6] Compact, responsive landing page with four demos that cycle while visible, pause offscreen, and show amber terminal commands without clipping or excessive wrapping. Deployed to [indri.studio](https://indri.studio/apps/erawan/) and verified live. See [plan and high-fidelity mockups](docs/plans/2026-11-14-erawan-landing-page-visual-plan-v6.md).

- ✅ 2026‑11‑14 — [drive-destination] Google Drive as a backup destination; live steps 3–14 verified on an app-files remote. See [plan](docs/plans/2026-11-12-google-drive-destination.md).
- ✅ 2026‑11‑14 — [wizard-plan-preview] The wizard's `plan` preview now carries `--job`/`--state-dir`; `backup plan SOURCE DEST` accepts them. See [plan](docs/plans/2026-11-12-google-drive-destination.md).
- [x] **Verify own-client Google Drive setup** — real-account client reuse passed on 2026-11-13; fresh tokens and all 8 fixture files verified. [plan](docs/plans/2026-11-12-google-drive-source.md#verification-own-client)

- [x] **Publish Erawan on indri.studio**, with its landing page and background selector. [Live page](https://indri.studio/apps/erawan/) · [Plan](docs/plans/2026-11-12-erawan-landing-page.md).

- ✅ 2026-11-12 — [drive-source] Google Drive as a read-only backup source, verified on a real Drive. See [plan](docs/plans/2026-11-12-google-drive-source.md).
- ✅ 2026-11-12 — [drive-secrets] `erawan drive configure` keeps the client secret and token out of rclone's arguments. See [plan](docs/plans/2026-11-12-google-drive-source.md).


## Inbox — auto-captured plan deferrals

_Auto-added from plan "Out of scope"/"Deferred" sections at commit time. Triage each into M1/M2/etc. and delete it here — it will not come back._

<!-- BEGIN auto-captured-deferrals (managed by audit-plan-deferrals.sh — triage these into the curated sections above; the fingerprint ledger means a deleted item is NOT re-added) -->
<!-- END auto-captured-deferrals -->
