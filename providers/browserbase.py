"""Browserbase via the Fetch API (POST https://api.browserbase.com/v1/fetch). Country: proxies.geolocation.country (ISO 3166-1 alpha-2, upper case; routes through Browserbase's residential proxies); omitted = no proxy, a direct request from Browserbase's own servers."""

import base64
import json
import os
import urllib.error
import urllib.request

NAME = "Browserbase"
KEYS = ("BROWSERBASE_API_KEY",)
API = "https://api.browserbase.com/v1/fetch"


def fetch(url, country, params, timeout):
    # Fetch has no timeout field (Browserbase gives up after a fixed 60 s with a 504) and no JavaScript rendering.
    # allowRedirects defaults to false, which answers with the 3xx itself; a browser (and MrScraper) follows it.
    payload = {"url": url, "allowRedirects": True}
    for name, value in params.items():
        try:
            payload[name] = json.loads(value)  # true/false, numbers, objects like proxies={"geolocation":{"country":"US","city":"New York"}}
        except ValueError:
            payload[name] = value  # plain strings such as format=markdown
    if country:
        payload["proxies"] = {"geolocation": {"country": country.upper()}}
    req = urllib.request.Request(API, json.dumps(payload).encode(), {
        "X-BB-API-Key": os.environ["BROWSERBASE_API_KEY"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            answer = json.load(resp)
    except urllib.error.HTTPError as e:  # Browserbase's own failures: 400, 401, 402 quota, 429 rate limit, 502 >5 MB, 504 its 60 s timeout
        body = e.read()
        try:
            request_id = json.loads(body).get("id")
        except (ValueError, AttributeError):
            request_id = None
        return e.code, body, ["request id: %s" % request_id] if request_id else []
    content = answer["content"]
    body = base64.b64decode(content) if answer["encoding"] == "base64" else content.encode("utf-8")
    return answer["statusCode"], body, ["request id: " + answer["id"]]
