"""Generate 40 static storyboards and a local animated mockup gallery for v3."""
from pathlib import Path
from html import escape
import base64
import json
import math

ROOT=Path(__file__).resolve().parent
PARENT=ROOT.parent
V2=PARENT/'2026-11-12-erawan-landing-page-visual-plan'
DETAIL=PARENT/'2026-11-12-erawan-landing-page'/'watch-detail.svg'
# indri.studio palette, per the updated landing-page baseline.
BG='#3d3833';INK='#f5f0e8';MUTED='#c8c0b8';TEAL='#b8ef00'
# Name, duration, alpha, transform mode, displacement, intent.
SPECS=[
('Aurora at the edge',28,.10,'drift',(12,-8),'A blue/cyan wash drifts behind the outer hero margin.'),
('Breathing halo',24,.08,'scale',(1.045,1.045),'A wide ring gently grows behind the terminal panel.'),
('Corner lanterns',32,.09,'pulse',(0,0),'Opposite corner glows alternate in intensity.'),
('Silk ribbon',30,.08,'drift',(14,4),'One broad curve slides along the right edge.'),
('Dawn seam',36,.08,'drift',(0,12),'A diagonal colour seam moves slowly through the margin.'),
('Counter-drifting fields',34,.09,'drift',(-10,8),'Two translucent colour fields move in opposite directions.'),
('Quiet satellites',32,.08,'turn',(5,0),'Small peripheral discs orbit a fixed centre by five degrees.'),
('Low tide',30,.08,'drift',(12,0),'Three broad contour waves drift beneath the hero.'),
('Drifting graph paper',30,.08,'drift',(8,8),'A sparse grid shifts eight pixels, leaving the reading area clear.'),
('Constellation breath',28,.12,'pulse',(0,0),'Sparse dots brighten together without blinking.'),
('Topographic turn',36,.09,'turn',(3,0),'Nested contour lines rotate three degrees in a corner.'),
('Two-depth dot field',32,.11,'drift',(10,-6),'Two dot layers drift at different amplitudes.'),
('Corner traces',28,.11,'dash',(16,0),'Broken corner brackets advance their stroke pattern.'),
('Diagonal weave',34,.07,'drift',(8,0),'Fine parallel diagonals move behind a fixed reading veil.'),
('Tile breathing',30,.10,'pulse',(0,0),'A loose tile lattice changes opacity slowly.'),
('Gentle chevrons',32,.08,'drift',(10,0),'Small edge chevrons suggest direction without becoming arrows to click.'),
('Packet procession',26,.12,'drift',(14,0),'Small blocks drift along a background transfer path.'),
('Archive shelves',32,.10,'pulse',(0,0),'Rows of tiny archive blocks breathe as a single texture.'),
('There and back',30,.11,'dash',(20,0),'Two dashed routes move in opposite directions.'),
('Endpoint rings',34,.09,'scale',(1.035,1.035),'Two endpoint rings expand slightly around fixed centres.'),
('Parallel lanes',28,.10,'drift',(12,0),'Two rows of small marks move in opposing lanes.'),
('Route fan',36,.09,'dash',(18,0),'Thin fan-shaped paths have slowly travelling dashes.'),
('Checkpoint drift',30,.11,'drift',(10,4),'A few markers ease along a shallow path near the footer.'),
('Transfer tick field',34,.08,'drift',(0,-8),'Sparse timeline ticks rise a few pixels along the edge.'),
('Two streams, one archive',32,.10,'dash',(18,0),'Two curved streams converge outside the reading area.'),
('Three tributaries',36,.09,'drift',(6,4),'Three soft branches shift together toward one quiet meeting point.'),
('Folder outline drift',30,.09,'drift',(-8,5),'Three abstract folder outlines drift by a few pixels.'),
('Coverage quilt',32,.10,'pulse',(0,0),'Neighbouring tiles breathe at staggered phases.'),
('Missing tile echo',30,.08,'pulse',(0,0),'A faint outline appears where a mosaic leaves a gap.'),
('Conflict branches',34,.09,'drift',(7,-4),'A forked pair of routes gently separates and returns.'),
('KEEP halo',30,.08,'scale',(1.04,1.04),'A stationary archive outline has a slowly expanding halo.'),
('Overlap lenses',36,.09,'drift',(-9,0),'Two translucent circles shift their overlap slightly.'),
('Paired stars',28,.11,'pulse',(0,0),'Pairs of dots brighten in synchrony.'),
('Hash rhythm',32,.10,'drift',(8,0),'Two identical abstract bar patterns move together.'),
('Twin tiles',34,.09,'drift',(-8,5),'Pairs of outline tiles drift closer, then return.'),
('Repeated shapes',30,.10,'pulse',(0,0),'Matching small shapes share a slow opacity cycle.'),
('Aligned lattice',36,.08,'drift',(7,-5),'Two offset lattices ease toward alignment.'),
('Duplicate mosaic',32,.09,'pulse',(0,0),'Repeated tile motifs brighten at matching phases.'),
('Keeper spotlight',34,.08,'scale',(1.035,1.035),'One fixed ring has a soft expanding companion.'),
('Fingerprint contours',36,.08,'dash',(16,0),'Nested curved strokes advance slowly along their paths.'),
]
FAMILIES=['Soft colour fields','Fine background textures','Back up & watch motifs','Compare & consolidate motifs','Find repeated files motifs']
PICKS={1,9,17,25,33}


