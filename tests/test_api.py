"""The public site's API, offline: run_question is replaced by a fake that returns fixture saved runs."""

from contextlib import redirect_stdout
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.app import create_app
from api.config import Settings, from_environment
from api.store import RunStore
from scripts.deploy import fixture
from scripts.ingestion.storage import ROOT
from scripts.rag_assistant.research_agent.utils.citations import INSUFFICIENT
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun, load_saved_run, write_saved_runs


def cited_run():
    return SavedRun(
        run_id="run-cited", question="How did US gas stocks change?", answer_model="offline", outcome="cited_answer",
        actual_answer="Stocks rose 5%. [P1.1]\nEvidence gap: No figure for March.",
        cited={"claims": [{"statement": "Stocks rose 5%.", "citations": [{"ref": "P1.1", "quote": "rose 5 percent"}]}],
               "gap": "No figure for March.",
               "sources": {"P1.1": {"title": "Storage report", "date": "2026-02-01", "snapshot_id": 1,
                                    "locator": "paragraph 2", "url": "https://www.eia.gov/todayinenergy/detail.php?id=1"}}},
        context=['[P1.1] {"text": "Stocks rose 5 percent.", "source_id": "eia_news", "title": "Storage report"}'],
        tool_calls=[{"name": "finish_answer", "args": {}}])


def refusal_run():
    gap = "The archive holds no outlook for winter 2027."
    return SavedRun(run_id="run-refusal", question="What will winter 2027 bring?", outcome="insufficient_evidence",
                    actual_answer=f"{INSUFFICIENT}\nEvidence gap: {gap}",
                    cited={"claims": [], "gap": gap, "sources": {}})


def citation_failure_run():
    return SavedRun(run_id="run-failure", question="q", outcome="citation_failure", cited=None,
                    actual_answer="The model could not produce verifiable citations for this answer.")


class RunStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.store = RunStore(self.folder / "runs.sqlite3")

    def test_a_stored_run_reads_back_as_the_saved_run_the_loader_returns(self):
        self.store.start("ask-1", "How did US gas stocks change?")
        self.store.finish("ask-1", cited_run())
        write_saved_runs(self.folder / "answers.jsonl", [cited_run()])
        self.assertEqual(self.store.get("ask-1").run, load_saved_run(self.folder / "answers.jsonl", "run-cited"))

    def test_a_run_is_running_until_it_finishes_and_unknown_ids_are_none(self):
        self.store.start("ask-1", "q")
        entry = self.store.get("ask-1")
        self.assertEqual((entry.status, entry.run), ("running", None))
        self.assertIsNone(self.store.get("ask-2"))

    def test_a_failed_run_keeps_its_error_and_the_store_survives_reopening(self):
        self.store.start("ask-1", "q")
        self.store.fail("ask-1", "boom")
        entry = RunStore(self.folder / "runs.sqlite3").get("ask-1")
        self.assertEqual((entry.status, entry.error), ("failed", "boom"))

    def test_runs_left_running_by_an_earlier_process_read_as_failed_once_the_api_restarts(self):
        self.store.start("ask-1", "q")
        create_app(Settings(run_store=self.folder / "runs.sqlite3"), answer=FakeAssistant())
        self.assertEqual(self.store.get("ask-1").status, "failed")


