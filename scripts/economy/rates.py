"""Write the Interest rates page's file (rates.json) from the archive: UK Bank Rate and what independent forecasters
expected it to be, and the US target range and what Federal Reserve officials projected. Format: docs/forecast-files.md.

Bank Rate comes from the Bank of England Database, which the Bank publishes under the Open Government Licence; its
minutes, summaries and Monetary Policy Reports are another source (`boe`), whose reuse needs the Bank's permission, and
nothing here reads them. The forecasts are the averages and ranges HM Treasury collects. Each value carries the file it
was read from.

The US rate is the Federal Reserve's target range for the federal funds rate, as each policy statement held sets it, and
its middle; the projections are those `fed_projections` read from the meetings' pages. The two parts share nothing.
"""

from datetime import datetime
from fractions import Fraction
from itertools import pairwise
import json
import re

from scripts.deploy.permitted import RATES as FILE
from scripts.economy import accuracy, fed_projections
from scripts.economy.forecast_rules import RULES
from scripts.economy.inflation import newest_forecasts, write_parts

FORMAT = "rates/1"
BANK_RATE = "IUDBEDR"
BANK_RATE_SOURCE = "boe_database"  # never "boe", the Bank's own publications
UK_FORECASTS = ("hmt_forecasts", "HMT_BANK_RATE_Q4")
US_RATE = "FED_TARGET_RANGE"
# The one sentence of a statement that sets the range, as "decided to lower the target range for the federal funds rate by
# 1/4 percentage point to 3-1/2 to 3-3/4 percent". The site writes some hyphens as non-breaking ones.
DECISION = re.compile(r"Committee decided to (maintain|lower|raise) the target range for the federal funds rate "
                      r"(?:by ([\d/-]+) percentage point )?(?:at|to) ([\d/-]+) to ([\d/-]+) percent")

# The headline of a release about the Committee's goals and strategy, updated in August 2020 and 2025 and reaffirmed most
# Januaries. It is published and saved like a policy statement but sets no rate.
GOALS_HEADLINE = re.compile(r'Federal Open Market Committee (?:announces approval of updates to|reaffirms) its '
                            r'"?Statement on Longer-Run Goals and Monetary Policy Strategy"?')


def write_rates(db, folder, served=None):
    """Write the file into a folder, or none when the archive has neither Bank Rate nor its forecasts. Returns what went
    wrong."""
    return write_parts(db, folder / FILE, FORMAT, {"uk": uk_part, "us": us_part}, served)


def uk_part(db):
    rate, forecasts = bank_rate(db), newest_forecasts(db, *UK_FORECASTS)
    if forecasts:
        forecasts["rule"] = RULES[UK_FORECASTS[1]].shown()
        forecasts["accuracy"] = accuracy.treasury_bank_rate(db, rate)
    return {"country": "uk", "rate": rate, "forecasts": forecasts} if rate or forecasts else None


def us_part(db):
    rate, projections = target_range(db), fed_projections.meetings(db, fed_projections.RATE)
    if projections:
        projections["rule"] = RULES[fed_projections.RATE].shown()
        projections["accuracy"] = accuracy.fed_rate(db, rate)
    return {"country": "us", "rate": rate, "projections": projections} if rate or projections else None


def target_range(db):
    """The range each held statement set, oldest first, with its middle, and the middle at each year end that is known;
    None before any statement was collected. A statement whose decision cannot be read stops the part: a decision
    left out would make the one before seem to stand. So does one that keeps or moves another range than the one before
    it set, since a decision between them is missing. Only a release on the longer-run goals is left out."""
    statements = [json.loads(raw) for raw, in db.execute(
        "SELECT document_json FROM snapshots WHERE id IN (SELECT max(id) FROM snapshots "
        "WHERE document_json ->> '$.source' = 'fed' AND document_json ->> '$.metadata.document_type' = 'policy_statement' "
        "GROUP BY document_json ->> '$.metadata.document_id') ORDER BY document_json ->> '$.published_on'")]
    statements = [doc for doc in statements if not about_goals(doc)]
    if not statements:
        return None
    values = [{"day": doc["published_on"], **decision(doc), "url": doc["url"]} for doc in statements]
    for before, now in pairwise(values):
        if not follows(before, now):
            raise ValueError(f"The statement {now['url']} does not start from the range {before['low']} to {before['high']} "
                             f"that {before['url']} set: a decision between them is missing.")
    for value in values:
        del value["by"]
    return {"series_id": US_RATE, "unit": "%", "url": values[-1]["url"], "values": values, "year_ends": year_ends(values)}


