# GROW-Bench

![MrScraper](./assets/mrscraper.jpeg)

**Global Retail and OTA Web Fetch Benchmark:** 5,000 travel and shopping pages from 7 regions, sent to 8 scraping APIs.
Same pages, same rules, every attempt published.

We sent the same 5,000 public travel (OTA) and shopping pages, from 472 websites in 7 regions, to 8 scraping APIs in
December 2026 and recorded every attempt. This repo has everything behind the published numbers: the test set, the runner
with one add-on per API, our run records, and the script that computes the stats from them. Use it to check our numbers or
to run the benchmark yourself.

The stats as CSV, overall and by region and category: [`stats/raw/`](stats/raw/)

## Results

| API | Success rate | Median latency | p95 latency |
|---|---:|---:|---:|
| **MrScraper** | **99.76%** | 7.1 s | 24.4 s |
| Firecrawl | 98.70% | 7.2 s | 17.1 s |
| Zyte API | 97.64% | 6.4 s | 43.0 s |
| Bright Data | 95.58% | 8.2 s | 24.9 s |
| Decodo | 94.44% | 7.7 s | 36.3 s |
| Browserbase | 93.76% | 5.1 s | 21.9 s |
| Oxylabs | 93.74% | 6.4 s | 16.4 s |
| Apify | 85.80% | 8.6 s | 38.6 s |

