"""Write the Interest rates page's file (rates.json) from the archive: UK Bank Rate and what independent forecasters
expected it to be. Format: docs/forecast-files.md.

Bank Rate comes from the Bank of England Database, which the Bank publishes under the Open Government Licence; its
minutes, summaries and Monetary Policy Reports are another source (`boe`), whose reuse needs the Bank's permission, and
nothing here reads them. The forecasts are the averages and ranges HM Treasury collects. Each value carries the file it
was read from. The US part waits for the Federal Reserve's projections.
"""

from datetime import datetime
import json

from scripts.deploy.permitted import RATES as FILE
from scripts.economy.forecast_rules import RULES
from scripts.economy.inflation import newest_forecasts, write_parts

FORMAT = "rates/1"
BANK_RATE = "IUDBEDR"
BANK_RATE_SOURCE = "boe_database"  # never "boe", the Bank's own publications
UK_FORECASTS = ("hmt_forecasts", "HMT_BANK_RATE_Q4")


def write_rates(db, folder, served=None):
    """Write the file into a folder, or none when the archive has neither Bank Rate nor its forecasts. Returns what went
    wrong."""
    return write_parts(db, folder / FILE, FORMAT, {"uk": uk_part}, served)


def uk_part(db):
    rate, forecasts = bank_rate(db), newest_forecasts(db, *UK_FORECASTS)
    if forecasts:
        forecasts["rule"] = RULES[UK_FORECASTS[1]].shown()
    return {"country": "uk", "rate": rate, "forecasts": forecasts} if rate or forecasts else None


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
