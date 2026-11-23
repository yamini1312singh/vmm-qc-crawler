# VMM catalogue QC crawler

Checks product pages on vishalmegamart.com for title, content, image and mandatory-field errors and writes one CSV row per issue (`url, title, issue_type, evidence`).

## Status
First version. The title rules were tested on known bad titles. The page-level checks use text matching and have **not** been tested against live HTML, so tune them on a few real pages first.

## Run locally
```
pip install -r requirements.txt
python vmm_qc_crawler.py --out vmm_qc_report.csv --delay 1.0 --limit 200
```
Use `--urls urls.txt` (one product URL per line) if the sitemap is unavailable. A `urls.txt` in the repo root is picked up automatically by the workflow.

## Run on GitHub
Actions tab -> "VMM catalogue QC crawl" -> Run workflow. Set `limit` (0 = all) and `delay`. The CSV is attached to the run as the `vmm-qc-report` artifact, and an issue-type summary appears on the run page.

The weekly schedule in `.github/workflows/crawl.yml` is commented out. Enable it only after the crawl is approved internally.

## Before a full crawl
- Get internal sign-off and check robots.txt.
- Keep delay >= 1 second; start with a small limit.
- GitHub-hosted runners use shared IP ranges. If the site's firewall blocks them, run it from a company machine or a self-hosted runner instead.
- Public repo = public report history. Use a private repo.

## Checks (see `title_checks` and `check_page`)
Title: extra spaces, missing space inside a word, HTML entities, repeated words, non-standard units, glued number-words (3JAR), stray caps/full stops, mixed possessives, known typos, length, duplicates across SKUs.
Page: placeholder text, known typos, MRP / net quantity / manufacturer / country of origin / description missing, rating with 0 reviews, malformed image alt text, title colour vs image alt, duplicated breadcrumbs.

## Next steps
1. Run on 500 SKUs per category to set the baseline error rate.
2. Tune selectors and add category-specific rules (apparel attributes, food Legal Metrology).
3. Add listing-page checks for filter-value duplicates.
