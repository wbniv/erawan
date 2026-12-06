# Erawan endpoint capabilities and copy audit

Originally investigated on 2026-11-12 against checkout `f886924`; capability descriptions refreshed from the implementation and recorded verification on 2026-12-07. Original test output below remains dated evidence. This is an implementation audit, not a claim that every backend pairing has passed a live test.

**Yes: one SFTP server can be the backup source and a different SFTP server the destination.** Both are configured rclone remotes. The separate `ssh://` destination selects rsync and accepts only a local source. The earlier marketing table obscured this by naming SSH only on the destination side and burying SFTP in a footnote.

## Backup source → destination matrix

**I** = implemented route, subject to the conditions below; **G** = generic rclone route, without backend-specific validation established by this audit; **—** = unsupported route.

“Disk” means a dedicated directory below a non-root mount, or an explicitly allowed system-disk folder using `--allow-root-dest`. “SSH” means the separate rsync transport. “Other” means another configured rclone backend, not a promise that every rclone backend works. An **I** is not a live-test badge for that particular cell.

| Source ↓ / destination → | Disk | SFTP | S3 / R2 | SMB | WebDAV | FTP | Docker | Drive | Other | SSH |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Local folder / mounted disk | I | I | I | I | G | G | I | I | G | I |
| SFTP server over SSH | I | **I** | I | I | G | G | I | I | G | — |
| Amazon S3 / Cloudflare R2 | I | I | I | I | G | G | I | I | G | — |
| SMB share | I | I | I | I | G | G | I | I | G | — |
| WebDAV server | G | G | G | G | G | G | G | I | G | — |
| FTP server | G | G | G | G | G | G | G | I | G | — |
| Running Docker container | I | I | I | I | G | G | I | I | G | — |
| Google Drive | I | I | I | I | G | G | I | I | G | — |
| Other configured rclone remote | G | G | G | G | G | G | G | I | G | — |
| Android USB (`adb://`) or KDE Connect source | I | — | — | — | — | — | — | — | — | — |
| `ssh://` rsync source | — | — | — | — | — | — | — | — | — | — |

Quick Share uses the separate `erawan phone receive` command and writes only to a local destination; it is not a configured backup source. USB and KDE Connect phone sources also require local destinations.

The general backup runner combines local, remote, and Docker source adapters with the rclone destination route. The rsync destination branches into its own runner, which explicitly requires a Python `Path` source. See [source selection](../../bin/remote_source.py), [backup validation and dispatch](../../bin/backup.py), [remote destination validation](../../bin/locations.py), and [rsync restrictions](../../bin/rsync_transport.py).

### Conditions that the table alone cannot express

| Endpoint or feature | Actual condition |
| --- | --- |
| Local source | A readable directory; mounted drives and mounted shares are local paths to Erawan. |
| Local backup destination | An absolute dedicated path below a writable mounted filesystem. System-disk folders require `--allow-root-dest`; mount roots remain refused. Source, destination, state and exclusion paths must remain separate. |
| SFTP | Configure both servers as rclone SFTP remotes. `server:/srv/photos` is an absolute server path; `server:photos` is relative to the account home. This does not require the rsync transport. |
| S3 / R2 destination | `REMOTE:BUCKET/DEDICATED-PREFIX`; a bucket root is refused. Other S3-compatible providers take the generic rclone route; they do not inherit AWS/R2-specific consolidation guarantees. |
| SMB destination | `REMOTE:SHARE/DEDICATED-DIRECTORY`; a share root is refused. A mounted SMB share instead takes the local filesystem route. |
| WebDAV / FTP | Generic remote paths with a dedicated destination directory. FTP explicitly refuses hash-only verification; content verification reads the bytes back. |
| Docker | `docker://CONTAINER/absolute/path` uses the running container's filesystem through the host's `/proc/PID/root`. The filesystem must be accessible to this process. This is not a general remote-Docker-host transport. Container identity and restart checks apply; destination `/` is refused. |
| Google Drive source | Read-only setup and ordinary-file backup verified live. Shortcuts are skipped; ambiguous names and Google documents have explicit backup omission/export rules. Exports are checked for presence, not verified content. The original own-client source-wizard walkthrough was not rerun live after reconnect; destination wizard and Drive directory-root checks have separate recorded verification. |
| Google Drive destination | Dedicated My Drive folders are supported and verified live: folder-ID binding, quota preflight, duplicate pause, default trash and MD5 verification. Shared-drive destinations remain unmeasured and unsupported as a dedicated route. |
| Other rclone backends | A configured backend may pass generic validation; permissions, listings, copy, readback, and fidelity behavior still need checking. Do not list untested providers as established capabilities. |
| Remote-source fidelity | The saved remote inventory does not establish original filesystem attributes. The fidelity preflight reports this inherent limitation without pausing for it. Destination round-trip losses or errors have separate pause/refusal rules. Content verification is a separate check. |
| Source removal | Backup jobs with remote or Docker sources refuse source deletion. Local-source deletion needs full-content verification; rsync backup refuses it altogether. |
| Same endpoint | Same-remote overlapping paths and overlapping paths in the same container are rejected. Distinct remote names are not proof of distinct storage: aliases need care. |

