#!/usr/bin/env python3
"""Scrape the HTML of one URL or of every URL in a JSON or CSV file through a scraping provider.

    python3 scrape_html.py urls.json [-n 20] [-c 10]                  # MrScraper, the default provider
    python3 scrape_html.py https://example.com --provider firecrawl
    python3 scrape_html.py ota-ecommerce-benchmark.csv --provider zyte --retries 3 --countries countries.csv

Input: one URL, a JSON array of URL strings (or of objects with "url" and an optional "country"), or a CSV with
a "url" column and an optional "country" column (ISO alpha-2, e.g. sg); --country fills rows that have none.
--countries reads a "domain,country" CSV: URLs on those domains (and their subdomains) load from that country.
--retries N re-runs, in up to N rounds after the main pass, the URLs whose last attempt was blocked (403), timed out
(408), rate-limited (425/429), failed on the server side (5xx) or lost the connection; other answers don't change.
--into RUN adds this pass to an earlier run (e.g. rerunning its failed.csv, or going on with the URLs a stopped run never
reached): attempts continue that run's numbering and its summary covers every pass.
--stop-on TEXT stops the run like Ctrl-C at the first failure whose message contains TEXT (e.g. a provider's out-of-credit
message); that answer isn't recorded, as it says nothing about the page.
Providers are providers/<name>.py; their API keys come from the environment or the .env file next to this script.
Every run is saved to runs/<UTC time>-<provider>/: run.json (its settings and summary), results.jsonl (one line per
URL) and pages/<n>.html.gz (whatever the provider sent back). app/server.py displays them.
"""

import argparse
import csv
import gzip
import html
import http.client
import importlib
import json
import os
import re
import shutil
import shlex
import socket
import sys
import time
import unicodedata
import urllib.parse
from collections import Counter, namedtuple
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
TIMEOUT = 360  # seconds per page; MrScraper's API itself gives up after 300 by default (330 max)
TITLE = re.compile(rb"<title[^>]*>(.*?)</title>", re.I | re.S)
H1 = re.compile(rb"<h1[^>]*>(.*?)</h1>", re.I | re.S)
COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")

Result = namedtuple("Result", "i url country ok status secs size info details page attempt", defaults=(1,))
RETRY = {403, 408, 425, 429}  # plus 5xx and connection errors; other 4xx answers (404, 410, 400, 402…) won't change


def style(code):
    return lambda text: f"\033[{code}m{text}\033[0m" if COLOR else str(text)


bold, dim, red, green = (style(c) for c in ("1", "2", "31", "32"))


def load_env(path):
    """KEY=value lines of a .env file into os.environ, keeping variables that are already set."""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                name, sep, value = line.strip().partition("=")
                if sep and name and not name.startswith("#"):
                    os.environ.setdefault(name.strip(), value.strip().strip("'\""))


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_run(runs_dir, provider):
    """Create runs/<UTC time>-<provider>[-n]/pages and return (run id, run path)."""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    for n in range(1, 100):
        run_id = f"{stamp}-{provider}" + (f"-{n}" if n > 1 else "")
        try:
            os.makedirs(os.path.join(runs_dir, run_id, "pages"))
            return run_id, os.path.join(runs_dir, run_id)
        except FileExistsError:
            pass
    raise RuntimeError(f"no free run directory for {stamp}-{provider}")


def write_json(path, data):
    """Write JSON atomically, so the app never reads half a file."""
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(path + ".tmp", path)


def record(r):
    """One results.jsonl line."""
    return {"i": r.i, "attempt": r.attempt, "url": r.url, "country": r.country, "ok": r.ok, "status": r.status,
            "secs": round(r.secs, 3), "bytes": r.size, ("title" if r.ok else "reason"): r.info, "details": r.details,
            "page": r.page, "at": utcnow()}


