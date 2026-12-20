"""The frontend's forecast fixture files: what the builder writes from a small made-up archive of four STEO editions.

The values are invented but shaped like STEO's: three years of months, history up to the month before each edition,
forecasts after it, a corrected history month, a series one edition lacks, daily and weekly latest observations and
one reported Table 2 figure, and UK inflation with the Treasury's collected forecasts for the Inflation page. Some editions list invented report passages (refs, page locators and links shaped
like the real ones); one edition of a series lists none, as before its report is searched. Rewrite the files after a format change with `python -m tests.forecast_fixtures`; a
test fails while they differ from what the builder writes.
"""

from contextlib import closing
import json
import math
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest

from scripts.economy.inflation import write_inflation
from scripts.forecasts import build_forecast_values
from scripts.forecasts.files import write_files
from scripts.ingestion.storage import prepare_database, store_article
from tests import test_forecast_values as reader
from tests.test_forecast_values import steo_workbook

FIXTURES = Path(__file__).resolve().parents[1] / "web/src/forecast/fixtures"
BUILT_AT = "2026-04-08T03:30:00Z"

# (edition, release day, last historical month)
EDITIONS = (("2026-01", "2026-01-13", "2025-12"), ("2026-02", "2026-02-10", "2026-01"),
            ("2026-03", "2026-03-10", "2026-02"), ("2026-04", "2026-04-07", "2026-03"))
MONTHS = [f"{year}-{month:02d}" for year in (2025, 2026, 2027) for month in range(1, 13)]

# Per series: a typical level, its seasonal swing and how many decimals the workbook writes.
LEVELS = {"NGHHUUS": (3.6, 0.15, 3), "BREPUUS": (68.0, 0.04, 2), "TSEOTWH": (360.0, 0.12, 3),
          "RTEPGEN_US": (85.0, 0.15, 3), "NGWGPUS": (2900.0, 0.25, 0), "ELCOTWH": (345.0, 0.12, 3)}

# Report passages found for an edition and series: (edition, code) -> pages of that edition's report.
REPORTS = {"2026-01": (2213, "jan26"), "2026-02": (2211, "feb26"), "2026-03": (2209, "mar26"),
           "2026-04": (2207, "apr26")}
PAGES = {"NGHHUUS": (5, 6), "BREPUUS": (3,), "TSEOTWH": (11,), "RTEPGEN_US": (12, 13), "NGWGPUS": (6,),
         "ELCOTWH": (11, 12)}


def passages():
    """Every edition's passages for every series, except April's for Brent (not searched yet)."""
    return {(edition, code): [{"ref": f"P{snapshot}.page-{n}.{k}", "locator": f"PDF p. {n}",
                               "url": f"https://www.eia.gov/outlooks/steo/archives/{name}.pdf"}
                              for n in pages for k in (1, 2)]
            for edition, (snapshot, name) in REPORTS.items() for code, pages in PAGES.items()
            if (edition, code) != ("2026-04", "BREPUUS")}


def actual(code, month):
    """What 'happened' in a month: a level with a seasonal swing."""
    level, swing, decimals = LEVELS[code]
    n = MONTHS.index(month)
    return round(level * (1 + swing * math.cos(2 * math.pi * (n % 12) / 12)), decimals)


def value(code, edition, history_through, month):
    """History is what happened (March's edition corrects December 2025's Henry Hub price); a forecast runs higher
    the further ahead it is, by an amount that differs between editions so consecutive editions revise it."""
    level, _, decimals = LEVELS[code]
    if month <= history_through:
        correction = 0.05 if (code, month) == ("NGHHUUS", "2025-12") and edition >= "2026-03" else 0.0
        return round(actual(code, month) + correction, decimals)
    ahead = MONTHS.index(month) - MONTHS.index(history_through)
    lean = {"2026-01": 0.012, "2026-02": 0.008, "2026-03": -0.004, "2026-04": 0.006}[edition]
    return round(actual(code, month) + level * lean * ahead, decimals)


def workbook(edition, history_through):
    values = {code: [value(code, edition, history_through, m) for m in MONTHS] for code in LEVELS}
    if edition == "2026-02":
        values["RTEPGEN_US"] = [None] * len(MONTHS)  # February's workbook lacks renewable generation
    return steo_workbook(edition, history_through, first=MONTHS[0], values=values, months=len(MONTHS))


