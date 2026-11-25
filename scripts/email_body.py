"""Builds the short report that goes into the daily email (GitHub issue body).

Usage: python scripts/email_body.py <out_dir> <sheet_url> [--benchmark]
Reads <out_dir>/stats.json, state/issues.csv.gz, state/baseline.json, daily_summary.md
"""
import csv, gzip, json, pathlib, re, sys, collections

out = pathlib.Path(sys.argv[1]); sheet = sys.argv[2]; bench = "--benchmark" in sys.argv
st = json.load(open(out / "stats.json")) if (out / "stats.json").exists() else {}
with gzip.open(out / "state" / "issues.csv.gz", "rt", encoding="utf-8") as fh:
    reg = list(csv.DictReader(fh))
open_ = [r for r in reg if r["status"] != "Fixed (verified)"]
is_img = lambda t: "image" in t.lower() or "alt text" in t.lower()
by = collections.Counter(r["issue_type"] for r in open_)
txt_total = sum(n for t, n in by.items() if not is_img(t)); img_total = sum(n for t, n in by.items() if is_img(t))
base = json.load(open(out / "state" / "baseline.json")) if (out / "state" / "baseline.json").exists() else None
summ = (out / "daily_summary.md").read_text(encoding="utf-8") if (out / "daily_summary.md").exists() else ""
m = re.search(r"New this run: (\d+); fixed and verified: (\d+); reopened: (\d+)", summ)
new, fixed, reo = m.groups() if m else ("?", "?", "?")
g = lambda k: f"{st.get(k, 0):,}"

L = []
if bench:
    L += ["**The full-site benchmark has finished.** Every later report is compared with these numbers.", ""]
L += ["## Pages crawled this run", "",
      "| | Pages |", "|---|---|",
      f"| Product pages, text checks | {g('product_pages')} |",
      f"| Product pages, image checks (main image measured) | {g('product_pages_image_checked')} |",
      f"| Listing, category and offer pages | {g('listing_pages')} |",
      f"| Home screen images measured (desktop + mobile) | {g('home_images')} |",
      f"| Listing pages opened in the browser for image checks | {g('plp_pages')} ({g('plp_images')} tile images) |",
      f"| Items queued for image reading today | {g('queued_for_reading')} |", "",
      "## Mistakes", "",
      "| | Open now |", "|---|---|",
      f"| **Total open mistakes (whole site, rolling)** | **{len(open_):,}** |",
      f"| Text mistakes | {txt_total:,} |", f"| Image mistakes | {img_total:,} |",
      f"| New this run | {new} |", f"| Fixed and verified this run | {fixed} |", f"| Reopened | {reo} |"]
if base and not bench:
    d = len(open_) - base["total_open"]
    L.append(f"| Change since the benchmark ({base['date']}: {base['total_open']:,}) | {'+' if d >= 0 else ''}{d:,} |")
L += ["", "## Top 8 checks by open mistakes", "", "| Check | Type | Open |", "|---|---|---|"]
for t, n in by.most_common(8):
    L.append(f"| {t} | {'Image' if is_img(t) else 'Text'} | {n:,} |")
L += ["", f"**Detailed view and tasks by owner:** {sheet}",
      "", "_Image counts are pre-screen measurements; the image-reading results appear in the sheet's 'Image review' tab at 8:07 am._"]
print("\n".join(L))
