"""The API with a fake run_question, for the page's end-to-end smoke test (web/e2e/smoke.spec.ts):
uv run python -m tests.fake_site [--port 8000].

Importing `tests` first turns tracing off and clears every API key, so nothing here can reach a model. The fake
answers by the question's wording: a question about weather is out of scope, one about food prices asks which
country or region and is answered with the visitor's reply, and anything else gets a cited answer after a moment, so
the page has progress to show. Feedback is investigated by a fake investigator whose hint leads to a second answer.
One cited answer is on the shared list from the start. Runs and events go to a temporary folder, removed on exit.
The Forecast Explorer's files are the frontend fixtures (web/src/forecast/fixtures), served at /api/forecasts/. The
nightly step that prepares explanations has run on them with the same fake, so the first five cards open a saved one.
A second bundle, "next", is installed beside them, with a labelled news list (web/e2e/news.spec.ts), and POST /api/fake/switch/<bundle>, /api/fake/rollback and /api/fake/forget do to
the open pages what a nightly run, a rollback and the 48-hour clean-up do (web/e2e/switch.spec.ts). Like a nightly run, a
switch leaves the status file that the pages read for each section's state; a rollback leaves it as it is.
/api/fake/series/off/<ID> takes a data series off the site (web/e2e/series.spec.ts), and /api/fake/headlines/off/<ID> an
outlet of the headline strip, which holds the headlines of tests/fixtures/headlines (web/e2e/headlines.spec.ts).
"""

import argparse
from contextlib import closing, redirect_stdout
from dataclasses import asdict, replace
from functools import partial
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

import uvicorn

from api.app import create_app
from api.config import Settings
from api.store import RunStore
from scripts.daily.explanations import prepare_explanations
from scripts.daily.run import DAILY_SOURCES, timestamp
from scripts.daily.sections import SECTIONS, write_status
from scripts.deploy import bundle, fixture
from scripts.deploy.publish import DATES, FORECASTS, NEWS, pointed, publish
from scripts.headlines import strip
from scripts.rag_assistant.investigator_agent.utils.objects import Diagnosis
from scripts.rag_assistant.research_agent.utils.question_checks import CLARIFYING_QUESTIONS, OUT_OF_SCOPE
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun
from scripts.sources.news_labels import labels
from scripts.sources.permissions import switch as switch_series
from tests.forecast_fixtures import fixture_archive
from tests.test_api import cited_run, retry_run, with_steps

# Long enough for the page to show its progress steps before the answer replaces them.
THINKING_SECONDS = 1.5
SHARED_QUESTION = "How much gas was in US storage in February?"
FEEDS = Path(__file__).resolve().parent / "fixtures" / "headlines"
FORECAST_FIXTURES = Path(__file__).resolve().parent.parent / "web" / "src" / "forecast" / "fixtures"


def answer(question, *, detail=None, hint=None, thinking=THINKING_SECONDS, **options):
    """Stands in for run_question, choosing a fixture run by the question's wording."""
    if "weather" in question.lower():
        return SavedRun(run_id=f"run-scope-{time.time_ns()}", question=question, outcome="out_of_scope",
                        actual_answer=OUT_OF_SCOPE, scope_check={"verdict": "out_of_scope"})
    if "food prices" in question.lower() and detail is None:
        return SavedRun(run_id=f"run-clarify-{time.time_ns()}", question=question, outcome="needs_detail",
                        actual_answer=CLARIFYING_QUESTIONS["place"], detail_kind="place", cited=None)
    time.sleep(thinking)
    # Each run gets its own ID: the run store keeps every answer under its run's ID.
    saved = replace(retry_run() if hint else cited_run(), run_id=f"run-{time.time_ns()}", question=question,
                    detail_reply=detail)
    if options.get("figures"):
        cutoff = options["filters"].published_through
        assert cutoff == options["as_of"]
        saved = replace(saved, as_of=cutoff, cutoff=cutoff, figures=[asdict(f) for f in options["figures"]])
    if "scope_check" in options:  # the nightly step's own questions, which are listed as shared answers
        saved = replace(saved, scope_check=options["scope_check"](question))
    return with_steps(saved)(question, **options)


def investigate(run_id, reason, *args, **kwargs):
    return Diagnosis(evidence="The March report was never searched.", stage="retrieval",
                     retry_hint="Search EIA news for the March storage report.")


def labelled_news():
    """An invented news list as a nightly run writes it, labelled by the site's own rules. The fixture bundle's list has
    no labels, like that of a bundle from before there were any."""
    def item(source, publisher, title, day):
        return {"source_id": source, "publisher": publisher, "title": title, "url": f"https://example.org/{source}/{day}",
                "published_on": day, "class": "new", "collected_on": "2026-05-08", **labels(source, title, "")}
    eia = partial(item, "eia_news", "EIA · Today in Energy")
    return {"format": "news/1", "built_at": "2026-05-08T03:30:00Z", "labels": True, "new": [
        eia("U.S. natural gas storage ended winter above average", "2026-05-07"),
        eia("Nuclear and hydropower output rose in China", "2026-05-06"),
        item("desnz", "Department for Energy Security and Net Zero", "Offshore wind farm approved", "2026-05-05"),
        item("ons", "Office for National Statistics", "Consumer price inflation, UK: March 2026", "2026-04-22"),
    ], "recent": [eia("Crude oil exports set a record", "2026-04-02")]}


