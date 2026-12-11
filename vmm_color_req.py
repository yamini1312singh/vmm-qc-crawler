"""One-off: for each product URL, record title, listed colour fields, all swatches and the main images (thumbnails)."""
import csv, io, os, re, sys, time
import requests
from bs4 import BeautifulSoup
from PIL import Image
import vmm_qc_crawler as c

out = "colourreq"; os.makedirs(out + "/img", exist_ok=True)
urls = [u.strip() for u in open("colour_req_urls.txt") if u.strip()]
w = csv.writer(open(out + "/colour_pages.csv", "w", newline="", encoding="utf-8"))
w.writerow(["code", "url", "title", "spec_colour", "selected_swatch", "all_swatches", "image_urls", "alts"])
for i, u in enumerate(urls, 1):
    code = re.search(r"/(\d{10}[A-Za-z0-9-]*)\.html$", u).group(1)
    html = c.get(u)
    if not html:
        w.writerow([code, u, "FETCH_FAILED", "", "", "", "", ""]); continue
    soup = BeautifulSoup(html, "lxml")
    t = soup.select_one(".product-name, h1")
    title = c.clean(t.get_text()) if t else ""
    specs = c.page_specs(soup, [])
    spec_col = "; ".join(f"{k}={v}" for k, v in specs.items() if "colo" in k)
    sel = soup.select_one(".color-attribute.selected[data-attr-value]")
    sw = [x.get("data-attr-value") for x in soup.select(".color-attribute[data-attr-value]")]
    imgs = []
    for im in soup.select("img.d-block.img-fluid"):
        s = im.get("src") or im.get("data-src") or ""
        if s and s not in imgs: imgs.append(s)
    alts = [im.get("alt", "") for im in soup.select("img.d-block.img-fluid")][:3]
    for j, s in enumerate(imgs[:3]):
        try:
            r = requests.get(s, headers=c.HEADERS, timeout=30)
            im = Image.open(io.BytesIO(r.content)).convert("RGB"); im.thumbnail((480, 480))
            im.save(f"{out}/img/{code}_{j}.jpg", quality=80)
        except Exception as e:
            print("img fail", code, e, file=sys.stderr)
    w.writerow([code, u, title, spec_col, sel.get("data-attr-value") if sel else "", "|".join(sw), "|".join(imgs[:3]), "|".join(alts)])
    time.sleep(0.8)
