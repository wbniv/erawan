---
title: "Erawan landing page: recognizable jobs, visible results"
date: 2026-11-12
status: Superseded on the live page by the v2 plan on 12 November 2026 (indri.studio v0.1.290); this plan records v1 as published
---

# Erawan landing page

**Current status (2026-12-07):** the page is published on indri.studio, with the v6 demos. The 2026-12-05 update put Backup connectivity second, Start in the wizard third, and examples below both; the two-page A4 was updated too. The repository has been public under MIT since 2026-12-05. The sections below record the original v1 design and launch decisions, not outstanding implementation work.

Build a compact HTML landing page that introduces Erawan through recognizable jobs: back up a server, gather a scattered archive, and find repeated files. Show the colourful gradient interface immediately, then give all three workflows substantial examples and their own visuals. Lead visitors to the appropriate Quick Start section. This original plan covered design and local mockups; implementation, hosting and publication subsequently shipped.

## Accepted design review — 12 November 2026

Will agreed to revise the hierarchy and example content before further decorative graphics. Keep the plain Erawan wordmark, dark terminal panels, and gradient accents on the indri.studio surface (see the revision below). Bring all three workflows directly below the hero; replace small full-terminal images with readable excerpts; replace repeated endpoint lists with the source/destination matrix. Give consolidation and duplicate review their own demonstrations. Move procedural detail after the visitor has seen relevant uses.

**Page order: hero + gradient excerpt → three workflows with examples → backup endpoint matrix → wizard demonstration → verification explanation → setup and guides.**

## Revision — 12 November 2026, after first publication

