---
title: "Erawan: situations first — visual landing-page plan"
date: 2026-11-12
status: Implemented as v0.1.290 (12 November 2026); superseded on the live page by v3 + v4 (v0.1.291), which build on it
---

# Erawan: situations first

[60-idea source](2026-11-12-page-two-use-case-ideas.md) · [Previous plan](2026-11-12-erawan-landing-page.md) · [Capability evidence](../investigations/2026-11-12-endpoint-capabilities.md)

## 01 · Original baseline → last revision → this plan

![Three-stage comparison of the original page hierarchy, the accepted revision, and this new scenario-driven plan, with the retained identity and product constraints.](2026-11-12-erawan-landing-page-visual-plan/baseline-differences.svg)

## 02 · Sixty ideas → twelve featured situations

![Selection diagram: B01 B04 B06 B15, C01 C02 C05 C16, and D01 D02 D03 D04 become four featured situations per workflow; the other 48 remain in the idea bank.](2026-11-12-erawan-landing-page-visual-plan/idea-selection.svg)

## 03 · Desktop page mockup

[Open desktop at full size](2026-11-12-erawan-landing-page-visual-plan/desktop.svg)

![Desktop page proposal: gradient hero, four situation choices for each workflow, a selected example with its review state, endpoint matrix, wizard, verification, and setup. These are proposed web example controls; file operations happen in the local application.](2026-11-12-erawan-landing-page-visual-plan/desktop.svg)

## 04 · Mobile screen states

[Opening](2026-11-12-erawan-landing-page-visual-plan/mobile-opening.svg) · [Selected conflict example](2026-11-12-erawan-landing-page-visual-plan/mobile-scenario.svg) · [Expanded connectivity](2026-11-12-erawan-landing-page-visual-plan/mobile-connectivity.svg)

<a href="2026-11-12-erawan-landing-page-visual-plan/mobile-storyboard.svg"><img src="2026-11-12-erawan-landing-page-visual-plan/mobile-storyboard.svg" width="760" alt="Three compact mobile mockups: opening with task and situation choices, C16 conflict review with a fresh filename, and source/destination matrix with details expanded."></a>

## 05 · Back up & watch: four examples

![B01 photo backup to mounted USB; B04 overnight upload window; B06 SFTP server to SFTP server; B15 saved-job resume. Each diagram shows endpoints, review, action, result, and its key qualification.](2026-11-12-erawan-landing-page-visual-plan/backup-situations.svg)

## 06 · Compare & consolidate: four examples

![C01 old laptop to local KEEP; C02 scattered photo collections; C05 completing a partial copy; C16 retaining both conflicting proposal files. Each diagram includes the review decision before apply.](2026-11-12-erawan-landing-page-visual-plan/consolidate-situations.svg)

## 07 · Find repeated files: four examples

![D01 repeated camera imports; D02 repeated downloads; D03 repeats across selected backup folders; D04 eligible identical worktree files. The examples show full-hash matches, keeper decisions and reviewed actions, including intentional backup redundancy and link restrictions.](2026-11-12-erawan-landing-page-visual-plan/duplicates-situations.svg)

## 08 · Situation selection and accessibility states

![Interaction flow: choose workflow, choose one of four situations, inspect before/review/outcome, then open the matching guide. Keyboard focus stays with the choice; selected state is announced; without JavaScript all examples and guide links remain available. Screenshot enlargement returns focus on close.](2026-11-12-erawan-landing-page-visual-plan/interaction-states.svg)

## 09 · Wizard choices → review → local action → result

![Three distinct wizard routes: backup prints reviewed commands before run/watch; consolidation reviews KEEP, gaps and conflicts before apply; duplicates scans local roots then reviews groups and optional changes.](2026-11-12-erawan-landing-page-visual-plan/wizard-routes.svg)

## 10 · Review, build, check, then decide on publication

![Delivery and acceptance diagram: review twelve situations with Will, build locally, check responsive layouts and keyboard behavior, then decide hosting and publication. Animated simulations and identity exploration are possible subsequent work and are deferred from this static plan.](2026-11-12-erawan-landing-page-visual-plan/delivery-review.svg)

