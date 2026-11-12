#!/usr/bin/env python3
"""Rebuild Quick Start SVG diagrams and real CLI output using disposable local data.

No network, cloud credentials, or user files are used. Captured temporary paths
are displayed as /demo for readability. Run from any working directory.
"""
from pathlib import Path
from html import escape
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'docs/images/quick-start'
CLI = ROOT / 'bin/erawan'


def text(x, y, value, size=18, color='#24364b', weight='400', mono=False):
    font = 'DejaVu Sans Mono,monospace' if mono else 'DejaVu Sans,Arial,sans-serif'
    return f'<text x="{x}" y="{y}" font-family="{font}" font-size="{size}" fill="{color}" font-weight="{weight}">{escape(value)}</text>'


def rect(x, y, w, h, fill, stroke='none', radius=14):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{fill}" stroke="{stroke}"/>'


def arrow(x1, y1, x2, y2, color='#64748b'):
    return f'<path d="M{x1} {y1} L{x2} {y2}" stroke="{color}" stroke-width="3" marker-end="url(#arrow)"/>'


def save(name, title, height, parts):
    content = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 {height}" role="img" aria-labelledby="title"><title id="title">{escape(title)}</title><defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0 0 L8 4 L0 8" fill="#64748b"/></marker></defs>'
    content += rect(0, 0, 1080, height, '#f5f7fb') + ''.join(parts) + '</svg>\n'
    (OUT / name).write_text(content)


def diagrams():
    p=[text(32,42,'WHAT WOULD YOU LIKE TO DO?',16,'#50647e','700')]
    for x,color,num,title,lines,command in (
        (24,'#007f86','01','Back up',['One source → a dedicated destination','Copy, then verify the destination.'],'erawan wizard'),
        (380,'#245ec7','02','Consolidate',['Selected folders → one KEEP folder','Review, copy missing files, verify.'],'erawan directories consolidate'),
        (736,'#b54561','03','Find duplicates',['Repeated content → reviewed groups','Scan first; choose actions later.'],'erawan directories duplicates')):
        p += [rect(x,64,320,212,'#fff','#dce3ee'),rect(x+16,80,46,32,color),text(x+25,103,num,18,'#fff','700'),text(x+16,146,title,27,color,'700')]
        p += [text(x+16,180,lines[0],14),text(x+16,204,lines[1],14),text(x+16,246,command,12,'#50647e',mono=True)]
    p += [text(32,312,'Start with a read-only preview. Source removal needs a separate choice.',18,'#50647e')]
    save('choose-workflow.svg','Three routes: backup, consolidation, and duplicate scan',342,p)

    p=[text(32,42,'BACKUP: THE SCREEN IS PART OF THE WORKFLOW',16,'#50647e','700')]
    steps=[('1','Choose','Source + dedicated destination','#007f86'),('2','Preview','Read the plan before running','#245ec7'),('3','Watch','Follow copy and verification','#007f86'),('4','Finish','Check the completed status','#245ec7')]
    for i,(n,title,detail,color) in enumerate(steps):
        x=24+i*267
        p += [rect(x,68,246,132,'#fff','#dce3ee'),text(x+17,101,n+'  '+title,22,color,'700'),text(x+17,133,detail,12),text(x+17,168,('wizard','backup plan','backup watch','backup status')[i],15,'#50647e',mono=True)]
        if i<3:p.append(arrow(x+247,133,x+265,133))
    p += [rect(24,223,1032,71,'#e5f4f1'),text(44,251,'Watch both stages: copying bytes is followed by destination verification.',17,'#00665f','700'),text(44,276,'Leaving the watcher keeps the backup running. The wizard itself starts no backup.',15,'#00665f')]
    save('backup-workflow.svg','Choose source and destination, preview, watch, then check completed status',320,p)

    p=[text(32,42,'CONSOLIDATE: CHOOSE ONE PLACE TO KEEP',16,'#50647e','700')]
    columns=[(24,'KEEP · archive','#007f86',[('beach.jpg','already retained'),('notes.txt','already retained')]),(382,'FROM · laptop','#245ec7',[('beach.jpg','same verified content'),('garden.jpg','missing from KEEP')]),(740,'FROM · drive','#b54561',[('notes.txt','same verified content'),('birthday.jpg','missing from KEEP')])]
    for x,title,color,files in columns:
        p += [rect(x,65,316,150,'#fff','#dce3ee'),text(x+16,98,title,22,color,'700')]
        for i,(name,note) in enumerate(files):
            p += [text(x+16,132+i*47,name,17,mono=True),text(x+16,151+i*47,note,12,'#64748b')]
    p += [arrow(538,226,538,265),text(576,249,'review → --apply → verify',18,'#50647e'),rect(24,284,1032,150,'#fff','#a9d5cd'),text(44,319,'KEEP · archive after verified apply',23,'#007f86','700')]
    for i,(name,note) in enumerate([('beach.jpg','kept'),('notes.txt','kept'),('garden.jpg','copied + verified'),('birthday.jpg','copied + verified')]):
        x=44+i*252
        p += [text(x,360,name,17,mono=True),text(x,387,note,14,'#007f86')]
    p += [text(32,468,'FROM folders stay in place. Existing KEEP files are not overwritten.',18,'#50647e'),text(32,495,'Different content at the same path is a conflict to review.',16,'#50647e')]
    save('consolidation-example.svg','Before and after: two missing files join two files already in KEEP; source folders remain',522,p)

    p=[text(32,42,'DUPLICATES: SAME BYTES CAN HAVE DIFFERENT NAMES',16,'#50647e','700')]
    for i,(name,where) in enumerate([('beach.jpg','photos/'),('holiday.jpg','downloads/'),('beach-copy.jpg','old-drive/')]):
        x=24+i*356
        p += [rect(x,66,320,112,'#fff','#dce3ee'),text(x+16,99,where,16,'#64748b'),text(x+16,129,name,20,mono=True),text(x+16,154,'same full SHA-256',14,'#007f86')]
    p += [text(32,215,'Scan → inspect the group → choose the kept copy → save a reviewed report',19,'#245ec7','700')]
    for x,title,note,color in [(24,'Leave unmarked','Keep all copies as they are.','#50647e'),(380,'Link','Share data blocks; linked files are read-only.','#007f86'),(736,'Delete','Remove reviewed extra copies; keeper stays.','#b54561')]:
        p += [rect(x,242,320,88,'#fff','#dce3ee'),text(x+16,274,title,21,color,'700'),text(x+16,305,note,12,color)]
    p += [text(32,367,'The scan changes nothing. Preview with --dry-run before applying marked actions.',17,'#50647e')]
    save('duplicates-example.svg','Three identical files form a verified group; leave unchanged, link, or delete reviewed copies',392,p)


