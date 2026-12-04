#!/usr/bin/env python3
"""Golden-master dump of the Erawan simulations.

Steps every situation deterministically (Next, seek to 0/50/100 %, every review option,
invalid and valid approvals) and records each player state's HTML and the static panels.
Run it against two builds and diff the JSON: identical output means identical behaviour.

Usage: golden-sims.py BASE_URL OUT.json     e.g. https://indri.studio  or  http://localhost:4330
Run without `python -I` (Playwright must be importable).
"""
import json, re, sys
if len(sys.argv) == 2 and sys.argv[1] in ("-h", "--help") or len(sys.argv) != 3:
    print(__doc__); sys.exit(0 if len(sys.argv) == 2 and sys.argv[1] in ("-h", "--help") else 2)
from playwright.sync_api import sync_playwright

BASE, OUT = sys.argv[1].rstrip("/"), sys.argv[2]
IDS = ["B01","B04","B06","B15","C01","C02","C05","C16","D01","D02","D03","D04"]
FAM = {"B": 0, "C": 1, "D": 2}
BAD_NAMES = ["proposal.pdf", "a/b.pdf", "", "..", "x\\y.pdf"]
rec = {}

def snap(pg, i):
    html = pg.evaluate("(i)=>document.querySelectorAll('erawan-sim')[i].querySelector('.sim').outerHTML", i)
    return re.sub(r"sim\d+-", "simN-", html)

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1440, "height": 900}).new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/apps/erawan/", wait_until="load")
    pg.wait_for_selector(".e-wf.e-sim-on", timeout=60000)
    rec["static-panels"] = pg.evaluate("[...document.querySelectorAll('.e-panel')].map(e=>e.outerHTML.replace(/data-astro-cid-[a-z0-9]+=\"\"/g,''))")
    rec["chips"] = pg.evaluate("[...document.querySelectorAll('.e-chip')].map(e=>e.textContent.trim())")
    for sid in IDS:
        i = FAM[sid[0]]; s = pg.locator("erawan-sim").nth(i)
        pg.click(f"label[for=situ-{sid}]")
        s.locator(".js-restart").click()
        step = 0
        def mark(tag): rec[f"{sid}|{step:02d}|{tag}"] = snap(pg, i)
        mark("start")
        # walk stages with Next until the review gate or the end; at each timed stage also seek 50/100 %
        while True:
            if s.locator(".js-review").is_visible(): break
            if s.locator(".js-next").is_disabled(): break
            for pct in (50, 100):
                if not s.locator(".js-seek").is_disabled():
                    s.locator(".js-seek").evaluate(f"(e)=>{{e.value='{pct}';e.dispatchEvent(new Event('input',{{bubbles:true}}))}}")
                    mark(f"seek{pct}")
            s.locator(".js-next").click(); step += 1; mark("next")
        if s.locator(".js-review").is_visible():
            mark("gate")
            if sid == "C16":
                for name in BAD_NAMES:
                    s.locator(".js-filename").fill(name); s.locator(".js-approve").click(); mark(f"bad:{name!r}")
                s.locator(".js-filename").fill("proposal-client-b.pdf"); mark("valid-filled")
            if s.locator(".js-keeper").count():
                n = s.locator(".js-keeper option").count()
                acts = [o for o in s.locator(".js-action option").evaluate_all("(os)=>os.map(o=>o.value)")] if s.locator(".js-action").count() else [None]
                for k in range(n):
                    for a in acts:
                        s.locator(".js-keeper").select_option(str(k))
                        if a: s.locator(".js-action").select_option(a)
                        mark(f"keeper{k}-action{a}")
                s.locator(".js-keeper").select_option(str(n - 1))
                if acts[-1]: s.locator(".js-action").select_option(acts[-1])
            s.locator(".js-approve").click(); step += 1
            # Approve starts playback. Freeze it and rewind the stage so every later state is
            # a function of the stage and the seek position only, never of elapsed wall time.
            if s.locator(".js-play").inner_text() == "Pause": s.locator(".js-play").click()
            if not s.locator(".js-seek").is_disabled():
                s.locator(".js-seek").evaluate("(e)=>{e.value='0';e.dispatchEvent(new Event('input',{bubbles:true}))}")
            mark("approved")
            while not s.locator(".js-next").is_disabled():
                for pct in (50, 100):
                    if not s.locator(".js-seek").is_disabled():
                        s.locator(".js-seek").evaluate(f"(e)=>{{e.value='{pct}';e.dispatchEvent(new Event('input',{{bubbles:true}}))}}")
                        mark(f"seek{pct}")
                s.locator(".js-next").click(); step += 1; mark("next")
    rec["page-errors"] = errors
    b.close()
json.dump(rec, open(OUT, "w"), indent=1, sort_keys=True)
print(f"{len(rec)} records, {len(errors)} page errors -> {OUT}")
