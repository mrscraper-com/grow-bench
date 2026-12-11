# GROW-Bench test set: OTA and e-commerce URLs

The [benchmark CSV](ota-ecommerce-benchmark.csv) contains 5,000 public OTA and e-commerce page URLs across 472 website hosts. Each row gives a URL's region and category and, for 2,803 URLs, five reference keywords that measure whether a scraper returned the whole page. The URLs were compiled on November 27, 2026.

## Region and category distribution

The sample contains 2,500 OTA rows and 2,500 E-commerce rows. Each region contributes 714 or 715 rows.

| Region | OTA | E-commerce | Total |
| --- | ---: | ---: | ---: |
| North America | 358 | 357 | 715 |
| South East Asia | 357 | 358 | 715 |
| MENA | 357 | 357 | 714 |
| Europe | 357 | 357 | 714 |
| East Asia | 357 | 357 | 714 |
| South America | 357 | 357 | 714 |
| Oceania | 357 | 357 | 714 |
| **Total** | **2,500** | **2,500** | **5,000** |

## Subcategory distribution by region

Shares use the 2,500 rows in the corresponding category as the denominator. Regional and category counts are balanced by design. Subcategory counts reflect the pages available for collection and vary by region.

### OTA

| Subcategory | North America | SE Asia | MENA | Europe | East Asia | South America | Oceania | Total | Category share |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| tour package | 62 | 84 | 105 | 98 | 126 | 147 | 34 | 656 | 26.24% |
| flight | 69 | 53 | 34 | 28 | 29 | 61 | 83 | 357 | 14.28% |
| experience | 49 | 22 | 85 | 36 | 55 | 45 | 49 | 341 | 13.64% |
| hotel | 67 | 40 | 73 | 59 | 84 | 7 | 9 | 339 | 13.56% |
| cruises | 92 | 36 | 3 | 60 | 26 | 34 | 67 | 318 | 12.72% |
| car rental | 14 | 20 | 55 | 59 | 31 | 15 | 113 | 307 | 12.28% |
| ground transport | 0 | 100 | 0 | 14 | 6 | 45 | 0 | 165 | 6.60% |
| multi-service | 5 | 2 | 2 | 3 | 0 | 3 | 2 | 17 | 0.68% |

### E-commerce

| Subcategory | North America | SE Asia | MENA | Europe | East Asia | South America | Oceania | Total | Category share |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| clothing | 143 | 84 | 69 | 105 | 24 | 55 | 102 | 582 | 23.28% |
| electronics | 22 | 73 | 91 | 79 | 79 | 68 | 56 | 468 | 18.72% |
| beauty & personal care | 67 | 54 | 60 | 61 | 75 | 38 | 32 | 387 | 15.48% |
| foods | 37 | 30 | 85 | 22 | 118 | 56 | 16 | 364 | 14.56% |
| home & living | 16 | 75 | 12 | 55 | 22 | 22 | 84 | 286 | 11.44% |
| sports & outdoors | 52 | 4 | 14 | 20 | 19 | 55 | 51 | 215 | 8.60% |
| marketplace | 20 | 38 | 24 | 14 | 20 | 44 | 15 | 175 | 7.00% |
| books & media | 0 | 0 | 2 | 1 | 0 | 17 | 1 | 21 | 0.84% |
| automotive | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 2 | 0.08% |

Tour packages make up 26.24% of OTA rows, and clothing makes up 23.28% of E-commerce rows. Some region and subcategory combinations have very few examples. Those combinations support only limited comparisons.

## CSV schema