def terminal(name, title, output):
    lines=output.strip().splitlines()
    width=max(100,max(map(len,lines)))
    # Preserve every output line; choose a compact readable monospace size.
    size=min(17,1000/(width*.61)); step=size*1.55
    height=90+step*len(lines)
    p=[rect(18,18,1044,height-36,'#111c2d'),text(42,52,title,18,'#a7c7f8','700')]
    for i,line in enumerate(lines):
        color='#b6e4d8' if ('read-only' in line.lower() or 'No files were changed' in line) else '#e3eaf5'
        p.append(text(42,84+i*step,line,size,color,mono=True))
    save(name,title,height,p)


def captures():
    with tempfile.TemporaryDirectory(prefix='erawan-guide-') as directory:
        demo=Path(directory); photos=demo/'photos'; archive=demo/'archive'
        photos.mkdir(); archive.mkdir()
        (photos/'beach.jpg').write_bytes(b'Erawan beach example\n'*65536)
        (photos/'garden.jpg').write_bytes(b'Erawan garden example\n'*65536)
        downloads=demo/'downloads'; downloads.mkdir()
        (downloads/'holiday.jpg').write_bytes((photos/'beach.jpg').read_bytes())
        (downloads/'garden-copy.jpg').write_bytes((photos/'garden.jpg').read_bytes())
        env=dict(os.environ,XDG_STATE_HOME=str(demo/'state'),NO_COLOR='1')
        result=subprocess.run([str(CLI),'directories','duplicates',str(photos),str(downloads),'--text','--limit','2'],capture_output=True,text=True,check=True,env=env,cwd=ROOT)
        terminal('duplicates-output.svg','Erawan · real duplicate-scan output',result.stdout.replace(str(demo),'/demo'))
        result=subprocess.run([str(CLI),'backup','plan',str(photos),str(archive)],capture_output=True,text=True,check=True,env=env,cwd=ROOT)
        # A compact capture of actual plan summary plus exact action rows.
        summary='\n'.join(line for line in result.stderr.splitlines() if line.split('\t')[0] in ('SOURCE','DEST','VERIFICATION_MODE','COPY_OR_SKIP','VERIFY','SOURCE_DELETE_CANDIDATE'))
        terminal('backup-preview.svg','Erawan · real backup preview',summary.replace(str(demo),'/demo').expandtabs(22)+'\n\n'+result.stdout.expandtabs(18))


if __name__=='__main__':
    OUT.mkdir(parents=True,exist_ok=True)
    diagrams()
    captures()
    print('Rebuilt six Quick Start SVG assets; all disposable fixture files removed.')