The local destination restriction was another omission in the earlier copy: “local folders” is accurate for sources, but too broad for backup destinations. These details come from [backup mount and overlap checks](../../bin/backup.py), [Docker access](../../bin/docker_endpoint.py), [fidelity inspection](../../bin/fidelity.py), and the [Drive source](../plans/2026-11-12-google-drive-source.md) and [destination](../plans/2026-11-12-google-drive-destination.md) plans.

## The three workflows have different endpoint coverage

| Location | Back up from | Back up to | Compare roots | Consolidation FROM → local KEEP | Consolidation KEEP with apply | Duplicate scan / apply |
| --- | --- | --- | --- | --- | --- | --- |
| Local folders / mounted filesystems | Yes | Mounted destination or system-disk opt-in | Yes | Yes | Yes; backup's mount rule does not apply here | Yes; linking has filesystem and identity restrictions |
| SFTP / SMB / WebDAV / FTP | Generic remote source | Generic remote destination | Generic remote inventory + complete content hashing | Ordinary files through remote reads | No; conditional publication unavailable | No |
| AWS S3 / Cloudflare R2 | Yes | Dedicated prefix | Yes | Ordinary files through remote reads | Conditional file creation, up to 5 GB per file; existing nonempty KEEP prefix | No |
| Running Docker container | Yes | Yes | Yes | Supported local-KEEP path, with container guards | No; atomic no-clobber creation unavailable | No |
| Google Drive | Yes; source omission rules apply | Dedicated My Drive folder | Ordinary files; skips shortcuts, refuses roots containing Google documents or repeated names | Yes for ordinary files; no Drive FROM removal | No | No |
| Other rclone remote | Generic; validate backend | Generic; validate backend | Generic; validate backend | Generic ordinary-file reads; validate backend | No unless explicitly supported by conditional-store implementation | No |
| `ssh://` rsync endpoint | No | Local source only | No dedicated route | No dedicated route | No | No |

Consolidation to S3/R2 excludes Docker sources, symlinks, empty directories, and special files. Removing FROM content is a further capability, not implied by copying: local FROM → local KEEP has a reviewed removal path; versioned AWS S3 FROM has a guarded version-specific removal path. R2 and other remote FROM removal, Docker FROM removal, and local FROM removal into object-store KEEP are blocked. See [comparison inventory](../../bin/folder_overlap.py), [consolidation implementation](../../bin/folder_merge.py), [conditional object-store operations](../../bin/s3_conditional.py), and [local-only duplicate validation](../../bin/duplicates.py).

## SFTP versus rsync over SSH

| Question | Configured SFTP remotes | `ssh://` rsync destination |
| --- | --- | --- |
| Remote server A → remote server B? | Yes, through the rclone backup route | No; source must be local |
| Example source / destination | `server-a:/srv/photos` → `server-b:/srv/backups/photos` | `/data/photos` → `ssh://user@server/srv/backups/photos` |
| Transport tools | rclone and configured SFTP access | SSH and rsync; pinned host identity |
| Verification | Auto uses content readback for remote sources; explicit modes available | Checksum verification required |
| Quarantine / daily cap | General rclone facilities, subject to backend checks | Refused |
| Run windows | Soft or hard ending | Hard ending required |
| Parallel transfer controls | rclone transfers/checkers | One rsync process; those controls refused |
| Prune budgets / source deletion | Route-specific controls; no remote-source deletion | Both refused |

