#!/usr/bin/env python3
"""Export v5 replay frames from production renderers and disposable local operations.

No live backend access. Pass --output to choose the artifact directory.
Temporary paths are normalized to /demo; terminal input is scripted, not invented HTML.
"""
from pathlib import Path
from contextlib import ExitStack
from unittest.mock import patch
from html import escape
import argparse, curses, importlib.util, json, os, re, shlex, subprocess, sys, tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bin'))
import folder_ui, progress
spec = importlib.util.spec_from_file_location('visual', ROOT / 'scripts/render-progress-visuals.py')
visual = importlib.util.module_from_spec(spec); spec.loader.exec_module(visual)

class Screen(visual.Frame):
    def __init__(self, directory, scenario, prefix):
        super().__init__(140, 38)
        self.directory, self.scenario, self.prefix = directory, scenario, str(prefix)
        self.keys, self.strings, self.frames = [], [], []
        self.command = ''
        self.bold = set()
    def erase(self):
        self.cells = [[(' ', visual.FG, visual.BG) for _ in range(self.width)] for _ in range(self.height)]
        self.bold = set()
    def timeout(self, value): pass
    def refresh(self): pass
    def addnstr(self, y, x, value, limit, attr=0):
        value = str(value).replace(self.prefix, '/demo')
        super().addnstr(y, x, value, limit, attr)
        pair = (attr >> 8) & 255
        if pair and not attr & curses.A_REVERSE:
            color = {1:'#55ffff',2:'#ffff55',3:'#55ff55'}.get(pair,visual.FG)
            self.write(y,x,value[:limit],color)
        for col in range(x, min(self.width, x+len(value[:limit]))):
            if attr & curses.A_BOLD: self.bold.add((y,col))
            else: self.bold.discard((y,col))
    def capture(self, event='', gate=False, label=None):
        text = '\n'.join(''.join(c[0] for c in row).rstrip() for row in self.cells).rstrip()
        label = label or text.splitlines()[0]
        name = f'{self.scenario}-{len(self.frames):03}.svg'
        out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1512 874" role="img"><title>'+escape(label)+'</title><rect width="1512" height="874" fill="#101a29"/>']
        for y,row in enumerate(self.cells):
            for x,(char,fg,bg) in enumerate(row):
                if bg != visual.BG: out.append(f'<rect x="{x*10.8}" y="{y*23}" width="10.9" height="23" fill="{bg}"/>')
                if char != ' ': out.append(f'<text x="{x*10.8}" y="{y*23+18}" fill="{fg}" font-family="DejaVu Sans Mono,monospace" font-size="18" font-weight="{700 if (y,x) in self.bold else 400}">{escape(char)}</text>')
        out.append('</svg>')
        (self.directory/name).write_text(''.join(out))
        self.frames.append(dict(image=name, text=text, label=label, event=event, gate=gate, command=self.command, duration=900))
    def getch(self):
        if not self.keys: raise RuntimeError('Unexpected input: '+''.join(c[0] for c in self.cells[0]))
        key = self.keys.pop(0)
        event = {27:'Esc',10:'Enter'}.get(key, chr(key))
        self.capture(event, key in (ord('a'),ord('y'),ord('w'),10))
        return key
    def getstr(self,y,x,limit):
        value = self.strings.pop(0)
        self.addnstr(y,x,value,limit)
        self.capture(value.replace(self.prefix,'/demo')+' + Enter',True)
        return value.encode()
    def output(self, text, label, command, gate=False):
        self.erase(); self.command=command
        self.addnstr(0,0,label,139,curses.A_REVERSE|curses.A_BOLD)
        for y,line in enumerate(text.splitlines(),2):
            if y >= 37: raise RuntimeError('Output needs pagination: '+label)
            self.addnstr(y,0,line,139)
        self.capture(gate=gate,label=label)


def run(argv, env):
    result=subprocess.run(argv,capture_output=True,text=True,env=env)
    if result.returncode: raise RuntimeError(result.stdout+result.stderr)
    return result.stdout