def text(x,y,s,size=18,c=INK,b=False):
 return f'<text x="{x}" y="{y}" fill="{c}" font-family="Arial,sans-serif" font-size="{size}" font-weight="{700 if b else 400}">{escape(s)}</text>'
def rect(x,y,w,h,c=BG,r=0,extra=''):
 return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{c}" {extra}/>'
def circle(x,y,r,fill='none',stroke='#168cac',sw=1):
 return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
def path(d,stroke='#168cac',sw=1,fill='none',extra=''):
 return f'<path d="{d}" stroke="{stroke}" stroke-width="{sw}" fill="{fill}" {extra}/>'
def svg(body,w,h,title,defs=''):
 return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title,quote=True)}"><title>{escape(title)}</title>{defs}{body}</svg>'
def image_data(data,x,y,w,h):
 enc=base64.b64encode(data.encode()).decode()
 return f'<image x="{x}" y="{y}" width="{w}" height="{h}" href="data:image/svg+xml;base64,{enc}"/>'
def wrap(s,n):
 import textwrap
 return textwrap.wrap(s,n,break_long_words=False)


def geometry(n):
 # Separate layers give each proposal a distinct spatial composition.
 if n==1:return [f'<ellipse cx="470" cy="95" rx="168" ry="92" fill="url(#wash)"/>',f'<ellipse cx="455" cy="260" rx="105" ry="62" fill="url(#violet)"/>']
 if n==2:return [circle(451,205,91,stroke='#28b6c1',sw=24),circle(451,205,119,stroke='#8a70cd',sw=9)]
 if n==3:return [circle(494,31,115,'url(#wash)','none'),circle(23,300,100,'url(#violet)','none')]
 if n==4:return [path('M400 -35 Q565 80 426 152 T498 345',sw=70),path('M445 -30 Q595 90 470 176 T535 348',stroke='#9f71f7',sw=20)]
 if n==5:return [path('M310 -50 L550 330',sw=100),path('M380 -30 L600 320',stroke='#4fcb9a',sw=45)]
 if n==6:return [rect(360,-20,200,180,'url(#wash)',85),rect(320,210,245,120,'url(#violet)',60)]
 if n==7:return [''.join(circle(430+math.cos(a)*100,150+math.sin(a)*100,r,'#249fc0','none') for a,r in [(0,42),(2.3,24),(4.7,33)]),circle(430,150,100,stroke='#9173cc',sw=2)]
 if n==8:return [''.join(path(f'M-30 {260+i*17} Q140 {180+i*20} 280 {270+i*8} T560 {242+i*11}',sw=8-i*2) for i in range(3))]
 if n==9:return [''.join(path(f'M{x} 0V310',sw=1) for x in range(0,550,40))+''.join(path(f'M0 {y}H530',sw=1) for y in range(0,340,40))]
 if n==10:return [''.join(circle(345+(i*47)%175,15+(i*71)%280,2+(i%3),'#168cac','none') for i in range(18))]
 if n==11:return [''.join(f'<ellipse cx="487" cy="70" rx="{45+i*17}" ry="{24+i*12}" fill="none" stroke="#168cac"/>' for i in range(8))]
 if n==12:return [''.join(circle(x,y,2,'#168cac','none') for x in range(20,540,48) for y in range(20,320,48)),''.join(circle(x,y,1.4,'#9876cc','none') for x in range(43,540,48) for y in range(43,320,48))]
 if n==13:return [''.join(path(f'M{x} {y+25}V{y}H{x+25}',sw=2,extra='stroke-dasharray="8 10"') for x,y in [(390,25),(455,40),(430,250),(20,270),(490,150)])]
 if n==14:return [''.join(path(f'M{x} -30L{x+230} 330',sw=1) for x in range(-250,550,24))]
 if n==15:return [''.join(rect(x,y,18,18,'none',3,'stroke="#168cac"') for x in range(360,530,34) for y in range(18,310,34))]
 if n==16:return [''.join(path(f'M{x} {y}l8 8-8 8',sw=2) for x in range(390,530,35) for y in range(20,310,42))]
 if n==17:return [path('M290 40Q450 40 450 140T540 245',sw=2),''.join(rect(370+i*28,43+i*24,10,5,'#168cac',2) for i in range(5))]
 if n==18:return [''.join(rect(360+j*31,30+i*44,20,11,'#168cac',2) for i in range(6) for j in range(5))]
 if n==19:return [path('M315 45Q510 45 475 270',sw=2,extra='stroke-dasharray="4 12"'),path('M495 285Q290 260 350 25',stroke='#9876cc',sw=2,extra='stroke-dasharray="4 12"')]
 if n==20:return [circle(400,50,31,sw=3)+circle(400,50,47,sw=1),circle(469,265,31,sw=3)+circle(469,265,47,sw=1)]
 if n==21:return [''.join(rect(310+j*32,43,16,4,'#168cac',2) for j in range(8)),''.join(rect(300+j*32,272,16,4,'#9876cc',2) for j in range(8))]
 if n==22:return [''.join(path(f'M310 {20+i*25} Q460 {90+i*12} 520 200',sw=1.5,extra='stroke-dasharray="5 15"') for i in range(8))]
 if n==23:return [path('M30 275 Q250 225 520 275',sw=1),''.join(circle(x,y,4,'#168cac','none') for x,y in [(80,267),(270,251),(465,267)])]
 if n==24:return [''.join(path(f'M{478-(i%3)*12} {20+i*18}h{13+i%4*5}',sw=1.5) for i in range(16))]
 if n==25:return [path('M300 10Q400 60 450 180T510 310',sw=2,extra='stroke-dasharray="6 12"'),path('M530 5Q470 85 450 180',stroke='#9876cc',sw=2,extra='stroke-dasharray="6 12"')]
 if n==26:return [''.join(path(f'M{x} -20Q{x-30} 100 458 205L458 320',sw=3) for x in [330,440,550])]
 if n==27:return [''.join(path(f'M{x} {y}h24l8 9h42v37h-74z',sw=1.5) for x,y in [(390,22),(435,129),(365,255)])]
 if n==28:return [''.join(rect(370+j*32,25+i*32,26,26,['#168cac','#9876cc','#3aa986'][(i+j)%3],3) for i in range(8) for j in range(5))]
 if n==29:return [''.join(rect(376+j*40,35+i*40,30,30,'none' if (i,j)==(2,1) else '#168cac',3,'stroke="#168cac"') for i in range(5) for j in range(3)),rect(416,115,30,30,'#9876cc',3)]
 if n==30:return [path('M400 310V170Q390 95 340 10',sw=3),path('M400 170Q430 90 505 10',stroke='#9876cc',sw=3)]
 if n==31:return [rect(391,111,90,70,'none',12,'stroke="#168cac" stroke-width="2"'),circle(436,146,75,stroke='#168cac',sw=13)]
 if n==32:return [circle(398,150,86,'#168cac','none'),circle(477,150,86,'#9876cc','none')]
 if n==33:return [''.join(circle(x,y,4,'#168cac','none')+circle(x+23,y+13,4,'#168cac','none') for x,y in [(370,32),(445,85),(390,230),(470,270)])]
 if n==34:
  bars=''.join(rect(360+i*13,48,5,15+(i*17)%31,'#168cac',2) for i in range(11))
  return [bars,f'<g transform="translate(0 188)">{bars}</g>']
 if n==35:return [''.join(rect(x,y,38,38,'none',5,'stroke="#168cac" stroke-width="2"')+rect(x+49,y+13,38,38,'none',5,'stroke="#9876cc" stroke-width="2"') for x,y in [(375,30),(405,150),(350,260)])]
 if n==36:return [''.join(path(f'M{x} {y}l13 22h-26z',fill='#168cac',stroke='none') for x,y in [(390,35),(450,65),(425,170),(485,200),(360,270)])]
 if n==37:return [''.join(path(f'M{x} 0V310',sw=1)+path(f'M300 {x-300}H530',sw=1) for x in range(320,550,30)),''.join(path(f'M{x} 0V310',stroke='#9876cc',sw=1) for x in range(335,550,30))]
 if n==38:return [''.join(rect(360+j*28,30+i*42,20,20,['#168cac','#9876cc'][j%2],4) for i in range(6) for j in range(6))]
 if n==39:return [circle(430,150,29,'none','#168cac',2),circle(430,150,65,'none','#9876cc',17),''.join(circle(x,y,15,stroke='#168cac') for x,y in [(340,40),(500,55),(360,260),(500,265)])]
 return [''.join(path(f'M{350+i*12} 295C{300+i*12} 180 {400+i*9} -50 {500+i*8} 40',sw=1.5,extra='stroke-dasharray="12 18"') for i in range(9))]