For server A → server B, start with `erawan backup plan server-a:/srv/photos server-b:/srv/backups/photos`. Then review the fidelity findings before running. “Remote → remote” describes endpoint selection; it does not promise an offloaded transfer that bypasses the machine running Erawan.

## What the earlier one-sheet and landing mockups missed

| Omission or misleading wording | Required correction |
| --- | --- |
| SFTP hidden under “network storage” and in a small footnote | Name **SFTP servers (over SSH)** in both columns. |
| SSH shown only as a destination | Distinguish bidirectional SFTP endpoints from local-source-only rsync mode. |
| SMB, WebDAV, FTP hidden in a footnote | Name all three in the main endpoint list. |
| Source column used generic cloud wording | Name Amazon S3 and Cloudflare R2 as sources as well as destinations. |
| “Local disks” lacked its destination constraint | Say “mounted disks / USB drives / mounted shares”; document mount checks and the system-disk opt-in. |
| Docker sounded like any container anywhere | Explain running containers accessible through this Linux host, with guarded identity. |
| Drive described only as “in development” | Describe implemented source and My Drive destination support, with their different limits. |
| One connectivity list seemed to apply to all three selling points | Give backup, consolidation, and duplicates separate capability descriptions. |
| “Verified” could imply all filesystem metadata or Google exports | Distinguish content checks, metadata fidelity, and export-presence checks. |
| Generic rclone acceptance sounded like per-provider verification | Separate implementation paths from live-test evidence. |

## Evidence and remaining investigation

| Evidence | What it establishes | What it does not establish |
| --- | --- | --- |
| [Generic backend tests](../../tests/test_remote_backends.py) | Remote → remote plan, run, resume, endpoint binding, size-policy behavior using local rclone aliases | Actual SFTP server A → independent SFTP server B |
| [Opt-in SFTP test](../../tests/test_sftp_live.py) | Test covers local → SFTP and SFTP → local with content readback | A two-server SFTP pairing; not run live in this audit |
| [Docker tests](../../tests/test_docker_endpoint.py) | Path, identity, restart-related bindings, wizard destination and source parsing | Every Docker ↔ remote pairing |
| [Rsync tests](../../tests/test_rsync_transport.py) | Path validation, exact pruning, checksum-difference reporting | Every SSH host/platform combination |
| [Drive source verification](../plans/2026-11-12-google-drive-source.md) and [destination verification](../plans/2026-11-12-google-drive-destination.md) | Real-file backup, shortcut omission, source/destination binding, destination wizard, Drive compare and Drive FROM → local KEEP | Every endpoint pairing, independently authorized app isolation, shared-drive destinations, or verified export content |
| [Opt-in S3 test](../../tests/test_s3_live.py) | Live-test harness for AWS S3 quarantine | Exhaustive S3/R2 source × destination coverage |
| README's prior SMB/Docker fixture report | Earlier disposable-fixture content verification was recorded | Fresh live results from this investigation |

No live backend was contacted for the original audit or this documentation refresh; later opt-in results are linked separately. Original 2026-11-12 focused local validation: **71 tests passed, plus 19 subtests**, in 45.93 seconds: `test_remote_backends.py`, `test_docker_endpoint.py`, `test_rsync_transport.py`, and `test_drive_source.py`. This is not a full-suite validation.

- [x] Inspect source adapters, destination dispatch, restrictions, and existing tests.
- [x] Separate backup connectivity from comparison, consolidation, and duplicate operations.
- [ ] Exercise SFTP server A → independent SFTP server B with disposable fixtures.
- [ ] Establish explicit WebDAV and FTP integration evidence.
- [ ] Verify representative cross-backend pairs, including Docker ↔ remote.
- [x] Replace the original broad Drive verification deferral with the dated source, destination and directory-root results above; retain the specific unrun source-wizard limit.
- [x] Implement and verify dedicated My Drive destinations (2026-11-13–14).
- [ ] Audit alias overlap detection across differently named remotes pointing at the same storage.
- [x] Reconcile public connectivity copy and A4 with supported routes (2026-12-05; site plan `2026-12-05-erawan-connectivity.md` in the indri.studio repository).
