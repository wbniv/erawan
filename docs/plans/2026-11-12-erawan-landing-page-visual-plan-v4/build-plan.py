"""Build v4's self-contained simulation data and diagram-led planning document."""
from pathlib import Path
import json
from html import escape
import textwrap

ROOT=Path(__file__).resolve().parent

def file(name,size=40,hash='A',**kw):return dict(name=name,size=size,hash=hash,**kw)
def stage(label,kind,caption,duration=2400):return dict(label=label,kind=kind,caption=caption,duration=duration)
def stages(kind,review,extra=None):
 if kind=='duplicates':
  return [stage('Before','before','Independent files occupy separate storage.'),stage('Full-hash groups','scan','The example reads complete file content before grouping matches.',3200),stage('Review','review',review,0),stage('Dry run','dryrun','Review the exact marked actions before the simulated apply.'),stage('Apply','apply','Apply only the action approved in this demonstration.',3200),stage('Result','done','Inspect the retained paths and the resulting storage relationship.',0)]
 rows=[stage('Before','before','Inspect the selected source and destination.'),stage('Review','review',review,0)]
 if extra:rows.append(extra)
 rows += [stage('Copy','copy','Selected files are copied; content verification follows.',4200),stage('Verify','verify','Read back the retained content in a separate verification stage.',3400),stage('Result','done','Inspect the verified result of this illustrative job.',0)]
 return rows

CASES=[]
def add(id,title,family,left,right,source,dest,review,note,**kwargs):
 row=dict(id=id,title=title,family=family,left=left,right=right,source=source,dest=dest,note=note,stages=stages(family,review,kwargs.pop('extra',None)),**kwargs)
 CASES.append(row)
add('B01','Give photos a second home','backup','Laptop /Photos','Mounted USB /Photos',[file('beach.jpg',40,'A'),file('garden.raw',120,'B'),file('sunrise.jpg',80,'C')],[], 'Copy the three selected photos to a dedicated directory on the mounted USB disk.','Local backup destination: a dedicated directory below a non-root mount.')
add('B04','See the overnight upload','backup','Local /Video','S3 bucket /video',[file('interview.mov',180,'A'),file('cutaway.mov',60,'B')],[], 'Use the 22:00–07:00 window and a chosen rate limit for this already-started job.','The clock is compressed for the demo. A run window does not launch recurring jobs.',extra=stage('Wait for window','waiting','21:55 → 22:00. Copying starts when the permitted window opens.',3600))
add('B06','One SFTP server to another','backup','SFTP A /srv/photos','SFTP B /srv/archive',[file('temple.raw',120,'A'),file('garden.jpg',40,'B'),file('coast.jpg',80,'C')],[], 'Review both configured SFTP remotes and the reported uncertainty about original filesystem attributes.','SFTP → SFTP uses the rclone route through Erawan; this is not the local-source-only rsync mode.',relay=True)
add('B15','Resume an interrupted job','backup','Saved photo backup','Same bound destination',[file('beach.jpg',40,'A'),file('garden.raw',120,'B'),file('sunrise.jpg',80,'C')],[file('beach.jpg',40,'A')], 'Keep the completed file and resume the same job. This example restarts its interrupted file from the beginning.','Completed files remain; interrupted-file behaviour depends on transport. No universal byte-level resume claim.',resume=True)
add('C01','Bring in the old laptop','consolidate','Old laptop /Documents','Local KEEP /Archive',[file('notes.txt',5,'A'),file('contract.pdf',10,'B'),file('sketch.png',25,'C')],[file('notes.txt',5,'A')], 'KEEP already has notes.txt. Copy contract.pdf and sketch.png, then verify retained content.','File consolidation does not migrate application settings.')
add('C02','Gather scattered photos','consolidate','USB A + USB B','Local KEEP /Photos',[file('beach.jpg',40,'A',origin='USB A'),file('garden.jpg',40,'B',origin='USB A'),file('beach.jpg',40,'A',origin='USB B'),file('birthday.jpg',40,'C',origin='USB B')],[file('beach.jpg',40,'A')], 'Choose the local KEEP. The shared beach.jpg needs no extra copy; add the two missing photos.','Selected roots do not overlap. Both source collections remain in place.')
add('C05','Finish a partial copy','consolidate','Original collection','Part-filled local KEEP',[file('01.jpg',40,'A'),file('02.jpg',40,'B'),file('03.jpg',40,'C'),file('04.jpg',40,'D')],[file('01.jpg',40,'A'),file('02.jpg',40,'B')], 'The first two files already match. Copy only 03.jpg and 04.jpg before verification.','A same-path file with different content would remain a conflict.')
add('C16','Keep both conflicting files','consolidate','FROM /Documents','Local KEEP /Archive',[file('proposal.pdf',10,'B')],[file('proposal.pdf',10,'A')], 'The same filename has different content. Choose a fresh destination name for the incoming version.','This demonstration requires an explicit new name; it does not choose a newest or better version.',resolution=True)
add('D01','Repeated camera imports','duplicates','Selected local roots','Retained paths',[file('Photos/beach.jpg',40,'A'),file('Imports/IMG_0421.jpg',40,'A'),file('Downloads/beach-copy.jpg',40,'A')],[], 'Choose the organized copy to keep. Review deletion of the other two byte-identical copies.','Full-hash equality is not visual similarity. The apply and its journal are simulated.',action='delete')
add('D02','Downloads saved twice','duplicates','Selected download folders','Retained paths',[file('Downloads/setup.iso',800,'A'),file('Old/setup (1).iso',800,'A')],[], 'Choose one installer to retain, then inspect the dry run before applying the demo deletion.','The files are already local. This simulation neither downloads nor deletes anything.',action='delete')
add('D03','Repeats in backup folders','duplicates','Two local backup folders','Retained paths',[file('Backup-1/photo.jpg',40,'A'),file('Backup-2/photo.jpg',40,'A')],[], 'These copies may be intentional backups. Choose whether to retain both or review removal of one.','Keeping independent backups is a valid outcome: identical content does not automatically mean clutter.',action='retain',redundancy=True)
add('D04','Copies across worktrees','duplicates','Eligible local worktree assets','Paths and shared content',[file('Worktree-A/assets/model.bin',240,'A'),file('Worktree-B/assets/model.bin',240,'A')],[], 'The example files pass same-filesystem, ownership, mode and attribute checks. Review replacing the extra copy with a hard link.','Both paths remain, one inode supplies the content, and linked files become read-only. Git-tracked deletion is not offered.',action='link')
(ROOT/'scenarios.json').write_text(json.dumps(CASES,indent=2)+'\n')

