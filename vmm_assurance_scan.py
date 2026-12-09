"""Reads every product page and records the 'within ___ days of order delivery' sentence, so placeholder text (xx, gx, asset ...) can be listed."""
import argparse, csv, gzip, re, time
from bs4 import BeautifulSoup
import vmm_qc_crawler as c
ap = argparse.ArgumentParser(); ap.add_argument("--out"); ap.add_argument("--shard", default="1/1"); ap.add_argument("--delay", type=float, default=1.0)
a = ap.parse_args(); k, n = map(int, a.shard.split("/"))
urls = [u.strip() for u in gzip.open("crawled_urls_snapshot.txt.gz", "rt") if re.search(r"/\d{10}[A-Za-z0-9-]*\.html$", u.strip())]
urls = [u for i, u in enumerate(urls) if i % n == k - 1]
w = csv.writer(gzip.open(a.out, "wt", newline=""))
w.writerow(["url", "span_html", "sentence"])
for i, u in enumerate(urls, 1):
    html = c.get(u)
    if html is None:
        w.writerow([u, "FETCH_FAILED", ""]); time.sleep(a.delay); continue
    soup = BeautifulSoup(html, "lxml")
    sp = soup.select_one(".return-window")
    sent = ""
    for p in soup.find_all("p"):
        t = p.get_text(" ", strip=True)
        if re.search(r"within.{0,40}days of order delivery|order delivery", t, re.I):
            m = re.search(r"[^.]*within[^.]*order delivery", t, re.I); sent = (m.group(0) if m else t)[:300]; break
    w.writerow([u, "" if sp is None else sp.decode_contents().strip(), sent])
    if i % 500 == 0: print(i, len(urls), flush=True)
    time.sleep(a.delay)
