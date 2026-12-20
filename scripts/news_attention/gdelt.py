"""Requests to GDELT's article search (its DOC 2.0 API): matching articles and all monitored articles, day by day.

Free to use with a credit and a link to https://www.gdeltproject.org/. Only counts are requested, never titles.
"""

import json
from datetime import datetime
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API = "https://api.gdeltproject.org/api/v2/doc/doc"
OIL = '("crude oil" OR "oil price" OR "oil prices")'


def request_url(wording, first, last):
    """The address that asks for the daily counts from `first` to `last`, both included, in UTC. GDELT answers per
    day only for a span longer than a week."""
    return f"{API}?" + urlencode({"query": wording, "mode": "timelinevolraw", "format": "json",
                                  "startdatetime": f"{first:%Y%m%d}000000", "enddatetime": f"{last:%Y%m%d}235959"})


def ask(url):
    """One request, never repeated here: the status and text of the answer, a refusal included."""
    request = Request(url, headers={"User-Agent": "MacroEnergyResearchAssistant/0.1"})
    try:
        with urlopen(request, timeout=90) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except HTTPError as error:
        with error:
            return error.code, error.read().decode("utf-8", "replace")


def daily_counts(reply):
    """{day: (matching articles, monitored articles)} from an answer, empty when it holds no figures. A day GDELT
    leaves out, or for which it counts no monitored articles, is absent: it is never a day without news."""
    if not reply.strip():
        return {}
    counts = {}
    for series in json.loads(reply).get("timeline", []):
        for row in series["data"]:
            if row["norm"]:
                counts[datetime.strptime(row["date"], "%Y%m%dT%H%M%SZ").date()] = row["value"], row["norm"]
    return counts
