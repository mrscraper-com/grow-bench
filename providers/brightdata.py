"""Bright Data via Web Unlocker API, POST https://api.brightdata.com/request (format "raw"). Country: country (ISO 3166-1 alpha-2, lowercase); omitted = no fixed location, Bright Data picks the exit country per target.
BRIGHTDATA_PROXY (http://user:pass@host:port) sends our calls to Bright Data through that proxy, for when Bright Data refuses our own IP.
-p async=true submits the page (POST /unblocker/req) and polls GET /unblocker/get_result instead, so no call stays open
while Bright Data works: for proxies that cut connections left idle for ~30 s."""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

NAME = "Bright Data"
KEYS = ("BRIGHTDATA_API_KEY",)  # optional: BRIGHTDATA_ZONE (else looked up once), BRIGHTDATA_PROXY

API = "https://api.brightdata.com"
POLL = 3  # seconds between get_result calls in async mode
_zone = None
_zone_lock = threading.Lock()


def _call(path, key, timeout, payload=None):
    req = urllib.request.Request(API + path, None if payload is None else json.dumps(payload).encode(),
                                 {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    proxy = os.environ.get("BRIGHTDATA_PROXY")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:  # 4xx/5xx still carry a body
        return e.code, e.headers, e.read()


def settings():
    """Non-secret settings recorded with a run: the zone, and the proxy our calls go through (never its login)."""
    found = {"zone": os.environ["BRIGHTDATA_ZONE"]} if os.environ.get("BRIGHTDATA_ZONE") else {}
    proxy = urllib.parse.urlsplit(os.environ.get("BRIGHTDATA_PROXY") or "")
    if proxy.hostname:
        exit_country = re.search(r"-country-([a-z]{2})-", proxy.username or "")
        found["client proxy"] = f"{proxy.hostname}:{proxy.port}" + (f" (exit {exit_country[1].upper()})" if exit_country else "")
    return found


def _get_json(path, key, timeout):
    status, _, body = _call(path, key, timeout)
    if status != 200:
        raise RuntimeError(f"Bright Data {path}: HTTP {status} {body[:200].decode('utf-8', 'replace')}")
    return json.loads(body)


def _default_zone(key, timeout):
    """The account's first active Web Unlocker zone without Premium domains (a paid extra), looked up once."""
    global _zone
    with _zone_lock:
        if _zone is None:
            for zone in _get_json("/zone/get_active_zones", key, timeout):
                if zone.get("type") == "unblocker":
                    info = _get_json("/zone?zone=" + urllib.parse.quote(zone["name"]), key, timeout)
                    if not info.get("plan", {}).get("ub_premium"):
                        _zone = zone["name"]
                        break
            else:
                raise RuntimeError("no active Web Unlocker zone without Premium domains; set BRIGHTDATA_ZONE")
        return _zone


def fetch(url, country, params, timeout):
    key = os.environ["BRIGHTDATA_API_KEY"]
    deadline = time.monotonic() + timeout
    params = dict(params)
    asynchronous = params.pop("async", "false") == "true"
    zone = params.pop("zone", None) or os.environ.get("BRIGHTDATA_ZONE") or _default_zone(key, timeout)
    # debug only adds the x-brd-debug header (request id, peer country, render), so a failure can be traced
    payload = {"url": url, "debug": True} if asynchronous else {"zone": zone, "url": url, "format": "raw", "debug": True}
    if country:
        payload["country"] = country
    payload.update(params)
    if "debug" in params:  # the only boolean field; render stays the documented string "true"/"false"
        payload["debug"] = params["debug"] == "true"
    if not asynchronous:
        return _result(*_call("/request", key, max(1.0, deadline - time.monotonic()), payload))
    status, headers, body = _call("/unblocker/req?zone=" + urllib.parse.quote(zone), key, max(1.0, deadline - time.monotonic()), payload)
    if status != 200:  # refused at submit: bad key, zone or URL
        return _result(status, headers, body)
    response_id = json.loads(body)["response_id"]
    poll = f"/unblocker/get_result?response_id={urllib.parse.quote(response_id)}&zone={urllib.parse.quote(zone)}"
    while True:
        time.sleep(POLL)
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Bright Data result still pending after {timeout:.0f}s (response id {response_id})")
        status, headers, body = _call(poll, key, max(1.0, deadline - time.monotonic()))
        if status != 202:  # 202 = still working
            break
    if status != 200 and not headers.get("x-brd-status-code"):  # get_result's own failure, not the site's answer
        failure = f"get_result HTTP {status}: {body[:200].decode('utf-8', 'replace')}"
        return 599, json.dumps({"error": failure}).encode(), [f"response id: {response_id}"]
    status, body, details = _result(status, headers, body)
    return status, body, details + [f"response id: {response_id}"]


def _result(status, headers, body):
    """(status, body, details) of a Bright Data answer: the site's page and status, or Bright Data's own failure."""
    # Past the API's own checks (key, zone, URL) the answer is 200 and the result's status is in x-brd-status-code;
    # x-brd-error (unlocker) or x-brd-err-msg (proxy layer) marks Bright Data's failure, otherwise it is the target's page.
    status = int(headers.get("x-brd-status-code") or status)
    error = headers.get("x-brd-error") or headers.get("x-brd-err-msg")
    code = headers.get("x-brd-error-code") or headers.get("x-brd-err-code")
    debug = dict(p.split("=", 1) for p in (headers.get("x-brd-debug") or "").split("; ") if "=" in p)
    details = [f"error code: {code}"] if code else []
    if debug:
        details.append(" · ".join(f"{label}: {debug[name]}" for name, label in
                                  (("req_id", "request id"), ("peer_country", "peer country"), ("render", "rendered"))
                                  if debug.get(name)))
    if error:
        if 200 <= status < 300:
            status = 599
        if not body.strip():
            body = json.dumps({"error": error}).encode()
    return status, body, details
