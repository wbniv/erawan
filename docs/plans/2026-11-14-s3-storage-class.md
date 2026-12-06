# S3/R2 destination storage classes

**Status:** implemented and verified on 2026-12-06. All four verification steps passed, including the disposable live R2 check. The original deficiency and design outline below are retained as historical context.

**Built 2026‑12‑03** (steps 1, 2 and 4 initially verified by unit tests; step 3 verified live on 2026-12-06). Decisions taken while building: `--storage-class {STANDARD,STANDARD_IA,off}`, case-insensitive, refused on non-S3 destinations; passed to copies only, like `--chunk-size`, so quarantine moves are not given it; `configure_r2` stays class-neutral and the class is per job; dollar figures for Cloudflare R2 only; the run logs the class and writes it to `status.json`; `plan` also warns when a saved class is changed. Code: `bin/storage_class.py`, tests: `tests/test_storage_class.py`.

**Reported from:** a real backup. The 70 GiB `~/.llvm-internal-archives-20261103` was going to `r2:will-scandisk-500g-backup/computer-archive/2026-11-03-llvm-internal-archives` as cold backup data. Erawan could only store it in R2 Standard.

## Original deficiency — 2026-11-14

At the time of this report, `erawan backup run` had no option for an S3-type destination's storage class. Every object lands in whatever the rclone remote or the bucket defaults to. For R2, that is **Standard** unless the bucket's default was changed in the dashboard. Erawan's own `configure_r2` remotes set no `storage_class`; the `r2:` remote on this host has only `provider`, `endpoint`, `region`, `acl` and `no_check_bucket`.

