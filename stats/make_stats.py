"""Benchmark stats, printed and written as CSVs to stats/raw/, from the run records (run.json + results.jsonl per run).

    python3 stats/make_stats.py [RUNS_DIR]      # default: results/runs, our published runs

RUNS_DIR holds one run per API (scrape_html.py saves yours in runs/).

Success = the provider returned the page with HTTP 2xx. "First real answer" = each URL's first attempt that got an answer
about the page: attempts lost to our own network (DNS, dropped connections) or to a provider-wide outage are skipped."""

import collections, csv, glob, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(HERE, "..", "results", "runs")
PROVIDERS = {"mrscraper", "firecrawl", "zyte", "brightdata", "decodo", "browserbase", "oxylabs", "apify"}  # the APIs in this report
OUTAGE = re.compile(r"authentication service temporarily unavailable")  # MrScraper's 10-minute login-service outage


def no_answer(r):
    reason = r.get("reason") or ""
    return (r["status"] == "ERR" and not re.search(r"timed? ?out", reason, re.I)) or bool(OUTAGE.search(reason))


def pct(n, d):
    return round(100 * n / d, 2) if d else None


def quantile(values, q):
    values = sorted(values)
    return round(values[min(len(values) - 1, int(q * len(values)))], 2) if values else None


def load_runs(runs_dir):
    """(run folder, run.json, {url: its attempts in order}) for each run in RUNS_DIR of an API in this report."""
    names = set()
    for d in sorted(os.path.dirname(f) for f in glob.glob(os.path.join(runs_dir, "*", "run.json"))):
        with open(os.path.join(d, "run.json"), encoding="utf-8") as f:
            run = json.load(f)
        if run["provider"] not in PROVIDERS:
            continue
        if run["provider_name"] in names:
            sys.exit(f"{runs_dir} has more than one {run['provider_name']} run: use a folder with one run per API")
        names.add(run["provider_name"])
        tries = collections.defaultdict(list)
        with open(os.path.join(d, "results.jsonl"), encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                tries[r["url"]].append(r)
        for t in tries.values():
            t.sort(key=lambda r: r.get("attempt", 1))
        yield d, run, tries


def first_answer(tries):
    """A URL's first real answer: its first attempt that got an answer about the page, else its last attempt."""
    return next((r for r in tries if r["ok"] or not no_answer(r)), tries[-1])


def main(runs_dir):
    with open(os.path.join(HERE, "..", "ota-ecommerce-benchmark.csv"), newline="", encoding="utf-8-sig") as f:
        dataset = {row["url"]: row for row in csv.DictReader(f)}
    providers, per_url = [], []
    for _, run, tries in load_runs(runs_dir):
        name = run["provider_name"]
        for url, t in tries.items():
            first = first_answer(t)
            row = dataset[url]
            per_url.append({"id": int(row["id"]), "url": url, "region": row["region"], "category": row["category"],
                            "sub_category": row["sub category"], "provider": name,
                            "first_answer_ok": int(first["ok"]), "first_answer_status": first["status"],
                            "first_answer_secs": first["secs"], "first_answer_attempt": first.get("attempt", 1),
                            "first_answer_error": "" if first["ok"] else (first.get("reason") or ""),
                            "final_ok": int(t[-1]["ok"]), "final_status": t[-1]["status"], "attempts": len(t),
                            "final_error": "" if t[-1]["ok"] else (t[-1].get("reason") or "")})
        providers.append({"provider": name, "started": run["started_at"][:10], "concurrency": run["concurrency"],
                          "requests": sum(len(t) for t in tries.values())})
    order = []
    for p in providers:
        rows = [r for r in per_url if r["provider"] == p["provider"]]
        ok_secs = [r["first_answer_secs"] for r in rows if r["first_answer_ok"]]
        p.update(urls=len(rows), first_answer_ok=sum(r["first_answer_ok"] for r in rows),
                 final_ok=sum(r["final_ok"] for r in rows), median_secs=quantile(ok_secs, 0.5), p95_secs=quantile(ok_secs, 0.95))
        p.update(first_answer_rate=pct(p["first_answer_ok"], p["urls"]), final_rate=pct(p["final_ok"], p["urls"]))
    providers.sort(key=lambda p: (-p["first_answer_rate"], -p["final_rate"]))
    order = [p["provider"] for p in providers]

    def breakdown(keys):
        groups = collections.defaultdict(list)
        for r in per_url:
            groups[(r["provider"],) + tuple(r[k] for k in keys)].append(r)
        out = []
        for key, rows in groups.items():
            ok_secs = [r["first_answer_secs"] for r in rows if r["first_answer_ok"]]
            first_ok, final_ok = sum(r["first_answer_ok"] for r in rows), sum(r["final_ok"] for r in rows)
            out.append({"provider": key[0], **dict(zip(keys, key[1:])), "urls": len(rows),
                        "first_answer_ok": first_ok, "first_answer_rate": pct(first_ok, len(rows)),
                        "final_ok": final_ok, "final_rate": pct(final_ok, len(rows)), "median_secs": quantile(ok_secs, 0.5)})
        return sorted(out, key=lambda r: (order.index(r["provider"]),) + tuple(r[k] for k in keys))

    by_region, by_category, by_sub = breakdown(["region"]), breakdown(["category"]), breakdown(["category", "sub_category"])
    raw = os.path.join(HERE, "raw")
    os.makedirs(raw, exist_ok=True)

    def write(name, rows):
        with open(os.path.join(raw, name), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, list(rows[0]))
            w.writeheader()
            w.writerows(rows)

    write("providers.csv", providers)
    write("by-region.csv", by_region)
    write("by-category.csv", [{"provider": r["provider"], "category": r["category"], "sub_category": "(all)", **r} for r in by_category] + by_sub)
    write("results-per-url.csv", sorted(per_url, key=lambda r: (r["id"], order.index(r["provider"]))))
    failures = {}
    for name in order:
        c = collections.Counter((str(r["first_answer_status"]), r["first_answer_error"])
                                for r in per_url if r["provider"] == name and not r["first_answer_ok"])
        failures[name] = c.most_common(6)
    got = {r["url"] for r in per_url if r["final_ok"]}
    return {"providers": providers, "by_region": by_region, "by_category": by_category, "by_sub": by_sub,
            "failures": failures, "dead_pages": [u for u in dataset if u not in got]}


if __name__ == "__main__":
    s = main(sys.argv[1] if len(sys.argv) > 1 else RUNS)
    for p in s["providers"]:
        print(f"{p['provider']:<12} first {p['first_answer_rate']:6.2f}%  final {p['final_rate']:6.2f}%  median {p['median_secs']}s p95 {p['p95_secs']}s  "
              f"req {p['requests']:,} c{p['concurrency']} {p['started']}")
    print("dead pages (no provider got them):", len(s["dead_pages"]))
    for name, groups in s["failures"].items():
        print(f"\n{name}: " + " · ".join(f"{st} {why[:45]} ×{n}" for (st, why), n in groups))
    regions = sorted({r["region"] for r in s["by_region"]})
    print("\nfirst answer % by region:", "".join(f"{x[:10]:>11}" for x in regions))
    for p in s["providers"]:
        cells = {r["region"]: r["first_answer_rate"] for r in s["by_region"] if r["provider"] == p["provider"]}
        print(f"  {p['provider']:<12}" + "".join(f"{cells[x]:>11.2f}" for x in regions))