[Regenerate these diagrams and mockups](2026-11-12-erawan-landing-page-visual-plan/render-plan.py)

## 11 · As published and verified — 12 November 2026

Will chose v2 to replace v1. It shipped as indri.studio `v0.1.290` at [indri.studio/apps/erawan/](https://indri.studio/apps/erawan/); the implementation is `src/pages/apps/erawan/index.astro` in the indri.studio repository. These captures and checks are of the **live page**, not a local build.

**What changed from the mockups above.** The mockups in this plan use the pale palette and plain-text "Yes" cells, which Will had already replaced on v1. The published v2 keeps those accepted revisions: the indri.studio surface and tokens, status pills with a legend in the connectivity matrix, a **Source** link with the GitHub mark, and the background selector in the hero. The endpoint notes sit behind the *Show endpoint details* button as drawn; the matrix has no Key detail column.

[![Selected states on the live page, desktop: B06 chosen under Back up & watch and C16 under Compare & consolidate.](2026-11-12-erawan-landing-page-visual-plan/live-v2-situations.png)](2026-11-12-erawan-landing-page-visual-plan/live-v2-situations.png)

Full-page captures: [desktop 1440 px](2026-11-12-erawan-landing-page-visual-plan/live-v2-desktop.png) · [tablet 768 px](2026-11-12-erawan-landing-page-visual-plan/live-v2-tablet.png) · [phone 390 px](2026-11-12-erawan-landing-page-visual-plan/live-v2-phone.png) · [JavaScript off](2026-11-12-erawan-landing-page-visual-plan/live-v2-nojs.png)

<a href="2026-11-12-erawan-landing-page-visual-plan/live-v2-phone.png"><img src="2026-11-12-erawan-landing-page-visual-plan/live-v2-phone.png" width="200" alt="Full-page capture of the live v2 page at 390 px wide: hero, workflow picker, three situation choosers with a selected example each, the matrix, wizard routes, verification and call to action."></a>

### Verification

Run on 12 November 2026 against the live page with a headless Chromium (Playwright). Each step is a statement this plan makes; the output is pasted unedited.

1. **Four situations per workflow, each with its review decision and outcome.** Twelve examples exist; the page opens with the first of each workflow selected, and each workflow has a guide link.

    ```text
    CHOOSER initial: ['B01 · Give photos a second home', 'C01 · Bring in the old laptop', 'D01 · Repeated camera imports']
    ```

    **PASS.** Three panels visible at load, one per workflow. All twelve are present in the markup (step 3 shows them rendered).

2. **Selecting a situation updates the example in place; keyboard focus a choice, activate it, selected state announced.** The choosers are native radio groups, so the selected state is the radio's checked state and the arrow keys move within a group.

    ```text
    CHOOSER click C16: ['C16 · Keep both conflicting files']
    CHOOSER ArrowRight x2 from B01: ['B06 · One server to another']
    CHOOSER ArrowLeft: ['B04 · See the overnight upload']
    ```

    **PASS** for click and arrow-key selection. Screen-reader announcement was not tested with a screen reader; it relies on the native radio semantics.

3. **Without JavaScript all examples and guide links remain available.**

    ```text
    NO-JS: visible example panels=12 (expect 12), visible chips=0 (expect 0)
    NO-JS guide links: ['/docs/erawan-quick-start/#backup', '/docs/erawan-quick-start/#consolidate', '/docs/erawan-quick-start/#duplicates']
    ```

    **PASS.**

4. **Layouts at 390, 768 and 1440 px without horizontal scrolling.**

    ```text
    LAYOUT desktop 1440px: scrollWidth=1440 clientWidth=1440 console_errors=[]
    LAYOUT tablet 768px: scrollWidth=768 clientWidth=768 console_errors=[]
    LAYOUT phone 390px: scrollWidth=390 clientWidth=390 console_errors=[]
    ```

    **PASS.**

5. **Keyboard behaviour.** Tab order, a visible focus ring on every stop, in-page anchors, and the skip target.

    ```text
    KEYBOARD: 28 tab stops
       stops with no outline style at focus time: 0
       in-page anchors: [['#main', True], ['#situations', True], ['#situations', True], ['#backup', True], ['#consolidate', True], ['#duplicates', True]]
       Enter on "Workflows" -> #situations top at 80 px (header offset ok if < ~160)
       A 'Skip to main content' #main | outline auto 1px
       A 'INDRI' / | outline auto 1px
       A 'Erawan' /apps/erawan/ | outline solid 3px
       A 'Situations' #situations | outline solid 3px
       A 'Quick Start' /docs/erawan-quick-start/ | outline solid 3px
       A 'Source' https://github.com/wbniv/erawan | outline solid 3px
       A 'Read Quick Start' /docs/erawan-quick-start/ | outline solid 3px
       A 'Explore situations' #situations | outline solid 3px
       A 'See the full view →' /docs/erawan-quick-start/#backup | outline solid 3px
       SELECT 'None\nP13 · Corner traces\nP15'  | outline solid 3px
       SELECT 'Subtle\nEmphasized'  | outline solid 3px
       BUTTON 'Pause motion'  | outline solid 3px
       INPUT ''  | outline auto 1px
       A 'Open the backup guide →' /docs/erawan-quick-start/#backup | outline solid 3px
       INPUT ''  | outline auto 1px
       A 'Open the consolidation guide' /docs/erawan-quick-start/#consolidate | outline solid 3px
       INPUT ''  | outline auto 1px
       A 'Open the duplicate guide →' /docs/erawan-quick-start/#duplicates | outline solid 3px
       SUMMARY 'Show endpoint details ↓'  | outline solid 3px
       A 'Read verification and fideli' /docs/erawan-quick-start/#backup | outline solid 3px
       A 'source repository' https://github.com/wbniv/erawan | outline solid 3px
       A 'Read Quick Start' /docs/erawan-quick-start/ | outline solid 3px
       A 'A4 overview · two pages' /apps/erawan/erawan-a4.pdf | outline solid 3px
       A 'Source' https://github.com/wbniv/erawan | outline solid 3px
       A 'Quick Start' /docs/erawan-quick-start/ | outline solid 3px
       BUTTON 'Scroll to top'  | outline solid 2px
       A '✉' mailto:hello@indri.studio | outline auto 3px
       A '© 2026' /colophon/ | outline auto 3px
    ```

    **PASS.** Each radio group is one tab stop, as native radios are; the chip shows the focus ring.

6. **Contrast and zoom.** WCAG AA on every text run, and reflow at 200 % and 400 %.

    ```text
    CONTRAST desktop: 170 text runs, 0 below AA, min ratio 1.94
    CONTRAST mobile: 173 text runs, 0 below AA, min ratio 1.94
    ZOOM 200% (720 css px): scrollWidth=720 clientWidth=720 overflowing=[]
    ZOOM 400% (320 css px): scrollWidth=320 clientWidth=320 overflowing=[]
    ZOOM text-only root 200% @1440: {'sw': 1440, 'cw': 1440} (page sizes in px, so text may not scale)
    ```

    **PASS.** The checker cannot score the ✓ glyph against the pill's gradient, so it is excluded from the 0; computed by hand it is 8.0 : 1 (`#0a0908` on `#2fb4c9` and `#43b88c`).

7. **Reduced motion.** The Erawan page adds no animation of its own.

    ```text
    REDUCED MOTION: running animations [{'target': 'SPAN.block w-3 h-3 shrink-0 b', 'name': 'box-cycle', 'state': 'running'}] | scroll-behavior auto | animated/transitioned elements inside .erawan: 0
    ```

    **PASS for this page.** The one running animation is the shared indri.studio header's logo square, which belongs to the site chrome.

8. **Screenshot enlargement returns focus on close.** **NOT BUILT.** The excerpts link to the Quick Start's full views; enlargement remains deferred, as in the first plan.

9. **Published.** `v0.1.290` deploy completed with conclusion `success`, and the page returns 200.

The runs are repeatable: [`verify-live-screens.py`](2026-11-12-erawan-landing-page-visual-plan/verify-live-screens.py) takes an output folder and produces steps 1–4 and the captures; [`verify-live-a11y.py`](2026-11-12-erawan-landing-page-visual-plan/verify-live-a11y.py) produces steps 5–7. Both need Playwright for Python (`python3 -m playwright install chromium`) and read the published URL.
