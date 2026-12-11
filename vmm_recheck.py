"""One-off: re-fetch every URL that has an open mistake and re-run the page checks live (with the 11 Dec description fix)."""
import csv, sys, time
import vmm_qc_crawler as c
k, n = map(int, sys.argv[1].split("/"))
urls = [u.strip() for u in open("recheck_urls.txt") if u.strip()][k-1::n]
w = csv.writer(open("recheck_out.csv", "w", newline="", encoding="utf-8"))
w.writerow(["url", "fetched", "tags"])
for u in urls:
    html = c.get(u)
    if not html:
        w.writerow([u, "NO", ""]); continue
    t, rows = c.check_page(u, html)
    w.writerow([u, "YES", "|".join(x[2] for x in rows)]); time.sleep(0.6)
