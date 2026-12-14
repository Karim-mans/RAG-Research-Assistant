"""Bank of England Database series: Bank Rate and related interest rates, published under the Open Government Licence.

The Bank's legal page (https://www.bankofengland.co.uk/legal, read 2026-12-14) puts data in the Database under the
OGL v3.0, except "selected exchange rate data and series" that the Bank reproduces under licence from third parties,
and data on monetary financial institutions in the Isle of Man, Guernsey and Jersey, which belong to those
islands' regulators. The minutes and summaries are a separate source (`boe`) and are not covered.

Only the series listed below are collected. Exchange rate series and Crown Dependency data are refused: by code
before downloading, and by the Bank's own series description after.

Each run downloads from the start of the year 90 days before the window opens (never before the registry's
coverage start), so monthly values published weeks after their month, and revisions to them, are caught after New
Year. Each series is saved as one document per calendar year whose table holds its observations, so every row becomes a
table passage headed by the series name, which keyword and dense search match. Bank Rate is published for every
business day; it is saved as the dates it changed, so the document changes only when the rate does. A document is
saved again only when its rows change, dated the day the collector found the new values (the window's end, if that
is earlier). Like a new workbook edition, a changed year is a new snapshot; the earlier ones stay in the archive.
"""

import csv
from datetime import date, datetime, timedelta
from io import StringIO
import json
import re

from ..common import document, endpoints
from ..storage import ROOT

# Code: why it is collected. Every code is a Bank-compiled interest rate under the OGL.
SERIES = {
    "IUDBEDR": "Official Bank Rate, the MPC's policy rate; saved as the dates it changed.",
    "IUMASOIA": "Monthly average SONIA, the overnight market rate that follows Bank Rate.",
    "IUMMNPY": "End-month 10-year gilt nominal par yield, the longer-term rate markets expect.",
    "IUMBV34": "Quoted 2-year fixed mortgage rate (75% LTV), how Bank Rate reaches new borrowers.",
    "IUMBV42": "Quoted 5-year fixed mortgage rate (75% LTV), the other common fixed term.",
    "IUMTLMV": "Quoted revert-to (standard variable) mortgage rate, paid when a fixed deal ends.",
    "CFMHSDE": "Average rate on all loans secured on dwellings, what households pay across the mortgage stock.",
}
# Saved as the dates the value changed instead of every business day.
CHANGES_ONLY = {"IUDBEDR"}

# Late monthly values and revisions to last year are re-read for this long after New Year.
LOOKBACK = timedelta(days=90)
# The Database's exchange rate series all have codes starting XU (spot rates and effective exchange rate indices).
EXCHANGE_RATE_PREFIX = "XU"
THIRD_PARTY_WORDS = re.compile(r"exchange rate|spot rate|isle of man|guernsey|jersey|crown dependenc", re.IGNORECASE)

# Seconds between requests to the Bank's website.
REQUEST_INTERVAL = 2


class ThirdPartySeries(ValueError):
    """A series the Bank reproduces under licence from a third party, which the OGL does not cover."""


def series_url(code, since, until):
    """The CSV download of one series with its description, for an inclusive date range."""
    return endpoints("boe_database")["Series URL template"].format(
        series_id=code, since=f"{since:%d/%b/%Y}", until=f"{until:%d/%b/%Y}")


def refuse_third_party(code, description=""):
    if code.upper().startswith(EXCHANGE_RATE_PREFIX) or THIRD_PARTY_WORDS.search(description):
        raise ThirdPartySeries(f"{code} ({description or 'exchange rate series'}) is third-party data that the Bank "
                               "excludes from the Open Government Licence; it is not collected.")


