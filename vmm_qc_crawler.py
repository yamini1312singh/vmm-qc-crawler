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
import argparse, csv, json, re, sys, time, collections, urllib.parse
import html as htmllib
import requests
from bs4 import BeautifulSoup

BASE = "https://www.vishalmegamart.com"
HEADERS = {"User-Agent": "VMM-internal-QC-bot/0.1 (contact: catalogue-qc)"}

DIMENSION_CATEGORIES = {"home-furnishing", "home-organization-and-d%c3%a9cor", "home-organization-and-decor", "cleaning-and-bath", "kitchenware", "tableware-and-dinnerware"}
DIMENSION_SKIP = r"\d(\.\d+)?\s?(ml|l|ltr|litre|liter|kg|g|gm)\b|candle|\bpens?\b|pencil|refill|sharpener|battery|batteries"
MAKER_WORDS = r"manufactur|importer|imported by|brand owner|marketed by|marketer|packed by|packer|distributed by|made by"
PLACEHOLDERS = ["Lorem ipsum", "Privacy Privacy"]   # "within days of" removed 3 Dec 2026: the number is filled in by the browser (empty <span class="return-window"> in the page source), shoppers see it   # "Modal Title" and alt-text placeholders are not visible to shoppers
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


COLOUR_FAMILY = {
    "black": "black", "charcoal": "grey", "grey": "grey", "gray": "grey", "silver": "grey", "white": "white",
    "off white": "white", "cream": "beige", "ivory": "beige", "beige": "beige", "tan": "brown", "khaki": "beige",
    "nude": "beige", "brown": "brown", "coffee": "brown", "maroon": "red", "wine": "red", "red": "red",
    "rust": "orange", "orange": "orange", "peach": "peach", "coral": "pink", "pink": "pink", "fuchsia": "pink",
    "magenta": "pink", "rose": "pink", "purple": "purple", "lilac": "purple", "lavender": "purple", "violet": "purple",
    "mauve": "purple", "yellow": "yellow", "mustard": "yellow", "gold": "yellow", "green": "green", "olive": "green",
    "mint": "green", "sage": "green", "lime": "green", "teal": "teal", "aqua": "teal", "turquoise": "teal",
    "blue": "blue", "navy": "blue", "sky": "blue", "indigo": "blue", "multi": "multi", "multicolor": "multi",
}
COMPATIBLE = [{"white", "beige"}, {"beige", "brown"}, {"pink", "red"}, {"pink", "purple"}, {"pink", "peach"},
              {"orange", "peach"}, {"grey", "black"}, {"grey", "white"}, {"blue", "teal"}, {"green", "teal"},
              {"orange", "red"}, {"orange", "brown"}, {"yellow", "orange"}, {"yellow", "beige"}, {"peach", "beige"},
              {"blue", "purple"}, {"red", "brown"}, {"grey", "blue"}, {"grey", "beige"}, {"green", "grey"}]


def colour_families(text):
    """Colour families named in a piece of text (longest names first, so 'Off White' beats 'White')."""
    found, t = [], " " + re.sub(r"[^a-z ]", " ", (text or "").lower()) + " "
    for name in sorted(COLOUR_FAMILY, key=len, reverse=True):
        if f" {name} " in t or f" {name}s " in t:
            found.append(COLOUR_FAMILY[name])
            t = t.replace(f" {name} ", " ")
    return set(found)


def colours_disagree(a, b):
    """True when two non-empty sets of colour families have nothing in common or in compatible shades."""
    if not a or not b or "multi" in a or "multi" in b:
        return False
    if a & b:
        return False
    return not any({x, y} in COMPATIBLE for x in a for y in b)


