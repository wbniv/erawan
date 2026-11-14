"""Build layout studies around an unchanged production-renderer SVG."""
from pathlib import Path
from html import escape
import re

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
terminal = (ROOT / 'docs/images/quick-start/gradient-copy-progress.svg').read_text()

def text(x, y, value, size=18, fill='#dce6f4', mono=False):
    font = 'DejaVu Sans Mono,monospace' if mono else 'DejaVu Sans,sans-serif'
    return f'<text x="{x}" y="{y}" fill="{fill}" font-family="{font}" font-size="{size}">{escape(value)}</text>'

def rect(x, y, w, h, fill='#233447'):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}"/>'

def build(narrow):
    width = 390 if narrow else 1440
    pad = 16 if narrow else 64
    inner = width - 2*pad
    parts = [rect(0, 0, width, 1450 if narrow else 1280, '#162431')]
    parts += [text(pad, 38, 'ERAWAN · V5 LAYOUT STUDY', 14, '#8ce0d4'),
              text(pad, 80, 'Give photos a second home', 23 if narrow else 32),
              text(pad, 112, 'Actual renderer · simulated job data', 15),
              text(pad, 138, 'Sample inputs · compressed time', 15)]
    y = 162
    cards = [('SOURCE · /demo/Photos', '258 catalog paths · 240 eligible'),
             ('DEST · /demo/Archive/Photos', 'Dedicated destination folder')]
    for i, (label, detail) in enumerate(cards):
        x = pad if narrow else pad + i*(inner/2+8)
        cy = y+i*108 if narrow else y
        cw = inner if narrow else inner/2-8
        parts += [rect(x, cy, cw, 94), text(x+14, cy+28, label, 15, '#8ce0d4', True),
                  text(x+14, cy+56, detail, 15), text(x+14, cy+79, 'Photos folder' if i == 0 else 'Archive folder', 14)]
    y += 230 if narrow else 110
    parts += [text(pad, y+20, 'COMMAND · TERMINAL 1', 14, '#8ce0d4'), rect(pad, y+34, inner, 140 if narrow else 90, '#101a29')]
    command = (['erawan backup run \\', '  /demo/Photos \\', '  /demo/Archive/Photos \\', '  --job demo-photos \\', '  --verify-mode content'] if narrow else
               ['erawan backup run /demo/Photos /demo/Archive/Photos \\', '  --job demo-photos --verify-mode content'])
    for i, line in enumerate(command): parts.append(text(pad+12, y+60+i*23, line, 14, mono=True))
    y += 195 if narrow else 145
    parts += [text(pad, y, 'WATCH · TERMINAL 2', 14, '#8ce0d4'), rect(pad, y+12, inner, 64, '#101a29'),
              text(pad+12, y+37, 'erawan backup watch \\', 14, mono=True),
              text(pad+12, y+60, '  --job demo-photos', 14, mono=True)]
    y += 105
    parts += [text(pad, y, 'Copying · verification follows', 18), text(pad, y+27, 'Open full terminal ↗', 15, '#8ce0d4')]
    y += 42
    # Embed the real exported frame, without re-typesetting terminal cells.
    frame_width = min(inner, 1192.8)
    frame_height = 675 * frame_width / 1192.8
    frame = re.sub(r'<svg ', f'<svg x="{pad}" y="{y}" width="{frame_width}" height="{frame_height}" preserveAspectRatio="xMinYMin meet" ', terminal, count=1)
    parts.append(frame)
    y += frame_height + 25
    for i, label in enumerate(['Play', 'Step', 'Restart']):
        parts += [rect(pad+i*112, y, 102, 44), text(pad+15+i*112, y+28, label, 16)]
    y += 74
    parts += [text(pad, y, 'Frame 12 / 24 · Copy', 16), text(pad, y+32, 'Transcript and recorded commands ▾', 15)]
    height = y+60
    title = 'Narrow 390 px layout' if narrow else 'Wide 1440 px layout'
    (HERE / ('narrow.svg' if narrow else 'wide.svg')).write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{title}">'
        + ''.join(parts) + '</svg>\n')

build(False)
build(True)
