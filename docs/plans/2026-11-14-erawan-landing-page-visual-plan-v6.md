---
title: "Erawan v6: compact setup and looping demos"
date: 2026-11-14
status: Implemented and deployed; high-fidelity mockups included
---

# Erawan v6 · fit the demo on screen and let it play

Before v6, the player made visitors scroll through situation selectors, file cards, repeated command boxes, and playback controls before they can see Erawan. The terminal frame also inherited a fixed 140 × 38 cell grid, even when its current screen uses much less of that space. V6 puts the input and command into a compact header, trims only empty terminal margins, and cycles through every demo in each workflow while that workflow is on screen.

[V5 plan and capture implementation](2026-11-14-erawan-landing-page-visual-plan-v5.md) · [Live page](https://indri.studio/apps/erawan/)

## Wide layout · 1440 px

![High-fidelity desktop mockup with four workflow choices, compact source/destination and command rows, and Erawan's captured successful partial-copy result.](2026-11-14-erawan-landing-page-visual-plan-v6/desktop.svg)

The workflow heading and four scenario chips stay at the top. The input illustration shares a single compact row with source and destination labels. Show the active command once in a terminal-style panel. Put a brief workflow caption and a small “Example 1 of 4” status above the terminal. The terminal takes the remaining width and shows the genuine Erawan screen. Use site colors and typography already in place.

## Narrow layout · 390 px

### Phone example · backup gallery

![Full 390 px phone mockup with the compact backup gallery, complete Photos-to-Archive command wrapped into three amber monospace lines in a terminal panel, and captured Erawan backup terminal.](2026-11-14-erawan-landing-page-visual-plan-v6/mobile-backup.svg)

### Phone example · successful partial copy

![Full 390 px phone mockup with the compact partial-copy gallery, complete consolidate command in an amber monospace terminal panel with title bar, and captured Erawan success result.](2026-11-14-erawan-landing-page-visual-plan-v6/mobile.svg)

On phones, keep the same reading order in one compact stack. Combine source and destination into one summary line where possible; keep any useful filenames as a short, legible strip beneath it. Give the terminal the full card width. Do not place a scrolling input column beside it or move the terminal below a long description.

The screenshot showed the command ending at a continuation slash while its next line was missing or outside the visible panel. Treat that as a display bug: never truncate a command at the edge of the viewport. Render it as one complete command string and let it wrap naturally at spaces; do not add continuation slashes to visual-only line wraps. At narrower widths, allow the panel enough height for the wrapped command, with long unbreakable paths allowed to wrap at punctuation. The phone mockups show the entire panel in context, using three concise lines for the longer backup command. Use amber monospace text on a dark navy terminal background, with a small terminal title bar. Do not add a Copy command button.

## Crop the real terminal frame

The current SVG export always saves the full 140 × 38 cell buffer. For each scenario's captured gallery, find the greatest occupied column and row across **every frame**, then crop all frames to that shared rectangle plus three columns on the right and two rows at the bottom. Shared bounds stop the terminal from jumping in size as a scenario plays. Preserve the background, color, glyphs, and their original cell positions inside that crop. Keep real footer text and size-map pixels when they contain meaningful output; trim only blank cells and the outer SVG padding.

Some production screens deliberately fill the full terminal width with a map or a progress bar. Preserve those rows. Their width is real output, even when other rows are shorter. Do not ellipsize or rewrite the terminal to make it fit. Scale the complete cropped SVG proportionally to the available card width and keep its page padding small. On a phone the output may be small; the compact setup above it gives the terminal more of the first screen, while a tap or click opens the same frame in a focused, larger view.

The desktop and consolidation phone mockups use the real C05 “Consolidation result” frame, showing a completed partial copy with three files verified and no conflicts. The backup phone uses B01's completed and verified backup frame. Their terminal text, colors, and glyphs come from the captured production renderer. The surrounding compact layout and automatic playback label are design proposals. They are not captures of an already implemented v6 page. Conflict review remains in the rotating consolidation gallery, but it is not the lead visual.

## Automatic playback, with one clock per workflow

Treat each workflow card as one gallery, in the existing scenario order: B01 → B04 → B06 → B15 for backup, C01 → C02 → C05 → C16 for consolidation, and D01 → D02 → D03 → D04 for duplicates. When a workflow card first becomes the active on-screen card, start its first scenario at the first captured frame. Advance captured frames on their recorded durations. At a recorded review gate, show that real review frame briefly, then continue with its already-recorded input and outcome. At the last frame, move to the next scenario; after the fourth, return to the first and loop.

Use one timer for the active gallery. An `IntersectionObserver` controls it: play when at least 25% of its terminal frame is visible; pause immediately when it falls below that threshold, the page is hidden, or the tab loses visibility. On re-entry, continue from the paused frame rather than restart. This prevents background work and keeps each workflow at a coherent point while the visitor reads elsewhere. Do not run a second gallery's timer while it is offscreen.

The four scenario chips remain usable to choose a starting example. A manual choice pauses rotation while that card remains visible, then continues from the chosen example after its captured ending. Remove Play, Pause, Next, Restart, timeline, and playback-position controls from the visitor-facing card. Keep one subtle “Example 1 of 4 · cycles while visible” status to explain the motion. Honor `prefers-reduced-motion`: show the chosen first frame without automatic changes and keep a transcript with the recorded sequence available.

## Compact input and command content

Keep the visual source/destination relationship in the demo, in a single compact diagram. Preserve KEEP/FROM distinctions, conflict markers, and representative filenames when they explain the example. Show full location strings on larger screens; on narrow screens shorten display labels while retaining full paths in the command.

Show only the command associated with the current scenario at the top of the card. For workflows with multiple commands, update that same panel when the capture reaches a different command. Keep the full command as a single string and allow natural visual wrapping at spaces. Do not add visual continuation marks, a copy button, or a second command panel above the terminal output.

## Implementation record · 14 November 2026

Implemented in the indri.studio Astro site: `src/components/ErawanSimulation.astro`, `src/pages/apps/erawan/index.astro`, and `src/styles/global.css`. The shared simulation now uses a compact source/destination strip, one amber monospace command panel, and a cropped terminal viewport sized from each scenario gallery. Scenario frames and all four examples cycle while the terminal is at least 25% visible; playback pauses offscreen, when the tab is hidden, and for reduced-motion preferences. The consolidation gallery opens on C05's successful partial-copy result.

The production build completed with 180 pages. Wrangler deployed version `71d0f77e-3813-4eee-9962-c32803a2d84e`; the live page is [indri.studio/apps/erawan](https://indri.studio/apps/erawan/). Browser checks at the listed desktop and phone widths remain to be recorded.

## Build sequence

1. Change the replay capture/exporter to calculate a common nonblank crop per scenario, including three right columns and two bottom rows of padding. Add a contract check that every frame in that gallery has the same SVG viewBox and that all terminal text remains inside the cropped bounds.
2. Replace the tall inputs, command blocks, and manual transport with the compact header. Implement gallery selection and the single visible workflow timer.
3. Implement frame advance, review-gate dwell, scenario-to-scenario advance, and fourth-to-first looping. Stop timers on offscreen, hidden page, teardown, and reduced-motion changes. Re-enter at the paused frame.
4. Test in browser at 1440, 768, 390, and 320 CSS px. Check command legibility and full-line rendering, selection, loop order, timer pause/resume, visibility cleanup, full terminal scaling, reduced motion, keyboard access, and no-JavaScript fallback.
5. Build, run the app and Erawan checks, review the rendered page against both mockups, then deploy and verify the live page.

## Acceptance checks

- At desktop and mobile widths, the heading, scenario choices, input summary, current command, and a useful portion of terminal output fit above the fold at the workflow card. Setup consumes one compact block instead of separate tall cards.
- Each workflow loops through all four of its scenarios in the listed order and returns to its first scenario. Recorded review input and outcomes remain in sequence.
- A gallery starts only when its card is at least 25% of the terminal frame visible. It pauses offscreen and while the document is hidden; it resumes from its paused frame.
- All frames for one scenario gallery have one common viewBox calculated from the union of nonblank cells plus the specified padding. Source text and meaningful maps are intact. No empty right or bottom buffer from the original 140 × 38 canvas remains.
- The card has no playback buttons, seek control, copy-command button, or repeated command panels. Its active scenario choices remain usable.
- Reduced-motion users receive a still frame and readable transcript. The browser itself provides keyboard navigation among choices.
- No live backend is used to create example content.

## Mockup sources

Regenerate the cropped terminal frame and responsive SVGs with [`build-mockups.py`](2026-11-14-erawan-landing-page-visual-plan-v6/build-mockups.py). The original uncropped frame remains in the V5 capture bundle for comparison.
