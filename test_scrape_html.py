"""Checks for scrape_html's parsing and layout helpers: python3 test_scrape_html.py"""

import argparse
import base64
import contextlib
import glob
import gzip
import io
import json
import os
import sys
import tempfile
from collections import Counter
from types import SimpleNamespace

import scrape_html
from app.server import Runs, collapse, run_detail, search, stats
from providers.mrscraper import details
from scrape_html import H1, TITLE, Result, api_param, describe_error, fit, load_urls, record, retryable, scrape, summarize, tag_text

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "stats"))
from keyword_scores import combined, confirmed, norm, page_text, raw_text, rate, run_names, weights  # noqa: E402
from make_keywords import CAP, COUNT, VOLATILE, _Blocks, merged_lines, page_name, select as select_keywords  # noqa: E402
import make_keywords  # noqa: E402


def test_fit_counts_cjk_as_two_columns():
    assert fit("https://a.example/x", 40) == "https://a.example/x"
    assert fit("abcdefghij", 6) == "abcde…"
    assert fit("日本語のタイトル", 9) == "日本語の…"  # 8 columns + the ellipsis
    assert fit("anything", None) == "anything"


def test_page_text_and_error_details():
    assert tag_text(TITLE, b"<html><TITLE lang=en>\n Tom &amp; Co\n  Shop </TITLE>") == "Tom & Co Shop"
    assert tag_text(H1, b'<h1 class="x"><span>Page</span> not found</h1>') == "Page not found"
    assert tag_text(TITLE, b"<html><body>no head</body></html>") == ""
    assert describe_error(401, b'{"message":"Unauthorized access","data":null}') == ("Unauthorized access", [])
    assert describe_error(504, b'{"error":"Scrape timed out"}') == ("Scrape timed out", [])
    assert describe_error(520, b'{"type":"/download/x","title":"Download error","detail":"Site answered 520"}') == (
        "Site answered 520", [])
    assert describe_error(502, b"upstream timed out") == ("Bad Gateway", ["response: upstream timed out"])
    assert describe_error(404, b"<title>Shop</title><h1>Page not found</h1>") == (
        "Not Found", ["page title: Shop", "page heading: Page not found"])


def test_mrscraper_header_details():
    headers = {"mrscraper-resolved-url": "https://a.example/us/x", "mrscraper-attempts": "1", "mrscraper-trace-id": "abc"}
    assert details("https://a.example/x", headers) == ["resolved URL: https://a.example/us/x", "attempts: 1 · trace id: abc"]
    assert details("https://a.example/us/x", headers) == ["attempts: 1 · trace id: abc"]


def test_load_urls_with_optional_country():
    with tempfile.TemporaryDirectory() as tmp:
        json_path, csv_path = os.path.join(tmp, "urls.json"), os.path.join(tmp, "urls.csv")
        with open(json_path, "w") as f:
            json.dump(["https://a.example", {"url": "https://b.example", "country": "sg"}], f)
        with open(csv_path, "w") as f:
            f.write('id,url,country,note\n1,https://a.example,,"two\nlines"\n2,https://b.example,sg,x\n')
        expected = [("https://a.example", None), ("https://b.example", "sg")]
        assert load_urls(json_path) == load_urls(csv_path) == expected
        assert load_urls("https://c.example") == [("https://c.example", None)]


def test_api_param_keeps_equals_in_value():
    assert api_param("browserRendering=true") == ("browserRendering", "true")
    assert api_param("waitForSelector=[data-id=5]") == ("waitForSelector", "[data-id=5]")
    for bad in ("browserRendering", "=true"):
        try:
            api_param(bad)
            raise AssertionError(f"accepted {bad!r}")
        except argparse.ArgumentTypeError:
            pass


def test_scrape_saves_whatever_came_back():
    with tempfile.TemporaryDirectory() as run:
        os.mkdir(os.path.join(run, "pages"))
        shop = SimpleNamespace(fetch=lambda url, country, params, timeout: (200, b"<title>Shop</title>", ["request id: 1"]))
        r = scrape(shop, 7, "https://a.example", "sg", {}, run)
        assert (r.ok, r.info, r.details, r.page) == (True, "Shop", ["request id: 1"], "pages/7.html.gz")
        with gzip.open(os.path.join(run, r.page)) as f:
            assert f.read() == b"<title>Shop</title>"
        gone = SimpleNamespace(fetch=lambda *a: (404, b"<title>Nope</title>", ["trace id: x"]))
        r = scrape(gone, 8, "https://b.example", None, {}, run)
        assert (r.ok, r.info, r.details, r.page) == (False, "Not Found", ["page title: Nope", "trace id: x"], "pages/8.html.gz")
        assert record(r)["reason"] == "Not Found" and "title" not in record(r)

        def timeout(*a):
            raise TimeoutError("timed out")
        r = scrape(SimpleNamespace(fetch=timeout), 9, "https://c.example", None, {}, run)
        assert (r.status, r.info, r.page) == ("ERR", "TimeoutError: timed out", None)


