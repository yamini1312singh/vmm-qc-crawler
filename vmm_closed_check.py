import json, re, sys, time
from bs4 import BeautifulSoup
import vmm_qc_crawler as c
urls = [u.strip() for u in open("closed_urls.txt") if u.strip()]
out = {}
for k, u in enumerate(urls, 1):
    html = c.get(u)
    if not html:
        out[u] = {"error": "not fetched"}; time.sleep(1); continue
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript"]): t.decompose()
    el = soup.select_one(".product-name")
    og = soup.find("meta", property="og:title")
    title = c.clean(el.get_text(" ")) if el else c.clean((og or {}).get("content", "")).replace(" | Vishal Mega Mart India", "")
    specs = c.page_specs(soup, [])
    coo = any("country of origin" in key for key in specs)
    if not coo:
        soup2 = BeautifulSoup(html, "lxml")
        specs = c.page_specs(soup2, c.variant_jsons(soup2))
        coo = any("country of origin" in key for key in specs)
    d = soup.select_one(".description-and-detail, [class*=description]")
    cm = c.COLOUR_RE.search(title)
    out[u] = {"title": title, "title_issues": [i[0] for i in c.title_checks(title)], "colour_in_title": cm.group(0) if cm else "", "coo": coo,
              "spec_labels": list(specs)[:20], "desc_len": len(d.get_text(" ", strip=True)) if d else 0}
    if k % 50 == 0: print(k, len(urls), flush=True)
    time.sleep(1.0)
json.dump(out, open("closed_results.json", "w"))
print("done", len(out))