For backups, which are written once and rarely read, that is the expensive class. [R2 pricing](https://developers.cloudflare.com/r2/pricing/) (page updated 30 Oct 2026):

| | Standard | Infrequent Access |
|---|---|---|
| Storage | $0.015 / GB‑month (first 10 GB‑month free) | $0.01 / GB‑month (no free tier) |
| Minimum storage duration | none | 30 days |
| Data retrieval | free | $0.01 / GB |
| Class A / B operations | $4.50 / $0.36 per million | $9.00 / $0.90 per million |
| Egress | free | free |

For the 75 GB above, that is about $1.13 a month in Standard against about $0.75 in Infrequent Access: a third less on storage, and it scales with every backup.

Before implementation, the workarounds were outside Erawan and were not recorded with the job:
- Set the bucket's default class in the Cloudflare dashboard. That applies to everything in the bucket.
- Add `storage_class = STANDARD_IA` to the rclone remote. That applies to every job using the remote.
- Set `RCLONE_S3_STORAGE_CLASS` in the environment. This is untested: it works only if Erawan passes the environment through to rclone, and nothing saves it with the job, so a resumed run can silently write the other class.
- Transition with a bucket lifecycle rule. That moves objects only after they arrive, and R2 can never move them back to Standard by lifecycle.

## Why it is more than a flag

Infrequent Access changes the cost of things Erawan already does:

1. **`--verify-mode content` reads every byte back.** On IA that costs $0.01 per GB, every verification run. `hash` and `size` modes read no object data and avoid it.
2. **The 30‑day minimum.** A file replaced or pruned within 30 days of upload is billed for the full 30 days anyway. This affects changed-file overwrites, exclusion pruning and `--quarantine-days` shorter than 30.
3. **No free tier.** For small jobs under 10 GB, IA costs more than Standard.
4. **Mixed classes.** If a job's class changes between runs, the destination holds both classes. Nothing reports which is which.

## Original proposal (settled by the implementation recorded above)

- **New option.** `--storage-class {STANDARD,STANDARD_IA,off}` for S3-type destinations, saved with the job like `--chunk-size` and `--upload-concurrency` (`bin/multipart.py`, `bin/plan.py:431`, `bin/wizard.py:981`). It is passed to rclone as `--s3-storage-class`. For other providers, accept their class names or refuse; the AWS names are a separate question.
- **`backup plan` warnings.** The plan states the class, and warns when IA meets the costs above:
    - content verification costs retrieval: estimate the cost and suggest `hash`;
    - prune or overwrite within 30 days, or `--quarantine-days` under 30;
    - a job under 10 GB.
- **Wizard.** Offer IA for S3/R2 backup destinations, with a one-line cost note.
- **`configure_r2`.** Optionally write `storage_class` into a new remote, or keep remotes class-neutral and leave it per job. Decide which.
- **Reporting.** The run summary and the job state record the class that was used.

```mermaid
flowchart LR
  A["--storage-class STANDARD_IA"] --> B["job state<br/>(saved like chunk_size)"]
  B --> C["backup plan:<br/>class + IA cost warnings"]
  B --> D["copy: rclone --s3-storage-class STANDARD_IA"]
  D --> E["R2 objects in Infrequent Access"]
  B --> F["verify: content mode<br/>retrieval-fee warning"]
```

### What the plan output could show (mockup)

```
Destination   r2:will-scandisk-500g-backup/computer-archive/…   (S3, Cloudflare R2)
Storage class STANDARD_IA (Infrequent Access): ~75 GB ≈ $0.75/month
  ⚠ verify-mode content reads 75 GB back: ≈ $0.75 retrieval per verification; hash mode reads nothing
  ⚠ objects replaced or pruned within 30 days are billed for 30 days
```

## Verification (when built)

1. Unit tests: the option parses, is saved with the job and reloaded on resume; `off` removes it; rclone receives `--s3-storage-class` only for S3-type destinations.
2. `backup plan` prints the class and each IA warning in the cases above, and none for Standard.
3. Opt-in live test on a disposable R2 bucket. After a run with `--storage-class STANDARD_IA`, `rclone lsjson --metadata` (or `aws s3api head-object`) reports `StorageClass: STANDARD_IA` for every object; a run without the option reports Standard.
4. Resume test: a resumed job keeps its saved class without the flag being repeated.


## Verification record — 2026-12-06

Will explicitly approved the disposable live R2 check in this session. No existing bucket or user data is a test target.

- [x] Offline verification: `python3 -m pytest -q tests/test_storage_class.py -x --tb=short -o faulthandler_timeout=60` — **19 passed, 6 subtests passed** in 32.23 seconds. Covers verification steps 1, 2 and 4: accepted/refused classes, copy-only flags, persistent state, resume, `off`, plan costs and warnings.
- [x] Added `tests/test_storage_class_live.py`, skipped unless `ERAWAN_TEST_R2_STORAGE_CLASS_REMOTE` explicitly names a configured Cloudflare S3 remote. It requires an account-wide bucket listing to prove the generated bucket name is absent before creation; cleanup owns only a successfully created disposable bucket. Generated files and local job state live in pytest’s private temporary directory. Credentials stay in subprocess environments and the existing rclone configuration.
- [x] **Live verification PASS:** the actual Erawan CLI uploaded two generated files as IA, restored a deleted fixture object on resume without repeating the flag, checked explicit Standard and the unset default, then checked `off` on a real replacement while an untouched IA object stayed IA. Every class was checked through S3 HeadObject, with object size and MD5 ETag checked too. The fixture was emptied and its bucket deleted. See the final live results below.

Command (requires account-scoped R2 credentials that can create/delete disposable buckets):

```bash
ERAWAN_TEST_R2_STORAGE_CLASS_REMOTE=r2-admin python3 -m pytest -q -s tests/test_storage_class_live.py --tb=short
```

The default test suite must leave this test skipped. Reviewed `docs/user-guide.md#storage-class-infrequent-access-on-s3-and-r2` and README: the documented implementation matches the offline checks; no CLI behavior has changed in this verification round.


### Initial live preflight result

The configured `r2` remote failed the live fixture preflight: HeadBucket returned **403 Forbidden**, and account-wide ListBuckets was denied too. The fixture stopped before CreateBucket, so no bucket or object was created, read or deleted. This is an access prerequisite failure, not a storage-class verification result. This access prerequisite was subsequently resolved by configuring `r2-admin`; step 3 passed with that remote as recorded below.

```text
ERAWAN_TEST_R2_STORAGE_CLASS_REMOTE=r2 python3 -m pytest -q -s tests/test_storage_class_live.py --tb=short
ERROR at setup: Account-wide bucket listing failed; use an R2 Admin Read & Write remote
1 error in 1.68s

python3 -m pytest -q tests/test_storage_class_live_guard.py tests/test_storage_class_live.py --tb=short
4 passed, 1 skipped in 0.12s
```

The four offline fixture checks cover denied account listing, refusal of an existing generated name, no cleanup after failed creation, and cleanup of the owned bucket even when verification fails. The live test has no opt-in by default.


Metadata expectations were checked against [Cloudflare’s storage-class documentation](https://developers.cloudflare.com/r2/buckets/storage-classes/) (`STANDARD` and `STANDARD_IA`) and the [AWS HeadObject reference](https://docs.aws.amazon.com/cli/latest/reference/s3api/head-object.html) (Standard can omit the StorageClass field). The class assertions use HeadObject metadata rather than downloading object bodies.


### Full offline validation — 2026-12-06

```text
python3 -m pytest -q tests -x --tb=short -o faulthandler_timeout=60
651 passed, 17 skipped, 188 subtests passed in 522.73s (0:08:42)
```

Exit 0. All live backend opt-ins were unset for this run, including the new R2 storage-class fixture. This full run was outside the filesystem sandbox: an earlier sandboxed attempt failed in the unrelated simulated-root phone fixture because `/` was read-only (`Destination is read-only: /`). The test passes outside that sandbox.

CLI help smoke checks passed for `erawan`, `erawan backup run`, `erawan backup plan` and `erawan wizard`. `git diff --check` passed. README now documents the live test’s explicit opt-in and disposable bucket requirement. The user guide was reviewed; no application behavior or end-user command syntax changed.

**Complete:** all four verification steps passed. Live measurements used Cloudflare R2 only; generic S3 flag handling and provider-neutral warnings were verified offline. No AWS bucket was used.


### Admin remote setup — 2026-12-06

Configured `r2-admin` with an account-scoped R2 Admin Read & Write key entered through hidden local prompts. Its endpoint matches the existing `r2` remote, and the rclone configuration is mode `0600`. The original `r2` settings are preserved. Credentials are not included in this repository or this record.

Bucket listing, creation and deletion were validated using `erawan-admincheck-3d253529bbfd4cfc`, a fresh empty setup fixture. That bucket was deleted successfully. The private temporary candidate credential file was removed after successful configuration. The live test's account preflight uses `rclone lsjson REMOTE: --dirs-only`; cleanup owns only the newly created test bucket.

### Final live verification PASS — 2026-12-06

```text
ERAWAN_TEST_R2_STORAGE_CLASS_REMOTE=r2-admin python3 -m pytest -q -s tests/test_storage_class_live.py --tb=short
LIVE bucket created: erawan-classlive-366d4ba373b34b20
RESUME PASS: missing object restored in saved STANDARD_IA without repeating the flag
OFF PASS: replacement uses Standard; an existing IA object keeps its class
CLEANUP PASS: generated objects and disposable bucket deleted: erawan-classlive-366d4ba373b34b20
1 passed in 720.62s (0:12:00)
```

All HEAD assertions also passed:

| Case | Observed classes | Other checks |
|---|---|---|
| Explicit `STANDARD_IA` | Both objects `STANDARD_IA` | 39-byte text and 64-byte binary fixture; size and MD5 ETag match |
| Resume without repeating the flag | Both objects `STANDARD_IA` | Deleted binary object actually restored; saved option and status retain IA |
| Explicit `STANDARD` | Both objects `STANDARD` | Size and MD5 ETag match |
| No storage-class option | Both objects `STANDARD` | Option and status have no storage-class key; size and MD5 ETag match |
| Saved class removed with `off` | Restored binary object `STANDARD`; untouched text remains `STANDARD_IA` | Saved option removed, status cleared; restored object's ETag matches |

The test executed the normal Erawan CLI, real uploads, fidelity probes and hash verification; it did not mock the storage class or transfer. Its five runner calls retain the normal 120-second exclusion-edit settling wait, which accounts for most of the runtime. No existing bucket contents or user data were a test target. Both disposable buckets were deleted, and no fixture data remains in R2.

Verification step 1 (parsing, persistence, copy-only flags and `off`) and step 2 (plan class and IA warnings) are covered by the 19 offline tests and six subtests above. Step 3 now has the live metadata proof. Step 4 has both the offline resume test and a live missing-object reupload that retained IA without the flag. **All steps PASS.**