def test_summarize_counts_latency_and_groups_errors():
    rows = [Result(1, "u1", None, True, 200, 1.0, 10, "t", [], None), Result(2, "u2", None, True, 200, 3.0, 30, "t", [], None)]
    rows += [Result(n, f"u{n}", None, False, 502, 9.0, 0, "failed, request id " + c * 32, [], None) for n, c in ((3, "a"), (4, "b"))]
    s = summarize(rows, 12.0)
    assert (s["done"], s["ok"], s["failed"], s["html_bytes"], s["wall_secs"]) == (4, 2, 2, 40, 12.0)
    assert s["latency"] == {"avg": 2.0, "p50": 3.0, "p95": 3.0, "max": 3.0}
    assert s["errors"] == [{"status": 502, "reason": "failed, request id <id>", "count": 2}]


def test_app_reads_runs_and_searches_across_them():
    with tempfile.TemporaryDirectory() as root:
        runs = {"20261201-000000-mrscraper": [{"i": 1, "url": "https://a.example/x", "country": None, "ok": True,
                                               "status": 200, "secs": 1.0, "bytes": 5, "title": "A"}],
                "20261202-000000-zyte": [{"i": 1, "url": "https://a.example/x", "country": "sg", "ok": False,
                                          "status": 520, "secs": 2.0, "bytes": 0, "reason": "Banned"}]}
        for run_id, rows in runs.items():
            os.makedirs(os.path.join(root, run_id))
            with open(os.path.join(root, run_id, "run.json"), "w") as f:
                json.dump({"provider": run_id.split("-")[-1], "started_at": run_id[:8]}, f)
            with open(os.path.join(root, run_id, "results.jsonl"), "w") as f:
                f.write("".join(json.dumps(r) + "\n" for r in rows) + '{"i": 2, "url": "https://b.exa')  # still being written
        hits = search(Runs(root), {"q": "A.EXAMPLE"})["results"]
        assert [(h["provider"], h["country"], h["ok"]) for h in hits] == [("zyte", "sg", False), ("mrscraper", None, True)]
        assert search(Runs(root), {"country": "none"})["total"] == 1
        detail = run_detail(Runs(root), "20261202-000000-zyte", {"status": "failed"})
        assert detail["total"] == 1 and detail["run"]["stats"]["errors"] == [{"status": "520", "reason": "Banned", "count": 1}]


def run_main(argv, fetch):
    """scrape_html.main() with a fake provider, quietly."""
    fake = SimpleNamespace(NAME="Fake", KEYS=(), fetch=fetch, __doc__="Fake provider.")
    saved, real_import = sys.argv, scrape_html.importlib.import_module
    sys.argv, scrape_html.importlib.import_module = ["scrape_html.py", *argv], lambda name: fake
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            scrape_html.main()
    finally:
        sys.argv, scrape_html.importlib.import_module = saved, real_import


def read_run(run_dir):
    with open(os.path.join(run_dir, "run.json")) as f:
        run = json.load(f)
    with open(os.path.join(run_dir, "results.jsonl")) as f:
        return run, [json.loads(line) for line in f]


def test_run_retries_failures_that_can_change_and_maps_countries_by_domain():
    calls = Counter()

    def fetch(url, country, params, timeout):
        calls[url] += 1
        if url.endswith("/flaky") and calls[url] == 1:
            return 503, b'{"message": "busy"}', []
        if url.endswith("/gone"):
            return 404, b"<title>Gone</title>", []
        return 200, f"<title>{country}</title>".encode(), []

    with tempfile.TemporaryDirectory() as tmp:
        urls, cmap = os.path.join(tmp, "urls.csv"), os.path.join(tmp, "countries.csv")
        with open(urls, "w") as f:
            f.write("url\nhttps://www.shop.example/flaky\nhttps://shop.example/gone\nhttps://deals.store.example/x\n")
        with open(cmap, "w") as f:
            f.write("domain,country\nstore.example,SG\n")
        run_main([urls, "--retries", "3", "--countries", cmap, "--runs-dir", os.path.join(tmp, "runs")], fetch)
        (run_dir,) = glob.glob(os.path.join(tmp, "runs", "*"))
        run, lines = read_run(run_dir)
    assert run["status"] == "finished" and run["country_map"] == {"store.example": "sg"} and run["countries"] == {"sg": 1}
    assert [(r["attempt"], r["status"], r["page"]) for r in lines if r["i"] == 1] == [(1, 503, "pages/1.html.gz"), (2, 200, "pages/1-2.html.gz")]
    assert calls["https://shop.example/gone"] == 1 and [r["title"] for r in lines if r["i"] == 3] == ["sg"]
    s = run["summary"]
    assert (s["done"], s["ok"], s["failed"], s["retried"], s["recovered"], s["attempts"]) == (3, 2, 1, 1, 1, 4)
    statuses = ("ERR", 403, 429, 599, 400, 402, 404, 410)
    assert [retryable(Result(1, "u", None, False, st, 1.0, 0, "", [], None)) for st in statuses] == [True] * 4 + [False] * 4


