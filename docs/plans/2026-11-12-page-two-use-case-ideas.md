# Erawan page two: 60 examples and use-case ideas

12 November 2026 · Planning for Will · 20 ideas per workflow

Page two needs more situations readers recognize themselves in. Build the next revision around concrete jobs: a laptop being replaced, photos scattered across drives, a server archive needing a second home, or downloads consuming space. Use the wizard and gradient watch view to show how those jobs feel to perform.

This is a selection bank, not a proposal to fit all 60 examples onto one A4 page. The recommended first cut is **four short examples per workflow**, with one richer visual example for each. The complete bank can later feed the landing page, Quick Start, and longer guides.

Use the [endpoint capability investigation](../investigations/2026-11-12-endpoint-capabilities.md) and [user guide](../user-guide.md) as the implementation references. The [current two-page PDF](../one-sheet/erawan-a4.pdf) is the starting layout. Stars mark the proposed page-two shortlist, not a technical support rating.

## 1. Back up & watch — 20 ideas

The promise: **give selected files another home, see the transfer happening, and inspect its verification result.** Vary both the reader's reason and the endpoint; avoid presenting twenty interchangeable “folder A to folder B” examples.

| ID | Situation / possible headline | Concrete example and useful outcome | Visual treatment or qualification |
| --- | --- | --- | --- |
| B01 ★ | **Give your photos a second home.** | Copy a laptop's photo folders to a dedicated directory on a mounted USB disk before a trip. Watch files and bytes progress, then check completion. | Laptop → USB; a small file finishes while a large RAW file continues. |
| B02 | **Keep the originals from a shoot.** | Copy a mounted memory card's media into a dedicated directory on a mounted archive disk. Verify copied content before deciding what to do with the card. | Card → archive; pair a tiny JPEG with a large video to explain two progress bars. |
| B03 | **Archive a finished client project.** | Copy a completed design or video project to an R2 prefix while excluding reviewed caches and generated previews. | Project tree with included originals and excluded cache; no automatic application-aware selection. |
| B04 ★ | **See the overnight upload moving.** | Send a large local video collection to Amazon S3 with a run window and a chosen bandwidth limit. Reopen the watcher to see copying, waiting, or verification. | Night window + gradient bars; run windows control a started job, not a recurring launch scheduler. |
| B05 | **Make a second copy of the NAS.** | Read an SMB share through a configured remote and copy selected folders to another server or object-storage prefix. | NAS → second endpoint; use separate storage, not an alias of the same share. |
| B06 ★ | **Back up one server to another.** | Use server A's SFTP directory as the source and server B's SFTP backup directory as the destination. Watch the job from the machine running Erawan. | SFTP A → Erawan → SFTP B. Do not imply server-side offload or use the local-source-only rsync syntax. |
| B07 | **Bring a cloud archive home.** | Copy an S3 or R2 prefix to a dedicated folder on a mounted local archive disk. Inspect the verified local copy. | Cloud → disk; illustrates that cloud storage can be the source. |
| B08 | **Copy an archive between cloud providers.** | Read selected ordinary files from an S3 prefix and write them to an R2 prefix, then verify. | S3 → R2; describes files, not migration of bucket policies, permissions, versions, or lifecycle rules. |
| B09 | **Keep a copy of a website's files.** | Read a site's static files and completed exports over SFTP into a mounted backup disk. | Site files → disk; database contents require a separate completed database export. |
| B10 | **Take a second copy before a workstation reinstall.** | Copy selected documents and project folders to a mounted external disk, with reviewed exclusions and fidelity findings. | “Selected folders → verified copy”; do not imply a bootable system image or complete OS restore. |
| B11 | **Keep stable files from a running container.** | Copy a container's static asset directory or completed export folder to a mounted disk or configured remote. | Container → archive; only host-accessible running containers, not a live database snapshot. |
| B12 | **Use a Linux backup peer.** | Copy a local research or project folder to a Linux server with the separate rsync-over-SSH mode and checksum verification. | Local folder → pinned SSH peer; keep its option restrictions distinct from SFTP. |
| B13 | **Let a large backup coexist with daily work.** | Use a bandwidth limit while copying a local archive to remote storage; watch actual throughput and active files. | Transfer-rate history alongside a chosen limit; no guaranteed completion time. |
| B14 | **Send a large archive over several days.** | Use the rclone route's daily cap to spread a copy across days; inspect the waiting state and return to its saved job. | Day-by-day allowance and completed bytes; this is not quota avoidance or a billing estimate. |
| B15 ★ | **Resume the job you had to interrupt.** | Restart the same saved backup after stopping it and watch it continue processing the remaining work. | Yesterday's completed files + today's remaining files. Interrupted-file behavior varies by transport; do not promise byte-level resume everywhere. |
| B16 | **Refine the selection while copying.** | Start backing up a project collection, then review and exclude generated folders while the job runs. Watch the eligible selection change. | Folder tree → reviewed exclusion → revised bars; already-copied excluded files are pruned or quarantined under the job's policy. |
| B17 | **Keep replaced copies for a while.** | Enable quarantine on an appropriate rclone destination so replaced and excluded copies are held for the chosen period. | Current destination + dated held copies; quarantine is opt-in, not an immutable snapshot system. |
| B18 | **Export ordinary files from Google Drive.** | Copy downloaded-file types such as PDFs, JPEGs, and ZIPs from a read-only Drive source to a mounted disk. | Drive → disk; check remaining source verification work before promoting. Google document exports have different verification semantics. |
| B19 | **Keep a local copy of a WebDAV collection.** | Copy ordinary files from a configured WebDAV remote to a mounted archive directory. | WebDAV → disk; generic route, with backend-specific live evidence still needed. |
| B20 | **Archive files from an older FTP service.** | Copy an FTP directory to a mounted local archive and choose content readback verification. | FTP → disk → readback check; FTP has no hash-only verification, and live integration evidence is still needed. |