| Column | Description |
| --- | --- |
| `id` | Sequential integer from 1 to 5,000. |
| `url` | Public source page URL. |
| `keywords` | JSON array of 5 reference keywords, or `[]`; see [Keywords](#keywords). |
| `page_type` | `detail` or `listing`, as the keyword model saw the page; empty when no API returned a real page. |
| `region` | Website market, based on the storefront, URL locale, or operator’s home market. A travel destination may be in a different region. |
| `category` | `OTA` or `E-commerce`. OTA includes online travel agencies, booking platforms, and comparison sites. |
| `sub category` | Page or storefront vertical. `multi-service` covers general travel pages, and `marketplace` covers general retail pages. |

## Collection and interpretation

- The collection sampled public product, listing, and booking pages from global and regional operators. Several URLs can come from the same website. Host counts combine the `www` and bare forms of a hostname.
- The CSV uses UTF-8 and standard CSV quoting. Validation found 5,000 unique URLs and zero empty fields besides `page_type` for the 285 URLs without a real page.
- Page text, prices, availability, and access can change after collection. The keywords reflect the pages the APIs returned on 10 December 2026.
- Until 11 December 2026 each row also had `truth_text`, a reference excerpt collected with the URLs. The keywords replaced it.

## Keywords

Five reference keywords per URL, built from the pages the scraping APIs returned, measure whether an API returned the
whole page. `stats/make_keywords.py` builds them and `stats/keyword_scores.py` scores each API against them into
`stats/raw/keywords*.csv`; `select` writes the `keywords` and `page_type` columns.

The current set comes from a rerun on 10 December 2026 of the same 5,000 URLs: Apify, Bright Data, Decodo, Firecrawl,
Oxylabs and Zyte API with their defaults, and MrScraper with `browserRendering=true` (its default run isn't a source).
Claude Haiku 5.5 checked every page; GPT-6.1 Sol (medium effort) picked keywords for the 4,715 URLs with a real page.
2,803 URLs have 5 keywords (1,592 OTA, 1,211 E-commerce; 1,787 detail and 1,016 listing pages); 2,675 of them are
scored, the rest having a keyword on fewer than 2 APIs' pages. MrScraper's default run is scored on the same keywords and
URLs with `keyword_scores.py --also`, which scores a run without making it a keyword source.

- `extract RUNS_DIR WORK` reads each API's first answer from a folder with one run per API, keeps each page's text,
  `<h1>` and `<title>`, and writes anonymized page-check requests: a model labels each page real, block, error, empty,
  another language's version or a different page. Only real pages contribute.
- `merge WORK` names each page from its headings: the `<h1>` found on the most real pages, else the part of the
  `<title>` (site name split off, never split inside parentheses) that the page also shows as text, minus `【…】` shop
  tags at either end; never a price, count or unfilled `{{template}}`. It then creates keyword requests with equal
  character budgets per source, sampling text blocks when needed. Content hashes determine source order, not API
  names or HTML length. Duplicate blocks are shown once.
- Send these requests to a model using `PICK_SYSTEM` and `PICK_SCHEMA` in the script. Each proposed keyword must cite
  its exact source line and classify its content. Store responses in `WORK/pick-answers.jsonl`. The model's own
  page name is used only when a page has no usable heading.
- `select WORK` checks the citations, drops anything the model labels generic UI, navigation, promotion,
  visitor-selected location, user content, joined list entries, volatile or unrelated, and keeps the name plus four
  keywords or none. Up to three individual listing items, and at most one keyword that a quarter or more of the
  website's other URLs also show. One real source suffices for each keyword.
- Every API is scored against the same frozen keywords, with no per-API exclusions or thresholds. A keyword counts
  when it is in a page's visible text or anywhere in its HTML, scripts included (what a parser can read). A URL is
  scored only when every keyword is on at least 2 APIs' pages, so one API's own variant of a page (its region, a
  personalized session) can't set the reference. Visible-text-only rates are reported too.

Regenerate pick requests and answers after changing the merge or selection contract; old line citations are invalid.
Equal input budgets and anonymization remove explicit source preferences, not all sampling or model bias. Semantic
labels need review; these five phrases measure reference coverage, not the accuracy or completeness of every field on
the page.
