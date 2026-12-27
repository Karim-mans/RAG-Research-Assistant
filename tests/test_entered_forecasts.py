"""The hand-entered forecasts (scripts/forecasters/entered.json): Australia's and the IMF's figures, which no script
reads. Each test goes through what entered.figures returns or refuses."""

from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.forecasters.entered import EnteredError, figures
from scripts.forecasters.registry import BY_SERIES
from scripts.ingestion.storage import prepare_database
from scripts.sources.permissions import permissions, switch

# The figures Karim approved on 2026-12-27: (edition, published, target year, US dollars a barrel).
APPROVED = {
    "AU_REQ_BRENT": [
        ("2025-03", "2025-03-31", "2025", 69.91), ("2025-03", "2025-03-31", "2026", 66.88),
        ("2025-03", "2025-03-31", "2027", 64.54),
        ("2025-06", "2025-06-30", "2025", 70.33), ("2025-06", "2025-06-30", "2026", 64.01),
        ("2025-06", "2025-06-30", "2027", 58.14),
        ("2025-09", "2025-10-07", "2025", 69.93), ("2025-09", "2025-10-07", "2026", 62.25),
        ("2025-09", "2025-10-07", "2027", 58.50),
        ("2025-12", "2025-12-19", "2025", 68.94), ("2025-12", "2025-12-19", "2026", 57.50),
        ("2025-12", "2025-12-19", "2027", 51.75),
        ("2026-06", "2026-07-03", "2026", 88.24), ("2026-06", "2026-07-03", "2027", 78.06),
        ("2026-09", "2026-10-02", "2026", 95.67), ("2026-09", "2026-10-02", "2027", 73.57),
        ("2026-12", "2026-12-21", "2026", 95.83), ("2026-12", "2026-12-21", "2027", 91.53)],
    "IMF_WEO_OIL": [
        ("2025-04", "2025-04-22", "2025", 66.94), ("2025-04", "2025-04-22", "2026", 62.38),
        ("2025-10", "2025-10-14", "2025", 68.92), ("2025-10", "2025-10-14", "2026", 65.84),
        ("2026-04", "2026-04-14", "2026", 82.22), ("2026-04", "2026-04-14", "2027", 75.97),
        ("2026-10", "2026-10-13", "2026", 95.74), ("2026-10", "2026-10-13", "2027", 87.39)],
}

AUSTRALIA = {
    "series_id": "AU_REQ_BRENT", "years": "calendar", "prices": "nominal",
    "editions": [{
        "edition": "2025-09", "name": "September 2025", "published_on": "2025-10-07",
        "url": "https://www.industry.gov.au/sites/default/files/2025-10/resources-and-energy-quarterly-september-2025.pdf",
        "read_on": "2026-12-27",
        "figures": [{"year": "2027", "value": 58.5, "locator": "Table 7.1 Oil outlook, page 75; sheet Oil, cell K16"}],
    }],
}


class EnteredCase(unittest.TestCase):
    def read(self, *series):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "entered.json"
        path.write_text(json.dumps({"series": list(series)}), encoding="utf-8")
        return figures(path)

    def refused(self, message, change):
        entry = deepcopy(AUSTRALIA)
        change(entry, entry["editions"][0], entry["editions"][0]["figures"][0])
        with self.assertRaises(EnteredError) as raised:
            self.read(entry)
        self.assertIn(message, str(raised.exception))


