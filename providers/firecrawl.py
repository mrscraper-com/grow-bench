"""Firecrawl via the v2 Scrape endpoint (POST https://api.firecrawl.dev/v2/scrape, formats ["rawHtml"]). Country: location.country (ISO 3166-1 alpha-2, upper case); omitted = US."""

import json
import os
import urllib.error
import urllib.request

NAME = "Firecrawl"
KEYS = ("FIRECRAWL_API_KEY",)
API = "https://api.firecrawl.dev/v2/scrape"


def fetch(url, country, params, timeout):
    # maxAge 0 forces a live fetch: by default Firecrawl answers from its cache (copies up to 2 days old), same 1 credit.
    payload = {"url": url, "formats": ["rawHtml"], "maxAge": 0, "timeout": 300000}
    if country:
        payload["location"] = {"country": country.upper()}
    for name, value in params.items():
        try:
            payload[name] = json.loads(value)  # true/false, numbers, objects like location={"country":"SG","languages":["en"]}
        except ValueError:
            payload[name] = value  # plain strings such as proxy=enhanced
    req = urllib.request.Request(API, json.dumps(payload).encode(), {
        "Authorization": "Bearer " + os.environ["FIRECRAWL_API_KEY"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, body = resp.status, resp.read()
    except urllib.error.HTTPError as e:  # Firecrawl's own failures (401, 402, 408, 429, 5xx…) carry a JSON body
        status, body = e.code, e.read()
    try:
        answer = json.loads(body)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        return (status if status >= 300 else 599), body, []
    data = answer.get("data") or {}
    meta = data.get("metadata") or {}
    details = ["{}: {}".format(label, value) for label, value in (
        ("code", answer.get("code")),
        ("page error", meta.get("error")),
        ("final URL", meta.get("url") if meta.get("url") != url else None),
        ("proxy", meta.get("proxyUsed")),
        ("scrape id", meta.get("scrapeId") or answer.get("jobId")),
    ) if value]
    if status >= 300:
        return status, body, details
    html, page_status = data.get("rawHtml"), meta.get("statusCode")
    if not answer.get("success") or not isinstance(html, str) or not isinstance(page_status, int):
        return 599, body, details
    return page_status, html.encode("utf-8"), [] if 200 <= page_status < 300 else details
