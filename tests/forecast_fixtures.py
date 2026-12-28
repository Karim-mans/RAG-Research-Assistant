"""The frontend's forecast fixture files: what the builder writes from a small made-up archive of four STEO editions.

The values are invented but shaped like STEO's: three years of months, history up to the month before each edition,
forecasts after it (for electricity and storage, estimates of the last two months before them), a corrected history
month, a series one edition lacks, daily and weekly values from January 2025 into April 2026, one reported Table 2
figure, and for the Inflation page UK inflation with the Treasury's collected forecasts, US consumer prices as the
statistics office and EIA give them, without October 2025, and US PCE prices from two saved copies of BEA's table, the
second revising January 2026, and for the Interest rates page UK Bank Rate as the Bank of England Database collector
saves it, with the Treasury's collected forecasts, and the Federal Reserve's real statements and projection pages to
March 2026 (tests/fixtures/collectors/fed/held/), and for the Compare forecasters view the World Bank's real forecasts
of 2025 and the ECB survey's real rounds published by April 2026. WTI moves as Brent does, by a little less, so the two share a card.
Some editions list invented report passages (refs, page locators and links shaped like the real ones); April's lists
none for Brent and WTI, as before a report is searched. Rewrite the files after a format change with
`python -m tests.forecast_fixtures`; a test fails while they differ from what the builder writes.
"""

from contextlib import closing
from datetime import date, timedelta
import json
import math
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest

from scripts.economy import fed_projections
from scripts.economy.inflation import write_inflation
from scripts.economy.rates import write_rates
from scripts.forecasters import store
from scripts.daily.forecasts import entered_figures
from scripts.forecasters.files import write_forecasters
from scripts.forecasts import build_forecast_values
from scripts.forecasts.files import write_files
from scripts.ingestion.collectors import boe_database, ecb_spf, world_bank
from scripts.ingestion.storage import prepare_database, store_article
from scripts.sources.cpi import MONTHS as MONTH_NAMES
from tests import test_forecast_values as reader
from tests.test_fed_projections import hold, statements
from tests.test_forecast_values import steo_workbook

FIXTURES = Path(__file__).resolve().parents[1] / "web/src/forecast/fixtures"
WORLD_BANK = Path(__file__).parent / "fixtures/collectors/world_bank"
ECB_SPF = Path(__file__).parent / "fixtures/collectors/ecb_spf"
BUILT_AT = "2026-04-08T03:30:00Z"

# (edition, release day, last historical month)
EDITIONS = (("2026-01", "2026-01-13", "2025-12"), ("2026-02", "2026-02-10", "2026-01"),
            ("2026-03", "2026-03-10", "2026-02"), ("2026-04", "2026-04-07", "2026-03"))
MONTHS = [f"{year}-{month:02d}" for year in (2025, 2026, 2027) for month in range(1, 13)]
# The price index starts a year earlier, as the base of 2025's yearly rates.
INDEX_MONTHS = [f"2024-{month:02d}" for month in range(1, 13)] + MONTHS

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


def us_prices(month):
    """The US consumer price index on EIA's scale, as published: five decimals at most."""
    n = INDEX_MONTHS.index(month)
    return round((308.4 + 0.72 * n + 0.004 * n * n) / 100, 5)


def price_index(edition, history_through, month):
    """EIA's row: published months, then its own estimate of the last month of history, which the statistics office has
    not published yet, then its forecast. October 2025 was never published: January's edition estimates it."""
    if month == "2025-10":
        return 3.2612345678 if edition == "2026-01" else "-"
    if month < history_through:
        return us_prices(month)
    ahead = INDEX_MONTHS.index(month) - INDEX_MONTHS.index(history_through)
    lean = {"2026-01": -0.0009, "2026-02": -0.0006, "2026-03": -0.0004, "2026-04": 0.0003}[edition]
    return round(us_prices(month) + lean * ahead + 0.0002345678, 10)


