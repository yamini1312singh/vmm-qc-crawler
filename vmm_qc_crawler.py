#!/usr/bin/env python3
"""
VMM catalogue QC crawler (first version, untested against the live site).

Usage:
    pip install requests beautifulsoup4 lxml
    python vmm_qc_crawler.py --out vmm_qc_report.csv --delay 1.0 [--limit 500]

How it works:
  1. Collects product URLs from the sitemap (Salesforce Commerce Cloud normally
     publishes /sitemap_index.xml). If that is blocked or empty, pass your own
     list with --urls urls.txt (one product URL per line).
  2. Fetches each product page, runs the checks below, writes one row per issue.
  3. Run it from a normal network, keep the delay at 1s or more, and check
     robots.txt / get internal approval before a full crawl.
Selectors are deliberately text-based because the page markup was not inspected;
tune them against a few real pages first.
"""
import argparse, csv, json, re, sys, time, collections
import requests
from bs4 import BeautifulSoup

BASE = "https://www.vishalmegamart.com"
HEADERS = {"User-Agent": "VMM-internal-QC-bot/0.1 (contact: catalogue-qc)"}

PLACEHOLDERS = ["Modal Title", "Lorem ipsum", "within days of", "Privacy Privacy", "image number null"]
KNOWN_TYPOS = {"handkercheif": "handkerchief", "ingrediants": "ingredients",
               "quaranteed": "guaranteed", "ratten": "rattan", "vishalmegamarket": "vishalmegamart"}
COLOUR_WORDS = ["Black", "White", "Off White", "Navy Blue", "Blue", "Light Blue", "Dark Blue", "Mid Blue",
                "Green", "Mint Green", "Sage Green", "Olive Green", "Red", "Maroon", "Wine", "Pink",
                "Fuchsia", "Coral", "Orange", "Rust", "Yellow", "Purple", "Lilac", "Brown", "Beige",
                "Grey", "Light Grey", "Khaki", "Aqua"]


def get(url, retries=2):
    for i in range(retries + 1):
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


def sitemap_urls(limit=None, lang="en-in"):
    urls, queue = [], [BASE + "/sitemap_index.xml"]
    while queue:
        xml = get(queue.pop())
        if not xml:
            continue
        soup = BeautifulSoup(xml, "xml")
        for loc in soup.find_all("loc"):
            u = loc.text.strip()
            if u.endswith(".xml"):
                queue.append(u)
            elif re.search(r"/\d{8,}[A-Z]{0,4}(-m)?\.html$", u):   # product URLs end in the SKU (food ends -m)
                if not lang or f"/{lang}/" in u:
                    urls.append(u)
        if limit and len(urls) >= limit:
            break
    return urls[:limit] if limit else urls


def title_checks(title):
    issues = []
    if title != title.strip() or "  " in title:
        issues.append(("Title: extra/trailing space", title))
    plain = re.sub(r"#\w+|KitKat|iPhone|YouTube|WhatsApp", "", title)
    if re.search(r"[a-z][A-Z][a-z]", plain) and not re.search(r"\b(Mc|Mac|iP|Tre)", plain):
        issues.append(("Title: missing space / odd casing inside word", title))
    if re.search(r"&amp;|&#\d+;", title):
        issues.append(("Title: HTML entity leak", title))
    if re.search(r"\b(\w+)\s+\1\b", title, re.I):
        issues.append(("Title: repeated word", title))
    if re.search(r"\d\s?(Kg|KG|kG|Gm|GM|gm|Ltr|ltr|ML|Ml)\b", title):
        issues.append(("Title: non-standard unit (use kg, g, L, ml)", title))
    if re.search(r"\d(?:W|JAR|Jar|ml|L|g|kg)\b", title) and re.search(r"\d\s(?:W|JAR)\b", title):
        issues.append(("Title: inconsistent number-unit spacing", title))
    if re.search(r"\d(JAR|Jar|PC|Pc|Pcs)\b", title):
        issues.append(("Title: number glued to word (e.g. 3JAR)", title))
    words = [w.lower() for w in re.findall(r"[A-Za-z]{4,}", title)]
    dup = [w for w, c in collections.Counter(words).items() if c > 1]
    if dup:
        issues.append(("Title: word repeated (review)", f"{title}  [{', '.join(dup)}]"))
    if re.search(r"\b(JAR|PACK|SET|COMBO)\b", title) and not title.isupper():
        issues.append(("Title: stray ALL-CAPS word", title))
    if re.search(r"\w\.\d|\d\.[A-Za-z]", title) and not re.search(r"\d\.\d", title):
        issues.append(("Title: stray full stop", title))
    if re.search(r"\b(Men|Women|Girls|Boys)\b(?!')", title) and re.search(r"\b(Men's|Women's|Girls'|Boys')", title):
        issues.append(("Title: mixed possessive style", title))
    if re.search(r"\b(Hair fall|hair Fall)\b", title):
        issues.append(("Title: inconsistent capitalisation", title))
    for typo in KNOWN_TYPOS:
        if typo in title.lower():
            issues.append(("Title: known typo", title))
    if len(title) > 120:
        issues.append(("Title: too long (>120 chars)", title))
    return issues


def clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


