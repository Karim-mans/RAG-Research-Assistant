"""The frontend's forecast fixture files: what the builder writes from a small made-up archive of four STEO editions.

The values are invented but shaped like STEO's: three years of months, history up to the month before each edition,
forecasts after it (for electricity and storage, estimates of the last two months before them), a corrected history month,
a series one edition lacks, daily and weekly values from January 2025
into April 2026 and one reported Table 2 figure. WTI moves as Brent does, by a little less, so the two share a card.
Some editions list invented report passages (refs, page locators and links shaped like the real ones); April's lists
none for Brent and WTI, as before a report is searched. Rewrite the files after a format change with
`python -m tests.forecast_fixtures`; a test fails while they differ from what the builder writes.
"""

from contextlib import closing
from datetime import date, timedelta
import math
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest

from scripts.forecasts import build_forecast_values
from scripts.forecasts.files import write_files
from scripts.ingestion.storage import prepare_database
from tests import test_forecast_values as reader
from tests.test_forecast_values import steo_workbook

FIXTURES = Path(__file__).resolve().parents[1] / "web/src/forecast/fixtures"
BUILT_AT = "2026-04-08T03:30:00Z"

# (edition, release day, last historical month)
EDITIONS = (("2026-01", "2026-01-13", "2025-12"), ("2026-02", "2026-02-10", "2026-01"),
            ("2026-03", "2026-03-10", "2026-02"), ("2026-04", "2026-04-07", "2026-03"))
MONTHS = [f"{year}-{month:02d}" for year in (2025, 2026, 2027) for month in range(1, 13)]

# Per series: a typical level, its seasonal swing and how many decimals the workbook writes.
LEVELS = {"NGHHUUS": (3.6, 0.15, 3), "BREPUUS": (68.0, 0.04, 2), "WTIPUUS": (64.0, 0.04, 2), "TSEOTWH": (360.0, 0.12, 3),
          "RTEPGEN_US": (85.0, 0.15, 3), "NGWGPUS": (2900.0, 0.25, 0), "ELCOTWH": (345.0, 0.12, 3)}

# Report passages found for an edition and series: (edition, code) -> pages of that edition's report.
REPORTS = {"2026-01": (2213, "jan26"), "2026-02": (2211, "feb26"), "2026-03": (2209, "mar26"),
           "2026-04": (2207, "apr26")}
PAGES = {"NGHHUUS": (5, 6), "BREPUUS": (3,), "WTIPUUS": (4,), "TSEOTWH": (11,), "RTEPGEN_US": (12, 13), "NGWGPUS": (6,),
         "ELCOTWH": (11, 12)}


def passages():
    """Every edition's passages for every series, except April's for the two oil prices (not searched yet)."""
    return {(edition, code): [{"ref": f"P{snapshot}.page-{n}.{k}", "locator": f"PDF p. {n}",
                               "url": f"https://www.eia.gov/outlooks/steo/archives/{name}.pdf"}
                              for n in pages for k in (1, 2)]
            for edition, (snapshot, name) in REPORTS.items() for code, pages in PAGES.items()
            if edition != "2026-04" or code not in ("BREPUUS", "WTIPUUS")}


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
    if code == "WTIPUUS":
        lean *= 0.8  # so that Brent's is the larger move of the two
    return round(actual(code, month) + level * lean * ahead, decimals)


def observations():
    """Daily prices on weekdays and storage each Friday: the level of the months around a day, with a ripple of its own.
    April's, which no edition records, are the last."""
    for code, route, frequency, step in (("NGHHUUS", "natural-gas/pri/fut", "daily", 1),
                                         ("BREPUUS", "petroleum/pri/spt", "daily", 1),
                                         ("WTIPUUS", "petroleum/pri/spt", "daily", 1),
                                         ("NGWGPUS", "natural-gas/stor/wkly", "weekly", 7)):
        level, swing, decimals = LEVELS[code]
        peak = 31 if frequency == "weekly" else 15  # storage is an end-of-month figure, a price the month's average
        day = date(2025, 1, 3)
        while day < date(2026, 4, 1):
            if day.weekday() < 5:
                season = swing * math.cos(2 * math.pi * (day.timetuple().tm_yday - peak) / 365)
                n = day.toordinal()
                ripple = 0 if frequency == "weekly" else 0.05 * math.sin(n * 0.9) + 0.03 * math.sin(n * 0.23)
                yield (code, day.isoformat(), frequency, round(level * (1 + season + ripple), min(decimals, 2)),
                       f"{route}/data?frequency={frequency}")
            day += timedelta(days=step)
    yield "NGHHUUS", "2026-04-01", "daily", 3.12, "natural-gas/pri/fut/data?frequency=daily"
    yield "NGHHUUS", "2026-04-02", "daily", 3.05, "natural-gas/pri/fut/data?frequency=daily"
    yield "BREPUUS", "2026-04-01", "daily", 66.4, "petroleum/pri/spt/data?frequency=daily"
    yield "WTIPUUS", "2026-04-01", "daily", 62.1, "petroleum/pri/spt/data?frequency=daily"
    yield "NGWGPUS", "2026-04-03", "weekly", 1834.0, "natural-gas/stor/wkly/data?frequency=weekly"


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
        db.executemany("INSERT INTO latest_observations VALUES (?, ?, ?, ?, ?)", observations())
        db.executemany("INSERT INTO observation_versions VALUES (?, ?, ?, ?, ?, '2026-04-08T03:10:00+00:00')", observations())
        db.execute("CREATE TABLE steo_assets (edition, released_on, kind, sha256, url, local_path, retrieved_at)")
        db.execute("CREATE TABLE steo_prices (edition, kind, sha256, series, unit, frequency, reference_period, "
                   "value, locator)")
        db.execute("INSERT INTO steo_assets VALUES ('2026-04', '2026-04-07', 'report', 'f1', "
                   "'https://www.eia.gov/outlooks/steo/archives/apr26.pdf', 'x', '2026-04-07')")
        db.execute("INSERT INTO steo_prices VALUES ('2026-04', 'report', 'f1', 'NGHHUUS', 'USD/MMBtu', 'annual', "
                   "'2026', 3.71, 'PDF p.31, Table 2, Henry Hub Spot, 2026')")


def write_fixtures(out):
    with closing(sqlite3.connect(":memory:")) as db:
        fixture_archive(db)
        write_files(db, out, built_at=BUILT_AT, passages=passages(),
                    reports={edition: f"https://www.eia.gov/outlooks/steo/archives/{name}.pdf"
                             for edition, (_, name) in REPORTS.items()})


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        write_fixtures(Path(folder) / "fixtures")
        shutil.rmtree(FIXTURES, ignore_errors=True)
        shutil.copytree(Path(folder) / "fixtures", FIXTURES)
    print(f"Fixture files written to {FIXTURES}")
