"""MrScraper via Scrape HTML (GET https://api.mrscraper.com/?url=…&html=true). Country: geoCode (alpha-2); omitted = us."""

import os
import urllib.error
import urllib.parse
import urllib.request

NAME = "MrScraper"
KEYS = ("MRSCRAPER_API_TOKEN",)
API = "https://api.mrscraper.com/"


def fetch(url, country, params, timeout):
    query = {"url": url, "html": "true", **params}
    if country:
        query["geoCode"] = country
    req = urllib.request.Request(f"{API}?{urllib.parse.urlencode(query)}",
                                 headers={"x-api-token": os.environ["MRSCRAPER_API_TOKEN"]})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), details(url, resp.headers)
    except urllib.error.HTTPError as e:  # 4xx/5xx still carry a body
        return e.code, e.read(), details(url, e.headers)


def details(url, headers):
    """What MrScraper's response headers add about a failure."""
    lines = []
    resolved = headers.get("mrscraper-resolved-url")
    if resolved and resolved != url:
        lines.append(f"resolved URL: {resolved}")
    meta = [f"{name}: {value}" for name, key in (("attempts", "mrscraper-attempts"), ("trace id", "mrscraper-trace-id"))
            if (value := headers.get(key))]
    if meta:
        lines.append(" · ".join(meta))
    return lines
