#!/usr/bin/env python3
"""
Merge the per-shard crawler CSVs into one small, readable report set.

Usage:  python scripts/merge_reports.py <shards_dir> <out_dir>

<shards_dir> holds the downloaded artifacts (any layout; every vmm_qc_report.csv
underneath is read). Writes into <out_dir>:
  summary.md                  headline numbers and top issues
  issues_by_type.csv          every issue type: scope, rows, pages, % of pages
  issues_by_department.csv    product-level issues per department
  template_issues.csv         issues on >=90% of pages, with 3 examples each
  examples.csv                up to 5 example rows per issue type
  product_issues.csv.gz       every product-level row (what the catalogue team fixes)
  all_issues.csv.gz           the full merged raw output
Scope is recomputed across all shards; duplicate titles are recomputed globally.
"""
import csv, collections, gzip, json, pathlib, re, sys

TEMPLATE_SHARE = 0.9

# Clearer names for issues whose crawler label could be misread
RENAME = {}
# Rules that proved too noisy on the real catalogue; dropped from the report
DROP = {"Manufacturer details missing", "Delisted/liquidation placeholder page is live", "Title: word repeated (review)", "Structured data name differs from page title",
        # single price without discount is expected; net-quantity label and 0-review stars are not checked
        "MRP not shown on PDP", "No MRP label or struck-through MRP (single price shown)",
        "Net quantity not labelled", "No 'Net Quantity' label (quantity shown as Size/Capacity)",
        "Star rating shown with 0 reviews", "Title colour not found in image alt/swatch",
        # search-engine structured data and unavailable-product checks removed by request
        "Structured data: description is a placeholder", "Structured data: image URLs are null",
        "No brand in structured data", "No Product structured data",
        "PLP: unavailable product shown",
        # removed on request: pack-size rules, image pre-screens, alt-text checks, empty offer pages
        "Pack size in title does not match contents", "Multi-unit product but title has no 'Pack of'",
        "Image looks pixelated / blurry", "Image looks cropped on PDP", "Image looks shabby (poor quality)",
        "Image could not be analysed", "Image alt text malformed (empty field / null)",
        "Placeholder alt text 'Banner-1'", "Offer page: no products shown",
        "PLP: tile missing name or null text", "PLP: tile with missing name / null text",
        "Offer page: offer not shown on any product"}
BRAND_TOKENS = re.compile(r"#\w+|KitKat|iPhone|YouTube|WhatsApp")


def base_code(u):
    """Product code without the colour/size suffix (1132099397WHT -> 1132099397). Two URLs with the same base code are one product."""
    m = re.match(r"\d+", u.rstrip('/').rsplit('/', 1)[-1])
    return m.group(0) if m else slug(u)


def slug(url):
    return url.rstrip("/").split("/")[-2]


def dept(url):
    parts = url.split("/")
    return parts[4] if len(parts) > 5 else "unknown"