class EnteredTests(EnteredCase):
    def test_a_figure_comes_back_as_a_row_of_the_archive(self):
        row, = self.read(AUSTRALIA)
        self.assertEqual({key: value for key, value in row.items() if key != "sha256"}, {
            "source_id": "australia_req", "series_id": "AU_REQ_BRENT", "edition": "2025-09",
            "edition_name": "September 2025", "target_year": "2027", "copy": 1, "value": 58.5, "contributors": None,
            "published_on": "2025-10-07", "available_from": "2025-10-07",
            "url": "https://www.industry.gov.au/sites/default/files/2025-10/resources-and-energy-quarterly-september-2025.pdf",
            "locator": "Table 7.1 Oil outlook, page 75; sheet Oil, cell K16", "retrieved_at": "2026-12-27"})

    def test_each_row_can_be_saved_in_the_archive_as_it_is(self):
        rows = self.read(AUSTRALIA)
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            columns = ", ".join(rows[0])
            with db:
                db.executemany(f"INSERT INTO forecaster_figures ({columns}) VALUES ({', '.join(':' + c for c in rows[0])})",
                               rows)
            self.assertEqual(db.execute("SELECT value, typeof(value), sha256 != '' FROM forecaster_figures").fetchall(),
                             [(58.5, "real", 1)])

    def test_a_figure_without_a_publication_day_or_a_link_is_refused(self):
        for field in ("published_on", "url"):
            with self.subTest(field):
                self.refused(f"lacks {field}", lambda _, edition, __, field=field: edition.pop(field))
                self.refused(f"{field}: None", lambda _, edition, __, field=field: edition.update({field: None}))
        self.refused("an https link", lambda _, edition, __: edition.update(url="industry.gov.au/report.pdf"))
        self.refused("a date", lambda _, edition, __: edition.update(published_on="7 Oct 2025"))

    def test_only_calendar_years_and_nominal_prices_are_taken(self):
        self.refused("'July to June' is not one of calendar", lambda entry, _, __: entry.update(years="July to June"))
        self.refused("'real' is not one of nominal", lambda entry, _, __: entry.update(prices="real"))
        self.refused("'2025-26' is not a year", lambda _, __, figure: figure.update(year="2025-26"))

    def test_a_figure_the_published_file_would_refuse_is_refused_here(self):
        self.refused("5850 is no plausible price", lambda _, __, figure: figure.update(value=5850))
        self.refused("2024: a figure from after the year was over", lambda _, __, figure: figure.update(year="2024"))
        self.refused("2027: a second copy", lambda _, edition, figure: edition["figures"].append(dict(figure)))

    def test_only_the_forecasters_no_script_reads_may_be_entered_each_once(self):
        self.refused("WB_BRENT: not a series entered by hand", lambda entry, _, __: entry.update(series_id="WB_BRENT"))
        self.refused("AU_BRENT: not a series entered by hand", lambda entry, _, __: entry.update(series_id="AU_BRENT"))
        with self.assertRaisesRegex(EnteredError, "AU_REQ_BRENT: given twice"):
            self.read(AUSTRALIA, AUSTRALIA)

    def test_an_edition_whose_name_or_days_disagree_is_refused(self):
        # September 2025 came out on 7 October: a later publication than the edition's month is normal, not an earlier one.
        self.refused("'October 2025' is not the name of 2025-09", lambda _, edition, __: edition.update(name="October 2025"))
        self.refused("published before its month", lambda _, edition, __: edition.update(published_on="2025-08-29"))
        self.refused("read before it was published", lambda _, edition, __: edition.update(read_on="2025-10-06"))

    def test_editions_are_listed_once_each_in_order(self):
        def add(entry, edition, _):
            entry["editions"].insert(0, {**deepcopy(edition), "edition": "2025-12", "name": "December 2025",
                                         "published_on": "2025-12-19"})
        self.refused("editions are repeated or out of order", add)
        self.refused("editions are repeated or out of order", lambda entry, edition, _: entry["editions"].append(edition))


class RepositoryFileTests(unittest.TestCase):
    def setUp(self):
        self.rows = figures()

    def test_it_holds_the_approved_figures_and_no_other(self):
        self.assertEqual({series: [(r["edition"], r["published_on"], r["target_year"], r["value"]) for r in self.rows
                                   if r["series_id"] == series] for series in APPROVED}, APPROVED)
        self.assertEqual(len(self.rows), 26)

    def test_each_figure_says_where_it_was_read_and_when(self):
        for row in self.rows:
            with self.subTest(row["series_id"], edition=row["edition"], year=row["target_year"]):
                self.assertEqual(row["retrieved_at"], "2026-12-27")
                self.assertRegex(row["locator"], r"page \d+")
                self.assertRegex(row["url"], r"^https://www\.(industry\.gov\.au|imf\.org)/.+\.pdf$")
                self.assertEqual(row["source_id"], {"AU_REQ_BRENT": "australia_req", "IMF_WEO_OIL": "imf_weo"}[row["series_id"]])

    def test_the_imfs_figures_are_shown_with_their_note_and_never_counted(self):
        imf = {BY_SERIES[row["series_id"]] for row in self.rows if row["source_id"] == "imf_weo"}
        self.assertEqual([(f.counted, "not Brent" in f.note) for f in imf], [(False, True)])


class OffSwitchTests(unittest.TestCase):
    """The owner's `series off ID` takes a forecaster off every page (scripts/sources/permissions.py)."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_each_hand_entered_series_is_shown_with_a_credit_until_switched_off_and_again_when_on(self):
        for series in ("AU_REQ_BRENT", "IMF_WEO_OIL"):
            with self.subTest(series):
                self.assertTrue(permissions(self.root).may("show", series))
                self.assertTrue(permissions(self.root).terms[series].credit)
                switch(self.root, [series], off=True)
                now = permissions(self.root)
                self.assertFalse(now.may("show", series))
                self.assertFalse(now.may("download", series))
                # Another publisher's series: EIA's text stays searchable, and the other forecaster stays shown.
                self.assertEqual(now.withheld_publishers(), frozenset())
                other, = {"AU_REQ_BRENT", "IMF_WEO_OIL"} - {series}
                self.assertTrue(now.may("show", other))
                switch(self.root, [series], off=False)
                self.assertTrue(permissions(self.root).may("show", series))

    def test_neither_is_given_to_the_research_assistant_or_quoted(self):
        for series in ("AU_REQ_BRENT", "IMF_WEO_OIL"):
            self.assertFalse(permissions(self.root).may("model", series), series)
            self.assertFalse(permissions(self.root).may("quote", series), series)


if __name__ == "__main__":
    unittest.main()