For all local backup destinations, use a dedicated directory below a non-root mount. Remote-source metadata fidelity needs review; copied content verification does not establish a complete filesystem clone. Use B18–B20 in the long-form idea bank until their verification qualifications are resolved or clearly explained.

## 2. Compare & consolidate — 20 ideas

The promise: **understand what selected collections share, choose one KEEP location, and bring in the files it lacks.** Some strong examples are read-only comparison jobs; they need not all end in applying a merge or deleting a source.

| ID | Situation / possible headline | Concrete example and useful outcome | Visual treatment or qualification |
| --- | --- | --- | --- |
| C01 ★ | **Bring the old laptop into the new archive.** | Compare a copied or mounted old-laptop Documents folder with a local KEEP archive. Review missing files and conflicts before adding the missing content. | Old laptop folder + current archive → KEEP; application settings and mail databases are separate concerns. |
| C02 ★ | **Gather photos scattered across drives.** | Select photo collections from several mounted disks and one local KEEP archive. See overlap, review gaps, and consolidate missing files. | Three drives converge on KEEP, with shared versus missing files colored differently. |
| C03 | **Combine trip folders from two computers.** | Compare two imported trip folders with an existing local travel archive and add their missing files. | Two trip folders → one archive; no automatic date-based reorganization or similar-photo detection. |
| C04 | **Reconcile a working folder with an older export.** | Compare a project's current directory with a dated exported copy. Inspect identical content, missing files, and same-path conflicts. | Shared / missing / conflict lanes; this is file comparison, not a source-code three-way merge. |
| C05 ★ | **Find what the last copy missed.** | Compare an original directory with a destination left by an interrupted manual copy. Choose the destination as local KEEP and review missing content. | Partial destination → complete selected collection; matching paths with differing bytes remain conflicts. |
| C06 | **Fold recovered files into a known-good collection.** | Compare files already recovered by another tool with a local KEEP folder. Add missing content and inspect conflicts. | Recovered folder → KEEP; Erawan is not the deleted-file recovery tool. |
| C07 | **Retire a disk after accounting for its files.** | Review a mounted disk's selected folders against a local archive, then consolidate missing content. Use the report to decide whether retirement is appropriate. | Coverage map before and after; do not imply automatic disk erasure or mount-root deletion. |
| C08 | **Collect a handoff from several contributors.** | Bring ordinary files from locally staged handoff folders into a project KEEP directory. Review naming conflicts and decide which copies belong. | Contributor A / B / C → KEEP; no collaborative document merge or automatic “latest version” winner. |
| C09 | **Recognize matching files despite renamed paths.** | Compare an older folder layout with a reorganized collection and inspect matches by complete content hashes. | `old/IMG_0421.jpg` ↔ `travel/beach.jpg`; comparison discovers content overlap, not an automatic rename plan. |
| C10 | **Choose the better starting archive.** | Compare candidate archive folders before choosing KEEP. Use verified overlap and gaps to estimate how much consolidation each needs. | Two candidate KEEP choices with shared/missing bytes; the reader chooses, not a quality score. |
| C11 | **Review a server export before bringing it home.** | Compare an SFTP export directory with a local KEEP archive; consolidate ordinary files missing locally. | SFTP FROM → local KEEP; generic remote reads, with metadata limitations explained in the guide. |
| C12 | **Gather NAS files into a local collection.** | Use an SMB directory as FROM and an existing local folder as KEEP to review and copy missing ordinary files. | NAS FROM → local KEEP; do not reverse this into a promise of applying to an SMB KEEP. |
| C13 | **Consolidate old cloud exports locally.** | Compare selected S3/R2 export prefixes with a local KEEP collection and bring home missing ordinary files. | Several export prefixes → local KEEP; no promise to collect all historical object versions. |
| C14 | **Add missing files to an S3 archive.** | Review local or supported remote FROM folders against an existing nonempty AWS S3 KEEP prefix; conditionally create missing ordinary files. | Existing S3 KEEP + missing objects; conditional-create rules and the 5 GB per-file ceiling apply. |
| C15 | **Add missing files to an R2 archive.** | Consolidate ordinary files into an existing nonempty Cloudflare R2 KEEP prefix after reviewing the plan. | R2 KEEP with “already present” / “create” / “conflict”; not arbitrary remote KEEP support. |
| C16 ★ | **Keep both versions when names collide.** | Two selected folders contain `proposal.pdf` with different bytes. Review a resolution assigning a fresh path to one copy before applying. | `proposal.pdf` + `proposal-client-b.pdf`; no silent overwrite and no inference about which version is better. |
| C17 | **Gather stable exports from containers.** | Compare completed output directories in accessible running containers with a local KEEP folder, then copy missing files. | Container FROM → local KEEP; no Docker KEEP apply or automatic container-source removal. |
| C18 | **Audit a vendor's redelivery.** | Compare two staged delivery folders to identify repeated content, additions, and conflicting paths before accepting or consolidating them. | Delivery 1 ↔ delivery 2; confirms file relationships, not vendor completeness or business correctness. |
| C19 | **Reconcile audio session folders.** | Compare old session exports and copied sample folders with a local KEEP collection, then review missing files and path conflicts. | Shared samples + missing stems → KEEP; no DAW dependency analysis or sound similarity matching. |
| C20 | **Document what the consolidation actually did.** | Generate an HTML or JSON report from the apply journal to review copied, retained, blocked, or unfinished work. | Plan → apply → outcome report; the report is useful even if some conflicts remain. |

