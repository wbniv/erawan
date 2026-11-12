#!/usr/bin/env python3
"""Export the real progress/size-view renderers as SVG using labelled demo data.

No real transfer, source scan, network request, or credential access occurs.
Run: python3 scripts/render-progress-visuals.py
"""
from contextlib import ExitStack
from html import escape
from pathlib import Path
import curses
import json
import re
import sys
import tempfile
from unittest.mock import patch
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bin'))
import progress
import browser
from size_gradient import GradientCanvas
from size_tree import Node, Snapshot

OUT = ROOT / 'docs/images/quick-start'
FG, BG = '#dce6f4', '#101a29'


class Frame:
    """Cell buffer for curses draw calls and the renderer's ANSI overlays."""
    def __init__(self, width, height):
        self.width, self.height = width, height
        self.cells = [[(' ', FG, BG) for _ in range(width)] for _ in range(height)]

    def getmaxyx(self):
        return self.height, self.width

    def addnstr(self, row, column, value, limit, attr=0):
        foreground, background = ('#f5f9ff', '#29435b') if attr & curses.A_REVERSE else (FG, BG)
        self.write(row, column, value[:limit], foreground, background)

    def write(self, row, column, value, foreground=FG, background=BG):
        for char in value:
            if 0 <= row < self.height and 0 <= column < self.width:
                self.cells[row][column] = (char, foreground, background)
            column += 2 if unicodedata.east_asian_width(char) in ('W', 'F') else 1

    def ansi(self, value):
        row = column = 0
        foreground, background = FG, BG
        saved = (0, 0, foreground, background)
        tokens = re.split(r'(\x1b\[[0-9;]*[Hm]|\x1b[78])', value)
        for token in tokens:
            if token == '\x1b7':
                saved = row, column, foreground, background
            elif token == '\x1b8':
                row, column, foreground, background = saved
            elif token.startswith('\x1b['):
                args = [int(v or 0) for v in token[2:-1].split(';')]
                if token.endswith('H'):
                    row, column = args[0] - 1, args[1] - 1
                elif args == [0]:
                    foreground, background = FG, BG
                elif args[:2] in ([38, 2], [48, 2]):
                    color = '#%02x%02x%02x' % tuple(args[2:5])
                    if args[0] == 38: foreground = color
                    else: background = color
            elif token:
                self.write(row, column, token, foreground, background)
                column += len(token)

    def save(self, name, title, crop=0):
        cell_w, cell_h = 10.8, 23
        width, height = (self.width-crop)*cell_w+48, self.height*cell_h+100
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title"><title id="title">{escape(title)}</title>',
               f'<rect width="{width}" height="{height}" rx="18" fill="{BG}"/>',
               '<circle cx="28" cy="25" r="5" fill="#ea7181"/><circle cx="46" cy="25" r="5" fill="#e5bc62"/><circle cx="64" cy="25" r="5" fill="#65c7a0"/>',
               f'<text x="90" y="31" fill="#9fb2cc" font-family="DejaVu Sans,Arial,sans-serif" font-size="16">{escape(title)} · demo data</text>']
        for y, row in enumerate(self.cells):
            for x, (char, foreground, background) in enumerate(row[crop:]):
                px, py = 24+x*cell_w, 58+y*cell_h
                if background != BG:
                    out.append(f'<rect x="{px:.1f}" y="{py-17}" width="{cell_w+.1}" height="{cell_h+.1}" fill="{background}"/>')
                if char != ' ':
                    out.append(f'<text x="{px:.1f}" y="{py}" fill="{foreground}" font-family="DejaVu Sans Mono,monospace" font-size="18">{escape(char)}</text>')
        out.append('</svg>\n')
        (OUT/name).write_text(''.join(out))


