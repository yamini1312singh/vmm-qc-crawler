#!/usr/bin/env python3
"""For every 'Same title on different products' group, open each member page, find the attributes
that differ (colour, size, pack, material, print, fit, capacity ...) and propose a distinct title.
Usage: python scripts/title_suggestions.py <open_mistakes.csv.gz> <out.csv>"""
import sys, re, csv, gzip, io, time
import pandas as pd
from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
sys.path.insert(0, ".")
import vmm_qc_crawler as q

KEYS = [("Material", ["material", "fabric", "fabric composition", "material type"]),
        ("Pattern", ["pattern", "print", "print type", "design", "print / pattern", "style"]),
        ("Fit", ["fit", "fit type"]), ("Sleeve", ["sleeve", "sleeve length", "sleeve type"]),
        ("Neck", ["neck", "neck type", "collar"]),
        ("Colour", ["colour", "color", "__selected_colour"]),
        ("Capacity", ["capacity", "volume", "net quantity", "net weight", "weight", "size/capacity", "dimensions"]),
        ("Size", ["size", "__selected_size"]),
        ("Pack", ["pack of", "pack size", "number of pieces", "no. of pieces", "set of", "quantity", "pieces", "pcs"]),
        ("Model", ["model", "model number", "model name", "item code"])]


def attrs(url):
    html = q.get(url)
    if not html:
        return None
    soup = BeautifulSoup(html, "lxml")
    sp = q.page_specs(soup, [])
    c = soup.select_one(".color-attribute.selected[data-attr-value]")
    s = soup.select_one(".size-attribute.selected[data-attr-value]")
    sp["__selected_colour"] = c.get("data-attr-value") if c else ""
    sp["__selected_size"] = s.get("data-attr-value") if s else ""
    out = {}
    for name, keys in KEYS:
        for k in keys:
            v = (sp.get(k) or "").strip()
            if v and v.lower() not in ("na", "n/a", "none", "-"):
                out[name] = v
                break
    out["_code"] = re.search(r"/([^/]+)\.html", url).group(1) if re.search(r"/([^/]+)\.html", url) else ""
    return out


def propose(title, members):
    """members: list of (url, attrs). Returns [(url, suggestion, differs_by)]"""
    diff = [n for n, _ in KEYS if len({(a or {}).get(n, "") for _, a in members}) > 1
            and any((a or {}).get(n) for _, a in members)]
    res = []
    for u, a in members:
        a = a or {}
        if not diff:
            res.append((u, f"{title} - [add model / design name]", "no differing attribute found on the pages - cataloguing team to add the real difference"))
            continue
        add = []
        for n in diff:
            v = a.get(n)
            if not v:
                continue
            if n == "Pack" and re.fullmatch(r"\d+", v):
                v = f"Pack of {v}"
            if n == "Model":
                v = f"Model {v}"
            if v.lower() not in (title + " " + " ".join(add)).lower():
                add.append(v.title() if n in ("Colour", "Pattern", "Material") else v)
        res.append((u, (title + " " + " ".join(add)).strip()[:120] if add else f"{title} - [add difference]",
                    ", ".join(diff)))
    # make sure suggestions are distinct inside the group
    seen = {}
    for i, (u, s, d) in enumerate(res):
        if s in seen:
            res[i] = (u, f"{s} ({members[i][1].get('_code','') if members[i][1] else i+1})", d + ", product code")
        seen[s] = 1
    return res


def main(src, dst):
    d = pd.read_csv(src)
    g = d[d.issue_type == "Same title on different products"]
    groups = []
    for _, r in g.iterrows():
        urls = [x for x in str(r.evidence).split("\n") if x.startswith("http")]
        groups.append((r.title, urls, r.department, r.owner))
    allu = sorted({u for _, us, _, _ in groups for u in us})
    with ThreadPoolExecutor(8) as ex:
        data = dict(zip(allu, ex.map(attrs, allu)))
    with open(dst, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Department", "Owner", "Current title (same on all)", "Product link", "Suggested distinct title", "Differs by"])
        for title, urls, dep, own in groups:
            for u, s, dd in propose(title, [(u, data.get(u)) for u in urls]):
                w.writerow([dep, own, title, u, s, dd])
    print("groups", len(groups), "pages", len(allu))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