def fixture_archive(db):
    """Fill an empty archive with the four editions, built tables, observations and a Table 2 figure."""
    prepare_database(db)
    saver = unittest.TestCase()
    saver.db, saver.snapshots = db, 0
    for edition, released_on, history_through in EDITIONS:
        reader.ForecastValuesTests.save(saver, edition, released_on, workbook(edition, history_through))
    build_forecast_values(db)
    with db:
        db.executemany("INSERT INTO latest_observations VALUES (?, ?, ?, ?, ?)", [
            ("NGHHUUS", "2026-04-01", "daily", 3.12, "natural-gas/pri/fut/data?frequency=daily"),
            ("NGHHUUS", "2026-04-02", "daily", 3.05, "natural-gas/pri/fut/data?frequency=daily"),
            ("BREPUUS", "2026-04-01", "daily", 66.4, "petroleum/pri/spt/data?frequency=daily"),
            ("NGWGPUS", "2026-04-03", "weekly", 1834.0, "natural-gas/stor/wkly/data?frequency=weekly")])
        db.execute("CREATE TABLE steo_assets (edition, released_on, kind, sha256, url, local_path, retrieved_at)")
        db.execute("CREATE TABLE steo_prices (edition, kind, sha256, series, unit, frequency, reference_period, "
                   "value, locator)")
        db.execute("INSERT INTO steo_assets VALUES ('2026-04', '2026-04-07', 'report', 'f1', "
                   "'https://www.eia.gov/outlooks/steo/archives/apr26.pdf', 'x', '2026-04-07')")
        db.execute("INSERT INTO steo_prices VALUES ('2026-04', 'report', 'f1', 'NGHHUUS', 'USD/MMBtu', 'annual', "
                   "'2026', 3.71, 'PDF p.31, Table 2, Henry Hub Spot, 2026')")


def uk_inflation(db):
    """UK inflation to March 2026, with the bulletins of 2026."""
    uri = "/economy/inflationandpriceindices/"
    names = "January February March April May June July August September October November December".split()
    months = [{"year": m[:4], "month": names[int(m[5:]) - 1], "value": f"{3.4 - 0.06 * n:.1f}"}
              for n, m in enumerate(MONTHS[:15])]
    series = {"description": {"cdid": "D7G7", "unit": "%", "title": "CPI annual rate"},
              "uri": uri + "timeseries/d7g7/mm23", "months": months}
    url = "https://www.ons.gov.uk" + uri
    store_article(db, {"source": "ons", "title": "D7G7", "url": url + "timeseries/d7g7/mm23/data", "published_on": None,
                       "metadata": {"document_id": "file:ons:d7g7", "document_type": "source_file"}},
                  json.dumps(series).encode())
    for month, day in (("January", "2026-02-18"), ("February", "2026-03-25"), ("March", "2026-04-07")):
        store_article(db, {"source": "ons", "title": f"Consumer price inflation, UK: {month} 2026", "published_on": day,
                           "url": url + f"bulletins/consumerpriceinflation/{month.lower()}2026",
                           "metadata": {"document_id": f"ons:{month}", "document_type": "statistical_bulletin"}}, b"")


def treasury_forecasts(db):
    """The Treasury's March 2026 edition."""
    with db:
        db.executemany("INSERT INTO yearly_forecasts VALUES ('hmt_forecasts', 'HMT_CPI_Q4', '2026-03', ?, ?, ?, "
                       "'https://assets.publishing.service.gov.uk/media/a/averages.csv', 'f1', ?, '2026-04-07')",
                       [("2026-Q4", "average", 2.42, "row 12"), ("2026-Q4", "highest", 3.4, "row 10"),
                        ("2026-Q4", "lowest", 1.9, "row 14"), ("2027-Q4", "average", 2.08, "row 22"),
                        ("2027-Q4", "highest", 3.1, "row 20"), ("2027-Q4", "lowest", 1.3, "row 24")])


def write_fixtures(out):
    with closing(sqlite3.connect(":memory:")) as db:
        fixture_archive(db)
        uk_inflation(db)
        treasury_forecasts(db)
        write_files(db, out, built_at=BUILT_AT, passages=passages(),
                    reports={edition: f"https://www.eia.gov/outlooks/steo/archives/{name}.pdf"
                             for edition, (_, name) in REPORTS.items()})
        write_inflation(db, out)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        write_fixtures(Path(folder) / "fixtures")
        shutil.rmtree(FIXTURES, ignore_errors=True)
        shutil.copytree(Path(folder) / "fixtures", FIXTURES)
    print(f"Fixture files written to {FIXTURES}")