def background(n,phase=None):
 name,dur,alpha,mode,move,intent=SPECS[n-1];out=[]
 for i,shape in enumerate(geometry(n)):
  sign=-1 if i%2 else 1
  style=f'--duration:{dur+i*2}s;--dx:{move[0]*sign}px;--dy:{move[1]*sign}px;--turn:{move[0]*sign}deg;--sx:{move[0]};--sy:{move[1]};--shift:{move[0]*sign}px;animation-delay:-{dur/8+i*dur/4}s;'
  if phase is None:
   out.append(f'<g class="motion-opacity" style="--alpha:{alpha}"><g class="motion {mode}" style="{style}">{shape}</g></g>')
  else:
   f=phase if i%2==0 else 1-phase
   transform='';opacity=alpha
   if mode=='drift':transform=f'translate({move[0]*sign*f} {move[1]*sign*f})'
   elif mode=='turn':transform=f'rotate({move[0]*sign*f} 430 150)'
   elif mode=='scale':transform=f'translate(430 150) scale({1+(move[0]-1)*f} {1+(move[1]-1)*f}) translate(-430 -150)'
   elif mode=='pulse':opacity=alpha*(.5+.5*f)
   dash=f'stroke-dashoffset:{move[0]*sign*f}px' if mode=='dash' else ''
   out.append(f'<g opacity="{opacity}" transform="{transform}" style="{dash}">{shape}</g>')
 return ''.join(out)


