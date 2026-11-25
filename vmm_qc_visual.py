"""Image checks for the home screen and a rotating sample of listing pages, using a real browser.

Why a browser: home banners, carousels and rails are built by JavaScript, so a plain page fetch cannot see them.

For every image that is actually visible it checks
  - broken            : the browser could not decode it
  - low resolution    : the file is narrower than the slot it is shown in (so it is stretched and looks blurry)
  - placeholder alt   : alt text empty, 'null', or 'Banner-1' style
  - soft / blocky     : sharpness and JPEG-blocking tests from qc_images (banners and tiles only)
It also saves screenshots of each banner (and of the product grid on listing pages) to --review-dir, and
writes image_review_queue.csv so the daily image-reading step can look at what a shopper sees.

Output rows use the same columns as the other crawlers: url,title,issue_type,evidence,scope
"""
import argparse, csv, datetime, hashlib, os, re, sys
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright
import requests

import qc_images

BASE = "https://www.vishalmegamart.com"
IMG_JS = """() => [...document.images].map(i => {
  const r = i.getBoundingClientRect(); const a = i.closest('a');
  return {src: i.currentSrc || i.src, nw: i.naturalWidth, nh: i.naturalHeight, complete: i.complete,
          w: Math.round(r.width), h: Math.round(r.height), top: Math.round(r.top + scrollY),
          alt: i.alt || '', href: a ? a.href : ''};
})"""
BAD_ALT = re.compile(r"^(banner-?\d*|null|undefined|image|img)?$", re.I)


def uid(s):
    return hashlib.md5(s.encode()).hexdigest()[:10]


def scroll_all(pg):
    h = pg.evaluate("document.body.scrollHeight")
    y = 0
    while y < h:
        pg.evaluate(f"window.scrollTo(0,{y})"); pg.wait_for_timeout(250); y += 600
        h = pg.evaluate("document.body.scrollHeight")
    pg.evaluate("window.scrollTo(0,0)"); pg.wait_for_timeout(500)


def visible_images(pg, min_w=120):
    seen, out = set(), []
    for i in pg.evaluate(IMG_JS):
        if i["w"] < min_w or i["h"] < 40 or i["src"].endswith(".svg") or i["src"].startswith("data:"):
            continue
        if i["src"] in seen:
            continue
        seen.add(i["src"]); out.append(i)
    return out