def install_next(bundles):
    """Install, beside the fixture bundle, one whose files all say that they belong to the next publication."""
    directory = bundles / "bundles" / "next"
    shutil.copytree((bundles / "current").resolve(), directory)
    for path in (directory / FORECASTS).iterdir():
        text = re.sub(r'("(?:label|headline)": ?"[^"]+)"', r'\1, next publication"', path.read_text())
        text = text.replace('"collected_on": "2026-04-08"', '"collected_on": "2026-05-08"')
        path.write_text(text.replace("2026-04-08", "2026-05-08") if path.name == DATES else text)
    (directory / FORECASTS / NEWS).write_text(json.dumps(labelled_news()))
    manifest = directory / "manifest.json"
    manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "version": "next"}))


def nightly_status(bundles, public):
    """The status file as a good run that has just ended leaves it."""
    write_status(public, bundles / "current" / FORECASTS, added={source: {} for source in DAILY_SOURCES},
                 checked_at=timestamp(), published=True, changed=set(SECTIONS))


def read_headlines(bundles):
    """Every outlet switched on, and its feed read as the nightly run does."""
    feeds = {outlet.feed: (FEEDS / f"{outlet.id}.xml").read_bytes() for outlet in strip.outlets().values()}
    strip.switch(bundles, strip.outlets(), on=True, now=timestamp())
    found, failed = strip.refresh(strip.outlets(), timestamp(), read=feeds.__getitem__)
    assert not failed, failed
    strip.save(bundles, found)


def add_switches(app, bundles, public):
    @app.post("/api/fake/switch/{version}")
    def switch(version: str):
        bundle.switch(bundles, version)
        publish(bundles, public)
        nightly_status(bundles, public)

    @app.post("/api/fake/rollback")
    def rollback():
        bundle.rollback(bundles)
        publish(bundles, public)

    @app.post("/api/fake/series/{state}/{series_id}")
    def series(state: str, series_id: str):
        """Take a data series off the site or put it back, as `python -m scripts.deploy series` does."""
        switch_series(bundles, [series_id], off=state == "off")
        publish(bundles, public)

    @app.post("/api/fake/headlines/{state}/{outlet}")
    def headlines(state: str, outlet: str):
        strip.switch(bundles, [outlet], on=state == "on", now=timestamp())
        publish(bundles, public)

    @app.post("/api/fake/forget")
    def forget():
        """Remove every publication but the current one, as if pages had stayed open for days."""
        for old in (public / FORECASTS).iterdir():
            if old.is_dir() and old.name != pointed(public)["version"]:
                shutil.rmtree(old)


def create_fake_app(folder: Path):
    store = RunStore(folder / "runs.sqlite3")
    store.start("shared-example", SHARED_QUESTION)
    # Listed because the scope check passed it (api/answer.py listable); the visitors' fake runs carry no check.
    store.finish("shared-example", replace(cited_run(), run_id="run-shared", question=SHARED_QUESTION,
                                           scope_check={"verdict": "in_scope"}))
    # The public index, served from a bundle: an investigation is reused only while the documents it read are the same.
    # The keys are stand-ins: Chroma records the embedder, and the nightly step opens a client nothing is sent with.
    with patch.dict(os.environ, {"OPENAI_API_KEY": "offline"}), redirect_stdout(io.StringIO()):
        fixture.main([str(folder), "--forecasts", str(FORECAST_FIXTURES)])
        bundles, archive = folder / "index", folder / "archive" / "eia.sqlite3"
        with closing(sqlite3.connect(archive)) as db:
            fixture_archive(db)
        forecasts = bundles / "current" / "forecasts"
        prepared, problem = prepare_explanations(
            forecasts, archive, bundle.served_index(bundles, archive), store.path, 0.25,
            answer=partial(answer, thinking=0), open_collection=lambda: "fake collection")
    assert not problem and all("answer" in card for card in prepared["cards"]), (problem, prepared)
    # Published as the server publishes them; investigations are checked against that copy.
    read_headlines(bundles)
    publish(bundles, folder / "public")
    nightly_status(bundles, folder / "public")
    install_next(bundles)
    # Room for a visitor to use up today's questions at once without being told the site is busy.
    settings = Settings(archive=archive, run_store=store.path, index="public", bundle_root=bundles, max_runs=40,
                        visitor_key="smoke-test-key", public_dir=folder / "public")
    app = create_app(settings, answer=answer, open_collection=lambda index: "fake collection")
    add_switches(app, bundles, folder / "public")
    return app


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
