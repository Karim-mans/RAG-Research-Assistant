"""Investigating a forecast change through the API, offline: run_question is replaced by a fake that records what it
was given, and the forecast values come from tiny workbooks saved in the served archive."""

from contextlib import closing
from dataclasses import asdict, replace
from datetime import date
from functools import partial
import json
import os
import shutil
import sqlite3
import unittest
from unittest.mock import patch

from api.app import CAPPED
from api.events import EventStore
from api.store import RunStore
from api.limits import DAILY_QUESTIONS, INVESTIGATIONS_PER_MINUTE
from scripts.deploy.bundle import served, switch as switch_bundle
from scripts.deploy.publish import publish
from scripts.forecasts import build_forecast_values
from scripts.forecasts.changes import changes
from scripts.forecasts.files import series_changes
from scripts.forecasts.outcomes import outcomes
from scripts.forecasts.steo import one_per_edition, registered_workbooks
from scripts.forecasts.investigation import Change, prepare
from scripts.ingestion.storage import prepare_database
from scripts.rag_assistant.research_agent.utils.figures import CheckedFigure
from scripts.sources.permissions import permissions, switch
from tests.test_api import ApiCase, FakeAssistant, cited_run, citation_failure_run, forecast_file, in_scope
from tests.test_withheld_text import registry_with_another_publishers_series
import tests.test_forecast_changes as changes_fixtures
import tests.test_forecast_values as fixtures

REVISION = {"series_id": "NGHHUUS", "target_period": "2026-04", "kind": "revision",
            "from_edition": "2026-03", "to_edition": "2026-04"}
# The March edition forecast March 2026; the May edition is the first (and latest) to record it as history.
ERROR = {"series_id": "NGHHUUS", "target_period": "2026-03", "kind": "forecast_error",
         "from_edition": "2026-03", "to_edition": "2026-05"}


class Archive:
    """The served archive with three STEO editions saved and the forecast values table built from them, and the
    bundle's Explorer files written from it, as a successful nightly run serves them."""

    save = fixtures.ForecastValuesTests.save
    edition = changes_fixtures.ForecastChangesTests.edition

    def __init__(self, settings):
        self.path, self.snapshots = settings["archive"], 0
        self.forecasts = served(settings["bundle_root"]).chroma_dir.parent / "forecasts"
        with self.open():
            prepare_database(self.db)
            self.edition("2026-03", "2026-03-10", "2026-01", NGHHUUS=[3.0, 3.5, 4.0, 4.5])
            self.edition("2026-04", "2026-04-07", "2026-02", NGHHUUS=[3.25, 3.0, 4.0, 5.0])
            self.edition("2026-05", "2026-05-06", "2026-03", NGHHUUS=[3.25, 3.0, 3.75, 5.25])
            build_forecast_values(self.db)
        self.publish()

    def publish(self):
        """Write the Explorer files' editions, changes and errors from the archive into the served bundle, as the
        nightly build would (only the keys an investigation is checked against: these small editions are not
        complete enough for the full files' accuracy checks)."""
        shutil.rmtree(self.forecasts, ignore_errors=True)
        self.forecasts.mkdir(parents=True)
        with self.open():
            served_files(self.db, self.forecasts)

    def open(self):
        self.db = sqlite3.connect(self.path)
        return closing(self.db)

    def reissue_march_after_april(self):
        """EIA re-issues the March edition on 20 April, after the April edition came out."""
        with self.open():
            self.edition("2026-03", "2026-04-20", "2026-01", NGHHUUS=[3.0, 3.5, 4.0, 4.75])
            build_forecast_values(self.db)
        self.publish()


def served_files(db, folder):
    """The index and Henry Hub's series file, with the builder's own change rule (scripts.forecasts.files)."""
    workbooks = one_per_edition(registered_workbooks(db))
    values = db.execute("SELECT edition, target_period, value, kind, cell FROM forecast_values "
                        "WHERE series_id = 'NGHHUUS' ORDER BY edition, target_period").fetchall()
    known = {(o["target_period"]): o for o in outcomes(db) if o["series_id"] == "NGHHUUS"}
    data = {
        "editions": [{"edition": w["edition"], "released_on": w["released_on"], "file_name": w["file_name"],
                      "sheet": "2tab", "values": [{"period": period, "value": value, "cell": cell}
                                                  for edition, period, value, _, cell in values
                                                  if edition == w["edition"]]} for w in workbooks],
        "changes": series_changes([c for c in changes(db) if c["series_id"] == "NGHHUUS"]),
        "errors": [{"edition": edition, "period": period,
                    "latest": {"edition": known[period]["latest"]["edition"]},
                    "first_reported": {"edition": known[period]["first_reported"]["edition"]}}
                   for edition, period, _, kind, _ in values if kind == "forecast" and period in known],
    }
    (folder / "index.json").write_text(json.dumps({"series": [{"id": "NGHHUUS", "file": "NGHHUUS.json"}]}))
    (folder / "NGHHUUS.json").write_text(json.dumps(data))


