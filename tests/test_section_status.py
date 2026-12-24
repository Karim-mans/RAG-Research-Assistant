"""What each daily run says about the sections of the site (scripts/daily/sections.py): the status file outside the
bundles, and the change dates that go with the data. The run is the real one with fake collectors
(tests/test_daily_run.py); the files are read where the web server reads them."""

from contextlib import closing, redirect_stdout
from datetime import UTC, date, datetime
from hashlib import sha256
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import patch

from scripts.daily import report, run as daily
from scripts.daily.sections import SECTIONS
from scripts.deploy import bundle
from scripts.deploy.publish import publish, publish_lock
from scripts.ingestion import cli
from scripts.ingestion.collectors import hmt_forecasts
from scripts.ingestion.storage import store_article
from scripts.sources.permissions import switch
from tests import test_daily_run
from tests.forecast_fixtures import uk_inflation
from tests.test_daily_run import article
from tests.test_forecast_files import edition
from tests.test_hmt_forecasts import NAMED, GovUk

ROOT = Path(__file__).resolve().parents[1]


class SectionStatusTest(test_daily_run.DailyRunTest):
    """Nights of December 2026, each starting at 03:30 and collecting at that moment."""

    def night(self, day, **options):
        now = datetime(2026, 12, day, 3, 30, tzinfo=UTC)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        with patch("scripts.ingestion.storage.datetime", Clock), patch.object(daily, "datetime", Clock), \
                patch("scripts.daily.forecasts.datetime", Clock):
            record = self.run_daily(date(2026, 12, day), **options)
        self.problems = [(each["step"], each["error"]) for each in record["steps"] if each.get("error")]
        return record

    def workbook(self, month, day, values):
        name = f"{date.fromisoformat(month + "-01"):%b%y}_base.xlsx".lower()
        raw = edition(month, "2026-10", values)
        (self.paths.archive.parent / name).write_bytes(raw)
        with closing(sqlite3.connect(self.paths.archive)) as db, db:
            db.execute("INSERT INTO source_assets VALUES ('eia_steo','workbook',?,?,?,?,?)",
                       ("https://www.eia.gov/outlooks/steo/archives/" + name, sha256(raw).hexdigest(), "data/" + name,
                        day + "T00:00:00+00:00", json.dumps({"edition": month, "released_on": day})))

    def status(self):
        return json.loads((self.paths.public / "status.json").read_text())

    def section(self, name):
        entry = self.status()["sections"][name]
        return entry["state"], entry["checked_at"], entry["changed_at"]

    def shown_dates(self):
        """The change dates in the publication a page opened now reads."""
        forecasts = self.paths.public / "forecasts"
        version = json.loads((forecasts / "current.json").read_text())["version"]
        return json.loads((forecasts / version / "sections.json").read_text())["changed"]

    def test_a_source_of_figures_alone_says_nothing_about_the_lists_of_documents(self):
        for name in ("new_documents", "news"):
            self.assertEqual(SECTIONS[name].sources({"ons", "bea", "eia_api", "hmt_forecasts"}), {"ons"})

    def test_a_good_night_updates_every_section_and_a_quiet_one_keeps_the_dates_of_the_last_change(self):
        self.workbook("2026-11", "2026-11-10", [1.] * 13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        self.assertEqual(self.night(14)["status"], "succeeded", self.problems)
        good = "2026-12-14T03:30:00Z"
        for name in ("explorer", "forecast_changes", "new_documents"):
            self.assertEqual(self.section(name), ("updated", good, good), name)
        self.assertEqual(self.night(15)["status"], "succeeded")
        for name in ("explorer", "forecast_changes", "new_documents"):
            self.assertEqual(self.section(name), ("nothing_new", "2026-12-15T03:30:00Z", good), name)
            self.assertEqual(self.shown_dates()[name], good)

    def first_night(self):
        """One good night with an outlook and a document; returns its moment."""
        self.workbook("2026-11", "2026-11-10", [1.] * 13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        self.assertEqual(self.night(14)["status"], "succeeded", self.problems)
        self.collectors.articles = []
        return "2026-12-14T03:30:00Z"

    def test_a_source_that_fails_marks_only_its_sections_and_one_that_was_not_read_counts_as_no_check(self):
        good, tonight = self.first_night(), "2026-12-15T03:30:00Z"
        self.collectors.fail = "eia_steo"
        self.collectors.articles = [article(date(2026, 12, 15), "2", "Brent prices fell.")]
        self.assertEqual(self.night(15)["status"], "partial")
        self.assertEqual(self.section("forecast_changes"), ("failed", good, good))  # the outlook is its only source
        self.assertEqual(self.section("explorer"), ("partly_checked", tonight, good))  # its daily prices: nothing new
        self.assertEqual(self.section("new_documents"), ("partly_updated", tonight, tonight))
        self.assertEqual(self.shown_dates(),
                         {"explorer": good, "forecast_changes": good, "new_documents": tonight, "news": tonight,
                          "inflation": good, "inflation_uk": None, "inflation_us": good,
                          "rates": None, "rates_uk": None, "rates_us": None})  # no Bank Rate collected in these nights
        self.assertEqual(self.section("inflation"), ("partly_checked", tonight, good))  # the ONS was read, EIA's outlook not

    def test_explorer_files_that_cannot_be_built_fail_their_sections_and_not_the_documents(self):
        good, tonight = self.first_night(), "2026-12-15T03:30:00Z"
        self.workbook("2026-12", "2026-12-08", [2.] * 13)
        self.collectors.articles = [article(date(2026, 12, 15), "2", "Brent prices fell.")]
        with patch("scripts.daily.forecasts.write_files", side_effect=ValueError("invalid data")):
            self.assertEqual(self.night(15)["status"], "partial")
        self.assertEqual(self.section("explorer"), ("failed", tonight, good))
        self.assertEqual(self.section("forecast_changes"), ("failed", tonight, good))
        self.assertEqual(self.section("new_documents"), ("updated", tonight, tonight))
        self.assertEqual(self.night(16)["status"], "succeeded")
        self.assertEqual(self.section("explorer"), ("updated", "2026-12-16T03:30:00Z", "2026-12-16T03:30:00Z"))

    def test_a_failed_night_says_so_and_keeps_the_dates_of_what_is_served(self):
        good = self.first_night()
        self.workbook("2026-12", "2026-12-08", [2.] * 13)
        with patch.object(bundle, "stage", side_effect=OSError("no disk space")):
            self.assertEqual(self.night(15)["status"], "failed")
        for name in ("explorer", "forecast_changes", "new_documents"):
            self.assertEqual(self.section(name), ("failed", "2026-12-15T03:30:00Z", good), name)
            self.assertEqual(self.shown_dates()[name], good)
        with patch.object(daily, "back_up", side_effect=OSError("no disk space")):  # before anything was checked
            self.assertEqual(self.night(16)["status"], "failed")
        self.assertEqual(self.section("explorer"), ("failed", "2026-12-15T03:30:00Z", good))

    def collect_inflation(self, treasury=None):
        """Made-up ONS figures and, if given, the Treasury's file. Not the real ONS bulletin: its 200 passages would
        share the fake embedder's 21 vectors, and among equal ones the vector search misses some at random."""
        with closing(sqlite3.connect(self.paths.archive)) as db:
            uk_inflation(db)
        if treasury:
            with patch.object(cli, "fetch", treasury), patch.object(hmt_forecasts, "REQUEST_INTERVAL", 0), \
                    redirect_stdout(io.StringIO()):
                cli.refresh("hmt_forecasts", None, date(2026, 12, 13), self.paths.archive, server=True)

    def inflation(self):
        """The Inflation page's file as a visitor gets it now, or None."""
        forecasts = self.paths.public / "forecasts"
        path = forecasts / json.loads((forecasts / "current.json").read_text())["version"] / "inflation.json"
        return json.loads(path.read_text()) if path.exists() else None

    def test_the_inflation_page_is_built_each_night_with_its_own_dates_and_state(self):
        treasury = GovUk()
        treasury.raw += NAMED  # a named forecaster's row, as in the Treasury's other file
        self.collect_inflation(treasury)
        good = self.first_night()
        self.assertEqual(self.section("inflation"), ("updated", good, good))
        uk, us = built = self.inflation()["parts"]
        # Nobody has collected the official US figures: the outlook's stand alone, and say nothing of the energy series.
        self.assertEqual((us["country"], us["figures"], us["outlook"]["edition"]), ("us", None, "2026-11"))
        self.assertNotIn("CICPIUS.json", {path.name for path in self.paths.public.rglob("*.json")})
        self.assertEqual((uk["figures"]["values"][-1]["value"], uk["forecasts"]["edition"]), (2.6, "2026-11"))
        for path in self.paths.public.rglob("*"):
            if path.is_file():
                for kept_out in (b"Example Bank", b"98.7654"):
                    self.assertNotIn(kept_out, path.read_bytes(), path)
        # Explorer files that cannot be written have nothing to do with it, and one of its sources failing marks it so.
        self.collectors.fail = "ons"
        with patch("scripts.daily.forecasts.write_files", side_effect=ValueError("invalid data")):
            self.assertEqual(self.night(15)["status"], "partial")
        self.assertEqual(self.section("inflation"), ("partly_checked", "2026-12-15T03:30:00Z", good))
        self.assertEqual(self.inflation()["parts"], built)
        self.collectors.fail = None
        with patch("scripts.economy.inflation.uk_figures", side_effect=ValueError("another series")):
            record = self.night(16)
        self.assertEqual(record["status"], "partial")
        self.assertIn("Inflation page not rebuilt", json.dumps(record))
        self.assertEqual(self.section("inflation"), ("failed", "2026-12-16T03:30:00Z", good))
        self.assertEqual(self.section("explorer")[0], "nothing_new")
        self.assertEqual(self.inflation()["parts"], built)  # the last good file stays
        self.assertEqual(self.night(17)["status"], "succeeded", self.problems)
        self.assertEqual(self.section("inflation"), ("nothing_new", "2026-12-17T03:30:00Z", good))

    def test_a_country_whose_copy_cannot_be_read_keeps_its_served_part_and_the_other_is_rebuilt(self):
        self.collect_inflation()
        good = self.first_night()
        served = self.inflation()["parts"]
        self.workbook("2026-12", "2026-12-08", [2.] * 13)
        with patch("scripts.economy.inflation.uk_figures", side_effect=ValueError("another series")):
            record = self.night(15)
        self.assertEqual(record["status"], "partial")
        self.assertIn("another series", json.dumps(record))
        uk, us = self.inflation()["parts"]
        self.assertEqual((uk, us["outlook"]["edition"]), (served[0], "2026-12"))
        # Each country says so for itself, with the date of its own last change.
        self.assertEqual(self.section("inflation_uk"), ("failed", "2026-12-15T03:30:00Z", good))
        self.assertEqual(self.section("inflation_us"), ("updated", "2026-12-15T03:30:00Z", "2026-12-15T03:30:00Z"))
        with closing(sqlite3.connect(self.paths.archive)) as db:
            store_article(db, {"source": "bls", "title": "CUUR0000SA0", "url": "https://api.bls.gov/x", "published_on": None,
                               "metadata": {"document_id": "file:bls:x", "document_type": "source_file"}}, b"{}")
            db.execute("UPDATE snapshots SET raw_html = replace(raw_html, '2.6', '2.9') WHERE document_json ->> '$.title' = 'D7G7'")
            db.commit()
        self.assertEqual(self.night(16)["status"], "partial")
        uk, kept = self.inflation()["parts"]
        self.assertEqual((uk["figures"]["values"][-1]["value"], kept), (2.9, us))

    def test_the_treasurys_forecasts_wait_for_their_first_collection_and_no_night_collects_them(self):
        self.assertNotIn("hmt_forecasts", daily.DAILY_SOURCES)
        self.collect_inflation()
        self.first_night()
        self.assertIsNone(self.inflation()["parts"][0]["forecasts"])

    def test_a_killed_night_writes_nothing(self):
        self.first_night()
        before = (self.paths.public / "status.json").read_bytes()

        # In a process of its own that ends as the kernel ends one: no cleanup runs, not even a finally block.
        night = """
import os, sys
from datetime import date
from pathlib import Path
from scripts.daily import run as daily
steps = daily.Steps(daily.Paths(*map(Path, sys.argv[1:])), today=date(2026, 12, 15), spend_cap=1.0)
steps.backup = lambda: os._exit(137)
daily.run(steps)
"""
        paths = [str(getattr(self.paths, name)) for name in ("archive", "chroma", "bundle_root", "public")]
        ended = subprocess.run([sys.executable, "-c", night, *paths], check=False, cwd=ROOT, capture_output=True)
        self.assertEqual(ended.returncode, 137, ended.stderr)
        self.assertEqual((self.paths.public / "status.json").read_bytes(), before)

    def test_a_night_interrupted_while_collecting_keeps_the_time_of_what_it_had_read(self):
        good, ordinary = self.first_night(), daily.refresh

        def refresh(source, *args, **options):
            if source == "eia_steo":  # the second source, after EIA's news
                raise KeyboardInterrupt
            return ordinary(source, *args, **options)

        with patch.object(daily, "refresh", refresh), self.assertRaises(KeyboardInterrupt):
            self.night(15)
        self.assertEqual(self.section("new_documents"), ("failed", "2026-12-15T03:30:00Z", good))
        self.assertEqual(self.section("explorer"), ("failed", good, good))

    def test_a_night_interrupted_after_its_switch_says_what_the_pages_read_until_its_files_are_published(self):
        good = self.first_night()
        self.workbook("2026-12", "2026-12-08", [2.] * 13)
        with patch.object(daily, "coverage", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.night(15)  # switched, but interrupted before its files were published
        self.assertEqual(self.section("explorer"), ("failed", "2026-12-15T03:30:00Z", good))
        publish(self.paths.bundle_root, self.paths.public)  # as the start after it does
        self.assertEqual(self.shown_dates()["explorer"], "2026-12-15T03:30:00Z")

    def test_a_night_whose_pages_were_not_published_says_so_until_a_start_publishes_them(self):
        good = self.first_night()
        self.workbook("2026-12", "2026-12-08", [2.] * 13)
        with patch.object(daily, "publish", side_effect=OSError("no disk space")):
            self.night(15)
        self.assertEqual(self.shown_dates()["explorer"], good)  # the pages still read the night before
        self.assertEqual(self.section("explorer"), ("failed", "2026-12-15T03:30:00Z", good))
        publish(self.paths.bundle_root, self.paths.public)  # as the next start does
        self.assertGreater(self.shown_dates()["explorer"], self.section("explorer")[2])  # the page then says updated

    def test_dates_that_cannot_be_compared_are_emailed_and_do_not_fail_the_night(self):
        self.first_night()
        served = self.paths.bundle_root / "current" / "forecasts"
        (served / "sections.json").write_text('{"changed": []}')
        record = self.night(15)
        self.assertEqual(record["status"], "succeeded")
        self.assertIn("sections changed was not worked out", report.alert(record)[1])

    def test_a_rollback_brings_back_the_dates_of_the_data_it_serves(self):
        good = self.first_night()
        self.workbook("2026-12", "2026-12-08", [2.] * 13)
        self.assertEqual(self.night(15)["status"], "succeeded")
        self.assertEqual(self.shown_dates()["explorer"], "2026-12-15T03:30:00Z")
        bundle.rollback(self.paths.bundle_root)
        publish(self.paths.bundle_root, self.paths.public)
        self.assertEqual(self.shown_dates(),
                         {"explorer": good, "forecast_changes": good, "new_documents": good, "news": None,
                          "inflation": good, "inflation_uk": None, "inflation_us": good,
                          "rates": None, "rates_uk": None, "rates_us": None})
        # The status still tells of the last run, so a page can see that it was given older data.
        self.assertEqual(self.section("explorer"), ("updated", "2026-12-15T03:30:00Z", "2026-12-15T03:30:00Z"))

    def test_a_country_whose_publisher_refuses_us_is_not_checked_though_the_other_is(self):
        self.collect_inflation()
        good, last = self.first_night(), "2026-12-16T03:30:00Z"
        self.collectors.fail = "ons"  # the only one of the UK part's publishers in these nights
        for day in (15, 16):
            self.assertEqual(self.night(day, sources=("eia_news", "ons", "eia_steo"))["status"], "partial")
        self.assertEqual(self.section("inflation_uk"), ("failed", good, good))  # so a page calls it late in time
        self.assertEqual(self.section("inflation_us"), ("nothing_new", last, good))
        self.assertEqual(self.section("inflation"), ("partly_checked", last, good))

    def test_the_countries_start_from_their_pages_dates_in_files_from_before_they_had_their_own(self):
        self.collect_inflation()
        good = self.first_night()
        for path, key in ((self.paths.public / "status.json", "sections"),
                          (self.paths.bundle_root / "current" / "forecasts" / "sections.json", "changed")):
            content = json.loads(path.read_text())
            for name in ("inflation_uk", "inflation_us", "rates_uk", "rates_us"):
                del content[key][name]
            path.write_text(json.dumps(content))
        self.collectors.fail = "ons"
        self.assertEqual(self.night(15, sources=("eia_news", "ons", "eia_steo"))["status"], "partial")
        self.assertEqual(self.section("inflation_uk"), ("failed", good, good))
        self.assertEqual(self.section("inflation_us"), ("nothing_new", "2026-12-15T03:30:00Z", good))

    def test_a_bundle_from_before_there_were_change_dates_counts_from_its_build(self):
        good = self.first_night()
        served = self.paths.bundle_root / "current" / "forecasts"
        (served / "sections.json").unlink()
        self.assertEqual(self.night(15)["status"], "succeeded")
        self.assertEqual(self.section("explorer"), ("nothing_new", "2026-12-15T03:30:00Z", good))
        self.assertEqual(self.section("new_documents"), ("nothing_new", "2026-12-15T03:30:00Z", "2026-12-14"))

    def test_measurements_section_dates_and_a_series_switched_off_hold_together_through_a_rollback(self):
        good = self.first_night()
        self.workbook("2026-12", "2026-12-08", [2.] * 13)
        record = self.night(15)
        self.assertEqual(record["status"], "succeeded")
        for step in record["steps"]:  # every step says what it took
            self.assertIn("seconds", step, step["step"])
        status = (self.paths.public / "status.json").read_bytes()
        published = self.publication()
        self.assertIn("NGHHUUS.json", published)

        with publish_lock(self.paths.bundle_root):
            switch(self.paths.bundle_root, ["NGHHUUS"], off=True)
        publish(self.paths.bundle_root, self.paths.public)
        self.assert_off_with_dates(self.publication(), "2026-12-15T03:30:00Z")
        bundle.rollback(self.paths.bundle_root)
        publish(self.paths.bundle_root, self.paths.public)
        self.assert_off_with_dates(self.publication(), good)  # the dates go back with the data, the switch holds
        self.assertEqual((self.paths.public / "status.json").read_bytes(), status)  # moved by no rollback or switch

        self.assertIn(self.night(16)["status"], ("succeeded", "partial"))
        self.assert_off_with_dates(self.publication(), None)
        self.assertEqual(self.status()["sections"]["explorer"]["checked_at"], "2026-12-16T03:30:00Z")

    def publication(self):
        """Every file of the publication a page opened now reads."""
        forecasts = self.paths.public / "forecasts"
        folder = forecasts / json.loads((forecasts / "current.json").read_text())["version"]
        return {path.name: path.read_text() for path in folder.iterdir()}

    def assert_off_with_dates(self, files, explorer_changed):
        self.assertNotIn("NGHHUUS.json", files)
        notice = next(entry for entry in json.loads(files["series.json"])["series"] if entry["id"] == "NGHHUUS")
        self.assertFalse(notice["shown"])
        changed = json.loads(files["sections.json"])["changed"]
        if explorer_changed:
            self.assertEqual(changed["explorer"], explorer_changed)

    def test_a_status_file_that_cannot_be_written_is_emailed_and_does_not_fail_the_night(self):
        (self.paths.public / "status.json").mkdir(parents=True)  # in the way of the file
        record = self.night(14)
        self.assertEqual(record["status"], "succeeded")
        self.assertIn("status file was not written", report.alert(record)[1])


# Only this file's own tests, not the inherited ones again.
for _name in dir(test_daily_run.DailyRunTest):
    if _name.startswith("test_"):
        setattr(SectionStatusTest, _name, None)
