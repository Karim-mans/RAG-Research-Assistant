"""US PCE price indexes from the Bureau of Economic Analysis' data API, collected from a saved copy of the real reply
(tests/fixtures/collectors/bea/, 2026-12-21, the key replaced by "[key]"), and the Inflation page's PCE figures
worked out from the copies the collector keeps."""

from contextlib import closing, redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import traceback
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from scripts.economy.inflation import write_inflation
from scripts.ingestion import cli
from scripts.ingestion.collectors import bea
from scripts.ingestion.storage import prepare_database, store_article

REPLY = (Path(__file__).parent / "fixtures" / "collectors" / "bea" / "T20804_M_2023-2026.json").read_bytes()
KEY = "0A1B2C3D-4E5F-6071-8293-A4B5C6D7E8F9"  # 36 characters, like a real UserID
REQUEST = ("method=GetData&DataSetName=NIPA&TableName=T20804&Frequency=M&Year=2023,2024,2025,2026"
           "&ResultFormat=JSON")
SAVED_URL = f"https://apps.bea.gov/api/data?{REQUEST}"


def changed(reply, series, month, value):
    """The reply with one month of one series set to another value, as a revision would."""
    data = json.loads(reply)
    row, = (r for r in data["BEAAPI"]["Results"]["Data"] if (r["SeriesCode"], r["TimePeriod"]) == (series, month))
    row["DataValue"] = value
    return json.dumps(data).encode()


class FakeBea:
    """apps.bea.gov answering with the saved reply, the key echoed back as BEA does, or what a test sets."""

    def __init__(self):
        self.reply = REPLY
        self.asked = []

    def __call__(self, url):
        query = parse_qs(urlsplit(url).query)
        self.asked.append(query)
        if query.get("UserID") != [KEY]:
            return b""  # what BEA gives a request without a valid key
        return self.reply.replace(b"[key]", KEY.lower().encode())  # echoed, in another case than sent


