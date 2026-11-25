#!/usr/bin/env python3
"""Listing-page (PLP) and category-banner checks.

  python vmm_qc_listings.py --out listings_report.csv [--limit N] [--delay 1.0]

Reads the category pages from the sitemap plus the home page, and writes one row per issue:
  url, title, issue_type, evidence, scope
Checks
  PLP: product tile with no name / 'null' text, no price, price 0, missing or placeholder image
       (unavailable products are allowed and not flagged)
  Banners: two tiles on the same page that lead to the same category (same destination, or the same
       label once plurals and size/type words such as Single/Double/King are ignored)
"""
import argparse, csv, re, sys, time
import requests
from bs4 import BeautifulSoup

BASE = "https://www.vishalmegamart.com"
HEADERS = {"User-Agent": "VMM-internal-QC-bot/0.1 (contact: catalogue-qc)"}
MODIFIERS = {"single", "double", "king", "queen", "size", "and", "the", "for", "all", "other", "more", "new", "bed", "covers", "cover", "fashion"}


def get(url):
    for i in range(3):
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            if r.status_code == 200:
                return r.text
            if r.status_code in (403, 404):
                return None
        except requests.RequestException:
            pass
        time.sleep(2 * (i + 1))
    return None


def category_urls(lang="en-in"):
    urls, queue = [], [BASE + "/sitemap_index.xml"]
    while queue:
        x = get(queue.pop())
        for loc in re.findall(r"<loc>([^<]+)</loc>", x or ""):
            if loc.endswith(".xml"):
                queue.append(loc)
            elif f"/{lang}/" in loc and not re.search(r"/\d{8,}[A-Z]{0,4}(-m)?\.html$", loc):
                urls.append(loc)
    return sorted(set(urls))


def norm_label(label):
    words = re.sub(r"[^a-z ]", " ", label.lower()).split()
    words = [w[:-1] if w.endswith("s") and len(w) > 3 else w for w in words]
    return frozenset(w for w in words if w not in MODIFIERS)


def tile_checks(url, soup):
    rows = []
    for t in soup.select(".product-tile"):
        a = t.select_one(".pdp-link a, a.link")
        name = a.get_text(" ", strip=True) if a else ""
        link = a.get("href", "") if a else ""
        link = BASE + link if link.startswith("/") else link
        txt = t.get_text(" ", strip=True)
        price = t.select_one(".price")
        ptxt = price.get_text(" ", strip=True) if price else ""
        img = t.select_one("img.tile-image")
        src = img.get("src", "") if img else ""
        label = name or "(no name)"
        core = name + " " + ptxt                 # promo and rating text is ignored for the null test
        if not name or re.search(r"\b(null|undefined|NaN)\b", core, re.I):
            rows.append((link or url, label, "PLP: tile with missing name / null text", txt[:100]))
        unavailable = bool(re.search(r"not available", ptxt, re.I) or re.search(r"out of stock|sold out|currently unavailable", txt, re.I))
        if unavailable:
            pass                            # unavailable products are allowed on listing pages
        elif not re.search(r"\d", ptxt) or re.search(r"₹\s*0(\.00)?(\s|$)", ptxt):
            rows.append((link or url, label, "PLP: product shown without a valid price", ptxt[:60]))
        if not src or "placeholder" in src or "null" in src:
            rows.append((link or url, label, "PLP: product shown without an image", src[-60:]))
    return rows


def banner_checks(url, soup):
    """Tiles that lead to the same category. Looks at image tiles outside the header and footer."""
    tiles = []
    for a in soup.find_all("a", href=True):
        im = a.find("img")
        if not im or a.find_parent(["header", "footer", "nav"]):
            continue
        href = a["href"].split("?")[0]
        if not re.search(r"/en-in/[^/]+/", href) or re.search(r"\d{8,}", href):
            continue
        label = (im.get("alt") or a.get_text(" ", strip=True) or "").strip()
        if label:
            tiles.append((href, label))
    rows, seen = [], set()
    for i, (h1, l1) in enumerate(tiles):
        for h2, l2 in tiles[i + 1:]:
            if (h1, l1) == (h2, l2) or (h1, h2) in seen:
                continue
            p1, p2 = h1.rstrip("/"), h2.rstrip("/")
            if p1.startswith(p2 + "/") or p2.startswith(p1 + "/"):
                continue                      # parent and child category (Food / Processed Foods) is normal
            if len([x for x in p1.split("/") if x]) <= 2 or len([x for x in p2.split("/") if x]) <= 2:
                continue                      # a top-level department tile next to its own sub-categories
            seg = lambda p: [x for x in p.split("/") if x][1:2]
            if seg(p1) != seg(p2):
                continue                      # same label in different departments (Women's vs Men's Footwear) is normal
            if re.search(r"\d", l1 + l2):
                continue                      # age bands such as 2-8 Years and 8-16 Years are different categories
            n1, n2 = norm_label(l1), norm_label(l2)
            same_dest = h1.rstrip("/") == h2.rstrip("/") and l1 != l2
            same_cat = n1 and n2 and (n1 == n2 or n1 <= n2 or n2 <= n1) and h1 != h2 and abs(len(n1) - len(n2)) <= 1
            if same_dest or same_cat:
                seen.add((h1, h2))
                rows.append((url, f"{l1} / {l2}", "Banner: same category shown twice",
                             f"'{l1}' -> {h1}  |  '{l2}' -> {h2}"))
    return rows


OFFER_URL = re.compile(r"deal|offer|sale|special|festive|buy-|flat|upto|discount|lowest-price", re.I)


def offer_page_checks(url, soup):
    """Empty offer results: an offer page with no products, or one whose named price offer is not shown on any tile."""
    if not OFFER_URL.search(url.replace(BASE, "")):
        return []
    tiles = soup.select(".product-tile")
    hd = soup.find(["h1", "h2"])
    heading = hd.get_text(" ", strip=True) if hd else url
    if not tiles:
        return [(url, heading, "Offer page: no products shown", "0 product tiles")]
    promos = [t for t in tiles if (t.select_one(".product-tile-promo-messages") or t).select_one(".product-tile-promo-messages") and
              t.select_one(".product-tile-promo-messages").get_text(strip=True)]
    if re.search(r"rs\.?\s*\d+|₹\s*\d+", heading + " " + url, re.I) and not promos:
        return [(url, heading, "Offer page: offer not shown on any product", f"{len(tiles)} tiles, none carries the offer line")]
    return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="listings_report.csv")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--shard", default="1/1")
    a = ap.parse_args()
    urls = [BASE + "/"] + category_urls()
    i, n = (int(x) for x in a.shard.split("/"))
    urls = urls[i - 1::n][:a.limit] if a.limit else urls[i - 1::n]
    rows = []
    for k, u in enumerate(urls, 1):
        html = get(u)
        if not html:
            continue
        soup = BeautifulSoup(html, "lxml")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        rows.append((u, "", "_crawled", ""))          # lets the report know this page was checked today
        rows += tile_checks(u, soup) + banner_checks(u, soup) + offer_page_checks(u, soup)
        if k % 50 == 0:
            print(f"{k}/{len(urls)} listing pages", file=sys.stderr)
        time.sleep(a.delay)
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["url", "title", "issue_type", "evidence", "scope"])
        for r in rows:
            w.writerow(list(r) + ["product"])
    print("Done ->", a.out, len(rows), "rows")


if __name__ == "__main__":
    main()