Will reviewed the live page at [indri.studio/apps/erawan/](https://indri.studio/apps/erawan/) and asked for three changes:

1. **Background matches the rest of the site.** The page uses the indri.studio surface (warm grey `#3d3833`, text `#f5f0e8`, secondary text `#c8c0b8`, accent `#b8ef00`, card surface `#4a4641`) taken from the site's tokens, not its own pale theme. Terminal panels stay darkest (`#0a0908`) so the real gradient bars keep their contrast. The product's blue, green and purple gradients remain the workflow accents. This replaces the earlier "pale background" direction everywhere in this plan.
2. **Capability cells are livelier than "Yes".** See the matrix section below.
3. **Source is a link with the GitHub mark**, in the header and footer, pointing at the repository even while it is private. Will accepted that visitors without access will see GitHub's not-found page until the repository is public. The earlier "private preview must explain restricted access" requirement is withdrawn.

The [60-example idea bank](2026-11-12-page-two-use-case-ideas.md) supplies the situations below. Its proposed A4 layout remains a separate design; this page uses the same examples in a responsive web layout.

## Identity without a finished logo

Use **Erawan** as ordinary, well-set text. Capitalize the product name in prose and headings; use lowercase `erawan` for the command, directory, and repository. Use the actual interface’s blue-to-cyan, amber-to-green, and purple-to-cyan gradients as visual accents. A dark terminal panel on the indri.studio surface gives the product a recognizable appearance now. Keep text outside screenshots so the message remains readable and accessible.

The current gradient assets come from the actual rendering code with labelled demo data. Present them as examples, never as evidence of transfer speed or a particular successful backup. Add a visible “Demo data” caption and meaningful alt text. Retain their native SVG sharpness. Reserve movement for an optional later demonstration; the first version uses static frames, and any later animation must offer pause and reduced-motion behavior.

| Identity asset | First page version | Later work |
| --- | --- | --- |
| Logo / wordmark | Plain “Erawan” text in the page font | Explore a distinctive mark and lettering; test small and monochrome |
| App icon / favicon | Omit a custom brand icon until one is selected | Produce recognizable small-size variants and SVG/PNG exports |
| Mascot | No placeholder character needed | Explore Erawan’s three-headed-elephant association with Will; no design is chosen |
| Product graphics | Existing gradient copy, verification, and size-map visuals | Capture richer real workflows as they stabilize |
| Social preview | Text name + a large crop of the gradient bars | Update when the identity is approved |

Logo, icon, and mascot are a related design task, not prerequisites for drafting the page. The mascot has been added to TODO. Do not treat any old elephant or flamingo study as approved artwork.

## Proposed page and copy

1. **Header:** text wordmark, Workflows, Quick Start, and Source links. Keep navigation spacing explicit. **Source** is the GitHub mark plus the word, linking to `https://github.com/wbniv/erawan` (accepted: the repository is currently private).
2. **Hero:** “See your files move. Know what was verified.” Supporting line: **“A visual terminal tool for backing up files, consolidating folders, and finding duplicates.”** Primary action: **Read Quick Start**. Secondary action: **Explore workflows**, an on-page anchor. Show a tight excerpt of the real gradient watch view, including paths, bytes, and active transfers. Put Linux/development status beside the actions and a short demo-data caption beside the image.
3. **Three workflows:** immediately beneath the hero, introduce Back up & watch, Compare & consolidate, and Find repeated files with equal prominence. Each gets a concrete outcome, three recognizable examples, its own visual, and a link to the matching guide section. On mobile, a compact three-choice workflow navigation appears before the stacked sections.
4. **Backup connectivity:** show the source/destination matrix below the examples. Explicitly label it backup connectivity; apply the qualifications below. Keep all type names at the same weight. Provide a readable mobile matrix with wrapped names and full-width notes.
5. **Wizard demonstration — Visual:** “Choose your source, destination, and options visually.” Show the current task menu, with a short choose → review → act explanation. The backup and consolidation routes print commands for review; the duplicate route starts a scan and opens its review. Do not imply every wizard route behaves identically.
6. **Verification explanation — Verified:** “Copying finishes. Verification follows.” Show an enlarged excerpt of the actual verification view. Explain the user-visible distinction between files copied and content checked. Link the detailed bar legend and fidelity rules from the guide instead of teaching four colour mappings here. Content verification, filesystem metadata fidelity, and Google document export-presence checks are different claims.
7. **Setup and guides:** current requirements, source-checkout instructions, Quick Start, user guide, and the two-page A4 overview. No packaged download claim before a release exists. Include a concise route into `erawan wizard` once setup is complete.
8. **Footer:** MIT, Source (GitHub mark plus word, same link), user guide, and project links. Remove internal design annotations from the page artwork, including “No logo required for this layout.” Keep mockup/public-preview status in this plan's surrounding prose.

### Examples and review states

| Workflow | Three examples on the landing page | Visual demonstration | Decision and result |
| --- | --- | --- | --- |
| Back up & watch | Photos to mounted USB (B01); a large overnight upload (B04); one SFTP server to another (B06) | SFTP A → Erawan → SFTP B, with the real gradient watch excerpt in the hero | Choose endpoints and options, review the plan, start the copy, inspect verification |
| Compare & consolidate | Bring in an old laptop (C01); gather scattered photo drives (C02); keep both conflicting versions (C16) | FROM has a missing photo and a conflicting proposal; KEEP receives the photo and a reviewed fresh name | Choose KEEP; review missing files; resolve the conflict before apply; verify retained content |
| Find repeated files | Repeated camera imports (D01); downloads saved twice (D02); identical development files (D04) | Three different paths with the same full hash; one keeper is selected; link/delete remains a reviewed choice | Scan selected local roots, choose keeper/actions, save the review, dry run, then apply if wanted |

Use fictional paths and label the consolidation and duplicate illustrations as examples. They are explanatory diagrams, not invented screenshots of a nonexistent UI. Do not promise semantic similarity matching or an automatic newest-file winner. Linking requires compatible files on the same filesystem and makes linked content read-only; introduce that detail in the linked workflow guide. Repeated worktree content remains an example of reviewed eligibility, not permission to delete Git-tracked files.

### Visual · Verified · Versatile

Use the three promises as labels tied to evidence, rather than an isolated slogan strip. **Versatile** introduces the three workflows and their examples; **Visual** introduces the wizard and readable interface excerpts; **Verified** introduces the separate verification stage and full-hash matches. Each promise must be understandable without interpreting colour alone.

### Responsive composition and image treatment

Desktop: headline and watch excerpt side by side, then three equally weighted workflow panels. Each panel contains three short situations and a distinct result diagram; do not reduce consolidation and duplicates to navigation rows. The matrix follows at full width, then alternating wizard and verification sections.

Mobile: a shorter two-line headline at the intended 390 px width, concise supporting copy, primary action, readable watch excerpt, and the three workflow anchors near the opening. Stack the full workflow sections immediately afterward. Do not put the connectivity table or the preview procedure between the hero and those examples. Aim to expose the workflow choices within roughly the first 700 CSS px at the default text size; allow reflow at larger text sizes rather than enforcing a fixed height.

Use compact image excerpts designed for the displayed width. The mockups enlarge actual gradient-bar and wizard-menu fragments, with editorial labels around them; these are annotated details, not a new application screen. The underlying sample values come from the existing demo assets. A full terminal screenshot shrunk into a phone-width image is only an optional detail view. Full-screen enlargement is secondary; the landing page must communicate the useful result without requiring it. Keep the copy and result labels as HTML text in implementation, not text embedded in an image. Use approximately 16 px body copy on mobile, generous tap targets, visible focus, and sufficient text contrast.

Enlargement needs a descriptive trigger, persistent close control, Escape dismissal, and focus return. Support deliberate scrolling for the full screenshot. Keep the first version static; future animation needs pause and reduced-motion behavior. Navigation and essential content must work without JavaScript.

## Backup source/destination matrix

The [endpoint investigation](../investigations/2026-11-12-endpoint-capabilities.md) is the implementation reference; this is a compact summary of backup routes, not an exhaustive tested-pair certification. It matches the revised [A4 overview](../one-sheet/erawan-a4.pdf).

| Endpoint type | From | To | Key detail |
| --- | --- | --- | --- |
| Local folders and mounted disks | Yes | Yes* | Includes mounted USB drives and shares |
| SFTP servers (over SSH) | Yes | Yes | One configured SFTP remote can back up to another |
| Cloudflare R2 and Amazon S3 | Yes | Yes | Destination needs a dedicated prefix inside a bucket |
| SMB, WebDAV, and FTP servers | Yes | Yes | Configured rclone routes; backend evidence varies |
| Running Docker containers | Yes | Yes | Container filesystem must be accessible from this host |
| Google Drive | Yes† | Planned | Read-only source setup; dedicated destination work is separate |
| Other configured rclone remotes | Check | Check | Backend-specific validation needed |
| Linux SSH peer, rsync mode | No | Yes | Requires a local source |

### Capability cells

The From and To cells are status pills, not the words Yes and No. Meaning never depends on colour alone: each pill has a glyph or word, a legend line below the table spells them out, and screen readers get the plain words.

| Value | Appearance | Spoken as |
| --- | --- | --- |
| Yes | Bright green pill with a bold ✓ (the product's blue-to-green accent) | “Yes” |
| Planned | Amber pill reading “Planned” | “Planned” |
| Check | Outlined sky-blue pill reading “? Check” (desktop); “?” on phones | “Check: validate your remote first” |
| No | Muted dash | “No” |

Legend under the table: **✓ supported · Planned = not yet · ? Check = validate your remote first · — not supported**. Footnote marks (`*`, `†`) follow the pill.

*Local destinations must be dedicated directories below a non-root mount. †Drive source is implemented; the investigation records remaining verification work. Confirm current Drive status before public release. Other workflows have different endpoint support: duplicates uses local roots, and consolidation apply supports a narrower set of KEEP destinations.*

SFTP → SFTP uses configured rclone remotes, for example `server-a:/srv/photos` and `server-b:/srv/backups/photos`. The `ssh://` syntax selects the separate rsync destination route. Keep that distinction visible in the matrix, without giving SFTP special typographic emphasis.

On mobile, use a three-column type / From / To table with wrapped type names. Move each key detail into a readable notes area under the table, or use stacked rows that retain those column labels. Do not require horizontal scrolling or shrink type until it fits. The mobile mockup demonstrates the table plus notes option. Google Drive export-presence checks and filesystem fidelity qualifications belong in the relevant guide and verification detail, not a broad “everything verified” claim.

## Desktop mockup

Revised after the accepted design review. This depicts the intended public-release layout; it is a local design artifact, not a deployed page. Screens use labelled demo data, and workflow diagrams use fictional examples.

![Desktop mockup with gradient hero, three equally prominent workflow examples, backup matrix, wizard, verification, and setup.](2026-11-12-erawan-landing-page/desktop.svg)

## Mobile mockup

The preview below shows the opening and the beginning of the workflow examples. Keep this plan's thumbnail compact; the full mobile design includes the matrix, wizard, verification, and setup further down.

[Open the full mobile design](2026-11-12-erawan-landing-page/mobile.svg).

<a href="2026-11-12-erawan-landing-page/mobile.svg"><img src="2026-11-12-erawan-landing-page/mobile-opening.svg" width="180" alt="Mobile opening: concise hero, gradient excerpt, and early workflow choices. Open the linked SVG for the entire design."></a>

## As published — 12 November 2026

> **Superseded.** Will chose the [v2 plan](2026-11-12-erawan-landing-page-visual-plan-v2.md) to replace this page; it went live as indri.studio `v0.1.290`. The captures below show v1 as it stood at `v0.1.288`.

Full-page captures of the live page at [indri.studio/apps/erawan/](https://indri.studio/apps/erawan/), taken after the site-matched palette, capability pills and Source link shipped (indri.studio `v0.1.288`). They include the studio header above the Erawan header. Captured with reduced motion on, so the header logo animation is still.

[![Full-page capture of the published landing page at 1440 px wide: hero with the gradient excerpt, three workflow cards, connectivity matrix with status pills, wizard, verification and call to action.](2026-11-12-erawan-landing-page/live-desktop.png)](2026-11-12-erawan-landing-page/live-desktop.png)

<a href="2026-11-12-erawan-landing-page/live-mobile.png"><img src="2026-11-12-erawan-landing-page/live-mobile.png" width="220" alt="Full-page capture of the published landing page at 390 px wide: the same sections stacked, with the workflow picker near the top and the matrix as three columns with notes under each row."></a>

## Visitor flow and resulting actions

![Visitor flow from recognizable examples into three distinct workflow choices, review states, local actions, and results.](2026-11-12-erawan-landing-page/visitor-flow.svg)

| Choice on page | Review state | Resulting action |
| --- | --- | --- |
| Explore workflows | Visitor recognizes a situation and chooses a task | Jump to the three workflow examples on this page |
| Read Quick Start | Visitor sees requirements and source-checkout status | Open rendered guide; no shell commands run in the browser |
| Backup | Show choose → preview → run → verify | Guide starts with `erawan wizard`, then the printed plan/run commands and `erawan backup watch` |
| Consolidate | Explain KEEP, FROM, conflicts, and source retention | Guide shows `erawan directories compare …` and consolidation preview before `--apply` |
| Find duplicates | Explain scan, keeper choice, and reviewed actions | Guide starts with `erawan directories duplicates …`; any changes follow a saved review and `--dry-run` |
| Enlarge screenshot | Labelled demo, close control, keyboard focus | Open an accessible enlarged image, then return to the same place |
| View source | Always available | Open `https://github.com/wbniv/erawan` (GitHub mark plus “Source”). While the repository is private, visitors without access see GitHub's not-found page; this is accepted |
| Download one-sheet | Clearly labelled A4 PDF | Download the two-page A4 PDF (overview followed by examples and wizard/watch views); the page carries no private-status wording |

## Hosting and publication decision

Prefer a small static page: HTML, CSS, local SVG/PNG assets, and only enough JavaScript for image enlargement. No framework, service account, analytics, or backend is needed for the proposed first version. Keep the future implementation in `site/` with relative asset URLs, so it can be served beneath a repository path or from a later domain.

| Option | Fit | Decision for now |
| --- | --- | --- |
| GitHub Pages | Natural first candidate alongside the source repository | Investigate account eligibility and deployment route at implementation time; not yet selected or configured |
| Existing hosting for indri.studio or biohack.net | Could host a project page if repository hosting is inconvenient | **Selected for the first release: indri.studio**, at `/apps/erawan/`, with a gallery card on `/#apps` and the Quick Start at `/docs/erawan-quick-start/`. Will directed the publication on 12 November 2026 |
| Dedicated domain | Independent project address | Probably later; no domain registration requested |

![Delivery flow from repository inputs through static output and review to the selected host, followed by public launch checks and project listings.](2026-11-12-erawan-landing-page/delivery-flow.svg)

The repository was private at the initial launch and became public under MIT on 2026-12-05. Source links now work without repository membership. GitHub Actions previously could not start because of an account billing/spending-limit message; verify the current account state before choosing a deployment workflow. Do not assume that fixing that message is the only Pages requirement, or that Pages is already enabled.

Build and review locally first. For public launch, review the intended public tree, publish the source as separately authorized, verify the landing-page host, update the one-sheet’s status, and then add Erawan listings to indri.studio and biohack.net using the final public URL. The indri.studio publication was authorized by Will on 12 November 2026 and shipped as indri.studio `v0.1.287`; the source repository became public on 2026-12-05, and a biohack.net listing remains future work. `scripts/sync-erawan-docs.sh` in the indri.studio repository re-snapshots the Quick Start, interface excerpts and A4 overview from this repository.

## Work sequence

### 12 November 2026 — design and review

- [x] Establish plain text branding and gradient UI as the first visual direction.
- [x] Draw desktop and mobile mockups and the visitor-flow diagram.
- [x] Add mascot to the identity TODO and link this plan from the landing-page TODO.
- [x] Review the hierarchy with Will; move workflow examples earlier and replace the endpoint lists with a matrix.
- [x] Revise desktop/mobile mockups and visitor flow around the accepted direction.
- [x] ~~Review the revised examples, copy, and mockups with Will.~~ Reviewed on the live page; the three changes above came out of it.

### After design review — implementation

- [x] ~~Confirm hosting~~ (indri.studio). [ ] Public-repository readiness and actual installation instructions remain open.
- [x] ~~Implement the static page~~ in the indri.studio repository, `src/pages/apps/erawan/index.astro`.
- [ ] Accessible screenshot enlargement. The first version links the excerpts to the Quick Start's full views instead.
- [x] ~~Publish a rendered Quick Start at a stable URL; link the current A4 PDF.~~
- [ ] Publish the user guide (849 lines; the page's guide buttons point at the Quick Start sections for now).
- [ ] Build a social preview from the wordmark and product UI; caption examples accurately.
- [x] ~~Check at 390, 768, and 1440 px; verify keyboard navigation, focus return, contrast, zoom, reduced motion, image loading, anchors, and downloads.~~ Checked 12 November 2026 on the live page with a headless browser:
    - Keyboard: 21 tab stops in a logical order, no traps, every Erawan link shows a 3 px outline on focus, and **Workflows** lands on `#workflows` 80 px from the top. Focus return does not apply yet because screenshot enlargement is not built.
    - Contrast (WCAG AA, 121 text runs on desktop, 123 on phone): every run passes except the ✓ glyph, which the checker could not score against the pill's gradient. Computed by hand it is 8.0:1 on both gradient ends (`#0a0908` on `#2fb4c9` and `#43b88c`). Other pills: Planned 12.7:1, ? Check 6.1:1 to 6.7:1.
    - Zoom and reflow: no horizontal scroll at 720 px (200%) or 320 px (400%).
    - Reduced motion: the Erawan page has no animation of its own. The shared indri.studio header still runs its logo-square `box-cycle` animation with the setting on; that belongs to the site chrome, not this page.
    - Images, anchors, downloads: all return 200 (A4 PDF, excerpt SVGs, Quick Start images); `#workflows`, `#backup`, `#consolidate` and `#duplicates` all resolve.
- [ ] Inspect a fresh deployment under its real path; no broken asset URLs or private-only primary actions.

### Conditional — public release and promotion

- [ ] Make the repository public after its separate release review.
- [x] ~~Publish to the selected host and verify the returned public URL.~~ [indri.studio/apps/erawan/](https://indri.studio/apps/erawan/) returned 200 after the `v0.1.287` deploy.
- [x] ~~Add Erawan to indri.studio.~~
- [ ] Add Erawan to biohack.net.
- [ ] Develop the logo, icon, and mascot; integrate selected assets when ready.
- [ ] Revisit a dedicated domain if the project needs one.

## Acceptance and source assets

- [ ] The hero identifies Erawan as a visual terminal tool and names backup, consolidation, and duplicates.
- [ ] All three workflows appear directly after the hero, before connectivity and procedural detail; each has three concrete examples and its own visual.
- [ ] At 390 px, workflow anchors appear near the opening, screenshot labels remain readable, and the matrix fits without horizontal scrolling.
- [ ] SFTP is explicitly usable in both directions; rsync-over-SSH is visibly local-source-only. Type names have consistent emphasis.
- [ ] The wizard explanation distinguishes printed backup/consolidation commands from duplicate scanning and review.
- [ ] Verification follows copying in the story; full-hash matches, metadata fidelity, and export-presence checks are not conflated.
- [ ] Full screenshots are optional enlarged detail; the primary story works without opening them.
- [ ] Each CTA leads to the correct guide section or an available public resource, with development status accurately stated.
- [ ] No internal design commentary, invented performance claim, or unapproved mascot appears in the visitor-facing design.

Mockup sources: [generator](2026-11-12-erawan-landing-page/render-mockups.py), [desktop SVG](2026-11-12-erawan-landing-page/desktop.svg), [mobile SVG](2026-11-12-erawan-landing-page/mobile.svg), [flow SVG](2026-11-12-erawan-landing-page/visitor-flow.svg). The [60-example idea bank](2026-11-12-page-two-use-case-ideas.md) supplies the editorial candidates. The [progress visual generator](../../scripts/render-progress-visuals.py) produces the underlying demo screens. The [A4 overview and use cases](../one-sheet/erawan-a4.pdf) is a separate companion deliverable.


## 2026-12-05 — connectivity and A4 refresh

- [x] Will requested Backup connectivity as section 2 immediately after the intro, with Start in the wizard as section 3, then the workflow picker and examples. Updated indri.studio in its own checkout; split SMB/CIFS, WebDAV and FTP, named Termux/SFTP and explicitly unsupported MTP and wireless ADB. User guide reviewed against the matrix; no CLI behavior changed.
- [x] Regenerated the two-page A4 from `docs/one-sheet/erawan-a4.html`: Drive destination support, phone routes, local destination opt-in and public MIT repository wording now reflect the user guide. Wizard commands follow the table. Inspected both rasterized PDF pages: no split rows, stranded headings or footer overflow. Copied the PDF into the site.

Design review follows the shared [Alan Cooper filter](/home/will/docs/howtos/alan-cooper-design-filter.md): visitors can check their endpoints before reading examples, then find the wizard. This order is explicit user evidence; existing responsive tables and workflow anchors remain. Detailed site review: `docs/plans/2026-12-05-erawan-connectivity.md` in indri.studio.

Publication verified: indri.studio `v0.1.305` (`7d443f2`), with connectivity second and the wizard third. The live A4 SHA-256 matches the source PDF from `c0f5570`. Site tests, production build, desktop/mobile checks and CLI help smoke checks passed. Full `python3 -m pytest -q tests` validation remains incomplete: the sandboxed run reported a failure and was interrupted; the rerun outside the sandbox reported a failure and terminated with exit 143 around 23%, without a final failure report. No full-suite pass is claimed.


### Full CLI verification PASS — 2026-12-05

- [x] Re-ran every collected test with `python3 -m pytest -q tests -x --tb=short -o faulthandler_timeout=45`: **662 passed, 14 skipped, 218 subtests passed**, exit 0, in 784.41 seconds. Live backends stayed disabled. The diagnostic flags stop on a first failure and dump a stalled test’s stack; they do not omit collected tests.
- [x] The previously cached phone test and the Drive upload-limit retry test also passed individually. Removed the stale local pytest failure entry for a deleted Drive test. The earlier failure and termination did not reproduce; their cause remains unproven. No application-code change was warranted.
- [x] Help smoke checks passed for `erawan`, `erawan backup`, `erawan phone` and `erawan directories`; `git diff --check` passed. Manuals reviewed: no user-facing behavior changed, so no manual changes are needed. This closes the incomplete-validation item above.
