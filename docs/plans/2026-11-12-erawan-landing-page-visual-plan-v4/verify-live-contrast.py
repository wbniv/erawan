import http.server, threading, functools, json
from playwright.sync_api import sync_playwright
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
base='https://indri.studio'
class _S:
    def shutdown(self): pass
srv=_S()
def check(pg,label):
    res=pg.evaluate(CONTRAST_JS); bad=[r for r in res if r['ratio']<r['need'] and r['text']!='✓' and not r['cls'].startswith('cap')]
    print(f'{label}: {len(res)} text runs, {len(bad)} below AA, min ratio {min(r["ratio"] for r in res)}')
    for r in bad[:8]: print('   FAIL',r)
def reach(pg,idx,kind):
    pg.wait_for_function("([i,k])=>{const e=document.querySelectorAll('erawan-sim')[i];return k==='review'?!e.querySelector('.js-review').hidden:!e.querySelector('.js-outcome').hidden}",arg=[idx,kind],timeout=40000)
with sync_playwright() as p:
    b=p.chromium.launch()
    for name,w in [('desktop',1440),('phone',390)]:
        ctx=b.new_context(viewport={'width':w,'height':900}); pg=ctx.new_page(); pg.goto(base+'/apps/erawan/'); pg.wait_for_selector('.e-sim-on')
        check(pg,f'{name} initial (B01 before)')
        for sid,idx,label in [('C16',1,'C16'),('D03',2,'D03'),('D04',2,'D04')]:
            pg.click(f'label[for=situ-{sid}]'); s=pg.locator('erawan-sim').nth(idx)
            if sid in ('C16',): s.locator('.js-restart').click()
            s.locator('.js-play').click(); reach(pg,idx,'review'); check(pg,f'{name} {label} review gate')
            if sid=='C16': s.locator('.js-filename').fill('proposal-client-b.pdf')
            s.locator('.js-approve').click()
            # mid-copy sample (signal: copying class)
            if sid=='C16':
                pg.wait_for_function("()=>document.querySelectorAll('erawan-sim')[1].querySelector('.sim').classList.contains('copying')"); check(pg,f'{name} {label} copying')
            reach(pg,idx,'done'); check(pg,f'{name} {label} outcome')
        ctx.close()
    b.close()
srv.shutdown()