def scene(n,phase=None):
 defs='<defs><linearGradient id="wash"><stop stop-color="#239fc2"/><stop offset="1" stop-color="#44c8b3"/></linearGradient><linearGradient id="violet"><stop stop-color="#9b78de"/><stop offset="1" stop-color="#42bfce"/></linearGradient><linearGradient id="veil"><stop offset="0" stop-color="#3d3833" stop-opacity=".98"/><stop offset=".55" stop-color="#3d3833" stop-opacity=".92"/><stop offset="1" stop-color="#3d3833" stop-opacity="0"/></linearGradient></defs>'
 body=rect(0,0,520,310)+f'<g aria-hidden="true">{background(n,phase)}</g>'+rect(0,0,520,310,'url(#veil)')
 body+=text(24,38,'Erawan',23,b=True)+text(24,99,'See your files move.',30,b=True)+text(24,136,'Know what was verified.',26,b=True)
 body+=text(24,174,'Back up files. Consolidate folders.',15,MUTED)+text(24,196,'Find repeated content.',15,MUTED)
 body+=rect(24,221,154,37,TEAL,7)+text(37,245,'Read Quick Start',14,'#24211e',True)
 body+=image_data(DETAIL.read_text(),333,189,165,80)
 body+=text(24,285,'Linux · Development software',12,MUTED)
 # Unique IDs prevent one proposal from borrowing another proposal's gradients.
 art=svg(body,520,310,'Landing-page background-motion proposal; foreground stays still',defs)
 for key in ['wash','violet','veil']:
  art=art.replace(f'id="{key}"',f'id="p{n:02}-{key}"').replace(f'url(#{key})',f'url(#p{n:02}-{key})')
 return art


