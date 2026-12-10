#!/usr/bin/env python3
"""
Turn one merged crawl report into: a rolling issue register, owner tasks, a daily summary and a benchmark.

Usage: python scripts/build_tasks.py --report out --prev prev --owners config/owners.csv --run-id 123 --mode slice --out out

Inputs   <report>/all_issues.csv.gz, crawled_urls.txt.gz (written by merge_reports.py)
         <prev>/state/issues.csv.gz, history.csv, baseline.json (previous run; may not exist)
Outputs  <out>/state/issues.csv.gz   rolling register of every mistake with first_seen / status / fixed_on
         <out>/state/history.csv     one row per run and check (the trend)
         <out>/state/baseline.json   written by the first full run; later runs are compared with it
         <out>/tasks_by_owner.csv    one row per owner, category and check
         <out>/open_mistakes.csv.gz  every open mistake with owner and link
         <out>/daily_summary.md      numbers for the morning report

A mistake is "fixed (verified)" only when its page was crawled today and the mistake was not found again.
Pages not crawled today keep their previous status (the nightly run covers one slice of the catalogue).
"""
import re
import urllib.parse, argparse, csv, collections, datetime, gzip, hashlib, json, pathlib, re

# check name -> (journey stage, severity)
CATALOGUE = {
    "Title: missing space / odd casing inside word": ("Product page", "Medium"),
    "Title: repeated word": ("Product page", "Medium"),
    "Same title on different products": ("Product page", "High"),
    "Brand missing from visible title (generic title)": ("Product page", "High"),
    "Pack size in title does not match contents": ("Product page", "High"),
    "Multi-unit product but title has no 'Pack of'": ("Product page", "High"),
    "Single product but title says 'Pack of'": ("Product page", "Medium"),
    "Delisted/liquidation placeholder page is live": ("Product page", "High"),
    "Manufacturer details missing": ("Product page", "High"),
    "Country of origin missing": ("Product page", "High"),
    "No product description": ("Product page", "Medium"),
    "Duplicate listing": ("Product page", "High"),
    "Colour in title differs from selected colour": ("Product page", "High"),
    "Selected colour differs from image colour name": ("Product page", "Medium"),
    "Image looks pixelated / blurry": ("Product page", "High"),
    "Image looks cropped on PDP": ("Product page", "High"),
    "Image looks shabby (poor quality)": ("Product page", "Medium"),
    "Image alt text malformed (empty field / null)": ("Product page", "Low"),
    "Title: colour missing": ("Product page", "Medium"),
    "Title: colour written but colour is 'Assorted'": ("Product page", "Medium"),
    "Known typo on page": ("Product page", "Medium"),
    "Placeholder / template text visible on page": ("Product page", "Medium"),
    "PLP: tile with missing name / null text": ("Listing page", "High"),
    "PLP: product shown without a valid price": ("Listing page", "High"),
    "PLP: product shown without an image": ("Listing page", "High"),
    "Banner: same category shown twice": ("Home / banners", "Medium"),
    "Home screen image: broken (did not load)": ("Home screen", "High"),
    "Home screen image: low resolution for its slot": ("Home screen", "Medium"),
    "Home screen image: alt text placeholder or empty": ("Home screen", "Low"),
    "Home screen image: blurry or pixelated": ("Home screen", "Medium"),
    "Home screen image: shabby (dark or washed out)": ("Home screen", "Medium"),
    "Listing page image: broken (did not load)": ("Listing page", "High"),
    "Listing page image: low resolution for its slot": ("Listing page", "Medium"),
    "Listing page image: alt text placeholder or empty": ("Listing page", "Low"),
    "Listing page image: blurry or pixelated": ("Listing page", "Medium"),
    "Listing page image: shabby (dark or washed out)": ("Listing page", "Medium"),
    "Home screen did not load in the browser": ("Home screen", "High"),
    "Home screen: department tile missing": ("Home screen", "High"),
    "Home screen: no hero banners found": ("Home screen", "High"),
    "Home screen: banner slide has no image": ("Home screen", "High"),
    "Home screen: banner slide has no link": ("Home screen", "Medium"),
    "Home screen: link does not open": ("Home screen", "High"),
    "Home screen: banner opens a page with no products": ("Home screen", "High"),
    "Home screen: header control missing": ("Home screen", "Medium"),
    "Home screen: footer link missing": ("Home screen", "Low"),
    "Home screen: footer link does not open": ("Home screen", "Medium"),
    "Offer page: no products shown": ("Offers", "High"),
    "Offer page: offer not shown on any product": ("Offers", "High"),
}
SEV_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
STATE_FIELDS = ["issue_id", "url", "title", "issue_type", "evidence", "department", "category", "owner",
                "first_seen", "last_seen", "status", "fixed_on"]


