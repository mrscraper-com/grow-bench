"""Whether each API's page held all 5 reference keywords, as CSVs in stats/raw/keywords*.csv, from the pages the runs saved.

    python3 stats/keyword_scores.py RUNS_DIR [-j JOBS] [--also RUNS_DIR]

RUNS_DIR holds one run per API with its pages/ folder (scrape_html.py saves them; ours aren't published, they're the
websites' content). Every score uses each URL's first answer, the one make_stats.py counts; a first answer that isn't
2xx, or has no body, has none of the keywords. --also scores more runs on the same URLs and keywords without counting
them as keyword sources; when two runs share an API, each name gets its run's params (or "default").

Keywords: the dataset's `keywords` column, 5 per URL or none, each from the page of at least one API, picked by
stats/make_keywords.py (see the dataset README).

Page text: the text outside <script>, <style>, <noscript>, <template> (bar declarative shadow roots, which render),
<svg> and <title>, read as UTF-8 when the bytes are valid UTF-8 and else in the first charset a <meta> declares anywhere
in the page (as browsers read it: Shift_JIS as cp932, GBK as GB18030…); entities decoded, NFKC-normalized, casefolded,
with all whitespace removed. A keyword is found when it's a substring of it, normalized the same way.

complete: the page has all 5 keywords, each in its visible text or anywhere in its HTML, scripts and attributes included
(the JSON a page ships to render itself), entities decoded and normalized the same way: what a parser of the page can
read. A URL is left out when some keyword is on fewer than 2 APIs' pages (one API's own variant of a page, from its region
or a personalized session, isn't the page), and when it has no keywords. complete_visible counts the visible text only.

The rate is weighted so the URLs left keep the dataset's mix: each sub category weighs what it does among the 5,000 URLs,
within its category, and OTA and E-commerce weigh half each. A sub category with fewer than 30 URLs left gives its weight
to the rest of its category. gap_to_leader is the API's rate minus the top API's, with a 95% interval from 1,000
resamples of the URLs within each sub category (fixed seed). "all_ok" keeps the URLs every API got a page for."""

import argparse, collections, csv, gzip, html, json, multiprocessing, os, random, re, sys, unicodedata
from html.parser import HTMLParser

from make_stats import HERE, first_answer, load_runs

SKIP = {"script", "style", "noscript", "template", "svg", "title"}
INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\xad"))
CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([\w.:-]+)""", re.I)
SUPERSETS = {"shift_jis": "cp932", "shift-jis": "cp932", "sjis": "cp932", "x-sjis": "cp932", "windows-31j": "cp932",
             "gb2312": "gb18030", "gbk": "gb18030", "euc-kr": "cp949", "iso-8859-1": "cp1252", "latin1": "cp1252",
             "us-ascii": "cp1252"}
MIN_URLS = 30  # fewer URLs left in a sub category: it gives its weight to the rest of its category
MIN_APIS = 2  # pages a keyword must be on for its URL to count


def norm(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().translate(INVISIBLE).split())


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open, self.parts = [], []  # the skipped elements we're in, as (tag, whether it hides its text)

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            shadow = tag == "template" and any(k in ("shadowrootmode", "shadowroot") for k, _ in attrs)
            self.open.append((tag, not shadow))

    def handle_endtag(self, tag):
        for i in range(len(self.open) - 1, -1, -1):
            if self.open[i][0] == tag:
                del self.open[i:]
                break

    def handle_data(self, data):
        if not any(hides for _, hides in self.open):
            self.parts.append(norm(data))


def decode(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        m = CHARSET.search(raw)
        name = m[1].decode("ascii").lower() if m else "utf-8"
        try:
            return raw.decode(SUPERSETS.get(name, name), "replace")
        except LookupError:
            return raw.decode("utf-8", "replace")


def page_text(raw):
    """A page's visible text, normalized."""
    parser = _Text()
    parser.feed(decode(raw))
    parser.close()
    return "".join(parser.parts)


def check_keywords(keywords):
    """Why the keywords don't follow the dataset's rules, or None."""
    return None if len(keywords) in (0, 5) else f"{len(keywords)} keywords, not 5"


def raw_text(raw):
    """A whole page, scripts and attributes included, entities decoded, normalized."""
    # shortcut: JSON escapes (\u0027, \/) stay as they are, so this undercounts; decode them if it matters
    return norm(html.unescape(decode(raw)))


