"""The Federal Reserve's projections, read from the projection pages the archive already holds into yearly_forecasts.

tests/fixtures/collectors/fed/held/ holds the newest saved copy of every projection page and policy statement in the
archive as it stood on 2026-12-21: the seven meetings from March 2025 to September 2026, and the fifteen statements of a
rate decision from January 2025 to October 2026 (statements.json). The sixteenth release saved as a statement, of 22 August
2025, sets no rate and has a file of its own, monetary20250822a.json. The expected values below were compared by hand with each page's Table 1.
"""

from contextlib import closing, redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts.economy import fed_projections
from scripts.ingestion.collectors import fed
from scripts.ingestion.common import Collection
from scripts.ingestion.storage import prepare_database, store_article
from tests.test_collector_samples import saved_pages

HELD = Path(__file__).parent / "fixtures" / "collectors" / "fed" / "held"
PAGE = "https://www.federalreserve.gov/monetarypolicy/fomcprojtabl{}.htm"
MEETINGS = ("20250319", "20250618", "20250917", "20251210", "20260318", "20260617", "20260916")

# Table 1 of each page, read by hand: the median for each year-end, then the range's lowest and highest.
RATE = {
    "2025-03": {"2025": (3.9, 3.6, 4.4), "2026": (3.4, 2.9, 4.1), "2027": (3.1, 2.6, 3.9)},
    "2025-06": {"2025": (3.9, 3.6, 4.4), "2026": (3.6, 2.6, 4.1), "2027": (3.4, 2.6, 3.9)},
    "2025-09": {"2025": (3.6, 2.9, 4.4), "2026": (3.4, 2.6, 3.9), "2027": (3.1, 2.4, 3.9), "2028": (3.1, 2.6, 3.9)},
    "2025-12": {"2025": (3.6, 3.4, 3.9), "2026": (3.4, 2.1, 3.9), "2027": (3.1, 2.4, 3.9), "2028": (3.1, 2.6, 3.9)},
    "2026-03": {"2026": (3.4, 2.6, 3.6), "2027": (3.1, 2.4, 3.9), "2028": (3.1, 2.6, 3.9)},
    "2026-06": {"2026": (3.8, 3.4, 4.4), "2027": (3.6, 2.9, 4.4), "2028": (3.4, 2.9, 3.9)},
    "2026-09": {"2026": (4.1, 3.9, 4.4), "2027": (4.1, 3.1, 4.4), "2028": (3.9, 3.1, 4.1), "2029": (3.6, 2.9, 3.9)},
}
PCE = {
    "2025-03": {"2025": (2.7, 2.5, 3.4), "2026": (2.2, 2.0, 3.1), "2027": (2.0, 1.9, 2.8)},
    "2025-06": {"2025": (3.0, 2.5, 3.3), "2026": (2.4, 2.1, 3.1), "2027": (2.1, 2.0, 2.8)},
    "2025-09": {"2025": (3.0, 2.5, 3.2), "2026": (2.6, 2.2, 2.8), "2027": (2.1, 2.0, 2.4), "2028": (2.0, 2.0, 2.0)},
    "2025-12": {"2025": (2.9, 2.7, 2.9), "2026": (2.4, 2.2, 2.7), "2027": (2.1, 2.0, 2.3), "2028": (2.0, 2.0, 2.0)},
    "2026-03": {"2026": (2.7, 2.3, 3.3), "2027": (2.2, 1.8, 2.4), "2028": (2.0, 1.9, 2.2)},
    "2026-06": {"2026": (3.6, 2.7, 4.1), "2027": (2.3, 1.9, 2.8), "2028": (2.0, 2.0, 2.3)},
    "2026-09": {"2026": (3.7, 2.9, 3.8), "2027": (2.3, 2.0, 2.6), "2028": (2.1, 2.0, 2.2), "2029": (2.0, 2.0, 2.0)},
}


def held(meeting):
    return json.loads((HELD / f"fomcprojtabl{meeting}.json").read_text())


def statements():
    return json.loads((HELD / "statements.json").read_text())


def hold(db, meetings=MEETINGS, statements_too=True, change=lambda meeting, doc: doc):
    """Save the held copies in an archive, as the collector did."""
    for meeting in meetings:
        store_article(db, change(meeting, held(meeting)), b"<the saved page>")
    for doc in statements() if statements_too else ():
        store_article(db, doc, b"<the saved page>")


