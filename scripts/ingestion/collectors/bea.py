"""Monthly US PCE price indexes from the Bureau of Economic Analysis' data API: NIPA Table 2.8.4 (2017=100, seasonally
adjusted), of which only PCE (DPCERG) and PCE excluding food and energy (DPCCRG) are kept. PCE inflation is the measure
the Federal Reserve's projections are about.

BEA revises earlier months. A copy of the reply is saved whenever one of the kept figures differs from the last copy's,
so each copy's retrieval day is the day its values were first seen, and the first and the latest value of a month are
read from the copies in order (scripts/economy/inflation.py). No archive table holds the values themselves.

The API needs a free key (https://apps.bea.gov/api/signup/) in BEA_API_KEY. It travels in the request's address, and
BEA repeats it in every reply's list of request parameters, so it is taken out of the reply before anything is read or
saved, and kept out of the saved address and every error. A request without a valid key gets status 200 and an empty
body; other errors come with status 200 too, inside the reply.
"""

from itertools import pairwise
import json
import os
from pathlib import Path
import re
from urllib.parse import urlencode

from ..common import endpoints, fetch
from ..storage import asset_path

SOURCE = "bea"
KEY_SETTING = "BEA_API_KEY"
TABLE = "T20804"
# The table's own note must state this base and adjustment: a rebased table would not join the copies saved before.
TABLE_NOTE = "[Index numbers, 2017=100; seasonally adjusted]"
# Each series kept, by code, and the line BEA gives it. The line numbers are not relied on.
SERIES = {"DPCERG": "Personal consumption expenditures (PCE)", "DPCCRG": "PCE excluding food and energy"}
# Years before the coverage start's: the Fed's projections from March 2025 are about 2025, whose fourth-quarter rate
# needs 2024, and 2024's own rate needs 2023.
YEARS_BEFORE = 2
MONTH = re.compile(r"(\d{4})M(\d{2})")
NUMBER = re.compile(r"\d+(\.\d+)?")
HIDDEN = "[key]"
MAX_BYTES = 1_500_000  # about four times the reply of December 2026, which grows by some 90 KB a year

# In all of the table, January 1959 to October 2026, neither series moved more than 1.23% in a month (up in March 1980;
# the largest fall is 1.18%, in November 2008).
MAX_MONTHLY_CHANGE = 0.03


def api_request(first_year, last_year):
    """The query for the table's monthly values over those years, without the key: what is saved and shown."""
    years = ",".join(str(year) for year in range(first_year, last_year + 1))
    query = [("method", "GetData"), ("DataSetName", "NIPA"), ("TableName", TABLE), ("Frequency", "M"),
             ("Year", years), ("ResultFormat", "JSON")]
    return urlencode(query, safe=",")


def download(read, request, key):
    """The reply with the key taken out."""
    try:
        raw = read(f"{endpoints(SOURCE)['API']}?{urlencode({'UserID': key})}&{request}")
    except Exception as error:
        # Raised afresh, without the original, so that no message or traceback can carry the key.
        reason = re.sub(re.escape(key), HIDDEN, f"{type(error).__name__}: {error}", flags=re.IGNORECASE)
    else:
        return without_key(raw, key)
    raise RuntimeError(f"BEA's data API did not answer {request} ({reason})")


def without_key(raw, key):
    """The reply with every copy of the key replaced. BEA echoes it as USERID; one echoed in any other form stops the
    run, since it could not be taken out."""
    raw = re.sub(re.escape(key.encode()), HIDDEN.encode(), raw, flags=re.IGNORECASE)
    try:
        params = json.loads(raw)["BEAAPI"]["Request"]["RequestParam"]
        echoed = [p["ParameterValue"] for p in params if p["ParameterName"].upper() == "USERID"]
    except (ValueError, KeyError, TypeError):
        return raw  # not a reply with its request: parse says what it is
    if any(value != HIDDEN for value in echoed):
        raise ValueError("BEA's reply repeats the key in a form not recognised, so nothing of it is kept.")
    return raw


