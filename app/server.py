#!/usr/bin/env python3
"""Display-only web app for the runs scrape_html.py saves: search the scraped links, see each attempt's provider,
country and run settings, and open the stored page. It only reads runs/; it never starts or changes a run.

    python3 app/server.py [--runs-dir runs] [--host 127.0.0.1] [--port 8090]
"""

import argparse
import gzip
import html
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/app.css": ("app.css", "text/css; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8")}
RUN_ID = re.compile(r"^[\w.-]+$")


class Runs:
    """The runs on disk, re-read whenever their files change (a run in progress keeps growing)."""

    def __init__(self, root):
        self.root = root
        self.lock = threading.Lock()
        self.cache = {}  # run id -> (file signature, run, results)

    def all(self):
        """[(run, results)], newest run first."""
        with self.lock:
            names = os.listdir(self.root) if os.path.isdir(self.root) else []
            ids = [d for d in names if RUN_ID.match(d) and os.path.isfile(os.path.join(self.root, d, "run.json"))]
            for run_id in ids:
                sig = tuple(self._stat(run_id, name) for name in ("run.json", "results.jsonl"))
                if run_id not in self.cache or self.cache[run_id][0] != sig:
                    self.cache[run_id] = (sig, *self._read(run_id))
            for gone in set(self.cache) - set(ids):
                del self.cache[gone]
            runs = [(run, results) for _, run, results in self.cache.values()]
        return sorted(runs, key=lambda rr: rr[0].get("started_at") or "", reverse=True)

    def get(self, run_id):
        return next(((run, results) for run, results in self.all() if run["id"] == run_id), (None, None))

    def _stat(self, run_id, name):
        try:
            st = os.stat(os.path.join(self.root, run_id, name))
            return st.st_mtime_ns, st.st_size
        except FileNotFoundError:
            return None

    def _read(self, run_id):
        with open(os.path.join(self.root, run_id, "run.json"), encoding="utf-8") as f:
            run = json.load(f)
        run["id"] = run_id
        results = []
        path = os.path.join(self.root, run_id, "results.jsonl")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        results.append(json.loads(line))
                    except ValueError:  # the line a running run is still writing
                        break
        return run, collapse(results)


def collapse(results):
    """The latest attempt at each URL (the file is in attempt order), with the earlier attempts in its details."""
    tries = {}
    for r in results:
        tries.setdefault(r["i"], []).append(r)
    rows = []
    for attempts in tries.values():
        last = attempts[-1]
        if len(attempts) > 1:
            earlier = [f"attempt {a.get('attempt', n)}: {a.get('status')} · {a.get('reason') or a.get('title') or ''}"
                       f" · {a.get('secs') or 0:.1f}s" for n, a in enumerate(attempts[:-1], 1)]
            pages = {str(a.get("attempt", n)): a.get("page") for n, a in enumerate(attempts, 1)}
            last = {**last, "attempts": len(attempts), "details": earlier + (last.get("details") or []), "pages": pages}
        rows.append(last)
    return rows


def stats(run, results):
    """Totals computed from the results themselves, so running and imported runs get them too."""
    secs = sorted(r["secs"] for r in results if r.get("ok"))
    pick = lambda q: secs[min(len(secs) - 1, int(q * len(secs)))] if secs else None
    errors = {}
    for r in results:
        if not r.get("ok"):  # request ids would otherwise make every failure its own kind of error
            key = (str(r.get("status")), re.sub(r"\b[0-9a-f]{32}\b", "<id>", r.get("reason") or ""))
            errors[key] = errors.get(key, 0) + 1
    return {"done": len(results), "ok": len(secs), "failed": len(results) - len(secs),
            "latency": {"avg": sum(secs) / len(secs) if secs else None, "p50": pick(0.5), "p95": pick(0.95),
                        "max": secs[-1] if secs else None},
            "html_bytes": sum(r.get("bytes") or 0 for r in results if r.get("ok")),
            "wall_secs": (run.get("summary") or {}).get("wall_secs"),
            "attempts": sum(r.get("attempts", 1) for r in results),
            "retried": sum(1 for r in results if r.get("attempts", 1) > 1),
            "recovered": sum(1 for r in results if r.get("attempts", 1) > 1 and r.get("ok")),
            "errors": [{"status": s, "reason": reason, "count": n}
                       for (s, reason), n in sorted(errors.items(), key=lambda kv: -kv[1])]}


def overview(run, results):
    return {**{k: v for k, v in run.items() if k != "summary"}, "stats": stats(run, results)}


def matches(r, query):
    q = query.get("q", "").strip().lower()
    if q and q not in r["url"].lower() and q not in (r.get("title") or r.get("reason") or "").lower():
        return False
    status = query.get("status")
    if status == "ok" and not r.get("ok") or status == "failed" and r.get("ok"):
        return False
    country = query.get("country")  # "none" = the provider's default location
    return not country or (r.get("country") or "none") == country


