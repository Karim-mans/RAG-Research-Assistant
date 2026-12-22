"""Latest observations from EIA's data API: collected from the last one saved, stored without the key, and shown in
the series files beside the outcomes but never counted as one.

The API is faked. Its replies have the documented v2 shape (https://www.eia.gov/opendata/documentation.php: numbers
as strings, the request echoed back); the storage figures are the Weekly Natural Gas Storage Report's for November
and December 2026 and the prices are invented.
"""

from contextlib import closing, redirect_stdout
from dataclasses import replace
from datetime import date, datetime, timezone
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

from scripts.forecasts.files import write_files
from scripts.ingestion import cli
from scripts.ingestion.collectors import eia_api
from tests.forecast_fixtures import fixture_archive

KEY = "fake-key-for-tests"
ROWS = {
    "RNGWHHD": ("natural-gas/pri/fut", "daily", "$/MMBTU",
                {"2026-12-10": "4.12", "2026-12-11": "4.05", "2026-12-14": "3.98"}),
    "RBRTE": ("petroleum/pri/spt", "daily", "$/BBL", {"2026-12-10": "63.4", "2026-12-11": "62.95"}),
    "RWTC": ("petroleum/pri/spt", "daily", "$/BBL", {"2026-12-10": "59.8", "2026-12-11": "59.35"}),
    "NW2_EPG0_SWO_R48_BCF": ("natural-gas/stor/wkly", "weekly", "BCF",
                             {"2026-11-27": "3834", "2026-12-04": "3811", "2026-12-11": "3756"}),
}


class FakeApi:
    """api.eia.gov for the four series: refuses a wrong key, route or frequency and filters by start and end."""

    def __init__(self):
        self.rows = {series: dict(values) for series, (_, _, _, values) in ROWS.items()}
        self.requested = []
        self.change = lambda reply: reply  # what a test alters in every reply

    def __call__(self, url):
        parts, query = urlsplit(url), parse_qs(urlsplit(url).query)
        self.requested.append(query)
        if parts.hostname != "api.eia.gov" or query["api_key"] != [KEY]:
            raise HTTPError(url, 403, "Forbidden", None, None)
        series, = query["facets[series][]"]
        route, frequency, units, _ = ROWS[series]
        if parts.path != f"/v2/{route}/data/" or query["frequency"] != [frequency] or query["data[0]"] != ["value"]:
            raise HTTPError(url, 404, "Not Found", None, None)
        days = [day for day in self.rows[series] if query["start"][0] <= day <= query["end"][0]]
        data = [{"period": day, "series": series, "value": self.rows[series][day], "units": units} for day in days]
        reply = {"response": {"total": str(len(data)), "dateFormat": "YYYY-MM-DD", "frequency": frequency,
                              "data": data},
                 "request": {"command": parts.path, "params": {"api_key": KEY}}, "apiVersion": "2.1.10"}
        return json.dumps(self.change(reply)).encode()


