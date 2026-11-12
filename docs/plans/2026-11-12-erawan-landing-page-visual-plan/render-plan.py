"""Static visual planning boards; no site implementation or publication."""
from pathlib import Path
from html import escape
import base64
import textwrap

ROOT = Path(__file__).resolve().parent
PREVIOUS = ROOT.parent / '2026-11-12-erawan-landing-page'
BG, INK, MUTED, DARK = '#f4f8fa', '#192b42', '#52667b', '#102034'
TEAL, BLUE, PURPLE, PALE = '#087d86', '#158caf', '#8561c5', '#e3edf2'


def t(x,y,s,size=20,c=INK,b=False):
 return f'<text x="{x}" y="{y}" font-family="Arial,sans-serif" font-size="{size}" fill="{c}" font-weight="{700 if b else 400}">{escape(s)}</text>'
def box(x,y,w,h,c=PALE,r=12):
 return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{c}"/>'
def para(x,y,s,chars=42,size=18,c=MUTED,lh=25):
 return ''.join(t(x,y+i*lh,line,size,c) for i,line in enumerate(textwrap.wrap(s,chars,break_long_words=False)))
def image(name,x,y,w,h,folder=PREVIOUS):
 data=base64.b64encode((folder/name).read_bytes()).decode()
 return f'<image x="{x}" y="{y}" width="{w}" height="{h}" href="data:image/svg+xml;base64,{data}"/>'
def arrow(x1,y1,x2,y2,c=TEAL):
 return f'<path d="M{x1} {y1} L{x2} {y2}" fill="none" stroke="{c}" stroke-width="2.5" marker-end="url(#arrow)"/>'
def save(name,w,h,parts,title):
 defs='<defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0 0L8 4L0 8" fill="#087d86"/></marker></defs>'
 (ROOT/name).write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-labelledby="title"><title id="title">{escape(title)}</title>'+defs+box(0,0,w,h,BG,0)+''.join(parts)+'</svg>\n')
def button(x,y,w,label,active=False):
 return box(x,y,w,44,TEAL if active else PALE,8)+t(x+13,y+28,label,16,'#fff' if active else INK,active)
def label(x,y,title,sub):
 return t(x,y,title,28,INK,True)+t(x,y+34,sub,17,MUTED)

# Every featured scenario retains its ID from the 60-example source document.
CASES = {
 'backup': [
  ('B01','Give photos a second home','Photos on laptop','Mounted USB /Photos','Choose folders + exclusions','Copy → content check','A verified second copy','Local destination: directory below a non-root mount.'),
  ('B04','See the overnight upload','Local video archive','S3 bucket /video','Window 22:00–07:00 + rate limit','Copy in window → verify','Watch copying or waiting','A run window controls an already-started job.'),
  ('B06','One server to another','SFTP A /srv/photos','SFTP B /srv/archive','Review both configured remotes','Erawan copies → verifies','Inspect the destination result','SFTP route; transfer is not promised to bypass Erawan.'),
  ('B15','Resume an interrupted job','Saved backup job','Same bound destination','Review saved job + selection','Restart → remaining work','Follow resumed progress','Interrupted-file behavior depends on transport.'),
 ],
 'consolidate': [
  ('C01','Bring in the old laptop','Old laptop /Documents','Local KEEP /Archive','Review missing files + conflicts','Copy missing → verify','One retained collection','File consolidation; not migration of application settings.'),
  ('C02','Gather scattered photos','USB A + USB B folders','Local KEEP /Photos','Choose KEEP; inspect overlap','Review → apply → verify','Collections brought together','Use selected, non-overlapping roots.'),
  ('C05','Finish a partial copy','Original collection','Part-filled local KEEP','Review gaps against original','Copy missing → verify','Inspect completed coverage','Different bytes at the same path remain conflicts.'),
  ('C16','Keep both conflicting files','FROM proposal.pdf','KEEP proposal.pdf','Different bytes → choose new name','Approve proposal-client-b.pdf','Both versions retained','A fresh path is a reviewed resolution, not an automatic winner.'),
 ],
 'duplicates': [
  ('D01','Repeated camera imports','Photos/beach.jpg','Imports/IMG_0421.jpg','Full hash matches → choose keeper','Save review → dry run','Delete eligible extra if chosen','Exact bytes; similar-looking images are separate.'),
  ('D02','Downloads saved twice','Downloads/setup.iso','Old/setup (1).iso','Inspect identical full hashes','Choose keeper → preview action','Remove a reviewed extra','Scan selected local roots; action is optional.'),
  ('D03','Repeats in backup folders','Backup-1 selected folder','Backup-2 selected folder','Inspect groups + repeated bytes','Keep backup redundancy? → decide','Retain or remove deliberately','Identical files may be intentionally separate backups.'),
  ('D04','Copies across worktrees','Worktree A eligible file','Worktree B identical file','Review keeper + link eligibility','Dry run → apply link','Keep paths; share file content','Same filesystem and compatible attributes; linked files read-only.'),
 ]}