def load_results(run_path):
    """Every URL's latest attempt in a run ({i: Result}) and how many attempts it had, from its results.jsonl."""
    latest, tries = {}, Counter()
    with open(os.path.join(run_path, "results.jsonl"), encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            latest[r["i"]] = Result(r["i"], r["url"], r.get("country"), r["ok"], r["status"], r["secs"], r.get("bytes") or 0,
                                    r.get("title") or r.get("reason") or "", r.get("details") or [], r.get("page"),
                                    r.get("attempt", 1))
            tries[r["i"]] += 1
    return latest, tries


def retryable(r):
    return r.status == "ERR" or r.status in RETRY or r.status >= 500


def load_country_map(path):
    """{domain: country} from a CSV with "domain" and "country" columns."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        return {row["domain"].strip().lower().removeprefix("www."): row["country"].strip().lower() for row in csv.DictReader(f)}


def domain_country(url, country_map):
    host = (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")
    return next((c for d, c in country_map.items() if host == d or host.endswith("." + d)), None)


def shown(path):
    """A path as the user would type it: relative under the current folder, absolute elsewhere."""
    rel = os.path.relpath(path)
    return os.path.abspath(path) if rel.startswith("..") else rel


def load_urls(path):
    """[(url, country or None)] from one URL, a JSON array or a CSV."""
    if path.startswith(("http://", "https://")):
        return [(path, None)]
    with open(path, newline="", encoding="utf-8-sig") as f:
        if path.lower().endswith(".csv"):
            return [(row["url"], row.get("country") or None) for row in csv.DictReader(f)]
        return [(u, None) if isinstance(u, str) else (u["url"], u.get("country") or None) for u in json.load(f)]


def api_param(text):
    """argparse type for -p NAME=VALUE; the value may itself contain '='."""
    name, sep, value = text.partition("=")
    if not (name and sep):
        raise argparse.ArgumentTypeError(f"expected NAME=VALUE, got {text!r}")
    return name, value


def scrape(provider, i, url, country, params, run_path, attempt=1):
    start = time.monotonic()
    try:
        status, body, details = provider.fetch(url, country, params, TIMEOUT)
    except Exception as e:  # DNS failure, dropped connection, timeout…
        return Result(i, url, country, False, "ERR", time.monotonic() - start, 0, f"{type(e).__name__}: {e}", [], None, attempt)
    secs = time.monotonic() - start
    page = (f"pages/{i}.html.gz" if attempt == 1 else f"pages/{i}-{attempt}.html.gz") if body else None
    if page:  # pages and error payloads alike
        try:
            with gzip.open(os.path.join(run_path, page), "wb", compresslevel=6) as f:
                f.write(body)
        except OSError as e:  # e.g. disk full: keep the result, say the page is missing
            page, details = None, details + [f"page not saved: {e}"]
    if 200 <= status < 300:
        title = tag_text(TITLE, body) or "(no <title>)"
        return Result(i, url, country, True, status, secs, len(body), title, details, page, attempt)
    reason, found = describe_error(status, body)
    return Result(i, url, country, False, status, secs, len(body), reason, found + details, page, attempt)


def tag_text(pattern, body):
    """Text of the first element `pattern` matches, with tags stripped and whitespace collapsed."""
    m = pattern.search(body)
    text = re.sub(rb"<[^>]+>", b" ", m[1]).decode("utf-8", "replace") if m else ""
    return " ".join(html.unescape(text).split())


def describe_error(status, body):
    """A short reason (grouped in the summary) plus what the response body says about the failure."""
    try:
        data = json.loads(body)  # the provider's own error
        return next(str(data[key]) for key in ("message", "error", "detail", "title") if data.get(key)), []
    except (ValueError, TypeError, AttributeError, StopIteration):  # usually the site's own page, passed through
        pass
    details = []
    title, heading = tag_text(TITLE, body), tag_text(H1, body)
    if title:
        details.append(f"page title: {title}")
    if heading and heading != title:
        details.append(f"page heading: {heading}")
    if not details and (text := " ".join(body.decode("utf-8", "replace").split())):
        details.append("response: " + (text if len(text) <= 500 else text[:500] + "…"))
    return http.client.responses.get(status, "Error"), details


def human(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


def fit(text, room):
    """Cut text to `room` terminal columns (CJK characters take two); None keeps it whole."""
    if room is None:
        return text
    widths = [2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text]
    if sum(widths) <= room:
        return text
    used = 0
    for i, w in enumerate(widths):
        used += w
        if used > room - 1:  # leave a column for the ellipsis
            return text[:i] + "…"


def print_row(done, total, r, cols):
    counter = f"[{done:>{len(str(total))}}/{total}]"
    size = human(r.size) if r.ok else "—"
    where = f"  [{r.country}]" if r.country else ""
    lead = f"{counter} ✓ {r.status:<3} {r.secs:6.1f}s {size:>9}  "
    room = cols - len(lead) if cols and r.ok else None  # failures print in full
    mark = green(f"✓ {r.status:<3}") if r.ok else red(f"✗ {r.status:<3}")
    url = fit(r.url, None if room is None else room - len(where))
    print(f"{dim(counter)} {mark} {r.secs:6.1f}s {size:>9}  {url}{dim(where) if where else ''}")
    print(" " * len(lead) + (dim if r.ok else red)("↳ " + fit(r.info, None if room is None else room - 2)))
    for line in [] if r.ok else r.details:
        print(" " * (len(lead) + 2) + dim(line))


def summarize(results, wall):
    """Run totals, for run.json and the printed summary."""
    secs = sorted(r.secs for r in results if r.ok)
    pick = lambda q: round(secs[min(len(secs) - 1, int(q * len(secs)))], 3) if secs else None
    # request ids in a message would otherwise make every failure its own kind of error
    errors = Counter((r.status, re.sub(r"\b[0-9a-f]{32}\b", "<id>", r.info)) for r in results if not r.ok)
    return {"done": len(results), "ok": len(secs), "failed": len(results) - len(secs),
            "latency": {"avg": round(sum(secs) / len(secs), 3) if secs else None, "p50": pick(0.5), "p95": pick(0.95),
                        "max": round(secs[-1], 3) if secs else None},
            "html_bytes": sum(r.size for r in results if r.ok), "wall_secs": round(wall, 1),
            "errors": [{"status": status, "reason": reason, "count": n} for (status, reason), n in errors.most_common()]}


def print_summary(s, total, interrupted, cols, provider, run_path, failed_csv):
    done, ok, failed, lat, wall = s["done"], s["ok"], s["failed"], s["latency"], s["wall_secs"]

    def pct(n):
        return f"{100 * n / done:.1f}%" if done else ""

    rows = [
        ("Requests", f"{done:,} of {total:,}" + (red("  interrupted") if interrupted else "")),
        ("Succeeded", f"{green(f'{ok:,}')}  {dim(pct(ok))}"),
        ("Failed", f"{(red if failed else str)(f'{failed:,}')}  {dim(pct(failed))}"),
    ]
    if ok:
        rows.append(("Latency", f"avg {lat['avg']:.2f}s · p50 {lat['p50']:.2f}s · p95 {lat['p95']:.2f}s"
                                f" · max {lat['max']:.2f}s" + dim("  successful only")))
        rows.append(("HTML", f"{human(s['html_bytes'])} total · {human(s['html_bytes'] / ok)} avg"))
    rows.append(("Wall time", f"{timedelta(seconds=round(wall))} · {(done / wall if wall else 0):.2f} req/s"))
    if s.get("retried"):
        rows.append(("Retries", f"{s['retried']:,} URLs retried · {s['recovered']:,} recovered · {s['attempts']:,} requests"))
    for i, e in enumerate(s["errors"][:10]):
        tag = f"{e['status']} ×{e['count']:,}"
        rows.append(("Errors" if i == 0 else "", f"{red(tag)}  {e['reason']}"))
    if len(s["errors"]) > 10:
        rows.append(("", dim(f"…and {len(s['errors']) - 10} more kinds of error")))
    rows.append(("Saved", run_path))
    if failed_csv:
        rows.append(("Failed CSV", f"{failed_csv}  {dim(f'rerun them into this run: python3 scrape_html.py {failed_csv} --provider {provider} --into {run_path}')}"))

    print("\n" + bold("── Summary ".ljust(min(cols or 72, 72), "─")))
    for label, value in rows:
        print(f"  {label:<11}{value}")


def main():
    names = sorted(f[:-3] for f in os.listdir(os.path.join(HERE, "providers")) if f.endswith(".py"))
    parser = argparse.ArgumentParser(description="Scrape the HTML of one URL or of every URL in a file through a scraping provider.")
    parser.add_argument("file", metavar="url_or_file", help='one URL, a JSON array of URLs (strings or {"url", "country"} '
                                                            'objects), or a CSV with a "url" and an optional "country" column')
    parser.add_argument("--provider", choices=names, default="mrscraper", help="scraping provider (default: mrscraper)")
    parser.add_argument("--country", type=str.lower, metavar="CC", help="ISO country code for rows without one, e.g. sg")
    parser.add_argument("-n", "--limit", type=int, help="scrape only the first N URLs")
    # 10 = MrScraper's plan limit (Scraper Free concurrentRequest); more in flight get HTTP 429
    parser.add_argument("-c", "--concurrency", type=int, default=10, help="requests in flight at once (default: 10)")
    parser.add_argument("-p", "--param", type=api_param, action="append", default=[], metavar="NAME=VALUE",
                        help="extra provider request field, repeatable, e.g. -p browserRendering=true")
    parser.add_argument("--retries", type=int, default=0, metavar="N", help="retry rounds for failures that can change (default: 0)")
    parser.add_argument("--countries", metavar="CSV", help='"domain,country" CSV: load those domains from that country')
    parser.add_argument("--runs-dir", default=os.path.join(HERE, "runs"), help="where runs are saved (default: runs/)")
    parser.add_argument("--into", metavar="RUN_DIR", help="add this pass to an earlier run, e.g. to rerun its failed.csv or finish a stopped run")
    parser.add_argument("--stop-on", metavar="TEXT", help="stop at the first failure whose message contains TEXT, e.g. an out-of-credit message")
    args = parser.parse_args()
    params = dict(args.param)
    load_env(os.path.join(HERE, ".env"))
    provider = importlib.import_module(f"providers.{args.provider}")
    if missing := [key for key in provider.KEYS if not os.environ.get(key)]:
        sys.exit(f"{provider.NAME} needs {', '.join(missing)} in .env or the environment")

    country_map = load_country_map(args.countries) if args.countries else {}
    rows = [(url, country or domain_country(url, country_map) or args.country) for url, country in load_urls(args.file)[: args.limit]]
    cols = shutil.get_terminal_size().columns if sys.stdout.isatty() else None
    countries = Counter(country for _, country in rows if country).most_common()
    extra = (" · country " + ", ".join(c if len(countries) == 1 else f"{c} ×{n}" for c, n in countries) if countries else "")
    extra += "".join(f" · {name}={value}" for name, value in params.items()) + (f" · retries {args.retries}" if args.retries else "")
    this_pass = {"command": shlex.join(["python3", *sys.argv]), "input": args.file, "urls": len(rows), "concurrency": args.concurrency,
                 "retries": args.retries, "params": params, "provider_settings": getattr(provider, "settings", dict)(),
                 "host": socket.gethostname(), "started_at": utcnow()}
    if args.into:  # attempts continue the run's numbering, and the pass counts as that run
        run_path = args.into.rstrip("/")
        with open(os.path.join(run_path, "run.json"), encoding="utf-8") as f:
            run = json.load(f)
        if run["provider"] != args.provider:
            sys.exit(f"{run_path} is a {run['provider_name']} run: add --provider {run['provider']}")
        earlier, base = load_results(run_path)
        index = {r.url: i for i, r in earlier.items()}
        if any(url not in index for url, _ in rows):  # URLs a stopped run never reached keep their row number in its input
            index = {**{url: i for i, (url, _) in enumerate(load_urls(run["input"])[: run.get("limit")], 1)}, **index}
        if unknown := [url for url, _ in rows if url not in index]:
            sys.exit(f"{len(unknown):,} of these URLs are not in {run_path}, e.g. {unknown[0]}")
        pending = [(index[url], url, country) for url, country in rows]
        earlier_wall = (run.get("summary") or {}).get("wall_secs") or 0
        run.setdefault("reruns", []).append(this_pass)
        run["status"] = "running"
    else:
        run_id, run_path = new_run(args.runs_dir, args.provider)
        pending, base, earlier_wall = [(i, url, country) for i, (url, country) in enumerate(rows, 1)], Counter(), 0
        run = {"id": run_id, "provider": args.provider, "provider_name": provider.NAME,
               "provider_doc": " ".join((provider.__doc__ or "").split()), "command": this_pass["command"],
               "input": args.file, "urls": len(rows), "limit": args.limit, "concurrency": args.concurrency, "retries": args.retries,
               "country": args.country, "country_map": country_map, "countries": dict(countries), "params": params,
               "timeout": TIMEOUT, "host": this_pass["host"], "started_at": this_pass["started_at"], "finished_at": None,
               "status": "running", "provider_settings": this_pass["provider_settings"]}
    print(bold(provider.NAME)
          + dim(f"  {len(rows):,} URL{'' if len(rows) == 1 else 's'} from {args.file} · {args.concurrency} at a time{extra}"
                f"\n  {'adding to' if args.into else 'saving to'} {shown(run_path)}\n"))
    write_json(os.path.join(run_path, "run.json"), run)

    start, final, interrupted = time.monotonic(), {}, False
    pool = ThreadPoolExecutor(args.concurrency)
    with open(os.path.join(run_path, "results.jsonl"), "a", encoding="utf-8") as log:
        try:
            for attempt in range(1, args.retries + 2):
                if attempt > 1:
                    print(bold(f"\n── Retry {attempt - 1} of {args.retries} · {len(pending):,} URLs ".ljust(min(cols or 72, 72), "─")))
                futures = [pool.submit(scrape, provider, i, url, country, params, run_path, base[i] + attempt)
                           for i, url, country in pending]
                for done, future in enumerate(as_completed(futures), 1):
                    r = future.result()
                    if args.stop_on and not r.ok and args.stop_on.lower() in r.info.lower():
                        if r.page:
                            os.remove(os.path.join(run_path, r.page))
                        run["note"] = " ".join(filter(None, (run.get("note"), f"Stopped at the first “{args.stop_on}” answer "
                                                                              f"({r.status} {r.info}): nothing after it is in the run.")))
                        print(red(f"\nStopped: {r.status} {r.info}"))
                        raise KeyboardInterrupt
                    final[r.i] = r
                    log.write(json.dumps(record(r), ensure_ascii=False) + "\n")
                    log.flush()
                    print_row(done, len(futures), r, cols)
                pending = [(i, url, country) for i, url, country in pending if not final[i].ok and retryable(final[i])]
                if not pending:
                    break
        except KeyboardInterrupt:
            interrupted = True
            pool.shutdown(wait=False, cancel_futures=True)
    wall = time.monotonic() - start
    latest, tries = load_results(run_path)  # every pass of the run, as the app shows it
    results = [latest[i] for i in sorted(latest)]
    retried = [i for i, n in tries.items() if n > 1]
    summary = {**summarize(results, earlier_wall + wall), "attempts": sum(tries.values()),
               "retried": len(retried), "recovered": sum(latest[i].ok for i in retried)}
    this_pass.update(finished_at=utcnow(), wall_secs=round(wall, 1), recovered=sum(r.ok for r in final.values()))
    failed = [r for r in results if not r.ok]
    failed_csv = os.path.join(run_path, "failed.csv")
    if failed and run["urls"] > 1:  # a single URL's failure is already on screen
        with open(failed_csv, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([("url", "country", "status", "reason", "details")]
                                    + [(r.url, r.country or "", r.status, r.info, " | ".join(r.details)) for r in failed])
    else:
        if os.path.exists(failed_csv):
            os.remove(failed_csv)  # nothing left to rerun
        failed_csv = None
    run.update(finished_at=utcnow(), status="interrupted" if interrupted else "finished", summary=summary)
    write_json(os.path.join(run_path, "run.json"), run)
    print_summary(summary, run["urls"], interrupted, cols, args.provider, shown(run_path), failed_csv and shown(failed_csv))
    if interrupted:
        sys.stdout.flush()
        os._exit(130)  # don't wait for in-flight requests (up to TIMEOUT each)


if __name__ == "__main__":
    main()
