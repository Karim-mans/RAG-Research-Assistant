"""The ECB survey's expected oil prices: the averages and counts of each round since 2025 are kept with the day the
ECB's list of releases gives, a round it does not list waits, a changed reply is refused and the saved figures stay, and
a corrected figure is saved beside the first.

tests/fixtures/collectors/ecb_spf/ holds the data service's replies and the list of releases as downloaded on
2026-12-27, whole: spf-oil-avg-num-2025.csv is the reply the collector asks for, spf-oil-avg-num-all.csv the same
request without startPeriod, so with every round since 2010.
"""

from contextlib import closing, redirect_stdout
from datetime import date, datetime, timezone
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts.daily import run as daily
from scripts.forecasters import store
from scripts.ingestion import cli
from scripts.ingestion.collectors import ecb_spf
from scripts.sources import permissions

SAMPLES = Path(__file__).parent / "fixtures" / "collectors" / "ecb_spf"
DATA = "https://data-api.ecb.europa.eu/service/data/SPF/Q.U2.ASSU.OIL..Q.AVG+NUM?format=csvdata&startPeriod=2025"
RELEASES = "https://www.ecb.europa.eu/stats/ecb_surveys/survey_of_professional_forecasters/html/all-releases.en.html"
PAGES = "https://www.ecb.europa.eu/stats/ecb_surveys/survey_of_professional_forecasters/html/"
# The rounds since 2025 and their days, as the list of releases shows them.
PUBLISHED = {"2025-01": "2025-01-31", "2025-04": "2025-04-22", "2025-07": "2025-07-25", "2025-10": "2025-10-31",
             "2026-01": "2026-02-06", "2026-04": "2026-05-04", "2026-07": "2026-07-24", "2026-10": "2026-10-30"}


class ECB:
    """The data service and the list of releases; anything else asked for is an error."""

    def __init__(self):
        self.pages = {DATA: (SAMPLES / "spf-oil-avg-num-2025.csv").read_bytes(),
                      RELEASES: (SAMPLES / "all-releases.en.html").read_bytes()}
        self.requested = []

    def __call__(self, url):
        self.requested.append(url)
        return self.pages[url]

    def edit(self, url, old, new, count=1):
        """Replace `old` with `new` in a reply, `count` times, which must all be there."""
        text = self.pages[url].decode()
        if text.count(old) < count:
            raise AssertionError(f"{old!r} is not in the reply {count} times")
        self.pages[url] = text.replace(old, new, count).encode()

    def rows(self, year, survey_round):
        """The data reply's lines for the average and the count of a year in a round."""
        return [line for line in self.pages[DATA].decode().splitlines(keepends=True)
                if line.split(",")[5] == year and line.split(",")[8] == survey_round]

    def add(self, *lines):
        self.pages[DATA] += "".join(lines).encode()

    def change(self, year, survey_round, kind, **fields):
        """Set fields of the line for a year's average (AVG) or count (NUM) in a round, or with no fields drop it."""
        lines = self.pages[DATA].decode().splitlines(keepends=True)
        header, found = lines[0].rstrip().split(","), []
        for line in lines:
            cells = dict(zip(header, line.rstrip("\r\n").split(","), strict=True))
            if (cells["FCT_HORIZON"], cells["TIME_PERIOD"], cells["FCT_SOURCE"]) != (year, survey_round, kind):
                found.append(line)
            elif fields:
                found.append(",".join({**cells, **fields}.values()) + "\r\n")
        if len(found) != len(lines) - (not fields):
            raise AssertionError(f"no line for {kind} {year} in {survey_round}")
        self.pages[DATA] = "".join(found).encode()