class FakeAssistant:
    """Stands in for run_question: records each call and returns the next fixture run."""

    def __init__(self, *runs):
        self.runs, self.calls = list(runs), []

    def __call__(self, question, **options):
        self.calls.append((question, options))
        return self.runs.pop(0)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def client(self, answer, **settings):
        settings = Settings(**{"run_store": self.folder / "runs.sqlite3", "index": "full", "max_runs": 2, **settings})
        app = create_app(settings, answer=answer, open_collection=lambda index: f"collection of {index.name}")
        return self.enterContext(TestClient(app))

    def test_the_health_check_answers_with_the_configured_index(self):
        response = self.client(FakeAssistant(), index="public").get("/api/health")
        self.assertEqual((response.status_code, response.json()), (200, {"status": "ok", "index": "public"}))

    def test_the_health_check_fails_until_the_index_loads_and_the_first_question_reuses_it(self):
        assistant, opened = FakeAssistant(cited_run()), []

        def open_collection(index):
            opened.append(index.name)
            if len(opened) == 1:
                raise FileNotFoundError("No bundle is installed.")
            return "collection"

        settings = Settings(run_store=self.folder / "runs.sqlite3")
        client = self.enterContext(TestClient(create_app(settings, answer=assistant, open_collection=open_collection)))
        self.assertEqual(client.get("/api/health").status_code, 503)
        self.assertEqual(client.get("/api/health").json(), {"status": "ok", "index": "full"})
        self.finished(client, self.ask(client))
        self.assertEqual(opened, ["full", "full"])
        self.assertEqual(assistant.calls[0][1]["collection"], "collection")

    def test_while_the_index_loads_the_health_check_answers_at_once_that_it_is_unavailable(self):
        loading, release = threading.Event(), threading.Event()

        def open_collection(index):
            loading.set()
            release.wait(5)
            return "collection"

        settings = Settings(run_store=self.folder / "runs.sqlite3")
        client = self.enterContext(TestClient(create_app(settings, answer=FakeAssistant(),
                                                         open_collection=open_collection)))
        first = threading.Thread(target=client.get, args=("/api/health",))
        first.start()
        loading.wait(5)
        started = time.monotonic()
        self.assertEqual(client.get("/api/health").status_code, 503)
        self.assertLess(time.monotonic() - started, 1)
        release.set()
        first.join(5)
        self.assertEqual(client.get("/api/health").status_code, 200)

    def ask(self, client, question="How did US gas stocks change?"):
        response = client.post("/api/questions", json={"question": question})
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["id"]

    def finished(self, client, ask_id):
        for _ in range(200):
            response = client.get(f"/api/runs/{ask_id}")
            if response.json()["status"] != "running":
                return response
            time.sleep(0.01)
        self.fail("The run never finished.")

    def test_asking_returns_an_id_whose_run_reads_back_as_a_cited_answer(self):
        assistant = FakeAssistant(cited_run())
        client = self.client(assistant)
        response = self.finished(client, self.ask(client))
        self.assertEqual(response.status_code, 200)
        answer = response.json()["answer"]
        self.assertEqual(answer["kind"], "answer")
        self.assertEqual(answer["claims"], [{"statement": "Stocks rose 5%.", "citations": [{
            "ref": "P1.1", "quote": "rose 5 percent", "title": "Storage report", "date": "2026-02-01",
            "url": "https://www.eia.gov/todayinenergy/detail.php?id=1",
            "publisher": "U.S. Energy Information Administration (EIA), Today in Energy"}]}])
        self.assertEqual(answer["gap"], "No figure for March.")
        # run_question got the question, the configured index and the one collection the process holds.
        [(question, options)] = assistant.calls
        self.assertEqual((question, options["index"].name, options["collection"]),
                         ("How did US gas stocks change?", "full", "collection of full"))
        self.assertEqual(set(options), {"index", "collection"})

    def test_a_run_reads_not_finished_until_run_question_returns(self):
        release = threading.Event()

        def slow(question, **options):
            release.wait(5)
            return cited_run()

        client = self.client(slow)
        ask_id = self.ask(client)
        response = client.get(f"/api/runs/{ask_id}")
        self.assertEqual((response.status_code, response.json()), (202, {"id": ask_id, "status": "running"}))
        release.set()
        self.assertEqual(self.finished(client, ask_id).json()["answer"]["kind"], "answer")

    def test_an_unknown_id_is_not_found(self):
        self.assertEqual(self.client(FakeAssistant()).get("/api/runs/nope").status_code, 404)

    def test_a_refusal_reads_as_a_refusal_with_its_evidence_gap(self):
        client = self.client(FakeAssistant(refusal_run()))
        answer = self.finished(client, self.ask(client)).json()["answer"]
        self.assertEqual((answer["kind"], answer["claims"], answer["message"], answer["gap"]),
                         ("refusal", [], INSUFFICIENT, "The archive holds no outlook for winter 2027."))

    def test_a_citation_failure_reads_as_one_and_shows_no_claims(self):
        client = self.client(FakeAssistant(citation_failure_run()))
        answer = self.finished(client, self.ask(client)).json()["answer"]
        self.assertEqual((answer["kind"], answer["claims"], answer["message"]),
                         ("citation_failure", [], "The model could not produce verifiable citations for this answer."))

    def test_a_run_that_raises_reads_as_failed_without_the_error(self):
        def broken(question, **options):
            raise RuntimeError("Cohere timed out with key sk-secret")

        client = self.client(broken)
        with self.assertLogs("api.app", "ERROR"):
            response = self.finished(client, self.ask(client))
        self.assertEqual(response.json()["status"], "failed")
        self.assertNotIn("Cohere", response.text)

    def test_beyond_the_cap_a_question_gets_a_busy_reply_and_a_slot_frees_when_a_run_ends(self):
        release = threading.Event()

        def slow(question, **options):
            release.wait(5)
            return cited_run()

        client = self.client(slow, max_runs=1)
        first = self.ask(client)
        busy = client.post("/api/questions", json={"question": "Another question?"})
        self.assertEqual(busy.status_code, 503)
        self.assertEqual(busy.json()["status"], "busy")
        self.assertIn("try again shortly", busy.json()["message"])
        release.set()
        self.finished(client, first)
        self.finished(client, self.ask(client))

    def test_an_empty_question_is_rejected_before_any_run(self):
        assistant = FakeAssistant()
        self.assertEqual(self.client(assistant).post("/api/questions", json={"question": "  "}).status_code, 422)
        self.assertEqual(assistant.calls, [])


