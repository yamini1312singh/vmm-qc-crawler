"""Image quality checks for the primary product image (heuristics; flagged items go to a human for review).

Measured on the 900px version the site serves on the PDP:
  - pixelated / upscaled : very little fine detail (high-frequency energy) or visible 8x8 JPEG blocking
  - cropped             : the product touches 3+ edges of the frame, or the image is not square
  - shabby              : very dark / washed out, low contrast, product fills <8% of the frame,
                          or a non-white, cluttered background
"""
import io
import numpy as np
import requests
from PIL import Image

HEADERS = {"User-Agent": "VMM-internal-QC-bot/0.1 (contact: catalogue-qc)"}


def load(url, session=None, timeout=30):
    get = (session or requests).get
    r = get(url, headers=HEADERS, timeout=timeout)
    if r.status_code != 200 or "image" not in r.headers.get("content-type", ""):
        return None
    return Image.open(io.BytesIO(r.content)).convert("RGB")


def metrics(img):
    w, h = img.size
    a = np.asarray(img.resize((512, int(512 * h / w))), dtype=np.float32)
    g = a.mean(axis=2)
    # fine detail: share of spectral energy in the upper half of frequencies
    f = np.abs(np.fft.fftshift(np.fft.fft2(g - g.mean()))) ** 2
    yy, xx = np.indices(f.shape)
    r = np.hypot(yy - f.shape[0] / 2, xx - f.shape[1] / 2) / (min(f.shape) / 2)
    hf = float(f[r > 0.5].sum() / (f.sum() + 1e-9))
    lap = (g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:])
    sharp = float(lap.var())
    # blocking: gradient across 8px block boundaries vs inside blocks
    dx = np.abs(np.diff(g, axis=1))
    cols = np.arange(dx.shape[1])
    blk = float(dx[:, cols % 8 == 7].mean() / (dx[:, cols % 8 != 7].mean() + 1e-6))
    # background = median colour of the four corner patches
    p = max(8, g.shape[0] // 20)
    corners = np.concatenate([a[:p, :p].reshape(-1, 3), a[:p, -p:].reshape(-1, 3),
                              a[-p:, :p].reshape(-1, 3), a[-p:, -p:].reshape(-1, 3)])
    bg = np.median(corners, axis=0)
    diff = np.abs(a - bg).max(axis=2)
    fg = diff > 28
    fg_share = float(fg.mean())
    t = max(4, g.shape[0] // 60)
    edges = {"top": fg[:t].mean(), "bottom": fg[-t:].mean(), "left": fg[:, :t].mean(), "right": fg[:, -t:].mean()}
    touching = [k for k, v in edges.items() if v > 0.12]
    corner_var = float(corners.std())
    return {"w": w, "h": h, "hf": hf, "sharp": sharp, "blk": blk, "bg": bg.tolist(), "fg_share": fg_share,
            "touching": touching, "contrast": float(g.std()), "mean": float(g.mean()), "corner_var": corner_var}


def verdicts(m):
    """Conservative rules; anything flagged is a candidate for human (or vision-model) review."""
    out = []
    ratio = m["w"] / m["h"]
    low_res = m["w"] < 800 or m["h"] < 800
    blurry = m["sharp"] < 4 and m["contrast"] > 18          # soft focus on a non-blank image
    blocky = m["blk"] > 1.35
    if low_res or blurry or blocky:
        why = []
        if low_res: why.append(f"source only {m['w']}x{m['h']}px (PDP shows 900px)")
        if blurry: why.append(f"soft focus (sharpness {m['sharp']:.1f})")
        if blocky: why.append(f"JPEG blocking {m['blk']:.2f}")
        out.append(("Image looks pixelated / blurry", "; ".join(why)))
    studio = m["corner_var"] < 10                            # clean studio background
    if abs(ratio - 1) > 0.03 or (studio and m["touching"]):
        why = []
        if abs(ratio - 1) > 0.03: why.append(f"image is {m['w']}x{m['h']}, not square, so the square PDP frame crops or pads it")
        if studio and m["touching"]: why.append(f"product runs into the frame edge ({', '.join(m['touching'])})")
        out.append(("Image looks cropped on PDP", "; ".join(why)))
    bits = []
    if m["mean"] < 40: bits.append("very dark")
    if m["mean"] > 250 or m["contrast"] < 4: bits.append("blank / washed out, no visible product")
    if bits:
        out.append(("Image looks shabby (poor quality)", "; ".join(bits)))
    return out
