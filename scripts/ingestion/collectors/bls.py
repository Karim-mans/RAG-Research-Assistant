"""Monthly US consumer price indexes from the Bureau of Labor Statistics' public data API. No key is needed.

Numbers only: no place that carries the text of the CPI release may be read by this collector, as docs/ingestion.md
records. The release PDFs collected before 2026-12 stay in the archive.
"""

import json
from pathlib import Path
import re
from urllib.parse import urljoin

from ..common import endpoints, source_entry
from ..storage import asset_path

# The most years the API returns for one request without a key.
MAX_YEARS = 10
# What BLS writes for a month it has no figure for, with a footnote that says why.
NO_FIGURE = "-"
INDEX_VALUE = re.compile(r"\d+(\.\d+)?")


def parse(raw, code):
    """The one series in a reply. BLS answers a refused request with status 200 and its reason in `message`."""
    payload = json.loads(raw)
    items = (payload.get("Results") or {}).get("series") or []
    if payload.get("status") != "REQUEST_SUCCEEDED" or [item["seriesID"] for item in items] != [code] \
            or not items[0]["data"]:
        raise ValueError(f"BLS returned no figures for {code}: {payload.get('status')} {payload.get('message')}")
    return items[0]


def monthly_values(found):
    """{YYYY-MM: index, or None where BLS published no figure}, as for October 2025, which is never filled in."""
    values = {}
    for item in found["data"]:
        month = f"{item['year']}-{item['period'].removeprefix('M')}"
        if item["value"] != NO_FIGURE and not INDEX_VALUE.fullmatch(item["value"]):
            raise ValueError(f"BLS returned {item['value']!r} for {found['seriesID']} in {month}.")
        values[month] = None if item["value"] == NO_FIGURE else float(item["value"])
    return values


def saved_copy(run, url):
    """The file last saved from this address, or None if there is none here."""
    row = run.db.execute("SELECT local_path FROM source_assets WHERE source_id='bls' AND url=? "
                         "ORDER BY retrieved_at DESC LIMIT 1", (url,)).fetchone()
    path = asset_path(row[0], run.data_dir) if row else None
    return path.read_bytes() if path and path.is_file() else None


def collect(run):
    api = endpoints("bls")["Check figures"]
    # An automatic run asks for the whole coverage again, since BLS can correct earlier months. The year before gives
    # the first yearly rates their base.
    first_year = (run.reconcile_since or run.since).year - 1
    for code in source_entry("bls")["series_ids"]:
        for start in range(first_year, run.until.year + 1, MAX_YEARS):
            end = min(start + MAX_YEARS - 1, run.until.year)
            url = urljoin(api, code) + f"?startyear={start}&endyear={end}"
            raw = run.read(url)
            found = parse(raw, code)
            run.processed += len(monthly_values(found))  # also refuses a figure that is not a number
            # Every reply states how long it took, so the bytes differ even when no figure does.
            saved = saved_copy(run, url)
            if saved is None or parse(saved, code) != found:
                run.asset("bls", "index_series", url, raw, Path("research_sources/bls"), code + ".json", series_id=code)
