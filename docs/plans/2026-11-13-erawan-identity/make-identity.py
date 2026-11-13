#!/usr/bin/env python3
"""Generate Erawan identity candidates: marks.svg parts, identity-sheet.html (+ .png via playwright).

Usage: make-identity.py [-h]   (run from anywhere; writes next to this script)
"""
import sys, pathlib

if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
    print(__doc__); sys.exit(0)

OUT = pathlib.Path(__file__).resolve().parent
BLUE, GREEN, PURPLE, LIME = "#23a7c4", "#43b88c", "#9875e6", "#b8ef00"
IVORY, INK, SURF = "#f5f0e8", "#2a2623", "#3d3833"

def sym(id_, body, mono=None):
    return f'<symbol id="{id_}" viewBox="0 0 100 100">{body}</symbol>'

# ---- L1 Overlap: three discs; where they meet is the duplicate content -----------------
L1 = f'''
<circle cx="35" cy="38" r="26" fill="{BLUE}" fill-opacity=".82"/>
<circle cx="65" cy="38" r="26" fill="{PURPLE}" fill-opacity=".82"/>
<circle cx="50" cy="64" r="26" fill="{GREEN}" fill-opacity=".82"/>
<path d="M41 49l7 7 12-14" fill="none" stroke="{IVORY}" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>'''

# ---- L2 Progress E: three bars at different completion, the letter E ----------------------
def bar(y, full, done):
    return (f'<rect x="22" y="{y}" width="{full}" height="14" rx="7" fill="{IVORY}" fill-opacity=".18"/>'
            f'<rect x="22" y="{y}" width="{done}" height="14" rx="7" fill="url(#g{y})"/>')
L2 = f'''
<defs>
<linearGradient id="g22"><stop offset="0" stop-color="{BLUE}"/><stop offset="1" stop-color="{GREEN}"/></linearGradient>
<linearGradient id="g43"><stop offset="0" stop-color="{BLUE}"/><stop offset="1" stop-color="{GREEN}"/></linearGradient>
<linearGradient id="g64"><stop offset="0" stop-color="{GREEN}"/><stop offset="1" stop-color="{PURPLE}"/></linearGradient>
</defs>
<rect x="22" y="18" width="14" height="64" rx="7" fill="url(#g22)"/>
{bar(18,56,56).replace('id="g22"','')}
{bar(43,46,46)}
{bar(68,56,34)}
<path d="M68 50c9 0 10 10 4 12" fill="none" stroke="{LIME}" stroke-width="5" stroke-linecap="round"/>'''
# keep Progress E simple: remove the fiddly trunk curl, it hurts at 16 px
L2 = L2.rsplit('<path',1)[0]


def tusks(sx=1.0, ox=0, oy=0):
    """Tapered ivory crescents from the cheeks, curving outward and up. Unit box 100."""
    left = "M40 62C28 66 22 80 27 93C29 98 35 97 34 92C31 82 36 74 47 69Z"
    right = "M60 62C72 66 78 80 73 93C71 98 65 97 66 92C69 82 64 74 53 69Z"
    return (f'<g transform="translate({ox} {oy}) scale({sx})" fill="{IVORY}" stroke="{INK}" stroke-opacity=".35" stroke-width="1.2" stroke-linejoin="round">'
            f'<path d="{left}"/><path d="{right}"/></g>')

# ---- L3 Face: geometric frontal elephant; ears and head are the three colours --------------
L3 = f'''
<circle cx="22" cy="40" r="22" fill="{BLUE}"/>
<circle cx="78" cy="40" r="22" fill="{PURPLE}"/>
<ellipse cx="50" cy="44" rx="25" ry="30" fill="{GREEN}"/>
<path d="M50 56v28q0 10-11 10" fill="none" stroke="{GREEN}" stroke-width="13" stroke-linecap="round"/>
<path d="M50 56v28q0 10-11 10" fill="none" stroke="{INK}" stroke-opacity=".18" stroke-width="2" stroke-dasharray="1 7" stroke-linecap="round"/>
{tusks()}
<circle cx="40" cy="38" r="3.2" fill="{INK}"/><circle cx="60" cy="38" r="3.2" fill="{INK}"/>'''

# ---- L4 Three heads: a fan of three profile heads, the middle one forward ------------------
def head(x, y, s, c, flip=1):
    return f'''<g transform="translate({x} {y}) scale({s*flip} {s})">
<ellipse cx="-10" cy="4" rx="13" ry="19" fill="{c}" fill-opacity=".55"/>
<circle cx="0" cy="0" r="19" fill="{c}" stroke="{SURF}" stroke-width="3"/>
<path d="M14 6c8 4 12 14 8 26" fill="none" stroke="{c}" stroke-width="11" stroke-linecap="round"/>
<path d="M9 17q8 9 16 4" fill="none" stroke="{IVORY}" stroke-width="3.6" stroke-linecap="round"/>
<circle cx="6" cy="-3" r="2.6" fill="{INK}"/></g>'''
L4 = head(24, 34, .6, BLUE) + head(76, 34, .6, PURPLE, -1) + head(52, 50, .9, GREEN)