COLORS={'backup':TEAL,'consolidate':BLUE,'duplicates':PURPLE}
TITLES={'backup':'Back up & watch','consolidate':'Compare & consolidate','duplicates':'Find repeated files'}


def case_card(case,x,y,w=552,h=304,color=TEAL):
 ident,title,left,right,review,act,result,limit=case
 p=[box(x,y,w,h,'#fff'),box(x,y,5,h,color,0),t(x+18,y+30,ident+' · '+title,21,INK,True)]
 nodew=(w-64)/2
 p += [box(x+18,y+48,nodew,58),box(x+46+nodew,y+48,nodew,58),
       para(x+29,y+72,left,27,16,INK,20),para(x+57+nodew,y+72,right,27,16,INK,20),
       arrow(x+18+nodew,y+77,x+42+nodew,y+77),
       box(x+18,y+121,w-36,53,DARK),t(x+30,y+143,'REVIEW',11,'#8ed8cc',True),
       t(x+30,y+164,review,16,'#fff'),t(x+23,y+198,'↓  '+act,16,color,True),
       t(x+23,y+228,'→  '+result,18,INK,True),para(x+23,y+259,limit,60,14,MUTED,18)]
 return ''.join(p)


def scenario_boards():
 for key,cases in CASES.items():
  p=[label(32,44,TITLES[key]+' · four situations','Proposed landing-page example diagrams · fictional files · IDs link to the idea bank')]
  for i,c in enumerate(cases):p.append(case_card(c,24+(i%2)*576,108+(i//2)*328,color=COLORS[key]))
  p += [t(32,792,'All four states are shown here. The web design selects one example at a time below its four choices.',17,MUTED)]
  save(key+'-situations.svg',1176,824,p,TITLES[key]+': four selected situations, review decisions, actions and outcomes')


def baseline():
 p=[label(32,44,'What changes from the original baseline','Three stages shown explicitly: original proposal → accepted revision → this new visual plan')]
 columns=[('ORIGINAL BASELINE',['Hero + small full terminal','Source / destination lists','Choose / preview / watch strip','Large verification screenshot','Three workflow guide rows','Setup and footer']),
          ('LAST ACCEPTED REVISION',['Hero + readable bar detail','Three equal workflow examples','Backup matrix','Wizard demonstration','Verification explanation','Setup and footer']),
          ('NEW VISUAL PLAN',['Hero + early workflow choices','4 selectable situations per task','Before → review → outcome','Compact matrix + detail state','Wizard → command / scan states','Setup + checks + later options'])]
 for i,(title,lines) in enumerate(columns):
  x=24+i*390;p +=[box(x,110,366,426,'#fff'),t(x+18,145,title,18,TEAL,True)]
  for j,line in enumerate(lines):
   y=170+j*58;p +=[box(x+16,y,334,44,PALE),t(x+28,y+28,line,16)]
   if j<5:p.append(arrow(x+184,y+45,x+184,y+56))
 p +=[box(24,564,1146,134,DARK),t(44,597,'KEPT',15,'#8ed8cc',True),
      t(44,631,'Erawan text wordmark · pale page / dark interface · real gradient bars · Linux terminal identity',20,'#fff'),
      t(44,667,'Quick Start route · endpoint restrictions · demo labels · source-checkout / development status',18,'#b9cce1'),
      t(32,740,'The hierarchy moved in the accepted revision. This pass adds scenario depth and explicit interaction states.',18,MUTED)]
 save('baseline-differences.svg',1200,780,p,'Original baseline compared with accepted revision and the new visual plan')


def selection():
 p=[label(32,44,'From 60 ideas to a page people can explore','Source: 2026-11-12-page-two-use-case-ideas.md · show four situations per workflow')]
 for i,key in enumerate(CASES):
  x=24+i*390;p +=[box(x,110,366,328,'#fff'),t(x+18,147,TITLES[key],25,INK,True),t(x+18,180,'20 source ideas → 4 featured situations',17,MUTED)]
  for j,c in enumerate(CASES[key]):p +=[box(x+18,202+j*49,330,39,PALE),t(x+29,227+j*49,c[0]+'  '+c[1],15)]
  p +=[arrow(x+183,445,x+183,478),box(x,488,366,120,DARK),t(x+18,524,'16 more ideas stay in the bank',18,'#fff',True),para(x+18,558,'Future guide examples and audience-specific selections.',37,16,'#b9cce1',22)]
 p +=[t(32,657,'VISUAL: select and inspect    ·    VERIFIED: see the check result    ·    VERSATILE: recognize your situation',18,TEAL,True)]
 save('idea-selection.svg',1200,698,p,'Selection of twelve scenarios from sixty ideas, with the remaining ideas reserved')


def desktop():
 p=[t(64,61,'Erawan',32,INK,True),t(920,59,'Situations',18),t(1050,59,'Quick Start',18),t(1210,59,'Source',18),
    t(64,159,'See your files move.',46,INK,True),t(64,217,'Know what was verified.',46,INK,True),
    para(64,263,'A visual terminal tool for backing up files, consolidating folders, and finding duplicates.',53,22,INK,31),
    button(64,352,194,'Read Quick Start',True),button(276,352,206,'Explore situations'),
    t(64,430,'Linux · Development software',17,MUTED),image('watch-detail.svg',762,132,614,260),
    t(762,424,'Actual gradient detail · illustrative demo data',16,MUTED),
    t(64,510,'VERSATILE · PICK A SITUATION YOU RECOGNIZE',15,TEAL,True)]
 for i,key in enumerate(CASES):
  y=552+i*451
  p +=[box(64,y,1312,420,'#fff'),t(88,y+43,TITLES[key],31,INK,True)]
  for j,c in enumerate(CASES[key]):
   x=88+(j%2)*292;cy=y+73+(j//2)*58
   p +=[button(x,cy,278,c[0]+' · '+['Photos → USB','Overnight upload','SFTP → SFTP','Resume job'][j] if key=='backup' else c[0]+' · '+(['Old laptop','Scattered photos','Partial copy','Conflicting names'][j] if key=='consolidate' else ['Camera imports','Downloads twice','Old backups','Worktrees'][j]),j==0)]
  p +=[para(88,y+234,'Choose an example to see its locations, review decision, and possible result.',51,20,MUTED,29),
       t(88,y+335,'Open the '+('backup' if key=='backup' else 'consolidation' if key=='consolidate' else 'duplicate')+' guide →',20,COLORS[key],True),
       case_card(CASES[key][0],742,y+62,608,330,COLORS[key])]
 y=1940
 p +=[t(64,y,'Backup connectivity',32,INK,True),t(64,y+37,'Source and destination support, with the important distinctions visible.',20,MUTED)]
 rows=[('Local folders / mounted disks','Yes','Yes*'),('SFTP over SSH','Yes','Yes'),('R2 / S3 · SMB / WebDAV / FTP','Yes','Yes'),('Running Docker containers','Yes','Yes'),('Google Drive','Yes†','Planned'),('Other rclone remotes','Check','Check'),('Linux SSH peer · rsync','No','Yes · local source')]
 p +=[box(64,y+65,1312,42,DARK),t(86,y+93,'Endpoint type',18,'#fff',True),t(850,y+93,'From',18,'#fff',True),t(1070,y+93,'To',18,'#fff',True)]
 for j,row in enumerate(rows):
  cy=y+107+j*39;p.append(box(64,cy,1312,39,'#fff' if j%2==0 else PALE,0))
  for x,s in zip([86,850,1070],row):p.append(t(x,cy+26,s,18))
 p +=[t(64,y+415,'* Below a non-root mount. † Source verification in progress. Other workflows have different coverage.',17,MUTED),button(64,y+439,246,'Show endpoint details ↓')]
 y=2500
 p +=[t(64,y,'VISUAL · Start in the wizard',30,INK,True),para(64,y+47,'Choose a task, your locations, and options. Review the next action before changing files.',52,20,MUTED,28),
    t(64,y+130,'Backup / consolidate → review commands',19),t(64,y+166,'Duplicates → scan and review groups',19),image('wizard-choices.svg',760,y-6,616,242)]
 y=2820
 p +=[t(64,y,'VERIFIED · Copying finishes. Verification follows.',30,INK,True),image('verification-excerpt.svg',64,y+39,650,270),
    para(780,y+96,'Read the outcome: copied content, checked content, and any unresolved findings.',44,22,INK,32),
    t(780,y+235,'Read verification and fidelity details →',19,TEAL)]
 y=3210
 p +=[box(64,y,1312,180,DARK),t(88,y+45,'Choose your first job.',30,'#fff',True),t(88,y+83,'Set up from source on Linux, then open erawan wizard.',20,'#b9cce1'),button(88,y+112,194,'Read Quick Start',True),button(300,y+112,238,'A4 overview · two pages'),t(64,y+235,'Erawan · MIT · Source · User guide',17,MUTED)]
 save('desktop.svg',1440,3490,p,'Proposed desktop landing page with four selectable situations for each workflow')


def mobile():
 # Three separate phone-width states keep the planning document compact.
 p=[t(22,42,'Erawan',28,INK,True),t(293,40,'Guide',16,TEAL),t(22,103,'See your files move.',31,INK,True),t(22,141,'Know what was verified.',27,INK,True),para(22,182,'A visual terminal tool for backing up files, consolidating folders, and finding duplicates.',39,17,INK,24),button(22,263,194,'Read Quick Start',True),t(22,333,'Linux · Development software',15,MUTED),image('watch-detail.svg',16,358,358,146),t(22,530,'Demo data · Enlarge full view →',15,MUTED),t(22,579,'Choose your workflow',25,INK,True),button(22,600,99,'Back up',True),button(129,600,127,'Consolidate'),button(264,600,104,'Duplicates'),t(22,693,'Back up & watch',27,INK,True)]
 for j,option in enumerate(['B01 · Photos → USB','B04 · Overnight','B06 · SFTP → SFTP','B15 · Resume job']):p.append(button(22+(j%2)*177,717+(j//2)*55,169,option,j==0))
 p +=[box(22,847,346,96,DARK),t(36,878,'Photos → mounted USB',19,'#fff',True),t(36,912,'Choose → review → copy → verify',16,'#b9cce1')]
 save('mobile-opening.svg',390,970,p,'Mobile opening and four backup situation choices')
 p=[t(22,43,'Compare & consolidate',26,INK,True),t(22,77,'Example selected: C16',16,MUTED)]
 for j,option in enumerate(['C01 · Old laptop','C02 · Photo drives','C05 · Partial copy','C16 · Name conflict']):p.append(button(22+(j%2)*177,105+(j//2)*55,169,option,j==3))
 steps=[('BEFORE','FROM and KEEP both contain proposal.pdf. The bytes differ.'),('REVIEW','Keep the existing file. Assign the incoming copy a fresh path.'),('APPROVED PATH','proposal-client-b.pdf'),('RESULT AFTER APPLY','Both files retained; copied content verified.')]
 for j,(head,body) in enumerate(steps):
  y=244+j*135;p +=[box(22,y,346,113,DARK if j==1 else PALE),t(36,y+29,head,13,'#8ed8cc' if j==1 else TEAL,True),para(36,y+58,body,36,17,'#fff' if j==1 else INK,24)]
  if j<3:p.append(arrow(194,y+114,194,y+132))
 p +=[button(22,812,245,'Read consolidation guide',True),t(22,892,'Illustrative scenario · not an app screen',14,MUTED)]
 save('mobile-scenario.svg',390,930,p,'Mobile conflict example with choices, review, approved path and resulting action')
 p=[t(22,43,'Backup connectivity',27,INK,True),t(22,78,'From / To stays visible at phone width.',16,MUTED),box(22,106,346,42,DARK),t(36,133,'Type',16,'#fff',True),t(239,133,'From',16,'#fff',True),t(313,133,'To',16,'#fff',True)]
 rows=[('Local / mounted','Yes','Yes*'),('SFTP over SSH','Yes','Yes'),('R2 / S3','Yes','Yes'),('SMB / WebDAV / FTP','Yes','Yes'),('Docker','Yes','Yes'),('Drive','Yes†','Planned'),('Other rclone','Check','Check'),('SSH · rsync','No','Yes')]
 for j,row in enumerate(rows):
  y=148+j*48;p.append(box(22,y,346,48,'#fff' if j%2==0 else PALE,0))
  for x,s in zip([36,239,309],row):p.append(t(x,y+30,s,15))
 p +=[button(22,555,246,'Hide endpoint details ↑',True),box(22,615,346,280,PALE),para(36,646,'Local destinations: below a non-root mount. SFTP → SFTP works; rsync needs a local source.',37,16,INK,24),para(36,753,'Drive source verification is in progress; destination work is planned. Other workflows have different support.',37,16,INK,24),t(36,870,'Endpoint guide →',17,TEAL,True)]
 save('mobile-connectivity.svg',390,930,p,'Mobile matrix with expanded endpoint details')
 p=[label(24,40,'Mobile: opening → selected situation → endpoint details','Three separate view states · 390 px designs · tap targets and selected choices shown')]
 for i,(name,label_) in enumerate([('mobile-opening.svg','Opening + task selection'),('mobile-scenario.svg','C16 · review a conflict'),('mobile-connectivity.svg','Matrix · details expanded')]):
  x=24+i*374;p +=[t(x,112,label_,19,INK,True),image(name,x,135,350,871,ROOT)]
 save('mobile-storyboard.svg',1150,1030,p,'Mobile storyboard with three distinct screen states')


def interaction():
 p=[label(32,44,'What selecting a situation does','Proposed web interaction · every selected example has a guide route · no file actions in the browser')]
 nodes=[('Choose workflow','Back up / Consolidate / Duplicates'),('Choose situation','Four labelled choices; active state'),('Inspect the example','Before → review → possible outcome'),('Open its guide','Set up and act in the local app')]
 for i,(head,body) in enumerate(nodes):
  x=24+i*290;p +=[box(x,120,270,140,DARK),t(x+16,158,head,22,'#fff',True),para(x+16,198,body,28,17,'#b9cce1',24)]
  if i<3:p.append(arrow(x+272,190,x+286,190))
 p +=[box(24,307,560,178,'#fff'),t(44,343,'KEYBOARD / SCREEN READER',17,TEAL,True),para(44,381,'Focus a choice → activate it → selected state announced. The example updates in place without moving focus.',57,18,INK,27),
      box(604,307,560,178,'#fff'),t(624,343,'WITHOUT JAVASCRIPT',17,TEAL,True),para(624,381,'All four examples remain visible under their workflow headings. Guide links still work.',57,18,INK,27)]
 p +=[t(32,541,'Image detail: open → inspect → close / Escape → focus returns to the same trigger.',19,MUTED)]
 save('interaction-states.svg',1190,580,p,'Situation selection, accessible focus behavior, fallback content, and image enlargement')


def wizard():
 p=[label(32,44,'The wizard routes lead to different next actions','Review the local result before apply · schematic workflow screens, not new CLI features')]
 for i,(title,selection,review,action,done) in enumerate([
  ('Backup','Source + destination + options','Printed plan / run command','Start backup; open watch','Inspect verification result'),
  ('Consolidate','Roots + one KEEP','Missing files + conflict decisions','Run reviewed apply command','Inspect retained content / report'),
  ('Duplicates','Local roots + minimum size','Scan → groups → keeper / actions','Save → dry run → optional apply','Inspect journal / undo route')]):
  x=24+i*390;p +=[t(x+14,121,title,26,INK,True)]
  for j,(head,body) in enumerate([('CHOOSE',selection),('REVIEW',review),('ACT',action),('RESULT',done)]):
   y=152+j*133;p +=[box(x,y,366,109,DARK if j==1 else PALE),t(x+16,y+29,head,13,'#8ed8cc' if j==1 else TEAL,True),para(x+16,y+65,body,34,18,'#fff' if j==1 else INK,24)]
   if j<3:p.append(arrow(x+183,y+111,x+183,y+130))
 save('wizard-routes.svg',1200,704,p,'Three wizard routes showing choices, review state, commands/actions and results')


def delivery():
 p=[label(32,44,'From visual plan to a usable page','Static first pass · hosting remains undecided · no publication is part of this planning task')]
 for i,(head,body) in enumerate([
  ('Review with Will','12 featured situations + copy + screen states'),('Build locally','HTML text, diagrams, working example choices'),('Check the result','390 / 768 / 1440 px; keyboard; links; contrast'),('Choose hosting / launch','Public source readiness + working public URLs')]):
  x=24+i*290;p +=[box(x,115,270,159,DARK),t(x+15,151,head,21,'#fff',True),para(x+15,193,body,29,18,'#b9cce1',26)]
  if i<3:p.append(arrow(x+272,193,x+286,193))
 p +=[box(24,324,560,180,'#fff'),t(44,360,'CHECKS THAT MUST BE VISIBLE',18,TEAL,True),para(44,399,'All three workflows early. Each scenario has a review state. Matrix fits on mobile. Enlarged details stay readable.',56,19,INK,28),
      box(604,324,560,180,'#fff'),t(624,360,'POSSIBLE SUBSEQUENT PASS',18,PURPLE,True),para(624,399,'Animated simulations; logo / icon / mascot exploration. Deferred: static diagrams are the current deliverable.',55,19,INK,28),
      t(32,557,'Hosting candidates: GitHub Pages or existing hosting. Dedicated domain later; no host selected.',18,MUTED)]
 save('delivery-review.svg',1190,596,p,'Review and implementation sequence with validation checks and deferred animation/identity work')


if __name__=='__main__':
 scenario_boards();baseline();selection();desktop();mobile();interaction();wizard();delivery()
 print('Generated 13 static planning boards and mockups.')