def local(s, screen, base, env):
    source=base/'FROM'; keep=base/'KEEP'; source.mkdir(); keep.mkdir()
    def put(root,name,content):
        p=root/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(content* (1024*1024//len(content)+1)); os.utime(p,(1700000000,1700000000))
    sid=s['id']; duplicate=s['family']=='duplicates'
    if duplicate:
        run(['git','init','--quiet',str(base)],env)
        names={'D01':['Photos/IMG_0421.jpg','Imports/IMG_0421.jpg','Camera/IMG_0421.jpg'], 'D02':['Downloads/setup.iso','Downloads/setup-copy.iso'], 'D03':['Backup-1/photo.jpg','Backup-2/photo.jpg'], 'D04':['worktree-a/node_modules/.pnpm/store.bin','worktree-b/node_modules/.pnpm/store.bin']}[sid]
        for name in names: put(source,name,b'photograph')
        s['inputs']=[dict(role='SCAN ROOT',path='/demo/FROM',files=names),dict(role='REVIEW',path='Complete SHA-256 comparison',files=['Keeper and action selected in terminal'])]
        screen.command='erawan directories duplicates /demo/FROM --min-size 1M'
        screen.keys = [ord('k'), ord('j'),10] + ([] if sid=='D03' else [ord('a')]* (1 if sid=='D04' else 2)) + [ord('w'),27]
        screen.strings=[str(base/'reviewed.json')]
    else:
        put(source,'beach.jpg',b'beach'); put(source,'garden.raw',b'garden'); put(keep,'beach.jpg',b'beach')
        if sid=='C05': put(source,'sunrise.jpg',b'sunrise'); put(keep,'garden.raw',b'garden')
        if sid=='C16':
            (source/'beach.jpg').unlink(); (source/'garden.raw').unlink(); (keep/'beach.jpg').unlink()
            put(source,'proposal.pdf',b'incoming'); put(keep,'proposal.pdf',b'original')
        sources=[str(source)]
        if sid=='C02':
            other=base/'Drive'; other.mkdir(); put(other,'birthday.jpg',b'birthday'); sources.append(str(other))
        screen.command='erawan directories consolidate --keep /demo/KEEP --from /demo/FROM'+(' --from /demo/Drive' if sid=='C02' else '')
        s['inputs']=[dict(role='KEEP',path='/demo/KEEP',files=sorted(p.name for p in keep.iterdir())),dict(role='FROM',path='/demo/FROM'+(' + /demo/Drive' if sid=='C02' else ''),files=sorted(p.name for p in source.iterdir())+(['birthday.jpg'] if sid=='C02' else []))]
        screen.keys=([ord('2'),10,27] if sid=='C16' else [])+[ord('a'),ord('y'),27]
        screen.strings=['proposal-client-b.pdf'] if sid=='C16' else []
    s['commands']=[screen.command]
    def execute(scr, argv, title, *args):
        output=run([sys.executable,str(ROOT/'bin/folder_cli.py'),*argv],env)
        return True, output
    with ExitStack() as stack:
        stack.enter_context(patch.object(folder_ui,'_run_with_progress',execute))
        stack.enter_context(patch.object(folder_ui,'_build_projections',lambda screen,builder:builder()))
        for name in ('echo','noecho','curs_set'): stack.enter_context(patch.object(curses,name,lambda *args:None))
        stack.enter_context(patch.object(folder_ui.GradientCanvas,'paint',lambda g:screen.ansi(g.commands())))
        stack.enter_context(patch('size_gradient.truecolor_available',return_value=True))
        if duplicate: folder_ui.duplicates_screen(screen,[str(source)],'1M')
        else: folder_ui.merge_screen(screen,str(keep),sources)
    assert not screen.keys and not screen.strings
    if duplicate:
        report=base/'reviewed.json'
        argv=[str(ROOT/'bin/erawan'),'directories','duplicates','--apply',str(report)]
        command='erawan directories duplicates --apply /demo/reviewed.json'
        if sid=='D03':
            result=subprocess.run([*argv,'--dry-run'],capture_output=True,text=True,env=env)
            assert result.returncode==1 and 'no group' in result.stderr
            screen.output(result.stderr,'No actions marked · both backups retained',command+' --dry-run')
        else: screen.output(run([*argv,'--dry-run'],env),'Reviewed dry run',command+' --dry-run',True)
        if sid!='D03':
            screen.output(run(argv,env),'Applied reviewed changes',command)
            paths=[source/n for n in names]
            if sid=='D04': assert len({p.stat().st_ino for p in paths})==1 and all(p.stat().st_mode & 0o222 ==0 for p in paths)
            else: assert sum(p.exists() for p in paths)==1
        else: assert all((source/n).exists() for n in names)
    else:
        if sid=='C16': assert (keep/'proposal.pdf').read_bytes() != (keep/'proposal-client-b.pdf').read_bytes()
        else:
            for root in sources:
                for p in Path(root).iterdir(): assert p.read_bytes()==(keep/p.name).read_bytes()
    s['capture']='Production review screens · executed disposable local fixture'


def backup(s,screen,base):
    sid=s['id']; files=s['source']; total=sum(f['size'] for f in files)*1024**2; count=len(files)
    src='sftp-home:/srv/photos' if sid=='B06' else '/demo/Video' if sid=='B04' else '/demo/Photos'
    dst={'B01':'/demo/Archive/Photos','B04':'s3:example-backup/video','B06':'sftp-archive:/srv/photos','B15':'/demo/Archive/Photos'}[sid]
    options=' --window 22:00-07:00 --zone Asia/Bangkok' if sid=='B04' else ''
    command=f'erawan backup run {src} {dst} --job demo-{sid.lower()} --verify-mode content'+options
    watch=f'erawan backup watch --job demo-{sid.lower()}'
    s['commands']=[command,watch]; s['inputs']=[dict(role='SOURCE',path=src,files=[f"{f['name']} · {f['size']} MiB" for f in files]),dict(role='DESTINATION',path=dst,files=[f['name'] for f in s['dest']])]
    phases=([('waiting_for_window',0)] if sid=='B04' else [])+([('copy_batches',0)] if sid=='B15' else [])+[('copy_batches',i/8) for i in range(9)]+[('verify_content',i/8) for i in range(9)]+[('complete',1)]
    for n,(phase,fraction) in enumerate(phases):
        verifying=phase=='verify_content'; done=phase=='complete'; stopped=sid=='B15' and n==0
        already=len(s['dest']) if sid=='B15' else 0
        already_bytes=sum(f['size'] for f in s['dest'])*1024**2 if already else 0
        complete=int((count-already)*fraction)
        status=dict(phase=phase,source=src,destination=dst,catalog_total=count,catalog_index=count if verifying or done else already+complete,active_batch_files=count-already,transfers=4,checkers=8,exclusion_rules=0,verification_mode='content',pid=12345,updated='2026-11-14T16:00:00',completed='2026-11-14T16:01:00',window='22:00-07:00' if sid=='B04' else None,zone='Asia/Bangkok')
        (base/'status.json').write_text(json.dumps(status))
        scope=dict(included_files=count,included_bytes=total,processed_files=count if verifying or done else already,processed_bytes=total if verifying or done else already_bytes,excluded_files=0)
        stats=dict(bytes=int((total*2 if verifying else total-already_bytes)*fraction),elapsed=40,completed_files=0 if verifying else complete,checked_files=int(count*fraction) if verifying else 0,rates=[1048576*i for i in (2,3,2,4,5,4)],stalled=False)
        entries=[] if done or stopped or phase=='waiting_for_window' else [dict(name=f['name'],percent=int(fraction*100),rate=2097152,rates=[2,3,2,4,5]) for f in files]
        with ExitStack() as stack:
            for target,value in [('scope_snapshot',scope),('recent_batch_stats',stats),('runner_active',not stopped),('recent_checking',[]),('recent_files',(entries,[],[])),('scope_is_stale',False)]: stack.enter_context(patch.object(progress,target,return_value=value))
            for name in ('echo','noecho','curs_set','start_color','use_default_colors','init_pair','raw','noraw'):
                stack.enter_context(patch.object(curses,name,lambda *args:None))
            stack.enter_context(patch.object(curses,'color_pair',lambda n:n<<8))
            stack.enter_context(patch.object(curses,'wrapper',lambda run:run(screen)))
            stack.enter_context(patch.dict(os.environ,{'COLORTERM':'truecolor'}))
            stack.enter_context(patch.object(progress.os,'write',side_effect=lambda fd,data:screen.ansi(data.decode()) or len(data)))
            screen.command=command if stopped else watch
            screen.keys=[ord('q')]
            progress.watch_curses(base)
            screen.frames[-1].update(event='Rerun saved command' if stopped else '',gate=stopped,label='Interrupted job' if stopped else progress.phase_label(phase))
    s['capture']='Actual Erawan renderer · simulated job data · compressed time'


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--output',type=Path,default=ROOT/'docs/simulations/v5'); args=parser.parse_args(); args.output.mkdir(parents=True,exist_ok=True)
    scenarios=json.loads((ROOT/'docs/plans/2026-11-12-erawan-landing-page-visual-plan-v4/scenarios.json').read_text())
    result=[]
    for old in scenarios:
        s={k:old[k] for k in ('id','title','family','source','dest')}
        with tempfile.TemporaryDirectory(prefix='e5-') as temp:
            base=Path(temp); env={**os.environ,'XDG_STATE_HOME':str(base/'state'),'RCLONE_CONFIG':str(base/'empty.conf')}
            screen=Screen(args.output,s['id'],base)
            if s['family']=='backup': backup(s,screen,base)
            else: local(s,screen,base,env)
            s['frames']=screen.frames
        for key in ('source','dest'): del s[key]
        result.append(s); print(s['id'],len(s['frames']),'frames',flush=True)
    revision=run(['git','-C',str(ROOT),'rev-parse','HEAD'],os.environ).strip()
    (args.output/'replays.json').write_text(json.dumps(dict(version=5,revision=revision,normalization='Temporary fixture prefix → /demo; scripted input; captured terminal grid 140 × 38',scenarios=result),ensure_ascii=False,indent=2)+'\n')

if __name__=='__main__': main()
