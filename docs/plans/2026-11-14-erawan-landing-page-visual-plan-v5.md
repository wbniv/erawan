---
title: "Erawan v5: simulations that look like the actual program"
date: 2026-11-14
status: Implemented and deployed at indri.studio/apps/erawan/ as v0.1.301; live browser checks passed; superseded on the live page by v6
---

# Erawan v5: show the program people will actually use

The situation demos should teach visitors what Erawan looks like while it works. Keep the visual representations of the inputs, **show the exact command line too**, and make the output an animated view of the actual CLI. The terminal is the main event: its layout, text, colors, progress, review screens, and results must come from Erawan.

[Previous plan: v4](2026-11-12-erawan-landing-page-visual-plan-v4.md) · [Simulation refactor](2026-11-13-erawan-simulation-refactor.md) · [Quick Start](../quick-start.md)

## What needs to change

v4 explains file operations through source/destination cards, moving packets, generic progress bars, and an “Approve in demo” button. Those illustrate the idea, but they do not resemble the program the visitor will run. Its playback tests establish that the illustration behaves consistently, not that it matches Erawan's screens.

The mismatch is visible in the [v4 player template](2026-11-12-erawan-landing-page-visual-plan-v4/player-template.html): `renderFiles()` builds file cards and generic “Files present” / “Content verified” bars, while backup and consolidation share the same transfer presentation. Erawan actually has distinct backup, consolidation, and duplicate-review interfaces.

| Surface | v5 requirement |
| --- | --- |
| Inputs | Keep readable folder/device diagrams, paths, file examples, and KEEP/FROM roles. Add the exact command and relevant options immediately alongside or below them. |
| Backup output | Show the real watch dashboard: eligible paths and bytes, phase, endpoint route, rates, current files, verification, and actual footer controls. |
| Consolidation output | Show the real read-only plan, KEEP/FROM counts and size map, conflict review, apply interaction, and result. |
| Duplicate output | Show the real scan stages, reclaimable-byte map, groups, keeper/action marks, review, dry run, and result where applicable. |
| Animation | Advance actual terminal frames and recorded input events. Keep elapsed-time compression explicit. |
| Decisions | Use the actual prompt, key, or command at that point in the workflow. Browser buttons may operate playback, but must not pretend to be CLI controls. |

## Screen composition

Each situation keeps three visible pieces, in this order:

1. **Inputs:** a compact diagram of the source(s), destination or KEEP location, and a few representative files. Show equal content, missing files, and conflicting names where relevant.
2. **Command:** selectable, copyable shell text with the same paths and options used for that situation. Label the terminal/session when a second terminal is needed. Show subsequent commands at the stage where they are entered.
3. **Program output:** the largest part of the player, containing a replay of the real terminal surface. A short caption outside the terminal explains the current event. Playback controls sit below it.

On desktop the input diagram and command can share a compact row above the output. On phones they stack. Never hide the command behind a tooltip or require a tab switch to understand what produced the output. Use a small active-command label above the terminal after the initial command block scrolls out of view.

The shell command must remain readable while the output plays. Avoid a typewriter delay for long commands. Show a visible Enter/key event when useful, then let the output carry the motion.

### Wide / desktop layout

![Wide layout at 1440 CSS pixels, with two input cards, commands, and the unchanged real-renderer terminal frame.](2026-11-14-erawan-landing-page-visual-plan-v5/wide.svg)

At **1100 CSS px of player width or more**, use two input columns above a full-width command section and terminal. Constrain the content to about 1320 px and center it. Keep output below the inputs so a terminal never competes with a narrow side panel. The scenario heading, capture label, and active stage precede the terminal; transport controls and transcript follow it.

The wide mockup embeds the existing 1192.8 × 675 renderer export at its native size. Extra width belongs to the surrounding layout, not stretched character cells. If a capture is wider than the available space, scale the complete frame proportionally to fit. Never crop the dashboard.

### Mobile / narrow layout