class BeaCollectorTest(unittest.TestCase):
    def setUp(self):
        self.archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "eia.sqlite3"
        self.bea = FakeBea()
        self.enterContext(patch.object(cli, "fetch", self.bea))
        self.enterContext(patch.dict("os.environ", {"BEA_API_KEY": KEY}))

    def collect(self, since=None, until=date(2026, 12, 21)):
        with redirect_stdout(io.StringIO()) as said:
            run = cli.refresh("bea", since, until, self.archive, server=True)
        self.said = said.getvalue()
        return run

    def copies(self):
        with closing(sqlite3.connect(self.archive)) as db:
            return db.execute("SELECT url, raw_html FROM snapshots WHERE document_json ->> '$.source' = 'bea' "
                              "ORDER BY id").fetchall()

    def test_one_request_asks_for_the_monthly_table_from_two_years_before_the_coverage_start(self):
        run = self.collect()
        query, = self.bea.asked
        self.assertEqual({k: v[0] for k, v in query.items() if k != "UserID"}, {
            "method": "GetData", "DataSetName": "NIPA", "TableName": "T20804", "Frequency": "M",
            "Year": "2023,2024,2025,2026", "ResultFormat": "JSON"})
        # 46 months, January 2023 to October 2026, of the two series kept; the other 29 lines are not read.
        self.assertEqual((run.processed, run.files), (92, 1))
        (url, raw), = self.copies()
        self.assertEqual(url, SAVED_URL)
        self.assertEqual(raw, REPLY)  # BEA's reply as sent, but for the key

    def test_only_the_two_pce_series_are_kept_and_october_2025_has_its_figure(self):
        figures = bea.parse(REPLY)
        self.assertEqual(set(figures), {"DPCERG", "DPCCRG"})
        self.assertEqual((figures["DPCERG"]["2025-10"], figures["DPCCRG"]["2025-10"]), (127.79, 127.165))
        self.assertEqual((min(figures["DPCERG"]), max(figures["DPCERG"]), len(figures["DPCERG"])),
                         ("2023-01", "2026-10", 46))

    def test_the_key_is_nowhere_in_the_archive_its_files_or_what_is_printed(self):
        self.collect()
        folder = self.archive.parent
        for path in folder.rglob("*"):
            if path.is_file():
                self.assertNotIn(KEY.lower().encode(), path.read_bytes().lower(), path)
        self.assertNotIn(KEY.lower(), self.said.lower())
        (_, raw), = self.copies()
        params = json.loads(raw)["BEAAPI"]["Request"]["RequestParam"]
        self.assertIn({"ParameterName": "USERID", "ParameterValue": "[key]"}, params)

    def test_a_failed_request_names_neither_the_key_nor_carries_it_in_its_traceback(self):
        def refuse(url):
            raise HTTPError(url, 500, f"Server error for {url}", None, None)
        with patch.object(cli, "fetch", refuse), self.assertRaises(RuntimeError) as caught:
            self.collect()
        text = "".join(traceback.format_exception(caught.exception))
        self.assertIn("did not answer", text)
        self.assertNotIn(KEY, text)

    def test_a_key_echoed_in_a_form_not_recognised_stops_the_run_before_anything_is_saved(self):
        self.bea.reply = REPLY.replace(b'"[key]"', b'"[key] "')
        with self.assertRaisesRegex(ValueError, "repeats the key"):
            self.collect()
        self.assertEqual(self.copies(), [])

    def test_without_a_key_nothing_is_asked(self):
        with patch.dict("os.environ", {"BEA_API_KEY": " "}), self.assertRaisesRegex(ValueError, "BEA_API_KEY is not set"):
            self.collect()
        self.assertEqual(self.bea.asked, [])

    def test_replies_without_the_expected_figures_are_refused_saying_what_was_seen(self):
        error = {"BEAAPI": {"Request": {"RequestParam": []}, "Results": {"Error": {
            "APIErrorCode": "40", "APIErrorDescription": "The dataset requested requires parameter TableName"}}}}
        top_error = {"BEAAPI": {"Error": {"APIErrorCode": "3", "APIErrorDescription": "The UserId provided is inactive."}}}
        cases = {
            b"": "empty reply",
            b"<html>busy</html>": "not its JSON reply",
            json.dumps(error).encode(): "40 The dataset requested requires parameter TableName",
            json.dumps(top_error).encode(): "3 The UserId provided is inactive",
            REPLY.replace(b'"DPCCRG"', b'"DPCXRG"'): "no rows for DPCCRG",
            REPLY.replace(b'"PCE excluding food and energy"', b'"Something else"'): "DPCCRG.*Something else",
            REPLY.replace(b"2017=100", b"2025=100"): "2017=100",
            changed(REPLY, "DPCERG", "2025M10", "(NA)"): "NA.*DPCERG in 2025-10",
            changed(REPLY, "DPCERG", "2025M10", "nan"): "nan.*DPCERG in 2025-10",
        }
        for reply, said in cases.items():
            with self.subTest(said), self.assertRaisesRegex(ValueError, said):
                bea.parse(reply)
        self.bea.reply = json.dumps(top_error).encode()
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.collect()
        self.assertEqual(self.copies(), [])

    def test_a_reply_far_larger_than_the_real_one_is_refused_and_not_saved(self):
        self.bea.reply = REPLY + b" " * bea.MAX_BYTES
        with self.assertRaisesRegex(ValueError, "bytes, over 1,500,000"):
            self.collect()
        self.assertEqual(self.copies(), [])

    def test_a_month_far_from_the_one_before_is_refused_and_the_saved_copy_stays(self):
        self.collect()
        before = self.copies()
        for month, value, said in (("2026M10", "1300.0", "in 2026-09 to 1300.0 in 2026-10"), ("2026M10", "13.27", "to 13.27 in 2026-10"),
                                   ("2023M01", "1200.0", "1200.0 in 2023-01 to "), ("2025M06", "0", "to 0.0 in 2025-06")):
            with self.subTest(month=month, value=value):
                self.bea.reply = changed(REPLY, "DPCERG", month, value)
                with self.assertRaisesRegex(ValueError, f"DPCERG.*{said}"):
                    self.collect()
                self.assertEqual(self.copies(), before)

    def test_the_largest_monthly_changes_on_record_are_accepted(self):
        # Table 2.8.4 from January 1959 to October 2026: 1.23% in March 1980 and -1.18% in November 2008.
        latest = bea.parse(REPLY)["DPCERG"]["2026-09"]
        for change in (1.0123, 0.9882):
            bea.parse(changed(REPLY, "DPCERG", "2026M10", f"{latest * change:.3f}"))

    def test_a_copy_is_saved_again_only_when_a_kept_figure_changes(self):
        self.assertEqual(self.collect().files, 1)
        # Every reply states when it was made, so the bytes differ even when no figure does.
        self.bea.reply = REPLY.replace(b'"2026-12-21T21:12:34.973"', b'"2026-12-22T09:00:00.000"')
        self.assertEqual(self.collect().files, 0)
        # A line not kept changes: nothing kept did.
        self.bea.reply = changed(REPLY, "DGDSRG", "2026M10", "1.0")
        self.assertEqual(self.collect().files, 0)
        # Asked for other years, by hand, with the same figures.
        self.assertEqual(self.collect(since=date(2026, 1, 1)).files, 0)
        self.bea.reply = changed(REPLY, "DPCERG", "2026M09", "129.001")
        self.assertEqual(self.collect().files, 1)
        self.assertEqual(len(self.copies()), 2)