def test_a_rerun_into_a_run_continues_its_attempts_and_counts_as_that_run():
    calls = Counter()

    def fetch(url, country, params, timeout):  # the page is missing once, then back
        calls[url] += 1
        missing = url.endswith("/back") and calls[url] == 1
        return (404, b"<title>Gone</title>", []) if missing else (200, b"<title>ok</title>", [])

    with tempfile.TemporaryDirectory() as tmp:
        urls, runs = os.path.join(tmp, "urls.csv"), os.path.join(tmp, "runs")
        with open(urls, "w") as f:
            f.write("url\nhttps://a.example/fine\nhttps://a.example/back\n")
        run_main([urls, "--runs-dir", runs], fetch)
        (run_dir,) = glob.glob(os.path.join(runs, "*"))
        run_main([os.path.join(run_dir, "failed.csv"), "--into", run_dir, "--retries", "3", "--runs-dir", runs], fetch)
        assert glob.glob(os.path.join(runs, "*")) == [run_dir]  # no second run
        assert os.path.exists(os.path.join(run_dir, "pages", "2-2.html.gz"))
        assert not os.path.exists(os.path.join(run_dir, "failed.csv"))  # nothing left to rerun
        run, lines = read_run(run_dir)
    assert sorted((r["i"], r["attempt"], r["status"]) for r in lines) == [(1, 1, 200), (2, 1, 404), (2, 2, 200)]
    s = run["summary"]
    assert (s["done"], s["ok"], s["failed"], s["attempts"], s["retried"], s["recovered"]) == (2, 2, 0, 3, 1, 1)
    assert run["status"] == "finished" and [(p["urls"], p["recovered"]) for p in run["reruns"]] == [(1, 1)]


def test_stop_on_ends_the_run_at_the_first_matching_failure_and_into_goes_on_from_there():
    def fetch(url, country, params, timeout):
        if url.endswith("/3"):
            return 402, b'{"error": {"message": "Monthly usage hard limit exceeded"}}', []
        return 200, b"<title>ok</title>", []

    def exit_quietly(code):  # the runner leaves with os._exit(130) when interrupted
        raise SystemExit(code)

    with tempfile.TemporaryDirectory() as tmp:
        urls, rest, runs = os.path.join(tmp, "urls.csv"), os.path.join(tmp, "rest.csv"), os.path.join(tmp, "runs")
        with open(urls, "w") as f:
            f.write("url\n" + "".join(f"https://a.example/{n}\n" for n in range(1, 6)))
        real_exit, scrape_html.os._exit = scrape_html.os._exit, exit_quietly
        try:
            run_main([urls, "-c", "1", "--runs-dir", runs, "--stop-on", "usage hard limit"], fetch)
            raise AssertionError("the run did not stop")
        except SystemExit as e:
            assert e.code == 130
        finally:
            scrape_html.os._exit = real_exit
        (run_dir,) = glob.glob(os.path.join(runs, "*"))
        run, lines = read_run(run_dir)
        assert not os.path.exists(os.path.join(run_dir, "pages", "3.html.gz"))
        with open(rest, "w") as f:  # the URLs it never reached, e.g. with another account
            f.write("url\n" + "".join(f"https://a.example/{n}\n" for n in range(3, 6)))
        run_main([rest, "--into", run_dir, "--runs-dir", runs], lambda url, country, params, timeout: (200, b"<title>ok</title>", []))
        after, all_lines = read_run(run_dir)
    assert [(r["i"], r["ok"]) for r in lines] == [(1, True), (2, True)]
    assert run["status"] == "interrupted" and "Monthly usage hard limit exceeded" in run["note"]
    assert sorted((r["i"], r["attempt"], r["url"][-1]) for r in all_lines) == [(n, 1, str(n)) for n in range(1, 6)]
    assert after["status"] == "finished" and after["summary"]["done"] == after["summary"]["ok"] == 5