def t(x,y,s,size=18,c='#192b42',bold=False):return f'<text x="{x}" y="{y}" font-family="Arial,sans-serif" font-size="{size}" fill="{c}" font-weight="{700 if bold else 400}">{escape(s)}</text>'
def box(x,y,w,h,c='#e3edf2'):return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{c}"/>'
def para(x,y,s,n=29,size=16,c='#52667b',lh=23):return ''.join(t(x,y+i*lh,line,size,c) for i,line in enumerate(textwrap.wrap(s,n,break_long_words=False)))
def save(name,w,h,body,title):
 (ROOT/name).write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title,quote=True)}"><title>{escape(title)}</title>'+box(0,0,w,h,'#f4f8fa')+''.join(body)+'</svg>\n')

for c in CASES:
 before=f'{c["left"]}: {len(c["source"])} files. '+(f'{c["right"]}: {len(c["dest"])} already present.' if c['family']!='duplicates' else 'Separate file copies; no changes yet.')
 review=next(s['caption'] for s in c['stages'] if s['kind']=='review')
 if c['family']=='duplicates':
  act={'retain':'Review the intention to retain both independent backups.','delete':'Dry run → apply only the marked extra copies.','link':'Dry run → eligible extra path shares the retained inode.'}[c['action']]
  result={'retain':'Both paths and both independent copies remain. No bytes reclaimed.','delete':'Chosen keeper remains. Removed paths and journal shown as demo outcomes.','link':'Two paths → one inode. Read-only linked content; journal records the action.'}[c['action']]
 else:
  act='Copy missing files → separate content verification. Existing KEEP files are not overwritten.' if c['family']=='consolidate' else 'Copy the reviewed selection → separate verification.'
  if c.get('resolution'):act='Copy as proposal-client-b.pdf → verify. Original proposal.pdf remains unchanged.'
  if c.get('resume'):act='Keep the completed beach.jpg. Copy the remaining two files, then verify all three.'
  if c['id']=='B04':act='Wait until simulated 22:00 → copy → verify. Time is compressed.'
  result='Inspect the retained files and the completed verification state. Source files remain.'
 body=[t(24,39,c['id']+' · '+c['title'],26,bold=True),t(24,72,'SIMULATION STORYBOARD · fictional files · compressed time · no filesystem operations',16,'#52667b')]
 for i,(head,content) in enumerate([('BEFORE',before),('REVIEW · DEMO PAUSES',review),('ACTION',act),('RESULT',result)]):
  x=24+i*294;dark=i==1
  body +=[box(x,108,274,298,'#102034' if dark else '#fff'),t(x+16,143,head,16,'#87dbc9' if dark else '#087d86',True),para(x+16,182,content,27,17,'#fff' if dark else '#192b42',25)]
  if i<3:body.append(t(x+278,265,'→',21,'#087d86',True))
 body +=[para(24,448,c['note'],119,17,'#52667b',24),t(24,510,'Play → review pause → approve inside demo → action → result. Step controls show every state without motion.',16,'#087d86')]
 save(c['id'].lower()+'-storyboard.svg',1212,545,body,c['id']+' simulation: before, review, action, and result')

