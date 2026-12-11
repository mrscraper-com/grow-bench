"""Oxylabs via Web Scraper API (Classic), Realtime (POST https://realtime.oxylabs.io/v1/queries, source "universal").
Country: geo_location (English country name from Oxylabs' list, e.g. "Singapore"); omitted = Oxylabs picks the exit
per request (no fixed default; seen: United Kingdom, Hong Kong)."""

import base64
import json
import os
import urllib.error
import urllib.request

NAME = "Oxylabs"
KEYS = ("OXYLABS_API_KEY",)  # "username:password" of a Web Scraper API user, sent as HTTP Basic auth
API = "https://realtime.oxylabs.io/v1/queries"  # no timeout field: a Realtime connection stays open for up to 150 s

# ISO 3166-1 alpha-2 -> every geo_location value Oxylabs lists at
# https://developers.oxylabs.io/products/web-scraper-api/features/localization/proxy-location
COUNTRIES = {
    "ad": "Andorra", "ae": "United Arab Emirates", "af": "Afghanistan", "ag": "Antigua and Barbuda", "ai": "Anguilla",
    "al": "Albania", "am": "Armenia", "ao": "Angola", "aq": "Antarctica", "ar": "Argentina", "as": "American Samoa",
    "at": "Austria", "au": "Australia", "aw": "Aruba", "ax": "Aaland Islands", "az": "Azerbaijan",
    "ba": "Bosnia and Herzegovina", "bb": "Barbados", "bd": "Bangladesh", "be": "Belgium", "bf": "Burkina Faso",
    "bg": "Bulgaria", "bh": "Bahrain", "bi": "Burundi", "bj": "Benin", "bl": "Saint Barthélemy", "bm": "Bermuda",
    "bn": "Brunei Darussalam", "bo": "Bolivia Plurinational State of", "bq": "Bonaire Sint Eustatius and Saba",
    "br": "Brazil", "bs": "Bahamas", "bt": "Bhutan", "bv": "Bouvet Island", "bw": "Botswana", "by": "Belarus",
    "bz": "Belize", "ca": "Canada", "cc": "Cocos Keeling Islands", "cd": "Congo the Democratic Republic of the",
    "cf": "Central African Republic", "cg": "Congo", "ch": "Switzerland", "ci": "Côte dIvoire", "ck": "Cook Islands",
    "cl": "Chile", "cm": "Cameroon", "cn": "China", "co": "Colombia", "cr": "Costa Rica", "cu": "Cuba",
    "cv": "Cabo Verde", "cw": "Curaçao", "cx": "Christmas Island", "cy": "Cyprus", "cz": "Czechia", "de": "Germany",
    "dj": "Djibouti", "dk": "Denmark", "dm": "Dominica", "do": "Dominican Republic", "dz": "Algeria", "ec": "Ecuador",
    "ee": "Estonia", "eg": "Egypt", "eh": "Western Sahara", "er": "Eritrea", "es": "Spain", "et": "Ethiopia",
    "fi": "Finland", "fj": "Fiji", "fk": "Falkland Islands [Malvinas]", "fm": "Micronesia Federated States of",
    "fo": "Faroe Islands", "fr": "France", "ga": "Gabon", "gb": "United Kingdom", "gd": "Grenada", "ge": "Georgia",
    "gf": "French Guiana", "gg": "Guernsey", "gh": "Ghana", "gi": "Gibraltar", "gl": "Greenland", "gm": "Gambia",
    "gn": "Guinea", "gp": "Guadeloupe", "gq": "Equatorial Guinea", "gr": "Greece",
    "gs": "South Georgia and the South Sandwich Islands", "gt": "Guatemala", "gu": "Guam", "gw": "Guinea-Bissau",
    "gy": "Guyana", "hk": "Hong Kong", "hm": "Heard Island and McDonald Islands", "hn": "Honduras", "hr": "Croatia",
    "ht": "Haiti", "hu": "Hungary", "id": "Indonesia", "ie": "Ireland", "il": "Israel", "im": "Isle of Man",
    "in": "India", "io": "British Indian Ocean Territory", "iq": "Iraq", "ir": "Iran Islamic Republic of",
    "is": "Iceland", "it": "Italy", "je": "Jersey", "jm": "Jamaica", "jo": "Jordan", "jp": "Japan", "ke": "Kenya",
    "kg": "Kyrgyzstan", "kh": "Cambodia", "ki": "Kiribati", "km": "Comoros", "kn": "Saint Kitts and Nevis",
    "kr": "Korea", "kw": "Kuwait", "ky": "Cayman Islands", "kz": "Kazakhstan",
    "la": "Lao Peoples Democratic Republic", "lb": "Lebanon", "lc": "Saint Lucia", "li": "Liechtenstein",
    "lk": "Sri Lanka", "lr": "Liberia", "ls": "Lesotho", "lt": "Lithuania", "lu": "Luxembourg", "lv": "Latvia",
    "ly": "Libya", "ma": "Morocco", "mc": "Monaco", "md": "Moldova Republic of", "me": "Montenegro",
    "mf": "Saint Martin French part", "mg": "Madagascar", "mh": "Marshall Islands",
    "mk": "Republic of North Macedonia", "ml": "Mali", "mm": "Myanmar", "mn": "Mongolia", "mo": "Macao",
    "mp": "Northern Mariana Islands", "mq": "Martinique", "mr": "Mauritania", "ms": "Montserrat", "mt": "Malta",
    "mu": "Mauritius", "mv": "Maldives", "mw": "Malawi", "mx": "Mexico", "my": "Malaysia", "mz": "Mozambique",
    "na": "Namibia", "nc": "New Caledonia", "ne": "Niger", "nf": "Norfolk Island", "ng": "Nigeria", "ni": "Nicaragua",
    "nl": "Netherlands", "no": "Norway", "np": "Nepal", "nr": "Nauru", "nu": "Niue", "nz": "New Zealand",
    "om": "Oman", "pa": "Panama", "pe": "Peru", "pf": "French Polynesia", "pg": "Papua New Guinea",
    "ph": "Philippines", "pk": "Pakistan", "pl": "Poland", "pm": "Saint Pierre and Miquelon", "pn": "Pitcairn",
    "pr": "Puerto Rico", "ps": "Palestine State of", "pt": "Portugal", "pw": "Palau", "py": "Paraguay", "qa": "Qatar",
    "re": "Réunion", "ro": "Romania", "rs": "Serbia", "ru": "Russia", "rw": "Rwanda", "sa": "Saudi Arabia",
    "sb": "Solomon Islands", "sc": "Seychelles", "sd": "Sudan", "se": "Sweden", "sg": "Singapore",
    "sh": "Saint Helena Ascension and Tristan da Cunha", "si": "Slovenia", "sj": "Svalbard and Jan Mayen",
    "sk": "Slovakia", "sl": "Sierra Leone", "sm": "San Marino", "sn": "Senegal", "so": "Somalia", "sr": "Suriname",
    "ss": "South Sudan", "st": "Sao Tome and Principe", "sv": "El Salvador", "sx": "Sint Maarten Dutch part",
    "sy": "Syrian Arab Republic", "sz": "Eswatini", "tc": "Turks and Caicos Islands", "td": "Chad",
    "tf": "French Southern Territories", "tg": "Togo", "th": "Thailand", "tj": "Tajikistan", "tk": "Tokelau",
    "tl": "Timor-Leste", "tm": "Turkmenistan", "tn": "Tunisia", "to": "Tonga", "tr": "Turkey",
    "tt": "Trinidad and Tobago", "tv": "Tuvalu", "tw": "Taiwan Province of China",
    "tz": "Tanzania United Republic of", "ua": "Ukraine", "ug": "Uganda",
    "um": "United States Minor Outlying Islands", "us": "United States", "uy": "Uruguay", "uz": "Uzbekistan",
    "va": "Holy See", "vc": "Saint Vincent and the Grenadines", "ve": "Venezuela Bolivarian Republic of",
    "vg": "Virgin Islands British", "vi": "Virgin Islands U.S.", "vn": "Vietnam", "vu": "Vanuatu",
    "wf": "Wallis and Futuna", "ws": "Samoa", "ye": "Yemen", "yt": "Mayotte", "za": "South Africa", "zm": "Zambia",
    "zw": "Zimbabwe",
}