def test_app_shows_the_last_attempt_with_the_earlier_ones_in_its_details():
    rows = collapse([{"i": 1, "attempt": 1, "url": "u", "ok": False, "status": 503, "secs": 2.0, "reason": "busy", "page": "pages/1.html.gz"},
                     {"i": 2, "attempt": 1, "url": "v", "ok": True, "status": 200, "secs": 1.0, "title": "V", "page": "pages/2.html.gz"},
                     {"i": 1, "attempt": 2, "url": "u", "ok": True, "status": 200, "secs": 3.0, "title": "U",
                      "details": ["request id: 9"], "page": "pages/1-2.html.gz"}])
    assert [(r["i"], r["ok"], r.get("attempts", 1)) for r in rows] == [(1, True, 2), (2, True, 1)]
    assert rows[0]["details"] == ["attempt 1: 503 · busy · 2.0s", "request id: 9"]
    assert rows[0]["pages"] == {"1": "pages/1.html.gz", "2": "pages/1-2.html.gz"}
    s = stats({}, rows)
    assert (s["done"], s["ok"], s["attempts"], s["retried"], s["recovered"]) == (2, 2, 3, 1, 1)


def test_brightdata_records_its_proxy_without_the_login():
    from providers import brightdata
    saved = os.environ.get("BRIGHTDATA_PROXY")
    os.environ["BRIGHTDATA_PROXY"] = "http://team-country-sg-sessid-AB12CD-sesstime-30:s3cret@proxy.example.com:10000"
    try:
        found = brightdata.settings()
    finally:
        os.environ.pop("BRIGHTDATA_PROXY") if saved is None else os.environ.update(BRIGHTDATA_PROXY=saved)
    assert found["client proxy"] == "proxy.example.com:10000 (exit SG)" and "s3cret" not in json.dumps(found)


def test_brightdata_async_submits_then_polls_until_the_page_is_ready():
    from providers import brightdata
    answers = [(200, {}, b'{"response_id": "r1"}'), (202, {}, b"Request is pending"), (202, {}, b"Request is pending"),
               (200, {"x-brd-status-code": "200"}, b"<title>Shop</title>")]
    calls = []

    def call(path, key, timeout, payload=None):
        calls.append((path, payload))
        return answers[len(calls) - 1]

    saved, brightdata._call, brightdata.POLL = (brightdata._call, brightdata.POLL), call, 0
    os.environ.setdefault("BRIGHTDATA_API_KEY", "test")
    try:
        status, body, details = brightdata.fetch("https://a.example", "sg", {"zone": "z1", "async": "true"}, 60)
    finally:
        brightdata._call, brightdata.POLL = saved
    assert (status, body, details) == (200, b"<title>Shop</title>", ["response id: r1"])
    assert calls[0] == ("/unblocker/req?zone=z1", {"url": "https://a.example", "debug": True, "country": "sg"})
    assert [path for path, _ in calls[1:]] == ["/unblocker/get_result?response_id=r1&zone=z1"] * 3


def test_apify_moves_on_to_the_next_account_when_one_runs_out():
    from providers import apify
    refused = json.dumps({"error": {"type": "actor-disabled", "message": "You've used the $5.00 of monthly usage included in the Free plan"}}).encode()
    died = json.dumps({"error": {"type": "run-failed", "message": "Actor run did not succeed (run ID: r1, status: FAILED)."}}).encode()
    page = json.dumps([{"status": 200, "body": base64.b64encode(b"<title>ok</title>").decode()}]).encode()

    def usage(usd):
        return 200, json.dumps({"data": {"current": {"monthlyUsageUsd": usd}, "limits": {"maxMonthlyUsageUsd": 5}}}).encode()

    # k1 refuses new runs; k2's run dies as its usage runs out; on k3 a run fails on its own, then its usage runs out too
    answers = {"k1": [(403, refused)], "k2": [(400, died), usage(5.01)],
               "k3": [(201, page), (400, died), usage(1.2), (400, died), usage(5.0)]}
    calls = []

    def call(url, key, timeout, payload=None):
        calls.append(key)
        return answers[key].pop(0)

    saved = apify._call, apify.account, os.environ.get("APIFY_API_KEY")
    apify._call, apify.account, os.environ["APIFY_API_KEY"] = call, 0, "k1, k2,k3"
    try:
        got = [apify.fetch("https://a.example", None, {}, 60) for _ in range(3)]
    finally:
        apify._call, apify.account = saved[:2]
        os.environ.pop("APIFY_API_KEY") if saved[2] is None else os.environ.update(APIFY_API_KEY=saved[2])
    assert got[0] == (200, b"<title>ok</title>", []) and calls[:4] == ["k1", "k2", "k2", "k3"]
    assert got[1][0] == 400 and b"did not succeed" in got[1][1]  # a run that failed on its own stays the page's failure
    assert got[2][0] == 403 and b"monthly usage" in got[2][1] and calls[4:] == ["k3"] * 4  # what --stop-on looks for


