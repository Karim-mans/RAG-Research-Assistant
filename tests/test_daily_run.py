"""The daily run: back up, collect each daily source from its checkpoint, rebuild the indexes, switch the served
public index, and record the result.

Collectors are fakes that save hand-written documents, the embedder returns fixed vectors and the summary model is a
stub, so nothing leaves the machine. Everything else (export, keyword index, public index, bundle) is the real code.
"""

from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import UTC, date, datetime
import io
import json
from pathlib import Path
import random
import sqlite3
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

import chromadb
from chromadb.api.types import EmbeddingFunction
from fastapi.testclient import TestClient
import numpy as np

from api.app import create_app
from api.config import from_environment
from api.sources import latest_releases
from scripts.daily import checkout, cli, measure, report, run as daily, vector_search
from scripts.dated_events.review import REVIEWED, read_reviewed
from scripts.deploy import bundle
from scripts.deploy.publish import publish
from scripts.ingestion import cli as ingestion_cli
from scripts.ingestion.collectors import bea, bls, boe_database, clew, commons_library, desnz, ecb_spf, eia_api, eia_gas_storage, eia_news, eia_petroleum, eia_steo, fed, hmt_forecasts, ofgem, ons, world_bank
from scripts.ingestion.common import document
from scripts.ingestion.storage import prepare_database
from scripts.retrieval.index import public_corpus_path, public_index
from tests.offline_search import WordCounts
from tests.test_api import forecast_address, forecast_file

TODAY = date(2026, 12, 14)
# The fake collectors save EIA news only, so the fixed list's other publishers would find nothing.
SANITY_SEARCHES = [{"publisher": "eia_news", "query": "Henry Hub prices"}]


class FixedVectors(EmbeddingFunction):
    """A stand-in for the OpenAI embedder: a vector from the text's length, so nothing is sent anywhere."""

    def __init__(self):
        pass

    def __call__(self, input):
        return [[float(len(text) % 7 + 1), 1.0, float(len(text) % 3)] for text in input]

    @staticmethod
    def name():
        return "fixed-vectors"

    def get_config(self):
        return {}

    @staticmethod
    def build_from_config(config):
        return FixedVectors()


def summary_client(usage=None):
    """A stub summary model; with usage, it reports token counts as OpenAI does, so the run can price the call."""
    reply = SimpleNamespace(output_text="EIA expects Henry Hub prices to rise this winter as storage falls.",
                            usage=usage)
    return SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: reply))


# The fake model's reported usage, priced by hand from PRICES (gpt-6-luna: $0.10 in, $0.50 out per 1M tokens).
SUMMARY_USAGE = SimpleNamespace(input_tokens=1000, output_tokens=100)
SUMMARY_DOLLARS = 0.00015


def article(day, slug, text):
    doc = document("eia_news", f"https://www.eia.gov/todayinenergy/detail.php?id={slug}", f"Article {slug}", day,
                   "news_article")
    doc["paragraphs"] = [text]
    return doc


MODULES = {"eia_news": eia_news, "eia_steo": eia_steo, "ons": ons, "bls": bls, "fed": fed, "boe_database": boe_database,
           "commons_library": commons_library, "ofgem": ofgem, "eia_api": eia_api, "desnz": desnz,
           "eia_gas_storage": eia_gas_storage, "eia_petroleum": eia_petroleum, "clew": clew, "hmt_forecasts": hmt_forecasts, "bea": bea,
           "world_bank": world_bank, "ecb_spf": ecb_spf}
collect_observations = eia_api.collect  # the real collector, for the tests that fake the API instead


class Collectors:
    """Fake collectors for the daily sources: each records the window it was asked for; EIA news saves the
    articles queued for it that fall inside the window."""

    def __init__(self, sources=daily.DAILY_SOURCES):
        self.sources = sources
        self.windows = {}
        self.articles = []
        self.fail = None

    def patches(self):
        return [patch.object(MODULES[name], "collect", self.collector(name)) for name in self.sources if name in MODULES]

    def collector(self, source):
        def collect(run):
            self.windows.setdefault(source, []).append((run.since, run.until))
            if self.fail == source:
                raise OSError("publisher unreachable")
            if source == "eia_news":
                for doc in self.articles:
                    if run.includes(date.fromisoformat(doc["published_on"])):
                        run.save(doc, b"<html>saved page</html>")
        return collect


def step(record, name):
    return next(entry for entry in record["steps"] if entry["step"] == name)