<a href="2026-11-14-erawan-landing-page-visual-plan-v5/narrow.svg"><img src="2026-11-14-erawan-landing-page-visual-plan-v5/narrow.svg" width="390" alt="390 pixel layout: stacked input cards, multiline shell commands, and a complete terminal scaled proportionally to fit with full-terminal access and playback controls."></a>

Below **700 CSS px of player width**, stack source and destination cards in reading order. Use 16 px gutters at 390 px, reducing only the gutters at 320 px. Put the command directly after the inputs. Shell continuation lines are actual valid shell syntax, and Copy command copies the complete executable command without prompt symbols or commentary. Long individual paths may scroll inside the command box.

Scale the **entire terminal frame to fit the available width**, preserving its aspect ratio, row layout, colors, and character proportions. At 390 px with 16 px gutters, the 1192.8 × 675 reference becomes approximately 358 × 203 px. All columns and rows remain visible together: no clipping, fixed-height crop, or internal scrollbars in the inline player. Stage explanation and playback controls stay at normal page text size outside the scaled frame. All controls have at least 44 × 44 px targets and wrap onto another row when needed.

**Open full terminal** opens a labeled full-screen dialog containing the same frame and playback position, initially scaled to fit the available dialog area. Offer an explicit native-size zoom for close reading, with scrolling only after zooming. Include an obvious Close button, focus containment, Escape to close, and focus restoration. The text transcript provides another way to read the output at normal text size.

### Tablet and constrained desktop cards

At **700–1099 CSS px of player width**, retain two input columns only when each can remain at least 300 px wide; otherwise stack them. Commands and output always span the player width. Use container width for these decisions: a narrow workflow card on a large display must get the narrow layout. At browser zoom, the same rules apply automatically.

| Element | Wide | Narrow |
| --- | --- | --- |
| Input diagrams | Two columns, same baseline | Source then destination, stacked |
| Commands | Full width, visible above output | Full width, valid continuation lines |
| Terminal | Whole frame, scaled down to fit when needed | Whole frame scaled proportionally to fit; no cropping |
| Full terminal | Expanded dialog available | Full-screen dialog available |
| Controls | One row where space allows | Wrapped rows, 44 px targets |
| Transcript | Expandable below controls | Same reading order and content |

These are **layout studies around an unchanged real-renderer frame**, not captures of a completed v5 player. The shared reference fixture has 258 catalog paths and 240 eligible paths; it is distinct from v4's three-file story. The final B01 fixture must reconcile diagrams, commands, and output before acceptance. Rebuild both mockups with [`build-layouts.py`](2026-11-14-erawan-landing-page-visual-plan-v5/build-layouts.py).

### Example: B01, give photos a second home

**Visual inputs:** a Photos folder and a dedicated Archive/Photos destination, with matching `/demo/Photos` and `/demo/Archive/Photos` labels. The input illustration can show three representative filenames; if it is only a sample of a larger fixture, say so and display the fixture's actual totals.

**Command sequence:** these are proposed commands, not a recording made for this plan. `/demo` paths are illustrative fixture paths.

```sh
# Terminal 1: preview, then explicitly start the backup
erawan backup plan /demo/Photos /demo/Archive/Photos --job demo-photos --verify-mode content
erawan backup run /demo/Photos /demo/Archive/Photos --job demo-photos --verify-mode content

# Terminal 2: observe that same job
erawan backup watch --job demo-photos
```

The watch command observes the job; the run command starts it. Capture the actual plan and any preflight outcomes before showing copy progress. Do not invent a universal approval dialog inside the watcher. Finish on the actual completion/status output, including any warnings, rather than a marketing success card.

**Existing real-renderer reference — copy phase:**