def parse(url):
    p = [x for x in url.split("/") if x][2:]            # drop scheme and host
    if not p:
        return "Home page", ""
    if p[0] != "en-in":
        return "Other", ""
    p = p[1:]
    if len(p) <= 1:
        return "Campaign / offer pages", (p[0] if p else "")
    return p[0], (p[1] if len(p) > 2 else "")


BUSINESS = {"women": "Apparel", "mens-fashion": "Apparel", "kids-and-infants": "Apparel",
            "home-and-kitchen": "General Merchandise", "appliances": "General Merchandise", "travel": "General Merchandise",
            "food": "FMCG", "personal-care": "FMCG", "household-care": "FMCG"}
GM_CATEGORIES = {"sports-and-toys"}            # toys and sports sit with General Merchandise even under Kids


def business_dept(dept, cat):
    """Business department that owns a site department/category: Apparel, General Merchandise or FMCG."""
    if dept == "kids-and-infants" and cat in GM_CATEGORIES:
        return "General Merchandise"
    return BUSINESS.get(dept, "Site-wide")


SKU_MAP = {}
# Checks that do not apply to a business department (FMCG pages are not expected to carry a description)
RETIRED = {"Manufacturer details missing", "Delisted/liquidation placeholder page is live"}      # manufacturer details are not put on pages (1 Dec 2026)
NOT_APPLICABLE = {"No product description": {"FMCG", "General Merchandise"}}   # GM: not shown, old or new (2 Dec 2026)


def product_code(url):
    """Product code = the file name in the product URL (e.g. .../1132099397WHT.html -> 1132099397WHT)."""
    m = re.search(r"/([^/?#]+)\.html", url)
    return urllib.parse.unquote(m.group(1)) if m else ""


def product_codes(url, evidence=""):
    """One code per link, in the same order as the links; groups (same title / duplicate listing) list every link's code."""
    links = [x for x in str(evidence).split("\n") if x.startswith("http")]
    return "\n".join(product_code(u) for u in links) if links else product_code(url)


def sku_prefix(url):
    m = re.search(r"/(\d{6,})[A-Za-z\-]*\.html", url)
    return m.group(1)[:4] if m else ""


def build_sku_map(urls):
    """Pages under campaign collections (e.g. /en-in/flat-deals/...) carry no department in the URL; the first four
    digits of the product code show which business department the product belongs to (learned from normal URLs)."""
    votes = collections.defaultdict(collections.Counter)
    for u in urls:
        d, c = parse(u)
        b = business_dept(d, c)
        if b != "Site-wide" and sku_prefix(u):
            votes[sku_prefix(u)][b] += 1
    SKU_MAP.clear()
    SKU_MAP.update({k: v.most_common(1)[0][0] for k, v in votes.items()})


# Standing rule (1 Dec 2026): every type of bag and every hair accessory belongs to General Merchandise (owner: Jagdish),
# wherever the site files it (Women / Men / Kids accessories, Travel ...)
GM_PRODUCT_SLUG = re.compile(r"(^|-)(bags?|backpacks?|trolleys?|pouch(es)?|duffle|hair-accessories|belts?|sunglasses|caps?|hats?)(-|$)")


# Standing rule (10 Dec 2026): stoles, scarves and shawls also go to General Merchandise (Jagdish).
# Standing rule (4 Dec 2026): baby sippers and shakers, baby walkers, sippers, rainwear, umbrellas move from Apparel to General Merchandise (Jagdish).
# Colour in the title is not required for them.
GM_MOVED_SUB = re.compile(r"sipper|shaker|walker|rainwear|umbrella|stole|scarf|scarves|shawl")
GM_MOVED_SLUG = re.compile(r"sipper|shaker|walker|rainwear|umbrella")


