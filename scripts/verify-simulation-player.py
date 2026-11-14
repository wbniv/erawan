#!/usr/bin/env python3
"""Browser checks for the v5 player, on a local preview or deployed URL."""
import argparse,json
from pathlib import Path
from playwright.sync_api import sync_playwright
p=argparse.ArgumentParser();p.add_argument('--url',default='http://localhost:4321/apps/erawan/');p.add_argument('--output',type=Path,default=Path('/tmp/erawan-v5-qa'));a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
with sync_playwright() as pw:
 b=pw.chromium.launch(headless=True)
 page=b.new_page(viewport={'width':1440,'height':1000}); errors=[]; page.on('pageerror',lambda e:errors.append(str(e)));page.goto(a.url, wait_until="domcontentloaded", timeout=120000);page.wait_for_selector('.replay-controls:not([hidden])')
 for family in ['backup','consolidate','duplicates']:
  host=page.locator(f'erawan-sim[data-family="{family}"]'); data=json.loads(host.locator('script[type="application/json"]').text_content())
  for s in data:
   page.locator(f'label[for="situ-{s["id"]}"]').click()
   assert s['id'] in host.locator('.replay-title').inner_text()
   for i, frame in enumerate(s['frames']):
    host.locator('.replay-frame').evaluate('(i)=>i.decode()')
    assert host.locator('.replay-active code').inner_text()==frame['command']
    if frame['gate']: assert host.locator('.replay-play').is_disabled()
    if i<len(s['frames'])-1: host.locator('.replay-step').click()
   assert host.locator('.replay-position').inner_text()==f'{len(s["frames"])} / {len(s["frames"])}'
   assert host.locator('.replay-step').is_disabled()
   host.locator('.replay-restart').click(); assert host.locator('.replay-position').inner_text().startswith('1 /')
   print('PASS',s['id'],len(s['frames']),'frames',flush=True)
 host=page.locator('erawan-sim[data-family="backup"]');page.locator('label[for="situ-B01"]').click();host.locator('.replay-play').click();page.wait_for_timeout(1100);host.locator('.replay-play').click();pos=host.locator('.replay-position').inner_text();page.wait_for_timeout(1100);assert host.locator('.replay-position').inner_text()==pos
 for width in [1440,768,390,320]:
  page.set_viewport_size({'width':width,'height':1000});host.locator('.replay').scroll_into_view_if_needed();img=host.locator('.replay-frame');img.evaluate('(i)=>i.decode()')
  dimensions=img.evaluate('(i)=>({w:i.clientWidth,h:i.clientHeight,nw:i.naturalWidth,nh:i.naturalHeight})');assert abs(dimensions['w']/dimensions['h']-dimensions['nw']/dimensions['nh'])<.02
  assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
  host.locator('.replay').screenshot(path=str(a.output/f'player-{width}.png'))
  host.locator('.replay-expand').click();assert host.locator('dialog').evaluate('(d)=>d.open');host.locator('.replay-zoom').click();assert host.locator('dialog').evaluate('(d)=>d.classList.contains("zoomed")');page.keyboard.press('Escape');assert host.locator('.replay-expand').evaluate('(e)=>e===document.activeElement')
  print('PASS layout, scale, dialog',width,flush=True)
 page.emulate_media(reduced_motion='reduce');assert host.locator('.replay-play').is_disabled();host.locator('.replay-step').click();assert not errors,errors
 context=b.new_context(java_script_enabled=False);plain=context.new_page();plain.goto(a.url, wait_until="domcontentloaded", timeout=120000);assert plain.locator('noscript img').count()>100
 print('PASS reduced motion, no-JS transcripts, zero page errors',flush=True);b.close()
