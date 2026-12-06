---
title: "Erawan identity: logo, icon, mascot, graphics and the background choice"
date: 2026-11-13
status: Candidates drawn for review; nothing chosen, nothing shipped
---

# Erawan identity

## Context

The landing page ([plan](2026-11-12-erawan-landing-page.md)) launched with plain text for the name, no icon, no mascot and the product's own gradient bars as its only graphics. That was deliberate: the page did not wait for identity work. The TODO item **Create Erawan’s logo, icon, mascot, and graphics** is that work, and the choice among the background options on the live page belongs with it, because a background should sit well with the mark it frames.

The name carries a ready-made image: Erawan is the three-headed elephant of Thai and Hindu myth. The product also has three jobs, taken from the [Quick Start](../quick-start.md): **watch** a backup copy and verify it, **bring selected folders together**, and **find repeated files**. Three heads and three jobs line up, which gives the mascot a reason to exist beyond decoration.

Design snapshot (2026-11-13): the live page selector offers **13 options, which are 12 patterns plus "None"** (P13 Corner traces, P15, P16, P18, P19, P22, P24, P28, P29, P30, P38, P40); P13 is the default. Candidate marks and mascot sketches are included below; no official logo, icon or mascot has been selected or integrated.

## Approach

Draw a small set of directions, test them where logos fail (16 px, one colour, light background), and let Will pick. Nothing is built into the site until a pick is made. **T5:** every step is a judgment call Will owns.

1. **Marks** — five directions, L1–L5, sheet below.
2. **Icon test** — each mark at 16, 32, 48 and 96 px on the site surface and on cream, as a white silhouette, and as an app tile.
3. **Mascot** — three sketches, M1–M3, direction only.
4. **Background** — pick one of the 13 after the mark, using the pairing table below.
5. **Integrate** — after the pick: favicon and header mark on indri.studio, Open Graph image, README header, and a one-line mention in the Quick Start. Everything stays reproducible from `make-identity.py` in the bundle.

```mermaid
flowchart LR
    pick[Will picks a mark<br/>L1 to L5] --> icon[Icon pass<br/>16 / 32 px redraw,<br/>SVG + PNG + ICO]
    pick --> bg[Pick a background<br/>from the 13]
    pick --> mascot[Pick a mascot<br/>M1 to M3]
    icon --> site[indri.studio<br/>favicon, header mark,<br/>social image]
    bg --> site
    mascot --> docs[Docs and empty states<br/>README header,<br/>Quick Start]
    site --> verify[Check the rendered page<br/>and small sizes]
    docs --> verify
```

```mermaid
stateDiagram-v2
    [*] --> Candidates: sheet drawn
    Candidates --> Chosen: Will names one mark
    Candidates --> Candidates: redraw a direction
    Chosen --> Integrated: icon, background, mascot shipped
    Integrated --> [*]
```

## Mockups

Open the [interactive sheet](2026-11-13-erawan-identity/identity-sheet.html). Each mark is also a standalone SVG in the bundle: [L1](2026-11-13-erawan-identity/l1-overlap.svg), [L2](2026-11-13-erawan-identity/l2-progress-e.svg), [L3](2026-11-13-erawan-identity/l3-face.svg), [L4](2026-11-13-erawan-identity/l4-three-heads.svg), [L5](2026-11-13-erawan-identity/l5-tusk-check.svg).

[![Five mark directions with small-size, light, silhouette and app-tile tests, and three mascot sketches](2026-11-13-erawan-identity/identity-sheet.png)](2026-11-13-erawan-identity/identity-sheet.html)

### What the tests show

| Mark | Reads as | Small size (16 px) | One colour | Concern |
| --- | --- | --- | --- | --- |
| L1 Overlap | Three overlapping sources with a tick | Holds as a coloured blob | Silhouette loses the tick and the overlaps | Not an elephant; the name does the work |
| L2 Progress E | The letter E, from the live UI | Legible | Holds | Reads as a generic "E"; no elephant, no tick |
| L3 Face | Friendly elephant | Holds | Silhouette is a cloud with a trunk; the tusks drop out of the silhouette | Tusks redrawn as tapered crescents from the cheeks (they read as tusks at 32 px; at 16 px they are a speck) |
| L4 Three heads | The myth | Muddy | Blob | Weakest at small sizes; needs a bolder redraw or a large-only role |
| L5 Tusk check | Elephant + verification | Thin lines fade | Best: made for one colour | Lime tick nearly vanishes on cream at 16 and 32 px; needs a darker tick on light |

Recommendation, for Will to overrule: **L3 Face** for the app icon and mascot family (it is the one mark that is both an icon and a character), with **L5 Tusk check** as the one-colour variant for README and print. L1 is the strongest abstract option if no elephant is wanted. This is a view, not a decision.

## The 13 backgrounds

The selector is on the [live page](https://indri.studio/apps/erawan/); the studies are in the [v3 plan](2026-11-12-erawan-landing-page-visual-plan-v3.md). Pairings below say which pattern echoes which mark's idea, nothing more.

| Option | Idea it carries | Pairs naturally with |
| --- | --- | --- |
| None | Still page | Any mark; the safest choice for reading |
| P13 Corner traces | Framing, waypoints | L5, L2 |
| P15 Tile breathing | Grid of tiles being checked | L2 |
| P16 Gentle chevrons | Direction of copying | L2 |
| P18 Archive shelves | Long-term storage | L3, L5 |
| P19 There and back | Backup then verify | L5 |
| P22 Route fan | One source, many destinations | L4 |
| P24 Transfer tick field | Progress ticking along | L2 |
| P28 Coverage quilt | What is and is not covered | L1 |
| P29 Missing tile echo | A gap that gets filled | L1, L3 |
| P30 Conflict branches | Two copies that disagree | L4 |
| P38 Duplicate mosaic | Repeated content | L1 |
| P40 Fingerprint contours | Hash as identity | L3 |

Decision rule: pick the mark first, then take the quietest pattern from its row, or **None**. A background that competes with the mark is worse than none.

## Verification

1. ~~Regenerate the sheet from the script and confirm it draws.~~
   `python3 docs/plans/2026-11-13-erawan-identity/make-identity.py` writes the sheet and five SVGs; the render is checked below.
2. Will opens the sheet and names one mark, one mascot and one background (or "None"). **Open.**
3. After the pick, integration is checked on the live page at 16 px (favicon), 32 px, dark and light, with reduced motion. **Not started.**

### Verification output

```text
$ python3 docs/plans/2026-11-13-erawan-identity/make-identity.py
wrote identity-sheet.html + 5 svgs
```

Step 1: PASS. The sheet rendered at 1440 px wide; the Mermaid diagrams above are checked on the rendered page (see the commit).

## Not decided

- Which mark, mascot and background. Will's call.
- Whether the mascot appears on the landing page at all. The landing-page plan says no unapproved mascot may appear.
- Whether the repository's MIT licence is meant to cover the candidate artwork and final assets. The repository is now public; artwork terms remain a separate choice. The copyright is ours either way (Will, 2026‑11‑13: "artwork is our copyright"), so this is only a choice of terms, not of ownership.