def image_issues(page_url, label, imgs, sess, limit_metrics=40):
    rows, queue = [], []
    pre = "Home screen image" if label.startswith("Home") else "Listing page image"
    for n, i in enumerate(imgs):
        src = i["src"]
        where = f'{label}: {i["w"]}x{i["h"]} slot, file {i["nw"]}px wide, {src.rsplit("/", 1)[-1][:60]}'
        if not i["complete"] or i["nw"] == 0:
            rows.append((page_url, label, f"{pre}: broken (did not load)", where, "product"))
            continue
        if i["nw"] < i["w"] * 0.9:                      # file narrower than the slot -> stretched
            rows.append((page_url, label, f"{pre}: low resolution for its slot", where, "product"))
        if BAD_ALT.match(i["alt"].strip()):
            rows.append((page_url, label, f"{pre}: alt text placeholder or empty", f'alt="{i["alt"]}" | {where}', "product"))
        if n < limit_metrics:
            try:
                m = qc_images.metrics(qc_images.load(src, sess))
                why = []                                   # banners/tiles are not square and are shown below 900px: use only the sharpness tests
                if m["sharp"] < 4 and m["contrast"] > 18: why.append(f"soft focus (sharpness {m['sharp']:.1f})")
                if m["blk"] > 1.5: why.append(f"JPEG blocking {m['blk']:.2f}")
                if why:
                    rows.append((page_url, label, f"{pre}: blurry or pixelated", "; ".join(why) + " | " + where, "product"))
                if m["mean"] < 40 or m["mean"] > 250 or m["contrast"] < 4:
                    rows.append((page_url, label, f"{pre}: shabby (dark or washed out)", f"very dark or washed out | {where}", "product"))
            except Exception:
                pass
    return rows, queue


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="visual_report.csv")
    ap.add_argument("--review-dir", default="review")
    ap.add_argument("--plp-sample", type=int, default=12)
    ap.add_argument("--lists", default="")        # optional file with listing URLs; default: from sitemap_8
    a = ap.parse_args()
    os.makedirs(a.review_dir, exist_ok=True)
    sess = requests.Session(); sess.headers["User-Agent"] = "Mozilla/5.0 (VMM-QC)"
    rows, queue = [], []
    stats = {"home_images": 0, "plp_pages": 0, "plp_images": 0}
    today = datetime.date.today()

    with sync_playwright() as p:
        b = p.chromium.launch()
        # ---------- Home screen: desktop and mobile ----------
        for name, vp in (("desktop", {"width": 1440, "height": 900}), ("mobile", {"width": 390, "height": 844})):
            pg = b.new_page(viewport=vp)
            try:
                pg.goto(BASE + "/", timeout=60000, wait_until="networkidle")
                pg.wait_for_timeout(2500); scroll_all(pg)
            except Exception as e:
                rows.append((BASE + "/", "Home screen", "Home page did not load in browser", f"{name}: {e!r}"[:150], "product"))
                pg.close(); continue
            imgs = visible_images(pg, 120 if name == "desktop" else 100)
            stats["home_images"] += len(imgs)
            r, _ = image_issues(BASE + "/", f"Home screen ({name})", imgs, sess)
            rows += r
            pg.evaluate("document.querySelectorAll('*').forEach(e=>{const c=getComputedStyle(e).position; if(c==='fixed'||c==='sticky') e.style.position='static'})")
            pg.screenshot(path=f"{a.review_dir}/home_{name}.jpg", type="jpeg", quality=70, full_page=True)
            # banners: queue the real image file (element screenshots of carousel slides are unreliable)
            wide = [i for i in imgs if i["w"] >= (600 if name == "desktop" else 300)]
            for k, i in enumerate(wide[:12]):
                queue.append((BASE + "/", f"Home banner {k + 1} ({name}), shown {i['w']}x{i['h']}", "", i["src"], "home"))
            queue.append((BASE + "/", f"Home page full screenshot ({name})", f"{a.review_dir}/home_{name}.jpg", "", "home"))
            pg.close()

        # ---------- Listing pages: a rotating sample ----------
        urls = [l.strip() for l in open(a.lists)] if a.lists else []
        if not urls:
            try:
                xml = sess.get(BASE + "/sitemap_8.xml", timeout=60).text
                urls = [u for u in re.findall(r"<loc>([^<]+)</loc>", xml) if "/en-in/" in u and not re.search(r"\d{8,}", u)]
            except Exception:
                urls = []
        urls = sorted(set(urls))
        if urls:
            start = (today.toordinal() * a.plp_sample) % len(urls)
            sample = [urls[(start + k) % len(urls)] for k in range(min(a.plp_sample, len(urls)))]
            pg = b.new_page(viewport={"width": 1440, "height": 900})
            for u in sample:
                try:
                    pg.goto(u, timeout=60000, wait_until="domcontentloaded"); pg.wait_for_timeout(2500); scroll_all(pg)
                    imgs = [i for i in visible_images(pg, 100) if "/images/large/" in i["src"] or "tile" in i["src"] or "/dw/image" in i["src"]]
                    if not imgs:
                        continue
                    stats["plp_pages"] += 1; stats["plp_images"] += len(imgs)
                    r, _ = image_issues(u, "Listing page tiles", imgs, sess, limit_metrics=12)
                    rows += r
                    f = f"{a.review_dir}/plp_{uid(u)}.jpg"
                    pg.evaluate("document.querySelectorAll('*').forEach(e=>{const c=getComputedStyle(e).position; if(c==='fixed'||c==='sticky') e.style.position='static'})")
                    pg.screenshot(path=f, type="jpeg", quality=70, clip={"x": 0, "y": 0, "width": 1440, "height": 1800}, full_page=True)
                    queue.append((u, "Listing page product grid", f, "", "plp"))
                except Exception:
                    continue
            pg.close()
        b.close()

    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["url", "title", "issue_type", "evidence", "scope"]); w.writerows(rows)
    with open(os.path.join(a.review_dir, "image_review_queue.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["page_url", "what", "screenshot_file", "image_url", "page_type"]); w.writerows(queue)
    import json
    json.dump(stats, open(os.path.join(a.review_dir, "visual_stats.json"), "w"))
    print(f"{len(rows)} issue rows, {len(queue)} items queued for image reading")


if __name__ == "__main__":
    main()