def test_keyword_page_text_skips_hidden_markup_and_reads_declared_charsets():
    page = ("<html><head><title>Shop</title><style>p{}</style></head><body><h1>Tom &amp; <span>Co</span></h1>"
            "<script>var x = '<p>no</p>'</script><template><p>hidden</p></template>"
            "<template shadowrootmode=open><p>Shadow text</p></template><svg/><p>¥１，７８０</p></body></html>")
    assert page_text(page.encode()) == "tom&coshadowtext¥1,780"
    assert norm("Tom & Co") in page_text(page.encode())  # split by a tag, spaced differently: still found
    late = "<script>" + "x" * 9000 + '</script><meta charset="Shift_JIS"><p>価格 ①1,780円</p>'  # declared past 8 KB
    assert page_text(late.encode("cp932")) == "価格11,780円"
    assert page_text('<meta charset="shift_jis"><p>価格</p>'.encode()) == "価格"  # UTF-8 already: the bytes win


def test_keyword_selection_drops_volatile_repeated_and_listed_text():
    lines = [("S1", "Vacuum Cleaner"), ("S1", "Debu yang menempel pada perabot dan lantai rumah"),
             ("S2", "We found 311 products"), ("S2", "Robotic Vacuum Cleaner"), ("S3", "Klaz Robot 260 ml"),
             ("S3", "Krisbow Dry 3 Liter 800 Watt"), ("S4", "Vacuum Cleaner Murah"), ("S4", "Rp529.900"),
             ("S5", "Urutkan"), ("S6", "Garansi resmi dua tahun untuk semua produk"), ("S7", "Lihat Semua Kategori")]
    # Even a listed item present in only one source is valid under the one-source policy.
    cands = [("We found 311 products", "text"), ("Vacuum Cleaner Murah", "text"), ("Rp529.900", "text"),
             ("Klaz Robot 260 ml", "item"), ("Krisbow Dry 3 Liter 800 Watt", "item"), ("Urutkan", "text"),
             ("Lihat Semua Kategori", "text"), ("Debu yang menempel pada perabot dan lantai rumah", "text"),
             ("Robotic Vacuum Cleaner", "text"), ("Garansi resmi dua tahun untuk semua produk", "text")]
    answer = {"page_type": "listing", "main_from": 1, "main_to": len(lines), "name": "Vacuum Cleaner",
              "name_line": 1, "name_kind": "text",
              "candidates": [{"text": t, "kind": k, "line": next(i for i, (_, line) in enumerate(lines, 1) if t == line)}
                             for t, k in cands]}
    common = {"Urutkan", "Lihat Semua Kategori"}  # labels every category page of the site shows
    kws, why = select_keywords(lines, answer, lambda t: t in common)
    assert dict(why)["We found 311 products"] == "result count" and dict(why)["Rp529.900"] == "price, rating or stock"
    assert dict(why)["Vacuum Cleaner Murah"] == "mostly the page name"
    assert len(kws) == 5 and kws[0] == "Vacuum Cleaner" and len(common & set(kws)) <= 1  # one generic label at most
    assert "Klaz Robot 260 ml" in kws and "Krisbow Dry 3 Liter 800 Watt" not in dict(why)
    detail, _ = select_keywords(lines, dict(answer, page_type="detail"), lambda t: t in common)
    assert "Klaz Robot 260 ml" not in detail  # no listed items on a detail page
    for t in ("1:00PM - 2:00PM", "68 out of 72 (94%) reviewers recommend this product", "round-trip fares from", "Rp529.900",
              "400+ deals. Up to 30% off^.", "Save 10 - 50% off thousands of items", "Latest deals",
              "83% dei clienti consiglia questo prodotto"):
        assert VOLATILE.search(t), t
    assert not VOLATILE.search("Rutas y Horarios de Transportes La Esperanza") and not VOLATILE.search("100% organic cotton")
    assert COUNT.search("30 Eye Masks Items") and COUNT.search("219 circuits") and not COUNT.search("Eye Masks for Items")
    assert COUNT.search("Showing result 1 to 6 from 6") and not COUNT.search("Showing results for vacuum cleaner")
    for t in ("Bu üründen en fazla 8 adet sipariş verilebilir.", "Maximum of 5 items per order", "Limit 2 per customer"):
        assert VOLATILE.search(t), t
    assert not VOLATILE.search("Maksimum 30 °C sıcaklıkta yıkayınız")
    assert not VOLATILE.search("Maximum dose: 8 tablets in 24 hr.")
    assert not VOLATILE.search("The tour lasts approximately 4 hours.")