def variant_jsons(soup, cap=3):
    """The specification table is loaded per variant (Product-Variation); fetch a few variants."""
    urls, out = [], []
    for b in soup.select("[data-url*=Product-Variation]"):
        u = htmllib.unescape(b.get("data-url", ""))
        if u.startswith("/"):
            u = "https://www.vishalmegamart.com" + u          # the site now emits relative variant URLs
        if "Product-Variation" in u and u not in urls:
            urls.append(u)
    for m in re.finditer(r'((?:https://www\.vishalmegamart\.com)?/on/demandware\.store/[^"\'\s<>]*Product-Variation\?[^"\'\s<>]*dwvar[^"\'\s<>]*)', str(soup)):
        u = htmllib.unescape(m.group(1))
        if u.startswith("/"):
            u = "https://www.vishalmegamart.com" + u
        if u not in urls:
            urls.append(u)
    urls.sort(key=lambda x: "dwvar" not in x)                  # real variants first
    for u in urls[:cap]:
        try:
            r = requests.get(u, headers={**HEADERS, "X-Requested-With": "XMLHttpRequest"}, timeout=30)
            if r.status_code == 200:
                out.append(r.json())
        except (requests.RequestException, ValueError):
            pass
    return out


def label_values(obj, acc=None):
    """Collect every {label, value} pair in a variant JSON document."""
    acc = {} if acc is None else acc
    if isinstance(obj, dict):
        if "label" in obj and "value" in obj and isinstance(obj["label"], str):
            acc.setdefault(obj["label"].strip().rstrip(":").lower(), str(obj["value"]))
        for v in obj.values():
            label_values(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            label_values(v, acc)
    return acc


def page_specs(soup, variants):
    specs = {}
    for td in soup.select("td.value"):
        lab = td.find_previous_sibling("td")
        if lab:
            specs.setdefault(clean(lab.get_text()).rstrip(":").lower(), clean(td.get_text()))
    for v in variants:
        for k, val in label_values(v).items():
            specs.setdefault(k, val)
    return specs


def title_pack_size(title):
    m = re.search(r"\b(?:pack|set|combo)\s+of\s+(\d+)\b|\((\d+)\s*(?:pcs?|pieces)\.?\)|\b(\d+)\s*(?:pcs?|pieces)\b", title, re.I)
    if m:
        return int(next(g for g in m.groups() if g))
    if re.search(r"\b(combo|pack|set|kit|pair)\b", title, re.I):
        return 0            # a pack/set wording without a number
    return None


TITLE_COLOUR_WORDS = ("black white red blue navy green yellow pink purple orange grey gray brown beige cream maroon olive teal mustard "
                "peach lavender khaki tan gold silver rust coral turquoise burgundy magenta charcoal wine mint lilac rose copper "
                "bronze indigo aqua ivory camel coffee denim ecru mauve fuchsia violet lemon sand stone taupe nude pista rani "
                "mocha chocolate steel slate lime cherry pearl multicolour multicolor multicolored multicoloured multi "
                "off-white offwhite sky golden rosegold gunmetal silvery maroon").split()
_COLOUR_WORD_RE = re.compile(r"(?<![A-Za-z])(?i:" + "|".join(TITLE_COLOUR_WORDS) + r")(?![a-z])")
# Brand names that start with a colour word are not colours (Gold Foil, Yellow Hippo, Black Tie, Pink Almirah)
BRAND_COLOUR_PREFIX = re.compile(r"^\s*(gold foil|yellow hippo|black tie|pink almirah)\b", re.I)


class _ColourRE:
    def search(self, title):
        return _COLOUR_WORD_RE.search(BRAND_COLOUR_PREFIX.sub("", title or ""))


COLOUR_RE = _ColourRE()
COLOUR_ITEM_SLUG = re.compile(r"(^|-)(bags?|backpacks?|trolleys?|pouch(es)?|duffle|belts?|footwear|shoes?|sandals?|slippers?|flip-flops?|sneakers?|boots?|loafers?)(-|$)")


def colour_expected(url):
    """Colour belongs in the title for fashion (Apparel), footwear, bags and belts (guideline, 2 Dec 2026)."""
    parts = [x for x in urllib.parse.urlparse(url).path.split("/") if x]
    if len(parts) < 5:
        return False
    dept, cat, sub = parts[1], parts[2], parts[3]
    if re.search(r"sipper|shaker|walker|rainwear|umbrella", "/".join(parts[3:5])):
        return False                      # sippers, shakers, baby walkers, rainwear, umbrellas: colour not required (4 Dec 2026)
    if re.search(r"hair", "/".join(parts[2:4])):
        return False                      # hair accessories (combs, clips): colour not required (4 Dec 2026)
    if dept in ("women", "mens-fashion"):
        return True
    if dept == "kids-and-infants":
        return cat != "sports-and-toys"
    return bool(COLOUR_ITEM_SLUG.search(sub) or COLOUR_ITEM_SLUG.search(cat))


def pack_checks(title, specs):
    """Pack wording in the title must agree with the number of units actually sold."""
    out = []
    raw = specs.get("sales package content", "") or ""
    units = int(raw) if raw.strip().isdigit() else None
    if units is None and (specs.get("no. of units") or "").strip().isdigit():
        units = int(specs["no. of units"])
    claim = title_pack_size(title)
    # Only an explicit count of 1 is a mistake. A name like "Bowling Set", "Tool Kit" or "Activity Pack" with one
    # unit sold is simply a set (not flagged from 3 Dec 2026).
    if claim == 1 or re.search(r"pack of 1\b", title, re.I):
        out.append(("Single product but title says 'Pack of'", f"title '{title}', {units or 1} unit"))
    return out


def _repeated_phrase(title):
    """Two-word phrase that appears twice in one title (e.g. "Kid's Purple Bag Kid's Purple Polyurethane Bag")."""
    t = re.sub(r"([a-z])([A-Z])", r"\1 \2", title)
    w = [x for x in (re.sub(r"[^a-z0-9']", "", x.lower()) for x in t.split()) if x]
    skip = {"of", "and", "with", "for"}
    seen = {}
    for i in range(len(w) - 1):
        b = (w[i], w[i + 1])
        if b[0] == b[1] or b[0] in skip or b[1] in skip or b in (("cm", "x"), ("may", "vary"), ("x", "cm")):
            continue
        if b in seen and i - seen[b] >= 2:
            return " ".join(b)
        seen.setdefault(b, i)
    return ""


def title_checks(title):
    issues = []
    if title != title.strip() or "  " in title:
        issues.append(("Title: extra/trailing space", title))
    plain = re.sub(r"#\w+|KitKat|iPhone|YouTube|WhatsApp|ToyBharat|ToyZone|VapoRub|ReGen|GlucoPlus", "", title)   # brand names written with an inner capital (9 Dec 2026)
    if re.search(r"[a-z][A-Z][a-z]", plain) and not re.search(r"\b(Mc|Mac|iP|Tre)", plain):
        issues.append(("Title: missing space / odd casing inside word", title))
    if re.search(r"&amp;|&#\d+;", title):
        issues.append(("Title: HTML entity leak", title))
    if re.search(r"\b(?!(?:pom|bye|tutu|choo|no|yo|cha|ha|boo|dum|bla|tom)\b)(\w+)\s+\1\b", title, re.I):   # genuine reduplications (Pom Pom) are not mistakes (9 Dec 2026)
        issues.append(("Title: repeated word", title))
    if _repeated_phrase(title):
        issues.append(("Title: repeated word", title + "  [phrase repeated: " + _repeated_phrase(title) + "]"))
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


def check_page(url, html, images=False):
    soup = BeautifulSoup(html, "lxml")
    selected = soup.select_one(".color-attribute.selected[data-attr-value]")
    selected_colour = selected.get("data-attr-value") if selected else ""
    og_img = (soup.find("meta", property="og:image") or {}).get("content", "")
    sel_size = soup.select_one(".size-attribute.selected[data-attr-value]")
    sel_size = sel_size.get("data-attr-value") if sel_size else ""
    raw_soup = soup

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
    # Mandatory fields. The specification table is loaded per variant, so a field only counts as missing
    # when it is absent from the page AND from the first few variants.
    base_labels = text + " " + " ".join(page_specs(soup, []))
    variants = variant_jsons(raw_soup) if not re.search(r"Country of origin", base_labels, re.I) else []
    specs = page_specs(soup, variants)
    # Colour in title (Apparel, footwear, bags, belts). If the swatch under 'SELECT COLOR' says 'Assorted', the title must NOT carry a colour name (4 Dec 2026)
    if title and (colour_expected(url) or re.search(r"lunch[- ]?box", title + " " + url, re.I)):   # lunch boxes: colour should be in the title (9 Dec 2026)
        if re.search(r"assorted", selected_colour or "", re.I):
            if COLOUR_RE.search(title):
                issues.append(("Title: colour written but colour is 'Assorted'", title))
        elif not COLOUR_RE.search(title):
            issues.append(("Title: colour missing", title))
    vtext = " ".join(specs)
    # Manufacturer details are not put on product pages (removed from checks by request, 1 Dec 2026)
    # Country of origin is only required for electronics (appliances) and toys
    if ("/appliances/" in url or "toy" in url.lower()) and not re.search(r"Country of origin", vtext, re.I):
        issues.append(("Country of origin missing", ""))
    # Use the longest description-like block: the first match can be a promo box ("Buy @ Rs 229", js-promo-description) that is not the product description (fixed 11 Dec 2026)
    _descs = [e for e in soup.select("[class*=description], #description, .product-description") if "promo" not in " ".join(e.get("class") or [])]
    desc = max(_descs, key=lambda e: len(clean(e.get_text())), default=None)
    vdesc = any(len(clean(BeautifulSoup((v.get("product") or {}).get("longDescription") or "", "lxml").get_text())) >= 40 for v in variants)
    if (not desc or len(clean(desc.get_text())) < 40) and not vdesc:
        issues.append(("No product description", ""))
    issues.extend(pack_checks(title, specs))

    # Search-engine structured data is not checked (removed by request). The brand it carries is
    # still used to tell whether the visible title shows the brand.
    if brand and title:
        def norm(x):
            return re.sub(r"[^a-z0-9]", "", x.lower().replace("&", "and"))
        if norm(brand) not in norm(title):
            issues.append(("Brand missing from visible title (generic title)", f"brand '{brand}' | title '{title}'"))

    alts = [i.get("alt", "") for i in soup.find_all("img")]   # alt text is not visible to shoppers, so it is not checked

    # Colour: title vs selected swatch vs colour named in the main image's alt text
    t = title.replace(brand, "") if brand else title
    t_fam = colour_families(t)
    s_fam = colour_families(selected_colour)
    a_fam = colour_families(next((x for x in alts if re.search(r", large", x)), ""))
    if colours_disagree(t_fam, s_fam):
        issues.append(("Colour in title differs from selected colour", f"title '{', '.join(sorted(t_fam))}' vs selected swatch '{selected_colour}'"))
    elif colours_disagree(s_fam, a_fam):
        issues.append(("Selected colour differs from image colour name", f"swatch '{selected_colour}' vs image '{', '.join(sorted(a_fam))}'"))

    # Primary image quality (pre-screen; flagged items need a human look)

    # Fingerprint for the duplicate-listing check (merged across the whole crawl, then dropped)
    img_id = re.search(r"/(dw[0-9a-f]{8})/images/", og_img or "")
    issues.append(("_fingerprint", json.dumps({"img": img_id.group(1) if img_id else "", "colour": selected_colour,
                                               "size": sel_size, "title": title.lower(), "img_url": og_img})))

    # Gallery images queued for the daily image-reading step (C45). Only products where size matters to a buyer:
    # furnishing, storage, bath and cleaning items, kitchenware and tableware. Skipped when the title already states a
    # volume or weight (a 200 ml pan, a 7 L bin) and for stationery, candles, pens, batteries, consumables.
    m = re.search(r"/en-in/home-and-kitchen/([^/]+)/", url)
    if m and m.group(1) in DIMENSION_CATEGORIES and not re.search(DIMENSION_SKIP, title, re.I):
        gal = []
        for im in soup.select(".carousel img"):
            src = (im.get("src") or "").split("?")[0]
            if "/images/large/" in src and src not in gal:
                gal.append(src + "?sw=900&sh=900")
        issues.append(("_gallery", json.dumps(gal[:10])))

    return title, [(url, title, tag, ev) for tag, ev in issues]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="vmm_qc_report.csv")
    ap.add_argument("--urls", help="file with product URLs, one per line")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--recheck", help="file with extra product URLs to re-check (open mistakes), added to the shard so fixed items get closed")
    ap.add_argument("--shard", default="1/1", help="i/n: crawl every n-th URL starting at i (to split a full run)")
    ap.add_argument("--lang", default="en-in", help="en-in, hi-in, or '' for all languages")
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--workers", type=int, default=1, help="pages fetched in parallel (request rate ~ workers / (delay + page time))")
    ap.add_argument("--max-minutes", type=float, default=0, help="stop starting new pages after this many minutes and finish cleanly with what was crawled")
    ap.add_argument("--images", action="store_true", help="also download and analyse the primary image of each page")
    a = ap.parse_args()

    urls = [l.strip() for l in open(a.urls) if l.strip()] if a.urls else sitemap_urls(None, a.lang)
    if not urls:
        sys.exit("No product URLs found. Supply --urls urls.txt")
    i, n_sh = (int(x) for x in a.shard.split("/"))
    urls = urls[i - 1::n_sh]
    if a.limit:
        urls = urls[:a.limit]
    if a.recheck:
        seen = set(urls)
        urls += [u for u in (l.strip() for l in open(a.recheck)) if u and u not in seen]

    titles = collections.defaultdict(list)
    buf = []
    from concurrent.futures import ThreadPoolExecutor

    t0 = time.time()
    skipped = [0]

    def one(u):
        if a.max_minutes and time.time() - t0 > a.max_minutes * 60:
            skipped[0] += 1
            return u, None, []               # out of time: leave this page for the next run
        html = get(u)
        time.sleep(a.delay)                  # each worker pauses after every page
        if not html:
            return u, "", [(u, "", "Page not fetchable", "")]
        try:
            title, rows = check_page(u, html, images=a.images)
            return u, title, rows
        except Exception as e:               # one bad page must not stop the run
            return u, "", [(u, "", "Checker error", repr(e))]

    with ThreadPoolExecutor(max(1, a.workers)) as ex:
        for n, (u, title, rows) in enumerate(ex.map(one, urls), 1):
            if title is None:
                continue
            if title:
                titles[title].append(u)
            buf.extend(rows)
            if n % 50 == 0:
                print(f"{n}/{len(urls)} pages", file=sys.stderr, flush=True)
            if n % 500 == 0:                      # checkpoint so an interrupted run keeps its work
                with open(a.out + ".partial", "w", newline="", encoding="utf-8") as pf:
                    csv.writer(pf).writerows([["url", "title", "issue_type", "evidence"]] + buf)
    for t, us in titles.items():               # duplicate titles across different SKUs
        if t and len(us) > 1:
            for u in us:
                buf.append((u, t, "Duplicate title across SKUs", f"{len(us)} products share this title"))
    pages = {r[0] for r in buf}
    per_type = collections.defaultdict(set)
    for r in buf:
        per_type[r[2]].add(r[0])
    if skipped[0]:
        print(f"Time budget reached: {skipped[0]} of {len(urls)} pages left for the next run", file=sys.stderr, flush=True)
    npages = max(len(urls) - skipped[0], 1)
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
