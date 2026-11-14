"""Build compact, responsive v6 layout mockups around captured Erawan frames."""
from pathlib import Path
from html import escape
import json
import re

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
DATA = json.loads((ROOT/'docs/simulations/v5/replays.json').read_text())
SCENARIO = next(s for s in DATA['scenarios'] if s['id']=='C05')
# Use one genuine terminal frame, cropped to its final nonblank cells and rows.
frame = SCENARIO['frames'][-1]
lines = frame['text'].splitlines()
rows = max(i+1 for i, line in enumerate(lines) if line.strip())
cols = max(len(line.rstrip()) for line in lines)
cols = min(140, cols+3)   # three columns of right padding
rows += 2               # retain two rows of bottom padding
svg = (ROOT/'docs/simulations/v5'/frame['image']).read_text()
svg = re.sub(r'viewBox="0 0 1512 874"', f'viewBox="0 0 {cols*10.8+20} {rows*23+20}"', svg, count=1)
svg = re.sub(r'<rect width="1512" height="874"', f'<rect width="{cols*10.8+20}" height="{rows*23+20}"', svg, count=1)
(HERE/'terminal-crop.svg').write_text(svg)
terminal_markup = re.search(r'<svg\b[^>]*>(.*)</svg>', svg, re.S).group(1)

BACKUP = next(s for s in DATA['scenarios'] if s['id']=='B01')['frames'][-1]
backup_lines = BACKUP['text'].splitlines()
backup_rows = max(i+1 for i,line in enumerate(backup_lines) if line.strip()) + 2
backup_cols = max(len(line.rstrip()) for line in backup_lines) + 3
backup_svg = (ROOT/'docs/simulations/v5'/BACKUP['image']).read_text()
backup_svg = re.sub(r'viewBox="0 0 1512 874"', f'viewBox="0 0 {backup_cols*10.8+20} {backup_rows*23+20}"', backup_svg, count=1)
backup_svg = re.sub(r'<rect width="1512" height="874"', f'<rect width="{backup_cols*10.8+20}" height="{backup_rows*23+20}"', backup_svg, count=1)
(HERE/'terminal-backup-crop.svg').write_text(backup_svg)
backup_terminal_markup = re.search(r'<svg\b[^>]*>(.*)</svg>', backup_svg, re.S).group(1)

INK='#f5f0e8'; MUTED='#c8c0b8'; PANEL='#4a4641'; ROW='#45403b'; ACCENT='#b8ef00'; TEAL='#55c8d5'; BG='#3d3833'
TERM_TEXT='#f6bd60'
def txt(x,y,value,size=18,color=INK,weight=400):
    return f'<text x="{x}" y="{y}" fill="{color}" font-family="Arial,sans-serif" font-size="{size}" font-weight="{weight}">{escape(value)}</text>'
def terminal_txt(x,y,value,size=11,color=TERM_TEXT):
    return f'<text x="{x}" y="{y}" fill="{color}" font-family="ui-monospace,monospace" font-size="{size}">{escape(value)}</text>'