Use local KEEP in the general-reader examples. S3/R2 KEEP is a more advanced option: conditional ordinary-file creation, files up to 5 GB, and no Docker sources, symlinks, or empty-directory preservation on that route. Source removal is a separate reviewed operation with narrower support than copying.

## 3. Find repeated files — 20 ideas

The promise: **find identical bytes even under different names, see where repeated content occupies space, and review what to retain.** These examples use selected local roots, including explicitly selected mounted disks. Similar-looking photos, transcoded media, and edited documents are not necessarily identical files.

| ID | Situation / possible headline | Concrete example and useful outcome | Visual treatment or qualification |
| --- | --- | --- | --- |
| D01 ★ | **Clean up repeated camera imports.** | Scan local import folders and the photo collection to find identical originals copied more than once. Review the retained copy before deleting extras. | `IMG_0421.jpg` and `beach.jpg` in one full-hash group; no perceptual matching. |
| D02 ★ | **Stop downloading the same large file twice.** | Find identical installers, ZIPs, or disk images across Downloads folders, including renamed copies. | `installer.iso` / `installer (1).iso` → one reviewed keeper. |
| D03 ★ | **Find repeats across old backup folders.** | Scan selected, non-overlapping local backup directories for identical files at any relative path. Inspect where the reclaimable logical bytes accumulate. | Reclaimable-byte map by backup folder; avoid deleting independent backups that the reader still intends to keep. |
| D04 ★ | **Share identical development files while keeping their paths.** | Inspect repeated content across local worktrees and eligible stores, then review hard-link actions for compatible copies. | Several paths → shared content; links require one filesystem and matching attributes, and linked files become read-only. |
| D05 | **Find the same video under several names.** | Scan local media and import folders for byte-identical large video files. Pick the preferred path before reviewing removal. | Three filenames → same complete hash; edited or re-encoded videos are separate content. |
| D06 | **Uncover repeated audio samples.** | Scan local sample packs and project export folders for identical sample files. Review their locations before choosing a keeper or eligible linking. | Same waveform file in several folders; matching audio after transcoding is out of scope. |
| D07 | **Inspect copied design assets.** | Find repeated image, font, or texture files in locally staged project collections. Review whether extra paths are still needed before acting. | One texture copied into several projects; byte identity does not prove the paths are dispensable. |
| D08 | **Find duplicate email attachments you already saved.** | Scan exported local attachment folders for repeated PDFs and images saved from different messages. | Different attachment names → same content group; no connection to a mailbox or message parser. |
| D09 | **Spot repeated receipts and document scans.** | Scan selected local document folders for exact duplicate PDFs or scans and inspect which folder should retain them. | Repeated receipt PDF → chosen keeper; lower the minimum file size for small documents. |
| D10 | **Find overlap between phone exports.** | Compare bytes across several local camera-roll export folders to identify files copied in more than one export. | Export dates as folders, repeated originals grouped; do not promise HEIC/JPEG equivalence. |
| D11 | **Check a staged archive before sending it off-site.** | Scan a local staging directory for unnecessary repeated files before running a separate backup job. | Duplicate review → smaller reviewed selection → backup; duplicate scanning itself does not upload. |
| D12 | **Inspect redundant extracted downloads.** | Scan extracted release folders and Downloads for identical ordinary files that have been unpacked repeatedly. | Two extracted trees → repeated contents; ZIP archives are whole files, not browsed internally. |
| D13 | **Find repeated training or research data files.** | Scan local dataset export directories for byte-identical files copied across experiment folders. Review storage opportunities. | Dataset tile map and a large duplicate group; not row-level dataset deduplication or semantic record matching. |
| D14 | **Track down copied model weights.** | Scan selected local model directories for identical large weight files under different project names. | One large content group spanning several directories; inspect compatibility before choosing links. |
| D15 | **Prioritize the largest easy wins.** | Set a high minimum file size and inspect the largest duplicate groups first, instead of starting with thousands of tiny files. | Large-file funnel → top groups → review; a changed threshold needs another scan. |
| D16 | **See which directory holds the repeated bytes.** | Use the directory tree and proportional map to identify where eligible duplicate content is concentrated. | Gradient map → drill into a large tile; logical reclaimable bytes are not a guaranteed free-space result. |
| D17 | **Keep the organized copy.** | Set a preferred local archive prefix or choose a keeper for a group, then inspect the updated reclaimable totals. | “Downloads copy” versus “organized archive copy”; preferred location is a user choice, not a content-quality judgment. |
| D18 | **Compare copies on two mounted disks.** | Name both disks' selected folders as scan roots and review exact duplicates across them. Choose any deletion separately. | Disk A + disk B → reviewed groups; hard links cannot cross filesystems, and intentionally separate backup copies may need retaining. |
| D19 | **Distinguish already-shared paths from extra copies.** | Scan a collection containing existing hard links. Inspect aliases without counting them as separate reclaimable file copies. | Two paths / one inode versus two independent inodes; useful for understanding why totals differ from a filename count. |
| D20 | **Try a reviewed cleanup with a recorded way back.** | Save marked groups, inspect a dry run, and apply eligible links or deletions with a journal. Use the recorded undo route if the choice needs reversing. | Review → dry run → apply → journal → undo; undo needs surviving verified content and sufficient free space. |

