"""The daily or weekly history of a series, in a file of its own beside the Explorer's files."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.forecasts.file_format import check_files
from scripts.forecasts.files import write_files
from tests.forecast_fixtures import BUILT_AT, fixture_archive

EXPLORER = {"index.json", "NGHHUUS.json", "BREPUUS.json", "WTIPUUS.json", "TSEOTWH.json", "RTEPGEN_US.json", "NGWGPUS.json", "ELCOTWH.json"}


class ObservationFileTests(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture_archive(self.db)  # its newest edition records history through March 2026
        with self.db:
            self.db.execute("DELETE FROM latest_observations")
            self.db.execute("DELETE FROM observation_versions")

    def observe(self, series, day, value, seen, request="natural-gas/pri/fut/data/?start=2026-01-01", frequency="daily"):
        """Save a value as the collector does: the current one, and a version with when it was first seen."""
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO latest_observations VALUES (?, ?, ?, ?, ?)",
                            (series, day, frequency, value, request))
            self.db.execute("INSERT INTO observation_versions VALUES (?, ?, ?, ?, ?, ?)",
                            (series, day, frequency, value, request, seen))

    def built(self, name):
        write_files(self.db, self.folder / name, built_at=BUILT_AT)
        return {path.name: path.read_text() for path in (self.folder / name).iterdir()}

    def test_the_file_holds_the_whole_history_with_one_copy_of_the_request_and_the_newest_values_dates(self):
        self.observe("NGHHUUS", "2025-01-02", 3.4, "2026-04-01T03:00:00+00:00", "older")
        self.observe("NGHHUUS", "2026-04-02", 3.1, "2026-04-08T03:10:00+00:00", "newer")
        files = self.built("files")
        self.assertEqual(json.loads(files["RNGWHHD.json"]), {
            "format": "observation-files/1",
            "series": {"id": "RNGWHHD", "explorer_series": "NGHHUUS", "unit": "dollars per million Btu",
                       "frequency": "daily"},
            "observed_through": "2026-04-02", "published_by": "2026-04-08", "request": "newer",
            "values": [{"date": "2025-01-02", "value": 3.4}, {"date": "2026-04-02", "value": 3.1}]})
        self.assertEqual(set(files) - EXPLORER, {"RNGWHHD.json"})  # none for a series with no values
        self.assertEqual(check_files(self.folder / "files"), [])

    def test_each_oil_price_has_a_file_once_it_is_collected_and_the_build_needs_neither(self):
        self.assertEqual(set(self.built("neither")), EXPLORER)
        for outlook, daily, value in (("BREPUUS", "RBRTE", 66.4), ("WTIPUUS", "RWTC", 62.1)):
            self.observe(outlook, "2026-04-01", value, "2026-04-08T03:10:00+00:00", "petroleum/pri/spt/data/?start=2026-01-01")
            files = self.built(daily)
            history = json.loads(files[f"{daily}.json"])
            self.assertEqual(history["series"], {"id": daily, "explorer_series": outlook, "unit": "dollars per barrel",
                                                 "frequency": "daily"})
            self.assertEqual(history["values"], [{"date": "2026-04-01", "value": value}])
            self.assertEqual(json.loads(files[f"{outlook}.json"])["updated"]["observed_through"], "2026-04-01")
        self.assertEqual(set(files), EXPLORER | {"RBRTE.json", "RWTC.json"})

    def test_published_by_follows_a_revision_of_the_newest_value_and_is_null_where_the_archive_does_not_say(self):
        self.observe("NGHHUUS", "2026-04-02", 3.1, "2026-04-08T03:10:00+00:00")
        self.observe("NGHHUUS", "2026-04-02", 3.2, "2026-04-09T03:10:00+00:00")
        found = json.loads(self.built("revised")["RNGWHHD.json"])
        self.assertEqual((found["values"], found["published_by"]), ([{"date": "2026-04-02", "value": 3.2}], "2026-04-09"))
        with self.db:
            self.db.execute("DELETE FROM observation_versions")
        self.assertIsNone(json.loads(self.built("undated")["RNGWHHD.json"])["published_by"])

    def test_daily_values_change_nothing_of_a_month_with_an_outcome_and_enter_no_forecast_error(self):
        before = self.built("before")
        # Far from every monthly value, in months that have an outcome and were forecast by earlier editions. Storage's
        # outcomes end in January: February and March are EIA's estimates.
        for day in ("2025-12-31", "2026-01-30", "2026-02-27", "2026-03-31"):
            self.observe("NGHHUUS", day, 999.0, "2026-04-08T03:10:00+00:00")
        for day in ("2025-12-26", "2026-01-30"):
            self.observe("NGWGPUS", day, 99999.0, "2026-04-08T03:10:00+00:00", frequency="weekly")
        after = self.built("after")
        self.assertEqual({name: after[name] for name in EXPLORER}, before)
        self.assertNotEqual(json.loads(before["NGHHUUS.json"])["errors"], [])
        # A month with no outcome yet adds its latest observations alone, as it did before there were daily files.
        self.observe("NGHHUUS", "2026-04-02", 999.0, "2026-04-08T03:10:00+00:00")
        old, new = json.loads(before["NGHHUUS.json"]), json.loads(self.built("open")["NGHHUUS.json"])
        self.assertEqual({name for name in new if new[name] != old[name]}, {"latest_observations", "updated"})

    def test_weekly_storage_in_an_estimated_month_is_a_latest_observation_and_nothing_else(self):
        before = self.built("before")
        for day in ("2026-01-30", "2026-02-27", "2026-03-27"):
            self.observe("NGWGPUS", day, 99999.0, "2026-04-08T03:10:00+00:00", frequency="weekly")
        after = self.built("after")
        self.assertEqual({name for name in EXPLORER if after[name] != before[name]}, {"NGWGPUS.json", "index.json"})
        old, new = json.loads(before["NGWGPUS.json"]), json.loads(after["NGWGPUS.json"])
        self.assertEqual({name for name in new if new[name] != old[name]}, {"latest_observations", "updated"})
        self.assertEqual([o["date"] for o in new["latest_observations"]], ["2026-02-27", "2026-03-27"])
        self.assertNotEqual(new["errors"], [])

    def test_a_damaged_file_fails_the_check(self):
        self.observe("NGHHUUS", "2026-04-01", 3.1, "2026-04-08T03:10:00+00:00")
        self.observe("NGHHUUS", "2026-04-02", 3.2, "2026-04-08T03:10:00+00:00")
        self.built("files")
        path = self.folder / "files" / "RNGWHHD.json"
        good = json.loads(path.read_text())
        for change, problem in (
                ({"values": good["values"][::-1]}, "does not come after"), ({"values": []}, "no values"),
                ({"observed_through": "2026-04-03"}, "observed_through"), ({"format": "other"}, "format"),
                ({"published_by": "soon"}, "published_by"), ({"note": "x"}, "unexpected note"),
                ({"series": {**good["series"], "unit": "pounds"}}, "series")):
            with self.subTest(problem=problem):
                path.write_text(json.dumps({**good, **change}))
                self.assertTrue(any(problem in found for found in check_files(self.folder / "files")))


if __name__ == "__main__":
    unittest.main()
