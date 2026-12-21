"""US PCE price indexes from the Bureau of Economic Analysis' data API, collected from a saved copy of the real reply
(tests/fixtures/collectors/bea/, 2026-12-21, the key replaced by "[key]")."""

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

from scripts.ingestion import cli
from scripts.ingestion.collectors import bea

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

    def test_a_copy_is_saved_again_only_when_a_kept_figure_changes(self):
        self.assertEqual(self.collect().files, 1)
        # Every reply states when it was made, so the bytes differ even when no figure does.
        self.bea.reply = REPLY.replace(b'"2026-12-21T21:12:34.973"', b'"2026-12-22T09:00:00.000"')
        self.assertEqual(self.collect().files, 0)
        # A line not kept changes: nothing kept did.
        self.bea.reply = changed(REPLY, "DGDSRG", "2026M10", "1.0")
        self.assertEqual(self.collect().files, 0)
        self.bea.reply = changed(REPLY, "DPCERG", "2026M09", "129.001")
        self.assertEqual(self.collect().files, 1)
        self.assertEqual(len(self.copies()), 2)


if __name__ == "__main__":
    unittest.main()