def parse(raw):
    """{series code: {YYYY-MM: index}} for the kept series, refusing a reply without them."""
    if len(raw) > MAX_BYTES:
        raise ValueError(f"BEA's data API gave {len(raw):,} bytes, over {MAX_BYTES:,}.")
    if not raw.strip():
        raise ValueError("BEA's data API gave an empty reply, as it does when the key is missing or not activated.")
    try:
        reply = json.loads(raw)["BEAAPI"]
        results = reply.get("Results") or {}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError(f"BEA's data API gave something that is not its JSON reply: {raw[:80]!r}") from None
    error = reply.get("Error") or (results.get("Error") if isinstance(results, dict) else None)
    if error or not isinstance(results, dict):
        raise ValueError(f"BEA's data API refused the request: {describe(error or results)}")
    notes = [note.get("NoteText", "") for note in results.get("Notes") or [] if note.get("NoteRef") == TABLE]
    if not any(TABLE_NOTE in note for note in notes):
        raise ValueError(f"BEA's table {TABLE} is not stated as {TABLE_NOTE}: {notes}")
    figures = {code: {} for code in SERIES}
    for row in results.get("Data") or []:
        code = row.get("SeriesCode")
        if code not in SERIES:
            continue
        if row.get("LineDescription") != SERIES[code] or row.get("TableName") != TABLE:
            raise ValueError(f"BEA's {code} is {row.get('LineDescription')!r} in {row.get('TableName')}, "
                             f"not {SERIES[code]!r} in {TABLE}.")
        month = MONTH.fullmatch(row.get("TimePeriod") or "")
        value = (row.get("DataValue") or "").replace(",", "")
        period = f"{month[1]}-{month[2]}" if month else row.get("TimePeriod")
        if not month or not NUMBER.fullmatch(value) or period in figures[code]:
            raise ValueError(f"BEA returned {row.get('DataValue')!r} for {code} in {period}, or that month twice.")
        figures[code][period] = float(value)
    if lacking := [code for code, values in figures.items() if not values]:
        raise ValueError(f"BEA's table {TABLE} has no rows for {', '.join(lacking)}.")
    for code, values in figures.items():
        months = sorted(values)
        for before, after in pairwise(months):
            if abs(values[after] - values[before]) > MAX_MONTHLY_CHANGE * values[before]:
                raise ValueError(f"BEA's {code} goes from {values[before]} in {before} to {values[after]} in {after}, "
                                 f"over {MAX_MONTHLY_CHANGE:.0%}, so nothing of the reply is kept.")
    return figures


def describe(error):
    errors = error if isinstance(error, list) else [error]
    return "; ".join(f"{e.get('APIErrorCode')} {e.get('APIErrorDescription')}" if isinstance(e, dict) else str(e)
                     for e in errors)[:300]


def saved_copy(run):
    """The copy of the table saved last, whatever years it was asked for, or None if there is none here. A new year
    or a run by hand changes the address but no figure, and saves nothing."""
    row = run.db.execute("SELECT local_path FROM source_assets WHERE source_id=? AND metadata_json->>'$.series_id'=? "
                         "ORDER BY retrieved_at DESC LIMIT 1", (SOURCE, TABLE)).fetchone()
    path = asset_path(row[0], run.data_dir) if row else None
    return path.read_bytes() if path and path.is_file() else None


def key():
    value = os.getenv(KEY_SETTING, "").strip()
    if not value:
        raise ValueError(f"{KEY_SETTING} is not set: BEA's data API needs a free key (https://apps.bea.gov/api/signup/).")
    return value


def collect(run):
    """One request for every month from YEARS_BEFORE years before the coverage start (an automatic run asks for the
    whole coverage again, as BEA revises earlier months) through the end of the window."""
    request = api_request((run.reconcile_since or run.since).year - YEARS_BEFORE, run.until.year)
    raw = download(run.read, request, key())
    figures = parse(raw)
    run.processed += sum(len(values) for values in figures.values())
    url = f"{endpoints(SOURCE)['API']}?{request}"
    # Every reply states when it was made, so the bytes differ even when no figure does.
    saved = saved_copy(run)
    if saved is None or parse(saved) != figures:
        run.asset(SOURCE, "index_series", url, raw, Path("research_sources/bea"), TABLE + ".json", series_id=TABLE)


def dry_run(read, first_year, last_year):
    """Print what one request would bring and keep. Nothing is saved."""
    request = api_request(first_year, last_year)
    raw = download(read, request, key())
    figures = parse(raw)
    rows = json.loads(raw)["BEAAPI"]["Results"]["Data"]
    print(f"1 request, {len(raw):,} bytes, {len(rows):,} rows; kept:")
    for code, values in figures.items():
        print(f"  {code} ({SERIES[code]}): {len(values)} months, {min(values)} to {max(values)}")


if __name__ == "__main__":
    from datetime import date

    from scripts.sources.registry import REGISTRY

    start = date.fromisoformat(json.loads(REGISTRY.read_text())["coverage_start"])
    dry_run(fetch, start.year - YEARS_BEFORE, date.today().year)