def board(n):
 name,dur,alpha,mode,move,intent=SPECS[n-1]
 body=rect(0,0,1224,453)+text(24,37,f'P{n:02} · {name}'+('  ★ shortlist' if n in PICKS else ''),25,b=True)+text(24,69,intent,17,MUTED)
 for i,phase in enumerate([0,.5,1]):
  x=24+i*400;body+=image_data(scene(n,phase),x,91,376,224)+text(x,341,f'{int(dur*i/4)} s · '+['rest','drifting','turnaround'][i],16,TEAL)
 body+=text(24,381,f'{dur} s loop · peak background opacity {round(alpha*100)}% · only transforms / opacity / stroke position',17,MUTED)
 body+=text(24,413,'Reduced motion → first still. Pause → freeze the current frame. Decorative motion is not a real transfer.',16,MUTED)
 (ROOT/f'p{n:02}-storyboard.svg').write_text(svg(body,1224,453,f'Proposal P{n:02}: {name}, three stages and reduced-motion still'))


def gallery():
 css=(ROOT/'gallery.css').read_text()
 js=(ROOT/'gallery.js').read_text()
 cards=[]
 for n,(name,dur,alpha,mode,move,intent) in enumerate(SPECS,1):
  cards.append(f'<article id="p{n:02}" class="proposal" data-pick="{str(n in PICKS).lower()}"><h2>P{n:02} · {escape(name)}'+(' ★' if n in PICKS else '')+f'</h2>{scene(n)}<p>{escape(intent)}<br>Subtle setting: {dur} s · peak {round(alpha*100)}% · {FAMILIES[(n-1)//8]}</p></article>')
 controls='<button id="motion" aria-pressed="false">Play motion</button><label>Motion strength <select id="strength"><option value="emphasized">Emphasized preview</option><option value="subtle">Subtle landing-page setting</option></select></label><button id="shortlist" aria-pressed="false">Show shortlist (5)</button>'
 (ROOT/'motion-gallery.html').write_text('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Erawan v3 · 40 background motion studies</title><style>'+css+'</style></head><body><header><h1>Erawan v3 · 40 background motion studies</h1><div class="controls">'+controls+'</div><p id="status" role="status"></p><p class="legend">Warm grey · indri.studio palette. Foreground and progress bars stay still; these studies animate the background.</p></header><main>'+''.join(cards)+'</main><script>'+js+'</script></body></html>')