def about_goals(doc):
    """Whether this is a release on the longer-run goals: by its whole headline, and only if it never speaks of the
    target range, so that no decision is passed over."""
    return (any(GOALS_HEADLINE.fullmatch(paragraph.strip()) for paragraph in doc["paragraphs"])
            and not any("target range" in paragraph.lower() for paragraph in doc["paragraphs"]))


def decision(doc):
    """What a statement decided, the range's two ends and its middle, in per cent, and by how much it says it moved the
    range, or None if it does not say."""
    found = [match for paragraph in doc["paragraphs"] for match in DECISION.finditer(paragraph.replace("\u2011", "-"))]
    if len(found) != 1:
        raise ValueError(f"The statement {doc['url']} has {len(found)} decisions on the target range, not one.")
    verb, by, low, high = found[0].groups()
    low, high = per_cent(low), per_cent(high)
    if not 0 <= low < high:
        raise ValueError(f"The statement {doc['url']} sets a range from {low} to {high}.")
    return {"decision": verb, "low": float(low), "high": float(high), "middle": float((low + high) / 2),
            "by": float(per_cent(by)) if by else None}


def follows(before, now):
    """Whether a statement starts from the range that the one before it set."""
    moved = now["low"] - before["low"], now["high"] - before["high"]
    if now["decision"] == "maintain":
        return moved == (0, 0)
    up = 1 if now["decision"] == "raise" else -1
    return moved == (up * now["by"],) * 2 if now["by"] else min(up * move for move in moved) > 0


def per_cent(text):
    """ "3-3/4" is 3.75; "4" is 4. Exact, so the middle of 3-1/2 and 3-3/4 is 3.625 and no more."""
    whole, _, part = text.partition("-")
    return Fraction(whole) + Fraction(part or 0)


def year_ends(values):
    """The middle at the end of each year with a statement held, once a statement of a later year is held too: until
    then the year's last decision may still be to come."""
    ends = []
    for year in sorted({int(v["day"][:4]) for v in values}):
        last = [v for v in values if int(v["day"][:4]) <= year]
        if any(int(v["day"][:4]) > year for v in values):
            ends.append({"year": str(year), "middle": last[-1]["middle"], "day": last[-1]["day"], "url": last[-1]["url"]})
    return ends


def bank_rate(db):
    """The rate from the first day held, and every change since, each with the Database download it was read from; None
    before the series was collected.

    The collector saves a year as the rate on its first business day and then each day it changed (scripts/ingestion/
    collectors/boe_database.py), one document per year, saved again when its rows change. The newest copy of each year
    is read. A year's first row is a change only if it differs from the year before, and only if that year is held:
    otherwise nobody can say when the rate was set."""
    newest = {}
    for raw, url in db.execute("SELECT document_json, url FROM snapshots WHERE document_json ->> '$.source' = ? "
                               "AND document_json ->> '$.metadata.series_id' = ? ORDER BY id",
                               (BANK_RATE_SOURCE, BANK_RATE)):
        doc = json.loads(raw)
        newest[doc["metadata"]["document_id"]] = doc, url
    values, last_year = [], None
    for year, url in sorted((rows(doc), url) for doc, url in newest.values()):
        for n, (day, value) in enumerate(year):
            if values and value == values[-1]["value"]:
                continue
            changed = bool(values) and (n > 0 or int(day[:4]) - 1 == last_year)
            values.append({"day": day, "value": value, "url": url, "changed": changed})
        last_year = int(year[0][0][:4])
    if not values:
        return None
    return {"series_id": BANK_RATE, "unit": "%", "url": values[-1]["url"], "read_on": read_on(db), "values": values}


def read_on(db):
    """The last day the Database was read with Bank Rate in it: the rate is known to that day and no further.

    A year is saved again only when its rows change, so Bank Rate's own copies can be months old while the rate stands.
    Every run of the collector reads Bank Rate first (SERIES in boe_database.py) and stops at the first failure, so any
    series saved on a day means Bank Rate was read that day too; the monthly series are saved at least monthly."""
    day, = db.execute("SELECT max(document_json ->> '$.published_on') FROM snapshots WHERE document_json ->> '$.source' = ?",
                      (BANK_RATE_SOURCE,)).fetchone()
    return day


def rows(doc):
    """(day, per cent) of a saved year, from its table under the heading row."""
    table, = doc["tables"]
    heading, *body = table["rows"]
    if [cell["text"] for cell in heading] != ["Date", "Per cent"]:
        raise ValueError(f"{doc['title']} has another table: {[cell['text'] for cell in heading]}")
    return [(f"{datetime.strptime(day['text'], '%d %b %Y'):%Y-%m-%d}", float(value["text"])) for day, value in body]