def found(keywords, paths):
    """({api: [keyword in its visible text, …]}, {api: [keyword anywhere in its HTML, …]}) for {api: page path or None}."""
    seen, anywhere = {}, {}
    for api, path in paths.items():
        if path is None:
            seen[api] = anywhere[api] = [False] * len(keywords)
            continue
        with gzip.open(path) as f:
            raw = f.read()
        text, full = page_text(raw), raw_text(raw)
        seen[api] = [norm(k) in text for k in keywords]
        anywhere[api] = [norm(k) in full for k in keywords]
    return seen, anywhere


def combined(seen, anywhere):
    """{api: [keyword in its visible text or anywhere in its HTML, …]}."""
    return {a: [s or h for s, h in zip(seen[a], anywhere[a])] for a in seen}


def confirmed(hits):
    """Whether every keyword is on MIN_APIS or more APIs' pages, for {api: [keyword found, …]}."""
    return all(sum(found) >= MIN_APIS for found in zip(*hits.values()))


def run_names(runs):
    """API names for these run.json dicts; a name two runs share gets each run's params, or "default"."""
    count = collections.Counter(r["provider_name"] for r in runs)
    out = [r["provider_name"] if count[r["provider_name"]] == 1 else
           f"{r['provider_name']} ({', '.join(f'{k}={v}' for k, v in r['params'].items()) or 'default'})" for r in runs]
    if len(set(out)) < len(out):
        sys.exit("two runs of the same API with the same settings: score them separately")
    return out


def _found(item):
    return item[0], found(*item[1:])


def weights(urls, dataset):
    """{(category, sub category): weight} for the sub categories with MIN_URLS of `urls` or more; they sum to 1."""
    full = collections.Counter((r["category"], r["sub category"]) for r in dataset.values())
    left = collections.Counter((dataset[u]["category"], dataset[u]["sub category"]) for u in urls)
    kept = {s for s, n in left.items() if n >= MIN_URLS}
    cats = collections.Counter(c for c, _ in full.elements())
    total = sum(cats.values())
    return {s: cats[s[0]] / total * full[s] / sum(full[t] for t in kept if t[0] == s[0]) for s in kept}


def rate(groups, w):
    """Weighted mean of {sub category: [value, …]} over the weighted sub categories present."""
    on = {s: g for s, g in groups.items() if s in w and g}
    return sum(w[s] * sum(g) / len(g) for s, g in on.items()) / sum(w[s] for s in on) if on else None


def by_stratum(values, stratum):
    """{url: value} as {sub category: [value, …]}."""
    groups = collections.defaultdict(list)
    for url, v in values.items():
        groups[stratum[url]].append(v)
    return groups


def percent(x):
    return None if x is None else round(100 * x, 2)


