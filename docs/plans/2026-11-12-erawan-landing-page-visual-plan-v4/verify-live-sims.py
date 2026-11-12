import sys, http.server, threading, functools, json
from playwright.sync_api import sync_playwright
OUT=sys.argv[1]
base='https://indri.studio'
class _S:
    def shutdown(self): pass
srv=_S()
IDS=['B01','B04','B06','B15','C01','C02','C05','C16','D01','D02','D03','D04']
def sim(pg,i): return pg.locator('erawan-sim').nth(i)
with sync_playwright() as p:
    b=p.chromium.launch()
    ctx=b.new_context(viewport={'width':1440,'height':900}); pg=ctx.new_page(); errs=[]
    pg.on('console',lambda m: errs.append(m.text) if m.type=='error' else None); pg.on('pageerror',lambda e: errs.append('PAGEERROR '+str(e))); pg.on('requestfailed',lambda r: errs.append('FAILED '+r.url))
    pg.goto(base+'/apps/erawan/',wait_until='load')
    pg.wait_for_selector('.e-wf.e-sim-on',timeout=10000)
    print('enhanced workflow cards:',pg.locator('.e-wf.e-sim-on').count(),'of 3 | static panels hidden:',pg.evaluate("[...document.querySelectorAll('.e-panels')].every(e=>getComputedStyle(e).display==='none')"))
    for sid in IDS:
        fam={'B':0,'C':1,'D':2}[sid[0]]; s=sim(pg,fam)
        pg.click(f'label[for=situ-{sid}]')
        t=s.locator('.js-title').inner_text()
        assert t.startswith(sid),(sid,t)
        stages0=s.locator('.js-steps li').count()
        s.locator('.js-play').click()
        # play until the review gate (signal: review block becomes visible) or done
        pg.wait_for_function("(i)=>{const e=document.querySelectorAll('erawan-sim')[i];return !e.querySelector('.js-review').hidden||!e.querySelector('.js-outcome').hidden}",arg=fam,timeout=30000)
        gate=not s.locator('.js-review').is_hidden()
        extra=''
        if gate:
            if sid=='C16':
                s.locator('.js-filename').fill('proposal-client-b.pdf')
            if sid=='D01':
                s.locator('.js-keeper').select_option('1'); extra=' (chose keeper #2)'
            if sid=='D03':
                s.locator('.js-action').select_option('delete'); extra=' (switched intent to review deletion)'
            s.locator('.js-approve').click()
            pg.wait_for_function("(i)=>{const e=document.querySelectorAll('erawan-sim')[i];return !e.querySelector('.js-outcome').hidden}",arg=fam,timeout=40000)
        out=s.locator('.js-outcome-text').inner_text()
        v=s.locator('.js-verify-progress').get_attribute('aria-valuenow'); c=s.locator('.js-copy-progress').get_attribute('aria-valuenow')
        print(f'{sid}: {stages0} stages, review gate={gate}{extra}, copy/scan bar={c}%, verify/action bar={v}% | {out[:96]}')
    # invalid filename on C16 must be rejected
    s=sim(pg,1); pg.click('label[for=situ-C16]'); s.locator('.js-restart').click(); s.locator('.js-play').click()
    pg.wait_for_function("()=>!document.querySelectorAll('erawan-sim')[1].querySelector('.js-review').hidden",timeout=20000)
    s.locator('.js-filename').fill('proposal.pdf'); s.locator('.js-approve').click()
    print('C16 existing name rejected:',s.locator('.js-review-error').inner_text(), '| still at review gate:',not s.locator('.js-review').is_hidden())
    s.locator('.js-filename').fill('a/b.pdf'); s.locator('.js-approve').click(); print('C16 slash rejected:',s.locator('.js-review-error').inner_text()!='')
    # pause / step / restart / keyboard
    pg.click('label[for=situ-B01]'); s=sim(pg,0); s.locator('.js-next').click(); st=s.locator('.js-stage-title').inner_text(); print('step -> stage:',st)
    s.locator('.js-restart').click(); print('restart -> stage:',s.locator('.js-stage-title').inner_text())
    s.locator('.js-next').click(); print('Next at review gate disabled:',s.locator('.js-next').is_disabled(), '| play disabled:',s.locator('.js-play').is_disabled())
    pg.focus('#situ-B01'); pg.keyboard.press('ArrowRight'); print('arrow key switches situation ->',s.locator('.js-title').inner_text())
    pg.evaluate('scrollTo(0,0)'); pg.locator('#backup').scroll_into_view_if_needed()
    pg.screenshot(path=f'{OUT}/live-v4-sim-review.png',clip={'x':0,'y':pg.evaluate("Math.round(document.querySelector('#backup').getBoundingClientRect().top+scrollY)-20"),'width':1440,'height':900},full_page=True)
    print('console errors:',errs[:3]); ctx.close()
    # reduced motion = step-only
    ctx=b.new_context(viewport={'width':1440,'height':900},reduced_motion='reduce'); pg=ctx.new_page(); pg.goto(base+'/apps/erawan/',wait_until='load'); pg.wait_for_selector('.e-sim-on')
    s=sim(pg,0); print('REDUCED: play button text =',repr(s.locator('.js-play').inner_text()),'disabled =',s.locator('.js-play').is_disabled(),'| packets hidden:',pg.evaluate("getComputedStyle(document.querySelector('.sim-packet')).display"))
    for _ in range(1): s.locator('.js-next').click()
    s.locator('.js-approve').click(); print('REDUCED: after approve stage =',s.locator('.js-stage-title').inner_text(),'| focus on Next:',pg.evaluate("document.activeElement.classList.contains('js-next')"))
    ctx.close()
    # no JS: static examples
    ctx=b.new_context(java_script_enabled=False,viewport={'width':1440,'height':900}); pg=ctx.new_page(); pg.goto(base+'/apps/erawan/',wait_until='load')
    print('NO-JS: static panels visible =',pg.evaluate("[...document.querySelectorAll('.e-panel')].filter(p=>getComputedStyle(p).display!=='none').length"),'| simulation visible =',pg.evaluate("[...document.querySelectorAll('erawan-sim')].filter(e=>getComputedStyle(e).display!=='none').length"))
    ctx.close()
    for name,w,h in [('desktop',1440,900),('tablet',768,1000),('phone',390,844)]:
        ctx=b.new_context(viewport={'width':w,'height':h},reduced_motion='reduce'); pg=ctx.new_page(); pg.goto(base+'/apps/erawan/',wait_until='load'); pg.wait_for_selector('.e-sim-on')
        print(f'LAYOUT {name}:',pg.evaluate("({sw:document.documentElement.scrollWidth,cw:document.documentElement.clientWidth})"))
        pg.evaluate('scrollTo(0,0)'); pg.screenshot(path=f'{OUT}/live-v4-{name}.png',full_page=True); ctx.close()
    b.close()
srv.shutdown()
