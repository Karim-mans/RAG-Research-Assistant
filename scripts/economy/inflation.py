"""Write the Inflation page's file (inflation.json) from the archive: one part per country, each with the official
figures so far and, where the archive has them, others' forecasts. Format: docs/forecast-files.md.

Every number carries where it came from: a month's figure the bulletin that released it, a forecast its row in the
publisher's file. What the archive does not hold is null, never filled in.
"""

import json

from scripts.deploy.permitted import INFLATION as FILE
from scripts.forecasts.file_format import dump
from scripts.sources.cpi import MONTHS, monthly_metadata

FORMAT = "inflation/1"
FIRST_PERIOD = "2010-01"  # the Treasury's forecasts start here; the ONS series goes back to 1989
UK_CPI = "D7G7"
UK_FORECASTS = ("hmt_forecasts", "HMT_CPI_Q4")


def write_inflation(db, folder):
    """Write the file into a folder. False, and no file, when the archive has no inflation figures."""
    figures = uk_figures(db)
    if not figures:
        return False
    content = {"format": FORMAT,
               "parts": [{"country": "uk", "figures": figures, "forecasts": newest_forecasts(db, *UK_FORECASTS)}]}
    (folder / FILE).write_text(dump(content), encoding="utf-8")
    return True


def uk_figures(db):
    """The newest saved copy of the ONS series: the yearly rate by month, with each month's bulletin."""
    saved = db.execute("SELECT raw_html FROM snapshots WHERE document_json ->> '$.source' = 'ons' "
                       "AND document_json ->> '$.title' = ? ORDER BY id DESC LIMIT 1", (UK_CPI,)).fetchone()
    if not saved:
        return None
    series = json.loads(saved[0])
    if series["description"]["cdid"] != UK_CPI or series["description"]["unit"] != "%":
        raise ValueError(f"The saved copy of {UK_CPI} is another series: {series['description']['title']}")
    releases = ons_releases(db)
    values = []
    for month in series["months"]:
        period = f"{month['year']}-{MONTHS.index(month['month']) + 1:02d}"
        if period >= FIRST_PERIOD:
            released_on, url = releases.get(period, (None, None))
            values.append({"period": period, "value": float(month["value"]), "released_on": released_on, "url": url})
    if not values:
        raise ValueError(f"The saved copy of {UK_CPI} has no month from {FIRST_PERIOD} on.")
    return {"series_id": UK_CPI, "unit": "%", "url": "https://www.ons.gov.uk" + series["uri"], "values": values}


def ons_releases(db):
    """Each reference month's bulletin: its release day and address. A corrected one keeps its release day."""
    releases = {}
    for raw, in db.execute("SELECT json_object('source', 'ons', 'title', document_json ->> '$.title', 'url', url, "
                           "'published_on', document_json ->> '$.published_on', "
                           "'metadata', document_json -> '$.metadata') FROM snapshots "
                           "WHERE document_json ->> '$.source' = 'ons' "
                           "AND document_json ->> '$.metadata.document_type' = 'statistical_bulletin' ORDER BY id"):
        bulletin = json.loads(raw)
        if period := monthly_metadata(bulletin).get("reference_period"):
            releases[period] = bulletin["published_on"], bulletin["url"]
    return releases


def newest_forecasts(db, source, series_id):
    """The newest edition's forecasts, one per target period, or None before any was collected."""
    rows = db.execute("""SELECT edition, url, target_period, statistic, value, locator FROM yearly_forecasts
                         WHERE source_id = :source AND series_id = :series AND edition = (
                             SELECT max(edition) FROM yearly_forecasts WHERE source_id = :source AND series_id = :series)
                         ORDER BY target_period""", {"source": source, "series": series_id}).fetchall()
    if not rows:
        return None
    targets = {}
    for _, _, period, statistic, value, locator in rows:
        target = targets.setdefault(period, {"period": period, "average": None, "lowest": None, "highest": None})
        target[statistic] = {"value": value, "read_from": locator}
    return {"series_id": series_id, "unit": "%", "edition": rows[0][0], "url": rows[0][1],
            "targets": list(targets.values())}
