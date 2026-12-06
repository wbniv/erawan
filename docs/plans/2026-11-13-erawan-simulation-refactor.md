---
title: "Erawan v4 simulations: one data record per situation, one module per family"
date: 2026-11-13
status: Superseded and abandoned 2026‑11‑14. The player this refactored was replaced on main by terminal replays (v0.1.301); the branch is deleted. The guard in the last section replaced it.
---

# Erawan simulations: code and data refactor

> **Superseded.** On 2026‑11‑14 another change replaced the stage-and-review-gate player with recorded terminal replays (`erawan-replays.json`, indri.studio v0.1.301). Nothing here was merged; branch `erawan/sim-refactor` (781d5bc) was deleted with Will's go. The golden-master comparison found 17 of 179 states different before the replacement landed, and that difference was never explained. What remains useful is the last section.

## Context

[v4](2026-11-12-erawan-landing-page-visual-plan-v4.md) shipped the 12 animated situations as one 530-line custom element with family and scenario behaviour scattered through its render functions as conditionals, and with each situation described twice: in `index.astro` (static no-JavaScript panels) and in `erawan-scenarios.json` (the player).

Evidence, from the v4 code on `main`:

- The player branched on `current.family === "duplicates"` and on four scenario flags (`relay`, `resolution`, `redundancy`, `action`) inside `renderFiles`, `renderReview`, `render` and the approve handler.
- `backup` and `consolidate` ran identical code; they differed only in data.
- The page and the data file shared each situation's `id`, and 11 of 12 titles, in two places with no check that they agreed. Their `from`/`to`/`note` wording differs (the page says "Photos on laptop", the player "Laptop /Photos").

No visible change is intended: this is a refactor.

## Approach

1. **One record per situation.** `src/data/erawan-scenarios.json` gains `chip` and a `static` object (title, from, to, review, flow, result, note) holding the page's wording. `index.astro` keeps only per-family presentation (tone, heading, join glyph, guide link) and builds each situation from the data, so ids, order and membership have one source. The two wordings stay separate on purpose; unifying them would change what visitors read.
2. **Core plus modules.** `src/scripts/erawan-sim/`:
   - `element.ts`: the `<erawan-sim>` core (DOM template, stage clock, controls, announcements, review gate, reduced motion).
   - `families/transfer.ts`: backup **and** consolidate (copy, then verify; conflict-rename).
   - `families/duplicates.ts`: scan, keeper, action, dry run, apply.
   - `families.ts`: the family → module table; `types.ts` holds the `FamilyModule` interface; `ui.ts` holds the shared string builders.
   - `ErawanSimulation.astro` is reduced to the mount point and the styles.

```mermaid
flowchart LR
    json["erawan-scenarios.json<br/>one record per situation"] --> page["index.astro<br/>static panels, chips, radios"]
    json --> core["element.ts<br/>clock, controls, review gate"]
    core --> table["families.ts"]
    table --> transfer["transfer.ts<br/>backup + consolidate"]
    table --> dup["duplicates.ts"]
    page -. "radio change" .-> core
```

```mermaid
sequenceDiagram
    participant R as Radio chip
    participant C as Core (element.ts)
    participant F as Family module
    R->>C: change (situ-B01)
    C->>F: create(scenario)
    loop each animation frame
        C->>F: renderFiles, transitLabel, caption
    end
    C->>F: reviewFields, bindReview (at the gate)
    C->>F: validate, then decision (on Approve)
```

## Mockups

No visible surface: the page must look and behave exactly as before. The check is a diff of the built page HTML before and after, plus the existing live-simulation script run against the build.

## Verification

1. Build the page from `main` before the page change and keep it; build again after; diff `dist/apps/erawan/index.html`. **Not run: the refactor was abandoned (see the note at the top), so there is nothing to check.**
2. Run `verify-live-sims.py` ([v4 bundle](2026-11-12-erawan-landing-page-visual-plan-v4/verify-live-sims.py)) against the local build: all 12 situations play to the gate or the end; the C16 filename gate, D keeper select and D03 intent select change the outcome. **Not run: the refactor was abandoned (see the note at the top), so there is nothing to check.**
3. Reduced motion and no-JavaScript still behave as in v4. **Not run: the refactor was abandoned (see the note at the top), so there is nothing to check.**
4. After deploy, step 2 again against the live page. **Not run: the refactor was abandoned (see the note at the top), so there is nothing to check.**

## What replaced it: a drift guard

The replay component has no family branches, so there was nothing to split, and its data is recorded output, so merging page prose into it would risk being overwritten. The only shared facts are each situation's `id`, `family` and `title`. `src/lib/erawanSituations.mjs` checks them at build time from `index.astro`: an id on only one side, or in a different family, fails the build; a title difference warns. Tests: `tests/erawan-situations.test.mjs` (5 pass). On the real data it reports no errors and one warning: B06 is "One server to another" on the page and "One SFTP server to another" in the replays.