def overview():
 body=rect(0,0,1224,710)+text(24,42,'v2 → v3: keep the story, add a quiet background layer',27,b=True)
 for i,(head,lines) in enumerate([
 ('KEEP FROM v2',['12 situations; four per workflow','Before → review → action → outcome','Matrix, wizard, verification, setup']),
 ('ADD IN v3',['40 alternative motion mockups','Slow, low-contrast background only','Preview, pause, shortlist, still state']),
 ('STILL SEPARATE',['No real file-transfer simulation','No logo or mascot selected','No production site or deployment'])]):
  x=24+i*400;body+=rect(x,85,376,198,'#4a4641',12)+text(x+18,120,head,17,TEAL,True)
  for j,line in enumerate(lines):body+=text(x+18,162+j*32,line,17)
 body+=text(24,335,'Layer stack · foreground remains stationary',23,b=True)
 for i,(head,line) in enumerate([('1 · WARM GREY','indri.studio surface · #3d3833'),('2 · MOTION','One chosen motif; 7–12% peak opacity'),('3 · READING VEIL','Protect the text and buttons'),('4 · CONTENT','v2 text, diagrams, controls and real demo screens')]):
  y=363+i*68;body+=rect(24,y,1176,54,['#4a4641','#4a4641','#4a4641','#0a0908'][i],8)+text(42,y+34,head,17,'#fff' if i==3 else TEAL,True)+text(298,y+34,line,18,'#fff' if i==3 else INK)
 body+=text(24,681,'Motion is ambient decoration. Scenario simulations remain a possible later pass.',18,MUTED)
 (ROOT/'v3-layer-plan.svg').write_text(svg(body,1224,710,'What v3 adds and the stationary-content motion layer stack'))
 body=rect(0,0,1224,510)+text(24,42,'Motion behaviour · default, pause, reduced motion, mobile',26,b=True)
 boxes=[('PREVIEW / SUBTLE','4× speed, 3× travel / opacity','Subtle setting → original slow loop'),('PAUSE','Pause button → freeze frame','Play → continue from that frame'),('REDUCED MOTION','OS preference → still by default','Play → opt in for this preview only'),('MOBILE','One motif; smaller travel distance','Reading area and controls remain still')]
 for i,(head,a,b) in enumerate(boxes):
  x=24+(i%2)*600;y=88+(i//2)*178;body+=rect(x,y,576,152,'#4a4641',12)+text(x+18,y+35,head,18,TEAL,True)+text(x+18,y+78,a,20)+text(x+18,y+113,b,18,MUTED)
 body+=text(24,474,'Choose one motif or a restrained pairing. These 40 proposals are alternatives, not 40 simultaneous effects.',18,MUTED)
 (ROOT/'motion-behaviour.svg').write_text(svg(body,1224,510,'Motion control and reduced-motion states'))
 body=rect(0,0,1224,794)+text(24,42,'First comparison shortlist · one direction from each family',26,b=True)
 for i,n in enumerate(sorted(PICKS)):
  x=24+(i%3)*400;y=82+(i//3)*336
  body+=text(x,y+25,f'P{n:02} · {SPECS[n-1][0]}',21,b=True)+image_data(scene(n,.5),x,y+43,376,224)+text(x,y+295,FAMILIES[(n-1)//8],17,TEAL)
 body+=text(824,480,'Suggested starting point',22,b=True)+text(824,519,'P01 for the hero.',20)+text(824,554,'P09 for quiet section edges.',20)+text(824,591,'Test one before combining.',18,MUTED)
 (ROOT/'shortlist.svg').write_text(svg(body,1224,794,'Five shortlisted backgrounds shown on the same landing-page mockup'))


def plan():
 stem=ROOT.name
 out=['---','title: "Erawan v3: 40 subtle background-motion proposals"','date: 2026-11-12','status: Visual motion study; local previews only','---','','# Erawan v3 · subtle background motion','',
 '[Open the animated gallery]('+stem+'/motion-gallery.html) · [Updated palette](2026-11-12-erawan-landing-page.md) · [v2 layout](2026-11-12-erawan-landing-page-visual-plan-v2.md) · [60 use-case ideas](2026-11-12-page-two-use-case-ideas.md)','',
 '## v2 → v3 · layer placement','',f'![What v3 changes: keep the v2 situations and foreground; add one decorative background layer beneath a reading veil.]({stem}/v3-layer-plan.svg)','',
 '## Five directions to compare first','',f'![Five shortlisted motion directions on the same landing-page hero: P01, P09, P17, P25, P33.]({stem}/shortlist.svg)','',
 '## Motion controls and still states','',f'![Default motion, pause, reduced-motion preference, mobile behavior, and offscreen pause.]({stem}/motion-behaviour.svg)','']
 for group in range(5):
  out += [f'## {group+1:02} · {FAMILIES[group]}','', '<details'+(' open' if group==0 else '')+f'><summary>View eight proposals · P{group*8+1:02}–P{group*8+8:02}</summary>','']
  for n in range(group*8+1,group*8+9):
   name=SPECS[n-1][0]
   out += [f'### P{n:02} · {name}','',f'![P{n:02} {name}: three timed mockup frames with background movement, peak opacity, loop duration, and a still reduced-motion state.]({stem}/p{n:02}-storyboard.svg)','',f'[Play P{n:02}]({stem}/motion-gallery.html#p{n:02})','']
  out += ['</details>','']
 out += ['## Historical v2 layout reference · palette superseded above','',f'![Desktop hierarchy retained from v2; the chosen v3 motif belongs behind the hero or section margins, not inside live progress indicators.]({V2.name}/desktop.svg)','',f'![Mobile states retained from v2: opening, selected situation, and connectivity detail.]({V2.name}/mobile-storyboard.svg)','',f'[Regenerate the 40 proposals]({stem}/render-motion-plan.py)','']
 (PARENT/(stem+'.md')).write_text('\n'.join(out))


if __name__=='__main__':
 assert len(SPECS)==40
 for n in range(1,41):board(n)
 gallery();overview();plan()
 print('Generated 40 motion storyboards, animated gallery, three planning boards, and v3 Markdown plan.')
