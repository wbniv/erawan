---
title: "Erawan v4: animated situation simulations"
date: 2026-11-12
status: Implemented and live at indri.studio/apps/erawan/ (v0.1.291), replacing v2; fictional files and compressed time; superseded on the live page by v6
---

# Erawan v4 · see each situation unfold

[Open the simulation player](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html) · [v2 situations](2026-11-12-erawan-landing-page-visual-plan-v2.md) · [v3 background studies](2026-11-12-erawan-landing-page-visual-plan-v3.md)

## v2 → v3 → v4

![The progression from twelve static situations, through optional ambient backgrounds, to twelve controlled file-operation simulations.](2026-11-12-erawan-landing-page-visual-plan-v4/v4-scope.svg)

## Playback and review states

![Choose a situation, play to a review gate, approve inside the demo, inspect the outcome; pause, step, restart, and reduced-motion support.](2026-11-12-erawan-landing-page-visual-plan-v4/player-states.svg)

## Desktop and mobile player mockups

![Desktop simulation player with source/destination files, separate copy and verification progress, review decision, and playback controls.](2026-11-12-erawan-landing-page-visual-plan-v4/desktop-player.png)

<a href="2026-11-12-erawan-landing-page-visual-plan-v4/mobile-player.png"><img src="2026-11-12-erawan-landing-page-visual-plan-v4/mobile-opening.png" width="180" alt="Compact mobile opening; open the linked image to inspect the complete simulation and review controls."></a>

## Back up & watch

### B01 · Give photos a second home

![B01: simulated before, review gate, action and result, with the scenario-specific restriction.](2026-11-12-erawan-landing-page-visual-plan-v4/b01-storyboard.svg)

