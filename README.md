# VMM catalogue QC crawler

Checks product pages on vishalmegamart.com for title, content, image and mandatory-field errors and writes one CSV row per issue (`url, title, issue_type, evidence`).

## Status
Tested on a 147-page stratified sample of the live site (sitemap lists ~21,200 English product pages, plus Hindi mirrors under `/hi-in/`). The product title comes from `.product-name` (there is no `<h1>`); structured data comes from the page's JSON-LD. Other checks are text-based, so spot-check new findings before acting on them.

Output columns: `url, title, issue_type, evidence, scope`. `scope` is `template` when an issue appears on >=90% of pages (fix it once in the page template) and `product` otherwise (fix per listing).

## Run locally
```
pip install -r requirements.txt
python vmm_qc_crawler.py --out vmm_qc_report.csv --delay 1.0 --limit 200
```
Use `--urls urls.txt` (one product URL per line) if the sitemap is unavailable. A `urls.txt` in the repo root is picked up automatically by the workflow.

## Run on GitHub
Actions tab -> "VMM catalogue QC crawl" -> Run workflow. Set `limit` (0 = all, applied per shard) and `delay`. The run is split into 4 parallel shards (each about 5,300 pages, roughly 3 hours at 1 req/s). Each shard attaches its CSV as `vmm-qc-report-1` ... `vmm-qc-report-4`, with an issue-type summary on the run page. Use `--lang hi-in` locally to check the Hindi pages.

Nightly: `.github/workflows/nightly.yml` runs Sun-Thu 20:00 UTC (01:30 IST Mon-Fri) on one fifth of the product pages plus all listing and offer pages; `publish-report.yml` then builds the report, the owner task list (`config/owners.csv`) and the benchmark on the `crawl-reports` branch.

## Before a full crawl
- Get internal sign-off and check robots.txt.
- Keep delay >= 1 second; start with a small limit.
- GitHub-hosted runners use shared IP ranges. If the site's firewall blocks them, run it from a company machine or a self-hosted runner instead.
- Public repo = public report history. Use a private repo.

## Checks (see `title_checks` and `check_page`)
Title: extra spaces, missing space inside a word, HTML entities, repeated words, non-standard units, glued number-words (3JAR), stray caps/full stops, mixed possessives, known typos, length, duplicates across SKUs.
Page: placeholder text, known typos, manufacturer / country of origin (checked on the page and on the first variants) and description missing, pack-of wording vs contents, title colour vs selected colour vs image colour, image pixelated/cropped/shabby (pre-screen), duplicate listings. Listing pages (vmm_qc_listings.py): products with no name, price or image, same category shown twice in banners. Removed by request: MRP, net-quantity, 0-review stars, unavailable-product, search and search-engine structured-data checks.

## Next steps
1. Run on 500 SKUs per category to set the baseline error rate.
2. Tune selectors and add category-specific rules (apparel attributes, food Legal Metrology).
3. Add listing-page checks for filter-value duplicates.

## Reports without downloading artifacts
When a crawl finishes, the **Publish crawl report** workflow merges the shard CSVs and commits them to the `crawl-reports` branch under `latest/` and `run-<id>/`: `summary.md`, `issues_by_type.csv`, `issues_by_department.csv`, `template_issues.csv`, `examples.csv`, plus gzipped `product_issues.csv.gz` and `all_issues.csv.gz`. To publish an older crawl, run that workflow by hand with the crawl's run ID. The branch lives in this repo, so keep the repo private.
