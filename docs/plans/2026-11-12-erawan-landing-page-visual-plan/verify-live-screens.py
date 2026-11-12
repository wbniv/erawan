import sys, json
from playwright.sync_api import sync_playwright
URL='https://indri.studio/apps/erawan/'; OUT=sys.argv[1]
def panels(pg): return pg.evaluate("[...document.querySelectorAll('.e-panel')].filter(p=>getComputedStyle(p).display!=='none').map(p=>p.querySelector('h4').textContent.trim())")
with sync_playwright() as p:
    b=p.chromium.launch()
    # 1 layout, errors, picker position
    for name,w,h in [('desktop',1440,900),('tablet',768,1000),('phone',390,844)]:
        ctx=b.new_context(viewport={'width':w,'height':h},reduced_motion='reduce'); pg=ctx.new_page(); errs=[]
        pg.on('console',lambda m: errs.append(m.text) if m.type=='error' else None); pg.on('requestfailed',lambda r: errs.append('FAILED '+r.url))
        pg.goto(URL,wait_until='load'); pg.evaluate("document.querySelectorAll('img[loading=lazy]').forEach(i=>i.loading='eager')"); pg.evaluate("Promise.all([...document.images].map(i=>i.decode().catch(()=>0)))")
        m=pg.evaluate("({scrollWidth:document.documentElement.scrollWidth,clientWidth:document.documentElement.clientWidth})")
        print(f'LAYOUT {name} {w}px: scrollWidth={m["scrollWidth"]} clientWidth={m["clientWidth"]} console_errors={errs}')
        pg.evaluate('scrollTo(0,0)'); pg.screenshot(path=f'{OUT}/live-v2-{name}.png',full_page=True); ctx.close()
    # 2 chooser: click + keyboard, 3 no-JS
    ctx=b.new_context(viewport={'width':1440,'height':900}); pg=ctx.new_page(); pg.goto(URL,wait_until='load')
    print('CHOOSER initial:',panels(pg))
    pg.click('label[for=situ-C16]'); print('CHOOSER click C16:',[x for x in panels(pg) if x.startswith('C')])
    pg.focus('#situ-B01'); pg.keyboard.press('ArrowRight'); pg.keyboard.press('ArrowRight'); print('CHOOSER ArrowRight x2 from B01:',[x for x in panels(pg) if x.startswith('B')])
    pg.keyboard.press('ArrowLeft'); print('CHOOSER ArrowLeft:',[x for x in panels(pg) if x.startswith('B')])
    ctx.close()
    ctx=b.new_context(java_script_enabled=False,viewport={'width':1440,'height':900}); pg=ctx.new_page(); pg.goto(URL,wait_until='load')
    n=pg.evaluate("[...document.querySelectorAll('.e-panel')].filter(p=>getComputedStyle(p).display!=='none').length"); c=pg.evaluate("[...document.querySelectorAll('.e-chip')].filter(c=>getComputedStyle(c).display!=='none').length")
    print(f'NO-JS: visible example panels={n} (expect 12), visible chips={c} (expect 0)')
    g=[a.get_attribute('href') for a in pg.query_selector_all('.e-guide a')]; print('NO-JS guide links:',g)
    pg.evaluate('scrollTo(0,0)'); pg.screenshot(path=f'{OUT}/live-v2-nojs.png',full_page=True); ctx.close()
    # 4 selected-state captures for the plan: C16 chosen on desktop
    ctx=b.new_context(viewport={'width':1440,'height':900},reduced_motion='reduce'); pg=ctx.new_page(); pg.goto(URL,wait_until='load')
    pg.click('label[for=situ-C16]'); pg.click('label[for=situ-D04]'); pg.click('label[for=situ-B06]')
    pg.locator('#situations').scroll_into_view_if_needed()
    pg.evaluate("document.querySelector('#situations').scrollIntoView()"); pg.screenshot(path=f'{OUT}/live-v2-situations.png',clip={'x':0,'y':0,'width':1440,'height':900})
    ctx.close(); b.close()