def test_keyword_candidates_require_source_lines_and_relevant_roles():
    names = ["Thermal Socks", "Soft wool lining", "Reinforced heel", "Machine washable", "Seamless toe"]
    excluded = [("Main Street Store", "location"), ("Is this suitable for my skin type?", "user_content"),
                ("Brand Homepage", "navigation"), ("Bali Kuala Lumpur Delhi", "joined_items"),
                ("Max 8 per order", "volatile"), ("Unrelated insurance widget", "off_topic"),
                ("Filter", "generic"), ("Holiday Beauty Sale", "promotion")]
    lines = [(f"S{i}", t) for i, t in enumerate(names + [t for t, _ in excluded], 1)]
    candidates = [{"text": t, "line": i, "kind": "text"} for i, t in enumerate(names[1:], 2)]
    candidates += [{"text": t, "line": i, "kind": kind} for i, (t, kind) in enumerate(excluded, 6)]
    candidates += [{"text": "Soft wool lining", "line": 3, "kind": "text"}]  # real text, false citation
    answer = {"page_type": "detail", "main_from": 1, "main_to": len(lines), "name": names[0],
              "name_line": 1, "name_kind": "text", "candidates": candidates}
    nothing = lambda t: False  # noqa: E731
    kept, why = select_keywords(lines, answer, nothing)
    assert kept == names
    assert all((t, f"excluded content: {kind}") in why for t, kind in excluded)
    assert ("Soft wool lining", "not in the cited main-data line") in why
    assert select_keywords(lines, dict(answer, name_line=0), nothing)[0] == []  # model name must cite its line
    assert select_keywords(lines, dict(answer, name_line=0), nothing, "Thermal Socks")[0] == names  # heading name doesn't
    only_location = dict(answer, candidates=[c for c in candidates if c["kind"] != "text"])
    assert select_keywords(lines, only_location, nothing)[0] == []
    assert select_keywords(lines, dict(answer, name_kind="navigation"), nothing)[0] == []
    long_text = "Detailed product specification " * 4
    lines.append(("S20", long_text))
    candidates.append({"text": long_text, "line": len(lines), "kind": "text"})
    _, rejected = select_keywords(lines, dict(answer, main_to=len(lines)), nothing)
    assert (long_text.strip(), "too long") in rejected
    # A destination's address is relevant; classification is contextual, not an address blacklist.
    lines[1] = ("S2", "12 Hotel Road")
    candidates[0] = {"text": "12 Hotel Road", "line": 2, "kind": "text"}
    assert "12 Hotel Road" in select_keywords(lines, answer, nothing)[0]