- **Success rate:** the share of the 5,000 URLs whose first answer was the page, with HTTP 2xx. Requests that got no
  answer at all (a network error on our side, or an API-wide outage) don't count, for every API. What the pages held is
  scored [below](#page-content), on a later run.
- **Median and p95 latency:** seconds to a successful answer, measured from our server.

## Page content

A 2xx answer can still be a block page, an empty shell or a page cut short. On 10 December 2026 we sent the same 5,000
URLs again, with the same settings, to 7 of the APIs (Browserbase wasn't rerun), and to MrScraper twice: with its
defaults and with `browserRendering=true`. From what came back we built 5 reference keywords per URL: the page's name
from its headings and four phrases of its own content, picked by a model from the anonymized pages of the six other APIs
and of MrScraper with browser rendering. A page is **complete** when all 5 are in its visible text or anywhere in its
HTML, scripts included. A URL counts only when each keyword was on at least 2 APIs' pages, so one API's own variant of a
page can't set the reference: 2,675 URLs. The [dataset README](ota-ecommerce-benchmark.README.md#keywords) has the
details.

| API | Complete page | Visible text only |
|---|---:|---:|
| **MrScraper, browser rendering** | **96.68%** | **94.58%** |
| Firecrawl | 95.88% | 94.32% |
| MrScraper, default settings | 91.86% | 86.72% |
| Bright Data | 90.51% | 85.56% |
| Zyte API | 88.93% | 84.06% |
| Decodo | 87.99% | 83.09% |
| Oxylabs | 86.45% | 81.97% |
| Apify | 80.74% | 76.51% |

With `browserRendering=true`, **MrScraper returned the complete page most often**: 0.80 points ahead of Firecrawl (95%
interval 0.07 to 1.54), mostly from fewer failed and empty answers. With its default settings it was third. Browser
rendering takes longer: on 10 December MrScraper's median was 14.6 s with it and 4.7 s without (Firecrawl 5.6 s).

- The rates keep the dataset's mix: each sub category weighs what it does among the 5,000 URLs, so OTA and e-commerce
  count half each; a failed answer has none of the keywords.
- We settled both scoring rules (scripts count, at least 2 APIs) on a 1,000-URL sample of these runs. The visible-text
  column, and each API's hits in [`stats/raw/keywords-per-url.csv`](stats/raw/keywords-per-url.csv), let you check
  either reading.
- Firecrawl ran out of credits during the rerun. Its 852 refused requests (HTTP 402 and 429 from its billing) were
  dropped and those URLs sent again once credits were added.

[`stats/raw/keywords.csv`](stats/raw/keywords.csv) has the unweighted rates and the intervals; `keywords-by-category.csv`
and `keywords-by-region.csv` break them down.

## URL distribution

5,000 URLs from 472 websites, compiled on 27 November 2026: 2,500 travel (OTA) and 2,500 e-commerce pages, 714 or 715 per
region.

| Region | OTA | E-commerce | Total |
|---|---:|---:|---:|
| North America | 358 | 357 | 715 |
| South America | 357 | 357 | 714 |
| Europe | 357 | 357 | 714 |
| MENA | 357 | 357 | 714 |
| East Asia | 357 | 357 | 714 |
| South East Asia | 357 | 358 | 715 |
| Oceania | 357 | 357 | 714 |
| **Total** | **2,500** | **2,500** | **5,000** |

| OTA | URLs | E-commerce | URLs |
|---|---:|---|---:|
| tour package | 656 | clothing | 582 |
| flight | 357 | electronics | 468 |
| experience | 341 | beauty & personal care | 387 |
| hotel | 339 | foods | 364 |
| cruises | 318 | home & living | 286 |
| car rental | 307 | sports & outdoors | 215 |
| ground transport | 165 | marketplace | 175 |
| multi-service | 17 | books & media | 21 |
| | | automotive | 2 |

The [dataset README](ota-ecommerce-benchmark.README.md) breaks the sub categories down by region.

## What's here

| Path | What it is |
|---|---|
| `ota-ecommerce-benchmark.csv` | The test set: 5,000 URLs, each with a region and category, and 5 reference keywords for 2,803 of them ([about it](ota-ecommerce-benchmark.README.md)) |
| `countries.csv` | The 3 sites whose pages we requested from their own country (37 URLs); every other URL used each API's default location |
| `scrape_html.py` | The runner: sends every URL to one API and saves each attempt |
| `providers/` | One add-on per API: the endpoint we call, the settings we send, and how its answer is read |
| `results/runs/` | Our 8 runs of 1 December: their settings and exact commands (`run.json`) and every attempt (`results.jsonl`) |
| `results/runs-20261210/` | The 10 December rerun the page content is scored on: `default/` (7 APIs, MrScraper included) and `render/` (MrScraper with `browserRendering=true`) |
| `stats/` | `make_stats.py` computes the stats from a folder of runs; `raw/` holds ours as CSV. `make_keywords.py` and `keyword_scores.py` build and score the page-content keywords ([dataset README](ota-ecommerce-benchmark.README.md#keywords)) |
| `app/` | A local viewer for runs |
| `test_scrape_html.py` | Tests, no network needed: `python3 test_scrape_html.py` |

## Check our numbers

```sh
python3 stats/make_stats.py
```

This recomputes every number from `results/runs/` and rewrites `stats/raw/`; `git diff stats/raw` stays empty.
`python3 stats/make_stats.py results/runs-20261210/default` gives the 10 December success rates and latencies (it rewrites
`stats/raw/` too). The page-content CSVs come from `stats/keyword_scores.py`, which needs the saved pages.

To browse the runs attempt by attempt, run `python3 app/server.py --runs-dir results/runs` and open http://127.0.0.1:8090.
The pages themselves aren't published (they're the websites' content), so page previews are empty.

## Run it yourself

You need Python 3.9 or newer (standard library only) and `curl` for the Decodo add-on.

1. Copy `.env.example` to `.env`, then fill in the keys for the APIs you'll run.
2. Run each API (`-c` is the number of requests at once: 10, or the plan's limit if lower):

   ```sh
   python3 scrape_html.py ota-ecommerce-benchmark.csv --provider mrscraper   -c 10 --countries countries.csv
   python3 scrape_html.py ota-ecommerce-benchmark.csv --provider firecrawl   -c 5  --countries countries.csv
   python3 scrape_html.py ota-ecommerce-benchmark.csv --provider zyte        -c 10 --countries countries.csv
   python3 scrape_html.py ota-ecommerce-benchmark.csv --provider brightdata  -c 10 --countries countries.csv
   python3 scrape_html.py ota-ecommerce-benchmark.csv --provider decodo      -c 10 --countries countries.csv
   python3 scrape_html.py ota-ecommerce-benchmark.csv --provider browserbase -c 5  --countries countries.csv
   python3 scrape_html.py ota-ecommerce-benchmark.csv --provider oxylabs     -c 10 --countries countries.csv
   python3 scrape_html.py ota-ecommerce-benchmark.csv --provider apify       -c 4  --countries countries.csv --stop-on "monthly usage"
   ```

   Each run is saved to `runs/<UTC time>-<provider>/`: `run.json`, `results.jsonl`, and `pages/` with every response body.
   If some requests got no answer at all (a network error on your side, or the API was down), rerun the run's
   `failed.csv` into it with the same `-c`:
   `python3 scrape_html.py runs/<run>/failed.csv --provider <api> -c <n> --into runs/<run>`. The success rate uses each
   URL's first answer, so only those requests change.
3. Compute your table: `python3 stats/make_stats.py runs`. It writes `stats/raw/`, so `git diff stats/raw` shows how
   your run differs from ours. The folder must hold one run per API.

Expect different numbers. Pages change and disappear, the APIs change, and results depend on where you run from.

Options worth knowing (`python3 scrape_html.py --help` lists them all):

- `--into runs/<run>` adds a pass to an earlier run, for example its `failed.csv`, or the URLs a stopped run never reached.
  Attempts continue that run's numbering, and its summary covers every pass.
- `--stop-on TEXT` stops the run at the first failure whose message contains TEXT, without recording it. With Apify,
  `"monthly usage"` stops it when the account's usage runs out. `APIFY_API_KEY` may also list several keys, comma-separated,
  each used until its usage runs out.
- `BRIGHTDATA_PROXY` sends the Bright Data calls through a proxy of yours, in case Bright Data refuses your IP address.
  `-p async=true` submits each page and polls for the result instead, if that proxy cuts connections that stay idle.
- `-p NAME=VALUE` adds a field to the API request, for example `-p browserHtml=true` for Zyte.

To add an API, write `providers/<name>.py` with `NAME`, `KEYS` (the `.env` variables it needs) and
`fetch(url, country, params, timeout)`, which returns `(status, body, details)`. Return status 599 for a failure the API
reports inside a 2xx answer.

## Citation

If you use GROW-Bench in your work, please cite:

```bibtex
@misc{growbench2026,
  author = {{MrScraper}},
  title  = {{GROW-Bench}: Global Retail and {OTA} Web Fetch Benchmark},
  year   = {2026},
  url    = {https://github.com/mrscraper-com/grow-bench}
}
```

## License

The code is under the MIT license (see `LICENSE`). The URLs, keywords and page titles belong to the websites they come
from.
