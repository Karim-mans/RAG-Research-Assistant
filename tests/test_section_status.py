"""What each daily run says about the sections of the site (scripts/daily/sections.py): the status file outside the
bundles, and the change dates that go with the data. The run is the real one with fake collectors
(tests/test_daily_run.py); the files are read where the web server reads them."""

from contextlib import closing, redirect_stdout
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import patch

from scripts.daily import cli as daily_cli, report, run as daily
from scripts.daily.sections import SECTIONS
from scripts.deploy import bundle
from scripts.deploy.publish import publish, publish_lock
from scripts.forecasters import entered
from scripts.ingestion import cli
from scripts.ingestion.collectors import bea, ecb_spf, hmt_forecasts, world_bank
from scripts.ingestion.storage import store_article
from scripts.sources.permissions import switch
from tests import test_daily_run
from tests.test_bea import KEY, FakeBea
from tests.forecast_fixtures import uk_inflation
from tests.test_daily_run import article
from tests.test_ecb_spf import ECB, RELEASES
from tests.test_fed_projections import held
from tests.test_forecast_files import edition
from tests.test_hmt_forecasts import NAMED, GovUk
from tests.test_world_bank import PAGE, WorldBank, page as world_bank_page

ROOT = Path(__file__).resolve().parents[1]
ECONOMY = ("hmt_forecasts", "fed_projections", "bea")
BY_HAND = {"AU_REQ_BRENT": 7, "IMF_WEO_OIL": 4}  # Brent's editions in scripts/forecasters/entered.json
collect_treasury, collect_bea, collect_world_bank = hmt_forecasts.collect, bea.collect, world_bank.collect  # the real ones, which the nights' fakes replace
collect_survey = ecb_spf.collect


def projections_page():
    """The held page of the September 2026 meeting, cut to Table 1 and its title: the fake embedder has 21 vectors."""
    doc = held("20260916")
    return {**doc, "paragraphs": [p for p in doc["paragraphs"] if p.startswith("Table 1. ")], "tables": doc["tables"][:1]}