PT_FIX = {"tshirts": "T-shirts", "tshirt": "T-shirt", "handkercheif": "handkerchief"}
PT_KEYWORDS = [("sunglass", "Sunglasses"), ("handkerchief", "Handkerchief"), ("hanky", "Handkerchief"), ("socks", "Socks"), ("backpack", "Backpack"),
               ("clutch", "Clutch bag"), ("pouch", "Pouch"), ("trolley", "Trolley bag"), ("bag", "Bag"), ("belt", "Belt"), ("wallet", "Wallet"),
               ("tie", "Tie"), ("sipper", "Sipper"), ("sandal", "Sandals"), ("t-shirt", "T-shirt"), ("jeans", "Jeans"), ("cap", "Cap"), ("hat", "Hat"), ("boxer", "Boxers"), ("bra", "Bra"), ("walker", "Baby walker"), ("ladle", "Ladle"), ("scrub", "Body scrub"), ("soap dish", "Soap dish")]


def product_type(url, title=""):
    """Product type: the sub-category of the product (e.g. T-shirts, Socks, Jeans); for products listed straight under a category it is read from the title."""
    parts = [x for x in urllib.parse.urlparse(url).path.split("/") if x]
    if len(parts) >= 6:
        for k, v in (("sipper", "Sipper"), ("shaker", "Shaker"), ("walker", "Baby walker")):
            if k in urllib.parse.unquote(parts[4]).lower() and parts[3].startswith("baby-accessories"):
                return v
        slug = urllib.parse.unquote(parts[3]).replace("t-shirt", "tshirt")
        words = [PT_FIX.get(w, w) for w in slug.replace("-", " ").split()]
        s = " ".join(words)
        return s[:1].upper() + s[1:]
    low = (title or "").lower()
    for k, v in PT_KEYWORDS:
        if re.search(r"(?<![a-z])" + k, low):
            return v
    return "Other"


def gm_by_subcategory(url):
    parts = [x for x in urllib.parse.urlparse(url).path.split("/") if x]
    if len(parts) < 5:
        return False
    # /en-in/<dept>/<category>/<sub-category>/<product>.html
    return bool(GM_PRODUCT_SLUG.search(parts[3]) or GM_MOVED_SUB.search(parts[3])
                or (parts[3].startswith("baby-accessories") and len(parts) >= 6 and GM_MOVED_SLUG.search(parts[4])))

# 'Pack of' wording is normal for sets in these categories (bowling set, fishing set, accessories): not a mistake (3 Dec 2026)
PACK_EXEMPT = re.compile(r"toys|sports|games|accessor")
CATEGORY_EXEMPT = {"Single product but title says 'Pack of'": PACK_EXEMPT}


PACK_ONE = re.compile(r"\b(?:pack|set|combo)\s+of\s+1\b|\(1\s*(?:pcs?|pieces)\.?\)|\b1\s*(?:pcs?|pieces)\b", re.I)


_CW = ("black white red blue navy green yellow pink purple orange grey gray brown beige cream maroon olive teal mustard "
       "peach lavender khaki tan gold silver rust coral turquoise burgundy magenta charcoal wine mint lilac rose copper "
       "bronze indigo aqua ivory camel coffee denim ecru mauve fuchsia violet lemon sand stone taupe nude pista rani "
       "mocha chocolate steel slate lime cherry pearl multicolour multicolor multicolored multicoloured multi "
       "off-white offwhite sky").split()
_COLOUR_ANY = re.compile(r"(?<![A-Za-z])(?i:" + "|".join(_CW) + r")(?![a-z])")