# ---- L5 Tusk check: monoline frontal elephant, right tusk is a tick -----------------------
L5 = f'''<g fill="none" stroke="{IVORY}" stroke-width="5" stroke-linecap="round" stroke-linejoin="round">
<path d="M34 24C20 14 6 24 8 44c2 16 12 22 22 20"/>
<path d="M66 24c14-10 28 0 26 20-2 16-12 22-22 20"/>
<path d="M34 24c4-8 28-8 32 0 4 10 2 22-2 30v30q0 8-9 8"/>
<path d="M34 24c-4 10-2 22 2 30"/>
<circle cx="42" cy="36" r="1.5" fill="{IVORY}"/><circle cx="58" cy="36" r="1.5" fill="{IVORY}"/>
</g>
<path d="M40 64l5 5 10-11" fill="none" stroke="{LIME}" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>'''

MARKS = [
    ("L1", "Overlap", "Three sources, one shared middle: the overlap is the duplicate content, the tick is the verified copy. Abstract, no elephant.", L1),
    ("L2", "Progress E", "The letter E built from three progress bars at different completion — straight from the live UI. Abstract, no elephant.", L2),
    ("L3", "Face", "Geometric frontal elephant. Left ear, head and right ear carry the product's three gradient colours.", L3),
    ("L4", "Three heads", "A fan of three profile heads, the middle one forward: the Erawan myth, drawn plainly.", L4),
    ("L5", "Tusk check", "Monoline elephant whose tusk is a verification tick. Works in one colour and on any background.", L5),
]

# ---- mascot sketches (direction only, not finished art) -------------------------------------
def tag(x, y, label):
    return (f'<rect x="{x}" y="{y}" width="58" height="22" rx="11" fill="{LIME}"/>'
            f'<text x="{x+29}" y="{y+15}" text-anchor="middle" font-family="Inter,system-ui,sans-serif" font-size="12" font-weight="700" fill="#1f2a00">{label}</text>')

M1 = f'''<rect x="0" y="0" width="240" height="200" fill="none"/>
<circle cx="60" cy="86" r="42" fill="{BLUE}"/><circle cx="180" cy="86" r="42" fill="{PURPLE}"/>
<ellipse cx="120" cy="92" rx="52" ry="62" fill="{GREEN}"/>
<path d="M120 116v50q0 18-24 18" fill="none" stroke="{GREEN}" stroke-width="26" stroke-linecap="round"/>
{tusks(1.7, 35, 0)}
<circle cx="100" cy="80" r="6.5" fill="{INK}"/><circle cx="140" cy="80" r="6.5" fill="{INK}"/>
<circle cx="102" cy="78" r="2" fill="#fff"/><circle cx="142" cy="78" r="2" fill="#fff"/>
<path d="M104 104q16 10 32 0" fill="none" stroke="{INK}" stroke-width="3.5" stroke-linecap="round" opacity=".5"/>
{tag(150,150,"✓ KEEP")}'''

def role(cx, c, glyph, label):
    return f'''<circle cx="{cx-40}" cy="92" r="26" fill="{c}" fill-opacity=".55"/><circle cx="{cx+40}" cy="92" r="26" fill="{c}" fill-opacity=".55"/>
<ellipse cx="{cx}" cy="98" rx="36" ry="42" fill="{c}" stroke="{SURF}" stroke-width="4"/>
<circle cx="{cx-13}" cy="90" r="4.6" fill="{INK}"/><circle cx="{cx+13}" cy="90" r="4.6" fill="{INK}"/>
<path d="M{cx} 118v34q0 14-16 14" fill="none" stroke="{c}" stroke-width="18" stroke-linecap="round"/>
<text x="{cx}" y="40" text-anchor="middle" font-family="Inter,system-ui,sans-serif" font-size="30" fill="{IVORY}">{glyph}</text>
<text x="{cx}" y="198" text-anchor="middle" font-family="Inter,system-ui,sans-serif" font-size="15" font-weight="600" fill="{IVORY}">{label}</text>'''
M2 = role(70, BLUE, "◉", "Watch") + role(300, PURPLE, "⧉", "Find repeats") + role(185, GREEN, "⇉", "Bring together")

M3 = f'''<rect x="30" y="140" width="180" height="44" rx="8" fill="{IVORY}" fill-opacity=".14" stroke="{IVORY}" stroke-opacity=".5"/>
<text x="120" y="168" text-anchor="middle" font-family="ui-monospace,monospace" font-size="14" fill="{IVORY}">sha256 · 9f3a…c2e1</text>
<circle cx="64" cy="70" r="36" fill="{BLUE}"/><circle cx="176" cy="70" r="36" fill="{PURPLE}"/>
<ellipse cx="120" cy="74" rx="44" ry="52" fill="{GREEN}"/>
<path d="M120 94v28q0 14-16 14" fill="none" stroke="{GREEN}" stroke-width="22" stroke-linecap="round"/>
<circle cx="104" cy="64" r="5.5" fill="{INK}"/><circle cx="136" cy="64" r="5.5" fill="{INK}"/>
<path d="M86 52q8-8 18-4M154 52q-8-8-18-4" fill="none" stroke="{INK}" stroke-width="3" stroke-linecap="round" opacity=".55"/>'''