def saved(db, series):
    """{edition: {target: (median, lowest, highest)}} as yearly_forecasts holds them."""
    found = {}
    for edition, target, statistic, value in db.execute(
            "SELECT edition, target_period, statistic, value FROM yearly_forecasts WHERE source_id = 'fed' "
            "AND series_id = ?", (series,)):
        figures = found.setdefault(edition, {}).setdefault(target[:4], {})
        figures[statistic] = value
    return {edition: {year: (f["median"], f["lowest"], f["highest"]) for year, f in years.items()}
            for edition, years in found.items()}


class FedProjectionsTest(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)

    def test_every_held_meeting_gives_the_medians_and_ranges_checked_by_hand(self):
        hold(self.db)
        changed, problems = fed_projections.save(self.db)
        self.assertEqual(problems, [])
        self.assertEqual(saved(self.db, fed_projections.RATE), RATE)
        self.assertEqual(saved(self.db, fed_projections.PCE), PCE)
        self.assertEqual(changed, 3 * sum(len(years) for years in (*RATE.values(), *PCE.values())))

    def test_the_rate_is_for_the_year_end_and_inflation_for_the_fourth_quarter_each_with_where_it_was_read(self):
        hold(self.db, ["20260916"])
        fed_projections.save(self.db)
        rows = self.db.execute("SELECT series_id, target_period, statistic, url, locator, sha256 FROM yearly_forecasts "
                               "WHERE edition = '2026-09' AND target_period LIKE '2027%' ORDER BY 1, 3").fetchall()
        content_hash, = self.db.execute("SELECT content_hash FROM snapshots").fetchone()
        url = PAGE.format("20260916")
        self.assertEqual(rows, [
            ("FED_PCE_Q4", "2027-Q4", "highest", url, "Table 1, PCE inflation, Range, 2027", content_hash),
            ("FED_PCE_Q4", "2027-Q4", "lowest", url, "Table 1, PCE inflation, Range, 2027", content_hash),
            ("FED_PCE_Q4", "2027-Q4", "median", url, "Table 1, PCE inflation, Median, 2027", content_hash),
            ("FED_RATE_YEAR_END", "2027", "highest", url, "Table 1, Federal funds rate, Range, 2027", content_hash),
            ("FED_RATE_YEAR_END", "2027", "lowest", url, "Table 1, Federal funds rate, Range, 2027", content_hash),
            ("FED_RATE_YEAR_END", "2027", "median", url, "Table 1, Federal funds rate, Median, 2027", content_hash),
        ])
        # The longer-run column has no year end, and the December projection rows under each are not this meeting's.
        self.assertEqual(self.db.execute("SELECT count(*) FROM yearly_forecasts").fetchone(), (24,))

    def test_a_meeting_without_a_readable_table_is_reported_and_nothing_is_guessed_for_it(self):
        def damaged(meeting, doc):
            if meeting == "20250618":
                doc["tables"][0]["rows"] = [row for row in doc["tables"][0]["rows"]
                                            if row[0]["text"] != "Federal funds rate"]
                doc["tables"][0]["rows"].append([])  # an empty row is no reason to lose the other meetings
            if meeting == "20251210":
                doc["tables"] = doc["tables"][1:]  # Table 1 gone: the charts' tables are not read in its place
            return doc
        hold(self.db, change=damaged)
        _, problems = fed_projections.save(self.db)
        self.assertEqual(len(problems), 2)
        self.assertRegex(problems[0], r"^The projections of the meeting of 18 June 2025 \(.*fomcprojtabl20250618\.htm\) "
                                      r"were not read: .*Federal funds rate")
        self.assertRegex(problems[1], r"^The projections of the meeting of 10 December 2025 .* were not read: ")
        for series in (fed_projections.RATE, fed_projections.PCE):
            self.assertEqual(sorted(saved(self.db, series)), ["2025-03", "2025-09", "2026-03", "2026-06", "2026-09"])

    def test_a_table_for_another_meeting_is_not_read_as_this_one(self):
        def other_month(meeting, doc):
            doc["paragraphs"] = [p.replace("policy, September 2026", "policy, June 2026") for p in doc["paragraphs"]]
            return doc
        hold(self.db, ["20260916"], change=other_month)
        _, problems = fed_projections.save(self.db)
        self.assertRegex(problems[0], "September 2026")
        self.assertEqual(saved(self.db, fed_projections.RATE), {})

    def test_a_range_that_does_not_hold_its_median_is_refused(self):
        def outside(meeting, doc):
            row = next(r for r in doc["tables"][0]["rows"] if r[0]["text"] == "PCE inflation")
            row[1]["text"] = "4.5"  # 2026's median, above its range of 2.9 to 3.8
            return doc
        hold(self.db, ["20260916"], change=outside)
        _, problems = fed_projections.save(self.db)
        self.assertRegex(problems[0], "4.5")
        self.assertEqual(saved(self.db, fed_projections.PCE), {})

    def test_reading_again_writes_nothing_and_a_newer_copy_of_a_page_replaces_the_older(self):
        hold(self.db, ["20260916"])
        fed_projections.save(self.db)
        self.assertEqual(fed_projections.save(self.db), (0, []))

        def revised(meeting, doc):
            row = next(r for r in doc["tables"][0]["rows"] if r[0]["text"] == "Federal funds rate")
            row[1]["text"] = "4.0"
            return doc
        hold(self.db, ["20260916"], change=revised)
        self.assertEqual(fed_projections.save(self.db), (1, []))
        self.assertEqual(saved(self.db, fed_projections.RATE)["2026-09"]["2026"], (4.0, 3.9, 4.4))

    def test_a_meeting_whose_newer_copy_cannot_be_read_keeps_its_saved_figures(self):
        hold(self.db)
        fed_projections.save(self.db)
        rows = "SELECT * FROM yearly_forecasts ORDER BY 1, 2, 3, 4, 5"
        before = self.db.execute(rows).fetchall()
        store_article(self.db, {**held("20260617"), "tables": []}, b"<a newer copy>")
        changed, problems = fed_projections.save(self.db)
        self.assertEqual((changed, len(problems)), (0, 1))
        self.assertEqual(self.db.execute(rows).fetchall(), before)

    def test_more_figures_than_the_held_meetings_can_give_are_refused_and_the_saved_ones_stay(self):
        hold(self.db, meetings=MEETINGS[:6])
        fed_projections.save(self.db)
        hold(self.db)
        with patch.object(fed_projections, "MAX_FIGURES", 143), self.assertRaisesRegex(ValueError, "144 figures, over 143"):
            fed_projections.save(self.db)
        self.assertEqual(self.db.execute("SELECT count(*) FROM yearly_forecasts").fetchone(), (120,))

    def test_other_sources_rows_are_left_alone(self):
        self.db.execute("INSERT INTO yearly_forecasts VALUES ('hmt_forecasts', 'HMT_BANK_RATE_Q4', '2026-11', '2026-Q4', "
                        "'average', 3.9, 'https://example.gov.uk/a.csv', 'f1', 'row 2', '2026-12-20')")
        self.db.commit()
        hold(self.db, ["20260916"])
        fed_projections.save(self.db)
        self.assertEqual(self.db.execute("SELECT count(*) FROM yearly_forecasts WHERE source_id = 'hmt_forecasts'")
                         .fetchone(), (1,))

    def test_a_new_meeting_saved_by_the_collector_is_read_with_those_already_held(self):
        # The December 2026 meeting as the site served it on 2026-12-14 (tests/fixtures/collectors/fed/).
        hold(self.db, ["20260916"], statements_too=False)
        fed_projections.save(self.db)
        calendar = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
        pages = {calendar: "fomccalendars.htm", PAGE.format("20261209"): "fomcprojtabl20261209.htm",
                 "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm": "monetary20261209a.htm"}
        run = Collection(self.db, Path(self.enterContext(tempfile.TemporaryDirectory())), date(2026, 12, 9),
                         date(2026, 12, 9), saved_pages("fed", pages))
        fed.collect(run)
        # The collector itself writes no projections: the nightly run reads them after it.
        self.assertEqual(sorted(saved(self.db, fed_projections.RATE)), ["2026-09"])
        self.assertEqual(fed_projections.save(self.db), (3 * (4 + 4), []))
        rate = saved(self.db, fed_projections.RATE)
        # Its Table 1: the median for 2027 is 4.6, with the range 3.6 to 4.9; PCE inflation 3.7 for 2026.
        self.assertEqual(rate["2026-12"]["2027"], (4.6, 3.6, 4.9))
        self.assertEqual(saved(self.db, fed_projections.PCE)["2026-12"]["2026"], (3.7, 3.2, 3.8))
    def test_the_dry_run_lists_what_it_would_keep_and_each_page_it_could_not_read_and_saves_nothing(self):
        def damaged(meeting, doc):
            doc["tables"] = [] if meeting == "20250319" else doc["tables"]
            return doc
        hold(self.db, ["20250319", "20260916"], statements_too=False, change=damaged)
        said = io.StringIO()
        with redirect_stdout(said):
            fed_projections.dry_run(self.db)
        self.assertEqual(said.getvalue().splitlines(), [
            f"Not read: {PAGE.format('20250319')}: the page has no first table",
            "2026-09-16: 24 values; median rate at year end {'2026': 4.1, '2027': 4.1, '2028': 3.9, '2029': 3.6}"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM yearly_forecasts").fetchone(), (0,))


if __name__ == "__main__":
    unittest.main()