Duplicate scans default to a 1 MiB minimum file size. Small-document examples need a lower threshold. Direct rclone remote roots and Docker roots are unsupported. Container runtime storage refuses link/delete actions; Git-tracked files and Git object stores refuse deletion. Linking has stricter filesystem and attribute rules than deletion. These constraints belong in the guide beside any actionable example.

## Proposed page-two selection

Lead with recognizable situations, not feature names repeated as prose. Keep the three established section titles, but give each four compact examples and a small outcome illustration.

| Section | Proposed four examples | One richer illustrated example | Why this mix |
| --- | --- | --- | --- |
| Back up & watch | B01 photos → USB; B04 overnight upload; B06 SFTP → SFTP; B15 interrupted-job resume | SFTP server A → Erawan's gradient watch view → SFTP server B | Covers everyday use, cloud scale, two remote endpoints, and progress over time. |
| Compare & consolidate | C01 old laptop; C02 scattered photo drives; C05 incomplete copy; C16 conflicting filenames | Two FROM folders + one KEEP, with a missing file and a reviewed keep-both conflict | Explains what consolidation adds beyond copying, including an actual decision. |
| Find repeated files | D01 repeated imports; D02 repeated downloads; D03 old backup folders; D04 repeated development files | Three paths with one full hash; choose keeper, then link/delete review | Covers common clutter, large files, collections, and Will's development-worktree use case. |

A less technical audience could swap D04 for D17 (keep the organized copy). A developer-focused version could promote B11, C17, and D14. These are alternate editorial selections, not additional use cases beyond the 60 above.

## A4 page-two layout mockup

