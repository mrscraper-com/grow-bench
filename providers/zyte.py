"""Zyte API via POST https://api.zyte.com/v1/extract, HTTP request mode (httpResponseBody; -p browserHtml=true for a
browser request). Country: geolocation (alpha-2, upper case); omitted = Zyte picks one per website (US on api.country.is)."""

import base64
import json
import os
import urllib.error
import urllib.request

NAME = "Zyte API"
KEYS = ("ZYTE_API_KEY",)
API = "https://api.zyte.com/v1/extract"  # no timeout field: Zyte gives up after ~200 s on its own


def fetch(url, country, params, timeout):
    req = {"url": url, **{name: typed(text) for name, text in params.items()}}
    if country:
        req["geolocation"] = country.upper()
    if not req.get("browserHtml"):  # browserHtml and httpResponseBody exclude each other
        req.setdefault("httpResponseBody", True)
    auth = base64.b64encode(f"{os.environ['ZYTE_API_KEY']}:".encode()).decode()
    request = urllib.request.Request(API, json.dumps(req).encode(),
                                     {"Authorization": f"Basic {auth}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            status, raw, headers = resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as e:  # Zyte's own failure: {"type", "title", "status", "detail"}
        status, raw, headers = e.code, e.read(), e.headers
    details = [f"request id: {headers['Request-Id']}"] if headers.get("Request-Id") else []
    if status >= 300:
        return status, raw, error_type(raw) + details
    data = json.loads(raw)
    if data.get("url", url) != url:
        details.insert(0, f"final URL: {data['url']}")
    if "statusCode" not in data:  # a 200 without the target's response
        return 599, raw, details
    if "browserHtml" in data:
        return data["statusCode"], data["browserHtml"].encode(), details
    return data["statusCode"], base64.b64decode(data["httpResponseBody"]), details


def typed(text):
    """A -p value as the JSON type Zyte expects: true/false, numbers, arrays and objects; anything else stays a string."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def error_type(raw):
    """Zyte's error type, e.g. /download/temporary-error (a ban it could not get past)."""
    try:
        return [f"type: {json.loads(raw)['type']}"]
    except (ValueError, KeyError, TypeError):
        return []