def check_page(url, html):
    soup = BeautifulSoup(html, "lxml")

    # Structured data first (scripts are removed afterwards so JS never counts as page text)
    ld = {}
    for sc in soup.find_all("script", type="application/ld+json"):
        try:
            d = json.loads(sc.string or "")
            if isinstance(d, dict) and d.get("@type") == "Product":
                ld = d
                break
        except ValueError:
            pass
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    el = soup.select_one(".product-name")
    og = soup.find("meta", property="og:title")
    title = clean(el.get_text(" ")) if el else clean((og or {}).get("content", "")).replace(" | Vishal Mega Mart India", "")
    brand = clean(((ld.get("brand") or {}).get("name")) if isinstance(ld.get("brand"), dict) else "")
    text = soup.get_text(" ", strip=True)
    issues = list(title_checks(title))

    # Placeholder / template text in visible copy
    for ph in PLACEHOLDERS:
        if ph.lower() in text.lower():
            issues.append(("Placeholder / template text visible on page", ph))
    for typo in KNOWN_TYPOS:
        if typo in text.lower():
            issues.append(("Known typo on page", typo))

    # Mandatory fields (Legal Metrology + PDP basics); text-based, so confirm on a few pages
    if not re.search(r"\bMRP\b|M\.R\.P|Price reduced from", text):
        issues.append(("MRP not shown on PDP", ""))
    if not re.search(r"Net (Quantity|Qty|Weight|Wt)|Net Content", text, re.I):
        issues.append(("Net quantity not labelled", ""))
    if not re.search(r"Manufacturer", text, re.I):
        issues.append(("Manufacturer details missing", ""))
    if not re.search(r"Country of origin", text, re.I):
        issues.append(("Country of origin missing", ""))
    desc = soup.select_one("[class*=description], #description, .product-description")
    if not desc or len(clean(desc.get_text())) < 40:
        issues.append(("No product description", ""))
    if re.search(r"\b0 Reviews?\b", text) and soup.select("[class*=star]"):
        issues.append(("Star rating shown with 0 reviews", ""))

    # Structured data (SEO / rich results)
    if ld:
        d = clean(str(ld.get("description", "")))
        if d.upper() == "SPECIFICATIONS" or len(d) < 15:
            issues.append(("Structured data: description is a placeholder", d))
        imgs = ld.get("image") or []
        if not imgs or any(i is None for i in imgs):
            issues.append(("Structured data: image URLs are null", f"{len(imgs)} images listed"))
        # Brand must be visible in the page title (the brand-less name in JSON-LD itself is fine)
        if brand and title:
            def norm(s):
                return re.sub(r"[^a-z0-9]", "", s.lower().replace("&", "and"))
            if norm(brand) not in norm(title):
                issues.append(("Brand missing from visible title (generic title)", f"brand '{brand}' | title '{title}'"))
        elif not brand:
            issues.append(("No brand in structured data", ""))
    else:
        issues.append(("No Product structured data", ""))

    # Images
    alts = [i.get("alt", "") for i in soup.find_all("img")]
    bad = [a for a in alts if re.search(r",\s*,|\bnull\b", a)]
    if bad:
        issues.append(("Image alt text malformed (empty field / null)", bad[0]))
    if any(a.strip() == "Banner-1" for a in alts):
        issues.append(("Placeholder alt text 'Banner-1'", ""))

    # Title colour vs images/swatches (brand names such as 'Pink Almirah' are ignored)
    t = title.replace(brand, "") if brand else title
    t_colours = [c for c in COLOUR_WORDS if re.search(rf"\b{c}\b", t)]
    if t_colours:
        main = max(t_colours, key=len)
        if main.lower() not in " ".join(alts).lower():
            issues.append(("Title colour not found in image alt/swatch", f"title colour '{main}'"))

    return title, [(url, title, tag, ev) for tag, ev in issues]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="vmm_qc_report.csv")
    ap.add_argument("--urls", help="file with product URLs, one per line")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--shard", default="1/1", help="i/n: crawl every n-th URL starting at i (to split a full run)")
    ap.add_argument("--lang", default="en-in", help="en-in, hi-in, or '' for all languages")
    ap.add_argument("--delay", type=float, default=1.0)
    a = ap.parse_args()

    urls = [l.strip() for l in open(a.urls) if l.strip()] if a.urls else sitemap_urls(None, a.lang)
    if not urls:
        sys.exit("No product URLs found. Supply --urls urls.txt")
    i, n_sh = (int(x) for x in a.shard.split("/"))
    urls = urls[i - 1::n_sh]
    if a.limit:
        urls = urls[:a.limit]

    titles = collections.defaultdict(list)
    buf = []
    class Buf:                      # collect rows so issues can be tagged by scope at the end
        def writerow(self, r): buf.append(r)
        def writerows(self, rs): buf.extend(rs)
    if True:
        w = Buf()
        for n, u in enumerate(urls, 1):
            html = get(u)
            if not html:
                w.writerow([u, "", "Page not fetchable", ""])
                continue
            try:
                title, rows = check_page(u, html)
            except Exception as e:           # one bad page must not stop the run
                w.writerow([u, "", "Checker error", repr(e)])
                continue
            titles[title].append(u)
            w.writerows(rows)
            if n % 50 == 0:
                print(f"{n}/{len(urls)} pages", file=sys.stderr)
            if n % 500 == 0:                      # checkpoint so an interrupted run keeps its work
                with open(a.out + ".partial", "w", newline="", encoding="utf-8") as pf:
                    csv.writer(pf).writerows([["url", "title", "issue_type", "evidence"]] + buf)
            time.sleep(a.delay)
        for t, us in titles.items():           # duplicate titles across different SKUs
            if t and len(us) > 1:
                for u in us:
                    w.writerow([u, t, "Duplicate title across SKUs", f"{len(us)} products share this title"])
    pages = {r[0] for r in buf}
    per_type = collections.defaultdict(set)
    for r in buf:
        per_type[r[2]].add(r[0])
    npages = max(len(urls), 1)
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(["url", "title", "issue_type", "evidence", "scope"])
        for r in buf:
            share = len(per_type[r[2]]) / npages
            scope = "template (>=90% of pages)" if share >= 0.9 and npages >= 30 else "product"
            out.writerow(list(r) + [scope])
    print("Done ->", a.out)


if __name__ == "__main__":
    main()
