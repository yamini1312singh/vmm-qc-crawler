"""One-off sweep: list every product page where a typo appears in the visible text.
usage: typo_sweep.py titles.csv.gz out.csv typo depts(comma separated site departments)"""
import sys, re, csv, gzip, urllib.parse, concurrent.futures as cf
import requests
from bs4 import BeautifulSoup
titles, out, typo, depts = sys.argv[1], sys.argv[2], sys.argv[3], set(sys.argv[4].split(","))
rows = [r for r in csv.DictReader(gzip.open(titles, "rt"))
        if len([p for p in urllib.parse.urlparse(r["url"]).path.split("/") if p]) > 2
        and urllib.parse.urlparse(r["url"]).path.split("/")[2] in depts]
print("pages to check", len(rows), flush=True)
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0 (VMM-QC)"
def check(r):
    for _ in range(3):
        try:
            raw = S.get(r["url"], timeout=40).text; break
        except Exception:
            raw = None
    if raw is None: return r, None, "fetch failed"
    soup = BeautifulSoup(raw, "lxml")
    for t in soup(["script", "style", "noscript"]): t.decompose()
    text = soup.get_text(" ", strip=True)
    m = re.search(typo, text, re.I)
    return r, bool(m), (text[max(0, m.start()-50): m.end()+50] if m else "")
hits, failed = [], 0
with cf.ThreadPoolExecutor(6) as ex:
    for i, (r, ok, ctx) in enumerate(ex.map(check, rows)):
        if ok is None: failed += 1
        elif ok: hits.append((r, ctx))
        if i % 200 == 0: print(i, len(hits), flush=True)
with open(out, "w", newline="") as f:
    w = csv.writer(f); w.writerow(["Department", "Category", "Product title", "Product link", "Product code", "Where it appears"])
    for r, ctx in hits:
        p = [x for x in urllib.parse.urlparse(r["url"]).path.split("/") if x]
        w.writerow([p[1], p[2], r["title"], r["url"], p[-1].rsplit(".", 1)[0], ctx])
print("hits", len(hits), "failed", failed)