[Play B01](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html#B01)

### B04 · See the overnight upload

![B04: simulated before, review gate, action and result, with the scenario-specific restriction.](2026-11-12-erawan-landing-page-visual-plan-v4/b04-storyboard.svg)

[Play B04](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html#B04)

### B06 · One SFTP server to another

![B06: simulated before, review gate, action and result, with the scenario-specific restriction.](2026-11-12-erawan-landing-page-visual-plan-v4/b06-storyboard.svg)

[Play B06](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html#B06)

### B15 · Resume an interrupted job

![B15: simulated before, review gate, action and result, with the scenario-specific restriction.](2026-11-12-erawan-landing-page-visual-plan-v4/b15-storyboard.svg)

[Play B15](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html#B15)

## Compare & consolidate

### C01 · Bring in the old laptop

![C01: simulated before, review gate, action and result, with the scenario-specific restriction.](2026-11-12-erawan-landing-page-visual-plan-v4/c01-storyboard.svg)

[Play C01](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html#C01)

### C02 · Gather scattered photos

![C02: simulated before, review gate, action and result, with the scenario-specific restriction.](2026-11-12-erawan-landing-page-visual-plan-v4/c02-storyboard.svg)

[Play C02](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html#C02)

### C05 · Finish a partial copy

![C05: simulated before, review gate, action and result, with the scenario-specific restriction.](2026-11-12-erawan-landing-page-visual-plan-v4/c05-storyboard.svg)

[Play C05](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html#C05)

### C16 · Keep both conflicting files

![C16: simulated before, review gate, action and result, with the scenario-specific restriction.](2026-11-12-erawan-landing-page-visual-plan-v4/c16-storyboard.svg)

[Play C16](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html#C16)

## Find repeated files

### D01 · Repeated camera imports

![D01: simulated before, review gate, action and result, with the scenario-specific restriction.](2026-11-12-erawan-landing-page-visual-plan-v4/d01-storyboard.svg)

[Play D01](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html#D01)

### D02 · Downloads saved twice

![D02: simulated before, review gate, action and result, with the scenario-specific restriction.](2026-11-12-erawan-landing-page-visual-plan-v4/d02-storyboard.svg)

[Play D02](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html#D02)

### D03 · Repeats in backup folders

![D03: simulated before, review gate, action and result, with the scenario-specific restriction.](2026-11-12-erawan-landing-page-visual-plan-v4/d03-storyboard.svg)

[Play D03](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html#D03)

### D04 · Copies across worktrees

![D04: simulated before, review gate, action and result, with the scenario-specific restriction.](2026-11-12-erawan-landing-page-visual-plan-v4/d04-storyboard.svg)

[Play D04](2026-11-12-erawan-landing-page-visual-plan-v4/simulation-player.html#D04)

[Rebuild this visual plan and player](2026-11-12-erawan-landing-page-visual-plan-v4/build-plan.py)

## As published and verified — 13 November 2026

Will chose v3 and v4 together to replace v2. It shipped as indri.studio `v0.1.291` at [indri.studio/apps/erawan/](https://indri.studio/apps/erawan/). This section records what is live and the checks run against the **live page**.

**What shipped from each plan.**

| Plan | On the live page |
| --- | --- |
| v2 situations | The twelve situation choosers, status pills, Source link, endpoint details, wizard routes. They are the structure v4 plays inside, and the no-JavaScript fallback. |
| v3 backgrounds | The **13-background shortlist** as a selector under the hero (indri.studio `v0.1.289`, [selector plan](https://github.com/wbniv/indri.studio/blob/main/docs/plans/2026-11-12-erawan-background-selector.md)), P13 first, subtle motion, pause and play. The full 40-proposal study was not shipped, and Will's final background choice is still open. |
| v4 simulations | All twelve simulations from `scenarios.json`, unchanged, inside the workflow cards. |

**How v4 sits in the page.** The player is a progressive enhancement of the v2 chooser: the chip you pick loads that situation into a player with stages, play, pause, next stage, restart and a stage-position slider. Copy and verification progress are separate bars. The review gate pauses the demo; its choices change the result. Without JavaScript the static v2 examples remain; with reduced motion the player is step-only and starts still. The simulation never operates on files.

[![Live page, desktop: the Back up & watch card with the B04 simulation at its first stage.](2026-11-12-erawan-landing-page-visual-plan-v4/live-v4-sim-review.png)](2026-11-12-erawan-landing-page-visual-plan-v4/live-v4-sim-review.png)

Full-page captures: [desktop 1440 px](2026-11-12-erawan-landing-page-visual-plan-v4/live-v4-desktop.png) · [tablet 768 px](2026-11-12-erawan-landing-page-visual-plan-v4/live-v4-tablet.png) · [phone 390 px](2026-11-12-erawan-landing-page-visual-plan-v4/live-v4-phone.png). The phone and tablet captures were taken with reduced motion on, so they show the step-only player.

**Defect found by this verification, fixed before release.** The first build's review fields (fresh filename, keeper, intent) did not take effect: the handler setup used `this` inside a nested function, which logged `Cannot read properties of undefined (reading 'querySelector')` and left C16 approving the default name whatever was typed. The tests below were rewritten to require the review choices to change the outcome, and they pass on the shipped build.

### Verification

Run on 13 November 2026 against the live page with a headless Chromium (Playwright). Each step is a statement this plan makes; the output is pasted unedited.

1. **Twelve simulations play to their review gate and outcome.** For each situation: choose it, press Play, wait for the review gate (or outcome), approve, and wait for the outcome.

    ```text
    B01: 5 stages, review gate=True, copy/scan bar=100%, verify/action bar=100% | 3 retained files; 3 copied in this demo, 0 already present. Verification is complete; source fil
    B04: 6 stages, review gate=True, copy/scan bar=100%, verify/action bar=100% | 2 retained files; 2 copied in this demo, 0 already present. Verification is complete; source fil
    B06: 5 stages, review gate=True, copy/scan bar=100%, verify/action bar=100% | 3 retained files; 3 copied in this demo, 0 already present. Verification is complete; source fil
    B15: 5 stages, review gate=True, copy/scan bar=100%, verify/action bar=100% | 3 retained files; 2 copied in this demo, 1 already present. Verification is complete; source fil
    C01: 5 stages, review gate=True, copy/scan bar=100%, verify/action bar=100% | 3 retained files; 2 copied in this demo, 1 already present. Verification is complete; source fil
    C02: 5 stages, review gate=True, copy/scan bar=100%, verify/action bar=100% | 3 retained files; 2 copied in this demo, 1 already present. Verification is complete; source fil
    C05: 5 stages, review gate=True, copy/scan bar=100%, verify/action bar=100% | 4 retained files; 2 copied in this demo, 2 already present. Verification is complete; source fil
    C16: 5 stages, review gate=True, copy/scan bar=100%, verify/action bar=100% | Both proposal.pdf (original content A) and proposal-client-b.pdf (incoming content B) remain. Th
    D01: 6 stages, review gate=True (chose keeper #2), copy/scan bar=100%, verify/action bar=100% | The selected keeper Imports/IMG_0421.jpg remains. 2 extra path(s) are removed only inside this f
    D02: 6 stages, review gate=True, copy/scan bar=100%, verify/action bar=100% | The selected keeper Downloads/setup.iso remains. 1 extra path(s) are removed only inside this fi
    D03: 6 stages, review gate=True (switched intent to review deletion), copy/scan bar=100%, verify/action bar=100% | The selected keeper Backup-1/photo.jpg remains. 1 extra path(s) are removed only inside this fic
    D04: 6 stages, review gate=True, copy/scan bar=100%, verify/action bar=100% | Both paths remain, sharing one inode. Linked files are read-only. A demo journal records the cha
    ```

    **PASS.** All twelve reach their illustrative outcome with the copy or scan bar and the verification or action bar at 100 %. D03 reads 100 % only because the test switched its intent to deletion; by default D03 ends with *retain both* and the action bar at 0 %.

2. **Review choices change the result, and invalid choices are refused.** D01 was run choosing the second copy as keeper, and D03 was run switching to *review deletion* (both visible in step 1). C16 must refuse the existing KEEP name and a path separator.

    ```text
    enhanced workflow cards: 3 of 3 | static panels hidden: True
    C16 existing name rejected: Choose a fresh filename that differs from the existing KEEP file. | still at review gate: True
    C16 slash rejected: True
    ```

    **PASS.**

3. **Pause, step, restart; Next is unavailable at the review gate; arrow keys change situation.**

    ```text
    step -> stage: Review
    restart -> stage: Before
    Next at review gate disabled: True | play disabled: True
    arrow key switches situation -> B04 · See the overnight upload
    console errors: []
    ```

    **PASS.** No console or page errors.

4. **Reduced motion: step-only, starts still, focus moves to Next after approval.**

    ```text
    REDUCED: play button text = 'Step-only mode' disabled = True | packets hidden: none
    REDUCED: after approve stage = Copy | focus on Next: True
    ```

    **PASS.**

5. **Without JavaScript the static examples remain.**

    ```text
    NO-JS: static panels visible = 12 | simulation visible = 0
    ```

    **PASS.**

6. **Layouts at 1440, 768 and 390 px without horizontal scroll.**

    ```text
    LAYOUT desktop: {'sw': 1440, 'cw': 1440}
    LAYOUT tablet: {'sw': 768, 'cw': 768}
    LAYOUT phone: {'sw': 390, 'cw': 390}
    ```

    **PASS.**

7. **Contrast (WCAG AA) in the initial, review-gate, copying and outcome states.**

    ```text
    desktop initial (B01 before): 246 text runs, 0 below AA, min ratio 1.94
    desktop C16 review gate: 247 text runs, 0 below AA, min ratio 1.94
    desktop C16 copying: 244 text runs, 0 below AA, min ratio 1.94
    desktop C16 outcome: 248 text runs, 0 below AA, min ratio 1.94
    desktop D03 review gate: 250 text runs, 0 below AA, min ratio 1.94
    desktop D03 outcome: 248 text runs, 0 below AA, min ratio 1.94
    desktop D04 review gate: 249 text runs, 0 below AA, min ratio 1.94
    desktop D04 outcome: 248 text runs, 0 below AA, min ratio 1.94
    phone initial (B01 before): 249 text runs, 0 below AA, min ratio 1.94
    phone C16 review gate: 250 text runs, 0 below AA, min ratio 1.94
    phone C16 copying: 249 text runs, 0 below AA, min ratio 1.94
    phone C16 outcome: 251 text runs, 0 below AA, min ratio 1.94
    phone D03 review gate: 253 text runs, 0 below AA, min ratio 1.94
    phone D03 outcome: 251 text runs, 0 below AA, min ratio 1.94
    phone D04 review gate: 252 text runs, 0 below AA, min ratio 1.94
    phone D04 outcome: 251 text runs, 0 below AA, min ratio 1.94
    ```

    **PASS.** The "min ratio 1.94" is the ✓ glyph on a gradient pill, which the checker cannot score; computed by hand it is 8.0 : 1.

8. **Keyboard and zoom.**

    ```text
    KEYBOARD: 40 tab stops
       stops with no outline style at focus time: 0
       in-page anchors: [['#main', True], ['#situations', True], ['#situations', True], ['#backup', True], ['#consolidate', True], ['#duplicates', True]]
    ZOOM 200% (720 css px): scrollWidth=720 clientWidth=720 overflowing=[]
    ZOOM 400% (320 css px): scrollWidth=320 clientWidth=320 overflowing=[]
    REDUCED MOTION: running animations [{'target': 'SPAN.block w-3 h-3 shrink-0 b', 'name': 'box-cycle', 'state': 'running'}] | scroll-behavior auto | animated/transitioned elements inside .erawan: 0
    ```

    **PASS.** Each radio group is one tab stop; the chip shows the focus ring. The run's `box-cycle` animation is the shared site header, not this page.

9. **Published.** The `v0.1.291` deploy completed with conclusion `success`; the page returns 200.

10. **Not tested.** Screen-reader announcement of stage changes (the status line is an `aria-live` region and the stage list marks `aria-current`), and playback on real phones. Screenshot enlargement is still not built.

Repeat the runs with [`verify-live-sims.py`](2026-11-12-erawan-landing-page-visual-plan-v4/verify-live-sims.py) (steps 1–6; takes the output folder), [`verify-live-contrast.py`](2026-11-12-erawan-landing-page-visual-plan-v4/verify-live-contrast.py) (step 7) and the v2 bundle's [`verify-live-a11y.py`](2026-11-12-erawan-landing-page-visual-plan/verify-live-a11y.py) (step 8). They need Playwright for Python and read the published URL.