def parse(raw, code):
    """The series description and its (date, value) observations from a CSV download with titles (CSVF=TT)."""
    text = raw.decode("utf-8-sig")
    blocks = [block for block in re.split(r"\r?\n\s*\r?\n", text.strip()) if block.strip()]
    if len(blocks) != 2 or not blocks[0].startswith("SERIES,DESCRIPTION"):
        raise ValueError(f"The response for {code} is not a Bank of England Database download.")
    header, *series = list(csv.reader(StringIO(blocks[0])))
    descriptions = {row[0]: ",".join(row[1:]).strip() for row in series if row}
    header, *rows = list(csv.reader(StringIO(blocks[1])))
    if header != ["DATE", code] or code not in descriptions:
        raise ValueError(f"The download for {code} holds other series: {header}")
    observations = [(datetime.strptime(day, "%d %b %Y").date(), value.strip()) for day, value in rows if value.strip()]
    if not observations:
        raise ValueError(f"No observations for {code}.")
    return descriptions[code], observations


def download(read, code, since, until):
    """Download and parse one series, refusing third-party data before and after the request.

    Returns the description, the observations and the downloaded bytes."""
    refuse_third_party(code)
    raw = read(series_url(code, since, until))
    description, observations = parse(raw, code)
    refuse_third_party(code, description)
    return description, observations, raw


def changes(observations):
    """The first observation and each one whose value differs from the one before."""
    return [obs for i, obs in enumerate(observations) if i == 0 or obs[1] != observations[i - 1][1]]


def cell(text, element="td"):
    return {"text": text, "element": element, "rowspan": "1", "colspan": "1"}


def year_document(code, description, year, observations, day, download_url):
    """One year of a series as a document with a two-column table: date and value in per cent."""
    rows = changes(observations) if code in CHANGES_ONLY else observations
    name = re.sub(r"\s*\(in percent\)", "", description)
    title = f"{name} ({code}), {year} · Bank of England Database"
    url = series_url(code, date(year, 1, 1), date(year, 12, 31))
    doc = document("boe_database", url, title, day, "statistical_series")
    doc["paragraphs"] = [f"{name} ({code}), per cent, {year}, from the Bank of England Database."]
    if code in CHANGES_ONLY:
        doc["paragraphs"].append(f"Each row is the date a new rate took effect; the rate applies until the next row. "
                                 f"The first row is the rate on the first business day of {year}.")
    doc["tables"] = [{"ordinal": 1, "caption": f"{name} ({code}), per cent",
                      "rows": [[cell("Date", "th"), cell("Per cent", "th")],
                               *([cell(f"{obs_day:%d %b %Y}"), cell(value)] for obs_day, value in rows)]}]
    doc["metadata"].update(document_id=f"boe_database:{code}:{year}", series_id=code, language="en-gb",
                           publisher_document_type="Database series", raw_media_type="text/csv",
                           download_url=download_url)
    return doc


def unchanged(db, doc):
    """True if the latest saved snapshot of this document has the same title, text and rows."""
    saved = db.execute("""SELECT document_json FROM snapshots WHERE document_json->>'$.metadata.document_id'=?
                          ORDER BY id DESC LIMIT 1""", (doc["metadata"]["document_id"],)).fetchone()
    if not saved:
        return False
    saved = json.loads(saved[0])
    return all(saved.get(key) == doc[key] for key in ("title", "paragraphs", "tables"))


def collect(run):
    """Save each series year, from shortly before the window through its end, that is new or has changed."""
    # The Database does not date its revisions, so a new or changed year is dated the day it was found.
    found = min(run.until, date.today())
    coverage = date.fromisoformat(json.loads((ROOT / "sources.json").read_text())["coverage_start"])
    start = max(date((run.since - LOOKBACK).year, 1, 1), coverage)
    for code in SERIES:
        description, observations, raw = download(run.read, code, start, run.until)
        for year in sorted({obs_day.year for obs_day, _ in observations}):
            doc = year_document(code, description, year, [obs for obs in observations if obs[0].year == year], found,
                                series_url(code, start, run.until))
            if unchanged(run.db, doc):
                run.processed += 1
                continue
            run.save(doc, raw)