def investigated(run, cutoff):
    """A cited answer as an investigation saves it: in scope, with its cutoff."""
    return replace(in_scope(run), cutoff=cutoff, as_of=cutoff)


class InvestigateTests(ApiCase):
    def setUp(self):
        super().setUp()
        self.settings = self.public()
        self.archive = Archive(self.settings)

    def investigate(self, client, change):
        response = client.post("/api/investigations", json=change)
        self.assertIn(response.status_code, (200, 202), response.text)
        return response.json()

    def test_a_revision_runs_with_the_newer_editions_release_date_as_cutoff_and_both_cells_as_figures(self):
        assistant = FakeAssistant(investigated(cited_run(), "2026-04-07"))
        client = self.client(assistant, **self.settings)
        started = self.investigate(client, REVISION)
        self.assertFalse(started["reused"])
        self.finished(client, started["id"])
        [(question, options)] = assistant.calls
        self.assertEqual((options["filters"].published_through, str(options["as_of"])), ("2026-04-07", "2026-04-07"))
        self.assertEqual([(f.edition, f.released_on, f.target_period, f.value, f.kind, f.cell)
                          for f in options["figures"]],
                         [("2026-03", "2026-03-10", "2026-04", 4.5, "forecast", "F8"),
                          ("2026-04", "2026-04-07", "2026-04", 5.0, "forecast", "F8")])
        self.assertTrue(all(isinstance(f, CheckedFigure) for f in options["figures"]))
        # The prepared question names the change and its cutoff.
        for words in ("Henry Hub", "April 2026", "March 2026", "4.5", "5.0", "7 April 2026"):
            self.assertIn(words, question)

    def test_a_series_switched_off_takes_its_investigations_and_their_answers_with_it_without_a_restart(self):
        root = self.settings["bundle_root"]
        answer = replace(investigated(cited_run(), "2026-04-07"), figures=[{"series_id": "NGHHUUS", "value": 4.5}])
        client = self.client(FakeAssistant(answer), **self.settings)
        ask_id = self.investigate(client, REVISION)["id"]
        self.finished(client, ask_id)
        ref = client.get(f"/api/answers/{ask_id}").json()["claims"][0]["citations"][0]["ref"]
        pages = [f"/api/answers/{ask_id}", f"/api/runs/{ask_id}", f"/api/runs/{ask_id}/events",
                 f"/api/runs/{ask_id}/citations/{ref}"]
        self.assertEqual([client.get(page).status_code for page in pages], [200] * 4)
        self.assertEqual(len(client.get("/api/answers").json()["answers"]), 1)
        switch(root, ["NGHHUUS"], off=True)
        self.assertEqual([client.get(page).status_code for page in pages], [404] * 4)
        self.assertEqual(client.get("/api/answers").json()["answers"], [])
        self.assertEqual(client.post(f"/api/runs/{ask_id}/feedback", json={"reason": "Wrong month."}).status_code, 404)
        self.assert_paused(client)
        switch(root, ["NGHHUUS"], off=False)
        self.assertEqual([client.get(page).status_code for page in pages], [200] * 4)

    def assert_paused(self, client):
        for address in ("/api/investigations", "/api/investigations/saved"):
            refused = client.post(address, json=REVISION)
            self.assertEqual((refused.status_code, refused.json()["status"]), (404, "paused"))
            self.assertIn("not shown", refused.json()["message"])
        button = client.get("/api/investigations").json()
        self.assertFalse(button["available"])
        self.assertIn("paused", button["message"])

    def test_any_series_off_pauses_every_investigation_and_a_saved_one_is_reused_once_it_is_on(self):
        assistant = FakeAssistant(investigated(cited_run(), "2026-04-07"))
        client = self.client(assistant, **self.settings)
        before = client.get("/api/investigations").json()
        self.assertEqual(before, {"available": True})
        ask_id = self.investigate(client, REVISION)["id"]
        self.finished(client, ask_id)
        switch(self.settings["bundle_root"], ["BREPUUS"], off=True)
        self.assert_paused(client)
        self.assertEqual(len(assistant.calls), 1)
        switch(self.settings["bundle_root"], ["BREPUUS"], off=False)
        self.assertEqual(client.get("/api/investigations").json(), before)
        self.assertEqual(self.investigate(client, REVISION), {"id": ask_id, "reused": True})

    def test_another_publishers_series_pauses_no_investigation_whether_it_is_on_or_off(self):
        registry = registry_with_another_publishers_series(self.folder)
        with patch("api.app.permissions", partial(permissions, registry=registry)):
            client = self.client(FakeAssistant(), **self.settings)
            for off in (False, True):
                switch(self.settings["bundle_root"], ["UK_FORECAST"], off=off, registry=registry)
                self.assertEqual(client.get("/api/investigations").json(), {"available": True})
                self.assertIsNone(client.get("/api/notice").json()["message"])
            switch(self.settings["bundle_root"], ["BREPUUS"], off=True, registry=registry)
            self.assert_paused(client)

    def test_an_answer_that_could_not_read_eias_reports_is_not_reused(self):
        run = investigated(cited_run(), "2026-04-07")
        assistant = FakeAssistant(replace(run, withheld=["eia_news", "eia_steo"]), replace(run, run_id="run-after"))
        client = self.client(assistant, **self.settings)
        self.finished(client, self.investigate(client, REVISION)["id"])
        again = self.investigate(client, REVISION)
        self.assertFalse(again["reused"])
        self.stream(client, again["id"])  # to its end, so the test's folder is not removed under the run

    def test_a_forecast_error_runs_with_the_outcome_editions_release_date_as_cutoff(self):
        assistant = FakeAssistant(investigated(cited_run(), "2026-05-06"))
        client = self.client(assistant, **self.settings)
        self.finished(client, self.investigate(client, ERROR)["id"])
        [(question, options)] = assistant.calls
        self.assertEqual((options["filters"].published_through, str(options["as_of"])), ("2026-05-06", "2026-05-06"))
        self.assertEqual([(f.edition, f.value, f.kind) for f in options["figures"]],
                         [("2026-03", 4.0, "forecast"), ("2026-05", 3.75, "history")])
        self.assertIn("6 May 2026", question)

    def test_the_answer_states_its_cutoff_the_figures_with_their_cells_and_each_claims_label(self):
        figure = {"series_id": "NGHHUUS", "name": "Henry Hub natural gas spot price", "unit": "dollars per million Btu",
                  "edition": "2026-04", "released_on": "2026-04-07", "target_period": "2026-04", "value": 5.0,
                  "kind": "forecast", "snapshot_id": 102, "file_name": "apr26_base.xlsx", "sheet": "2tab",
                  "cell": "F8", "url": "https://www.eia.gov/outlooks/steo/archives/apr26_base.xlsx"}
        run = investigated(cited_run(), "2026-04-07")
        claims = [{**claim, "label": "Cites other sources"} for claim in run.cited["claims"]]
        run = replace(run, figures=[figure], cited={**run.cited, "claims": claims})
        client = self.client(FakeAssistant(run), **self.settings)
        answer = self.finished(client, self.investigate(client, REVISION)["id"]).json()["answer"]
        self.assertEqual(answer["cutoff"], "2026-04-07")
        self.assertEqual(answer["figures"], [{
            "name": "Henry Hub natural gas spot price", "unit": "dollars per million Btu", "edition": "2026-04",
            "released_on": "2026-04-07", "target_period": "2026-04", "value": 5.0, "kind": "forecast",
            "file_name": "apr26_base.xlsx", "sheet": "2tab", "cell": "F8", "series_id": "NGHHUUS",
            "url": "https://www.eia.gov/outlooks/steo/archives/apr26_base.xlsx"}])
        self.assertEqual([claim["label"] for claim in answer["claims"]], ["Cites other sources"])
        # An ordinary question's answer has no cutoff, figures or labels.
        other = self.client(FakeAssistant(cited_run()))
        plain = self.finished(other, self.ask(other)).json()["answer"]
        self.assertEqual((plain["cutoff"], plain["figures"]), (None, []))
        self.assertNotIn("label", plain["claims"][0])

    def test_an_investigation_is_titled_by_its_change_and_a_follow_up_by_what_the_visitor_typed(self):
        prepared = saved_investigation(self.settings, REVISION)
        follow_up = saved_investigation(self.settings, REVISION, "Did storage matter?")
        error = saved_investigation(self.settings, ERROR)
        store = RunStore(self.folder / "runs.sqlite3")
        for ask_id, run in (("prepared", prepared), ("follow", follow_up), ("error", error), ("plain", in_scope(cited_run()))):
            store.start(ask_id, run.question)
            store.finish(ask_id, run)
        change = "Why did the April 2026 Henry Hub forecast change between the March and April 2026 outlooks?"
        expected = {"prepared": (change, None), "follow": ("Did storage matter?", change),
                    "error": ("Why did March 2026 Henry Hub differ from the March 2026 forecast?", None),
                    "plain": ("How did US gas stocks change?", None)}
        client = self.client(FakeAssistant(), **self.settings)
        for ask_id, titles in expected.items():
            answer = client.get(f"/api/answers/{ask_id}").json()
            self.assertEqual((answer["title"], answer["follow_up_to"]), titles)
        # The full question the assistant was asked is still given.
        self.assertEqual(client.get("/api/answers/prepared").json()["question"], prepared.question)
        listed = client.get("/api/answers").json()["answers"]
        self.assertEqual({a["id"]: (a["title"], a["follow_up_to"]) for a in listed}, expected)

    def test_a_saved_explanation_is_found_without_starting_a_run(self):
        path = "/api/investigations/saved"
        assistant = FakeAssistant(investigated(cited_run(), "2026-04-07"))
        client = self.client(assistant, **self.settings)
        body = {**REVISION, "expected_cutoff": "2026-04-07", "expected_cells": displayed(self.settings, REVISION)}
        missing = client.post(path, json=body)
        self.assertEqual((missing.status_code, missing.json()), (200, {"id": None}))
        self.assertEqual(assistant.calls, [])
        first = self.investigate(client, REVISION)["id"]
        self.finished(client, first)
        # Looking does not use up the requests that start an investigation, and is bounded on its own.
        with patch("api.app.INVESTIGATIONS_PER_MINUTE", 1), patch("api.app.LOOKUPS_PER_MINUTE", 2):
            client = self.client(assistant, **self.settings)
        self.assertEqual(client.post(path, json=body).json(), {"id": first})
        self.assertEqual(client.post(path, json={**body, "expected_cutoff": "2026-05-05"}).status_code, 409)
        self.assertEqual(client.post(path, json=body).status_code, 429)
        self.assertEqual(client.post("/api/investigations", json=body).json(), {"id": first, "reused": True})
        self.assertEqual(len(assistant.calls), 1)

    def test_a_live_investigation_counts_as_one_of_the_visitors_questions(self):
        runs = [investigated(cited_run(), "2026-04-07")] + [cited_run() for _ in range(DAILY_QUESTIONS - 1)]
        assistant = FakeAssistant(*runs)
        client = self.client(assistant, today=lambda: date(2026, 12, 17), **self.settings)
        self.finished(client, self.investigate(client, REVISION)["id"])
        for _ in range(DAILY_QUESTIONS - 1):
            self.finished(client, self.ask(client))
        capped = client.post("/api/investigations", json=ERROR)
        self.assertEqual((capped.status_code, capped.json()), (429, {"status": "capped", "message": CAPPED}))
        self.assertEqual(len(assistant.calls), DAILY_QUESTIONS)

    def test_the_same_change_again_reuses_the_saved_explanation_without_a_run_or_a_question(self):
        runs = [investigated(cited_run(), "2026-04-07")] + [cited_run() for _ in range(DAILY_QUESTIONS - 1)]
        assistant = FakeAssistant(*runs)
        client = self.client(assistant, today=lambda: date(2026, 12, 17), **self.settings)
        first = self.investigate(client, REVISION)["id"]
        self.finished(client, first)
        again = client.post("/api/investigations", json=REVISION)
        self.assertEqual((again.status_code, again.json()), (200, {"id": first, "reused": True}))
        self.assertEqual(len(assistant.calls), 1)
        # The reused explanation used none of the day's questions: the visitor still has all the others.
        for _ in range(DAILY_QUESTIONS - 1):
            self.finished(client, self.ask(client))
        self.assertEqual(client.post("/api/questions", json={"question": "One more?"}).status_code, 429)

    def test_a_citation_failure_is_not_reused_and_another_model_runs_again(self):
        failed = replace(citation_failure_run(), cutoff="2026-04-07")
        assistant = FakeAssistant(failed, investigated(cited_run(), "2026-04-07"),
                                  investigated(cited_run(), "2026-04-07"))
        client = self.client(assistant, **self.settings)
        self.finished(client, self.investigate(client, REVISION)["id"])
        second = self.investigate(client, REVISION)
        self.assertFalse(second["reused"])
        self.finished(client, second["id"])
        with patch.dict(os.environ, {"RAG_ANSWER_MODEL": "another-model"}):
            third = self.investigate(client, REVISION)
        self.assertFalse(third["reused"])
        self.finished(client, third["id"])
        self.assertEqual(len(assistant.calls), 3)

    def test_an_explanation_saved_with_other_labels_is_not_reused(self):
        assistant = FakeAssistant(*[investigated(cited_run(), "2026-04-07") for _ in range(2)])
        client = self.client(assistant, **self.settings)
        with patch("scripts.rag_assistant.research_agent.utils.figures.THIS_OUTLOOK", "Evidence from this outlook"):
            self.finished(client, self.investigate(client, REVISION)["id"])
        second = self.investigate(client, REVISION)
        self.assertFalse(second["reused"])
        self.finished(client, second["id"])

    def test_repeated_reuse_reads_the_passage_catalog_once_until_it_changes(self):
        from api import investigations
        investigations._document_set.cache_clear()
        searched = replace(investigated(cited_run(), "2026-04-07"), searches={"s1": {"source_id": "eia_news"}})
        client = self.client(FakeAssistant(searched), **self.settings)
        first = self.investigate(client, REVISION)["id"]
        self.finished(client, first)
        with patch("api.investigations.open_catalog", wraps=investigations.open_catalog) as opened:
            for _ in range(3):
                self.assertEqual(self.investigate(client, REVISION), {"id": first, "reused": True})
            self.assertEqual(opened.call_count, 0)  # the digest saved with the answer is remembered
            self.add_release(204, "ons", "2026-04-01")
            self.assertEqual(self.investigate(client, REVISION), {"id": first, "reused": True})
            self.assertEqual(opened.call_count, 1)  # a changed catalog is read again

    def test_reuse_ends_when_a_searched_publisher_gains_a_document_published_by_the_cutoff(self):
        searched = replace(investigated(cited_run(), "2026-04-07"), searches={"s1": {"source_id": "eia_news"}})
        assistant = FakeAssistant(searched, investigated(cited_run(), "2026-04-07"))
        client = self.client(assistant, **self.settings)
        first = self.investigate(client, REVISION)["id"]
        self.finished(client, first)
        # A new bundle with a document the run did not search, or one published after the cutoff, changes nothing.
        self.add_release(201, "ons", "2026-04-01")
        self.add_release(202, "eia_news", "2026-04-08")
        self.assertEqual(self.investigate(client, REVISION), {"id": first, "reused": True})
        # An EIA news article published before the cutoff and collected since might explain the change.
        self.add_release(203, "eia_news", "2026-04-01")
        again = self.investigate(client, REVISION)
        self.assertFalse(again["reused"])
        self.finished(client, again["id"])
        self.assertEqual(len(assistant.calls), 2)

    def test_an_explanation_hidden_by_hand_is_not_reused(self):
        assistant = FakeAssistant(investigated(cited_run(), "2026-04-07"), investigated(cited_run(), "2026-04-07"))
        client = self.client(assistant, **self.settings)
        first = self.investigate(client, REVISION)["id"]
        self.finished(client, first)
        RunStore(self.folder / "runs.sqlite3").hide(first)
        again = self.investigate(client, REVISION)
        self.assertFalse(again["reused"])
        self.finished(client, again["id"])

    def add_release(self, snapshot, source, published_on):
        """Add a document to the served index's passage catalog, as a later bundle would hold it."""
        keywords = served(self.settings["bundle_root"]).keywords
        catalog = keywords.parent / keywords.read_text().strip() / "passages.sqlite3"
        with closing(sqlite3.connect(catalog)) as db, db:
            db.execute("INSERT INTO releases (snapshot_id, source_id, published_on) VALUES (?, ?, ?)",
                       (snapshot, source, published_on))

    def test_identifiers_that_name_no_change_are_refused_without_a_run_or_a_question(self):
        assistant = FakeAssistant()
        client = self.client(assistant, today=lambda: date(2026, 12, 17), **self.settings)
        unknown = [{**REVISION, "kind": "correction"},  # both editions forecast April
                   {**REVISION, "from_edition": "2026-03", "to_edition": "2026-05"},  # not consecutive
                   {**REVISION, "series_id": "NOSUCHCODE"},
                   {**ERROR, "to_edition": "2026-04"},  # April still forecasts March: no outcome
                   {**REVISION, "target_period": "2027-01"}]
        for change in unknown:
            response = client.post("/api/investigations", json=change)
            self.assertEqual((response.status_code, response.json()["status"]), (404, "unknown_change"), change)
        self.assertEqual(client.post("/api/investigations", json={**REVISION, "kind": "guess"}).status_code, 422)
        self.assertEqual(assistant.calls, [])
        self.assertEqual(EventStore(self.folder / "events.sqlite3").events(), [])

    def test_a_visitor_sending_too_many_requests_in_a_minute_is_refused_before_the_archive_is_read(self):
        assistant = FakeAssistant()
        client = self.client(assistant, **self.settings)
        unknown = {**REVISION, "series_id": "NOSUCHCODE"}
        for _ in range(INVESTIGATIONS_PER_MINUTE):
            self.assertEqual(client.post("/api/investigations", json=unknown).status_code, 404)
        with patch("api.app.prepare") as prepare_called:
            for route in ("/api/investigations", "/api/investigations/follow-up"):
                response = client.post(route, json={**REVISION, "expected_cutoff": "2026-04-07",
                                                    "expected_cells": displayed(self.settings, REVISION),
                                                    "question": "Did storage matter?"})
                self.assertEqual(response.status_code, 429)
                self.assertIn("Too many investigation requests", response.json()["message"])
                self.assertTrue(int(response.headers["Retry-After"]) >= 1)
        prepare_called.assert_not_called()
        self.assertEqual(assistant.calls, [])
        # Refused requests use none of the visitor's questions.
        self.assertEqual(EventStore(self.folder / "events.sqlite3").events(), [])

    def test_preparing_a_change_reads_two_cells_not_the_whole_forecast_table(self):
        statements = []
        with closing(sqlite3.connect(self.settings["archive"])) as db:
            db.set_trace_callback(statements.append)
            prepare(db, Change(**REVISION))
            prepare(db, Change(**ERROR))
        reads = [s for s in statements if "FROM forecast_values" in s]
        self.assertTrue(reads)
        self.assertTrue(all("series_id = " in s for s in reads), reads)

    def test_a_month_an_edition_forecasts_again_after_recording_it_is_refused_not_a_server_error(self):
        # The June edition records only January as history, so March, history in May, is forecast again.
        with self.archive.open():
            self.archive.edition("2026-06", "2026-06-09", "2026-01", NGHHUUS=[3.25, 3.0, 3.8, 5.25])
            build_forecast_values(self.archive.db)
        # The nightly build cannot write files from such an archive, so the served files are the earlier ones.
        client = self.client(FakeAssistant(), **self.settings)
        response = client.post("/api/investigations", json={
            "series_id": "NGHHUUS", "target_period": "2026-03", "kind": "revision",
            "from_edition": "2026-05", "to_edition": "2026-06"})
        self.assertEqual((response.status_code, response.json()["status"]), (404, "unknown_change"))

    def test_unchanged_and_rounding_only_revisions_and_corrections_are_refused_but_a_zero_realisation_is_not(self):
        # June and July record January to April as history and forecast May. EIA rewrites January with different
        # last digits, keeps February and March, and rewrites the May forecast with different last digits.
        # April was forecast at 5.25 in May and is recorded as exactly 5.25 in June: a realisation of size zero.
        with self.archive.open():
            self.archive.edition("2026-06", "2026-06-09", "2026-04", months=5,
                                 NGHHUUS=[3.2500002, 3.0, 3.75, 5.25, 6.0])
            self.archive.edition("2026-07", "2026-07-08", "2026-04", months=5,
                                 NGHHUUS=[3.2500002, 3.0, 3.75, 5.25, 6.0000003])
            build_forecast_values(self.archive.db)
        self.archive.publish()
        assistant = FakeAssistant(investigated(cited_run(), "2026-06-09"))
        client = self.client(assistant, **self.settings)

        def change(kind, period, old, new):
            return {"series_id": "NGHHUUS", "target_period": period, "kind": kind,
                    "from_edition": old, "to_edition": new}
        nothing_to_explain = [change("revision", "2026-03", "2026-03", "2026-04"),    # 4.0 then 4.0
                              change("correction", "2026-02", "2026-04", "2026-05"),  # 3.0 then 3.0
                              change("correction", "2026-01", "2026-05", "2026-06"),  # 3.25 then 3.2500002
                              change("revision", "2026-05", "2026-06", "2026-07")]    # 6.0 then 6.0000003
        for request in nothing_to_explain:
            response = client.post("/api/investigations", json=request)
            self.assertEqual((response.status_code, response.json()["status"]), (404, "unknown_change"), request)
            self.assertIn("unchanged", response.json()["message"])
        self.assertEqual(assistant.calls, [])
        # The zero-size realisation is still a change: the month became history.
        started = self.investigate(client, change("realisation", "2026-04", "2026-05", "2026-06"))
        self.finished(client, started["id"])
        [(_, options)] = assistant.calls
        self.assertEqual([(f.kind, f.value) for f in options["figures"]], [("forecast", 5.25), ("history", 5.25)])

    def test_an_error_against_an_outcome_a_newer_unpublished_edition_replaced_says_so(self):
        # The site shows June as March's latest outcome. A night then collects July, which records March again,
        # but its Explorer build fails, so the page still offers the error against June.
        with self.archive.open():
            self.archive.edition("2026-06", "2026-06-09", "2026-04", NGHHUUS=[3.25, 3.0, 3.8, 5.0])
            build_forecast_values(self.archive.db)
        self.archive.publish()
        with self.archive.open():
            self.archive.edition("2026-07", "2026-07-08", "2026-04", NGHHUUS=[3.25, 3.0, 3.85, 5.0])
            build_forecast_values(self.archive.db)
        assistant = FakeAssistant()
        response = self.client(assistant, **self.settings).post("/api/investigations",
                                                                json={**ERROR, "to_edition": "2026-06"})
        self.assertEqual((response.status_code, response.json()["status"]), (404, "unknown_change"))
        self.assertIn("not yet published on this site", response.json()["message"])
        self.assertNotIn("does not give the outcome", response.json()["message"])
        self.assertEqual(assistant.calls, [])

    def test_after_a_night_whose_explorer_build_failed_only_the_served_files_changes_are_investigated(self):
        assistant = FakeAssistant(investigated(cited_run(), "2026-04-07"), investigated(cited_run(), "2026-04-07"))
        client = self.client(assistant, **self.settings)
        first = self.investigate(client, REVISION)["id"]
        self.finished(client, first)
        # The night collects a June edition and EIA's re-issued April workbook (a day later, April now 5.1), rebuilds
        # the archive's values, but its Explorer build fails: the bundle keeps serving the earlier files.
        with self.archive.open():
            self.archive.edition("2026-04", "2026-04-08", "2026-02", NGHHUUS=[3.25, 3.0, 4.0, 5.1])
            self.archive.edition("2026-06", "2026-06-09", "2026-04", NGHHUUS=[3.25, 3.0, 3.75, 5.0])
            build_forecast_values(self.archive.db)
        june = {"series_id": "NGHHUUS", "target_period": "2026-04", "kind": "realisation",
                "from_edition": "2026-05", "to_edition": "2026-06"}
        response = client.post("/api/investigations", json=june)  # not on the page yet
        self.assertEqual((response.status_code, response.json()["status"]), (404, "unknown_change"))
        for route, body in (("/api/investigations", REVISION),
                            ("/api/investigations/follow-up", {**REVISION, "question": "Did storage matter?",
                                                               "expected_cutoff": "2026-04-08",
                                                               "expected_cells": displayed(self.settings, REVISION)})):
            # The page shows April at 5.0; the archive now says 5.1. No run, and the saved answer about 5.0 is not
            # handed out as if it explained the archive's figures.
            response = client.post(route, json=body)
            self.assertEqual((response.status_code, response.json()["status"]), (409, "outdated"), route)
        self.assertEqual(len(assistant.calls), 1)
        # The next night publishes files from the same archive: the new figures can be investigated.
        self.archive.publish()
        again = self.investigate(client, REVISION)
        self.assertFalse(again["reused"])
        self.finished(client, again["id"])
        self.assertEqual([f.value for f in assistant.calls[1][1]["figures"]], [4.5, 5.1])

    def test_without_served_forecast_files_nothing_is_investigated(self):
        shutil.rmtree(self.archive.forecasts)
        assistant = FakeAssistant()
        client = self.client(assistant, **self.settings)
        response = client.post("/api/investigations", json=REVISION)
        self.assertEqual((response.status_code, response.json()["status"]), (404, "unknown_change"))
        self.assertEqual(assistant.calls, [])

    def test_investigations_are_checked_against_the_published_files_the_visitor_sees(self):
        # The bundle serves what the web server has not published yet: the visitor sees the published files.
        public = self.archive.path.parent.parent / "public"
        publish(self.settings["bundle_root"], public)
        shutil.rmtree(self.archive.forecasts)
        client = self.client(FakeAssistant(investigated(cited_run(), "2026-04-07")), **self.settings, public_dir=public)
        self.assertEqual(forecast_file(client, "index.json").json()["series"][0]["id"], "NGHHUUS")
        self.finished(client, self.investigate(client, REVISION)["id"])
        shutil.rmtree(public / "forecasts")
        self.assertEqual(client.post("/api/investigations", json=REVISION).status_code, 404)

    def test_a_page_open_through_a_switch_reads_its_own_version_and_a_new_page_the_new_one(self):
        public = self.archive.path.parent.parent / "public"
        publish(self.settings["bundle_root"], public)
        client = self.client(FakeAssistant(cited_run()), **self.settings, public_dir=public)
        for name in ("status.json", "headlines.json", "news-attention.json"):
            (public / name).unlink(missing_ok=True)
            self.assertEqual(client.get(f"/api/{name}").status_code, 404)  # before the first nightly run or publish
            (public / name).write_text('{"sections": {}}')
            reply = client.get(f"/api/{name}")
            self.assertEqual((reply.json(), reply.headers["cache-control"]), ({"sections": {}}, "no-store"))
        pointer = client.get("/api/forecasts/current.json")
        self.assertEqual(pointer.headers["Cache-Control"], "no-store")
        opened = f"/api/forecasts/{pointer.json()['version']}/index.json"
        before = client.get(opened).json()
        bundles = self.settings["bundle_root"] / "bundles"
        shutil.copytree((bundles.parent / "current").resolve(), bundles / "next")
        (bundles / "next/forecasts/index.json").write_text('{"newer": true}')
        switch_bundle(bundles.parent, "next")
        publish(bundles.parent, public)
        self.assertEqual(client.get(opened).json(), before)
        self.assertEqual(client.head(opened).status_code, 200)
        self.assertEqual(forecast_file(client, "index.json").json(), {"newer": True})
        for address in ("gone/index.json", "%2e%2e/index.json", ".new/index.json", "index.json", "current.json/index.json"):
            self.assertEqual(client.get(f"/api/forecasts/{address}").status_code, 404, address)

    def test_the_api_says_whether_investigations_are_available_and_the_data_files_do_not(self):
        client = self.client(FakeAssistant(cited_run()), **self.settings)
        self.assertEqual(client.get("/api/investigations").json(), {"available": True})
        self.assertNotIn("X-Investigations", forecast_file(client, "index.json").headers)
        shutil.rmtree(self.archive.forecasts)
        self.assertEqual(client.get("/api/investigations").json(), {"available": False})

    def test_an_archive_without_the_forecast_values_table_answers_unknown_change_not_a_server_error(self):
        follow_up = {**REVISION, "expected_cells": displayed(self.settings, REVISION),
                     "expected_cutoff": "2026-04-07", "question": "Did storage matter?"}
        with self.archive.open():
            self.archive.db.execute("DROP TABLE forecast_values")
            self.archive.db.commit()
        assistant = FakeAssistant()
        client = self.client(assistant, **self.settings)
        for route, body in (("/api/investigations", REVISION),
                            ("/api/investigations/follow-up", follow_up)):
            response = client.post(route, json=body)
            self.assertEqual((response.status_code, response.json()["status"]), (404, "unknown_change"), route)
        self.assertEqual(assistant.calls, [])

    def test_a_figure_from_an_edition_released_after_the_cutoff_is_never_handed_in(self):
        # Once re-issued after April, the March figure would come after the April cutoff.
        self.archive.reissue_march_after_april()
        client = self.client(FakeAssistant(), **self.settings)
        response = client.post("/api/investigations", json=REVISION)
        self.assertEqual(response.status_code, 404)
        self.assertIn("released after", response.json()["message"])