MASCOTS = [
    ("M1", "Keeper", "One friendly elephant holding a ✓ KEEP tag. Simplest to reuse in docs, errors and empty states.", M1),
    ("M2w", "Three heads, three jobs", "The myth made useful: each head is one of the product's three workflows (Watch, Bring together, Find repeats). Best story, hardest to draw small.", M2),
    ("M3", "Never forgets", "An elephant that remembers by hash. Plays on the elephant-memory idiom; the SHA-256 ribbon stands for full-content verification.", M3),
]

# ---- build the HTML sheet -------------------------------------------------------------------
symbols = "".join(sym(i, b) for i, _, _, b in MARKS)

def tile(sym_id, size, bg, fg_note=""):
    return (f'<span class="t" style="background:{bg}"><svg width="{size}" height="{size}"><use href="#{sym_id}"/></svg>'
            f'<i>{size}</i></span>')

rows = []
for i, name, why, _ in MARKS:
    sizes = "".join(tile(i, s, SURF) for s in (16, 32, 48, 96))
    light = "".join(tile(i, s, "#f5f0e8") for s in (16, 32))
    mono = (f'<span class="t" style="background:#111"><svg width="48" height="48" style="filter:brightness(0) invert(1)"><use href="#{i}"/></svg><i>silhouette</i></span>')
    app = (f'<span class="t app"><svg width="56" height="56"><use href="#{i}"/></svg></span>')
    rows.append(f'''<section class="row"><div class="hd"><b>{i} · {name}</b><p>{why}</p></div>
<div class="big"><svg width="150" height="150"><use href="#{i}"/></svg></div>
<div class="sizes">{sizes}{light}{mono}{app}</div>
<div class="word"><svg width="44" height="44"><use href="#{i}"/></svg><span>Erawan</span></div></section>''')

mrows = "".join(f'''<section class="m{' wide' if i.endswith('w') else ''}"><svg viewBox="0 0 {'370 210' if i.endswith('w') else '240 200'}" width="{'420' if i.endswith('w') else '300'}" height="{'238' if i.endswith('w') else '250'}">{b}</svg>
<div><b>{i.rstrip("w")} · {n}</b><p>{w}</p></div></section>''' for i, n, w, b in MASCOTS)

html = f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Erawan identity candidates</title><style>
:root{{--surface:{SURF};--ink:{IVORY};--muted:#cfc7bb;--accent:{LIME}}}
*{{box-sizing:border-box}}
body{{margin:0;padding:24px 28px;background:var(--surface);color:var(--ink);font:15px/1.45 Inter,system-ui,sans-serif;width:1440px}}
h1{{font:700 28px/1.2 "Space Grotesk",Inter,system-ui,sans-serif;margin:0 0 4px}} h2{{font:700 19px/1.2 "Space Grotesk",Inter,sans-serif;margin:26px 0 10px;color:var(--accent)}}
p{{margin:2px 0;color:var(--muted)}}
.row{{display:grid;grid-template-columns:300px 170px 1fr 190px;gap:18px;align-items:center;padding:12px 0;border-top:1px solid #ffffff22}}
.hd p{{font-size:13px}} .big{{background:#0000002a;border-radius:14px;display:grid;place-items:center;height:170px}}
.sizes{{display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap}}
.t{{display:inline-flex;flex-direction:column;align-items:center;gap:4px;padding:10px;border-radius:10px}} .t i{{font:11px ui-monospace,monospace;color:#9a9288;font-style:normal}}
.app{{background:linear-gradient(160deg,#4a443d,#2a2623);border-radius:14px;padding:14px}}
.word{{display:flex;align-items:center;gap:10px;font:700 34px "Space Grotesk",Inter,sans-serif}}
.mg{{display:flex;gap:24px;flex-wrap:wrap}} .m.wide{{width:100%}} .m{{width:440px;display:flex;gap:14px;align-items:center;background:#0000002a;border-radius:14px;padding:12px}} .m p{{font-size:13px}}
</style></head><body>
<svg width="0" height="0" style="position:absolute"><defs>{symbols}</defs></svg>
<h1>Erawan identity candidates</h1><p>Five mark directions · each shown large, at 16 / 32 / 48 / 96 px on the site surface, on light, as a one-colour silhouette and as an app tile. Candidates for review; none is chosen.</p>
<h2>Logo and icon directions</h2>{"".join(rows)}
<h2>Mascot sketches (direction, not finished art)</h2><div class="mg">{mrows}</div>
</body></html>'''
(OUT / "identity-sheet.html").write_text(html)
for i, n, w, b in MARKS:
    (OUT / f"{i.lower()}-{n.lower().replace(' ','-')}.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="512" height="512">{b}</svg>')
print("wrote identity-sheet.html +", len(MARKS), "svgs")