def main(shards_dir, out_dir, prev_dir=None):
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(pathlib.Path(shards_dir).rglob("vmm_qc_report.csv"))
    if not files:
        sys.exit(f"No vmm_qc_report.csv found under {shards_dir}")

    rows, seen, prints, listing_crawled, gallery = [], set(), {}, set(), {}
    all_titles = {}                                  # title of EVERY crawled product page (not only pages with issues)
    for f in files:
        with open(f, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if r["issue_type"] == "_gallery":
                    try:
                        gallery[r["url"]] = (r["title"], json.loads(r["evidence"]))
                    except ValueError:
                        pass
                    continue
                if r["issue_type"] == "_fingerprint":
                    try:
                        prints[r["url"]] = json.loads(r["evidence"])
                    except ValueError:
                        pass
                    if r.get("title"):
                        all_titles[r["url"]] = r["title"]
                    continue
                if r["issue_type"].startswith("Duplicate title across SKUs") or r["issue_type"] in DROP:
                    continue                      # duplicates recomputed globally below
                if r["issue_type"].startswith("Title: missing space"):
                    cleaned = BRAND_TOKENS.sub("", r["title"])
                    if not re.search(r"[a-z][A-Z][a-z]", cleaned):
                        continue                  # brand name such as #BeUnstoppable, not a defect
                r["issue_type"] = RENAME.get(r["issue_type"], r["issue_type"])
                key = (r["url"], r["issue_type"], r["evidence"])
                if key in seen:
                    continue
                seen.add(key)
                rows.append({k: r.get(k, "") for k in ("url", "title", "issue_type", "evidence")})

    pages = {r["url"] for r in rows}
    title_of = {}
    for r in rows:
        if r["title"] and r["url"] not in title_of:
            title_of[r["url"]] = r["title"]

    # Global duplicate titles (variants of one product also share titles, so review before acting)
    # Titles remembered from earlier nights, so same-title groups span the whole site even though each night crawls a slice
    known = {}
    pt = pathlib.Path(prev_dir or "nope") / "state" / "titles.csv.gz"
    if pt.exists():
        import gzip
        with gzip.open(pt, "rt", encoding="utf-8", newline="") as fh:
            known = {r["url"]: r["title"] for r in csv.DictReader(fh)}
    known.update(all_titles)
    (out / "state").mkdir(exist_ok=True)
    import gzip
    with gzip.open(out / "state" / "titles.csv.gz", "wt", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh); w.writerow(["url", "title"]); w.writerows(sorted(known.items()))
    for u, t in known.items():
        title_of.setdefault(u, t)
    by_title = collections.defaultdict(set)
    for u, t in title_of.items():
        if "delisted" in t.lower() or "liquidation" in t.lower():
            by_title[t].add(u)
    by_norm = collections.defaultdict(set)
    for u, t in title_of.items():
        by_norm[re.sub(r"\s+", " ", t.strip().lower())].add(u)
    by_title2 = {}
    for n, us in by_norm.items():
        by_title2[title_of[sorted(us)[0]]] = us
    by_title.update(by_title2)
    for t, us in by_title.items():
        slugs = {slug(u) for u in us}
        # same slug = colour/size variants of one product; same base product code = old/new URL of the SAME product: both are normal
        if len(slugs) > 1 and len({base_code(u) for u in us}) > 1 and not re.search(r"delisted|liquidation", t, re.I):
            one_per_product = {}
            for u in sorted(us):
                one_per_product.setdefault(base_code(u), u)      # one URL per product code (colour variants of one product count once)
            urls = sorted(one_per_product.values())
            if len(urls) < 2:
                continue
            if re.search(r"may vary", t, re.I):      # 'Design/Color May Vary' titles are identical on purpose (9 Dec 2026)
                continue
            # same title + same category (so same brand and colour): only model/pattern differs and there is no identifier to add (9 Dec 2026)
            if len({"/".join(u.split("/")[4:7]) for u in urls}) == 1:
                continue
            rows.append({"url": urls[0], "title": t, "issue_type": "Same title on different products",
                         "evidence": f"{len(urls)} products share this title:\n" + "\n".join(urls)})   # one entry per title, all links together
        if re.search(r"delisted|liquidation", t, re.I):
            for u in us:
                rows.append({"url": u, "title": t, "issue_type": "Delisted/liquidation placeholder page is live",
                             "evidence": slug(u)})

    # Duplicate listings: different product codes with the same primary image file and title,
    # Colour/size variants of one product share a slug and are ignored.
    # fingerprints are remembered between nights (state/prints.csv.gz) so the check covers the whole site, not just tonight's slice
    pp = pathlib.Path(prev_dir or "nope") / "state" / "prints.csv.gz"
    known_prints = {}
    if pp.exists():
        with gzip.open(pp, "rt", encoding="utf-8", newline="") as fh:
            known_prints = {r["url"]: {"img": r["img"], "title": r["title"], "colour": r.get("colour", "")} for r in csv.DictReader(fh)}
    for u, p in prints.items():
        known_prints[u] = {"img": p.get("img", ""), "title": p.get("title", ""), "colour": p.get("colour", "")}
    with gzip.open(out / "state" / "prints.csv.gz", "wt", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh); w.writerow(["url", "img", "title", "colour"])
        for u, p in sorted(known_prints.items()):
            w.writerow([u, p["img"], p["title"], p.get("colour", "")])
    # every product whose swatch under SELECT COLOR says Assorted (for checking that its title carries no colour name)
    with open(out / "assorted_colour_products.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["url", "title", "swatch_colour"])
        for u, p in sorted(known_prints.items()):
            if re.search(r"assorted", p.get("colour", ""), re.I):
                w.writerow([u, p["title"], p["colour"]])
    groups = collections.defaultdict(set)
    for u, p in known_prints.items():
        if p.get("img"):
            groups[("img", p["img"], p.get("title", ""))].add(u)
    dup_pages = {}
    for key, us in groups.items():
        # same main image + same title but different product codes = duplicate listing (same page address is fine: 7 Dec 2026)
        if len({base_code(u) for u in us}) > 1:
            one_per_product = {}
            for u in sorted(us):
                one_per_product.setdefault(base_code(u), u)      # one URL per product code (colour variants of one product count once)
            urls = sorted(one_per_product.values())
            if len(urls) < 2:
                continue
            dup_pages[urls[0]] = f"{len(urls)} listings of the same product (same main image and title):\n" + "\n".join(urls)
    for u, ev in dup_pages.items():                  # one entry per product, all listing links together
        rows.append({"url": u, "title": title_of.get(u, ""), "issue_type": "Duplicate listing", "evidence": ev})

    # Listing-page / banner rows from vmm_qc_listings.py (any listings_report.csv under the shards dir)
    for f in sorted(pathlib.Path(shards_dir).rglob("listings_report.csv")):
        with open(f, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if r["issue_type"] == "_crawled":
                    listing_crawled.add(r["url"])
                    continue
                if r["issue_type"] in DROP:
                    continue
                rows.append({k: r.get(k, "") for k in ("url", "title", "issue_type", "evidence")})
    # Browser-based image checks (home screen + sample of listing pages)
    for f in sorted(pathlib.Path(shards_dir).rglob("visual_report.csv")):
        with open(f, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if r["issue_type"] in DROP:
                    continue
                rows.append({k: r.get(k, "") for k in ("url", "title", "issue_type", "evidence")})
    # Queue for the daily image-reading step: home banners, listing grids, PDP images the pre-screen flagged, plus a PDP sample
    import random, shutil
    queue = []
    for f in sorted(pathlib.Path(shards_dir).rglob("image_review_queue.csv")):
        base = f.parent
        with open(f, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                shot = r.get("screenshot_file", "")
                if shot:
                    name = pathlib.Path(shot).name
                    (out / "review").mkdir(exist_ok=True)
                    if (base / name).exists():
                        shutil.copy(base / name, out / "review" / name)
                    shot = "review/" + name
                queue.append([r["page_type"], r["page_url"], r["what"], shot, r["image_url"], ""])
    flagged = {r["url"]: r["issue_type"] for r in rows if r["issue_type"].startswith("Image looks")}
    pdp = [(u, p.get("img_url", "")) for u, p in prints.items() if p.get("img_url")]
    random.seed(len(prints))
    for u, img in [(u, i) for u, i in pdp if u in flagged][:30]:
        queue.append(["pdp", u, f"PDP main image flagged by pre-screen: {flagged[u]}", "", img + ("?sw=900&sh=900" if "?" not in img else ""), flagged[u]])
    for u, img in random.sample([x for x in pdp if x[0] not in flagged], min(10, len(pdp))):
        queue.append(["pdp", u, "PDP main image (random sample)", "", img + ("?sw=900&sh=900" if "?" not in img else ""), ""])
    with open(out / "image_review_queue.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["page_type", "page_url", "what", "screenshot_file", "image_url", "pre_screen_flag"]); w.writerows(queue)
    vs = {"home_links": 0, "home_banners": 0}
    for f in pathlib.Path(shards_dir).rglob("visual_stats.json"):
        try:
            for k, v in json.load(open(f)).items():
                vs[k] = vs.get(k, 0) + v
        except ValueError:
            pass
    no_img = len({r["url"] for r in rows if r["issue_type"] == "Image could not be analysed"})
    dq = len(gallery)
    json.dump({"product_pages": len(prints), "dimension_queue": dq,
               "listing_pages": len(listing_crawled), "queued_for_reading": len(queue), **vs},
              open(out / "stats.json", "w"))
    seen_slug = set()
    with open(out / "dimension_queue.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["url", "title", "image_urls"])
        for u, (t, imgs) in sorted(gallery.items()):
            gs = u.rsplit("/", 2)[-2]
            if imgs and gs not in seen_slug:      # one entry per product, not per colour/size
                seen_slug.add(gs); w.writerow([u, t, " ".join(imgs)])
    with gzip.open(out / "crawled_urls.txt.gz", "wt", encoding="utf-8") as fh:
        fh.write("\n".join(sorted(set(prints) | listing_crawled)))

    pages = {r["url"] for r in rows}
    n_pages = len([u for u in pages if re.search(r"\.html$", u)]) or len(pages)
    pages_by_type = collections.defaultdict(set)
    rows_by_type = collections.Counter()
    for r in rows:
        pages_by_type[r["issue_type"]].add(r["url"])
        rows_by_type[r["issue_type"]] += 1

    def scope(t):
        return "template" if n_pages >= 30 and len(pages_by_type[t]) / n_pages >= TEMPLATE_SHARE else "product"

    for r in rows:
        r["scope"] = scope(r["issue_type"])

    fields = ["url", "title", "issue_type", "evidence", "scope"]

    def write_gz(name, subset):
        with gzip.open(out / name, "wt", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            w.writerows(subset)

    write_gz("all_issues.csv.gz", rows)
    write_gz("product_issues.csv.gz", [r for r in rows if r["scope"] == "product"])

    types = sorted(rows_by_type, key=lambda t: -len(pages_by_type[t]))
    with open(out / "issues_by_type.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["issue_type", "scope", "rows", "pages", "pct_of_pages"])
        for t in types:
            w.writerow([t, scope(t), rows_by_type[t], len(pages_by_type[t]),
                        round(100 * len(pages_by_type[t]) / n_pages, 1)])

    ex = collections.defaultdict(list)
    for r in rows:
        if len(ex[r["issue_type"]]) < 5 and r["evidence"] or (len(ex[r["issue_type"]]) < 5 and r["title"]):
            ex[r["issue_type"]].append(r)
    with open(out / "examples.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["issue_type", "scope", "title", "evidence", "url"])
        for t in types:
            for r in ex[t]:
                w.writerow([t, scope(t), r["title"], r["evidence"], r["url"]])

    with open(out / "template_issues.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["issue_type", "pages", "pct_of_pages", "example_1", "example_2", "example_3"])
        for t in types:
            if scope(t) == "template":
                e = [x["evidence"] or x["title"] for x in ex[t][:3]]
                w.writerow([t, len(pages_by_type[t]), round(100 * len(pages_by_type[t]) / n_pages, 1)] + e + [""] * (3 - len(e)))

    dep_pages = collections.Counter(dept(u) for u in pages)
    dep_issue = collections.defaultdict(lambda: collections.defaultdict(set))
    for r in rows:
        if r["scope"] == "product":
            dep_issue[dept(r["url"])][r["issue_type"]].add(r["url"])
    with open(out / "issues_by_department.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["department", "pages_crawled", "issue_type", "pages_with_issue", "pct_of_department"])
        for d in sorted(dep_issue, key=lambda x: -dep_pages[x]):
            for t, us in sorted(dep_issue[d].items(), key=lambda x: -len(x[1])):
                w.writerow([d, dep_pages[d], t, len(us), round(100 * len(us) / dep_pages[d], 1)])

    failed = len(pages_by_type.get("Page not fetchable", set())) + len(pages_by_type.get("Checker error", set()))
    prod_pages = {r["url"] for r in rows if r["scope"] == "product"}
    with open(out / "summary.md", "w", encoding="utf-8") as fh:
        fh.write(f"# VMM crawl summary\n\n- Shard files merged: {len(files)}\n- Distinct pages in the report: {n_pages}\n"
                 f"- Pages not fetchable or checker errors: {failed}\n"
                 f"- Pages with at least one product-level issue: {len(prod_pages)} ({round(100*len(prod_pages)/max(n_pages,1),1)}%)\n\n"
                 "## Issue types (by pages affected)\n\n| Issue | Scope | Pages | % of pages |\n|---|---|---|---|\n")
        for t in types:
            fh.write(f"| {t} | {scope(t)} | {len(pages_by_type[t])} | {round(100*len(pages_by_type[t])/n_pages,1)} |\n")
    print(open(out / "summary.md", encoding="utf-8").read())


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    main(*sys.argv[1:])