class SettingsTests(unittest.TestCase):
    def test_the_index_store_and_cap_come_from_the_environment(self):
        settings = from_environment({"RAG_API_INDEX": "public", "RAG_API_RUN_STORE": "/tmp/x/runs.sqlite3",
                                     "RAG_API_MAX_RUNS": "3"})
        self.assertEqual((settings.index, settings.run_store, settings.max_runs),
                         ("public", Path("/tmp/x/runs.sqlite3"), 3))
        self.assertEqual(from_environment({}).index, "full")
        self.assertNotIn("data", from_environment({}).run_store.relative_to(ROOT).parts)
        with self.assertRaisesRegex(ValueError, "RAG_API_INDEX"):
            from_environment({"RAG_API_INDEX": "everything"})

    def test_on_the_server_the_index_is_the_active_bundle_and_lookups_read_the_private_archive(self):
        settings = from_environment({"RAG_API_INDEX": "public", "RAG_API_BUNDLE_ROOT": "/srv/rag/index",
                                     "RAG_API_ARCHIVE": "/srv/rag/archive/eia.sqlite3"})
        self.assertEqual((settings.bundle_root, settings.archive),
                         (Path("/srv/rag/index"), Path("/srv/rag/archive/eia.sqlite3")))
        self.assertIsNone(from_environment({}).bundle_root)
        with self.assertRaisesRegex(ValueError, "public"):
            from_environment({"RAG_API_BUNDLE_ROOT": "/srv/rag/index"})


class BundleServingTests(unittest.TestCase):
    def test_the_api_answers_from_the_bundle_installed_under_its_bundle_root(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        # Chroma needs a key to record the OpenAI embedding function; nothing is embedded.
        with redirect_stdout(io.StringIO()), patch.dict(os.environ, {"OPENAI_API_KEY": "not-a-key"}):
            fixture.main([str(folder)])
        opened = []
        settings = Settings(run_store=folder / "runs.sqlite3", index="public", bundle_root=folder / "index",
                            archive=folder / "archive" / "eia.sqlite3")
        app = create_app(settings, answer=FakeAssistant(), open_collection=lambda index: opened.append(index))
        response = self.enterContext(TestClient(app)).get("/api/health")
        self.assertEqual(response.json(), {"status": "ok", "index": "public"})
        self.assertEqual(opened[0].collection, "public-passages")
        self.assertEqual(opened[0].chroma, (folder / "index" / "bundles" / "fixture" / "chroma").resolve())
        self.assertEqual(opened[0].archive, folder / "archive" / "eia.sqlite3")


if __name__ == "__main__":
    unittest.main()
