import json, sys
from playwright.sync_api import sync_playwright
URL='https://indri.studio/apps/erawan/'

CONTRAST_JS = r'''
() => {
  const parse = c => { const m = c.match(/rgba?\(([^)]+)\)/); if(!m) return null; const p=m[1].split(/[ ,\/]+/).filter(Boolean).map(Number); return {r:p[0],g:p[1],b:p[2],a:p.length>3?p[3]:1}; };
  const lum = ({r,g,b}) => { const f=v=>{v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4)}; return 0.2126*f(r)+0.7152*f(g)+0.0722*f(b); };
  const blend = (fg,bg) => ({r:fg.r*fg.a+bg.r*(1-fg.a), g:fg.g*fg.a+bg.g*(1-fg.a), b:fg.b*fg.a+bg.b*(1-fg.a), a:1});
  const bgOf = el => { let stack=[]; for(let e=el;e;e=e.parentElement){ const c=parse(getComputedStyle(e).backgroundColor); if(c&&c.a>0){stack.push(c); if(c.a===1)break;} } let base={r:61,g:56,b:51,a:1}; // surface fallback
    for(let i=stack.length-1;i>=0;i--) base=blend(stack[i],base); return base; };
  const out=[]; const root=document.querySelector('.erawan');
  const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
  const seen=new Set();
  while(walker.nextNode()){
    const t=walker.currentNode; if(!t.textContent.trim()) continue;
    const el=t.parentElement; if(seen.has(el)) continue; seen.add(el);
    const cs=getComputedStyle(el); if(cs.visibility==='hidden'||cs.display==='none') continue;
    const r=el.getBoundingClientRect(); if(r.width===0||r.height===0) continue;
    if(el.closest('.sr-only')) continue;
    const bg=bgOf(el); let fg=parse(cs.color); fg=blend(fg,bg);
    const L1=lum(fg),L2=lum(bg); const ratio=(Math.max(L1,L2)+0.05)/(Math.min(L1,L2)+0.05);
    const size=parseFloat(cs.fontSize), bold=parseInt(cs.fontWeight)>=700; const large=size>=24||(size>=18.66&&bold);
    out.push({text:t.textContent.trim().slice(0,38), ratio:Math.round(ratio*100)/100, need:large?3:4.5, size, cls:(el.className||el.tagName).toString().slice(0,30)});
  }
  return out;
}
'''

with sync_playwright() as p:
    b=p.chromium.launch()
    # ---- contrast (desktop and mobile layouts differ in CSS)
    for name,w in [('desktop',1440),('mobile',390)]:
        pg=b.new_page(viewport={'width':w,'height':900}); pg.goto(URL,wait_until='load')
        res=pg.evaluate(CONTRAST_JS)
        bad=[r for r in res if r['ratio']<r['need'] and r['text']!='✓']
        print(f'CONTRAST {name}: {len(res)} text runs, {len(bad)} below AA, min ratio {min(r["ratio"] for r in res)}')
        for r in bad[:12]: print('   FAIL',r)
        pg.close()
    # ---- keyboard
    pg=b.new_page(viewport={'width':1440,'height':900}); pg.goto(URL,wait_until='load')
    stops=[]
    for i in range(70):
        pg.keyboard.press('Tab')
        info=pg.evaluate('''()=>{const e=document.activeElement; if(!e||e===document.body) return null; const cs=getComputedStyle(e); const r=e.getBoundingClientRect();
          return {tag:e.tagName, text:(e.innerText||e.getAttribute('aria-label')||'').trim().slice(0,28), href:e.getAttribute('href')||'', outline:cs.outlineStyle+' '+cs.outlineWidth, visible:r.width>0&&r.height>0}}''')
        if info is None: break
        stops.append(info)
        if len(stops)>1 and stops[-1]==stops[0]: stops.pop(); break
    erawan=[s for s in stops if s['href'] and not s['href'].startswith('/#')]
    print(f'KEYBOARD: {len(stops)} tab stops')
    for s in stops: print('  ',s['tag'],repr(s['text']),s['href'][:44],'| outline',s['outline'],'' if s['visible'] else '| NOT VISIBLE')
    noring=[s for s in stops if s['outline'].startswith('none') or s['outline'].split()[-1] in ('0px',)]
    print('   stops with no outline style at focus time:',len(noring))
    # anchors resolve
    ids=pg.evaluate("[...document.querySelectorAll('a[href^=\"#\"]')].map(a=>[a.getAttribute('href'),!!document.querySelector(a.getAttribute('href'))])")
    print('   in-page anchors:',ids)
    # keyboard activation of a hash link moves focus/scroll
    pg.goto(URL,wait_until='load'); pg.focus('a[href="#situations"]'); pg.keyboard.press('Enter')
    top=pg.evaluate("Math.round(document.querySelector('#situations').getBoundingClientRect().top)")
    print('   Enter on "Workflows" -> #situations top at',top,'px (header offset ok if < ~160)')
    pg.close()
    # ---- zoom / reflow
    for label,w in [('200% (720 css px)',720),('400% (320 css px)',320)]:
        pg=b.new_page(viewport={'width':w,'height':900}); pg.goto(URL,wait_until='load')
        m=pg.evaluate('''()=>{const de=document.documentElement; const over=[...document.querySelectorAll('.erawan *')].filter(e=>{const r=e.getBoundingClientRect(); return r.width>0&&r.right>de.clientWidth+1&&!e.closest('svg')}).slice(0,5).map(e=>e.tagName+'.'+(e.className.toString().slice(0,20))); return {sw:de.scrollWidth,cw:de.clientWidth,over}}''')
        print(f'ZOOM {label}: scrollWidth={m["sw"]} clientWidth={m["cw"]} overflowing={m["over"]}')
        pg.close()
    # text-only zoom: root font-size x2
    pg=b.new_page(viewport={'width':1440,'height':900}); pg.goto(URL,wait_until='load')
    pg.add_style_tag(content='html{font-size:200% !important}')
    m=pg.evaluate("({sw:document.documentElement.scrollWidth,cw:document.documentElement.clientWidth})")
    print('ZOOM text-only root 200% @1440:',m, '(page sizes in px, so text may not scale)')
    pg.close()
    # ---- reduced motion
    ctx=b.new_context(reduced_motion='reduce',viewport={'width':1440,'height':900}); pg=ctx.new_page(); pg.goto(URL,wait_until='load')
    anims=pg.evaluate('''()=>document.getAnimations().map(a=>({target:(a.effect&&a.effect.target)?(a.effect.target.tagName+'.'+(a.effect.target.className.toString().slice(0,24))):'?', name:a.animationName||a.transitionProperty||'', state:a.playState}))''')
    sb=pg.evaluate("getComputedStyle(document.documentElement).scrollBehavior")
    inside=pg.evaluate("[...document.querySelectorAll('.erawan *')].filter(e=>{const c=getComputedStyle(e);return c.animationName!=='none'||parseFloat(c.transitionDuration)>0}).length")
    print('REDUCED MOTION: running animations',anims,'| scroll-behavior',sb,'| animated/transitioned elements inside .erawan:',inside)
    ctx.close()
    ctx=b.new_context(viewport={'width':1440,'height':900}); pg=ctx.new_page(); pg.goto(URL,wait_until='load')
    print('NORMAL MOTION animations:',[(a['target'],a['name']) for a in pg.evaluate('''()=>document.getAnimations().map(a=>({target:(a.effect&&a.effect.target)?(a.effect.target.tagName+'.'+(a.effect.target.className.toString().slice(0,24))):'?', name:a.animationName||''}))''')])
    b.close()
