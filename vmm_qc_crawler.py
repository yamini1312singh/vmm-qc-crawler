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
import argparse, csv, re, sys, time, collections
import requests
from bs4 import BeautifulSoup

BASE = "https://www.vishalmegamart.com"
HEADERS = {"User-Agent": "VMM-internal-QC-bot/0.1 (contact: catalogue-qc)"}

PLACEHOLDERS = ["null", "Modal Title", "Template 1", "Banner-1", "undefined",
                "Lorem ipsum", "TBD", "within **days**", "within days of", "Privacy Privacy"]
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


def sitemap_urls(limit=None):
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
            elif re.search(r"/\d{8,}[A-Z]{0,4}\.html$", u):   # product URLs end in the SKU
                urls.append(u)
        if limit and len(urls) >= limit:
            break
    return urls[:limit] if limit else urls


def title_checks(title):
    issues = []
    if title != title.strip() or "  " in title:
        issues.append(("Title: extra/trailing space", title))
    if re.search(r"[a-z][A-Z][a-z]", title) and not re.search(r"\b(Mc|Mac|iP|Tre)", title):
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


def check_page(url, html):
    soup = BeautifulSoup(html, "lxml")
    text = soup.get_text(" ", strip=True)
    h1 = soup.find("h1")
    title = h1.get_text(strip=True) if h1 else (soup.title.get_text(strip=True) if soup.title else "")
    rows = [(url, t, tag, ev) for tag, ev in title_checks(title)]
    issues = []

    # Placeholders and typos anywhere on the page
    for p in PLACEHOLDERS:
        if p.lower() in text.lower() or p.lower() in html.lower():
            issues.append(("Placeholder / template text left in page", p))
    for typo in KNOWN_TYPOS:
        if typo in text.lower():
            issues.append(("Known typo on page", typo))

    # Mandatory fields (Legal Metrology + PDP basics)
    if not re.search(r"\bMRP\b|Price reduced from", text):
        issues.append(("MRP not shown on PDP", ""))
    if not re.search(r"Net (Quantity|Qty)", text, re.I):
        issues.append(("Net quantity not labelled", ""))
    if not re.search(r"Manufacturer", text, re.I):
        issues.append(("Manufacturer details missing", ""))
    if not re.search(r"Country of origin", text, re.I):
        issues.append(("Country of origin missing", ""))
    desc = soup.select_one("[class*=description], #description, .product-description")
    if not desc or len(desc.get_text(strip=True)) < 40:
        issues.append(("No product description", ""))
    if re.search(r"0 Reviews?", text) and soup.select("[class*=rating] [class*=star], [class*=star]"):
        issues.append(("Star rating shown with 0 reviews", ""))

    # Images
    alts = [i.get("alt", "") for i in soup.find_all("img")]
    if any(re.search(r",\s*,|\bnull\b|number null", a) for a in alts):
        issues.append(("Image alt text malformed (empty field / null)", next(a for a in alts if re.search(r",\s*,|null", a))))
    if any(a.strip() == "Banner-1" for a in alts):
        issues.append(("Placeholder alt text 'Banner-1'", ""))

    # Title colour vs selected colour / swatches (apparel)
    t_colours = [c for c in COLOUR_WORDS if re.search(rf"\b{c}\b", title)]
    swatch = " ".join(alts)
    if t_colours:
        main = max(t_colours, key=len)
        if main.lower() not in swatch.lower():
            issues.append(("Title colour not found in image alt/swatch", f"title colour '{main}'"))

    # Breadcrumb duplicates
    crumbs = [a.get_text(strip=True) for a in soup.select("[class*=breadcrumb] a")]
    if len(crumbs) != len(set(crumbs)):
        issues.append(("Breadcrumb rendered twice / duplicated", " > ".join(crumbs)))

    rows += [(url, title, tag, ev) for tag, ev in issues]
    return title, rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="vmm_qc_report.csv")
    ap.add_argument("--urls", help="file with product URLs, one per line")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--delay", type=float, default=1.0)
    a = ap.parse_args()

    urls = [l.strip() for l in open(a.urls)] if a.urls else sitemap_urls(a.limit)
    if not urls:
        sys.exit("No product URLs found. Supply --urls urls.txt")
    if a.limit:
        urls = urls[:a.limit]

    titles = collections.defaultdict(list)
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["url", "title", "issue_type", "evidence"])
        for n, u in enumerate(urls, 1):
            html = get(u)
            if not html:
                w.writerow([u, "", "Page not fetchable", ""])
                continue
            title, rows = check_page(u, html)
            titles[title].append(u)
            w.writerows(rows)
            if n % 50 == 0:
                print(f"{n}/{len(urls)} pages", file=sys.stderr)
            time.sleep(a.delay)
        for t, us in titles.items():           # duplicate titles across different SKUs
            if t and len(us) > 1:
                for u in us:
                    w.writerow([u, t, "Duplicate title across SKUs", f"{len(us)} products share this title"])
    print("Done ->", a.out)


if __name__ == "__main__":
    main()
