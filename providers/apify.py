"""Apify via run-sync of the Apify-maintained JSDOM Scraper actor, POST https://api.apify.com/v2/acts/apify~jsdom-scraper/run-sync-get-dataset-items.
Country: proxyConfiguration.apifyProxyCountry (ISO 3166-1 alpha-2, upper case; non-US needs apifyProxyGroups ["RESIDENTIAL"], which fetch() adds); omitted = Apify Proxy auto mode, the account's shared datacenter IPs (US)."""

import base64
import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request

NAME = "Apify"
KEYS = ("APIFY_API_KEY",)
# jsdom-scraper, not cheerio-scraper: same got-scraping/session/retry/proxy layer, but it runs with limited permissions,
# whereas cheerio-scraper needs a one-time "full permissions" approval in Apify Console before the API may start it.
API = "https://api.apify.com/v2/acts/apify~jsdom-scraper/run-sync-get-dataset-items"
LIMITS = "https://api.apify.com/v2/users/me/limits"
# The hook taps the body bytes as the crawler reads them (the page function's `body` is JSDOM's re-serialised DOM),
# and on the last attempt lets a 4xx/5xx page through instead of failing the request, so it keeps its own status.
HOOKS = """[async ({ request, response, crawler }) => {
    const chunks = [];
    const emit = response.emit;
    response.emit = function (event, chunk, ...rest) {
        if (event === 'data') chunks.push(Buffer.from(chunk));
        return emit.call(this, event, chunk, ...rest);
    };
    Object.defineProperty(request, 'rawBody', { value: chunks, configurable: true });
    request.userData.status = response.statusCode;
    if (request.retryCount >= (request.maxRetries ?? crawler.maxRequestRetries)) response.statusCode = 200;
}]"""
PAGE_FUNCTION = """async function pageFunction({ request }) {
    return { status: request.userData.status, body: Buffer.concat(request.rawBody).toString('base64') };
}"""
RUN_OPTIONS = ("timeout", "memory", "build")  # query parameters of the run; any other param goes into the actor input

# APIFY_API_KEY may list several accounts' keys, comma-separated: each is used until its monthly usage runs out.
account = 0
account_lock = threading.Lock()


def _call(url, key, timeout, payload=None):
    req = urllib.request.Request(url, None if payload is None else json.dumps(payload).encode(),
                                 {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:  # 4xx/5xx still carry a body
        return e.code, e.read()


def used_up(key, body):
    """Whether an Apify API error means the account's monthly usage ran out: Apify then refuses new runs, and fails the
    running ones ("Actor run did not succeed") as it refuses their storage calls too."""
    if b"monthly usage" in body.lower():
        return True
    if b"did not succeed" not in body:
        return False
    limits = json.loads(_call(LIMITS, key, 30)[1])["data"]
    return limits["current"]["monthlyUsageUsd"] >= limits["limits"]["maxMonthlyUsageUsd"]


def fetch(url, country, params, timeout):
    global account
    proxy = {"useApifyProxy": True}
    if country:
        proxy["apifyProxyCountry"] = country.upper()
        if country != "us":
            proxy["apifyProxyGroups"] = ["RESIDENTIAL"]  # the account's datacenter IPs are all in the US
    actor_input = {"startUrls": [{"url": url}], "pageFunction": PAGE_FUNCTION, "postNavigationHooks": HOOKS,
                   "proxyConfiguration": proxy}
    query = {"timeout": "300"}  # run timeout in seconds; the endpoint waits at most 300 s for the run anyway
    for name, value in params.items():
        if name in RUN_OPTIONS:
            query[name] = value
        else:
            try:
                actor_input[name] = json.loads(value)  # true/false, numbers, JSON objects
            except ValueError:
                actor_input[name] = value
    keys = os.environ["APIFY_API_KEY"].split(",")
    while True:
        used = account
        status, body = _call(API + "?" + urllib.parse.urlencode(query), keys[used].strip(), timeout, actor_input)
        if status < 300 or not used_up(keys[used].strip(), body):
            break
        if used + 1 == len(keys):  # the answer --stop-on "monthly usage" ends the run at
            return 403, json.dumps({"error": "the monthly usage of every Apify account ran out"}).encode(), []
        with account_lock:  # the other requests refused on the same account don't move it on again
            account = max(account, used + 1)
    try:
        data = json.loads(body)
    except ValueError:  # not JSON: a gateway error page
        return status, body, []
    if status >= 300:  # the Apify API itself failed: {"error": {"type", "message"}}
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict):
            return status, json.dumps({"error": error.get("message"), "type": error.get("type")}).encode(), []
        return status, body, []
    if not data:
        return 599, json.dumps({"error": "the run returned no result"}).encode(), []
    # The scraper stores one item per page, also for a page that failed after its retries (#error).
    item = data[0]
    debug = item.get("#debug") or {}
    errors = debug.get("errorMessages") or []  # one per failed attempt
    final = debug.get("loadedUrl")
    details = ["final URL: " + final] if final and final != url else []
    if not item.get("#error"):
        if errors:
            details.append("attempts: %d, earlier ones failed with: %s" % (len(errors) + 1, errors[-1].split("\n")[0]))
        return item["status"], base64.b64decode(item["body"]), details
    details.append("attempts: %d" % len(errors))
    return 599, json.dumps({"error": errors[-1].split("\n")[0] if errors else "no error message"}).encode(), details