class EiaApiTest(unittest.TestCase):
    def setUp(self):
        self.archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "eia.sqlite3"
        self.api = FakeApi()
        self.enterContext(patch.object(cli, "fetch", self.api))
        self.enterContext(patch.dict("os.environ", {"EIA_API_KEY": KEY}))

    def collect(self, until, since=None):
        with redirect_stdout(io.StringIO()):
            return cli.refresh("eia_api", since, until, self.archive, server=True)

    def saved(self, columns="series_id, observed_on, frequency, value"):
        with closing(sqlite3.connect(self.archive)) as db:
            return db.execute(f"SELECT {columns} FROM latest_observations ORDER BY series_id, observed_on").fetchall()

    def test_prices_and_storage_are_saved_under_the_outlook_series_they_belong_to(self):
        run = self.collect(date(2026, 12, 11))
        self.assertEqual(self.saved(), [
            ("BREPUUS", "2026-12-10", "daily", 63.4), ("BREPUUS", "2026-12-11", "daily", 62.95),
            ("NGHHUUS", "2026-12-10", "daily", 4.12), ("NGHHUUS", "2026-12-11", "daily", 4.05),
            ("NGWGPUS", "2026-11-27", "weekly", 3834.0), ("NGWGPUS", "2026-12-04", "weekly", 3811.0),
            ("NGWGPUS", "2026-12-11", "weekly", 3756.0)])
        self.assertEqual((run.observations, run.added), (7, 0))

    def test_wti_is_not_requested_while_its_feed_is_on_hold_and_is_read_like_brent_once_released(self):
        self.collect(date(2026, 12, 11))
        self.assertNotIn(["RWTC"], [query["facets[series][]"] for query in self.api.requested])
        self.assertNotIn("WTIPUUS", {series for series, in self.saved("series_id")})
        released = tuple(replace(feed, on_hold=False) for feed in eia_api.FEEDS)
        with patch.object(eia_api, "FEEDS", released):
            run = self.collect(date(2026, 12, 11))
        self.assertEqual(run.observations, 2)
        self.assertEqual([row for row in self.saved() if row[0] == "WTIPUUS"],
                         [("WTIPUUS", "2026-12-10", "daily", 59.8), ("WTIPUUS", "2026-12-11", "daily", 59.35)])

    def test_the_next_run_reads_the_last_thirty_days_again_and_adds_only_what_is_new_or_revised(self):
        self.collect(date(2026, 12, 11))
        self.assertEqual({query["start"][0] for query in self.api.requested}, {"2025-01-01"})
        first_requests = dict(self.saved("series_id || observed_on, request"))
        self.api.requested.clear()
        self.api.rows["RBRTE"]["2026-12-11"] = "63.1"  # revised

        run = self.collect(date(2026, 12, 15))
        self.assertEqual([query["start"][0] for query in self.api.requested], ["2026-11-11"] * 3)
        self.assertEqual(run.observations, 2)
        self.assertIn(("BREPUUS", "2026-12-11", "daily", 63.1), self.saved())
        self.assertIn(("NGHHUUS", "2026-12-14", "daily", 3.98), self.saved())
        # An unchanged value still names the request that first read it.
        requests = dict(self.saved("series_id || observed_on, request"))
        self.assertEqual(requests["NGHHUUS2026-12-11"], first_requests["NGHHUUS2026-12-11"])
        self.assertIn("end=2026-12-15", requests["BREPUUS2026-12-11"])

    def test_a_revised_value_adds_a_version_with_the_day_first_seen_and_keeps_the_old_one(self):
        def collect_on(day):
            with patch.object(eia_api, "datetime") as clock:
                clock.now.return_value = datetime(2026, 12, day, 3, 30, tzinfo=timezone.utc)
                return self.collect(date(2026, 12, 11))

        collect_on(12)
        self.api.rows["RBRTE"]["2026-12-11"] = "63.1"
        collect_on(13)
        collect_on(14)  # nothing changed
        self.api.rows["RBRTE"]["2026-12-10"] = "63.5"  # a day before the last one saved
        self.api.rows["RBRTE"]["2026-12-11"] = "62.95"  # back to the first value: a version of its own
        collect_on(15)
        with closing(sqlite3.connect(self.archive)) as db:
            versions = db.execute("SELECT observed_on, value, substr(first_seen, 1, 10) FROM observation_versions "
                                  "WHERE series_id = 'BREPUUS' ORDER BY observed_on, first_seen").fetchall()
        self.assertEqual(versions, [("2026-12-10", 63.4, "2026-12-12"), ("2026-12-10", 63.5, "2026-12-15"),
                                    ("2026-12-11", 62.95, "2026-12-12"),
                                    ("2026-12-11", 63.1, "2026-12-13"), ("2026-12-11", 62.95, "2026-12-15")])
        self.assertIn(("BREPUUS", "2026-12-11", "daily", 62.95), self.saved())

    def test_an_explicit_start_reads_again_from_that_day(self):
        self.collect(date(2026, 12, 11))
        self.api.rows["NW2_EPG0_SWO_R48_BCF"]["2026-12-04"] = "3809"
        self.assertEqual(self.collect(date(2026, 12, 11), since=date(2026, 12, 1)).observations, 1)
        self.assertIn(("NGWGPUS", "2026-12-04", "weekly", 3809.0), self.saved())

    def test_a_series_that_fails_is_named_keeps_no_other_back_and_is_read_whole_the_next_time(self):
        withdrawn, self.api.rows["RBRTE"] = self.api.rows["RBRTE"], {}
        with self.assertRaisesRegex(RuntimeError, "BREPUUS: .*no values for RBRTE"):
            self.collect(date(2026, 12, 11))
        self.assertEqual({series for series, in self.saved("series_id")}, {"NGHHUUS", "NGWGPUS"})
        self.api.rows["RBRTE"] = withdrawn
        self.collect(date(2026, 12, 15))
        self.assertEqual({series for series, in self.saved("series_id")}, {"NGHHUUS", "BREPUUS", "NGWGPUS"})

    def test_a_missing_key_stops_before_any_request_and_says_what_to_set(self):
        for value in ("", "  "):
            with patch.dict("os.environ", {"EIA_API_KEY": value}), self.assertRaisesRegex(ValueError, "EIA_API_KEY is not set"):
                self.collect(date(2026, 12, 11))
        self.assertEqual(self.api.requested, [])

    def test_the_key_is_neither_saved_nor_in_an_error_or_its_traceback(self):
        self.collect(date(2026, 12, 11))
        for request, in self.saved("request"):
            self.assertIn("frequency=", request)
            self.assertNotIn("api_key", request)
            self.assertNotIn(KEY, request)
        self.enterContext(patch.object(cli, "fetch", side_effect=self.fail_naming))
        with self.assertRaisesRegex(RuntimeError, "did not answer natural-gas/pri/fut/data") as raised:
            self.collect(date(2026, 12, 15))
        self.assertNotIn(KEY, "".join(traceback.format_exception(raised.exception)))

    @staticmethod
    def fail_naming(url):
        raise OSError(f"could not open {url}")

    def test_a_reply_that_is_not_the_whole_series_in_its_unit_is_refused(self):
        def reply(**changes):
            return lambda whole: {**whole, "response": {**whole["response"], **changes}}

        def row(**changes):
            return lambda whole: {**whole, "response": {**whole["response"], "data": [
                {**r, **changes} for r in whole["response"]["data"]]}}

        for change, message in ((reply(total="9000"), "returned 2 of 9000"), (row(units="$/GAL"), r"in \$/GAL"),
                                (row(series="OTHER"), "returned OTHER"), (row(value="NaN"), "returned NaN"),
                                (lambda whole: {"error": "bad", "code": 400}, "no values")):
            with self.subTest(message=message), self.assertRaisesRegex(RuntimeError, message):
                self.api.change = change
                self.collect(date(2026, 12, 11))
        self.assertEqual(self.saved(), [])

    def test_a_day_without_a_value_is_left_out_rather_than_saved_as_zero(self):
        self.api.rows["RNGWHHD"]["2026-12-11"] = None
        self.collect(date(2026, 12, 11))
        self.assertNotIn("2026-12-11", [day for series, day, *_ in self.saved() if series == "NGHHUUS"])

    def test_the_files_show_the_observations_and_nothing_calculated_changes(self):
        for series, value in (("RNGWHHD", "9.99"), ("RBRTE", "99"), ("NW2_EPG0_SWO_R48_BCF", "1830")):
            self.api.rows[series] = {"2026-03-31": value, "2026-04-03": value}
        self.collect(date(2026, 4, 7))
        with closing(sqlite3.connect(":memory:")) as db:
            fixture_archive(db)  # its newest edition records history through March 2026
            with db:
                db.execute("DELETE FROM latest_observations")
            before = self.series_file(db, "before")
            with db:
                db.executemany("INSERT INTO latest_observations VALUES (?, ?, ?, ?, ?)", self.saved("*"))
            after = self.series_file(db, "after")
        self.assertEqual([(o["date"], o["frequency"], o["value"]) for o in after["latest_observations"]],
                         [("2026-04-03", "daily", 9.99)])  # March already has its outcome
        self.assertEqual(after["updated"]["observed_through"], "2026-04-03")
        for part in ("editions", "outcomes", "changes", "yearly", "yearly_changes", "errors", "accuracy"):
            self.assertTrue(before[part], part)
            self.assertEqual(after[part], before[part], part)

    def series_file(self, db, name):
        out = self.archive.parent / name
        write_files(db, out, built_at="2026-04-08T03:30:00Z")
        return json.loads((out / "NGHHUUS.json").read_text())


if __name__ == "__main__":
    unittest.main()