body=[t(24,40,'v2 → v3 → v4 · from a situation to a visible outcome',27,bold=True)]
for i,(head,lines) in enumerate([
 ('v2 · SITUATIONS',['12 recognizable examples','Before / review / outcome diagrams','Same task-specific constraints']),
 ('v3 · ATMOSPHERE',['40 background-motion proposals','Stationary foreground content','No chosen production background']),
 ('v4 · SIMULATIONS',['All 12 examples become playable','Files, review decisions and results','Pause, step, restart, reduced motion'])]):
 x=24+i*398;body +=[box(x,87,374,194,'#fff'),t(x+18,123,head,19,'#087d86',True)]
 for j,line in enumerate(lines):body.append(t(x+18,166+j*32,line,18))
body +=[box(24,319,1170,128,'#102034'),t(44,355,'CURRENT PASS',17,'#87dbc9',True),t(44,392,'A local, illustrative simulation player. No commands, real transfers, deletion, or links are executed.',19,'#fff'),t(44,425,'Ambient v3 motion stays out of the active simulation so the file movement remains easy to follow.',17,'#b9cce1')]
save('v4-scope.svg',1218,480,body,'v4 adds playable situations to the v2 story; v3 ambient motion remains a separate selection')
body=[t(24,40,'Player states and controls',27,bold=True)]
for i,(head,lines) in enumerate([
 ('CHOOSE',['Task → one of four scenarios','URL identifies the selected scenario']),
 ('PLAY',['Before → scan or review','Auto-play stops at the review gate']),
 ('APPROVE IN DEMO',['Choose keeper / fresh filename','No destructive change without this step']),
 ('INSPECT',['Action → verification or journal','Stops at result; replay is deliberate'])]):
 x=24+i*294;body +=[box(x,90,274,180,'#fff'),t(x+16,128,head,18,'#087d86',True)]
 for j,line in enumerate(lines):body.append(para(x+16,171+j*47,line,28,16))
 if i<3:body.append(t(x+278,193,'→',20,'#087d86',True))
body +=[box(24,312,570,166,'#fff'),t(44,350,'PAUSE / STEP / RESTART',18,'#087d86',True),para(44,387,'Pause freezes progress and file motion. Next advances one stage. Restart returns to the same scenario. Hidden tabs pause.',58,18),box(614,312,580,166,'#fff'),t(634,350,'REDUCED MOTION',18,'#087d86',True),para(634,387,'No auto-play or file travel. Use discrete Next and Approve steps to inspect the same before/after states.',59,18)]
save('player-states.svg',1218,516,body,'Playback, explicit review gate, pause, stepping, restart, and reduced-motion behavior')

# Embed data instead of fetching it: the preview works directly from file://.
html=(ROOT/'player-template.html').read_text().replace('__SCENARIOS__',json.dumps(CASES).replace('</','<\\/'))
(ROOT/'simulation-player.html').write_text(html)
name=ROOT.name
out=['---','title: "Erawan v4: animated situation simulations"','date: 2026-11-12','status: Local interactive design prototype; fictional files and compressed time','---','','# Erawan v4 · see each situation unfold','',f'[Open the simulation player]({name}/simulation-player.html) · [v2 situations](2026-11-12-erawan-landing-page-visual-plan-v2.md) · [v3 background studies](2026-11-12-erawan-landing-page-visual-plan-v3.md)','','## v2 → v3 → v4','',f'![The progression from twelve static situations, through optional ambient backgrounds, to twelve controlled file-operation simulations.]({name}/v4-scope.svg)','','## Playback and review states','',f'![Choose a situation, play to a review gate, approve inside the demo, inspect the outcome; pause, step, restart, and reduced-motion support.]({name}/player-states.svg)','','## Desktop and mobile player mockups','',f'![Desktop simulation player with source/destination files, separate copy and verification progress, review decision, and playback controls.]({name}/desktop-player.png)','',f'<a href="{name}/mobile-player.png"><img src="{name}/mobile-opening.png" width="180" alt="Compact mobile opening; open the linked image to inspect the complete simulation and review controls."></a>','']
for family,title in [('backup','Back up & watch'),('consolidate','Compare & consolidate'),('duplicates','Find repeated files')]:
 out += ['## '+title,'']
 for c in CASES:
  if c['family']!=family:continue
  out += ['### '+c['id']+' · '+c['title'],'',f'![{c["id"]}: simulated before, review gate, action and result, with the scenario-specific restriction.]({name}/{c["id"].lower()}-storyboard.svg)','',f'[Play {c["id"]}]({name}/simulation-player.html#{c["id"]})','']
out += ['[Rebuild this visual plan and player](%s/build-plan.py)'%name,'']
(ROOT.parent/(name+'.md')).write_text('\n'.join(out))
print('Built 12 scenarios, storyboards, state diagrams, player, and v4 plan.')
