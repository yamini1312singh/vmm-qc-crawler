"""Where do department links appear on the home page? Prints every link to a department landing page with its place
(header / footer / hero banner / body) and saves a full-page screenshot."""
import re, sys, json
sys.path.insert(0, ".")
from playwright.sync_api import sync_playwright
import vmm_qc_visual as v
with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.goto(v.BASE + "/en-in/", timeout=60000, wait_until="networkidle"); pg.wait_for_timeout(2500)
    for y in range(0, 9000, 600):
        pg.evaluate(f"scrollTo(0,{y})"); pg.wait_for_timeout(250)
    pg.evaluate("scrollTo(0,0)"); pg.wait_for_timeout(500)
    anchors = pg.evaluate(v.ANCHORS_JS)
    pos = pg.evaluate("""() => [...document.querySelectorAll('a[href*="/en-in/"]')].filter(a => /\\/en-in\\/(women|kids-and-infants|mens-fashion|home-and-kitchen|appliances|travel|food|personal-care|household-care)\\/?$/.test(a.href)).map(a => { const r = a.getBoundingClientRect(); return {h: a.href, t: (a.innerText||'').trim().slice(0,40), y: Math.round(r.top + scrollY), vis: r.width>0 && r.height>0} })""")
    pg.screenshot(path="home_full.png", full_page=True)
    b.close()
print("HOME LINKS TO DEPARTMENT PAGES (place, text, link):")
for an in anchors:
    m = re.fullmatch(re.escape(v.BASE) + r"/en-in/([a-z\-]+)/?", an["h"])
    if m and m.group(1) in v.DEPTS:
        place = "header" if an["header"] else "footer" if an["footer"] else "hero banner" if an["hero"] else "body"
        print(f"  {v.DEPTS[m.group(1)]:16} {place:12} text={an['t']!r:30} img={an['img']}")
print("Appliances links of any kind:", [a for a in anchors if "appliances" in a["h"]][:15])
print("positions", json.dumps(pos)[:1500])