class ECBSurveyTest(unittest.TestCase):
    def setUp(self):
        self.archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "eia.sqlite3"
        self.site = ECB()
        self.enterContext(patch.object(cli, "fetch", self.site))
        self.enterContext(patch.object(ecb_spf, "REQUEST_INTERVAL", 0))

    def collect(self, day=date(2026, 12, 28)):
        with redirect_stdout(io.StringIO()), patch.object(store, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(day.year, day.month, day.day, 3, 40, tzinfo=timezone.utc)
            return cli.refresh("ecb_spf", None, day, self.archive, server=True)

    def saved(self, columns="edition, target_year, value, contributors", where="copy > 0"):
        with closing(sqlite3.connect(self.archive)) as db:
            return db.execute(f"SELECT {columns} FROM forecaster_figures WHERE {where} "
                              "ORDER BY series_id, edition, target_year, copy").fetchall()

    def test_each_round_since_2025_gives_its_average_and_how_many_forecasters_gave_one(self):
        run = self.collect()
        self.assertEqual(self.saved(where="target_year = '2026'"), [
            ("2025-01", "2026", 72.4705693918975, 40), ("2025-04", "2026", 70.17796115951622, 37),
            ("2025-07", "2026", 65.07040613181113, 36), ("2025-10", "2026", 64.38353232721904, 42)])
        self.assertEqual([edition for edition, in self.saved("edition", "target_year = '2027'")], list(PUBLISHED))
        self.assertEqual((run.added, run.notes), (0, []))

    def test_each_round_counts_from_the_day_the_list_of_releases_gives_and_links_its_own_page(self):
        self.collect()
        self.assertEqual(dict(self.saved("DISTINCT edition, published_on")), PUBLISHED)
        found, = self.saved("edition_name, copy, available_from, url, locator",
                            "edition = '2025-07' AND target_year = '2027'")
        # The list names no quarter for this round, and its page is the one without a press release beside it.
        self.assertEqual(found, ("Third quarter of 2025", 1, "2025-07-25", PAGES + "ecb.spf2025q3.en.html",
                                 "SPF.Q.U2.ASSU.OIL.2027.Q.AVG, 2025-Q3"))
        found, = self.saved("url", "edition = '2025-04' AND target_year = '2026'")
        self.assertEqual(found, (PAGES + "ecb.spf2025q2~810f7c3300.en.html",))

    def test_rounds_before_2025_are_left_out_when_the_reply_holds_them(self):
        self.collect()
        before = self.saved("*")
        self.site.pages[DATA] = (SAMPLES / "spf-oil-avg-num-all.csv").read_bytes()
        self.assertEqual(self.collect(date(2026, 12, 29)).observations, 0)
        self.assertEqual(self.saved("*"), before)

    def test_a_round_never_gives_a_figure_for_its_own_year_or_an_earlier_one(self):
        # The service gives none: 2026's line ends with October 2025's round, the last before the year.
        self.collect()
        self.assertEqual(self.saved("max(edition)", "target_year = '2026'"), [("2025-10",)])
        self.assertEqual(self.saved("max(edition)", "target_year = '2027'"), [("2026-10",)])

    def test_a_figure_a_round_gave_for_its_own_year_or_an_earlier_one_is_left_out_and_the_rest_kept(self):
        for year in ("2026", "2025"):
            self.site.add(*(row.replace(",2027,", f",{year},").replace(".2027.", f".{year}.")
                            for row in self.site.rows("2027", "2026-Q1")))
        self.collect()
        self.assertEqual(self.saved("target_year", "edition = '2026-01'"), [("2027",), ("2028",), ("2030",)])

    def test_a_round_the_list_of_releases_does_not_give_yet_waits_and_is_reported(self):
        listed = self.site.pages[RELEASES]
        self.site.edit(RELEASES, "html/ecb.spf2026q4.en.html", "html/ecb.spf2026q4-draft.en.html", count=2)
        run = self.collect()
        self.assertEqual(self.saved("max(edition)"), [("2026-07",)])
        self.assertEqual(run.observations, 21)
        note, = run.notes
        self.assertIn("round of the fourth quarter of 2026 is in its data service but not in its list", note)
        self.site.pages[RELEASES] = listed
        run = self.collect(date(2026, 12, 29))
        self.assertEqual((run.observations, run.notes), (3, []))
        self.assertEqual(self.saved("DISTINCT published_on", "edition = '2026-10'"), [("2026-10-30",)])

    def test_a_round_that_is_due_and_in_neither_reply_is_reported_once_its_second_month_is_over(self):
        self.assertEqual(self.collect(date(2027, 2, 28)).notes, [])
        run = self.collect(date(2027, 3, 1))
        note, = run.notes
        self.assertIn("round of the first quarter of 2027 should be out and is in neither its data service", note)
        self.assertEqual(self.saved("max(edition)"), [("2026-10",)])
        note, = self.collect(date(2027, 6, 1)).notes
        self.assertIn("first quarter of 2027, round of the second quarter of 2027 should be out", note)

    def test_a_due_round_the_list_of_releases_gives_and_the_data_service_does_not_is_reported(self):
        self.site.edit(RELEASES, '<dl class="ecb-basicList">', '<dl class="ecb-basicList"><dt isoDate="2027-02-05"></dt>'
                       '<dd><div class="title"><a href="ecb.spf2027q1.en.html">First quarter</a></div></dd>')
        self.assertEqual(self.collect(date(2027, 2, 28)).notes, [])
        note, = self.collect(date(2027, 3, 1)).notes
        self.assertIn("round of the first quarter of 2027 should be out and is in its list of survey releases but not "
                      "in its data service", note)

    def test_a_later_run_reads_the_two_replies_again_and_changes_nothing(self):
        self.collect()
        before, self.site.requested = self.saved("*"), []
        self.assertEqual(self.collect(date(2026, 12, 29)).observations, 0)
        self.assertEqual(sorted(self.site.requested), [DATA, RELEASES])
        self.assertEqual(self.saved("*"), before)

    def test_a_corrected_figure_is_saved_beside_the_first_and_counts_from_the_day_it_was_collected(self):
        self.collect()
        self.site.edit(DATA, "2026-Q4,79.7041080074225,", "2026-Q4,81.5,")
        self.assertEqual(self.collect(date(2027, 1, 5)).observations, 1)
        self.assertEqual(self.saved("copy, value, contributors, published_on, available_from",
                                    "edition = '2026-10' AND target_year = '2027'"),
                         [(1, 79.7041080074225, 40, "2026-10-30", "2026-10-30"), (2, 81.5, 40, "2026-10-30", "2027-01-05")])
        self.assertEqual(self.collect(date(2027, 1, 6)).observations, 0)  # it is compared with the newest copy

    def test_a_change_the_nearest_cent_does_not_show_saves_nothing_and_keeps_the_first_value(self):
        self.collect()
        self.site.edit(DATA, "2026-Q4,79.7041080074225,", "2026-Q4,79.7041080074231,")
        self.assertEqual(self.collect(date(2027, 1, 5)).observations, 0)
        self.site.edit(DATA, "2026-Q4,79.7041080074231,", "2026-Q4,79.6950001,")
        self.assertEqual(self.collect(date(2027, 1, 6)).observations, 0)
        self.assertEqual(self.saved("copy, value", "edition = '2026-10' AND target_year = '2027'"),
                         [(1, 79.7041080074225)])

    def test_a_change_of_one_cent_is_saved_as_a_corrected_copy(self):
        self.collect()
        self.site.edit(DATA, "2026-Q4,79.7041080074225,", "2026-Q4,79.71,")
        self.assertEqual(self.collect(date(2027, 1, 5)).observations, 1)
        self.assertEqual(self.saved("copy, value", "edition = '2026-10' AND target_year = '2027'"),
                         [(1, 79.7041080074225), (2, 79.71)])

    def test_a_second_change_on_the_day_of_the_first_waits_for_the_next_run(self):
        self.collect()
        self.site.edit(DATA, "2026-Q4,79.7041080074225,", "2026-Q4,81.5,")
        self.collect(date(2027, 1, 5))
        self.site.edit(DATA, "2026-Q4,81.5,", "2026-Q4,82.5,")
        self.assertEqual(self.collect(date(2027, 1, 5)).observations, 0)
        self.assertEqual(self.collect(date(2027, 1, 6)).observations, 1)

    def refused(self, message, day=date(2026, 12, 28)):
        """The collection fails with this message, and the figures saved before stay as they were."""
        before = self.saved("*") if self.archive.exists() else []
        with self.assertRaisesRegex(ValueError, message):
            self.collect(day)
        self.assertEqual(self.saved("*"), before)

    def test_a_reply_that_is_too_large_or_holds_no_oil_price_is_refused(self):
        self.collect()
        good = self.site.pages[DATA]
        self.site.pages[DATA] = b"x" * (ecb_spf.MAX_BYTES + 1)
        self.refused("data service's reply is 1,000,001 bytes, over 1,000,000")
        self.site.pages[DATA], self.site.pages[RELEASES] = good, b"x" * (ecb_spf.MAX_BYTES + 1)
        self.refused("list of survey releases is 1,000,001 bytes, over 1,000,000")
        self.site.pages[RELEASES] = (SAMPLES / "all-releases.en.html").read_bytes()
        header = good.split(b"\r\n")[0] + b"\r\n"
        for reply in (b"<html>Service unavailable</html>", b"", header, header.replace(b"OBS_VALUE", b"VALUE"), good.replace(b",UNIT_MULT", b",MULT"),
                      header + b"".join(line.encode() for line in self.site.rows("LT", "2026-Q4")), b"\xff\xfe"):
            with self.subTest(reply[:40]):
                self.site.pages[DATA] = reply
                self.refused("data service's reply is refused: it holds no oil price for a calendar year")

    def test_a_changed_data_reply_is_refused_and_the_saved_figures_stay(self):
        self.collect()
        good, site = self.site.pages[DATA], self.site
        for message, change in {
            "average for 2027 in the round 2026-Q4 is given twice": lambda: site.add(*site.rows("2027", "2026-Q4")[:1]),
            "2026-Q4 gives an average for 2027 without the number of forecasters": lambda: site.change("2027", "2026-Q4", "NUM"),
            "2026-Q4 gives the number of forecasters for 2027 without an average": lambda: site.change("2027", "2026-Q4", "AVG"),
            "number of forecasters for 2027 in the round 2026-Q4 is '40.5'":
                lambda: site.change("2027", "2026-Q4", "NUM", OBS_VALUE="40.5"),
            "number of forecasters for 2027 in the round 2026-Q4 is '0'":
                lambda: site.change("2027", "2026-Q4", "NUM", OBS_VALUE="0"),
            "average for 2027 in the round 2026-Q4 is ''": lambda: site.change("2027", "2026-Q4", "AVG", OBS_VALUE=""),
            "average for 2027 in the round 2026-Q4 is in EUR, not USD":
                lambda: site.change("2027", "2026-Q4", "AVG", UNIT="EUR"),
            r"2027 in the 2026-10 edition of ecb_spf is 7\.97, no plausible price":
                lambda: site.change("2027", "2026-Q4", "AVG", OBS_VALUE="7.97"),
            "average for 2027 in the round 2026-Q4 is 'NaN'": lambda: site.change("2027", "2026-Q4", "AVG", OBS_VALUE="NaN"),
            "average for 2027 in the round 2026-Q4 is '7_9.70'":
                lambda: site.change("2027", "2026-Q4", "AVG", OBS_VALUE="7_9.70"),
            "average for 2027 in the round 2026-Q4 is ' 79.70'":
                lambda: site.change("2027", "2026-Q4", "AVG", OBS_VALUE=" 79.70"),
            "average for 2027 in the round 2026-Q4 is '7.97e1'":
                lambda: site.change("2027", "2026-Q4", "AVG", OBS_VALUE="7.97e1"),
            "average for 2027 in the round 2026-Q4 has a unit multiplier of '3', not 0":
                lambda: site.change("2027", "2026-Q4", "AVG", UNIT_MULT="3"),
            "number of forecasters for 2027 in the round 2026-Q4 has a unit multiplier of '', not 0":
                lambda: site.change("2027", "2026-Q4", "NUM", UNIT_MULT=""),
            "a row other than an average or a count: SPF.Q.U2.ASSU.OIL.2027.Q.MED":
                lambda: site.change("2027", "2026-Q4", "AVG", KEY="SPF.Q.U2.ASSU.OIL.2027.Q.MED", FCT_SOURCE="MED"),
            "a row other than an average or a count: SPF.Q.U2.ASSU.OIL.P12M.Q.ID001":
                lambda: site.change("P12M", "2026-Q4", "NUM", KEY="SPF.Q.U2.ASSU.OIL.P12M.Q.ID001", FCT_SOURCE="ID001"),
            "a row other than an average or a count: SPF.Q.U2.ASSU.GDP.2027.Q.AVG":
                lambda: site.change("2027", "2026-Q4", "AVG", KEY="SPF.Q.U2.ASSU.GDP.2027.Q.AVG"),
            "the round 2026-Q4 gives 2032, outside 2027 to 2031": lambda: site.add(*(
                row.replace("2031", "2032") for row in site.rows("2031", "2026-Q4"))),
            "the round 2026-Q4 gives no figure for 2028": lambda: (
                site.change("2028", "2026-Q4", "AVG"), site.change("2028", "2026-Q4", "NUM")),
            "2031 in the 2026-10 edition of ecb_spf was saved before and is no longer there": lambda: (
                site.change("2031", "2026-Q4", "AVG"), site.change("2031", "2026-Q4", "NUM")),
            "round of the first quarter of 2025 was saved before and is no longer in its data service's reply":
                lambda: [site.change(year, "2025-Q1", kind) for year in ("2026", "2027", "2029") for kind in ("AVG", "NUM")],
        }.items():
            with self.subTest(message):
                self.site.pages[DATA] = good
                change()
                self.refused(message)

    def test_a_saved_round_that_gains_a_year_is_refused_and_the_saved_figures_stay(self):
        # The request asks for every year from the start, so a year added later would count from the round's day.
        self.collect()
        self.assertEqual(self.saved("target_year", "edition = '2025-01'"), [("2026",), ("2027",), ("2029",)])
        self.site.add(*(row.replace(",2027,", ",2028,").replace(".2027.", ".2028.")
                        for row in self.site.rows("2027", "2025-Q1")))
        self.refused("ECB_SPF_BRENT for 2028 in the 2025-01 edition of ecb_spf was not there when the edition was saved",
                     date(2026, 12, 29))

    def test_a_changed_list_of_releases_is_refused_and_the_saved_figures_stay(self):
        self.collect()
        good, site = self.site.pages[RELEASES], self.site
        for message, change in {
            "lists no round of the survey": lambda: site.pages.update({RELEASES: good.replace(b"/ecb.spf", b"/ecb.")}),
            "lists the round 2026-Q4 on 2026-10-30 and on 2026-11-02": lambda: site.edit(
                RELEASES, '<dl class="ecb-basicList">', '<dl class="ecb-basicList"><dt isoDate="2026-11-02"></dt><dd>'
                '<div class="title"><a href="ecb.spf2026q4.en.html">Revised</a></div></dd>'),
            "dates the round 2026-Q4 '30 October 2026'":
                lambda: site.edit(RELEASES, 'isoDate="2026-10-30"', 'isoDate="30 October 2026"'),
            "dates the round 2026-Q4 2026-09-30, outside its quarter":
                lambda: site.edit(RELEASES, 'isoDate="2026-10-30"', 'isoDate="2026-09-30"'),
            "round of the third quarter of 2026 was saved before and is no longer in its list of survey releases":
                lambda: site.edit(RELEASES, "ecb.spf2026q3.en.html", "ecb.spf2026q3-draft.en.html", count=2),
        }.items():
            with self.subTest(message):
                self.site.pages[RELEASES] = good
                change()
                self.refused(message)

    def test_an_odd_entry_for_a_round_before_2025_is_no_reason_to_refuse_the_list(self):
        self.site.edit(RELEASES, '<dl class="ecb-basicList">', '<dl class="ecb-basicList"><dt isoDate="2024-11-05"></dt>'
                       '<dd><div class="title"><a href="ecb.spf2024q4.en.html">Revised</a></div></dd>')  # a second day
        self.site.edit(RELEASES, 'isoDate="2019-10-25"', 'isoDate="2020-01-10"')  # outside its quarter
        self.collect()
        self.assertEqual(dict(self.saved("DISTINCT edition, published_on")), PUBLISHED)

    def test_a_round_dated_ahead_is_refused(self):
        self.site.edit(RELEASES, 'isoDate="2026-10-30"', 'isoDate="2026-12-30"')
        self.refused("2027 in the 2026-10 edition of ecb_spf is dated 2026-12-30, which is still ahead")

    def test_the_dry_run_lists_both_replies_and_every_figure_and_saves_nothing(self):
        self.site.edit(RELEASES, "html/ecb.spf2026q4.en.html", "html/ecb.spf2026q4-draft.en.html", count=2)
        with redirect_stdout(io.StringIO()) as output:
            ecb_spf.dry_run(self.site)
        for line in ("43,253 bytes  " + DATA, "Third quarter of 2026, published 2026-07-24, " + PAGES + "ecb.spf2026q3.en.html",
                     "2027 = 73.2091 from 38 (SPF.Q.U2.ASSU.OIL.2027.Q.AVG, 2026-Q3)",
                     "Waiting for a publication day: round of the fourth quarter of 2026"):
            self.assertIn(line, output.getvalue())
        self.assertNotIn("2026-Q4)", output.getvalue())
        self.assertFalse(self.archive.exists())

    def test_the_nightly_run_knows_the_survey_and_leaves_it_out_until_its_first_collection_is_approved(self):
        self.assertIn("ecb_spf", daily.DAILY_SOURCES)
        self.assertIn("ecb_spf", daily.PAUSED_SOURCES)

    def test_the_survey_can_be_shown_credited_and_taken_off_with_the_off_switch(self):
        root = self.archive.parent
        before = permissions.permissions(root)
        self.assertTrue(before.may("show", "ECB_SPF_BRENT"))
        self.assertIn("Source: ECB Survey of Professional Forecasters", before.terms["ECB_SPF_BRENT"].credit)
        permissions.switch(root, ["ECB_SPF_BRENT"], off=True)
        self.assertFalse(permissions.permissions(root).may("show", "ECB_SPF_BRENT"))
        self.assertTrue(permissions.permissions(root).may("show", "WB_BRENT"))


if __name__ == "__main__":
    unittest.main()
