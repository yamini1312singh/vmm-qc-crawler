"""Collect every product link shown on every listing / category / offer page.
Writes tiles.csv.gz: page, position, link, name. Used for the variant / duplicate-listing check."""
import argparse, csv, gzip, sys, time
from bs4 import BeautifulSoup
from vmm_qc_listings import BASE, get, category_urls


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="tiles.csv.gz")
    ap.add_argument("--delay", type=float, default=1.5)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    pages = [BASE + "/"] + category_urls()
    if a.limit:
        pages = pages[:a.limit]
    n_pages = n_tiles = 0
    with gzip.open(a.out, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["page", "position", "link", "name"])
        for k, u in enumerate(pages, 1):
            html = get(u)
            if html:
                n_pages += 1
                soup = BeautifulSoup(html, "lxml")
                for pos, t in enumerate(soup.select(".product-tile"), 1):
                    x = t.select_one(".pdp-link a, a.link")
                    if not x:
                        continue
                    link = x.get("href", "")
                    link = BASE + link if link.startswith("/") else link
                    w.writerow([u, pos, link.split("?")[0], x.get_text(" ", strip=True)])
                    n_tiles += 1
            if k % 50 == 0:
                print(f"{k}/{len(pages)} pages, {n_tiles} tiles", file=sys.stderr, flush=True)
            time.sleep(a.delay)
    print("Done", n_pages, "pages", n_tiles, "tiles")


if __name__ == "__main__":
    main()