def watch(phase, name, *, compact=False):
    verifying = phase == 'verify_content'
    mib = 1024**2
    scope = dict(included_files=240, included_bytes=800*mib,
                 processed_files=240 if verifying else 118,
                 processed_bytes=800*mib if verifying else 370*mib,
                 excluded_files=18)
    stats = dict(bytes=1168*mib if verifying else 174*mib, elapsed=45,
                 completed_files=0 if verifying else 44, checked_files=172 if verifying else 0,
                 rates=[8*mib,11*mib,14*mib,12*mib,17*mib,15*mib,19*mib,21*mib,18*mib,23*mib],
                 stalled=False)
    status = dict(phase=phase,source='/demo/Photos',destination='/demo/Archive/Photos',
                  catalog_total=258,catalog_index=258 if verifying else 136,
                  active_batch_files=80,transfers=4,checkers=8,
                  exclusion_rules=6,verification_mode='content',pid=12345,
                  updated='2026-11-12T16:00:00',batch_started='2026-11-12T16:00:00',
                  verification_started='2026-11-12T16:00:00')
    entries=[dict(name='2026/Chiang-Mai/temple.raw',percent=76,rate=7*mib,rates=[1,2,3,4,5,7,6,8,9,8,10,11]),
             dict(name='2026/Bangkok/garden.raw',percent=43,rate=6*mib,rates=[1,1,2,3,4,3,5,4,6,7,6,8]),
             dict(name='2025/Coast/sunrise.jpg',percent=91,rate=5*mib,rates=[4,4,5,4,5,6,7,6,8,7,8,9])]
    with tempfile.TemporaryDirectory(prefix='erawan-render-demo-') as directory, ExitStack() as stack:
        state=Path(directory); (state/'status.json').write_text(json.dumps(status))
        for target, value in [('scope_snapshot',scope),('recent_batch_stats',stats),
                              ('runner_active',True),('recent_checking',[]),
                              ('recent_files',(entries,[('16:00','2025/Coast/harbour.jpg')],[]))]:
            stack.enter_context(patch.object(progress,target,return_value=value))
        rows=progress.display(state).splitlines()
    if compact:
        rows = [line for line in rows if (
            line.startswith(('Eligible paths', 'Eligible bytes', 'Phase:', 'Transfer rate'))
            or 'Final exclusion cleanup' in line
            or 'Copying from source' in line
            or line.lstrip().startswith(('↑', '↗', '→')) and '%' in line)]
    width=90 if compact else max(106,max(len(line) for line in rows)+3)
    frame=Frame(width,len(rows)+2)
    frame.addnstr(0,0,'Erawan backup progress',width-1,curses.A_REVERSE)
    for y,line in enumerate(rows,1): frame.addnstr(y,0,line,width-1)
    chunks=[]
    with patch.object(progress.os,'write',side_effect=lambda fd,data: chunks.append(data) or len(data)):
        progress.paint_truecolor_bars(rows,0,len(rows),width,0)
    frame.ansi(b''.join(chunks).decode())
    frame.save(name,'Destination verification' if verifying else 'Live backup progress')


def size_view():
    gib=1024**3
    def branch(name, parts):
        children=[Node(label,'/demo/Photos/'+name+'/'+label,True,int(size*gib)) for label,size in parts]
        return Node(name,'/demo/Photos/'+name,True,sum(n.size for n in children),children)
    children=[branch('Travel',[('Thailand',28),('Japan',20)]),
              branch('Family',[('2026',15),('2025',13)]),
              branch('Projects',[('Garden',14),('Studio',10)]),
              branch('Phone',[('Camera',12),('Screenshots',8)])]
    root=Node('Photos','/demo/Photos',True,sum(n.size for n in children),children)
    snapshot=Snapshot(root,8400,16,'2026-11-12T16:00:00',root.size)
    frame=Frame(150,23); gradient=GradientCanvas(150,23,enabled=True)
    browser.draw_size_view(frame,snapshot,0,'tree',False,2,21,150,gradient)
    frame.ansi(gradient.commands())
    frame.save('gradient-size-map.svg','Browser size tree and treemap',crop=44)


if __name__=='__main__':
    OUT.mkdir(parents=True,exist_ok=True)
    watch('copy_batches','gradient-copy-progress.svg')
    watch('copy_batches','gradient-watch-excerpt.svg',compact=True)
    watch('verify_content','gradient-verification.svg')
    size_view()
    print('Exported four real-renderer SVG frames using labelled demo data.')