def test_keyword_page_name_comes_from_headings_not_vendor_names():
    parser = _Blocks()
    parser.feed("<title>Thermal Socks | Shop</title><nav>Menu</nav><h1>Thermal <b>Socks</b></h1><p>Soft wool</p>")
    parser.close()
    assert parser.h1 == ["Thermal Socks"] and parser.title == ["Thermal Socks | Shop"]
    page = lambda h1, title, text: {"h1": h1, "title": title, "text": norm(text)}  # noqa: E731
    pages = {"Firecrawl": page(["Big Holiday Beauty Sale"], "Shop", "sale"),
             "MrScraper": page(["Thermal Socks"], "Thermal Socks | Shop", "thermal socks"),
             "Zyte API": page(["Thermal Socks"], "Thermal Socks | Shop", "thermal socks")}
    assert page_name(pages, list(pages), "https://shop.example/socks") == "Thermal Socks"  # the heading most real pages show
    renamed = {"A": pages["Zyte API"], "B": pages["Firecrawl"], "C": pages["MrScraper"]}
    assert page_name(renamed, ["B", "C", "A"], "https://shop.example/socks") == "Thermal Socks"  # API names, order don't matter
    no_h1 = {"P1": page([], "Thermal Socks – Winter Range | Shop", "thermal socks"),
             "P2": page(["Rp529.900"], "Shop", "")}
    assert page_name(no_h1, ["P1", "P2"], "https://shop.example/socks") == "Thermal Socks"  # a shown <title> part; no prices
    site_only = {"P1": page([], "Buscar producto | Mercado Libre", "mercado libre")}
    assert page_name(site_only, ["P1"], "https://www.mercadolibre.com.pe/glossary/L/1") is None  # the site's name isn't the page's
    assert page_name({"P1": page([], "Shop", "")}, ["P1"], "https://shop.example/socks") is None
    tagged = {"P1": page(["{{ label }}", "HD 490 PRO【期間限定セール！～12/23まで！】"], "Shop", "hd 490 pro"),
              "P2": page(["【 Sep 27(Sat) 】Oarai Fireworks Ticket"], "Shop", "")}
    assert page_name(tagged, ["P1"], "https://shop.example/hd490") == "HD 490 PRO"  # no template text, end tags cut
    assert page_name(tagged, ["P2"], "https://shop.example/oarai") == "Oarai Fireworks Ticket"
    assert page_name({"P1": page(["A【sale】B Socks"], "Shop", "")}, ["P1"], "https://shop.example/x") == "A【sale】B Socks"
    kayak = page([], "$1.902.060 | Vuelos baratos desde Bogotá a Roma (BOG - ROM) | KAYAK",
                 "vuelos baratos desde bogotá a roma (bog - rom)")
    assert page_name({"P1": kayak}, ["P1"], "https://www.kayak.com.co/v") == "Vuelos baratos desde Bogotá a Roma (BOG - ROM)"
    priced = page([], "R$ 814: Voos baratos de Dubai para Mumbai (DXB - BOM) | KAYAK", "voos para mumbai (dxb - bom)")
    assert page_name({"P1": priced}, ["P1"], "https://www.kayak.com.br/v") is None  # a priced part, never "BOM)"
    try:
        page_name({"P1": {"title": "", "text": ""}}, ["P1"], "https://shop.example/socks")
    except SystemExit as e:
        assert "rerun the extract step" in str(e)
    else:
        raise AssertionError("Pages from the old extraction must not silently lose their names")


def test_keyword_listing_allows_three_individual_results_not_generic_padding():
    texts = ["Striped Shirts", "Breathable shirts in cotton and linen", "Studio Shirt", "Salerno Shirt", "Celadon Shirt"]
    lines = [("S1", t) for t in texts]
    answer = {"page_type": "listing", "main_from": 1, "main_to": 5, "name": texts[0],
              "name_line": 1, "name_kind": "text", "candidates": [
                  {"text": t, "line": i, "kind": "text" if i == 2 else "item"} for i, t in enumerate(texts[1:], 2)]}
    assert select_keywords(lines, answer, lambda t: False)[0] == texts
    answer["candidates"][3]["kind"] = "generic"
    assert select_keywords(lines, answer, lambda t: False)[0] == []


def test_keyword_merge_does_not_depend_on_vendor_names_or_largest_page():
    small = {"blocks": [["Small hotel title", 1, False], ["Quiet garden rooms", 2, False]], "text": "small"}
    large = {"blocks": [[f"Room detail {i} " + "x" * 100, i, False] for i in range(600)], "text": "x" * 100000}
    sources = {"Firecrawl": large, "MrScraper": small}
    lines = merged_lines(sources, ["Firecrawl", "MrScraper"])
    renamed = merged_lines({"Other": small, "New": large}, ["Other", "New"])
    assert lines == renamed == merged_lines(sources, ["MrScraper", "Firecrawl"])
    assert any(t == "Small hotel title" for _, t in lines)
    assert any(int(t.split()[2]) >= 500 for _, t in lines if t.startswith("Room detail "))
    assert sum(len(s) + len(t) + 10 for s, t in lines) <= CAP
    per_source = Counter()
    for s, t in lines:
        per_source[s.rsplit(".", 1)[1]] += len(s) + len(t) + 10
    assert max(per_source.values()) <= CAP // 2
    assert merged_lines({}, []) == []