Use a compact masthead and three horizontal example bands. Each band has four short, stacked situations on the left and a concrete result diagram on the right. Reserve the bottom for the wizard and watch views. Keep the terminal excerpt tight enough to read; the full screenshot already has space on page one.

```text
┌──────────────────────────────────────────────────────────────┐
│ Erawan in practice                                           │
│ VISUAL               VERIFIED               VERSATILE        │
│ Choose and watch.    Check the content.     Pick your job.   │
├────────────────────────────────┬─────────────────────────────┤
│ BACK UP & WATCH                │ SFTP A → Erawan → SFTP B     │
│ Photos to a mounted USB disk   │ [paths  ▰▰▰▰▰▱▱]            │
│ A large overnight upload       │ [bytes  ▰▰▰▰▱▱▱]            │
│ One SFTP server to another     │ Copying → verification      │
│ Resume an interrupted job      │                             │
├────────────────────────────────┼─────────────────────────────┤
│ COMPARE & CONSOLIDATE          │ Laptop ──┐                  │
│ Bring in an old laptop         │ USB ─────┴→ KEEP            │
│ Gather scattered collections   │ + missing file              │
│ Complete a partial copy        │ ? conflict → reviewed name  │
│ Keep both conflicting versions │                             │
├────────────────────────────────┼─────────────────────────────┤
│ FIND REPEATED FILES            │ Three paths / same hash     │
│ Repeated camera imports        │ ★ choose keeper             │
│ Downloads saved twice          │ Review link / delete        │
│ Repeats in old backup folders  │ → dry run → apply           │
│ Copies across worktrees        │                             │
├────────────────────────────────┴─────────────────────────────┤
│ [Wizard menu capture]           [Gradient watch excerpt]     │
│ Select task, locations, options. Follow copy and verification.│
│ Backup/consolidation: review the printed plan and commands.  │
│ Duplicates: scan, inspect groups, then review any changes.    │
└──────────────────────────────────────────────────────────────┘
```

Target roughly 10–11 mm for the masthead, 14–16 mm for the three promises, 36–40 mm per example band, and 60–65 mm for the wizard/watch area. Leave room for the footer and page margins. Treat these as layout targets; inspect the rebuilt PDF at A4 size before accepting the design. If twelve examples make the screenshots unreadable, use three per workflow on paper and preserve the fourth as a caption or landing-page example.

## How the examples lead into the interface

```mermaid
flowchart TD
    A[Recognize a job in the examples] --> B{Choose a wizard task}
    B -->|Back up| C[Choose source, destination, and options]
    C --> D[Review backup plan and printed run command]
    D --> E[Start job, then open watch]
    E --> F[Inspect copy and verification result]
    B -->|Compare and consolidate| G[Choose roots and KEEP]
    G --> H[Review missing files and resolve conflicts]
    H --> I[Run reviewed apply command]
    I --> J[Inspect verified retained content and outcome report]
    B -->|Find repeated files| K[Choose local roots and minimum size]
    K --> L[Scan and review full-hash groups]
    L --> M[Choose keeper and optional actions]
    M --> N[Save review, dry run, then apply if wanted]
```

The examples must make the reader's decision visible: choosing a destination, picking KEEP, resolving a conflicting path, or retaining a particular duplicate. A before/after picture needs that review state, not just an arrow implying everything happens automatically.

## Making the three promises earn their space

| Promise | Show it | Suggested short copy |
| --- | --- | --- |
| Visual | Current wizard menu, gradient progress, and one comparison/duplicate result diagram | “Choose the job. See the work.” |
| Verified | Copy followed by its verification result; full-content comparison; full-hash duplicate groups | “See which copies and matches were checked.” |
| Versatile | Several recognizable situations across the three workflows, plus the page-one endpoint matrix | “Back up a server. Gather an archive. Find repeated files.” |

Use consistent typography for endpoint names. SFTP deserves explicit placement, not a special bold weight. The page-one source/destination matrix carries the connectivity detail; page two should spend its space on reasons to use the product.

## Next editorial pass

- [x] Collect 20 backup/watch ideas.
- [x] Collect 20 comparison/consolidation ideas.
- [x] Collect 20 repeated-file ideas.
- [x] Check the ideas against documented workflow and endpoint restrictions.
- [x] Propose a shortlist, A4 mockup, and decision flow.
- [ ] Review the shortlist with Will and select the intended audience balance.
- [ ] Write final compact captions for the selected examples.
- [ ] Build page-two diagrams using fictional files and labelled demo data.
- [ ] Rebuild the two-page PDF and inspect text, screenshots, and page boundaries.
- [ ] Reuse suitable longer examples in the landing-page plan and Quick Start.