def main(runs_dir, jobs, also=None):
    with open(os.path.join(HERE, "..", "ota-ecommerce-benchmark.csv"), newline="", encoding="utf-8-sig") as f:
        dataset = {row["url"]: row for row in csv.DictReader(f)}
    if "keywords" not in next(iter(dataset.values())):
        sys.exit("the dataset has no keywords column: build it with stats/make_keywords.py (see the dataset README)")
    keywords = {url: json.loads(row["keywords"]) for url, row in dataset.items()}
    bad = {dataset[u]["id"]: why for u, k in keywords.items() if (why := check_keywords(k))}
    if bad:
        sys.exit(f"keywords break the rules: {bad}")
    runs = [(d, run, tries, True) for d, run, tries in load_runs(runs_dir)]
    runs += [(d, run, tries, False) for d, run, tries in (load_runs(also) if also else [])]
    paths, sources = collections.defaultdict(dict), set()
    for (d, run, tries, source), name in zip(runs, run_names([r[1] for r in runs])):
        if source:
            sources.add(name)
        for url, t in tries.items():
            first = first_answer(t)
            path = os.path.join(d, first["page"]) if first["ok"] and first.get("page") else None
            if path and not os.path.isfile(path):
                sys.exit(f"{path} is missing: keyword scores need each run's pages/ folder")
            paths[url][name] = path
    apis = sorted({api for p in paths.values() for api in p})
    work = [(u, keywords[u], {a: paths[u].get(a) for a in apis}) for u in dataset if keywords[u]]
    with multiprocessing.Pool(jobs) as pool:
        res = dict(pool.imap_unordered(_found, work, chunksize=16))
    visible = {u: r[0] for u, r in res.items()}
    hits = {u: combined(*r) for u, r in res.items()}
    stale = {u for u, h in hits.items() if not confirmed({a: h[a] for a in sources})}
    scored = [u for u in hits if u not in stale]
    stratum = {u: (dataset[u]["category"], dataset[u]["sub category"]) for u in scored}
    w = weights(scored, dataset)
    all_ok = {u for u in scored if all(paths[u].get(a) for a in apis)}
    complete = {a: {u: int(all(hits[u][a])) for u in scored} for a in apis}
    complete_visible = {a: {u: int(all(visible[u][a])) for u in scored} for a in apis}

    rates = {a: rate(by_stratum(complete[a], stratum), w) for a in apis}
    order = sorted(apis, key=lambda a: -rates[a])
    leader, rng, totals = order[0], random.Random(0), []
    for a in order:
        gaps = by_stratum({u: complete[a][u] - complete[leader][u] for u in scored}, stratum)
        boots = sorted(rate({s: rng.choices(g, k=len(g)) for s, g in gaps.items()}, w)
                       for _ in range(1000)) if a != leader else None
        totals.append({"provider": a, "urls": len(scored), "complete": percent(rates[a]),
                       "complete_unweighted": percent(sum(complete[a].values()) / len(scored)),
                       "none_found": percent(sum(not any(hits[u][a]) for u in scored) / len(scored)),
                       "keywords_found": percent(sum(sum(hits[u][a]) for u in scored) / len(scored) / 5),
                       "complete_visible": percent(rate(by_stratum(complete_visible[a], stratum), w)),
                       "keywords_found_visible": percent(sum(sum(visible[u][a]) for u in scored) / len(scored) / 5),
                       "all_ok_urls": len(all_ok),
                       "all_ok_complete": percent(rate(by_stratum({u: complete[a][u] for u in all_ok}, stratum), w)),
                       "gap_to_leader": percent(rates[a] - rates[leader]),
                       "gap_low": percent(boots[25]) if boots else None, "gap_high": percent(boots[974]) if boots else None})

    def breakdown(keys):
        groups = collections.defaultdict(list)
        for u in scored:
            groups[tuple(dataset[u][k] for k in keys)].append(u)
        return [{"provider": a, **{k.replace(" ", "_"): v for k, v in zip(keys, key)}, "urls": len(us),
                 "weight": percent(w.get(key)), "complete": percent(sum(complete[a][u] for u in us) / len(us))}
                for a in order for key, us in sorted(groups.items())]

    raw = os.path.join(HERE, "raw")
    os.makedirs(raw, exist_ok=True)

    def write(name, items, fields=None):
        with open(os.path.join(raw, name), "w", newline="", encoding="utf-8") as f:
            out = csv.DictWriter(f, fields or list(items[0]), extrasaction="ignore")
            out.writeheader()
            out.writerows(items)

    write("keywords.csv", totals)
    write("keywords-by-category.csv", breakdown(["category", "sub category"]))
    write("keywords-by-region.csv", breakdown(["region"]), ["provider", "region", "urls", "complete"])
    write("keywords-per-url.csv", [
        {"id": int(dataset[u]["id"]), "url": u, "region": dataset[u]["region"], "category": dataset[u]["category"],
         "sub_category": dataset[u]["sub category"], "provider": a, "page": int(paths[u].get(a) is not None),
         "found": "".join("1" if x else "0" for x in hits[u][a]), "complete": complete[a][u] if u in complete[a] else "",
         "found_visible": "".join("1" if x else "0" for x in visible[u][a])}
        for u in sorted(hits, key=lambda u: int(dataset[u]["id"])) for a in order])
    return totals, len(work), len(stale)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    args.add_argument("runs_dir", help="one run per API, with its pages/ folder")
    args.add_argument("-j", "--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2), help="processes")
    args.add_argument("--also", metavar="RUNS_DIR", help="more runs to score on the same URLs; they aren't keyword sources")
    a = args.parse_args()
    totals, with_keywords, stale = main(a.runs_dir, a.jobs, a.also)
    print(f"{with_keywords} URLs with keywords, {stale} left out (a keyword on fewer than {MIN_APIS} APIs' pages), "
          f"{totals[0]['urls']} scored")
    width = max(len(t["provider"]) for t in totals) + 2
    for t in totals:
        gap = f"  gap {t['gap_to_leader']:+.2f} [{t['gap_low']:+.2f}, {t['gap_high']:+.2f}]" if t["gap_low"] is not None else ""
        print(f"{t['provider']:<{width}}{t['complete']:>7.2f}%  unweighted {t['complete_unweighted']:>6.2f}%  "
              f"visible only {t['complete_visible']:>6.2f}%  all-ok {t['all_ok_complete']:>6.2f}%  none {t['none_found']:>5.2f}%{gap}")
