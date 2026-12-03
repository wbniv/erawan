# S3/R2 destinations: no way to choose the storage class

**Status:** deficiency reported 2026‑11‑14; not designed past the outline below.

**Built 2026‑12‑03** (steps 1, 2 and 4 verified by unit tests; step 3 outstanding). Decisions taken while building: `--storage-class {STANDARD,STANDARD_IA,off}`, case-insensitive, refused on non-S3 destinations; passed to copies only, like `--chunk-size`, so quarantine moves are not given it; `configure_r2` stays class-neutral and the class is per job; dollar figures for Cloudflare R2 only; the run logs the class and writes it to `status.json`; `plan` also warns when a saved class is changed. Code: `bin/storage_class.py`, tests: `tests/test_storage_class.py`.

**Reported from:** a real backup. The 70 GiB `~/.llvm-internal-archives-20261103` was going to `r2:will-scandisk-500g-backup/computer-archive/2026-11-03-llvm-internal-archives` as cold backup data. Erawan could only store it in R2 Standard.

## The deficiency

`erawan backup run` has no option for an S3-type destination's storage class. Every object lands in whatever the rclone remote or the bucket defaults to. For R2, that is **Standard** unless the bucket's default was changed in the dashboard. Erawan's own `configure_r2` remotes set no `storage_class`; the `r2:` remote on this host has only `provider`, `endpoint`, `region`, `acl` and `no_check_bucket`.

For backups, which are written once and rarely read, that is the expensive class. [R2 pricing](https://developers.cloudflare.com/r2/pricing/) (page updated 30 Oct 2026):

| | Standard | Infrequent Access |
|---|---|---|
| Storage | $0.015 / GB‑month (first 10 GB‑month free) | $0.01 / GB‑month (no free tier) |
| Minimum storage duration | none | 30 days |
| Data retrieval | free | $0.01 / GB |
| Class A / B operations | $4.50 / $0.36 per million | $9.00 / $0.90 per million |
| Egress | free | free |

For the 75 GB above, that is about $1.13 a month in Standard against about $0.75 in Infrequent Access: a third less on storage, and it scales with every backup.

The only workarounds today are outside Erawan, and none is recorded with the job:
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

## Proposed shape (to be settled in a design pass)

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
