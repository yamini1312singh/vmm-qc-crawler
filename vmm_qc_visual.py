"""Home screen checks in a real browser (the banners and tiles are built by JavaScript).

Checks (IDs match the 'Crawler Parameters' tab):
  C02  all 9 department tiles are shown, each with a label and a link
  C06  every banner / tile link on the home page opens (HTTP 200)
  C07  every hero-banner link lands on a listing that has at least 1 product
  C11  every hero-slider slide has a loaded image and a link
  C12  header and footer controls are present (search, cart, login, wishlist, About/Contact/FAQ/Returns/Privacy/Terms links) and open
(C03/C04 need product rails on the home page; the web home page currently has none, so they cannot fail.)

Output rows: url,title,issue_type,evidence,scope
"""
import argparse, csv, json, os, re, sys
from concurrent.futures import ThreadPoolExecutor

import requests
from playwright.sync_api import sync_playwright

BASE = "https://www.vishalmegamart.com"
DEPTS = {"women": "Women", "kids-and-infants": "Kids & Infants", "mens-fashion": "Men's Fashion",
         "home-and-kitchen": "Home & Kitchen", "appliances": "Appliances", "travel": "Travel", "food": "Food",
         "personal-care": "Personal Care", "household-care": "Household Care"}
FOOTER = ["about us", "contact us", "faq", "returns", "privacy", "terms"]
HEADERS = {"User-Agent": "Mozilla/5.0 (VMM-QC)"}

ANCHORS_JS = """() => [...document.querySelectorAll('a[href]')].map(a => ({
  h: a.href, t: (a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 80), img: !!a.querySelector('img'),
  header: !!a.closest('header'), footer: !!a.closest('footer'), hero: !!a.closest('.hero-slider')}))"""
SLIDES_JS = """() => [...document.querySelectorAll('.hero-slider .slick-slide:not(.slick-cloned)')].map(s => {
  const i = s.querySelector('img'), a = s.querySelector('a[href]');
  const src = i ? (i.currentSrc || i.src || i.dataset.src || i.dataset.lazy || '') : '';
  return {img: src, ok: !!src && !src.startsWith('data:') && !(i.complete && i.naturalWidth === 0 && i.currentSrc), href: a ? a.href : ''}})"""


def status(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=30, allow_redirects=True)
        return r.status_code, r.text if r.status_code == 200 else ""
    except Exception as e:
        return 0, ""


def product_count(html):
    return len(re.findall(r'class="[^"]*product-tile', html))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="visual_report.csv")
    ap.add_argument("--review-dir", default="review")
    a = ap.parse_args()
    os.makedirs(a.review_dir, exist_ok=True)
    rows, stats = [], {"home_links": 0, "home_banners": 0}
    H = BASE + "/"

    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        try:
            pg.goto(H, timeout=60000, wait_until="networkidle"); pg.wait_for_timeout(2500)
            for y in range(0, 9000, 600):
                pg.evaluate(f"scrollTo(0,{y})"); pg.wait_for_timeout(250)
            pg.evaluate("scrollTo(0,0)"); pg.wait_for_timeout(500)
        except Exception as e:
            rows.append((H, "Home screen", "Home screen did not load in the browser", repr(e)[:150], "product"))
            b.close(); finish(a, rows, stats); return
        anchors = pg.evaluate(ANCHORS_JS)
        slides = pg.evaluate(SLIDES_JS)
        has_search = pg.evaluate("!!document.querySelector('input[type=search], input[name=q], input[placeholder*=earch i]')")
        b.close()

    # C02: department tiles
    found = {}
    for an in anchors:
        m = re.fullmatch(re.escape(BASE) + r"/en-in/([a-z\-]+?)(?:-\d+)?/?", an["h"])      # Appliances lives at /appliances-1/ (301 from /appliances/)
        if m and m.group(1) in DEPTS and an["t"] and not an["header"] and not an["footer"]:
            found[m.group(1)] = an["t"]
    missing = [DEPTS[d] for d in DEPTS if d not in found]
    if missing:
        rows.append((H, "Home screen", "Home screen: department tile missing", "missing: " + ", ".join(missing), "product"))

    # C11: hero slider health
    stats["home_banners"] = len(slides)
    if not slides:
        rows.append((H, "Home screen", "Home screen: no hero banners found", "hero slider has no slides", "product"))
    for n, s in enumerate(slides, 1):
        if not s["ok"]:
            rows.append((H, "Home screen", "Home screen: banner slide has no image", f"slide {n}", "product"))
        if not s["href"]:
            rows.append((H, "Home screen", "Home screen: banner slide has no link", f"slide {n}", "product"))

    # C06: every banner / tile link opens
    links = sorted({an["h"].split("#")[0] for an in anchors
                    if an["h"].startswith(BASE) and not an["header"] and not an["footer"]
                    and "/on/demandware.store/" not in an["h"] and "javascript" not in an["h"]})
    stats["home_links"] = len(links)
    with ThreadPoolExecutor(6) as ex:
        res = dict(zip(links, ex.map(status, links)))
    for u, (code, _) in res.items():
        if code != 200:
            rows.append((u, "Home screen", "Home screen: link does not open", f"HTTP {code} from the home page", "product"))

    # C07: hero banners land on a real listing (at least 1 product)
    for n, s in enumerate(slides, 1):
        u = s["href"].split("#")[0]
        if not u or "/en-in/" not in u:
            continue
        code, html = res.get(u) or status(u)
        if code == 200 and re.search(r"/\d{8,}", u) is None and product_count(html) == 0:
            rows.append((u, "Home screen", "Home screen: banner opens a page with no products", f"banner {n}", "product"))

    # C12: header and footer controls
    if not has_search:
        rows.append((H, "Home screen", "Home screen: header control missing", "search box", "product"))
    hl = " ".join(an["h"] for an in anchors if an["header"])
    for name, pat in (("cart", "checkout|cart"), ("login", "login|account"), ("wishlist", "wishlist")):
        if not re.search(pat, hl):
            rows.append((H, "Home screen", "Home screen: header control missing", name, "product"))
    ft = [an for an in anchors if an["footer"]]
    for w in FOOTER:
        hit = [an for an in ft if w in an["t"].lower()]
        if not hit:
            rows.append((H, "Home screen", "Home screen: footer link missing", w, "product"))
        else:
            code, _ = status(hit[0]["h"])
            if code != 200:
                rows.append((hit[0]["h"], "Home screen", "Home screen: footer link does not open", f"'{w}' HTTP {code}", "product"))
    finish(a, rows, stats)


def finish(a, rows, stats):
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["url", "title", "issue_type", "evidence", "scope"]); w.writerows(rows)
    json.dump(stats, open(os.path.join(a.review_dir, "visual_stats.json"), "w"))
    print(f"{len(rows)} issue rows; {stats}")


if __name__ == "__main__":
    main()