![Existing backup output generated by Erawan's progress renderer using labeled demo data.](../images/quick-start/gradient-copy-progress.svg)

**Existing real-renderer reference — verification phase:**

![Existing verification output generated by the same Erawan progress renderer using labeled demo data.](../images/quick-start/gradient-verification.svg)

These existing SVGs establish the visual direction. They are renderer exports with synthetic state, not new v5 recordings or proof of an executed backup. Their data must be replaced by a coherent scenario fixture before use in the v5 player.

### Example: consolidation and duplicates

For C01, keep the laptop → KEEP diagram and show:

```sh
erawan directories consolidate --keep /demo/Archive --from /demo/Laptop
```

Record the terminal review opened by that command, including the actual key used to apply. If a separate text-mode example is offered, label it and show its real command and output; do not put `--text` above a curses recording.

For D01, keep the repeated-photo illustration and show:

```sh
erawan directories duplicates /demo/Photos /demo/Imports --min-size 1M
```

The fixture must contain eligible files that meet that threshold. Record the real scan and review interactions. If the recorded route exports a reviewed report and applies it from the shell, show the exact report path and dry-run/apply commands at those stages. Every displayed command must match the captured route.

## How to obtain faithful output

**Use the Python application as the rendering authority.** The browser should replay exported terminal frames; it should not maintain a second implementation of Erawan's screen layouts, progress arithmetic, or command results in TypeScript.

There are already useful starting points:

| Existing source | Reuse in v5 |
| --- | --- |
| [`scripts/render-progress-visuals.py`](../../scripts/render-progress-visuals.py) | Calls `progress.display()` and the truecolor painter with demo state; provides a cell buffer and SVG export. Extend this approach to deterministic frame sequences. |
| [`scripts/render-quick-start.py`](../../scripts/render-quick-start.py) | Captures real CLI output against disposable local data. Reuse its fixture/capture approach for plan and result text. |
| [`bin/progress.py`](../../bin/progress.py) | Authority for backup text, curses chrome, route colors, gradients, scrolling, and keyboard footer. |
| [`bin/folder_ui.py`](../../bin/folder_ui.py) | Authority for consolidation review, conflict resolution, duplicate maps, keeper selection, and action review. |
| [`bin/browser.py`](../../bin/browser.py) and [`bin/size_gradient.py`](../../bin/size_gradient.py) | Authority for browser/size views and terminal gradients when a situation uses them. |

Use two explicitly identified capture methods:

- **Executed local fixture:** run the public CLI in an isolated temporary workspace, capture stdout/stderr or a PTY terminal, and record actual input events. Use this for supported local scans, review, copy, verification, and outcomes.
- **Real renderer with simulated state:** drive the production renderer with deterministic fixture states for long-running transfers, windows, interruptions, or remote situations. Label these “Actual Erawan renderer · simulated job data · compressed time.” They establish appearance, not backend execution evidence.

For curses output, preserve the complete cell grid, color attributes, Unicode glyph widths, cursor/selection, and footer. A simplified exporter that drops color pairs, bold, wrapping, or interactive chrome is insufficient. Prefer PTY capture for interactive sequences; if drawing needs to be separated from the event loop to export frames, keep one production drawing path.

Before expanding the exporter, compare one exported frame against a PTY capture at the same terminal dimensions. The current `Frame` helper is a starting point, not a complete terminal emulator or an automatically accepted fidelity baseline.

### One fixture drives all three pieces

Give each situation a single manifest containing its id, fixture files/content, endpoint roles, public command argv, terminal dimensions, input events, capture method, frame sequence, review checkpoints, and expected outcome. Derive diagram labels, commands, and terminal data from that manifest.

Keep the generator revision, Erawan revision, capture environment, and deterministic normalization rules with the artifacts. Normalize temporary path prefixes and volatile times through one declared mapping; do not hand-edit terminal wording or counts. Store only fictional fixture data and selected captures, never home-directory history, credentials, real job state, or setup logs.

For a decision with several supported outcomes, capture each offered branch with its actual inputs and result. Limit browser choices to those recorded branches. In particular, a freeform C16 filename field must not generate an invented result screen. Start with a clearly labeled recorded rename choice; add more interactive freedom only when it can use the same application behavior and faithful output.

## Coverage of the twelve situations

Retain the existing situation ids and chooser. Each gets a command block, input illustration, and its own verified output sequence.

| Situation | Output to capture or generate with the actual renderer |
| --- | --- |
| B01 · Second home for photos | Plan → run/preflight → watch copy → verification → final status. |
| B04 · Overnight upload | Scheduling command/options, actual waiting-for-window state, then copy and verification. Label the compressed wait. |
| B06 · SFTP to SFTP | Exact remote endpoints and commands; actual remote-source route and verification rendering. Simulated backend state unless a disposable live test is explicitly authorized. |
| B15 · Interrupted job | Recorded stop/interruption state, actual rerun command, existing completed work, remaining copy and verification. Avoid implying unsupported partial-file resume. |
| C01 · Old laptop | KEEP/FROM plan, classified counts/map, actual apply action, copy/verify result. |
| C02 · Scattered photos | Multiple FROM roots, full-hash matching and missing content as reported by the real consolidation plan. |
| C05 · Partial copy | Existing identical content and remaining new files in the real plan and applied result. |
| C16 · Conflicting files | Actual conflict review, keep-both target input, updated plan, and resulting preserved paths. |
| D01 · Camera imports | Scan funnel, verified groups/map, keeper review, and a recorded action branch. |
| D02 · Repeated downloads | Same real duplicate interface with its own eligible files and reviewed outcome. |
| D03 · Backup folders | Review with a retain-independent-copies outcome; optional separately captured deletion branch. No implied cleanup just because files match. |
| D04 · Worktree copies | Actual eligible hard-link review/apply output, path retention and read-only behavior; only claim a result demonstrated by the fixture. |

The shared v4 transfer illustration must not determine consolidation's screen flow. Keep existing player infrastructure only where it serves this capture model; Erawan is unreleased, so no legacy scenario compatibility layer is required.

## Playback and accessibility

Keep Play/Pause, step, restart, and stage selection. Stage names describe genuine workflow boundaries such as plan, copy, verification, or review. Pause before each recorded decision and show the exact command or key that continues the selected branch. Browser controls should say “Replay apply key” or “Continue recorded review,” as appropriate, with the actual key visible.

Use direct frame changes for the terminal, preserving its redraw behavior. Animate explanatory highlights outside the terminal without changing its cells. Do not interpolate fictional transfer counts, insert browser progress bars into the terminal, or animate a successful result that the fixture did not produce.

Scale the complete terminal frame to fit on phones, preserving its recorded proportions. Keep commands, captions, and controls at normal readable page size. Provide an “Open full terminal” view with optional native-size zoom and a readable text transcript. Neither the inline terminal nor the page should overflow horizontally.

Reduced motion starts paused and advances by explicit steps. Provide a text transcript with commands and meaningful output states, a static poster/transcript without JavaScript, keyboard-operable controls, and concise announcements at stage changes. Do not announce every terminal redraw. Keep labels and warnings visible in paused and expanded views.

## Implementation sequence

1. **Build one B01 vertical slice.** Create one coherent disposable fixture; produce its input diagram, exact command sequence, actual plan/result, and faithful copy/verification frames. Review it alongside the application at the same terminal size before expanding coverage.
2. **Establish capture fidelity.** Verify terminal rendering against PTY evidence, including fonts/glyph widths, gradients, route colors, row order, selected items, and footers. Fix capture/export limitations in the shared path.
3. **Capture C16 and D01.** These prove the design handles real interactive review and different output families, rather than merely recoloring the backup screen.
4. **Build playback around the captures.** Replace the generic output scene with terminal replay; keep the visual inputs and commands visible. Implement transcripts, branch checkpoints, reduced motion, and full-terminal viewing.
5. **Cover the remaining nine situations.** Require an explicit capture method and matching fixture/command/output for every situation. Keep unsupported branches unavailable until captured.
6. **Integrate into the landing page.** Locate the current indri.studio implementation and confirm the simulation refactor's actual state before editing it. Keep this plan and capture tooling in Erawan; put site playback/integration changes in the site repository. Publishing is a separate step from this plan.

## Acceptance criteria

- A visitor can see the visual inputs, exact command, and resulting program screen together. Every visible path, file count, option, and decision agrees across them.
- At a paused stage, the output looks like Erawan at the same terminal dimensions: wording, order, spacing, colors, bars, maps, selection, and keyboard hints come from the actual renderer/capture.
- B01, C16, and D01 each have a side-by-side fidelity review before the other situations are accepted. Validate both appearance and behavior; successful playback alone is insufficient.
- Every claimed executed outcome is checked against the disposable fixture: copied content, preserved conflicting files, retained independent backups, or hard-link identity as applicable. Simulated states remain explicitly labeled.
- All twelve situations have a command sequence, representative output states, provenance, and a readable transcript. Copy completion is never presented as completed verification.
- Play, pause, step, restart, decision branches, and stage seeking reproduce the captured state consistently. Seeking directly to a result identifies the recorded decision used for that branch.
- Confirm the entire terminal is visible at every inline width, with proportional scaling and no cropped rows or columns.
- Review desktop, tablet, and phone layouts at 1440, 768, and 390 CSS px, plus 200%/400% zoom, keyboard operation, reduced motion, and no JavaScript. Full-terminal viewing is included in v5.
- Compare terminal cell/text snapshots against the production renderer, and use screenshot checks for the browser rendering. Do not use handcrafted expected marketing screens as the fidelity oracle.
- After implementation, run `python3 -m pytest -q tests` and CLI help smoke checks, plus the site build and relevant playback checks in its repository. Live backend tests require separate explicit opt-in and disposable data.

## Scope of this plan

The original proposal covers the v5 output and capture approach while preserving the CLI and input diagrams. The mockups above are design references; the implementation record below tracks the generated captures, site integration, and deployment. The background selection remains unchanged.

## Implementation record · 14 November 2026

- [x] Production-renderer captures for all twelve situations, with real disposable local consolidation and duplicate operations.
- [x] Scaled complete terminal, input diagrams, exact commands, recorded review checkpoints, transcripts, reduced motion, and a full-terminal dialog with optional native-size zoom.
- [x] Python suite: 475 passed, 14 skipped, 127 subtests passed. Two additional replay-evidence checks passed separately. Eight CLI help checks passed.
- [x] Existing site tests: 23 passed.
- [x] Built-site browser verification: all 12 scenarios and 130 frame images; playback, recorded review gates, restart, pause, layouts at 1440/768/390/320 px, proportional scaling, dialog zoom/close/focus, reduced motion, no-JavaScript transcripts, zero page errors.
- [x] Cloudflare deployed indri.studio v0.1.301 (site commit `6babaaf`). The same browser suite passed against [the live page](https://indri.studio/apps/erawan/): all twelve scenarios, all frame images, four viewport widths, full-terminal dialog, reduced motion, and no-JavaScript transcripts. [Deployment workflow](https://github.com/wbniv/indri.studio/actions/runs/43539548174).

```mermaid
flowchart TD
    choose[Choose situation] --> inputs[Input diagrams and exact commands]
    inputs --> frame[Actual renderer frame scaled to fit]
    frame --> review{Recorded decision?}
    review -->|Yes| pause[Pause and show recorded key or command]
    pause --> next[Explicitly replay the recorded input]
    review -->|No| next
    next --> result[Captured next state or checked outcome]
    frame --> expand[Full-terminal view and optional native-size zoom]
    frame --> transcript[Readable text transcript]
```

See [capture tooling and limitations](../simulations/README.md). Backup sequences use labeled simulated state. Local review sequences execute the actual CLI against disposable files. The browser offers only recorded branches.

Live-site screenshots: [wide](2026-11-14-erawan-landing-page-visual-plan-v5/implemented-1440.png) · [narrow](2026-11-14-erawan-landing-page-visual-plan-v5/implemented-390.png). These element captures include the shared sticky site header where it overlaps the scrolled page.