def without(reply, series, month):
    """The reply without one month of one series, as before BEA published it."""
    data = json.loads(reply)
    rows = data["BEAAPI"]["Results"]["Data"]
    rows[:] = [r for r in rows if (r["SeriesCode"], r["TimePeriod"]) != (series, month)]
    return json.dumps(data).encode()


class PceFiguresTest(unittest.TestCase):
    """The Inflation page's PCE block, from copies saved on given days."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def pce(self, *copies):
        with closing(sqlite3.connect(self.folder / "eia.sqlite3")) as db:
            prepare_database(db)
            for n, (day, raw) in enumerate(copies):
                store_article(db, {"source": "bea", "title": "T20804", "url": SAVED_URL, "published_on": None,
                                   "metadata": {"document_id": f"file:bea:{n}", "document_type": "source_file"}},
                              raw, retrieved_at=f"{day}T21:00:00+00:00")
            self.assertEqual(write_inflation(db, self.folder), [])
        us, = json.loads((self.folder / "inflation.json").read_text())["parts"]
        self.us = us
        return us["pce"]

    def test_fourth_quarter_rates_compare_the_october_to_december_average_with_a_year_earlier(self):
        pce = self.pce(("2026-12-21", REPLY))
        self.assertEqual({k: pce[k] for k in ("series_id", "unit")}, {"series_id": "DPCERG", "unit": "%"})
        years = {year["year"]: year for year in pce["years"]}
        # Worked by hand: Q4 2023 averages 121.651, Q4 2024 124.711 and Q4 2025 128.097, as in BEA's quarterly
        # Table 2.4.4.
        self.assertAlmostEqual(years["2024"]["value"], 2.5151184, places=6)  # 124.711 / 121.651, shown as 2.5%
        self.assertAlmostEqual(years["2025"]["value"], 2.7150845, places=6)  # 128.097 / 124.711, shown as 2.7%
        self.assertEqual((years["2025"]["missing"], years["2025"]["seen_on"], years["2025"]["first"]),
                         (None, "2026-12-21", None))
        # November and December 2026 are not out yet.
        self.assertEqual((years["2026"]["value"], years["2026"]["missing"]),
                         (None, "the site holds no figure for November 2026"))
        self.assertEqual(list(years), ["2024", "2025", "2026"])

    def test_pce_without_food_and_energy_has_its_own_block_with_fourth_quarter_rates(self):
        self.pce(("2026-12-21", REPLY))
        core = self.us["pce_core"]
        self.assertEqual({k: core[k] for k in ("series_id", "unit", "url")}, {
            "series_id": "DPCCRG", "unit": "%", "url": "https://www.bea.gov/data/personal-consumption-expenditures-price-index"})
        years = {year["year"]: year for year in core["years"]}
        # Worked by hand from the fixture's DPCCRG rows:
        # Q4 2023: (120.321 + 120.525 + 120.694) / 3 = 120.513333
        # Q4 2024: (123.816 + 123.989 + 124.198) / 3 = 124.001
        # Q4 2025: (127.165 + 127.363 + 127.765) / 3 = 127.431
        self.assertAlmostEqual(years["2024"]["value"], 2.8940090, places=6)  # 124.001 / 120.513333, shown as 2.9%
        self.assertAlmostEqual(years["2025"]["value"], 2.7661067, places=6)  # 127.431 / 124.001, shown as 2.8%
        self.assertEqual((years["2026"]["value"], years["2026"]["missing"]),
                         (None, "the site holds no figure for November 2026"))
        months = {m["period"]: m for m in core["values"]}
        # October 2026, 131.312, against October 2025, 127.165.
        self.assertAlmostEqual(months["2026-10"]["value"], 3.2611174, places=6)
        self.assertEqual(months["2026-10"]["index"], {"value": 131.312, "seen_on": "2026-12-21"})
        # The all-items block is unchanged beside it.
        self.assertEqual(self.us["pce"]["series_id"], "DPCERG")

    def test_a_month_missing_from_the_fourth_quarter_leaves_the_years_rate_missing(self):
        years = {y["year"]: y for y in self.pce(("2026-12-21", without(REPLY, "DPCERG", "2024M11")))["years"]}
        for year in ("2024", "2025"):
            self.assertEqual((years[year]["value"], years[year]["missing"]),
                             (None, "the site holds no figure for November 2024"))

    def test_copies_without_a_year_of_months_give_no_pce_block(self):
        data = json.loads(REPLY)
        data["BEAAPI"]["Results"]["Data"] = [r for r in data["BEAAPI"]["Results"]["Data"] if r["TimePeriod"] >= "2026M01"]
        with self.assertRaises(FileNotFoundError):  # nor any US part, with nothing else held
            self.pce(("2026-12-21", json.dumps(data).encode()))

    def test_october_2025_has_a_rate_since_bea_published_it(self):
        months = {m["period"]: m for m in self.pce(("2026-12-21", REPLY))["values"]}
        self.assertEqual(months["2025-10"]["index"], {"value": 127.79, "seen_on": "2026-12-21"})
        self.assertIsNone(months["2025-10"]["missing"])
        self.assertIsNotNone(months["2026-10"]["value"])
        self.assertEqual((min(months), max(months)), ("2024-01", "2026-10"))

    def test_a_revision_keeps_the_first_value_beside_the_latest_each_with_the_day_first_seen(self):
        revised = changed(REPLY, "DPCERG", "2025M11", "128.500")
        pce = self.pce(("2026-12-21", REPLY), ("2027-01-05", REPLY), ("2027-01-23", revised), ("2027-02-01", revised))
        months = {m["period"]: m for m in pce["values"]}
        self.assertEqual((months["2025-11"]["index"], months["2025-11"]["first"]),
                         ({"value": 128.5, "seen_on": "2027-01-23"}, {"value": 128.045, "seen_on": "2026-12-21"}))
        self.assertIsNone(months["2025-10"]["first"])  # never revised
        self.assertEqual(months["2025-10"]["index"]["seen_on"], "2026-12-21")
        # The rate shown is the latest; the first rate published for the year is kept beside it.
        year = next(y for y in pce["years"] if y["year"] == "2025")
        self.assertEqual((year["seen_on"], year["first"]["seen_on"]), ("2027-01-23", "2026-12-21"))
        self.assertAlmostEqual(year["first"]["value"], 2.7150845, places=6)
        self.assertGreater(year["value"], year["first"]["value"])


if __name__ == "__main__":
    unittest.main()
