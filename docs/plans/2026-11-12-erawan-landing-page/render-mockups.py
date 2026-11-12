"""Rebuild local design mockups for the accepted landing-page hierarchy."""
from pathlib import Path
from html import escape
import base64
import textwrap
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT.parents[1] / 'images/quick-start'
# Site-matched palette: the indri.studio dark surface (src/styles/global.css
# tokens: surface, on-surface, on-surface-variant, primary-container,
# surface-container*, surface-container-lowest).
INK, MUTED, TEAL, DARK = '#f5f0e8', '#c8c0b8', '#b8ef00', '#0a0908'
BG, PALE = '#3d3833', '#5b5650'
CARD, ROW_A, ROW_B = '#4a4641', '#45403b', '#4a4641'
ON_ACCENT = '#1a3000'


def text(x, y, value, size=20, color=INK, weight=400):
    return (f'<text x="{x}" y="{y}" font-family="Arial,sans-serif" '
            f'font-size="{size}" font-weight="{weight}" fill="{color}">{escape(value)}</text>')


def box(x, y, w, h, color=PALE, radius=14):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{color}"/>'


GITHUB_MARK = ('M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49'
               '-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82'
               '.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15'
               '-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2'
               '-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73'
               '.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z')


def github(x, baseline, size=18, color=INK):
    """GitHub mark sitting on a text baseline; links to the repository on the real page."""
    k = size / 16
    return (f'<path transform="translate({x},{baseline - size * 0.82:.1f}) scale({k:.3f})" '
            f'fill="{color}" d="{GITHUB_MARK}"/>')


