import csv, io, json, os, re, sys, time
import requests
from bs4 import BeautifulSoup
from PIL import Image
H = {"User-Agent": "Mozilla/5.0 (VMM-QC)"}
os.makedirs("out", exist_ok=True)
res = []
for line in open("candidates.txt"):
    if not line.strip():
        continue
    tag, url = line.rstrip("\n").split("\t")
    code = url.rstrip("/").split("/")[-1].replace(".html", "")
    try:
        raw = requests.get(url, headers=H, timeout=40).text
    except Exception as e:
        print("ERR", url, e); continue
    s = BeautifulSoup(raw, "lxml")
    title = (s.title.string or "").split("|")[0].strip() if s.title else ""
    imgs, seen = [], set()
    for i in s.select("img.d-block"):
        alt = i.get("alt") or ""
        src = i.get("src") or i.get("data-src") or ""
        if alt.endswith(", large") and src and src.split("?")[0] not in seen:
            seen.add(src.split("?")[0]); imgs.append(src)
    specs = {}
    for td in s.select("td.value"):
        lab = td.find_previous_sibling("td")
        if lab: specs[lab.get_text(" ", strip=True).rstrip(":")] = td.get_text(" ", strip=True)[:60]
    d = s.select_one(".description-and-detail, [class*=description]")
    rec = dict(tag=tag, url=url, code=code, title=title, n_images=len(imgs), spec_labels=list(specs), spec_count=len(specs), desc_len=len(d.get_text(" ", strip=True)) if d else 0)
    for k, src in enumerate(imgs[:4]):
        try:
            b = requests.get(src, headers=H, timeout=40).content
            im = Image.open(io.BytesIO(b)).convert("RGB")
            if k == 0:
                rec["size"] = im.size
                g = im.convert("L").resize((100, 100))
                px = list(g.getdata())
                rec["near_white_frac"] = round(sum(p > 235 for p in px) / len(px), 3)
                rec["bright_nonbg_frac"] = round(sum(215 < p <= 235 for p in px) / len(px), 3)
                ys = [i for i, p in enumerate(px) if p < 215]
                if ys:
                    xs = [i % 100 for i in ys]; yy = [i // 100 for i in ys]
                    rec["bbox_pct"] = [min(xs), min(yy), max(xs), max(yy)]
                    rec["occupancy"] = round((max(xs) - min(xs) + 1) * (max(yy) - min(yy) + 1) / 10000, 2)
                else:
                    rec["occupancy"] = 0
            im.thumbnail((360, 360)); im.save(f"out/{code}_{k+1}.jpg", quality=80)
        except Exception as e:
            rec.setdefault("img_err", []).append(str(e)[:80])
        time.sleep(0.5)
    res.append(rec); print("REC", json.dumps(rec)); time.sleep(1)
json.dump(res, open("out/results.json", "w"))