class DailyRunTest(unittest.TestCase):
    def test_forecasts_switch_with_the_index_and_keep_the_previous_release_on_failure(self):
        from hashlib import sha256
        from tests.test_forecast_files import edition

        def workbook(month, day, history, name):
            raw = edition(month, history, [1.] + [2. if month == "2026-01" else 3.] * 12)
            path = self.paths.archive.parent / name
            path.write_bytes(raw)
            with closing(sqlite3.connect(self.paths.archive)) as db, db:
                db.execute("INSERT INTO source_assets VALUES ('eia_steo','workbook',?,?,?,?,?)",
                           ("https://www.eia.gov/outlooks/steo/archives/" + name, sha256(raw).hexdigest(),
                            "data/" + name, day + "T00:00:00+00:00", json.dumps({"edition": month, "released_on": day})))

        self.collectors.articles = [article(TODAY, "1", "Henry Hub prices rose.")]
        workbook("2026-01", "2026-01-13", "2025-12", "jan26_base.xlsx")
        # A report already prepared on the Mac, whose original file is absent on the server.
        url = "https://www.eia.gov/outlooks/steo/archives/jan26.pdf"
        report = document("eia_steo", url, "January outlook", date(2026, 1, 13), "source_file")
        report["paragraphs"] = ["We expect Henry Hub natural gas prices to rise as storage falls."]
        digest = sha256(b"report").hexdigest()
        report["metadata"].update(source_sha256=digest, document_id=f"file:eia_steo:{url}:{digest}")
        stamp = "2026-01-13T00:00:00+00:00"
        with closing(sqlite3.connect(self.paths.archive)) as db, db:
            db.execute("INSERT INTO source_assets VALUES ('eia_steo','report',?,?,?,?,?)",
                       (url, digest, "data/jan26.pdf", stamp, json.dumps({"edition": "2026-01"})))
            db.execute("INSERT INTO snapshots VALUES (NULL,?,?,?,?,?)", (url, stamp, digest, json.dumps(report), b"report"))
        rank = self.enterContext(patch("scripts.daily.forecasts.rerank_passages",
                                      side_effect=lambda q, texts, **kw: (list(texts), 1)))
        # The cap stops the report searches, not the night's index: it switches without Explorer files to keep.
        capped = self.run_daily(spend_cap=0.002)
        self.assertEqual(capped["status"], "partial", capped["steps"][-4:])
        self.assertEqual(step(capped, "forecasts")["outcome"], "partial")
        self.assertIn("CapReached", step(capped, "forecasts")["error"])
        self.assertEqual(step(capped, "forecasts")["detail"]["kept_previous"], 0)
        self.assertEqual(capped["steps"][-1]["outcome"], "ok")
        self.assertEqual(forecast_file(self.api(), "index.json").status_code, 404)
        rank.assert_not_called()
        first = self.run_daily()
        self.assertEqual(first["status"], "succeeded", [s for s in first["steps"] if s["outcome"] == "failed"])
        detail = next(step["detail"] for step in first["steps"] if step["step"] == "forecasts")
        # The prior image passes the manifest fields straight to its original constructor.
        manifest = json.loads((self.paths.bundle_root / "current" / "manifest.json").read_text())
        self.assertEqual(set(manifest), {"version", "collection", "passage_count", "passage_ids_sha256",
                                         "passage_text_sha256", "publishers", "bundle_bytes", "bundle_sha256"})
        self.assertEqual(detail["editions"], 1)
        self.assertEqual(detail["searches"], 6)
        self.assertEqual(rank.call_count, 2)
        client = self.api()
        name, cards = "index.json", "cards.json"
        url, cards_url = forecast_address(client, name), forecast_address(client, cards)  # a page opened now
        self.assertEqual(client.get(cards_url).json()["cards"], [])
        original = client.get(url)
        freshness = client.get("/api/sources").json()
        self.assertEqual(freshness["newest_edition"], "2026-01")
        self.assertIsNone(freshness["latest_observation"])
        self.assertEqual(freshness["observed_through"], {})
        self.assertEqual(original.json()["newest_edition"], "2026-01")
        self.assertEqual(client.head(url).status_code, 200)
        self.assertEqual(client.get("/api/investigations").json(), {"available": True})
        self.assertIn("Henry Hub", forecast_file(client, "report_2026_01.json").text)
        self.assertEqual(forecast_file(client, "NGHHUUS.json").json()["editions"][0]["values"][0]["value"], 1.)
        self.assertEqual(forecast_file(client, "manifest.json").status_code, 404)
        self.assertEqual(forecast_file(client, "forecast-passages.json").status_code, 404)
        workbook("2026-02", "2026-02-10", "2026-01", "feb26_base.xlsx")
        # Explorer files that cannot be built keep the served ones; the new index is still served.
        self.collectors.articles = [article(TODAY, "2", "Brent prices fell.")]
        with patch("scripts.daily.forecasts.write_files", side_effect=ValueError("invalid data")):
            failed = self.run_daily()
        self.assertEqual(failed["status"], "partial")
        self.assertEqual(step(failed, "forecasts")["outcome"], "partial")
        self.assertIn("invalid data", step(failed, "forecasts")["error"])
        self.assertEqual(failed["steps"][-1]["outcome"], "ok")
        self.assertEqual(bundle.status(self.paths.bundle_root)["current"], failed["version"])
        self.assertEqual(forecast_file(self.api(), name).content, original.content)
        self.assertEqual(self.api().get("/api/sources").json()["newest_edition"], "2026-01")
        with patch("scripts.daily.forecasts.write_cards", side_effect=OSError("card write failed")):
            failed_cards = self.run_daily()
        self.assertEqual(failed_cards["status"], "partial")
        self.assertEqual(failed_cards["steps"][-1]["outcome"], "ok")
        self.assertEqual(forecast_file(self.api(), cards).json()["cards"], [])
        self.assertEqual(forecast_file(self.api(), name).content, original.content)
        stage = bundle.stage

        def corrupt(index, staging):
            stage(index, staging)
            (staging / "forecasts" / "NGHHUUS.json").write_text("{}")

        with patch.object(bundle, "stage", corrupt):
            tampered = self.run_daily()
        self.assertEqual(tampered["status"], "failed")
        self.assertIn("Forecast files differ", tampered["steps"][-1]["error"])
        self.assertEqual(forecast_file(self.api(), name).content, original.content)
        self.assertFalse(list(self.paths.bundle_root.glob(".staging-*")))
        self.assertEqual(self.run_daily()["status"], "succeeded")
        self.assertEqual(forecast_file(self.api(), name).json()["newest_edition"], "2026-02")
        self.assertEqual(self.api().get("/api/sources").json()["newest_edition"], "2026-02")
        self.assertEqual(client.get("/api/sources").json()["newest_edition"], "2026-01")
        card, = forecast_file(self.api(), cards).json()["cards"]
        self.assertEqual(card["percent"], 50)
        self.assertTrue(card["new_today"])
        site = self.api()
        self.assertEqual(site.head(forecast_address(site, cards)).status_code, 200)
        self.assertEqual(client.get(cards_url).json()["cards"], [])
        self.assertEqual(client.get(url).content, original.content)
        self.assertEqual(rank.call_count, 2)  # unchanged report reused across the retry
        bundle.rollback(self.paths.bundle_root)
        publish(self.paths.bundle_root, self.paths.public)
        self.assertEqual(self.api().get("/api/sources").json()["newest_edition"], "2026-01")
        self.assertEqual(forecast_file(self.api(), cards).json()["cards"], [])
        self.assertEqual(forecast_file(self.api(), name).content, original.content)

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive = root / "data" / "eia.sqlite3"
        archive.parent.mkdir()
        with closing(sqlite3.connect(archive)) as db:
            prepare_database(db)
            with db:
                db.execute("INSERT INTO source_refresh_state VALUES ('eia_news', '2026-12-10')")
        self.paths = daily.Paths(archive, root / "data" / "chroma", root / "served", root / "public")
        self.collectors = Collectors()
        for fake in self.collectors.patches():
            self.enterContext(fake)
        # The made-up outlook reports here borrow EIA's real addresses, where Karim's approved events would look for their
        # sentences and rightly report them missing. A test that needs his answers names them.
        answers = root / "no-answers.json"
        answers.write_text(json.dumps({"format": "dated-events/1", "approved": [], "declined": []}))
        self.enterContext(patch("scripts.dated_events.nightly.REVIEWED", answers))

    def api(self, dashboard_password=""):
        """The site's API as the server starts it (deploy/compose.yaml), with run_question and Chroma faked."""
        root = self.paths.bundle_root.parent
        settings = from_environment({"RAG_API_INDEX": "public", "RAG_API_BUNDLE_ROOT": str(self.paths.bundle_root),
                                     "RAG_API_ARCHIVE": str(self.paths.archive), "RAG_API_VISITOR_KEY": "k",
                                     "RAG_API_RUN_STORE": str(root / "api" / "runs.sqlite3"),
                                     "RAG_API_PUBLIC_DIR": str(self.paths.public),
                                     "RAG_API_DASHBOARD_PASSWORD": dashboard_password})
        app = create_app(settings, answer=lambda *args, **kwargs: None, open_collection=lambda index: None)
        return self.enterContext(TestClient(app))

    def source_dates(self, client):
        return {entry["id"]: entry["latest_release"] for entry in client.get("/api/sources").json()["sources"]
                if entry["latest_release"]}

    def steps(self, day=TODAY, spend_cap=1.0):
        return daily.Steps(self.paths, today=day, embedder=FixedVectors(), summary_client=summary_client(SUMMARY_USAGE),
                           sanity_searches=SANITY_SEARCHES, spend_cap=spend_cap)

    def run_daily(self, day=TODAY, sleep=None, spend_cap=1.0, **overrides):
        steps = self.steps(day, spend_cap)
        for name, replacement in overrides.items():
            setattr(steps, name, replacement)
        with redirect_stdout(io.StringIO()):
            return daily.run(steps, sleep=sleep or self.no_waiting)

    @staticmethod
    def no_waiting(seconds):
        raise AssertionError("the run waited with nothing checked out")

    def checkpoint(self, source):
        with closing(sqlite3.connect(self.paths.archive)) as db:
            row = db.execute("SELECT through_date FROM source_refresh_state WHERE source_id=?", (source,)).fetchone()
        return row and row[0]

    def test_a_run_pauses_before_embedding_when_the_corpus_grows_more_than_a_release_explains(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices rose.")]
        first = self.run_daily(TODAY)
        self.assertNotIn("new_passages", step(first, "export")["detail"])  # no served index to compare with yet
        tomorrow = date(2026, 12, 15)
        self.collectors.articles = [article(tomorrow, str(n), f"Storage fell in week {n}.") for n in (2, 3, 4)]
        with patch.multiple("scripts.daily.growth", ALERT_PASSAGES=1, PAUSE_PASSAGES=2):
            paused = self.run_daily(tomorrow)
            # The paused night is not the next night's baseline, though it left the articles in the archive.
            self.collectors.articles = []
            again = self.run_daily(tomorrow)
            steps = self.steps(tomorrow)
            steps.allow_growth = True
            with redirect_stdout(io.StringIO()):
                allowed = daily.run(steps, sleep=self.no_waiting)
        for record in (paused, again):
            self.assertEqual(record["status"], "failed")
            self.assertIn("gained 3 new or changed passages", step(record, "export")["error"])
            self.assertIn("eia.gov", step(record, "export")["error"])
            self.assertEqual(step(record, "embed")["outcome"], "not run")
            self.assertNotIn("text-embedding-3-small", record["spend"]["by_model"])
        # Growth alone is worth an email, but nothing failed: the site must not report a missed source.
        self.assertEqual(allowed["status"], "succeeded")
        self.assertEqual(step(allowed, "export")["detail"]["new_passages"], 3)
        subject, body = report.alert(allowed)
        self.assertIn("succeeded with a notice", subject)
        self.assertIn("gained 3 new or changed passages", body)
        self.assertIn("The new index is served.", body)
        self.assertEqual(step(allowed, "switch")["outcome"], "ok")

    def test_one_oversized_file_pauses_the_run_and_ordinary_growth_does_not_warn(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices rose.")]
        self.run_daily(TODAY)
        self.collectors.articles = [article(date(2026, 12, 15), "2", "Storage fell.")]
        tomorrow = date(2026, 12, 15)
        with patch.multiple("scripts.daily.growth", ALERT_PASSAGES=0, PAUSE_FILE_PASSAGES=0):
            self.assertIn("GrowthPaused", step(self.run_daily(tomorrow), "export")["error"])
        usual = self.run_daily(tomorrow)
        self.assertEqual(usual["status"], "succeeded")
        self.assertEqual(step(usual, "export")["detail"]["new_passages"], 1)

    def test_document_cards_survive_retry_clear_after_a_quiet_day_and_roll_back_without_steo(self):
        name = "documents.json"
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices rose.")]
        with patch("scripts.ingestion.storage.datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 14, 3, tzinfo=UTC)
            with patch("scripts.daily.documents.write_documents", side_effect=OSError("no disk space")):
                failed = self.run_daily()
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["steps"][-1]["outcome"], "not run")
        self.assertFalse(list(self.paths.bundle_root.glob(".staging-*")))
        retry = self.run_daily()
        self.assertEqual(retry["status"], "succeeded")
        self.assertEqual(retry["added"]["eia_news"]["documents"], 0)
        self.assertEqual(step(retry, "forecasts")["detail"]["documents"], 1)
        pinned = self.api()
        url = forecast_address(pinned, name)  # a page opened now
        self.assertEqual(pinned.head(url).status_code, 200)
        self.assertEqual(forecast_file(pinned, "index.json").status_code, 404)
        self.assertIsNone(pinned.get("/api/sources").json()["newest_edition"])
        first = pinned.get(url).json()
        self.assertEqual(first["collected_on"], "2026-12-14")
        card, = first["publishers"][0]["documents"]
        self.assertEqual(card["published_on"], "2026-12-12")
        self.assertEqual(card["summary"], "EIA expects Henry Hub prices to rise this winter as storage falls.")
        tomorrow = date(2026, 12, 15)
        with patch("scripts.daily.documents.write_documents", side_effect=OSError("write failed")):
            self.assertEqual(self.run_daily(tomorrow)["status"], "failed")
        self.assertEqual(forecast_file(self.api(), name).json(), first)
        self.assertEqual(self.run_daily(tomorrow)["status"], "succeeded")
        self.assertEqual(forecast_file(self.api(), name).json()["publishers"], [])
        self.assertEqual(pinned.get(url).json(), first)
        bundle.rollback(self.paths.bundle_root)
        publish(self.paths.bundle_root, self.paths.public)
        self.assertEqual(forecast_file(self.api(), name).json(), first)

    def test_a_series_on_hold_is_never_searched_at_night_and_shows_what_the_command_found(self):
        from dataclasses import replace
        from hashlib import sha256
        from scripts.forecasts.passages import read_cache, settings_fingerprint, write_cache
        from scripts.forecasts.series import SERIES
        from tests.test_forecast_files import edition

        raw = edition("2026-01", "2025-12", [1.] + [2.] * 12)
        (self.paths.archive.parent / "jan26_base.xlsx").write_bytes(raw)
        url, digest = "https://www.eia.gov/outlooks/steo/archives/jan26.pdf", sha256(b"report").hexdigest()
        report = document("eia_steo", url, "January outlook", date(2026, 1, 13), "source_file")
        report["paragraphs"] = ["We expect WTI crude oil prices to fall as production grows."]
        report["metadata"].update(source_sha256=digest, document_id=f"file:eia_steo:{url}:{digest}")
        stamp = "2026-01-13T00:00:00+00:00"
        with closing(sqlite3.connect(self.paths.archive)) as db, db:
            db.execute("INSERT INTO source_assets VALUES ('eia_steo','workbook',?,?,?,?,?)",
                       (url.replace(".pdf", "_base.xlsx"), sha256(raw).hexdigest(), "data/jan26_base.xlsx", stamp,
                        json.dumps({"edition": "2026-01", "released_on": "2026-01-13"})))
            db.execute("INSERT INTO source_assets VALUES ('eia_steo','report',?,?,?,?,?)",
                       (url, digest, "data/jan26.pdf", stamp, json.dumps({"edition": "2026-01"})))
            db.execute("INSERT INTO snapshots VALUES (NULL,?,?,?,?,?)", (url, stamp, digest, json.dumps(report), b"report"))
        self.collectors.articles = [article(TODAY, "1", "Henry Hub prices rose.")]
        self.enterContext(patch("scripts.daily.forecasts.rerank_passages",
                                side_effect=lambda q, texts, **kw: (list(texts), 1)))
        wti, cache_path = next(s for s in SERIES if s.code == "WTIPUUS"), self.paths.archive.parent / "forecast-passages.json"

        def night():
            record = self.run_daily()
            self.assertEqual(record["status"], "succeeded", record["steps"])
            january, = forecast_file(self.api(), "WTIPUUS.json").json()["editions"]
            self.assertEqual(january["values"][0]["value"], 100.)
            return step(record, "forecasts")["detail"]["searches"], [p["ref"] for p in january["passages"]]

        self.assertEqual(night(), (6, []))  # every other series is searched, and WTI's file is built without passages
        # What the approved command leaves in the cache (tests/test_forecast_passages.py runs it) is shown.
        cache = read_cache(cache_path)
        brent = cache["entries"]["2026-01 BREPUUS"]
        cache["entries"]["2026-01 WTIPUUS"] = {**brent, "series": "WTIPUUS", "settings": settings_fingerprint(wti)}
        write_cache(cache_path, cache)
        self.assertEqual(night(), (0, [p["ref"] for p in brent["passages"]]))
        self.assertTrue(brent["passages"])
        # Once the report has changed they no longer fit it: left out, not searched for again.
        cache["entries"]["2026-01 WTIPUUS"]["documents"] = "before the report changed"
        write_cache(cache_path, cache)
        self.assertEqual(night(), (0, []))
        # Released: the build searches for it as for any other.
        released = tuple(replace(s, searches_on_hold=False) for s in SERIES)
        with patch("scripts.daily.forecasts.SERIES", released):
            self.assertEqual(night()[0], 1)

    def test_new_events_wait_on_the_dashboard_and_are_in_no_public_file(self):
        closure = "Prices rose after Iran closed the Strait of Hormuz on December 2."
        self.collectors.articles = [article(date(2026, 12, 12), "1", closure)]
        with patch("scripts.dated_events.nightly.REVIEWED", REVIEWED):
            record = self.run_daily()
        self.assertEqual(record["status"], "succeeded")
        detail = step(record, "events")["detail"]
        self.assertEqual({key: detail[key] for key in ("candidates", "waiting", "unverified")},
                         {"candidates": 1, "waiting": 1, "unverified": 0})
        # Karim's approved events come from the Mac's archive, whose documents this one lacks: none is shown or reported.
        self.assertEqual(detail["approved"], {"published": 0, "not_in_archive": len(read_reviewed()["approved"]),
                                              "left_out": 0})
        client = self.api(dashboard_password="test-dashboard-password")
        headers = {"X-Dashboard-Password": "test-dashboard-password"}
        event, = client.get("/api/dashboard", headers=headers).json()["events"]["waiting"]
        self.assertEqual((event["day"], event["quote"], event["availability"]), ("2026-12-02", closure, "estimated"))
        # Nothing suggests a label or a level: both are Karim's to give.
        self.assertFalse({"label", "importance"} & set(event))
        # The bundle's files and the folder the web server hands out never name it.
        public = self.paths.public
        publish(self.paths.bundle_root, public)
        shown = [path for folder in (self.paths.bundle_root / "current" / "forecasts", public)
                 for path in folder.rglob("*") if path.is_file()]
        self.assertTrue(shown)
        for path in shown:
            self.assertNotIn(b"Strait of Hormuz on December 2", path.read_bytes(), path)
        for name in ("dated-event-candidates.json", "reviewed.json"):
            self.assertEqual(client.get(f"/api/forecasts/{name}").status_code, 404)

    def test_an_approved_event_that_no_longer_checks_out_is_left_out_and_reported_and_the_rest_are_published(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Prices rose after Iran closed the Strait of "
                                            "Hormuz on December 2. OPEC+ agreed on December 3 to raise output.")]
        self.run_daily()
        candidates = json.loads((self.paths.archive.parent / "dated-event-candidates.json").read_text())["candidates"]
        good = {**candidates[0], "label": "Strait closed", "importance": "major"}
        broken = {**good, "id": "0123456789", "label": "Misquoted", "quote": "Iran reopened the Strait of Hormuz."}
        answers = self.paths.archive.parent / "reviewed.json"
        answers.write_text(json.dumps({"format": "dated-events/1", "approved": [good, broken], "declined": []}))
        with patch("scripts.dated_events.nightly.REVIEWED", answers), \
                patch("scripts.deploy.permitted.read_reviewed", lambda: {"approved": [good, broken]}):
            record = self.run_daily()
            self.assertEqual((record["status"], step(record, "switch")["outcome"]), ("partial", "ok"))
            self.assertEqual(step(record, "events")["outcome"], "partial")
            self.assertIn("Misquoted", step(record, "events")["error"])
            self.assertIn("quote is no longer in its document", step(record, "events")["error"])
            shown = forecast_file(self.api(), "events.json").json()["events"]
        self.assertEqual([(event["id"], event["label"]) for event in shown], [(good["id"], "Strait closed")])

    def test_a_night_that_cannot_list_events_still_serves_its_index_and_is_reported(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices rose.")]
        with patch("scripts.dated_events.nightly.find_candidates", side_effect=ValueError("bad passage")):
            record = self.run_daily()
        self.assertEqual((record["status"], step(record, "switch")["outcome"]), ("partial", "ok"))
        self.assertIn("bad passage", step(record, "events")["error"])

    def test_a_night_whose_events_step_cannot_load_shows_no_events_rather_than_unchecked_ones(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Prices rose after Iran closed the Strait of "
                                            "Hormuz on December 2.")]
        self.run_daily()
        candidate, = json.loads((self.paths.archive.parent / "dated-event-candidates.json").read_text())["candidates"]
        approved = [{**candidate, "label": "Strait closed", "importance": "major"}]
        answers = self.paths.archive.parent / "reviewed.json"
        answers.write_text(json.dumps({"format": "dated-events/1", "approved": approved, "declined": []}))
        with patch("scripts.dated_events.nightly.REVIEWED", answers), \
                patch("scripts.deploy.permitted.read_reviewed", lambda: {"approved": approved}):
            self.run_daily()
            served = self.paths.bundle_root / "current" / "forecasts"
            self.assertTrue((served / "events.json").exists())
            # The Explorer files (these runs have no workbook, so only their list) are kept from the night before, its
            # events among them.
            (served / "index.json").write_text('{"series": []}')
            with patch("scripts.daily.forecasts.build", side_effect=ValueError("bad workbook")), \
                    patch.dict(sys.modules, {"scripts.dated_events.nightly": None}):
                record = self.run_daily()
        self.assertEqual((record["status"], step(record, "switch")["outcome"]), ("partial", "ok"))
        self.assertFalse((self.paths.bundle_root / "current" / "forecasts" / "events.json").exists())

    def test_the_latest_observations_reach_the_site_and_a_missing_key_fails_only_their_source(self):
        from hashlib import sha256
        from tests.test_eia_api import KEY, FakeApi
        from tests.test_forecast_files import edition

        self.collectors.articles = [article(TODAY, "1", "Henry Hub prices rose.")]
        raw = edition("2026-12", "2026-11", [1.] * 13)
        (self.paths.archive.parent / "dec26_base.xlsx").write_bytes(raw)
        with closing(sqlite3.connect(self.paths.archive)) as db, db:
            db.execute("INSERT INTO source_assets VALUES ('eia_steo','workbook',?,?,?,?,?)",
                       ("https://www.eia.gov/outlooks/steo/archives/dec26_base.xlsx", sha256(raw).hexdigest(),
                        "data/dec26_base.xlsx", "2026-12-08T00:00:00+00:00",
                        json.dumps({"edition": "2026-12", "released_on": "2026-12-08"})))
        self.enterContext(patch.object(eia_api, "collect", collect_observations))
        self.enterContext(patch.object(ingestion_cli, "fetch", FakeApi()))

        unset = self.run_daily()  # tests/__init__.py clears the key
        self.assertEqual(unset["status"], "partial", unset["steps"])
        self.assertIn("Collecting eia_api failed: ValueError: EIA_API_KEY is not set", unset["steps"][1]["error"])
        self.assertIsNone(self.checkpoint("eia_api"))
        self.assertEqual(unset["added"]["eia_news"]["documents"], 1)
        self.assertEqual(self.api().get("/api/sources").json()["observed_through"], {})

        with patch.dict("os.environ", {"EIA_API_KEY": KEY}):
            record = self.run_daily()
        self.assertEqual(record["status"], "succeeded", record["steps"])
        self.assertEqual(record["added"]["eia_api"],
                         {"documents": 0, "checked": 8, "files": 0, "observations": 8})
        self.assertNotIn(KEY, json.dumps(record))
        site = self.api()
        shown = forecast_file(site, "NGHHUUS.json").json()["latest_observations"]
        self.assertEqual([(o["date"], o["value"]) for o in shown],
                         [("2026-12-10", 4.12), ("2026-12-11", 4.05), ("2026-12-14", 3.98)])
        self.assertEqual(site.get("/api/sources").json()["observed_through"],
                         {"NGHHUUS": "2026-12-14", "BREPUUS": "2026-12-11", "NGWGPUS": "2026-12-11"})

    def test_documents_of_a_failed_night_are_listed_by_the_next_published_run(self):
        name = "documents.json"

        def at(day, hour):
            class Clock(datetime):
                @classmethod
                def now(cls, tz=None):
                    return datetime(2026, 12, day, hour, tzinfo=UTC)
            return Clock

        with patch("scripts.ingestion.storage.datetime", at(13, 3)), patch.object(daily, "datetime", at(13, 4)):
            self.assertEqual(self.run_daily(date(2026, 12, 13))["status"], "succeeded")
        self.collectors.articles = [article(date(2026, 12, 14), "1", "Henry Hub prices rose.")]
        with patch("scripts.ingestion.storage.datetime", at(14, 3)), patch.object(daily, "datetime", at(14, 4)), \
                patch("scripts.daily.documents.write_documents", side_effect=OSError("no disk space")):
            self.assertEqual(self.run_daily(date(2026, 12, 14))["status"], "failed")
        with patch("scripts.ingestion.storage.datetime", at(15, 3)), patch.object(daily, "datetime", at(15, 4)):
            self.assertEqual(self.run_daily(date(2026, 12, 15))["status"], "succeeded")
        listed = forecast_file(self.api(), name).json()
        self.assertEqual([d["title"] for p in listed["publishers"] for d in p["documents"]], ["Article 1"])
        with patch("scripts.ingestion.storage.datetime", at(16, 3)), patch.object(daily, "datetime", at(16, 4)):
            self.assertEqual(self.run_daily(date(2026, 12, 16))["status"], "succeeded")
        self.assertEqual(forecast_file(self.api(), name).json()["publishers"], [])

    def test_a_night_whose_files_cannot_be_published_still_serves_its_index_and_the_next_start_publishes(self):
        self.assertEqual(self.run_daily()["status"], "succeeded")
        before = forecast_address(self.api(), "documents.json")
        with patch.object(daily, "publish", side_effect=OSError("no disk space")):
            record = self.run_daily(date(2026, 12, 15))
        self.assertEqual(record["status"], "succeeded")
        self.assertIn("no disk space", step(record, "switch")["detail"]["notice"])
        self.assertEqual(bundle.status(self.paths.bundle_root)["current"], record["version"])
        self.assertEqual(forecast_address(self.api(), "documents.json"), before)
        publish(self.paths.bundle_root, self.paths.public)  # as every start of the site does
        self.assertEqual(forecast_file(self.api(), "documents.json").json()["collected_on"], "2026-12-15")

    def test_a_run_clears_what_a_killed_run_left_staged(self):
        left = self.paths.bundle_root / ".staging-daily-20261213T033000Z"
        (left / "forecasts").mkdir(parents=True)
        backup, still_there = daily.Steps.backup, []

        def back_up(steps):  # the first step that needs the disk
            still_there.append(left.exists())
            return backup(steps)

        with patch.object(daily.Steps, "backup", back_up):
            self.assertEqual(self.run_daily()["status"], "succeeded")
        self.assertEqual(still_there, [False])

    def test_a_run_collects_from_the_last_successful_date_and_serves_the_new_public_index(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise."),
                                    article(date(2026, 12, 1), "0", "Before the checkpoint, so not collected.")]
        record = self.run_daily()

        self.assertEqual(record["status"], "succeeded")
        self.assertEqual(self.collectors.windows["eia_news"], [(date(2026, 12, 10), TODAY)])
        self.assertEqual(self.checkpoint("eia_news"), TODAY.isoformat())
        self.assertEqual(record["added"]["eia_news"]["documents"], 1)
        self.assertEqual([step["step"] for step in record["steps"]], list(daily.STEPS))
        self.assertTrue(all(step["outcome"] == "ok" for step in record["steps"]))
        self.assertEqual(record["coverage"]["eia_news"]["latest_release"], "2026-12-12")
        self.assertEqual(record["coverage"]["eia_news"]["collected_through"], TODAY.isoformat())

        served = bundle.served(self.paths.bundle_root)
        self.assertEqual(bundle.status(self.paths.bundle_root)["current"], record["version"])
        with closing(sqlite3.connect(served.corpus)) as db:
            texts = [row[0] for row in db.execute("SELECT text FROM passages")]
        self.assertTrue(any("Henry Hub prices are expected to rise." in text for text in texts))

        saved = json.loads((self.paths.records / f"{record["version"]}.json").read_text())
        self.assertEqual(saved, record)
        backups = list(self.paths.backups.glob("*-before-daily.sqlite3"))
        self.assertEqual(len(backups), 1)
        # The dashboard row reads the real record's shape, not only the report tests' fixtures.
        row = report.row(record)
        self.assertEqual(row["documents_added"], 1)
        self.assertGreater(row["passages_embedded"], 0)

    def test_the_next_day_picks_up_from_the_checkpoint_and_collects_nothing_twice(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        first = self.run_daily()
        self.collectors.articles.append(article(date(2026, 12, 15), "2", "Storage fell for a third week."))
        second = self.run_daily(date(2026, 12, 15))

        self.assertEqual(self.collectors.windows["eia_news"][1], (TODAY, date(2026, 12, 15)))
        self.assertEqual(second["added"]["eia_news"]["documents"], 1)
        embedded = next(step["detail"] for step in second["steps"] if step["step"] == "embed")
        self.assertEqual(embedded["embedded"], 1)  # only the new article's passage
        self.assertEqual(bundle.status(self.paths.bundle_root), {"current": second["version"], "previous": first["version"]})

    def test_a_run_that_fails_midway_leaves_the_served_index_untouched(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        first = self.run_daily()
        served_before = bundle.status(self.paths.bundle_root)

        def embed():
            raise RuntimeError("embedding service unavailable")

        record = self.run_daily(date(2026, 12, 15), embed=embed)

        self.assertEqual(record["status"], "failed")
        self.assertEqual(bundle.status(self.paths.bundle_root), served_before)
        self.assertEqual(served_before["current"], first["version"])
        outcomes = {step["step"]: step["outcome"] for step in record["steps"]}
        self.assertEqual(outcomes["embed"], "failed")
        self.assertIn("embedding service unavailable", next(s["error"] for s in record["steps"] if s["step"] == "embed"))
        self.assertTrue(all(outcomes[step] == "not run" for step in ("public_index", "switch")))
        self.assertNotIn("coverage", record)
        self.assertTrue((self.paths.records / f"{record["version"]}.json").is_file())
        self.assertEqual(list((self.paths.bundle_root / "bundles").iterdir()),
                         [self.paths.bundle_root / "bundles" / first["version"]])

    def test_a_failed_check_leaves_the_previous_index_served_and_names_the_check(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        first = self.run_daily()
        running = self.api()
        dates_before = self.source_dates(running)
        self.collectors.articles.append(article(date(2026, 12, 15), "2", "Storage fell for a third week."))
        steps = self.steps(date(2026, 12, 15))
        build = steps.public_index

        def public_index_with_changed_text():
            built = build()
            corpus = public_corpus_path(self.paths.archive)
            with closing(sqlite3.connect(corpus)) as db, db:
                db.execute("UPDATE passages SET text = text || ' Revised.' WHERE text LIKE '%Henry Hub%'")
            return built

        steps.public_index = public_index_with_changed_text
        with redirect_stdout(io.StringIO()):
            record = daily.run(steps)

        self.assertEqual(record["status"], "failed")
        self.assertEqual(bundle.status(self.paths.bundle_root)["current"], first["version"])
        check = next(step for step in record["steps"] if step["step"] == "check")
        self.assertEqual(check["outcome"], "failed")
        self.assertEqual(check["failed_check"], "existing_passages")
        self.assertEqual(record["steps"][-1], {"step": "switch", "outcome": "not run"})
        # The rebuilt public index under data/ holds the new article, but the Sources page shows the served dates,
        # in the running API and in one started after the failed run.
        self.assertEqual(latest_releases(public_index(self.paths.archive))["eia_news"], "2026-12-15")
        self.assertEqual(dates_before["eia_news"], "2026-12-12")
        self.assertEqual(self.source_dates(running), dates_before)
        self.assertEqual(self.source_dates(self.api()), dates_before)

    def publish(self, day, texts):
        """Run the daily run for a day whose EIA articles say these texts, each with a vector of its own."""
        self.collectors.articles = [article(day, f"{day:%d}{n}", text) for n, text in enumerate(texts)]
        return self.run_daily(day, embedder=WordCounts())

    def cut_off(self, lost):
        """Make search miss, by their own vectors, the passages whose text holds a word of lost(collection)."""
        query = chromadb.Collection.query

        def query_missing_some(collection, *, query_embeddings, **kwargs):
            found = query(collection, query_embeddings=query_embeddings, **kwargs)
            for word in lost(collection):
                hidden = collection.get(where_document={"$contains": word}, include=["embeddings"])["embeddings"]
                for n, vector in enumerate(query_embeddings):
                    if any(np.allclose(vector, other) for other in hidden):
                        found["distances"][n] = [0.3]
            return found

        self.enterContext(patch.object(chromadb.Collection, "query", query_missing_some))

    def test_three_new_passages_search_cannot_reach_leave_the_previous_index_served(self):
        first = self.publish(TODAY, ["Henry Hub prices rose."])
        self.cut_off(lambda collection: ["propane", "ethane", "butane"])
        record = self.publish(date(2026, 12, 15), ["Exports of propane rose.", "Exports of ethane fell.",
                                                  "Stocks of butane held.", "Coal use fell."])
        check = step(record, "check")
        self.assertEqual((check["outcome"], check.get("failed_check")), ("failed", "vector_search"), check)
        self.assertEqual(step(record, "explanations")["outcome"], "not run")
        self.assertEqual(bundle.status(self.paths.bundle_root)["current"], first["version"])

    def test_passages_lost_on_a_refused_night_still_count_the_next(self):
        self.publish(TODAY, ["Henry Hub prices rose."])
        self.cut_off(lambda collection: ["propane", "ethane", "butane"])
        texts = ["Exports of propane rose.", "Exports of ethane fell.", "Stocks of butane held.", "Coal use fell."]
        self.publish(date(2026, 12, 15), texts)
        self.collectors.articles = []
        again = self.run_daily(date(2026, 12, 16), embedder=WordCounts())  # nothing new is collected or written
        self.assertEqual(step(again, "public_index")["detail"]["vectors_written"], 0)
        self.assertEqual(step(again, "check").get("failed_check"), "vector_search")

    def test_one_lost_passage_is_served_and_emailed(self):
        self.publish(TODAY, ["Henry Hub prices rose."])
        self.cut_off(lambda collection: ["propane"])
        record = self.publish(date(2026, 12, 15), ["Exports of propane rose.", "Coal use fell."])
        self.assertEqual(bundle.status(self.paths.bundle_root)["current"], record["version"])
        self.assertEqual(step(record, "check")["detail"]["vector_search"]["tested"], 3)
        subject, body = report.alert(record)
        self.assertIn("partial at check", subject)
        self.assertIn("no longer reaches 1 of 3 passages tested: eia_news:", body)
        self.assertIn("The new index is served", body)

    def test_old_passages_count_only_when_the_served_index_still_finds_them(self):
        words = ["propane", "ethane", "butane"]
        self.publish(TODAY, ["Exports of propane rose.", "Exports of ethane fell.", "Stocks of butane held.",
                             "Coal use fell."])
        with self.subTest("missed by both"):
            self.cut_off(lambda collection: words)
            record = self.publish(date(2026, 12, 15), ["Gasoline prices fell."])
            self.assertEqual(record["status"], "succeeded", record["steps"])
            found = step(record, "check")["detail"]["vector_search"]
            self.assertEqual((found["lost"], len(found["already_lost"])), ([], 3))
        with self.subTest("missed by the new one alone"):
            words.clear()
            self.cut_off(lambda collection: ["propane", "ethane", "butane"] if collection.count() > 5 else [])
            record = self.publish(date(2026, 12, 16), ["Diesel prices fell."])
            self.assertEqual(step(record, "check").get("failed_check"), "vector_search", step(record, "check"))

    def test_a_lost_passage_widens_the_sample_and_two_more_stop_the_switch(self):
        self.publish(TODAY, ["Henry Hub prices rose."])
        self.cut_off(lambda collection: ["propane"])
        texts = [f"Exports of propane rose in state {n}." for n in range(4)] + ["Coal use fell."]
        # The sample's first pick must be a lost passage; the run's own seed is its version, which holds the time.
        check = daily.check_vector_search
        with patch.object(vector_search, "SAMPLE", 1), \
                patch.object(daily, "check_vector_search", lambda *args, seed: check(*args, seed=0)):
            record = self.publish(date(2026, 12, 15), texts)
        self.assertIn("4 of 6 passages tested", step(record, "check")["error"])

    def test_a_few_lost_among_thousands_of_new_passages_do_not_stop_the_switch(self):
        # The audit missed 0.28% of passages with nothing wrong: 7 of 2,585. Three of a sample of 256 is 1.2%.
        self.assertFalse(vector_search.stops_the_switch(7, 2585))
        self.assertTrue(vector_search.stops_the_switch(40, 2585))
        self.assertFalse(vector_search.stops_the_switch(2, 10))

    def test_the_vector_the_switch_tests_is_tested_before_anything_more_is_paid_for(self):
        self.publish(TODAY, ["Henry Hub prices rose."])
        self.cut_off(lambda collection: ["butane"])
        record = self.publish(date(2026, 12, 15), ["Coal use fell.", "Stocks of butane held."])  # the newest vector
        self.assertIn("does not find a stored vector", step(record, "check").get("error", ""))
        self.assertEqual(step(record, "explanations")["outcome"], "not run")

    def test_the_sample_is_bounded_and_takes_publishers_in_turn(self):
        passages = {f"ofgem:{n}": "ofgem" for n in range(500)} | {"ons:1": "ons", "fed:1": "fed"}
        sample = vector_search._publishers_in_turn(passages, random.Random(1))
        self.assertEqual(sorted(sample), sorted(passages))
        self.assertEqual({passages[key] for key in sample[:3]}, {"ofgem", "ons", "fed"})

    def test_a_summary_written_a_day_late_does_not_block_the_next_switch(self):
        # A summary the model gets wrong is skipped and retried the next day, which adds a heading line to passages
        # already served; their citable text is unchanged, so serving them must go on.
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        steps = self.steps()
        steps.summary_client = SimpleNamespace(responses=SimpleNamespace(
            create=lambda **kwargs: SimpleNamespace(output_text="")))
        with redirect_stdout(io.StringIO()):
            first = daily.run(steps)
        second = self.run_daily(date(2026, 12, 15))

        self.assertEqual(first["status"], "succeeded")
        self.assertEqual(second["status"], "succeeded", second["steps"])
        with closing(sqlite3.connect(bundle.served(self.paths.bundle_root).corpus)) as db:
            texts = [row[0] for row in db.execute("SELECT text FROM passages")]
        self.assertTrue(any("Summary: EIA expects Henry Hub prices" in text for text in texts))

    def test_a_failing_source_keeps_its_checkpoint_and_the_others_are_published(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        self.collectors.fail = "ons"
        record = self.run_daily()

        self.assertEqual(record["status"], "partial", record["steps"])
        self.assertEqual(record["steps"][1]["step"], "collect")
        self.assertEqual(record["steps"][1]["outcome"], "partial")
        self.assertIn("Collecting ons failed", record["steps"][1]["error"])
        self.assertIn("error", record["added"]["ons"])
        self.assertEqual(record["added"]["eia_news"]["documents"], 1)
        self.assertEqual(record["steps"][-1]["outcome"], "ok")
        self.assertEqual(bundle.status(self.paths.bundle_root)["current"], record["version"])
        self.assertIsNone(self.checkpoint("ons"))
        self.assertEqual(self.checkpoint("eia_news"), TODAY.isoformat())
        self.assertIn("coverage", record)

    def test_the_run_fails_when_every_source_fails(self):
        self.collectors.fail = "ons"
        record = self.run_daily(sources=("ons",))

        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["steps"][1]["outcome"], "failed")
        self.assertIn("ons", record["steps"][1]["error"])
        self.assertNotIn("current", {k for k, v in bundle.status(self.paths.bundle_root).items() if v})

    def test_a_step_that_exits_is_recorded_as_failed(self):
        def summarize():
            raise SystemExit("The archive has no document_summaries table.")

        record = self.run_daily(summarize=summarize)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(step(record, "summarize")["outcome"], "failed")
        self.assertIn("document_summaries", step(record, "summarize")["error"])

    def test_a_coverage_failure_after_the_switch_does_not_mark_the_served_run_failed(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        with patch.object(daily, "coverage", side_effect=sqlite3.OperationalError("database is locked")):
            record = self.run_daily()
        self.assertEqual(record["status"], "succeeded")
        self.assertEqual(bundle.status(self.paths.bundle_root)["current"], record["version"])
        self.assertIn("database is locked", record["coverage"]["error"])

    def test_an_interrupted_run_is_still_recorded(self):
        def collect():
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.run_daily(collect=collect)
        (saved,) = self.paths.records.glob("*.json")
        self.assertEqual(json.loads(saved.read_text())["status"], "interrupted")
        self.assertIsNone(bundle.status(self.paths.bundle_root)["current"])

    def test_every_step_that_ran_records_its_time_and_memory_failed_ones_included(self):
        def embed():
            raise OSError("no route")

        record = self.run_daily(embed=embed)
        ran, not_run = record["steps"][:8], record["steps"][8:]
        self.assertEqual((ran[-1]["step"], ran[-1]["outcome"]), ("embed", "failed"))
        for entry in ran:
            self.assertGreaterEqual(entry["seconds"], 0)
            self.assertGreater(entry["peak_memory_bytes"], 10_000_000)  # a Python process is larger than 10 MB
            self.assertLess(entry["peak_memory_bytes"], record["machine"]["memory_bytes"])
        for entry in not_run:
            self.assertEqual(set(entry), {"step", "outcome"})
        (saved,) = self.paths.records.glob("*.json")
        self.assertEqual(json.loads(saved.read_text())["steps"], record["steps"])

    def test_memory_a_step_took_and_gave_back_counts_towards_its_own_peak_only(self):
        # Set by hand: what a process really holds in memory depends on what else the machine is running.
        held, sampled = [300], threading.Event()

        def process_memory():
            if held[0] == 700:
                sampled.set()
            return held[0]

        def collect():
            held[0] = 700
            self.assertTrue(sampled.wait(timeout=30))  # seen while the step runs, not at its start or end
            held[0] = 300
            return {}

        with patch.multiple(measure, process_memory=process_memory, high_water=lambda: 900, SAMPLE_SECONDS=0.01):
            record = self.run_daily(collect=collect)
        self.assertEqual([entry["peak_memory_bytes"] for entry in record["steps"][:3]], [300, 700, 300])

    def test_a_new_high_between_two_samples_still_counts(self):
        marks = iter([500, 800, 800])  # before the step, then after it
        entry = {}
        with patch.multiple(measure, process_memory=lambda: 300, high_water=lambda: next(marks)), \
                measure.measured(entry, self.paths.archive.parent):
            pass
        self.assertEqual(entry["peak_memory_bytes"], 800)

    def test_a_figure_that_cannot_be_read_says_why_and_is_never_zero(self):
        def unreadable():
            raise OSError("no such file")

        with patch.object(measure, "process_swap", unreadable):
            record = self.run_daily()
        self.assertEqual(record["status"], "succeeded")
        for entry in record["steps"]:
            self.assertIsNone(entry["peak_swap_bytes"])
            self.assertEqual(entry["unread"]["peak_swap_bytes"], "OSError: no such file")
            self.assertGreater(entry["peak_memory_bytes"], 0)

    def test_the_least_room_left_on_the_disk_is_kept_for_each_step_also_when_the_room_comes_back(self):
        free, sampled, asked = [9_000], threading.Event(), set()

        def disk_usage(folder):
            asked.add(folder)
            if free[0] == 2_000:
                sampled.set()
            return SimpleNamespace(free=free[0])

        def switch():  # as the real one: it holds a second copy of the store's database, and deletes it at the end
            free[0] = 2_000
            self.assertTrue(sampled.wait(timeout=30))
            free[0] = 6_000
            raise OSError("stop here")  # a step that fails leaves its figure too

        with patch.object(measure.shutil, "disk_usage", disk_usage), patch.object(measure, "SAMPLE_SECONDS", 0.01):
            record = self.run_daily(switch=switch)
        self.assertEqual([(entry["step"], entry["least_disk_bytes"]) for entry in record["steps"][-2:]],
                         [("briefing", 9_000), ("switch", 2_000)])
        self.assertEqual(asked, {self.paths.archive.parent})

    def test_swap_and_the_memory_left_are_read_on_the_server_and_declared_unread_on_a_mac(self):
        backup = self.run_daily()["steps"][0]
        for figure in ("peak_swap_bytes", "least_free_bytes"):
            if sys.platform == "linux":
                self.assertIsInstance(backup[figure], int)
            else:
                self.assertIsNone(backup[figure])
                self.assertIn("macOS", backup["unread"][figure])

    def test_the_archive_is_backed_up_before_collection_changes_it(self):
        backups_seen = []

        def collect():
            backups_seen.extend(self.paths.backups.glob("*-before-daily.sqlite3"))
            raise OSError("stop here")

        self.run_daily(collect=collect)
        self.assertEqual(len(backups_seen), 1)
        with closing(sqlite3.connect(backups_seen[0])) as db:
            self.assertEqual(db.execute("SELECT through_date FROM source_refresh_state").fetchone()[0], "2026-12-10")

    def test_old_daily_backups_are_pruned(self):
        self.paths.backups.mkdir(parents=True)
        for day in range(1, 10):
            (self.paths.backups / f"eia-daily-202612{day:02d}T000000Z-before-daily.sqlite3").write_bytes(b"")
        (self.paths.backups / "eia-20261203T203136Z-before-schema-5.sqlite3").write_bytes(b"")
        self.run_daily(collect=self.stop)
        kept = sorted(p.name for p in self.paths.backups.iterdir())
        self.assertEqual(len([name for name in kept if name.endswith("-before-daily.sqlite3")]), daily.KEEP_BACKUPS)
        self.assertIn("eia-20261203T203136Z-before-schema-5.sqlite3", kept)

    def stop(self):
        raise OSError("stop after the backup")

    def summaries(self):
        with closing(sqlite3.connect(self.paths.archive)) as db:
            return db.execute("SELECT count(*) FROM document_summaries").fetchone()[0]

    def test_a_run_records_what_its_paid_calls_cost(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        record = self.run_daily()

        spend = record["spend"]
        self.assertEqual(spend["cap"], 1.0)
        self.assertEqual(spend["by_model"]["gpt-6-luna"],
                         {"calls": 1, "input_tokens": 1000, "output_tokens": 100, "dollars": SUMMARY_DOLLARS})
        embedding = spend["by_model"]["text-embedding-3-small"]
        self.assertGreater(embedding["input_tokens"], 0)
        self.assertAlmostEqual(embedding["dollars"], embedding["input_tokens"] * 0.02 / 1e6)
        self.assertAlmostEqual(spend["dollars"], SUMMARY_DOLLARS + embedding["dollars"])

    def test_a_run_that_would_pass_the_spend_cap_stops_paid_work_and_keeps_the_served_index(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        first = self.run_daily()
        self.collectors.articles.append(article(date(2026, 12, 15), "2", "Storage fell for a third week."))
        # Too little for one summary: its input plus the most it may write would pass the cap, so it is not sent.
        record = self.run_daily(date(2026, 12, 15), spend_cap=0.0001)

        self.assertEqual(record["status"], "capped")
        outcomes = {step["step"]: step["outcome"] for step in record["steps"]}
        self.assertEqual(outcomes["summarize"], "capped")
        self.assertTrue(all(outcomes[step] == "not run" for step in daily.STEPS[daily.STEPS.index("summarize") + 1:]))
        self.assertIn("cap", next(s["error"] for s in record["steps"] if s["step"] == "summarize"))
        self.assertEqual(record["spend"]["dollars"], 0)
        self.assertEqual(self.summaries(), 1)  # the first day's only
        self.assertEqual(bundle.status(self.paths.bundle_root)["current"], first["version"])
        saved = json.loads((self.paths.records / f"{record["version"]}.json").read_text())
        self.assertEqual(saved["status"], "capped")

    def test_embedding_past_the_cap_is_not_sent(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        record = self.run_daily(spend_cap=1e-9, summarize=dict)

        self.assertEqual(record["status"], "capped")
        self.assertEqual(next(s["outcome"] for s in record["steps"] if s["step"] == "embed"), "capped")
        self.assertNotIn("text-embedding-3-small", record["spend"]["by_model"])
        self.assertIsNone(bundle.status(self.paths.bundle_root)["current"])

    def test_earlier_runs_the_same_day_count_against_the_cap(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        first = self.run_daily()
        self.collectors.articles.append(article(TODAY, "2", "Storage fell for a third week."))
        # A summary may cost up to about $0.00077 (its input plus 1,500 output tokens), so $0.0009 has room for one
        # on its own but not on top of what the first run spent today (about $0.00015).
        second = self.run_daily(spend_cap=0.0009)
        next_day = self.run_daily(date(2026, 12, 15), spend_cap=0.0009)

        self.assertEqual(second["status"], "capped")
        self.assertEqual(second["spend"]["spent_earlier_today"], first["spend"]["dollars"])
        self.assertEqual(next_day["status"], "succeeded", next_day["steps"])
        self.assertEqual(next_day["spend"]["spent_earlier_today"], 0)

    def test_a_summary_call_that_fails_is_still_counted(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]

        def timed_out(**kwargs):
            raise TimeoutError("read timed out")

        steps = self.steps()
        steps.summary_client = SimpleNamespace(responses=SimpleNamespace(create=timed_out))
        with redirect_stdout(io.StringIO()):
            record = daily.run(steps)

        self.assertEqual(record["status"], "failed")
        summaries = record["spend"]["by_model"]["gpt-6-luna"]
        self.assertEqual((summaries["calls"], summaries["output_tokens"]), (1, 1500))  # the most it could have cost

    def test_a_summary_model_with_no_price_is_refused_rather_than_counted_as_free(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        with patch.dict("os.environ", {"SUMMARY_MODEL": "unpriced-model"}):
            record = self.run_daily()

        self.assertEqual(record["status"], "failed")
        self.assertIn("unpriced-model", next(s["error"] for s in record["steps"] if s["step"] == "summarize"))
        self.assertEqual(self.summaries(), 0)

    def test_a_second_run_cannot_start_while_one_holds_the_archive(self):
        with checkout.archive_lock(self.paths.archive):
            with self.assertRaises(checkout.Busy):
                self.run_daily()

    def test_while_the_mac_has_the_archive_checked_out_the_daily_run_waits_and_records_it(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        server = checkout.LocalServer(self.paths.archive)
        held = server.check_out("karims-mac", self.paths.archive.parent / "mac.sqlite3")
        waits = []

        def sleep(seconds):
            waits.append(seconds)
            self.assertEqual(self.collectors.windows, {})  # nothing collected while it is checked out
            if len(waits) == 2:
                server.check_in(self.paths.archive.parent / "mac.sqlite3", held)

        record = self.run_daily(sleep=sleep)

        self.assertEqual(record["status"], "succeeded")
        self.assertEqual(len(waits), 2)
        self.assertEqual(record["waited_for_checkout"]["holder"], "karims-mac")
        self.assertEqual(record["waited_for_checkout"]["seconds"], 2 * daily.WAIT_POLL_SECONDS)

    def test_a_run_that_finds_the_mac_checking_in_waits_rather_than_stopping(self):
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices are expected to rise.")]
        server = checkout.LocalServer(self.paths.archive)
        mac = self.paths.archive.parent / "mac.sqlite3"
        held = server.check_out("karims-mac", mac)
        checking_in = checkout.archive_lock(self.paths.archive)  # the writer lock, as check-in holds it
        checking_in.__enter__()

        def sleep(seconds):
            checking_in.__exit__(None, None, None)
            server.check_in(mac, held)

        record = self.run_daily(sleep=sleep)

        self.assertEqual(record["status"], "succeeded")
        self.assertEqual(record["waited_for_checkout"]["seconds"], daily.WAIT_POLL_SECONDS)

    def test_a_stale_checkout_stops_the_run_and_is_reported_not_broken(self):
        server = checkout.LocalServer(self.paths.archive)
        server.check_out("karims-mac", self.paths.archive.parent / "mac.sqlite3")
        lock = checkout.lock_path(self.paths.archive)
        held = json.loads(lock.read_text())
        held["checked_out_at"] = "2026-12-01T09:00:00+00:00"
        lock.write_text(json.dumps(held))

        record = self.run_daily()

        self.assertEqual(record["status"], "blocked")
        self.assertEqual(record["blocked_by"]["holder"], "karims-mac")
        self.assertTrue(record["blocked_by"]["stale"])
        self.assertEqual(record["steps"], [])
        self.assertEqual(self.collectors.windows, {})
        self.assertTrue(lock.is_file())  # left for Karim to release
        self.assertTrue((self.paths.records / f"{record['version']}.json").is_file())
        subject, body = report.alert(record)  # the real blocked record alerts, naming the holder
        self.assertIn("blocked", subject)
        self.assertIn("karims-mac", body)


SAMPLES = Path(__file__).parent / "fixtures" / "collectors"
COMMONS_FEED = "https://commonslibrary.parliament.uk/topic/economy-business/economy-economy/economic-policy/feed/"


class SavedPages:
    """The publishers' pages saved on 2026-12-14, by URL; any other URL fails, so nothing reaches the network.

    A Database download is served by series whatever dates it asks for, and the feed ends after its second page."""

    def __init__(self):
        self.requested = []

    def __call__(self, url):
        self.requested.append(url)
        if url.startswith(COMMONS_FEED):
            pages = {COMMONS_FEED: "economic-policy-feed.xml", f"{COMMONS_FEED}?paged=2": "economic-policy-feed-2.xml"}
            if url not in pages:
                raise HTTPError(url, 404, "Not Found", None, None)
            return (SAMPLES / "commons_library" / pages[url]).read_bytes()
        code = parse_qs(urlparse(url).query).get("SeriesCodes", [""])[0]
        if not url.startswith("https://www.bankofengland.co.uk/") or code not in boe_database.SERIES:
            raise AssertionError(f"No saved sample page for {url}")
        return (SAMPLES / "boe_database" / f"{code}.csv").read_bytes()


def two_page_report(text):
    from ctypes import c_ushort
    import pypdfium2 as pdfium

    # One page with native text and one blank page that would normally trigger OCR.
    output = io.BytesIO()
    with pdfium.PdfDocument.new() as doc:
        page = doc.new_page(640, 480)
        obj = pdfium.raw.FPDFPageObj_NewTextObj(doc, b"Helvetica", 12)
        pdfium.raw.FPDFText_SetText(obj, (c_ushort * (len(text) + 1))(*map(ord, text)))
        pdfium.raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 40, 240)
        pdfium.raw.FPDFPage_InsertObject(page, obj)
        page.gen_content()
        page.close()
        doc.new_page(640, 480).close()
        doc.save(output)
    return output.getvalue()


class AttachmentDailyTest(unittest.TestCase):
    api = DailyRunTest.api

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.paths = daily.Paths(root / "data/eia.sqlite3", root / "data/chroma", root / "served", root / "public")
        self.paths.archive.parent.mkdir()
        with closing(sqlite3.connect(self.paths.archive)) as db:
            prepare_database(db)

    def test_steo_publishes_native_text_and_workbooks_then_the_mac_can_add_tables(self):
        from hashlib import sha256
        from scripts.ingestion import pdf, pdf_tables
        from tests.test_forecast_files import edition
        from tests.test_pdf_tables import document as parsed_tables

        text = "We expect Henry Hub prices to rise as demand increases."
        report = two_page_report(text)
        files = {
            "outlook.php": b"""<table><tr><td>January 2026</td><td>01/13/2026</td>
                <td><a href="jan26.pdf">Report</a><a href="jan26_base.xlsx">Tables</a></td></tr></table>""",
            "jan26.pdf": report,
            "jan26_base.xlsx": edition("2026-01", "2025-12", [1., 2., 3., 4., 5.]),
        }
        self.enterContext(patch.object(ingestion_cli, "fetch", lambda url: files[url.split("/")[-1]]))
        self.enterContext(patch.object(pdf, "_ocr_page", side_effect=AssertionError("server attempted OCR")))
        rank = self.enterContext(patch("scripts.daily.forecasts.rerank_passages",
                                       side_effect=lambda q, texts, **kw: (list(texts), 1)))
        # A failed workbook download can leave the PDF for the next publisher's preparation pass.
        workbook = files.pop("jan26_base.xlsx")
        with self.assertRaisesRegex(KeyError, "jan26_base"):
            ingestion_cli.refresh("eia_steo", None, TODAY, self.paths.archive, server=True)
        with closing(sqlite3.connect(self.paths.archive)) as db:
            self.assertIsNone(db.execute("SELECT through_date FROM source_refresh_state WHERE source_id='eia_steo'").fetchone())
            ingestion_cli.prepare(db, self.paths.archive.parent, server=True)
        files["jan26_base.xlsx"] = workbook
        self.assertIn("eia_steo", daily.DAILY_SOURCES)
        steps = daily.Steps(self.paths, sources=("eia_steo",), today=TODAY, embedder=FixedVectors(),
                            summary_client=summary_client(), spend_cap=0.20,
                            sanity_searches=[{"publisher": "eia_steo", "query": "Henry Hub"}])
        with patch.object(ingestion_cli, "extract", side_effect=AssertionError("server attempted tables")):
            record = daily.run(steps)
        self.assertEqual(record["status"], "succeeded", [s for s in record["steps"] if s["outcome"] == "failed"])
        self.assertEqual(record["added"]["eia_steo"]["files"], 3)
        self.assertEqual(record["coverage"]["eia_steo"]["latest_release"], "2026-01-13")
        rank.assert_called_once()
        client = self.api()
        series = forecast_file(client, "NGHHUUS.json").json()["editions"][0]
        self.assertEqual(series["values"][0]["value"], 1.)
        self.assertEqual(series["passages"][0]["locator"], "PDF p. 1")
        self.assertIn(text, forecast_file(client, "report_2026_01.json").text)

        # Only SQLite travels to the Mac. The checkpoint has moved beyond the report's release date.
        mac = self.paths.archive.parent.parent / "mac" / "archive.sqlite3"
        mac.parent.mkdir()
        with closing(sqlite3.connect(self.paths.archive)) as db, closing(sqlite3.connect(mac)) as copy:
            db.backup(copy)
        del files["jan26.pdf"], files["jan26_base.xlsx"]
        def convert(stream, *, pages, ocr):
            self.assertEqual(stream.stream.getvalue(), report)
            return parsed_tables(pages[0])

        def page_text(archive):
            with closing(sqlite3.connect(archive)) as db:
                return db.execute("SELECT document_json->>'$.metadata.pdf_text_version', "
                                  "coalesce(document_json->'$.metadata.pdf_pages', document_json->'$.paragraphs') FROM snapshots WHERE url LIKE '%jan26.pdf' "
                                  "AND document_json->>'$.metadata.pdf_text_version' IS NOT NULL").fetchone()

        # The server kept the blank page's native text and marked the report for OCR, without preparing it again.
        version, pages = page_text(self.paths.archive)
        self.assertEqual(version, pdf.OCR_DEFERRED_VERSION)
        self.assertNotIn("Scanned", pages)
        with closing(sqlite3.connect(self.paths.archive)) as db:
            self.assertEqual(ingestion_cli.prepare(db, self.paths.archive.parent, server=True), 0)
        with patch.object(pdf, "parse_pdf", side_effect=convert) as extract, \
                patch.object(pdf, "_ocr_page", return_value="Scanned outlook table") as ocr:
            ingestion_cli.refresh("eia_steo", None, TODAY, mac)
            ingestion_cli.refresh("eia_steo", None, TODAY, mac)
        self.assertEqual([call.kwargs for call in extract.call_args_list],
                         [{"pages": (1, 1), "ocr": False}, {"pages": (2, 2), "ocr": True}])
        ocr.assert_called_once()
        version, pages = page_text(mac)
        self.assertEqual(version, pdf.PAGE_TEXT_VERSION)
        self.assertEqual(json.loads(pages)[1], "Scanned outlook table")
        with closing(sqlite3.connect(mac)) as db:
            self.assertEqual(pdf_tables.extracted_pages(db, sha256(report).hexdigest()), {1, 2})


    def test_the_mac_adds_ocr_text_without_changing_a_published_page(self):
        import shutil
        import tiktoken
        from scripts.indexing.embeddings import MODEL
        from scripts.indexing.export import export_corpus
        from scripts.ingestion import pdf
        from scripts.ingestion.storage import store_asset
        from scripts.retrieval.corpus import open_corpus

        # Like every STEO cover page: a little native text over a full-page image, so it needs OCR all the same.
        report = two_page_report("Short-Term Energy Outlook, November 2026")
        data = self.paths.archive.parent
        with closing(sqlite3.connect(self.paths.archive)) as db:
            store_asset(db, data, "eia_steo", "report", "https://www.eia.gov/outlooks/steo/archives/nov26.pdf", report,
                        Path("eia_steo/2026-11"), "nov26.pdf", {"edition": "2026-11", "released_on": "2026-11-10"})
            with patch.object(pdf, "_needs_ocr", return_value=True), \
                    patch.object(pdf, "_ocr_page", side_effect=AssertionError("server attempted OCR")):
                ingestion_cli.prepare(db, data, server=True)
        encoding = tiktoken.encoding_for_model(MODEL)

        def texts(archive):
            corpus = archive.with_name(archive.stem + "-corpus.sqlite3")
            export_corpus(archive, corpus, encoding)
            with closing(open_corpus(corpus)) as db:
                return dict(db.execute("SELECT id, text FROM passages"))

        served = texts(self.paths.archive)
        self.assertTrue(any("November 2026" in text for text in served.values()))
        # Only SQLite travels to the Mac, which may OCR.
        mac = data.parent / "mac" / "eia.sqlite3"
        mac.parent.mkdir()
        shutil.copyfile(self.paths.archive, mac)
        with closing(sqlite3.connect(mac)) as db, patch.object(pdf, "_needs_ocr", return_value=True), \
                patch.object(pdf, "_ocr_page", return_value="Table 1. U.S. Energy Markets Summary"):
            self.assertEqual(ingestion_cli.prepare(db, mac.parent), 1)
        checked = texts(mac)
        # The nightly check refuses an index in which a served passage changed its text.
        self.assertEqual({key: checked.get(key) for key in served}, served)
        self.assertTrue(any("U.S. Energy Markets Summary" in text for text in checked.values()))

    def test_ofgem_publishes_an_announcement_press_release_and_rate_files_then_defers_tables(self):
        from openpyxl import Workbook
        from scripts.ingestion import pdf
        from scripts.retrieval.corpus import SearchFilters
        from tests.test_pdf_tables import document as parsed_tables

        listing = "energy-price-cap-default-tariff-levels"
        quarter = "changes-energy-price-cap-between-1-january-and-31-march-2027"
        report = two_page_report("The energy price cap includes electricity standing charges.")
        book = Workbook()
        book.active.append(["Standing charge", 42])
        stream = io.BytesIO()
        book.save(stream)
        article = b"""<main><h1>Energy price cap</h1><time datetime="2026-11-25"></time>
            <div class="c-wysiwyg"><p>New rates apply from January.</p></div></main>"""
        files = {
            listing: b"""<section><h2>1 January to 31 March 2027</h2>
                <a href="/cap.pdf">Summary of changes to energy price cap</a>
                <a href="/rates.xlsx">Energy price cap levels: Pre-levelised rates model</a></section>""",
            quarter: article,
            "sitemap.xml": b"<urlset><url><loc>https://www.ofgem.gov.uk/press-release/energy-price-cap</loc></url></urlset>",
            "energy-price-cap": article, "cap.pdf": report, "rates.xlsx": stream.getvalue(),
        }
        self.enterContext(patch.object(ingestion_cli, "fetch", lambda url: files[url.split("/")[-1]]))
        self.enterContext(patch.object(pdf, "_ocr_page", side_effect=AssertionError("server attempted OCR")))
        self.assertIn("ofgem", daily.DAILY_SOURCES)

        def collect(day=TODAY):
            steps = daily.Steps(self.paths, sources=("ofgem",), today=day, embedder=FixedVectors(),
                                summary_client=summary_client(), spend_cap=0.20,
                                sanity_searches=[{"publisher": "ofgem", "query": "energy price cap"}])
            with patch.object(ingestion_cli, "extract", side_effect=AssertionError("server attempted tables")):
                return daily.run(steps)

        first = collect(date(2026, 11, 25))
        self.assertEqual(first["status"], "succeeded", first["steps"])
        self.assertEqual(first["added"]["ofgem"]["documents"], 2)
        self.assertEqual(first["added"]["ofgem"]["files"], 2)
        self.assertEqual(first["coverage"]["ofgem"]["latest_release"], "2026-11-25")
        with closing(sqlite3.connect(bundle.served(self.paths.bundle_root).corpus)) as db:
            text = " ".join(row[0] for row in db.execute("SELECT text FROM passages"))
            self.assertIn("electricity standing charges", text)
            self.assertIn("Standing charge", text)

        # A later link under the same announcement must survive a failed download and retry.
        # The following run revisits the checkpoint date. A new file is not evidence from the previous day.
        files[listing] = files[listing].replace(b"</section>", b'<a href="/late.xlsx">Final levelised cap rates model (Annex 9)</a></section>')
        files["late.xlsx"] = stream.getvalue()
        overlap = collect(date(2026, 11, 26))
        self.assertEqual(overlap["status"], "succeeded", overlap["steps"])
        # Only the new file's passage is written to the public collection, not the ones already there.
        public = next(step["detail"] for step in overlap["steps"] if step["step"] == "public_index")
        self.assertEqual((public["vectors_written"], public["metadata_updated"]), (1, 0))
        with closing(sqlite3.connect(self.paths.archive)) as db:
            self.assertIsNone(db.execute("SELECT published_on FROM document_metadata "
                                         "WHERE canonical_url LIKE '%late.xlsx'").fetchone()[0])
        del files["sitemap.xml"]
        files[listing] = files[listing].replace(b"</section>", b'<a href="/extra.pdf">Summary of changes to energy price cap (revised)</a></section>')
        bounded = ingestion_cli.refresh("ofgem", TODAY, TODAY, self.paths.archive, server=True)
        self.assertEqual(bounded.files, 0)
        files["extra.pdf"] = b"invalid"
        self.assertEqual(collect()["status"], "failed")
        self.assertEqual(bundle.status(self.paths.bundle_root)["current"], overlap["version"])
        files["extra.pdf"] = two_page_report("Updated gas rates for this quarter.")
        book.active["B1"] = 43
        updated = io.BytesIO()
        book.save(updated)
        files["rates.xlsx"] = updated.getvalue()
        second = collect()
        self.assertEqual(second["status"], "succeeded", second["steps"])
        self.assertEqual(second["added"]["ofgem"]["files"], 2)
        # Even if the public listing drops its links the Mac still holds each PDF in SQLite.
        files[listing] = b"<section><h2>1 January to 31 March 2027</h2></section>"
        del files["extra.pdf"], files["cap.pdf"], files["rates.xlsx"], files["late.xlsx"]
        mac = self.paths.archive.parent.parent / "mac" / "archive.sqlite3"
        mac.parent.mkdir()
        with closing(sqlite3.connect(self.paths.archive)) as db, closing(sqlite3.connect(mac)) as copy:
            self.assertEqual(db.execute("SELECT count(*) FROM pdf_table_pages").fetchone()[0], 0)
            versions = db.execute("SELECT published_on FROM document_metadata WHERE canonical_url LIKE '%/rates.xlsx' "
                                  "ORDER BY snapshot_id").fetchall()
            self.assertEqual(versions, [("2026-11-25",), (None,)])
            extra, published = db.execute(
                "SELECT snapshot_id, published_on FROM document_metadata WHERE canonical_url LIKE '%extra.pdf'").fetchone()
            self.assertIsNone(published)
            self.assertEqual(db.execute("SELECT metadata_json->>'$.announced_on' FROM source_assets "
                                        "WHERE url LIKE '%extra.pdf'").fetchone()[0], "2026-11-25")
            db.backup(copy)
        with closing(sqlite3.connect(bundle.served(self.paths.bundle_root).corpus)) as db:
            self.assertIn(extra, SearchFilters("ofgem").snapshot_ids(db))
            self.assertNotIn(extra, SearchFilters("ofgem", published_through="2026-11-25").snapshot_ids(db))
        # The Mac reads the blank pages the server left without OCR, once each, then their tables.
        with patch.object(pdf, "parse_pdf", side_effect=lambda stream, pages, ocr: parsed_tables(pages[0])) as parse, \
                patch.object(pdf, "_ocr_page", return_value="Scanned rates") as ocr:
            ingestion_cli.refresh("ofgem", None, TODAY, mac)
            ingestion_cli.refresh("ofgem", None, TODAY, mac)
        self.assertEqual(parse.call_count, 4)  # one native and one OCR page per report, once each
        self.assertEqual(ocr.call_count, 2)

    def test_ofgem_rereads_only_recent_announcements_files_but_still_finds_new_links_on_older_ones(self):
        from openpyxl import Workbook

        listing = "energy-price-cap-default-tariff-levels"
        book = Workbook()
        book.active.append(["Standing charge", 42])
        stream = io.BytesIO()
        book.save(stream)
        page = """<main><h1>Energy price cap</h1><time datetime="{}"></time>
            <div class="c-wysiwyg"><p>New rates.</p></div></main>"""
        files = {
            listing: b"""<section><h2>1 October to 31 December 2026</h2>
                    <a href="/old.xlsx">Energy price cap levels: rates model</a></section>
                <section><h2>1 January to 31 March 2027</h2>
                    <a href="/new.xlsx">Energy price cap levels: rates model</a></section>""",
            "changes-energy-price-cap-between-1-october-and-31-december-2026": page.format("2026-08-27").encode(),
            "changes-energy-price-cap-between-1-january-and-31-march-2027": page.format("2026-11-25").encode(),
            "sitemap.xml": b"<urlset></urlset>", "old.xlsx": stream.getvalue(), "new.xlsx": stream.getvalue(),
        }
        read = []

        def fetch(url):
            read.append(url.split("/")[-1])
            return files[url.split("/")[-1]]

        self.enterContext(patch.object(ingestion_cli, "fetch", fetch))
        ingestion_cli.refresh("ofgem", date(2026, 8, 1), TODAY, self.paths.archive, server=True)
        self.assertIn("old.xlsx", read)
        read.clear()
        files[listing] = files[listing].replace(b'rates model</a></section>',
                                                b'rates model</a><a href="/late.xlsx">Final levelised cap rates model (Annex 9)</a></section>', 1)
        files["late.xlsx"] = stream.getvalue()
        with closing(sqlite3.connect(self.paths.archive)) as db, db:
            db.execute("INSERT INTO source_refresh_state VALUES ('ofgem', ?) ON CONFLICT(source_id) "
                       "DO UPDATE SET through_date=excluded.through_date", (TODAY.isoformat(),))
        ingestion_cli.refresh("ofgem", None, date(2026, 12, 20), self.paths.archive, server=True)
        # Three months after its announcement a saved file is not downloaded again; a new link still is, and the
        # recent announcement's files are reread in case one was replaced at its URL.
        self.assertNotIn("old.xlsx", read)
        self.assertIn("late.xlsx", read)
        self.assertIn("new.xlsx", read)

    def test_ofgem_downloads_the_cap_files_and_never_the_calculation_workbooks(self):
        from openpyxl import Workbook

        stream = io.BytesIO()
        book = Workbook()
        book.active.append(["Standing charge", 42])
        book.save(stream)
        # Link texts as Ofgem wrote them in 2025 and 2026.
        wanted = {"levels.xlsx": "Energy price cap levels: pre-levelised rates model [XLSX, 4.81MB]",
                  "annex-9.xlsx": "Final levelised cap rates model (Annex 9): 1 January to 31 March 2027 [XLSX, 1.39MB]",
                  "levels.pdf": "Energy price cap levels: 1 January to 31 March 2027 [PDF, 145.64KB]",
                  "summary.pdf": "Summary of changes to energy price cap 1 January to 31 March 2027 [PDF, 149.81KB]"}
        unwanted = {"losses.xlsx": "Supplementary workbook to annex 2, 3 and 4: demand and losses [XLSX, 50.57MB]",
                    "annex-2.xlsx": "Wholesale cost allowance methodology (Annex 2) [XLSX, 9.98MB]",
                    "annex-3.xlsx": "Network cost allowance methodology electricity (Annex 3) [XLSX, 15.26MB]",
                    "reconciliation.xlsx": "Monthly adjusted reconciliation rates: October 2026 [XLSX, 53.02KB]",
                    "levelisation.xlsx": "Levelisation Rates by payment type, fuel type and region: November 2026",
                    "smncc.pdf": "Annual update of non-pass through smart meter net cost change (SMNCC) allowances"}
        links = "".join(f'<a href="/{name}">{label}</a>' for name, label in {**unwanted, **wanted}.items())
        report = two_page_report("The energy price cap includes electricity standing charges.")
        files = {
            "energy-price-cap-default-tariff-levels":
                f"<section><h2>1 January to 31 March 2027</h2>{links}</section>".encode(),
            "changes-energy-price-cap-between-1-january-and-31-march-2027":
                b"""<main><h1>Energy price cap</h1><time datetime="2026-11-25"></time>
                <div class="c-wysiwyg"><p>New rates.</p></div></main>""",
            "sitemap.xml": b"<urlset></urlset>",
            **{name: report if name.endswith(".pdf") else stream.getvalue() for name in wanted},
        }
        # An unwanted file is missing here, so downloading one would fail the run.
        self.enterContext(patch.object(ingestion_cli, "fetch", lambda url: files[url.split("/")[-1]]))
        ingestion_cli.refresh("ofgem", date(2026, 11, 1), TODAY, self.paths.archive, server=True)
        with closing(sqlite3.connect(self.paths.archive)) as db:
            saved = {url.split("/")[-1] for url, in db.execute("SELECT url FROM source_assets WHERE source_id='ofgem'")}
        self.assertEqual(saved, set(wanted))


class NewDailySourcesTest(unittest.TestCase):
    """The Bank of England Database and the Commons Library run with their real collectors on saved pages, through
    the server's licence gate, from no checkpoint and then from the one the first run leaves."""

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive = root / "data" / "eia.sqlite3"
        archive.parent.mkdir()
        with closing(sqlite3.connect(archive)) as db:
            prepare_database(db)
        self.paths = daily.Paths(archive, root / "data" / "chroma", root / "served", root / "public")
        for fake in Collectors(sources=("eia_news", "eia_steo", "ofgem", "ons", "bls", "fed", "eia_api", "desnz",
                                         "eia_gas_storage", "eia_petroleum", "clew", "hmt_forecasts", "bea",
                                         "world_bank", "ecb_spf")).patches():
            self.enterContext(fake)
        self.pages = SavedPages()
        self.enterContext(patch.object(ingestion_cli, "fetch", self.pages))
        self.enterContext(patch.object(ingestion_cli, "paced", lambda read, seconds: read))

    def run_daily(self, day):
        steps = daily.Steps(self.paths, today=day, embedder=FixedVectors(), summary_client=summary_client(SUMMARY_USAGE),
                            spend_cap=1.0)  # the fixed sanity searches, one of them per new source
        with redirect_stdout(io.StringIO()):
            return daily.run(steps)

    def test_the_daily_run_collects_both_new_sources_and_serves_them(self):
        self.assertIn("boe_database", daily.DAILY_SOURCES)
        self.assertIn("commons_library", daily.DAILY_SOURCES)
        first = self.run_daily(TODAY)

        self.assertEqual(first["status"], "succeeded", first["steps"])
        # No checkpoint: from the registry's coverage start, one download per series and the feed back to it.
        start = boe_database.series_url("IUDBEDR", date(2025, 1, 1), TODAY)
        self.assertIn(start, self.pages.requested)
        self.assertIn(f"{COMMONS_FEED}?paged=3", self.pages.requested)
        self.assertEqual(first["added"]["boe_database"]["documents"], 14)  # 7 series, 2025 and 2026
        self.assertGreater(first["added"]["commons_library"]["documents"], 0)
        with closing(sqlite3.connect(self.paths.archive)) as db:
            checkpoints = dict(db.execute("SELECT source_id, through_date FROM source_refresh_state"))
        self.assertEqual(checkpoints["boe_database"], TODAY.isoformat())
        self.assertEqual(checkpoints["commons_library"], TODAY.isoformat())
        with closing(sqlite3.connect(bundle.served(self.paths.bundle_root).corpus)) as db:
            served = {row[0] for row in db.execute("SELECT DISTINCT source_id FROM releases")}
        self.assertLessEqual({"boe_database", "commons_library"}, served)
        self.assertEqual(first["coverage"]["commons_library"]["latest_release"], "2026-12-10")

        # The next day resumes from the checkpoint: this year's downloads again, one feed page, nothing new.
        self.pages.requested.clear()
        second = self.run_daily(date(2026, 12, 15))
        self.assertEqual(second["status"], "succeeded", second["steps"])
        self.assertIn(boe_database.series_url("IUDBEDR", date(2026, 1, 1), date(2026, 12, 15)), self.pages.requested)
        self.assertEqual([url for url in self.pages.requested if url.startswith(COMMONS_FEED)], [COMMONS_FEED])
        self.assertEqual(second["added"]["boe_database"]["documents"], 0)
        self.assertEqual(second["added"]["commons_library"]["documents"], 0)


class DailyCommandTest(unittest.TestCase):
    """The cap is a setting with no default: the command will not start a run without it."""

    def run_command(self, environment):
        archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "eia.sqlite3"
        archive.write_bytes(b"")
        self.enterContext(patch.dict("os.environ", environment))
        self.enterContext(patch.object(cli, "load_dotenv"))
        started = self.enterContext(patch.object(cli, "run"))
        with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as exit:
            cli.main(["--bundle-root", str(archive.parent / "served"), "--db", str(archive)])
        return exit.exception.code, errors.getvalue(), started

    def test_no_cap_set_refuses_to_run(self):
        code, errors, started = self.run_command({"OPENAI_API_KEY": "test"})
        self.assertEqual(code, 2)
        self.assertIn(cli.CAP_SETTING, errors)
        started.assert_not_called()

    def test_a_capped_run_exits_with_its_own_status(self):
        record = {"version": "daily-1", "status": "capped",
                  "steps": [{"step": "embed", "outcome": "capped", "error": "Ingestion's daily spend cap ..."}]}
        archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "eia.sqlite3"
        archive.write_bytes(b"")
        self.enterContext(patch.dict("os.environ", {"OPENAI_API_KEY": "test", cli.CAP_SETTING: "0.20",
                                                    cli.EVENT_STORE_SETTING: str(archive.parent / "events.sqlite3")}))
        self.enterContext(patch.object(cli, "load_dotenv"))
        self.enterContext(patch.object(cli, "Steps"))
        started = self.enterContext(patch.object(cli, "run", return_value=record))
        with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as exit:
            cli.main(["--bundle-root", str(archive.parent / "served"), "--db", str(archive)],
                     sender=SimpleNamespace(send=lambda subject, body: None))
        self.assertEqual(exit.exception.code, 3)
        self.assertIn("capped at embed", errors.getvalue())
        self.assertEqual(cli.Steps.call_args.kwargs["spend_cap"], 0.20)
        started.assert_called_once()

    def test_explanations_are_prepared_only_when_their_setting_is_on(self):
        for value, expected in ((None, False), ("off", False), ("yes", False), ("on", True), (" ON ", True)):
            with self.subTest(value=value):
                archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "eia.sqlite3"
                archive.write_bytes(b"")
                environment = {"OPENAI_API_KEY": "test", cli.CAP_SETTING: "0.20",
                               cli.EVENT_STORE_SETTING: str(archive.parent / "events.sqlite3")}
                if value is not None:
                    environment[cli.EXPLANATIONS_SETTING] = value
                with patch.dict("os.environ", environment), patch.object(cli, "load_dotenv"), \
                        patch.object(cli, "Steps") as steps, \
                        patch.object(cli, "run", return_value={"version": "daily-1", "status": "succeeded",
                                                                "steps": []}), \
                        redirect_stdout(io.StringIO()):
                    cli.main(["--bundle-root", str(archive.parent / "served"), "--db", str(archive)],
                             sender=SimpleNamespace(send=lambda subject, body: None))
                self.assertEqual(steps.call_args.kwargs["explanations"], expected)

    def test_briefing_trials_are_on_only_from_the_day_their_setting_gives(self):
        for value, expected in ((None, None), ("off", None), ("on", None), ("2026-12-27", date(2026, 12, 27))):
            with self.subTest(value=value):
                archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "eia.sqlite3"
                archive.write_bytes(b"")
                environment = {"OPENAI_API_KEY": "test", cli.CAP_SETTING: "0.20",
                               cli.EVENT_STORE_SETTING: str(archive.parent / "events.sqlite3")}
                if value is not None:
                    environment["RAG_DAILY_BRIEFING_TRIALS"] = value
                with patch.dict("os.environ", environment), patch.object(cli, "load_dotenv"), \
                        patch.object(cli, "Steps") as steps, \
                        patch.object(cli, "run", return_value={"version": "daily-1", "status": "succeeded",
                                                                "steps": []}), \
                        redirect_stdout(io.StringIO()):
                    cli.main(["--bundle-root", str(archive.parent / "served"), "--db", str(archive)],
                             sender=SimpleNamespace(send=lambda subject, body: None))
                self.assertEqual(steps.call_args.kwargs["briefing_since"], expected)

    def test_a_cap_that_is_not_a_positive_amount_refuses_to_run(self):
        for value in ("", "unlimited", "-1", "0", "nan", "inf"):
            with self.subTest(value=value):
                code, errors, started = self.run_command({"OPENAI_API_KEY": "test", cli.CAP_SETTING: value})
                self.assertIn(cli.CAP_SETTING, errors)
                self.assertEqual(code, 2)
                started.assert_not_called()


if __name__ == "__main__":
    unittest.main()
