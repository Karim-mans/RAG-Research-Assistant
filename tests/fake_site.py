"""The API with a fake run_question, for the page's end-to-end smoke test (web/e2e/smoke.spec.ts):
uv run python -m tests.fake_site [--port 8000].

Importing `tests` first turns tracing off and clears every API key, so nothing here can reach a model. The fake
answers by the question's wording: a question about weather is out of scope, one about food prices asks which
country or region and is answered with the visitor's reply, and anything else gets a cited answer after a moment, so
the page has progress to show. Feedback is investigated by a fake investigator whose hint leads to a second answer.
One cited answer is on the shared list from the start. Runs and events go to a temporary folder, removed on exit.
The Forecast Explorer's files are the frontend fixtures (web/src/forecast/fixtures), served at /api/forecasts/.
"""

import argparse
from contextlib import closing
from dataclasses import asdict, replace
import sqlite3
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

import uvicorn

from api.app import create_app
from api.config import Settings
from api.store import RunStore
from scripts.forecasts.cards import write_cards
from scripts.rag_assistant.investigator_agent.utils.objects import Diagnosis
from scripts.rag_assistant.research_agent.utils.question_checks import CLARIFYING_QUESTIONS, OUT_OF_SCOPE
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun
from tests.forecast_fixtures import fixture_archive
from tests.test_api import cited_run, retry_run, with_steps

# Long enough for the page to show its progress steps before the answer replaces them.
THINKING_SECONDS = 1.5
SHARED_QUESTION = "How much gas was in US storage in February?"
FORECAST_FIXTURES = Path(__file__).resolve().parent.parent / "web" / "src" / "forecast" / "fixtures"


def answer(question, *, detail=None, hint=None, **options):
    """Stands in for run_question, choosing a fixture run by the question's wording."""
    if "weather" in question.lower():
        return SavedRun(run_id=f"run-scope-{time.time_ns()}", question=question, outcome="out_of_scope",
                        actual_answer=OUT_OF_SCOPE, scope_check={"verdict": "out_of_scope"})
    if "food prices" in question.lower() and detail is None:
        return SavedRun(run_id=f"run-clarify-{time.time_ns()}", question=question, outcome="needs_detail",
                        actual_answer=CLARIFYING_QUESTIONS["place"], detail_kind="place", cited=None)
    time.sleep(THINKING_SECONDS)
    # Each run gets its own ID: the run store keeps every answer under its run's ID.
    saved = replace(retry_run() if hint else cited_run(), run_id=f"run-{time.time_ns()}", question=question,
                    detail_reply=detail)
    if options.get("figures"):
        cutoff = options["filters"].published_through
        assert cutoff == options["as_of"]
        saved = replace(saved, as_of=cutoff, cutoff=cutoff, figures=[asdict(f) for f in options["figures"]])
    return with_steps(saved)(question, **options)


def investigate(run_id, reason, *args, **kwargs):
    return Diagnosis(evidence="The March report was never searched.", stage="retrieval",
                     retry_hint="Search EIA news for the March storage report.")


def create_fake_app(folder: Path):
    store = RunStore(folder / "runs.sqlite3")
    store.start("shared-example", SHARED_QUESTION)
    # Listed because the scope check passed it (api/answer.py listable); the visitors' fake runs carry no check.
    store.finish("shared-example", replace(cited_run(), run_id="run-shared", question=SHARED_QUESTION,
                                           scope_check={"verdict": "in_scope"}))
    # Room for a visitor to use up today's questions at once without being told the site is busy.
    archive = folder / "archive.sqlite3"
    with closing(sqlite3.connect(archive)) as db:
        fixture_archive(db)
    settings = Settings(archive=archive, run_store=folder / "runs.sqlite3", index="full", max_runs=40, visitor_key="smoke-test-key")
    fixtures = folder / "forecasts"
    shutil.copytree(FORECAST_FIXTURES, fixtures)
    write_cards(fixtures, fixtures)
    (fixtures / "documents.json").write_text(
        '{"format":"new-documents/1","collected_on":"2026-04-08","publishers":[]}')
    # Served as a bundle serves them; investigations are checked against them.
    return create_app(settings, answer=answer, open_collection=lambda index: "fake collection", forecasts=fixtures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    with TemporaryDirectory() as folder, \
            patch.dict(os.environ, {"RAG_LIVE_RUN_DIR": folder}), \
            patch("scripts.rag_assistant.investigator_agent.agent.investigate", investigate):
        # Trusts X-Forwarded-For from the page's local proxy, as the API does behind Caddy, so each check in the
        # smoke test can be its own visitor.
        uvicorn.run(create_fake_app(Path(folder)), host="127.0.0.1", port=args.port, access_log=False,
                    proxy_headers=True, forwarded_allow_ips="127.0.0.1")


if __name__ == "__main__":
    main()