def not_applicable(issue_type, url, title=""):
    if issue_type.startswith("Title: colour") and re.search(r"sipper|shaker|walker|rainwear|umbrella", "/".join(urllib.parse.urlparse(url).path.split("/")[3:6])):
        return True              # baby sippers/shakers/walkers, rainwear, umbrellas: colour not required (4 Dec 2026)
    if issue_type == "Title: colour missing" and re.search(r"hair", "/".join(urllib.parse.urlparse(url).path.split("/")[3:5])):
        return True              # hair accessories: colour not required (4 Dec 2026)
    if dept_of(url)[0] in NOT_APPLICABLE.get(issue_type, ()):
        return True
    if issue_type == "Title: colour written but colour is 'Assorted'":
        # brand names that start with a colour word (Gold Foil, Yellow Hippo, Black Tie, Pink Almirah) are not colours
        t = re.sub(r"^\s*(gold foil|yellow hippo|black tie|pink almirah)\b", "", title or "", flags=re.I)
        if not _COLOUR_ANY.search(t):
            return True
    if issue_type == "Single product but title says 'Pack of'" and title and not PACK_ONE.search(title):
        return True              # "Bowling Set", "Tool Kit", "Activity Pack" etc. are just names of sets
    rx = CATEGORY_EXEMPT.get(issue_type)
    if rx:
        parts = [x for x in urllib.parse.urlparse(url).path.split("/") if x]
        return bool(rx.search("/".join(parts[2:4])))
    return False


def dept_of(url):
    d, c = parse(url)
    b = business_dept(d, c)
    if gm_by_subcategory(url):
        return "General Merchandise", d, c
    if b == "Site-wide" and sku_prefix(url) in SKU_MAP:
        b = SKU_MAP[sku_prefix(url)]
    return b, d, c


def load_owners(path):
    rules = []
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                rules.append((r["department"].strip().lower(), r["category"].strip().lower(), r["owner"].strip()))
    except FileNotFoundError:
        pass
    rules.sort(key=lambda x: (x[0] == "*", x[1] == "*"))         # most specific first
    def owner_of(dept, cat):
        for d, c, o in rules:
            if d in ("*", dept.lower()) and c in ("*", cat.lower()):
                return o
        return "Unassigned"
    return owner_of