def displayed(settings, change):
    with closing(sqlite3.connect(settings["archive"])) as db:
        return [{k: getattr(f, k) for k in ("released_on", "file_name", "sheet", "cell", "value")}
                for f in prepare(db, Change(**change)).figures]


def saved_investigation(settings, change, follow_up=None):
    """A cited answer as a run on this change (or a follow-up to it) is stored, its question and figures included."""
    with closing(sqlite3.connect(settings["archive"])) as db:
        prepared = prepare(db, Change(**change))
    question = prepared.follow_up(follow_up) if follow_up else prepared.question
    return replace(investigated(cited_run(), prepared.cutoff), question=question,
                   figures=[asdict(f) for f in prepared.figures])


class FollowUpTests(ApiCase):
    def test_follow_up_has_checked_context_and_cutoff_but_never_reuses_or_replaces_the_explanation(self):
        settings = self.public()
        Archive(settings)
        run = investigated(cited_run(), "2026-04-07")
        assistant = FakeAssistant(run, run)
        # This test sends more requests than one visitor may in a minute.
        with patch("api.app.INVESTIGATIONS_PER_MINUTE", 100):
            client = self.client(assistant, **settings)
        first = client.post("/api/investigations", json=REVISION).json()
        self.finished(client, first["id"])
        path = "/api/investigations/follow-up"
        body = {**REVISION, "expected_cells": displayed(settings, REVISION),
                "expected_cutoff": "2026-04-07", "question": "Did storage matter?"}
        for bad in ({"question": " "}, {"question": "x" * 1001}):
            self.assertEqual(client.post(path, json={**body, **bad}).status_code, 422)
        stale = {**body, "expected_cutoff": "2026-05-05"}
        self.assertEqual(client.post(path, json=stale).status_code, 409)
        self.assertEqual(client.post("/api/investigations", json=stale).status_code, 409)
        for cell in body["expected_cells"]:
            original = cell["value"]
            cell["value"] = original + 1
            for route in (path, "/api/investigations"):
                self.assertEqual(client.post(route, json=body).status_code, 409)
            cell["value"] = original
        response = client.post(path, json=body)
        self.assertEqual(response.status_code, 202)
        self.finished(client, response.json()["id"])
        self.assertEqual(client.post("/api/investigations", json=REVISION).json()["id"], first["id"])
        self.assertEqual(len(assistant.calls), 2)
        question, options = assistant.calls[-1]
        for text in ("Henry Hub", "April 2026", "March 2026", "Did storage matter?"):
            self.assertIn(text, question)
        self.assertEqual(options["figures"], assistant.calls[0][1]["figures"])
        self.assertEqual(options["as_of"], "2026-04-07")
        self.assertEqual(options["filters"].published_through, "2026-04-07")

    def test_follow_up_counts_as_a_question(self):
        settings = self.public()
        Archive(settings)
        runs = [investigated(cited_run(), "2026-05-06")] + [cited_run() for _ in range(DAILY_QUESTIONS - 1)]
        client = self.client(FakeAssistant(*runs), today=lambda: date(2026, 12, 17), **settings)
        body = {**ERROR, "expected_cells": displayed(settings, ERROR),
                "expected_cutoff": "2026-05-06", "question": "What about demand?"}
        sent = client.post("/api/investigations/follow-up", json=body)
        self.assertEqual(sent.status_code, 202)
        self.finished(client, sent.json()["id"])
        for _ in range(DAILY_QUESTIONS - 1):
            self.finished(client, self.ask(client))
        self.assertEqual(client.post("/api/questions", json={"question": "More?"}).status_code, 429)


if __name__ == "__main__":
    unittest.main()