def box(x,y,w,h,fill=PANEL,stroke='none',radius=10):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{fill}" stroke="{stroke}"/>'
def mockup(mobile, backup=False):
    width=390 if mobile else 1440; pad=16 if mobile else 92; inner=width-2*pad
    pieces=[box(0,0,width,990 if mobile else 800,BG,radius=0)]
    if not mobile:
        pieces.extend([txt(32,34,'INDRI',21,'#1c2510',700),box(0,0,width,48,ACCENT,radius=0)])
    y=32 if mobile else 88
    heading='BACK UP & WATCH' if backup else 'COMPARE & CONSOLIDATE'
    subheading='Photos to USB · automatic replay' if backup else 'Four examples · automatic replay'
    pieces += [txt(pad,y,heading,12,MUTED,700),txt(pad,y+28,subheading,20,INK,700)]
    y+=43
    labels=(['Photos→USB','Overnight','SFTP','Resume'] if backup else ['Old laptop','Scattered photos','Partial copy','Conflicting files'])
    gap=6; chip=(inner-gap*3)/4
    selected=0 if backup else 2
    for i,label in enumerate(labels):
        active=i==selected
        x=pad+i*(chip+gap); pieces.append(box(x,y,chip,38,ACCENT if active else ROW,radius=5))
        pieces.append(txt(x+7,y+24,f'{i+1} {label}',11,'#1c2510' if active else INK,700 if active else 400))
    pieces.append(txt(pad,y+59,f'Auto-playing {selected+1} of 4 · loops through this section',12,MUTED)); y+=75
    if mobile:
        input_label='📁 Photos  →  💾 Archive/Photos' if backup else '📁 KEEP /demo/KEEP  →  FROM /demo/FROM'
        pieces += [box(pad,y,inner,38),txt(pad+10,y+24,input_label,13,INK)]; y+=44
        if backup:
            command_lines=['$ erawan backup run \\', '    /demo/Photos \\', '    /demo/Archive/Photos \\', '    --job demo-b01 \\', '    --verify-mode content']
            box_h=98; first_y=29
        else:
            command_lines=['$ erawan directories consolidate \\', '    --keep /demo/KEEP \\', '    --from /demo/FROM']
            box_h=68; first_y=29
        pieces.append(box(pad,y,inner,box_h,'#101a29'))
        pieces.extend([txt(pad+9,y+15,'●',7,'#e66b76'),txt(pad+19,y+15,'●',7,'#eab94e'),txt(pad+29,y+15,'●',7,'#54c99a'),terminal_txt(pad+43,y+15,'COMMAND',8,'#aab8c8')])
        pieces.extend(terminal_txt(pad+9,y+first_y+i*14,line) for i,line in enumerate(command_lines))
        y+=box_h+6
    else:
        half=(inner-8)/2
        pieces += [box(pad,y,half,46),txt(pad+12,y+28,'📁 KEEP /demo/KEEP  ·  beach.jpg, garden.raw',14,INK),box(pad+half+8,y,half,46),txt(pad+half+20,y+28,'📁 FROM /demo/FROM  ·  beach.jpg, garden.raw, sunrise.jpg',14,INK)]; y+=52
        pieces += [box(pad,y,inner,42,'#101a29'),terminal_txt(pad+12,y+27,'$ erawan directories consolidate --keep /demo/KEEP --from /demo/FROM',13)]; y+=51
    caption='B01 · Backup · content verification' if backup else 'C05 · Finish a partial copy · verified result'
    details='Photos → Archive/Photos' if backup else '1 new file copied · 3 files verified · 0 conflicts'
    pieces += [txt(pad,y+17,caption,14,TEAL,700),txt(pad,y+38,details,12,MUTED)]; y+=48
    terminal_cols, terminal_rows=(backup_cols,backup_rows) if backup else (cols,rows)
    scale=min(inner/(terminal_cols*10.8+20),.86 if not mobile else .92)
    image_w=(terminal_cols*10.8+20)*scale; image_h=(terminal_rows*23+20)*scale
    viewbox_w, viewbox_h=terminal_cols*10.8+20, terminal_rows*23+20
    markup=backup_terminal_markup if backup else terminal_markup
    pieces += [box(pad,y,inner,image_h,'#101a29',TEAL,6),f'<svg x="{pad}" y="{y}" width="{image_w}" height="{image_h}" viewBox="0 0 {viewbox_w} {viewbox_h}" preserveAspectRatio="xMinYMin meet">{markup}</svg>']
    y+=image_h+18
    pieces += [txt(pad,y,'The demo advances while this section is visible.',12,MUTED)]
    height=y+30
    title='Compact mobile mockup' if mobile else 'Compact desktop mockup'
    (HERE/('mobile.svg' if mobile else 'desktop.svg')).write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{title}">'+''.join(pieces)+'</svg>')
mockup(False);mockup(True)
consolidate_phone=(HERE/'mobile.svg').read_text()
mockup(True, backup=True)
backup_phone=(HERE/'mobile.svg').read_text().replace('Compact mobile mockup','Phone mockup · backup gallery')
(HERE/'mobile-backup.svg').write_text(backup_phone)
(HERE/'mobile.svg').write_text(consolidate_phone)
print(f'Actual terminal frame cropped from 140 × 38 cells to {cols} × {rows} cells (3 right and 2 bottom padding).')
