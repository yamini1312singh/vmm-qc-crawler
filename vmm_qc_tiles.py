"""Collect every product link shown on every listing / category / offer page.
Writes tiles.csv.gz: page, position, link, name. Used for the variant / duplicate-listing check."""
import argparse, csv, gzip, sys, time
from bs4 import BeautifulSoup
from vmm_qc_listings import BASE, get, category_urls


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="tiles.csv.gz")
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--shard", default="1/1")
    a = ap.parse_args()
    pages = [BASE + "/"] + category_urls()
    allp = list(pages)
    leaf = {p: not any(q != p and q.startswith(p) for q in allp) for p in allp}
    ap2 = a.shard.split("/"); pages = pages[int(ap2[0]) - 1::int(ap2[1])]
    if a.limit:
        pages = pages[:a.limit]
    n_pages = n_tiles = 0
    with gzip.open(a.out, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["page", "position", "link", "name"])
        for k, u in enumerate(pages, 1):
            seen_links = set()
            for start in range(0, 480 if leaf[u] else 1, 12):
                html = get(u if start == 0 else f"{u}?start={start}&sz=12")
                if not html:
                    break
                soup = BeautifulSoup(html, "lxml")
                tiles = soup.select(".product-tile")
                new = 0
                for pos, t in enumerate(tiles, start + 1):
                    x = t.select_one(".pdp-link a, a.link")
                    if not x:
                        continue
                    link = x.get("href", "")
                    link = BASE + link if link.startswith("/") else link
                    link = link.split("?")[0]
                    if link not in seen_links:
                        new += 1
                    seen_links.add(link)
                    w.writerow([u, pos, link, x.get_text(" ", strip=True)])
                    n_tiles += 1
                if start == 0:
                    n_pages += 1
                if not tiles or new == 0 or len(tiles) < 12:
                    break
                time.sleep(a.delay)
            if k % 50 == 0:
                print(f"{k}/{len(pages)} pages, {n_tiles} tiles", file=sys.stderr, flush=True)
            time.sleep(a.delay)
    print("Done", n_pages, "pages", n_tiles, "tiles")


if __name__ == "__main__":
    main()
