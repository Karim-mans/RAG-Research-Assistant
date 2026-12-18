"""Investigating a forecast change through the API, offline: run_question is replaced by a fake that records what it
was given, and the forecast values come from tiny workbooks saved in the served archive."""

from contextlib import closing
from dataclasses import replace
from datetime import date
import os
import sqlite3
import unittest
from unittest.mock import patch

from api.app import CAPPED
from api.events import EventStore
from api.store import RunStore
from api.limits import DAILY_QUESTIONS
from scripts.deploy.bundle import served
from scripts.forecasts import build_forecast_values
from scripts.ingestion.storage import prepare_database
from scripts.rag_assistant.research_agent.utils.figures import CheckedFigure
from tests.test_api import ApiCase, FakeAssistant, cited_run, citation_failure_run, in_scope
import tests.test_forecast_changes as changes_fixtures
import tests.test_forecast_values as fixtures

REVISION = {"series_id": "NGHHUUS", "target_period": "2026-04", "kind": "revision",
            "from_edition": "2026-03", "to_edition": "2026-04"}
# The March edition forecast March 2026; the May edition is the first (and latest) to record it as history.
ERROR = {"series_id": "NGHHUUS", "target_period": "2026-03", "kind": "forecast_error",
         "from_edition": "2026-03", "to_edition": "2026-05"}


class Archive:
    """The served archive with three STEO editions saved and the forecast values table built from them."""

    save = fixtures.ForecastValuesTests.save
    edition = changes_fixtures.ForecastChangesTests.edition

    def __init__(self, path):
        self.path, self.snapshots = path, 0
        with self.open():
            prepare_database(self.db)
            self.edition("2026-03", "2026-03-10", "2026-01", NGHHUUS=[3.0, 3.5, 4.0, 4.5])
            self.edition("2026-04", "2026-04-07", "2026-02", NGHHUUS=[3.25, 3.0, 4.0, 5.0])
            self.edition("2026-05", "2026-05-06", "2026-03", NGHHUUS=[3.25, 3.0, 3.75, 5.25])
            build_forecast_values(self.db)

    def open(self):
        self.db = sqlite3.connect(self.path)
        return closing(self.db)

    def reissue_march_after_april(self):
        """EIA re-issues the March edition on 20 April, after the April edition came out."""
        with self.open():
            self.edition("2026-03", "2026-04-20", "2026-01", NGHHUUS=[3.0, 3.5, 4.0, 4.75])
            build_forecast_values(self.db)


def investigated(run, cutoff):
    """A cited answer as an investigation saves it: in scope, with its cutoff."""
    return replace(in_scope(run), cutoff=cutoff, as_of=cutoff)


class InvestigateTests(ApiCase):
    def setUp(self):
        super().setUp()
        self.settings = self.public()
        self.archive = Archive(self.settings["archive"])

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
        claims = [{**claim, "label": "Other supporting evidence"} for claim in run.cited["claims"]]
        run = replace(run, figures=[figure], cited={**run.cited, "claims": claims})
        client = self.client(FakeAssistant(run), **self.settings)
        answer = self.finished(client, self.investigate(client, REVISION)["id"]).json()["answer"]
        self.assertEqual(answer["cutoff"], "2026-04-07")
        self.assertEqual(answer["figures"], [{
            "name": "Henry Hub natural gas spot price", "unit": "dollars per million Btu", "edition": "2026-04",
            "released_on": "2026-04-07", "target_period": "2026-04", "value": 5.0, "kind": "forecast",
            "file_name": "apr26_base.xlsx", "sheet": "2tab", "cell": "F8",
            "url": "https://www.eia.gov/outlooks/steo/archives/apr26_base.xlsx"}])
        self.assertEqual([claim["label"] for claim in answer["claims"]], ["Other supporting evidence"])
        # An ordinary question's answer has no cutoff, figures or labels.
        other = self.client(FakeAssistant(cited_run()))
        plain = self.finished(other, self.ask(other)).json()["answer"]
        self.assertEqual((plain["cutoff"], plain["figures"]), (None, []))
        self.assertNotIn("label", plain["claims"][0])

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

    def test_a_figure_from_an_edition_released_after_the_cutoff_is_never_handed_in(self):
        # Once re-issued after April, the March figure would come after the April cutoff.
        self.archive.reissue_march_after_april()
        client = self.client(FakeAssistant(), **self.settings)
        response = client.post("/api/investigations", json=REVISION)
        self.assertEqual(response.status_code, 404)
        self.assertIn("released after", response.json()["message"])


if __name__ == "__main__":
    unittest.main()
