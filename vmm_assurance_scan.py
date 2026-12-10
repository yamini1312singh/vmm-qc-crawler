"""Reads product pages and records the value the page puts into 'within ___ days of order delivery'.
The browser copies the text of <span class="vmm-returnwindow"> into the empty .return-window slot, so that hidden value is what shoppers see."""
import argparse, csv, gzip, re, time
from bs4 import BeautifulSoup
import vmm_qc_crawler as c
ap = argparse.ArgumentParser(); ap.add_argument("--out"); ap.add_argument("--shard", default="1/1"); ap.add_argument("--delay", type=float, default=1.0); ap.add_argument("--urls", default="")
a = ap.parse_args(); k, n = map(int, a.shard.split("/"))
if a.urls:
    urls = [u.strip() for u in open(a.urls) if u.strip()]
else:
    urls = [u.strip() for u in gzip.open("crawled_urls_snapshot.txt.gz", "rt") if re.search(r"/\d{10}[A-Za-z0-9-]*\.html$", u.strip())]
urls = [u for i, u in enumerate(urls) if i % n == k - 1]
w = csv.writer(gzip.open(a.out, "wt", newline=""))
w.writerow(["url", "shown_value", "has_slot", "sentence"])
for i, u in enumerate(urls, 1):
    html = c.get(u)
    if html is None:
        w.writerow([u, "FETCH_FAILED", "", ""]); time.sleep(a.delay); continue
    soup = BeautifulSoup(html, "lxml")
    vals = [re.sub(r"\s+", " ", x.get_text(" ", strip=True)) for x in soup.select(".vmm-returnwindow")]
    slot = bool(soup.select(".pdp-quality-assurance .return-window, .pdp-return-policy .return-window"))
    sent = ""
    for p in soup.find_all("p"):
        t = p.get_text(" ", strip=True)
        if re.search(r"order delivery", t, re.I):
            m = re.search(r"[^.]*within[^.]*order delivery", t, re.I); sent = (m.group(0) if m else t)[:200]; break
    w.writerow([u, "|".join(vals) if vals else "(none)", int(slot), sent])
    if i % 500 == 0: print(i, len(urls), flush=True)
    time.sleep(a.delay)
