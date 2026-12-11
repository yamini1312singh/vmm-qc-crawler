"""One-off: re-fetch a sample of open mistakes and re-run the check live, to see whether they really reproduce."""
import csv, re, time
from bs4 import BeautifulSoup
import vmm_qc_crawler as c
out = csv.writer(open("verify_out.csv", "w", newline="", encoding="utf-8"))
out.writerow(["issue", "age", "url", "fetched", "still_flagged", "desc_len", "all_issues_now", "html_len"])
for r in csv.DictReader(open("verify_sample.csv")):
    html = c.get(r["url"])
    if not html:
        out.writerow([r["issue"], r["age"], r["url"], "NO", "", "", "", 0]); continue
    t, rows = c.check_page(r["url"], html)
    tags = [x[2] for x in rows]
    soup = BeautifulSoup(html, "lxml")
    d = soup.select_one("[class*=description], #description, .product-description")
    out.writerow([r["issue"], r["age"], r["url"], "YES", r["issue"] in tags, len(c.clean(d.get_text())) if d else -1, "|".join(tags), len(html)])
    time.sleep(0.7)