def list_runs(runs):
    items = runs.all()
    providers = {run["provider"]: run.get("provider_name") or run["provider"] for run, _ in items}
    countries = sorted({r["country"] for _, results in items for r in results if r.get("country")})
    return {"runs": [overview(run, results) for run, results in items],
            "facets": {"providers": [{"id": k, "name": v} for k, v in sorted(providers.items())], "countries": countries}}


def run_detail(runs, run_id, query):
    run, results = runs.get(run_id)
    if run is None:
        raise LookupError(f"no run {run_id}")
    rows = [r for r in results if matches(r, query)]
    offset, limit = int(query.get("offset", 0)), min(int(query.get("limit", 200)), 1000)
    return {"run": overview(run, results), "total": len(rows), "results": rows[offset:offset + limit]}


def search(runs, query):
    """Every attempt at a matching link, across runs: grouped by URL, newest run first within a URL."""
    hits = []
    for run, results in runs.all():
        if query.get("provider") and run["provider"] != query["provider"]:
            continue
        hits += [{**r, "run": run["id"], "provider": run["provider"], "provider_name": run.get("provider_name"),
                  "run_started_at": run.get("started_at"), "run_input": run.get("input")}
                 for r in results if matches(r, query)]
    hits.sort(key=lambda h: h["run_started_at"] or "", reverse=True)
    hits.sort(key=lambda h: h["url"])
    limit = min(int(query.get("limit", 500)), 2000)
    return {"total": len(hits), "results": hits[:limit]}


class Handler(BaseHTTPRequestHandler):
    runs = None  # set by main()

    def do_GET(self):
        url = urlsplit(self.path)
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        parts = url.path.strip("/").split("/")
        try:
            if url.path in STATIC:
                name, ctype = STATIC[url.path]
                with open(os.path.join(HERE, name), "rb") as f:
                    return self.send(200, f.read(), ctype)
            if parts == ["api", "runs"]:
                return self.json(list_runs(self.runs))
            if len(parts) == 3 and parts[:2] == ["api", "runs"]:
                return self.json(run_detail(self.runs, parts[2], query))
            if parts == ["api", "search"]:
                return self.json(search(self.runs, query))
            if len(parts) == 4 and parts[:2] == ["api", "page"]:
                return self.page(parts[2], parts[3], query.get("view", "source"), query.get("attempt"))
            raise LookupError("not found")
        except LookupError as e:
            self.send(404, str(e).encode(), "text/plain; charset=utf-8")
        except ValueError as e:
            self.send(400, str(e).encode(), "text/plain; charset=utf-8")

    def page(self, run_id, index, view, attempt=None):
        """A stored page (the latest attempt's unless ?attempt=k): source (text), preview (inert HTML) or download."""
        run, results = self.runs.get(run_id)
        r = next((r for r in results or [] if str(r.get("i")) == index), None) or {}
        stored = (r.get("pages") or {}).get(attempt) if attempt else r.get("page")
        if not stored:
            raise LookupError("no stored page for this attempt")
        root = os.path.realpath(os.path.join(self.runs.root, run_id))
        path = os.path.realpath(os.path.join(root, stored))
        if not path.startswith(root + os.sep):
            raise LookupError("no stored page for this attempt")
        if not os.path.isfile(path):  # e.g. published runs, which leave the pages out
            raise LookupError("this page isn't saved in this copy of the run")
        with gzip.open(path, "rb") as f:
            body = f.read()
        if view == "preview":  # own origin, no scripts, frames or requests: only images, styles and fonts load
            base = f'<base href="{html.escape(r["url"], quote=True)}">'.encode()
            body, n = re.subn(rb"<head[^>]*>", lambda m: m[0] + base, body, count=1, flags=re.I)
            return self.send(200, body if n else base + body, "text/html", {"Content-Security-Policy":
                             "sandbox; default-src 'none'; img-src * data: blob:; style-src * 'unsafe-inline'; "
                             "font-src * data:; media-src *"})
        if view == "download":
            return self.send(200, body, "application/octet-stream",
                             {"Content-Disposition": f'attachment; filename="{run_id}-{int(index)}.html"'})
        return self.send(200, body, "text/plain; charset=utf-8")

    def json(self, data):
        self.send(200, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def send(self, code, body, ctype, headers=None):
        self.send_response(code)
        for name, value in {"Content-Type": ctype, "Content-Length": str(len(body)), "Cache-Control": "no-store",
                            "X-Content-Type-Options": "nosniff", **(headers or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


def main():
    parser = argparse.ArgumentParser(description="Display-only web app for saved scrape runs.")
    parser.add_argument("--runs-dir", default=os.path.join(os.path.dirname(HERE), "runs"), help="default: runs/")
    parser.add_argument("--host", default="127.0.0.1", help="interface to listen on (default: this machine only)")
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args()
    Handler.runs = Runs(os.path.abspath(args.runs_dir))
    print(f"Serving {os.path.abspath(args.runs_dir)} at http://{args.host}:{args.port}", flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