def test_keyword_csv_selection_preserves_truth_and_rejects_old_answers():
    name = "Thermal Socks"
    phrases = [name, "Soft wool lining", "Reinforced heel", "Machine washable", "Seamless toe"]
    blocks = [[t, i, False] for i, t in enumerate(phrases)]
    page = {"blocks": blocks, "text": "".join(norm(t) for t in phrases), "h1": [name], "title": name}
    lines = merged_lines({"P1": page}, ["P1"])
    answer = {"page_type": "detail", "name": name, "name_line": 1, "name_kind": "text",
              "main_from": 1, "main_to": 5,
              "candidates": [{"text": t, "kind": "text", "line": i} for i, (_, t) in enumerate(lines[1:], 2)]}
    original_dataset = make_keywords.DATASET
    with tempfile.TemporaryDirectory() as work:
        try:
            dataset = os.path.join(work, "dataset.csv")
            make_keywords.DATASET = dataset
            with open(dataset, "w", newline="") as f:
                make_keywords.csv.writer(f).writerows([
                    ["id", "url", "region"],  # the published dataset: no keywords column yet
                    ["1", "https://example.com/socks", "Europe"]])
            os.mkdir(os.path.join(work, "pages"))
            with gzip.open(make_keywords.page_file(work, "1"), "wt") as f:
                json.dump({"P1": page}, f)
            make_keywords.write_jsonl(os.path.join(work, "check-requests.jsonl"), [{"key": "1", "aliases": {"P1": "P1"}}])
            make_keywords.write_jsonl(os.path.join(work, "check-answers.jsonl"),
                                      [{"key": "1", "answer": {"labels": [{"page": "P1", "label": "real"}]}}])
            path = os.path.join(work, "pick-answers.jsonl")
            make_keywords.write_jsonl(path, [{"key": "1", "answer": answer}])
            with contextlib.redirect_stdout(io.StringIO()):
                make_keywords.select_all(work)
            with open(dataset) as f:
                row = next(make_keywords.csv.DictReader(f))
            assert json.loads(row["keywords"]) == phrases
            assert list(row) == ["id", "url", "keywords", "page_type", "region"]
            assert row["page_type"] == "detail" and row["region"] == "Europe"
            with open(dataset, "rb") as f:
                before = f.read()
            old = {k: v for k, v in answer.items() if k not in ("name_line", "name_kind")}
            make_keywords.write_jsonl(path, [{"key": "1", "answer": old}])
            try:
                make_keywords.select_all(work)
            except SystemExit as e:
                assert "old pick answer format" in str(e)
            else:
                raise AssertionError("Old answers must not silently generate new keywords")
            with open(dataset, "rb") as f:
                assert f.read() == before
        finally:
            make_keywords.DATASET = original_dataset


def test_keyword_html_text_reads_the_scripts_the_visible_text_skips():
    raw = '<p>Shop</p><script>{"tags":["Non GMO","Fat &amp; Free"]}</script>'.encode()
    assert "nongmo" not in page_text(raw) and "nongmo" in raw_text(raw) and "fat&free" in raw_text(raw)


def test_keyword_runs_of_one_api_are_named_by_their_settings():
    runs = [{"provider_name": "MrScraper", "params": {"browserRendering": "true"}},
            {"provider_name": "MrScraper", "params": {}}, {"provider_name": "Zyte API", "params": {}}]
    assert run_names(runs) == ["MrScraper (browserRendering=true)", "MrScraper (default)", "Zyte API"]


def test_keyword_counts_script_text_and_needs_two_apis_pages():
    seen = {"A": [True, False], "B": [False, False], "C": [False, False]}
    anywhere = {"A": [True, True], "B": [True, False], "C": [False, False]}
    hits = combined(seen, anywhere)
    assert hits == {"A": [True, True], "B": [True, False], "C": [False, False]}  # a keyword in a <script> counts
    assert not confirmed(hits)  # the 2nd keyword is on A's page only: the URL is left out, for every API
    assert confirmed(combined(seen, {**anywhere, "C": [False, True]}))


def test_keyword_rate_keeps_the_datasets_mix_of_sub_categories():
    dataset = {f"{c}{s}{i}": {"category": c, "sub category": s}
               for c, subs in (("OTA", {"hotel": 100, "flight": 20}), ("E-commerce", {"clothing": 80, "foods": 40}))
               for s, n in subs.items() for i in range(n)}
    left = [u for u in dataset if not u.startswith("E-commerceclothing") or u.endswith(("0", "1", "2", "3"))]  # 32
    left = [u for u in left if not u.startswith("OTAflight") or u.endswith("0")]  # 2 flight URLs: under 30
    w = {s: round(v, 4) for s, v in weights(left, dataset).items()}
    assert w == {("OTA", "hotel"): 0.5, ("E-commerce", "clothing"): 0.3333, ("E-commerce", "foods"): 0.1667}
    groups = {("OTA", "hotel"): [1, 1], ("E-commerce", "clothing"): [0], ("E-commerce", "foods"): [1, 0],
              ("OTA", "flight"): [0, 0]}
    assert round(rate(groups, w), 4) == round(0.5 * 1 + 0.3333 * 0 + 0.1667 * 0.5, 4)  # flight doesn't count or tilt


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("ok")