def capability(x, y, value, size=18):
    """Status pill for the connectivity matrix: a bright check instead of the word Yes.
    y is the text baseline of a normal cell; marks (* †) follow the pill."""
    base, mark = value.rstrip('*†'), value[len(value.rstrip('*†')):]
    h = round(size * 1.45)
    top = y - round(size * 1.05)
    if base == 'Yes':
        w = round(size * 2.3)
        out = (box(x, top, w, h, '#43b88c', h // 2)
               + text(x + w / 2 - size * 0.36, y, '✓', size, ON_ACCENT, 700))
    elif base == 'Planned':
        w = round(size * 4.2)
        out = (box(x, top, w, h, '#ffcf6e', h // 2)
               + text(x + round(size * 0.9), y, 'Planned', round(size * 0.85), ON_ACCENT, 700))
    elif base == 'Check':
        compact = size < 16  # phone: the legend below the table spells out '?'
        w = round(size * (2.3 if compact else 4.7))
        label = '?' if compact else '? Check'
        out = (f'<rect x="{x + 1}" y="{top + 1}" width="{w - 2}" height="{h - 2}" rx="{h // 2}" '
               f'fill="none" stroke="#9fd8ff" stroke-width="2"/>'
               + text(x + (w / 2 - size * 0.3 if compact else round(size * 0.9)), y, label,
                      size if compact else round(size * 0.85), '#9fd8ff', 700))
    else:
        w = round(size * 2.3)
        out = text(x + w / 2 - size * 0.3, y, '—', size, MUTED)
    if mark:
        out += text(x + w + 4, y, mark, size, MUTED)
    return out


def paragraph(x, y, value, chars, size=18, color=MUTED, leading=26):
    lines = textwrap.wrap(value, width=chars, break_long_words=False)
    return ''.join(text(x, y + i * leading, line, size, color) for i, line in enumerate(lines))


def asset(name, x, y, w, h, *, folder=ASSETS):
    data = base64.b64encode((folder / name).read_bytes()).decode()
    return (f'<image x="{x}" y="{y}" width="{w}" height="{h}" '
            f'href="data:image/svg+xml;base64,{data}"/>')


def button(x, y, w, label, primary=True, size=16):
    return box(x, y, w, 46, TEAL if primary else PALE, 9) + text(
        x + 16, y + 29, label, size, ON_ACCENT if primary else INK, 700)


def save(name, w, h, parts, title):
    (ROOT / name).write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
        f'role="img" aria-labelledby="title"><title id="title">{escape(title)}</title>'
        + box(0, 0, w, h, BG, 0) + ''.join(parts) + '</svg>\n')


# Enlarge real renderer fragments, with readable editorial labels outside them.
ET.register_namespace('', 'http://www.w3.org/2000/svg')


def fragment(name, viewbox):
    doc = ET.parse(ASSETS / name).getroot()
    if name.startswith('gradient-'):
        left, top, width, height = map(float, viewbox.split())
        for node in list(doc):
            keep = (node.tag.endswith('text') and
                    left <= float(node.get('x', '-1')) < left + width and
                    top <= float(node.get('y', '-1')) <= top + height)
            if not keep:
                doc.remove(node)
    doc.set('viewBox', viewbox)
    doc.set('overflow', 'hidden')
    data = base64.b64encode(ET.tostring(doc)).decode()
    return data


def crop_image(name, viewbox, x, y, w, h):
    return (f'<image x="{x}" y="{y}" width="{w}" height="{h}" '
            f'href="data:image/svg+xml;base64,{fragment(name, viewbox)}"/>')


def detail_assets():
    for name, source, labels, crops, footer in [
        ('watch-detail.svg', 'gradient-watch-excerpt.svg',
         ['Paths: 162 / 240 · 67.5%', 'Bytes: 544 / 800 MiB · 68.0%'],
         ['195 63 327 22', '195 86 327 22'], '3 active files · 20.7 MiB/s'),
        ('verification-excerpt.svg', 'gradient-verification.svg',
         ['Verified files: 172 / 240', 'Content read: 1.1 / 1.6 GiB'],
         ['217 201 327 22', '217 224 327 22'], 'Verification in progress')]:
        p = [box(0, 0, 358, 146, DARK, 12),
             text(14, 20, 'ENLARGED INTERFACE DETAIL · DEMO', 11, '#b9cce1')]
        for i, (label, crop) in enumerate(zip(labels, crops)):
            y = 44 + i * 44
            p += [text(14, y, label, 16, '#fff'), crop_image(source, crop, 14, y+5, 326, 19)]
        p.append(text(14, 135, footer, 14, '#b9cce1'))
        save(name, 358, 146, p, 'Enlarged actual progress bars with explanatory demo labels')
    save('wizard-choices.svg', 358, 140, [
        box(0, 0, 358, 140, DARK, 12),
        text(14, 27, 'erawan wizard · Choose a task', 17, '#fff'),
        crop_image('wizard-task-menu.svg', '24 130 445 87', 14, 40, 330, 84),
    ], 'Actual wizard task choices, enlarged with an editorial title')


WORKFLOWS = [
    ('Back up & watch', 'Give selected files another home; follow copying and verification.',
     ['Photos to a mounted USB disk', 'A large overnight upload', 'One SFTP server to another'], 'Backup guide'),
    ('Compare & consolidate', 'Gather scattered collections into one chosen KEEP location.',
     ['Bring in an old laptop', 'Gather scattered photo drives', 'Keep both conflicting versions'], 'Consolidation guide'),
    ('Find repeated files', 'Find identical bytes, then choose the copies and paths to retain.',
     ['Repeated camera imports', 'Downloads saved twice', 'Copies across worktrees'], 'Duplicate guide'),
]
ENDPOINTS = [
    ('Local folders & mounted disks', 'Yes', 'Yes*', 'Includes mounted USB drives and shares'),
    ('SFTP servers (over SSH)', 'Yes', 'Yes', 'One configured SFTP server to another'),
    ('Cloudflare R2 & Amazon S3', 'Yes', 'Yes', 'To: a dedicated prefix inside a bucket'),
    ('SMB, WebDAV & FTP', 'Yes', 'Yes', 'Configured rclone routes; backend evidence varies'),
    ('Running Docker containers', 'Yes', 'Yes', 'Filesystem accessible from this host'),
    ('Google Drive', 'Yes†', 'Planned', 'Read-only source setup'),
    ('Other rclone remotes', 'Check', 'Check', 'Backend-specific validation needed'),
    ('Linux SSH peer (rsync)', 'No', 'Yes', 'Requires a local source'),
]


def workflow_diagram(kind, x, y, width):
    parts = [box(x, y, width, 176, DARK, 10)]
    if kind == 0:
        lines = [
            ('EXAMPLE · SERVER ARCHIVE', '#87dbc9', 13),
            ('SFTP A   /srv/photos', '#fff', 17),
            ('↓  Erawan: copy → verify  ↓', '#b9cce1', 16),
            ('SFTP B   /srv/archive', '#fff', 17),
            ('Choose endpoints; review before running.', '#b9cce1', 13),
        ]
    elif kind == 1:
        lines = [
            ('EXAMPLE · FROM → LOCAL KEEP', '#87dbc9', 13),
            ('garden.jpg → missing: add + verify', '#fff', 15),
            ('proposal.pdf → different bytes: review', '#ffd085', 14),
            ('Keep both: proposal-client-b.pdf', '#fff', 15),
            ('Review the new name, then apply.', '#b9cce1', 14),
        ]
    else:
        lines = [
            ('EXAMPLE · SAME FULL SHA-256', '#87dbc9', 13),
            ('★ Photos/beach.jpg   KEEP', '#fff', 16),
            ('Imports/IMG_0421.jpg', '#b9cce1', 16),
            ('Downloads/beach-copy.jpg', '#b9cce1', 16),
            ('Review link / delete → dry run → apply', '#87dbc9', 14),
        ]
    for i, (line, color, size) in enumerate(lines):
        parts.append(text(x + 14, y + 27 + i * 30, line, size, color))
    return ''.join(parts)


def desktop():
    p = [text(64, 62, 'Erawan', 32, weight=700),
         text(930, 60, 'Workflows', 18), text(1060, 60, 'Quick Start', 18),
         github(1208, 60, 18), text(1234, 60, 'Source', 18),
         text(64, 174, 'See your files move.', 46, weight=700),
         text(64, 231, 'Know what was verified.', 46, weight=700),
         paragraph(64, 281, 'A visual terminal tool for backing up files, consolidating folders, and finding duplicates.', 53, 22, INK, 31),
         button(64, 370, 190, 'Read Quick Start'),
         button(270, 370, 198, 'Explore workflows', False),
         text(64, 446, 'Linux · Python 3.10+ · development software', 16, MUTED),
         asset('watch-detail.svg', 746, 141, 630, 270, folder=ROOT),
         text(746, 438, 'Actual interface · demo data · Enlarge full view →', 16, MUTED),
         text(64, 528, 'VERSATILE', 14, TEAL, 700),
         text(64, 569, 'Start with a job you recognize.', 34, weight=700)]
    for i, (title, desc, examples, guide) in enumerate(WORKFLOWS):
        x = 64 + i * 446
        p += [box(x, 600, 420, 494, CARD),
              box(x, 600, 420, 4, ['#23a7c4', '#43b88c', '#9875e6'][i], 0),
              text(x + 20, 643, title, 25, weight=700),
              paragraph(x + 20, 679, desc, 41, 18, MUTED, 25)]
        for j, example in enumerate(examples):
            p.append(text(x + 20, 756 + j * 28, '• ' + example, 18))
        p += [workflow_diagram(i, x + 20, 838, 380),
              button(x + 20, 1030, 236, guide + ' →', False)]
    p += [text(64, 1181, 'Backup connectivity', 34, weight=700),
          text(64, 1219, 'Choose the endpoints for your backup. Other workflows have different coverage.', 20, MUTED),
          box(64, 1250, 1312, 44, DARK, 8)]
    for x, label in [(84, 'Endpoint type'), (526, 'From'), (642, 'To'), (790, 'Key detail')]:
        p.append(text(x, 1279, label, 18, '#fff', 700))
    for i, (kind, source, dest, note) in enumerate(ENDPOINTS):
        y = 1294 + i * 45
        p.append(box(64, y, 1312, 45, ROW_A if i % 2 == 0 else ROW_B, 0))
        p += [text(84, y + 29, kind, 18), capability(526, y + 29, source),
              capability(642, y + 29, dest), text(790, y + 29, note, 18)]
    p += [text(64, 1686, '* Local destinations: below a non-root mount. † Drive source verification is in progress.', 17, MUTED),
          text(64, 1714, 'Routes are not an exhaustive tested-pair list. Read endpoint details →', 17, TEAL),
          text(64, 1750, '✓ supported  ·  Planned = not yet  ·  ? Check = validate your remote first  ·  — not supported', 17, INK),
          text(64, 1810, 'VISUAL', 14, TEAL, 700),
          text(64, 1852, 'Choose your source, destination,', 32, weight=700),
          text(64, 1893, 'and options visually.', 32, weight=700),
          paragraph(64, 1938, 'Start with erawan wizard. Choose a task, browse your locations, then review the next action.', 57, 20, MUTED, 29),
          text(64, 2024, 'Backup / consolidation → review printed commands', 19),
          text(64, 2060, 'Duplicates → scan, inspect groups, review changes', 19),
          asset('wizard-choices.svg', 760, 1825, 616, 260, folder=ROOT),
          text(760, 2111, 'Current wizard menu · actual renderer', 16, MUTED),
          text(64, 2210, 'VERIFIED', 14, TEAL, 700),
          text(64, 2252, 'Copying finishes. Verification follows.', 34, weight=700),
          asset('verification-excerpt.svg', 64, 2290, 740, 250, folder=ROOT),
          paragraph(850, 2325, 'Follow the checks as their own stage. See what was copied and what was checked.', 40, 21, INK, 31),
          paragraph(850, 2440, 'Content checks and filesystem metadata fidelity answer different questions.', 45, 17, MUTED, 25),
          text(64, 2560, 'Verification excerpt · demo data · Full view and check details →', 17, TEAL),
          box(64, 2590, 1312, 220, DARK),
          text(90, 2636, 'Ready to choose your first job?', 30, '#fff', 700),
          text(90, 2676, 'Set up from source on Linux, then open erawan wizard.', 20, '#b9cce1'),
          button(90, 2714, 190, 'Read Quick Start'),
          button(298, 2714, 218, 'Download A4 overview', False),
          text(550, 2743, 'Two pages · overview and examples', 17, '#b9cce1'),
          text(64, 2870, 'Erawan · MIT ·', 17, MUTED), github(184, 2870, 17, MUTED),
          text(206, 2870, 'Source · User guide', 17, MUTED)]
    save('desktop.svg', 1440, 2910, p, 'Erawan desktop landing-page design: three workflows, matrix, wizard, verification')


def mobile():
    p = [text(24, 48, 'Erawan', 29, weight=700), text(272, 46, 'Guide', 16, TEAL),
         text(24, 116, 'See your files move.', 32, weight=700),
         text(24, 155, 'Know what was verified.', 28, weight=700),
         paragraph(24, 195, 'A visual terminal tool for backing up files, consolidating folders, and finding duplicates.', 40, 17, INK, 24),
         button(24, 271, 190, 'Read Quick Start'),
         text(24, 343, 'Linux · Development software', 15, MUTED),
         asset('watch-detail.svg', 16, 366, 358, 146, folder=ROOT),
         text(24, 534, 'Demo data · Enlarge full view →', 15, MUTED),
         text(24, 583, 'Pick your workflow', 24, weight=700)]
    for x, w, label in [(24, 94, 'Back up'), (126, 132, 'Consolidate'), (266, 100, 'Duplicates')]:
        p.append(button(x, 601, w, label, False, 14))
    p += [text(24, 697, 'VERSATILE', 13, TEAL, 700)]
    for i, (title, desc, examples, guide) in enumerate(WORKFLOWS):
        y = 720 + i * 464
        p += [box(16, y, 358, 444, CARD),
              box(16, y, 358, 4, ['#23a7c4', '#43b88c', '#9875e6'][i], 0),
              text(32, y + 42, title, 25, weight=700),
              paragraph(32, y + 76, desc, 37, 16, MUTED, 23)]
        for j, example in enumerate(examples):
            p.append(text(32, y + 137 + j * 25, '• ' + example, 16))
        p += [workflow_diagram(i, 30, y + 205, 330),
              text(32, y + 418, guide + ' →', 17, TEAL, 700)]
    y = 2140
    p += [text(24, y, 'Backup connectivity', 27, weight=700),
          paragraph(24, y + 34, 'Choose backup endpoints. Other workflows have different coverage.', 40, 16, MUTED, 23)]
    y += 94
    p += [box(16, y, 358, 40, DARK, 8),
          text(28, y + 26, 'Endpoint type', 16, '#fff', 700),
          text(257, y + 26, 'From', 15, '#fff', 700),
          text(321, y + 26, 'To', 15, '#fff', 700)]
    for i, (kind, source, dest, note) in enumerate(ENDPOINTS):
        row_y = y + 40 + i * 105
        p += [box(16, row_y, 358, 105, ROW_A if i % 2 == 0 else ROW_B, 0),
              paragraph(28, row_y + 25, kind, 26, 16, INK, 21),
              capability(250, row_y + 25, source, 14),
              capability(306, row_y + 25, dest, 14),
              paragraph(28, row_y + 71, note, 45, 14, MUTED, 19)]
    y += 920
    p += [paragraph(24, y, '* Local destinations: below a non-root mount. † Drive source verification is in progress.', 43, 14, MUTED, 21),
          text(24, y + 78, 'Routes, not a tested-pair certification.', 14, MUTED),
          text(24, y + 106, 'Read endpoint details →', 16, TEAL),
          paragraph(24, y + 140, '✓ supported · Planned = not yet · ? = validate your remote first · — not supported', 43, 14, INK, 21)]
    y += 220
    p += [text(24, y, 'VISUAL', 13, TEAL, 700),
          text(24, y + 38, 'Choose visually.', 29, weight=700),
          paragraph(24, y + 73, 'Choose your source, destination, and options with erawan wizard.', 40, 17, INK, 24),
          asset('wizard-choices.svg', 16, y + 126, 358, 150, folder=ROOT),
          text(24, y + 301, 'Current task menu · actual renderer', 14, MUTED),
          paragraph(24, y + 337, 'Backup / consolidation: review printed commands. Duplicates: scan, inspect groups, then review any changes.', 42, 16, MUTED, 23)]
    y += 460
    p += [text(24, y, 'VERIFIED', 13, TEAL, 700),
          text(24, y + 38, 'Copying finishes.', 29, weight=700),
          text(24, y + 74, 'Verification follows.', 29, weight=700),
          paragraph(24, y + 111, 'Follow verification as its own stage. Inspect the result before calling the job done.', 41, 16, MUTED, 23),
          asset('verification-excerpt.svg', 16, y + 170, 358, 146, folder=ROOT),
          text(24, y + 342, 'Demo data · Full verification view →', 15, TEAL),
          paragraph(24, y + 378, 'Content checks and metadata fidelity have different limits. Read the guide.', 42, 15, MUTED, 22)]
    y += 465
    p += [box(16, y, 358, 251, DARK),
          text(32, y + 42, 'Choose your first job.', 26, '#fff', 700),
          paragraph(32, y + 78, 'Set up from source on Linux, then open erawan wizard.', 37, 16, '#b9cce1', 24),
          button(32, y + 134, 190, 'Read Quick Start'),
          button(32, y + 190, 228, 'A4 overview · two pages', False),
          text(24, y + 294, 'Erawan · MIT ·', 15, MUTED), github(124, y + 294, 15, MUTED),
          text(145, y + 294, 'Source · User guide', 15, MUTED)]
    save('mobile.svg', 390, y + 330, p, 'Erawan mobile landing-page design: early workflow choices and readable backup matrix')
    # Show a small opening excerpt in the Markdown plan, with a link to all of it.
    doc = ET.parse(ROOT / 'mobile.svg').getroot()
    doc.set('viewBox', '0 0 390 1010')
    doc.set('overflow', 'hidden')
    (ROOT / 'mobile-opening.svg').write_text(ET.tostring(doc, encoding='unicode'))


def flows():
    p = [text(32, 44, 'VISITOR FLOW · EXAMPLES FIRST, THEN CHOICES AND ACTIONS', 22, weight=700),
         box(24, 82, 1132, 70, DARK),
         text(46, 124, 'Recognize a job → see its example → choose the matching workflow guide', 24, '#fff', 700)]
    routes = [
        ('Back up & watch', ['Choose source, destination, options', 'Review plan → start backup', 'Watch copy → inspect verification']),
        ('Compare & consolidate', ['Choose roots and KEEP', 'Review gaps → resolve conflicts', 'Apply → inspect verified result']),
        ('Find repeated files', ['Choose local roots → scan', 'Review groups, keeper, actions', 'Save → dry run → optional apply']),
    ]
    for i, (title, lines) in enumerate(routes):
        x = 24 + 382 * i
        p += [text(x + 160, 186, '↓', 28, TEAL), box(x, 205, 350, 190),
              text(x + 16, 244, title, 23, weight=700)]
        for j, line in enumerate(lines):
            p.append(text(x + 16, 284 + j * 36, line, 18))
    p += [text(32, 440, 'Supporting detail: backup matrix · wizard menu · verification explanation · full screenshots', 18, MUTED),
          text(32, 478, 'Page actions open guides or examples. File operations happen in the local application.', 18, MUTED)]
    save('visitor-flow.svg', 1180, 520, p, 'Visitor choices and resulting review, command, and verification states')
    p = [text(32, 42, 'DELIVERY FLOW · HOSTING DECISION STILL OPEN', 22, weight=700)]
    for i, (title, lines) in enumerate([
            ('Repository inputs', ['Page source + guides', 'Demo SVGs + A4 PDF']),
            ('Static site output', ['HTML + CSS + local assets', 'Review links and mobile behavior']),
            ('Selected host', ['GitHub Pages candidate', 'Or existing site hosting'])]):
        x = 24 + i * 382
        p += [box(x, 80, 350, 140, DARK), text(x + 18, 120, title, 25, '#fff', 700),
              text(x + 18, 158, lines[0], 18, '#b9cce1'), text(x + 18, 189, lines[1], 17, '#b9cce1')]
        if i < 2:
            p.append(text(x + 355, 159, '→', 24, TEAL, 700))
    p += [text(32, 268, 'Public launch: source review + public repository + verified host + working links', 19, TEAL, 700),
          text(32, 309, 'Then list on indri.studio and biohack.net. A dedicated domain can follow later.', 18, MUTED)]
    save('delivery-flow.svg', 1170, 350, p, 'Delivery flow: local source, static output, hosting, then project listings')


if __name__ == '__main__':
    detail_assets()
    desktop()
    mobile()
    flows()
    print('Rebuilt desktop, mobile, opening preview, verification excerpt, and flow diagrams.')