def fetch(url, country, params, timeout):
    req = {"source": "universal", "url": url, **{name: typed(text) for name, text in params.items()}}
    if country:
        if country not in COUNTRIES:
            raise ValueError(f"Oxylabs has no geo_location for country code {country!r}")
        req["geo_location"] = COUNTRIES[country]
    auth = base64.b64encode(os.environ["OXYLABS_API_KEY"].encode()).decode()
    request = urllib.request.Request(API, json.dumps(req).encode(), {
        "Authorization": f"Basic {auth}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            status, headers, raw = resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:  # Oxylabs' own failure: 400, 401, 403, 429, 524…
        status, headers, raw = e.code, e.headers, e.read()
    details = [f"job id: {headers['x-oxylabs-job-id']}"] if headers.get("x-oxylabs-job-id") else []
    if not 200 <= status < 300:
        return status, raw, details
    try:
        result = json.loads(raw)["results"][0]
        code, content = result["status_code"], result["content"].encode()
    except (ValueError, LookupError, TypeError, AttributeError):  # a 2xx without the target's page
        return 599, raw, details
    if result.get("url", url) != url:  # the URL after redirects
        details.append(f"final URL: {result['url']}")
    if code >= 600:  # Oxylabs gave up (612 internal error, 613 faulted after retries): empty content, job "faulted"
        return 599, json.dumps({"message": f"Oxylabs could not get the page (status {code})"}).encode(), details
    return code, content, details


def typed(text):
    """A -p value as its JSON type (true/false, numbers, arrays such as context); anything else stays a string."""
    try:
        return json.loads(text)
    except ValueError:
        return text
