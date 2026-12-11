"""Decodo via Site Unblocker (HTTPS proxy unblock.decodo.com:60000; DECODO_API_KEY is its base64 user:password),
fetched with curl. Country: X-SU-Geo header (full country name, e.g. "Singapore"); omitted = a location Decodo picks."""

import json
import os
import re
import subprocess
import tempfile

NAME = "Decodo"
KEYS = ("DECODO_API_KEY",)
PROXY = "http://unblock.decodo.com:60000"  # no timeout setting: the unblocker answers 408 when it gives up
# Spelling of Decodo's geo list (help.decodo.com/docs/web-data-api-scrape-localisation): the benchmark's markets.
COUNTRIES = {
    "us": "United States", "ca": "Canada", "mx": "Mexico", "br": "Brazil", "ar": "Argentina", "cl": "Chile",
    "co": "Colombia", "pe": "Peru", "ec": "Ecuador", "gb": "United Kingdom", "de": "Germany", "fr": "France",
    "nl": "Netherlands", "es": "Spain", "it": "Italy", "pt": "Portugal", "pl": "Poland", "tr": "Turkey",
    "ae": "United Arab Emirates", "sa": "Saudi Arabia", "qa": "Qatar", "eg": "Egypt", "ma": "Morocco",
    "sg": "Singapore", "id": "Indonesia", "my": "Malaysia", "th": "Thailand", "ph": "Philippines", "vn": "Viet Nam",
    "jp": "Japan", "kr": "Korea", "tw": "Taiwan", "hk": "Hong Kong", "au": "Australia", "nz": "New Zealand",
}


def quoted(text):
    """A curl config-file string."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def fetch(url, country, params, timeout):
    headers = dict(params)  # -p X-SU-Headless=html…
    if country:
        if country not in COUNTRIES:
            raise ValueError(f"no Decodo country name for {country!r}")
        headers["X-SU-Geo"] = COUNTRIES[country]
    # Python's HTTP client lost the end of most pages through this proxy when 10 ran at once; curl got all of them.
    # The config goes in on stdin so the credentials stay out of the process list.
    config = f"proxy-header = {quoted('Proxy-Authorization: Basic ' + os.environ['DECODO_API_KEY'])}\n"
    config += "".join(f"header = {quoted(name + ': ' + value)}\n" for name, value in headers.items())
    with tempfile.TemporaryDirectory() as tmp:
        body_file, head_file = os.path.join(tmp, "body"), os.path.join(tmp, "head")
        # -k: the unblocker re-signs HTTPS pages with its own certificate; -L follows the site's redirects
        done = subprocess.run(["curl", "-sS", "-k", "-L", "-K", "-", "-x", PROXY, "--max-time", str(max(1, int(timeout))),
                               "-D", head_file, "-o", body_file, "-w", "%{http_code} %{url_effective}", url],
                              input=config.encode(), capture_output=True)
        if done.returncode:  # timeout (28), cut-off transfer (18), refused tunnel (56)…
            raise OSError(f"curl exit {done.returncode}: {done.stderr.decode('utf-8', 'replace').strip()}")
        with open(body_file, "rb") as f:
            body = f.read()
        with open(head_file, encoding="latin-1") as f:
            last = re.split(r"\r?\n\r?\n", f.read().strip())[-1]  # the final response, after the tunnel and redirects
    code, _, final = done.stdout.decode().partition(" ")
    task = re.search(r"(?im)^x-task-id:\s*(\S+)", last)
    extra = ([f"final URL: {final}"] if final and final != url else []) + ([f"task id: {task[1]}"] if task else [])
    if body[:1] == b"{":  # the unblocker reports its own failures as 200 + {"status": "failed", "message": …}
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if isinstance(data, dict) and data.get("status") == "failed":
            return 599, body, extra + ([f"task id: {data['task_id']}"] if data.get("task_id") and not task else [])
    return int(code), body, extra