def read_gz_csv(path):
    if not pathlib.Path(path).exists():
        return []
    with gzip.open(path, "rt", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", required=True)
    ap.add_argument("--prev", required=True)
    ap.add_argument("--owners", default="config/owners.csv")
    ap.add_argument("--run-id", default="")
    ap.add_argument("--mode", default="slice")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = pathlib.Path(a.out); (out / "state").mkdir(parents=True, exist_ok=True)
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30))).date().isoformat()
    owner_of = load_owners(a.owners)

    issues = read_gz_csv(pathlib.Path(a.report) / "all_issues.csv.gz")
    crawled_path = pathlib.Path(a.report) / "crawled_urls.txt.gz"
    crawled = set(gzip.open(crawled_path, "rt", encoding="utf-8").read().split("\n")) if crawled_path.exists() else set()
    crawled.discard("")
    n_product_pages = len([u for u in crawled if u.endswith(".html")])
    mode = "full" if n_product_pages > 15000 else "slice"   # a run covering most of the site sets the benchmark

    # ---- previous register
    prev = {r["issue_id"]: r for r in read_gz_csv(pathlib.Path(a.prev) / "state" / "issues.csv.gz")}
    prev_total = sum(1 for r in prev.values() if r["status"] == "Open")
    for v in prev.values():
        if v["status"] == "Fixed (verified)":
            v["status"] = "Solved"                      # renamed: closed items are shown as Solved
    state = {k: dict(v) for k, v in prev.items()}

    build_sku_map(set(crawled) | {v["url"] for v in prev.values()})
    retired_ct = 0
    for v in state.values():
        if v["issue_type"] in RETIRED and v["status"] == "Open":
            v["status"], v["fixed_on"] = "Solved", today; retired_ct += 1   # check removed by request: counted as solved
    for k in [k for k, v in state.items() if not_applicable(v["issue_type"], v["url"], v["title"])
              or v["issue_type"] == "Title: 'Assorted' written as colour"
              or (v["issue_type"] == "Placeholder / template text visible on page" and v["evidence"].strip().lower() == "within days of")
              or (v["issue_type"] == "Home screen: department tile missing" and v["evidence"].strip().lower() == "missing: appliances")]:
        del state[k]                                    # drop entries recorded before this rule existed
    detected = {}
    for r in issues:
        if r["issue_type"] not in CATALOGUE or r["issue_type"] in RETIRED:
            continue
        if not_applicable(r["issue_type"], r["url"], r["title"]):
            continue
        if r["issue_type"] == "Placeholder / template text visible on page" and r["evidence"].strip().lower() == "within days of":
            continue
        if r["issue_type"] == "Home screen: department tile missing" and r["evidence"].strip().lower() == "missing: appliances":
            continue                # the Appliances page is /appliances-1/ (301 from /appliances/): not a missing tile
        key = hashlib.sha1(f"{r['url']}|{r['issue_type']}".encode()).hexdigest()[:12] if r["scope"] == "product" \
            else hashlib.sha1(f"template|{r['issue_type']}".encode()).hexdigest()[:12]
        detected.setdefault(key, r)
    new_ct = reopened = 0
    fixed_ct = retired_ct
    for key, r in detected.items():
        dept, cat = parse(r["url"])
        if key in state:
            s = state[key]
            if s["status"] == "Solved":
                s["status"], s["fixed_on"] = "Open", ""; reopened += 1
            s["last_seen"] = today; s["title"] = r["title"] or s["title"]; s["evidence"] = r["evidence"]
        else:
            state[key] = {"issue_id": key, "url": r["url"], "title": r["title"], "issue_type": r["issue_type"],
                          "evidence": r["evidence"], "department": dept_of(r["url"])[0], "category": cat,
                          "owner": owner_of(dept_of(r["url"])[0], cat), "first_seen": today, "last_seen": today,
                          "status": "Open", "fixed_on": ""}
            new_ct += 1
    for s in state.values():                 # department and owner follow the current mapping, also for older entries
        b0, d0, c0 = dept_of(s["url"])
        s["department"] = b0
        s["category"] = c0
        s["owner"] = owner_of(b0, c0)
    for key, s in state.items():
        if key in detected or s["status"] != "Open":
            continue
        # same-title groups are recomputed over every known title each night, so a group that no longer exists is closed at once
        if s["url"] in crawled or s["issue_type"] == "Same title on different products":   # page was checked today and the mistake is gone
            s["status"], s["fixed_on"] = "Solved", today; fixed_ct += 1
    rows = list(state.values())
    with gzip.open(out / "state" / "issues.csv.gz", "wt", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=STATE_FIELDS); w.writeheader(); w.writerows(rows)

    # ---- tasks by owner / category / check
    open_rows = [r for r in rows if r["status"] == "Open"]
    groups = collections.defaultdict(list)
    for r in open_rows:
        groups[(r["owner"], r["department"], r["category"], r["issue_type"])].append(r)
    tasks = []
    for (o, d, c, t), rs in groups.items():
        stage, sev = CATALOGUE[t]
        tasks.append({"owner": o, "department": d, "category": c, "check": t, "stage": stage, "severity": sev,
                      "open_mistakes": len(rs), "new_today": sum(1 for r in rs if r["first_seen"] == today),
                      "oldest_found": min(r["first_seen"] for r in rs),
                      "example_1": rs[0]["url"], "example_2": rs[1]["url"] if len(rs) > 1 else "",
                      "example_3": rs[2]["url"] if len(rs) > 2 else ""})
    tasks.sort(key=lambda x: (x["owner"], SEV_ORDER[x["severity"]], -x["open_mistakes"]))
    with open(out / "tasks_by_owner.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(tasks[0].keys()) if tasks else ["owner"]); w.writeheader(); w.writerows(tasks)
    with gzip.open(out / "open_mistakes.csv.gz", "wt", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["owner", "department", "category", "issue_type", "severity", "title", "url", "product_code", "evidence", "first_seen"])
        w.writeheader()
        for r in sorted(open_rows, key=lambda r: (r["owner"], SEV_ORDER[CATALOGUE[r["issue_type"]][1]], r["department"], r["issue_type"])):
            w.writerow({"owner": r["owner"], "department": r["department"], "category": r["category"], "issue_type": r["issue_type"],
                        "severity": CATALOGUE[r["issue_type"]][1], "title": r["title"], "url": r["url"], "product_code": product_codes(r["url"], r["evidence"]), "evidence": r["evidence"], "first_seen": r["first_seen"]})

    # ---- one row per product ID: every open issue of that product merged (no first-seen column)
    ONE_TIME_TYPES = {"Known typo on page", "Placeholder / template text visible on page"}
    ONE_TIME = ONE_TIME_TYPES
    prod = collections.OrderedDict()

    def add_product(code, link, r, note):
        e = prod.setdefault(code, {"owner": r["owner"], "department": r["department"], "category": r["category"],
                                   "product_code": code, "title": r["title"], "link": link, "ptype": product_type(link, r["title"]), "issues": [], "sev": "Low"})
        if note not in e["issues"]:
            e["issues"].append(note)
        if SEV_ORDER[CATALOGUE[r["issue_type"]][1]] < SEV_ORDER[e["sev"]]:
            e["sev"] = CATALOGUE[r["issue_type"]][1]
    for r in sorted(open_rows, key=lambda r: (r["owner"], r["department"], r["issue_type"])):
        if r["issue_type"] in ONE_TIME_TYPES:
            continue                                   # one-time fixes are listed separately
        links = [x for x in str(r["evidence"]).split("\n") if x.startswith("http")]
        if r["issue_type"] in ("Same title on different products", "Duplicate listing") and links:
            for u in links:
                others = ", ".join(product_code(x) for x in links if x != u)
                add_product(product_code(u), u, r, f"{r['issue_type']} (also: {others})")
        else:
            code = product_code(r["url"]) or "SITE-WIDE: " + r["issue_type"]
            ev = str(r["evidence"]).split("\n")[0].strip()
            add_product(code, r["url"], r, r["issue_type"] + (f": {ev}" if ev and not ev.startswith("http") and len(ev) < 120 else ""))
    with gzip.open(out / "open_by_product.csv.gz", "wt", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Owner", "Department", "Product type", "Product code", "Title", "Link", "No. of issues", "Issues"])
        for e in sorted(prod.values(), key=lambda e: (e["owner"], SEV_ORDER[e["sev"]], e["department"], e["ptype"], e["product_code"])):
            w.writerow([e["owner"], e["department"], e["ptype"], e["product_code"], e["title"], e["link"], len(e["issues"]),
                        "\n".join(f"{i}. {t}" for i, t in enumerate(e["issues"], 1))])

    # ---- history + benchmark
    per_type = collections.Counter(r["issue_type"] for r in open_rows)
    hist_path = pathlib.Path(a.prev) / "state" / "history.csv"
    hist = list(csv.DictReader(open(hist_path, encoding="utf-8"))) if hist_path.exists() else []
    for t, n in per_type.items():
        hist.append({"date": today, "run_id": a.run_id, "mode": mode, "pages_crawled": len(crawled), "issue_type": t, "open_mistakes": n})
    with open(out / "state" / "history.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["date", "run_id", "mode", "pages_crawled", "issue_type", "open_mistakes"]); w.writeheader(); w.writerows(hist)
    # ---- progress tracker per product ID (a product with several issues counts once); rebuilt from the register every run
    def units(r):
        links = [x for x in str(r["evidence"]).split("\n") if x.startswith("http")]
        if r["issue_type"] in ("Same title on different products", "Duplicate listing") and links:
            return {product_code(x) for x in links}
        return {product_code(r["url"]) or "SITE-WIDE: " + r["issue_type"]}
    cnt = [r for r in rows if r["issue_type"] not in ONE_TIME_TYPES]
    first_day = min(r["first_seen"] for r in cnt)
    days, d = [], datetime.date.fromisoformat(first_day)
    while d <= datetime.date.fromisoformat(today):
        days.append(d.isoformat()); d += datetime.timedelta(days=1)
    prog = []
    for day in days:
        start, end = collections.defaultdict(set), collections.defaultdict(set)
        for r in cnt:
            if r["first_seen"] < day and not (r["status"] == "Solved" and r["fixed_on"] and r["fixed_on"] < day):
                for u in units(r): start[r["owner"]].add(u)
            if r["first_seen"] <= day and not (r["status"] == "Solved" and r["fixed_on"] and r["fixed_on"] <= day):
                for u in units(r): end[r["owner"]].add(u)
        for o in sorted({r["owner"] for r in cnt}):
            prog.append({"date": day, "owner": o, "opening": len(start[o]), "resolved": len(start[o] - end[o]),
                         "new": len(end[o] - start[o]), "closing": len(end[o])})
    # same counts per owner and check (a product with two different issues appears under both checks, so check rows add up to more than the owner row)
    progc = []
    for day in days:
        st, en = collections.defaultdict(set), collections.defaultdict(set)
        for r in cnt:
            k = (r["owner"], r["issue_type"])
            if r["first_seen"] < day and not (r["status"] == "Solved" and r["fixed_on"] and r["fixed_on"] < day):
                for u in units(r): st[k].add(u)
            if r["first_seen"] <= day and not (r["status"] == "Solved" and r["fixed_on"] and r["fixed_on"] <= day):
                for u in units(r): en[k].add(u)
        for k in sorted(set(st) | set(en)):
            progc.append({"date": day, "owner": k[0], "check": k[1], "opening": len(st[k]), "resolved": len(st[k] - en[k]),
                          "new": len(en[k] - st[k]), "closing": len(en[k])})
    with open(out / "progress_by_owner_check.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["date", "owner", "check", "opening", "resolved", "new", "closing"]); w.writeheader(); w.writerows(progc)
    pf = ["date", "owner", "opening", "resolved", "new", "closing"]
    for dest in (out / "state" / "progress.csv", out / "progress_by_owner.csv"):
        with open(dest, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=pf); w.writeheader(); w.writerows(sorted(prog, key=lambda r: (r["date"], r["owner"])))

    with open(out / "open_by_owner_and_check.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["owner", "check", "open_issues"])
        for (o, t), n in sorted(collections.Counter((r["owner"], r["issue_type"]) for r in open_rows if r["issue_type"] not in ONE_TIME).items()):
            w.writerow([o, t, n])
    with open(out / "one_time_fixes.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["fix_once", "check", "pages_affected", "owner", "first_seen"])
        ot = collections.defaultdict(list)
        for r in open_rows:
            if r["issue_type"] in ONE_TIME:
                ot[(r["issue_type"], r["evidence"].strip())].append(r)
        for (t, ev), rs in sorted(ot.items()):
            w.writerow([ev, t, len(rs), rs[0]["owner"], min(x["first_seen"] for x in rs)])
    base_path = pathlib.Path(a.prev) / "state" / "baseline.json"
    baseline = json.load(open(base_path)) if base_path.exists() else None
    if mode == "full" and baseline is None:
        baseline = {"date": today, "run_id": a.run_id, "pages_crawled": len(crawled), "total_open": len(open_rows), "by_check": dict(per_type)}
        json.dump(baseline, open(out / "state" / "baseline.json", "w"), indent=1)
    elif baseline:
        json.dump(baseline, open(out / "state" / "baseline.json", "w"), indent=1)

    prev_total = sum(1 for r in prev.values() if r["status"] == "Open")
    lines = [f"# VMM catalogue QC: {today}", "",
             f"- Run: {a.run_id} ({mode}); pages checked this run: {len(crawled)} ({n_product_pages} product pages)",
             f"- Open mistakes across the site (rolling): **{len(open_rows)}**" + (f" (previous report {prev_total})" if prev else ""),
             f"- New this run: {new_ct}; solved (closed): {fixed_ct}; reopened: {reopened}"]
    if baseline:
        lines.append(f"- Benchmark ({baseline['date']}, full run of {baseline['pages_crawled']} pages): {baseline['total_open']} open mistakes; change since benchmark: {len(open_rows) - baseline['total_open']:+d}")
    else:
        lines.append("- Benchmark: not set yet. The first full run sets it.")
    lines += ["", "## Open mistakes by check", "", "| Check | Stage | Severity | Open | Benchmark |", "|---|---|---|---|---|"]
    for t, n in sorted(per_type.items(), key=lambda x: (SEV_ORDER[CATALOGUE[x[0]][1]], -x[1])):
        b = baseline["by_check"].get(t, 0) if baseline else ""
        lines.append(f"| {t} | {CATALOGUE[t][0]} | {CATALOGUE[t][1]} | {n} | {b} |")
    lines += ["", "## Open mistakes by owner and department", "", "| Owner | Department | Open |", "|---|---|---|"]
    od = collections.Counter((r["owner"], r["department"]) for r in open_rows)
    for (o, d), n in sorted(od.items(), key=lambda x: (x[0][0], -x[1])):
        lines.append(f"| {o} | {d} | {n} |")
    open(out / "daily_summary.md", "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("\n".join(lines[:8]))


if __name__ == "__main__":
    main()
