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
- [ ] **Make the Erawan repository public.**
- [ ] **Add Erawan to biohack.net.**

- [verify T3] **Make an own Google API client the expected Drive route** — implemented and merged: `erawan drive configure` asks for (or reuses) your own client, `--shared-client` opts out, `--reconnect` switches an existing remote, and shared-client remotes get a warning. Steps 1–6 and 8 pass (step 8, the live `--reconnect` with an own client, on 2026-11-13). Left: step 7, `./bin/erawan drive configure --name erawan-test-own` to see the reuse offer against a real account; step 9 (7-day Testing expiry) is not practical to run. [plan](docs/plans/2026-11-12-google-drive-source.md)
- [T4] **Google Drive as a backup destination** — bind the destination folder, pause on duplicate names, wait across Google's daily upload limit, check free space, verify by checksum, and add an `app-files` access level to `erawan drive configure`. T4: Phase 0 measurements can change the design and the upload limit cannot be triggered in a test. Start after the source item is merged. [plan](docs/plans/2026-11-12-google-drive-destination.md)

## Watch

_Nothing being watched. Entries here are plain bullets: what to check, how often, and the
trigger that promotes it back to Open._

## Parked

_Nothing parked. Entries here are plain bullets — intentionally shelved work, with the
condition that would unpark it. A parked bullet may keep its tier (`- [T3] …`) so the
ranking work is not thrown away; re-check it when the item is unparked._

## Done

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
- [verify] **2026-11-12-google-drive-destination** — Verification section present but no PASS recorded — run + record the steps. _from [2026-11-12-google-drive-destination.md](docs/plans/2026-11-12-google-drive-destination.md)_  <!-- fp:86ea43813c6d0b9f -->
<!-- END auto-captured-deferrals -->