def workbook(edition, history_through):
    values = {code: [value(code, edition, history_through, m) for m in MONTHS] for code in LEVELS}
    values["CICPIUS"] = [price_index(edition, history_through, m) for m in INDEX_MONTHS]
    if edition == "2026-02":
        values["RTEPGEN_US"] = [None] * len(MONTHS)  # February's workbook lacks renewable generation
    return steo_workbook(edition, history_through, first=MONTHS[0], values=values, months=len(MONTHS),
                         earlier={"9atab": 12})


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


def uk_inflation(db):
    """UK inflation to March 2026, with the bulletins of 2026."""
    uri = "/economy/inflationandpriceindices/"
    months = [{"year": m[:4], "month": MONTH_NAMES[int(m[5:]) - 1], "value": f"{3.4 - 0.06 * n:.1f}"}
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


def bank_rate(db):
    """Bank Rate from January 2025, with four cuts that year and one in March 2026, and the Treasury's March 2026
    forecasts of it."""
    for year, rows in ((2025, (("2025-01-02", "4.75"), ("2025-02-06", "4.5"), ("2025-05-08", "4.25"),
                               ("2025-08-07", "4"), ("2025-12-18", "3.75"))),
                       (2026, (("2026-01-02", "3.75"), ("2026-03-19", "3.5")))):
        observations = [(date.fromisoformat(day), value) for day, value in rows]
        download = boe_database.series_url("IUDBEDR", date(2025, 1, 1), date(2026, 4, 7))
        store_article(db, boe_database.year_document("IUDBEDR", "Official Bank Rate", year, observations,
                                                     date(2026, 4, 7), download), b"")
    with db:
        db.executemany("INSERT INTO yearly_forecasts VALUES ('hmt_forecasts', 'HMT_BANK_RATE_Q4', '2026-03', ?, ?, ?, "
                       "'https://assets.publishing.service.gov.uk/media/a/averages.csv', 'f1', ?, '2026-04-07')",
                       [("2026-Q4", "average", 3.31, "row 32"), ("2026-Q4", "highest", 3.75, "row 30"),
                        ("2026-Q4", "lowest", 3.0, "row 34"), ("2027-Q4", "average", 3.19, "row 42"),
                        ("2027-Q4", "highest", 3.75, "row 40"), ("2027-Q4", "lowest", 2.5, "row 44")])


def us_inflation(db):
    """The statistics office's index, not seasonally adjusted, to February 2026, with the releases of 2026."""
    months = INDEX_MONTHS[:INDEX_MONTHS.index("2026-02") + 1]
    data = [{"year": m[:4], "period": "M" + m[5:], "value": "-" if m == "2025-10" else
             f"{100 * us_prices(m) + 0.6 * math.sin(2 * math.pi * int(m[5:]) / 12):.3f}"} for m in months]
    reply = {"status": "REQUEST_SUCCEEDED", "message": [],
             "Results": {"series": [{"seriesID": "CUUR0000SA0", "data": data}]}}
    store_article(db, {"source": "bls", "title": "CUUR0000SA0", "published_on": None,
                       "url": "https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0?startyear=2024&endyear=2026",
                       "metadata": {"document_id": "file:bls:cpi", "document_type": "source_file"}},
                  json.dumps(reply).encode())
    for month, day, name in (("January", "2026-02-13", "cpi_02132026"), ("February", "2026-03-11", "cpi_03112026")):
        store_article(db, {"source": "bls", "title": f"Consumer Price Index — {month} 2026", "published_on": day,
                           "url": f"https://www.bls.gov/news.release/archives/{name}.htm",
                           "metadata": {"document_id": f"bls:{name}", "document_type": "cpi_release"}}, b"")


def us_pce(db):
    """BEA's monthly PCE price index to February 2026, from the real reply cut to its two kept series: a copy of
    27 February 2026 to January, and one of 27 March to February that revises January of each series."""
    real = json.loads((Path(__file__).parent / "fixtures/collectors/bea/T20804_M_2023-2026.json").read_text())
    rows = [row for row in real["BEAAPI"]["Results"]["Data"]
            if row["SeriesCode"] in ("DPCERG", "DPCCRG") and row["TimePeriod"] <= "2026M02"]
    first_january = {"DPCERG": "126.300", "DPCCRG": "128.100"}
    for day, last, january in (("2026-02-27", "2026M01", first_january), ("2026-03-27", "2026M02", {})):
        kept = [{**row, "DataValue": january[row["SeriesCode"]]} if january and row["TimePeriod"] == "2026M01" else row
                for row in rows if row["TimePeriod"] <= last]
        reply = {"BEAAPI": {**real["BEAAPI"], "Results": {**real["BEAAPI"]["Results"], "Data": kept}}}
        store_article(db, {"source": "bea", "title": "T20804", "published_on": None,
                           "url": "https://apps.bea.gov/api/data?method=GetData&DataSetName=NIPA&TableName=T20804",
                           "metadata": {"document_id": f"file:bea:{day}", "document_type": "source_file"}},
                      json.dumps(reply).encode(), retrieved_at=f"{day}T21:00:00+00:00")


def federal_reserve(db):
    """The statements and projection pages the archive holds, to the meeting of March 2026: real ones, not made up."""
    hold(db, ("20250319", "20250618", "20250917", "20251210", "20260318"), statements_too=False)
    for doc in statements():
        if doc["published_on"] <= "2026-03-18":
            store_article(db, doc, b"<the saved page>")
    if problems := fed_projections.save(db)[1]:
        raise ValueError("; ".join(problems))


def world_bank_forecasts(db):
    """The World Bank's two editions of 2025, from its real spreadsheets."""
    for url in world_bank.EARLIER[:2]:
        store.save(db, world_bank.parse((WORLD_BANK / url.rsplit("/", 1)[1]).read_bytes(), url))
    with db:
        db.execute("INSERT INTO source_refresh_state VALUES ('world_bank', '2026-04-08'), ('eia_steo', '2026-04-08')")


def ecb_survey(db):
    """The ECB survey's rounds published by the fixtures' build day, from its real replies."""
    found, _ = ecb_spf.figures((ECB_SPF / "spf-oil-avg-num-2025.csv").read_bytes(),
                               (ECB_SPF / "all-releases.en.html").read_bytes(),
                               "https://www.ecb.europa.eu/stats/ecb_surveys/survey_of_professional_forecasters/html/"
                               "all-releases.en.html")
    store.save(db, [figure for figure in found if figure["published_on"] <= BUILT_AT[:10]])
    with db:
        db.execute("INSERT INTO source_refresh_state VALUES ('ecb_spf', '2026-04-08')")


def write_fixtures(out):
    with closing(sqlite3.connect(":memory:")) as db:
        fixture_archive(db)
        uk_inflation(db)
        treasury_forecasts(db)
        us_inflation(db)
        us_pce(db)
        bank_rate(db)
        federal_reserve(db)
        world_bank_forecasts(db)
        ecb_survey(db)
        write_files(db, out, built_at=BUILT_AT, passages=passages(),
                    reports={edition: f"https://www.eia.gov/outlooks/steo/archives/{name}.pdf"
                             for edition, (_, name) in REPORTS.items()})
        if problems := write_inflation(db, out) + write_rates(db, out):
            raise ValueError("; ".join(problems))
        figures, left_out = entered_figures()  # as the nightly run takes them
        if left_out:
            raise ValueError(left_out)
        write_forecasters(db, out, figures)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        write_fixtures(Path(folder) / "fixtures")
        shutil.rmtree(FIXTURES, ignore_errors=True)
        shutil.copytree(Path(folder) / "fixtures", FIXTURES)
    print(f"Fixture files written to {FIXTURES}")