class SectionStatusTest(test_daily_run.DailyRunTest):
    """Nights of December 2026, counted on past its end, each starting at 03:30 and collecting at that moment."""

    def night(self, day, **options):
        now = datetime(2026, 12, 1, 3, 30, tzinfo=UTC) + timedelta(days=day - 1)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        with patch("scripts.ingestion.storage.datetime", Clock), patch.object(daily, "datetime", Clock), \
                patch("scripts.daily.forecasts.datetime", Clock):
            record = self.run_daily(now.date(), **options)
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
            self.assertEqual(SECTIONS[name].sources({"ons", "bea", "eia_api", "hmt_forecasts", "fed_projections"}),
                             {"ons"})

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
                          "inflation": good, "rates": None, "forecasters": good})  # no Bank Rate collected in these nights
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
                    patch.object(hmt_forecasts, "collect", collect_treasury), redirect_stdout(io.StringIO()):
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
        self.first_night()
        served = self.inflation()["parts"]
        self.workbook("2026-12", "2026-12-08", [2.] * 13)
        with patch("scripts.economy.inflation.uk_figures", side_effect=ValueError("another series")):
            record = self.night(15)
        self.assertEqual(record["status"], "partial")
        self.assertIn("another series", json.dumps(record))
        uk, us = self.inflation()["parts"]
        self.assertEqual((uk, us["outlook"]["edition"]), (served[0], "2026-12"))
        with closing(sqlite3.connect(self.paths.archive)) as db:
            store_article(db, {"source": "bls", "title": "CUUR0000SA0", "url": "https://api.bls.gov/x", "published_on": None,
                               "metadata": {"document_id": "file:bls:x", "document_type": "source_file"}}, b"{}")
            db.execute("UPDATE snapshots SET raw_html = replace(raw_html, '2.6', '2.9') WHERE document_json ->> '$.title' = 'D7G7'")
            db.commit()
        self.assertEqual(self.night(16)["status"], "partial")
        uk, kept = self.inflation()["parts"]
        self.assertEqual((uk["figures"]["values"][-1]["value"], kept), (2.9, us))

    def test_a_night_collects_the_economy_and_forecaster_sources_and_leaves_the_paused_ones_out_unless_they_are_named(self):
        self.assertLessEqual({*ECONOMY, "world_bank", "ecb_spf"}, set(daily.DAILY_SOURCES) - set(daily.PAUSED_SOURCES))
        for named, expected in ((), set(daily.DAILY_SOURCES) - set(daily.PAUSED_SOURCES)), (("bls",), {"bls"}):
            archive = self.paths.archive
            environment = {"OPENAI_API_KEY": "test", daily_cli.CAP_SETTING: "0.20",
                           daily_cli.EVENT_STORE_SETTING: str(archive.parent / "events.sqlite3")}
            with patch.dict("os.environ", environment), patch.object(daily_cli, "load_dotenv"), \
                    patch.object(daily_cli, "Steps") as steps, redirect_stdout(io.StringIO()), \
                    patch.object(daily_cli, "run", return_value={"version": "daily-1", "status": "succeeded", "steps": []}):
                daily_cli.main(["--bundle-root", str(archive.parent / "served"), "--db", str(archive),
                                *(["--sources", *named] if named else [])])
            self.assertEqual(set(steps.call_args.kwargs["sources"]), expected)

    def economy(self, *, key=KEY, treasury=None):
        """The real collectors of the economy sources, with GOV.UK and BEA faked, and one held page of projections."""
        self.treasury, self.bea = treasury or GovUk(), FakeBea()
        for module, collect in ((hmt_forecasts, collect_treasury), (bea, collect_bea)):
            self.enterContext(patch.object(module, "collect", collect))
        self.enterContext(patch.object(hmt_forecasts, "REQUEST_INTERVAL", 0))
        self.enterContext(patch.object(
            cli, "fetch", lambda url: self.bea(url) if url.startswith("https://apps.bea.gov/") else self.treasury(url)))
        self.enterContext(patch.dict("os.environ", {"BEA_API_KEY": key}))
        self.collect_inflation()
        with closing(sqlite3.connect(self.paths.archive)) as db:
            store_article(db, projections_page(), b"<the saved page>")

    def test_a_night_with_the_economy_sources_on_collects_all_three_onto_the_inflation_page(self):
        self.economy()
        self.first_night()
        uk, us = self.inflation()["parts"]
        self.assertEqual((uk["forecasts"]["edition"], us["projections"]["meetings"][-1]["edition"]), ("2026-11", "2026-09"))
        self.assertEqual(us["pce"]["values"][-1]["period"], "2026-10")
        record = self.night(15)
        self.assertEqual(record["status"], "succeeded", self.problems)
        self.assertEqual([record["added"][source] for source in ECONOMY],
                         [{"documents": 0, "checked": 5, "files": 1}, {"documents": 0},
                          {"documents": 0, "checked": 92, "files": 0}])  # the same figures again: nothing new

    def test_an_economy_source_that_fails_stops_neither_the_others_nor_what_the_page_shows(self):
        self.economy()
        self.first_night()
        before = self.inflation()["parts"]
        self.treasury.raw = b"<html>busy</html>"
        damaged = projections_page()
        damaged["tables"] = []
        with closing(sqlite3.connect(self.paths.archive)) as db:
            store_article(db, damaged, b"<a newer copy>")
        self.collectors.articles = [article(date(2026, 12, 15), "2", "Storage fell.")]
        with patch.dict("os.environ", {"BEA_API_KEY": ""}):
            record = self.night(15)
        self.assertEqual((record["status"], record["steps"][-1]["outcome"]), ("partial", "ok"))
        for source, said in zip(ECONOMY, ("other columns", "meeting of 16 September 2026 .* were not read",
                                          "BEA_API_KEY is not set"), strict=True):
            self.assertRegex(record["added"][source]["error"], said)
            self.assertRegex(record["steps"][1]["error"], f"Collecting {source} failed: .*{said}")
        self.assertNotIn(KEY, json.dumps(record))
        self.assertEqual(record["added"]["eia_news"]["documents"], 1)
        self.assertEqual(self.inflation()["parts"], before)
        self.assertEqual(self.section("inflation")[0], "partly_checked")
        self.assertEqual(self.section("news")[0], "updated")  # they give the lists of documents nothing

    def test_reading_the_held_projections_does_not_make_up_for_every_publisher_failing(self):
        self.economy()
        good = self.first_night()
        self.treasury.raw = b""
        for page in ("rates", "inflation"):
            self.assertEqual(self.section(page)[1], good)
        with patch.dict("os.environ", {"BEA_API_KEY": ""}):
            some = self.night(15, sources=("eia_news", *ECONOMY))
            record = self.night(16, sources=ECONOMY)
        self.assertEqual(some["status"], "partial")  # EIA news was read, but none of these pages' publishers
        self.assertEqual((record["status"], record["steps"][1]["outcome"]), ("failed", "failed"))
        self.assertEqual(record["added"]["fed_projections"], {"documents": 0})
        for page in ("rates", "inflation"):
            self.assertEqual(self.section(page)[:2], ("failed", good))

    def test_reading_the_held_projections_by_hand_keeps_every_last_check(self):
        self.economy()
        good = self.first_night()
        self.assertEqual(self.section("briefing")[1], good)
        self.assertEqual(self.night(15, sources=("fed_projections",))["status"], "succeeded", self.problems)
        for name, section in self.status()["sections"].items():
            self.assertEqual(section["checked_at"], good, name)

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

    def forecasters(self):
        """What a visitor's comparison holds of Brent: each forecaster's number of editions."""
        forecasts = self.paths.public / "forecasts"
        version = json.loads((forecasts / "current.json").read_text())["version"]
        brent = json.loads((forecasts / version / "forecasters.json").read_text())["prices"][0]
        return {f["series_id"]: len(f["editions"]) for f in brent["forecasters"]}

    def test_the_world_banks_forecasts_reach_the_comparison_and_a_night_it_fails_changes_nothing_else(self):
        site = WorldBank()
        self.enterContext(patch.object(cli, "fetch", site))
        self.enterContext(patch.object(world_bank, "REQUEST_INTERVAL", 0))
        self.first_night()
        tonight = "2026-12-15T03:30:00Z"
        self.assertEqual(self.forecasters(), {"BREPUUS": 1, **BY_HAND})
        with patch.object(world_bank, "collect", collect_world_bank):
            record = self.night(15)
            self.assertEqual(record["status"], "succeeded", self.problems)
            self.assertEqual(record["added"]["world_bank"], {"documents": 0, "checked": 4, "files": 4, "observations": 20})
            self.assertEqual(self.forecasters(), {"BREPUUS": 1, "WB_BRENT": 4, **BY_HAND})
            self.assertEqual(self.section("forecasters"), ("updated", tonight, tonight))
            site.pages[PAGE] = world_bank_page()  # the World Bank's page no longer links its forecasts
            self.workbook("2026-12", "2026-12-08", [2.] * 13)
            record = self.night(16)
        self.assertEqual((record["status"], record["steps"][-1]["outcome"]), ("partial", "ok"))
        self.assertIn("links no file of price forecasts", report.alert(record)[1])
        self.assertEqual(self.forecasters(), {"BREPUUS": 2, "WB_BRENT": 4, **BY_HAND})
        self.assertEqual(self.section("forecasters")[0], "partly_updated")
        self.assertEqual([self.section(name)[0] for name in ("explorer", "inflation")], ["updated", "updated"])

    def forecaster(self, series):
        """One forecaster of Brent as a visitor's comparison holds it."""
        forecasts = self.paths.public / "forecasts"
        version = json.loads((forecasts / "current.json").read_text())["version"]
        brent = json.loads((forecasts / version / "forecasters.json").read_text())["prices"][0]
        return next(f for f in brent["forecasters"] if f["series_id"] == series)

    def test_the_ecb_surveys_forecasts_reach_the_comparison_and_a_night_it_fails_changes_nothing_else(self):
        site = ECB()  # the data service's reply and the list of releases as downloaded on 2026-12-27
        self.enterContext(patch.object(cli, "fetch", site))
        self.enterContext(patch.object(ecb_spf, "REQUEST_INTERVAL", 0))
        self.first_night()
        tonight = "2026-12-15T03:30:00Z"
        with patch.object(ecb_spf, "collect", collect_survey):
            record = self.night(15)
            self.assertEqual(record["status"], "succeeded", self.problems)
            self.assertEqual(record["added"]["ecb_spf"], {"documents": 0, "checked": 8, "files": 1, "observations": 24})
            self.assertEqual(self.forecasters(), {"BREPUUS": 1, "ECB_SPF_BRENT": 8, **BY_HAND})
            self.assertEqual(self.section("forecasters"), ("updated", tonight, tonight))
            survey = self.forecaster("ECB_SPF_BRENT")
            self.assertEqual((survey["name"], survey["publication"], survey["counted"]),
                             ("ECB survey", "Survey of Professional Forecasters", True))
            self.assertIn("The survey covers next year and later, not the current year.", survey["note"])
            editions = {edition["edition"]: edition for edition in survey["editions"]}
            self.assertEqual({edition: each["published_on"] for edition, each in editions.items()},
                             {"2025-01": "2025-01-31", "2025-04": "2025-04-22", "2025-07": "2025-07-25",
                              "2025-10": "2025-10-31", "2026-01": "2026-02-06", "2026-04": "2026-05-04",
                              "2026-07": "2026-07-24", "2026-10": "2026-10-30"})
            first, last = (next(f for f in editions[edition]["figures"] if f["year"] == "2026")
                           for edition in ("2025-01", "2025-10"))
            self.assertEqual((first["value"], first["contributors"], first["available_from"]),
                             (72.4705693918975, 40, "2025-01-31"))
            self.assertEqual((last["value"], last["contributors"], last["available_from"]),
                             (64.38353232721904, 42, "2025-10-31"))
            # Each figure says how many forecasters gave it, and none is for the round's own year.
            self.assertTrue(all("contributors" in f for each in editions.values() for f in each["figures"]))
            self.assertEqual([f["year"] for f in editions["2026-01"]["figures"]], ["2027", "2028", "2030"])
            self.assertFalse([f for edition, each in editions.items() for f in each["figures"] if f["year"] <= edition[:4]])
            site.pages[RELEASES] = site.pages[RELEASES].replace(b"/ecb.spf", b"/ecb.")  # it links no round's page
            self.workbook("2026-12", "2026-12-08", [2.] * 13)
            record = self.night(16)
        self.assertEqual((record["status"], record["steps"][-1]["outcome"]), ("partial", "ok"))
        self.assertIn("lists no round of the survey from 2025-Q1 on", report.alert(record)[1])
        self.assertEqual(self.forecasters(), {"BREPUUS": 2, "ECB_SPF_BRENT": 8, **BY_HAND})
        self.assertEqual(self.forecaster("ECB_SPF_BRENT")["editions"], survey["editions"])
        self.assertEqual(self.section("forecasters")[0], "partly_updated")
        self.assertEqual([self.section(name)[0] for name in ("explorer", "inflation")], ["updated", "updated"])

    def test_a_comparison_that_cannot_be_built_keeps_the_served_one_and_says_so(self):
        good = self.first_night()
        self.workbook("2026-12", "2026-12-08", [2.] * 13)
        with patch("scripts.daily.forecasts.write_forecasters", side_effect=ValueError("invalid data")):
            record = self.night(15)
        self.assertEqual(record["status"], "partial")
        self.assertIn("Compare forecasters not rebuilt, what is served is kept: ValueError: invalid data", report.alert(record)[1])
        self.assertEqual(self.forecasters(), {"BREPUUS": 1, **BY_HAND})
        self.assertEqual(self.section("forecasters"), ("failed", "2026-12-15T03:30:00Z", good))
        self.assertEqual(self.section("explorer")[0], "updated")

    def test_a_fault_in_the_figures_entered_by_hand_leaves_them_out_of_a_comparison_still_updated_and_says_so(self):
        self.first_night()
        faulty = json.loads(entered.FILE.read_text())
        faulty["series"][-1]["editions"][-1]["name"] = "Autumn 2026"
        path = self.paths.archive.parent / "entered.json"
        path.write_text(json.dumps(faulty))
        self.workbook("2026-12", "2026-12-08", [2.] * 13)
        with patch.object(entered, "FILE", path):
            record = self.night(15)
        self.assertEqual(record["status"], "partial")
        self.assertIn("Compare forecasters published without the figures entered by hand: EnteredError: ",
                      report.alert(record)[1])
        self.assertIn("'Autumn 2026' is not the name of 2026-10", report.alert(record)[1])
        self.assertEqual(self.forecasters(), {"BREPUUS": 2})
        self.assertEqual(self.section("forecasters")[0], "updated")
        self.assertEqual(self.night(16)["status"], "succeeded", self.problems)
        self.assertEqual(self.forecasters(), {"BREPUUS": 2, **BY_HAND})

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
                          "inflation": good, "rates": None, "forecasters": good})
        # The status still tells of the last run, so a page can see that it was given older data.
        self.assertEqual(self.section("explorer"), ("updated", "2026-12-15T03:30:00Z", "2026-12-15T03:30:00Z"))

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
