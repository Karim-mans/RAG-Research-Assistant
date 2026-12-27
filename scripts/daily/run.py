"""One daily run, step by step, each step being what an existing command does:

1. backup: copy the archive to data/backups (the last KEEP_BACKUPS daily copies are kept);
2. collect: each daily source from its resume checkpoint (`source_refresh_state`) through today, through the licence
   gate, as `python -m scripts.ingestion SOURCE --server` does; a missed day is caught up by the next run, and a
   failed collection does not advance its checkpoint. A source that fails is recorded and the others carry on; the
   step fails only if no publisher could be read. The Fed's projections are read here too, from the pages its
   collector saved;
3. headlines: the feeds of the outlets Karim switched on, for the topic pages' strip (`scripts/headlines`). They are kept
   apart from the archive and published at once. A feed that fails is a notice;
3b. news_attention: GDELT's daily files still needed for the weekly news history (`scripts/news_attention`), off
   unless Karim's setting says on. The history is a private file beside the bundles, and the archive is only read,
   for prices. The Oil and Gas pages' meter is then published from it (`meter.py`), and the setting is saved beside the
   bundles so that every other publish follows it: off publishes no meter. Whatever goes wrong is a notice;
4. summarize: a summary for each new EIA news document (paid). It comes before the export, which puts each summary
   in its passages' headings, so new passages are embedded once with their summary rather than again the next day;
5. export, 6. keywords, 7. embed (paid, new or changed passages only), 8. public_index: as `python -m
   scripts.indexing` with --export-passages, --build-keywords, no action and --build-public. The export stops the
   run before anything is embedded if the corpus grew far more than a release explains (`growth.py`);
9. check: the new public index holds no fewer passages than the served one, every served passage ID with the same
   text (after a restore of the archive only the texts are compared), answers a fixed set of keyword-only sanity
   searches and holds no excluded publisher (`checks.py`), and its vector search reaches a sample of its passages
   (`vector_search.py`);
10. forecasts: stage the checked Explorer files, the daily public document list and the news list (`news.py`),
   under the same spend cap. If the Explorer files cannot be built (a workbook fails its checks, a search fails or
   the cap is reached), the served bundle's files are staged again instead, so the index still switches. The served
   news list is kept the same way;
11. explanations: prepare the explanations the largest Latest changes cards open, under their own cap per edition
   (`explanations.py`). One that fails, or a cap that is reached, leaves its card without one; the index still
   switches;
12. events: list the dated events EIA's outlooks and articles report, for Karim to answer on the dashboard
   (`scripts/dated_events`). The list stays beside the archive, in no bundle or public file; if it cannot be made,
   the last one is kept and the index still switches. Then stage `events.json`, the events Karim approved, each
   checked again: an event whose quote is no longer in its document, or whose document's publication date or
   availability changed, is left out and reported (the run ends as partial), and the others are published;
13. briefing: list what is new since the last briefing, with checked figures, and keep the list in the briefing store
   beside the archive, in no bundle or public file (`scripts/briefing`). A quiet night stops there, before any model
   call or search. Otherwise a short-lived process of its own picks, researches and writes a private draft, kept in
   the same store, under the briefing's own $0.10 cap a night. It is held while the briefing's paid models are off,
   as they are until Karim turns the trial nights on, and once the trial is over. Publishing briefings is off unless Karim's setting says on. When it is on, a draft becomes the day's
   briefing in the store of published briefings beside the bundles, whose public copy is written at once
   (`scripts/briefing/published.py`); while it is off that copy holds none. If the list, the draft or the briefing
   cannot be made, the step is reported (partial), the last briefing stays and the index still switches;
14. switch: stage the public index as a bundle beside the served ones and activate it (`scripts.deploy.bundle`),
   which serves it only once it matches its manifest. The pages' files are then published for the web server
   (`scripts.deploy.publish`); the start of the site that follows every run does so again, so a copy that fails or
   is killed here is finished there.

Summaries, embeddings and report searches are held under ingestion's own daily spend cap (`spend.py`): a paid call that would pass
it is not sent, and the run stops there as capped, like a failure. The record keeps what the run spent per model.

A run in which a source, the Explorer files, an explanation, the event list or an approved event failed, or vector search lost one or two sampled passages, but the
new index was served ends as partial, which alerts like a failure. One whose corpus grew enough to be worth a look succeeds, and
emails a notice. Otherwise the run stops at the first failed step. Nothing before the switch touches what is served
but the headlines (step 3), so a failed run leaves the previous bundle serving; the next run rebuilds the indexes from
the whole archive, so it picks up whatever the failed one collected. Every run, failed or not, is recorded in data/daily-runs/<version>.json with each step's
outcome, time and memory (`measure.py`), what was added and, for a successful run, each publisher's coverage dates.
"""

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, UTC
from functools import partial
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time
import traceback

import chromadb
import tiktoken

from scripts.briefing import publishing as briefing_publishing
from scripts.daily import documents, forecasts, news, sections
from scripts.daily.checks import RESTORED, CheckFailed, check_index
from scripts.daily.checkout import (Busy, StaleCheckout, age, back_up, current_checkout, describe,
                                   is_stale, take_writer_lock, writer_lock)
from scripts.daily.growth import check_growth
from scripts.daily.measure import machine, measured
from scripts.daily.quiet import quiet
from scripts.daily.spend import JOURNAL, Budget, CapReached, MeteredEmbeddings, MeteredResponses, spent_on
from scripts.daily.vector_search import check_vector_search
from scripts.deploy import bundle
from scripts.deploy.publish import FORECASTS, pointed, publish, publish_lock
from scripts.economy import fed_projections
from scripts.headlines import feeds, strip
from scripts.indexing.cli import build_public, embed_corpus
from scripts.indexing.embeddings import MODEL
from scripts.indexing.export import export_corpus
from scripts.indexing.public import drop_collection
from scripts.indexing.summaries import summarize_source
from scripts.ingestion.cli import refresh
from scripts.news_attention import collect as news_collect, history as news_history, meter as news_meter
from scripts.retrieval.corpus import corpus_path
from scripts.retrieval.index import public_index, public_name
from scripts.retrieval.keyword import build_keyword_index_apart, keyword_index_path
from scripts.sources.file_dates import SERIES_KIND
from scripts.sources.permissions import permissions
from scripts.sources.registry import REGISTRY, public_publishers

# The server saves STEO and Ofgem workbooks and report text. The Mac adds PDF tables.
# A source with no checkpoint yet starts at the registry's coverage start (2025-01-01), as `refresh` does (Clean Energy
# Wire at the newest article held, two months back at most: ingestion/cli.py, server_start): for the
# Bank of England Database and EIA's data API that is one download per series, for the Commons Library a few feed pages.
# EIA's data API gives the Explorer its latest observations, no documents; without EIA_API_KEY it fails as a source.
DAILY_SOURCES = ("eia_news", "eia_steo", "ofgem", "ons", "bls", "fed", "boe_database", "commons_library",
                 "desnz", "eia_api", "eia_gas_storage", "eia_petroleum",
                 # Figures for the Economy pages, no documents. The projections come after "fed", which saves their pages.
                 "hmt_forecasts", sections.FED_PROJECTIONS, "bea",
                 "world_bank", "ecb_spf",  # figures for the Compare forecasters view
                 "clew")  # an outlet, so never in the official news lists (scripts/briefing/outlets.py)
# Left out of the nightly run until the first real collection of each is approved; `--sources NAME` collects one
# by hand. BLS's collector reads the monthly price indexes again, but not the release text (docs/ingestion.md).
# EIA's weekly petroleum report must stay out until its collector is repaired: it cannot read EIA's real pages, and the
# summary file it takes has not been renewed since September 2026 (docs/ingestion.md).
PAUSED_SOURCES = ("bls", "desnz", "eia_gas_storage", "eia_petroleum", "world_bank", "ecb_spf")
SUMMARIZED = ("eia_news",)
STEPS = ("backup", "collect", "headlines", "news_attention", "summarize", "export", "keywords", "embed", "public_index", "check", "forecasts",
         "explanations", "events", "briefing", "switch")
KEEP_BACKUPS = 7
EXPLANATIONS_CAP_USD = 0.25  # per edition, apart from the daily ingestion cap (Karim, 2026-12-16)
BACKUP_SUFFIX = "-before-daily.sqlite3"
WAIT_POLL_SECONDS = 600  # how often a run waiting for the Mac's check-in looks again
# Statuses whose run served its new index. Partial: a source, the Explorer files, an explanation or the event list failed, or
# vector search lost a passage or two; the rest was published.
PUBLISHED = ("succeeded", "partial")
# What a step says until it ends, so it stands only if the process died in it.
KILLED = "the run ended during this step without a report, as when it is killed for memory"


@dataclass(frozen=True)
class Partial:
    """What a step returns when part of it failed and the run can still go on: its detail and what failed."""

    detail: dict
    error: str


@dataclass(frozen=True)
class Paths:
    archive: Path
    chroma: Path
    # Where the app serves bundles from: bundles/<version>, with current and previous links (scripts.deploy).
    bundle_root: Path
    # The folder the web server hands out (scripts.deploy.publish); None where there is no web server.
    public: Path | None = None

    @property
    def backups(self):
        return self.archive.parent / "backups"

    @property
    def records(self):
        return self.archive.parent / "daily-runs"

    @property
    def briefings(self):
        return self.archive.parent / "briefings"


def timestamp():
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_version(paths, now):
    """A name for the run and its bundle, unused by any earlier run."""
    stem = f"daily-{now:%Y%m%dT%H%M%SZ}"
    version, n = stem, 1
    while (paths.records / f"{version}.json").exists() or (paths.bundle_root / "bundles" / version).exists():
        n += 1
        version = f"{stem}-{n}"
    return version


class Steps:
    """The steps of one run, as methods named in STEPS. Each returns what it did, for the record.

    spend_cap is ingestion's daily spend cap in dollars, with no default (cli.py reads it from its setting); `run`
    sets the budget from it once it holds the archive. run_store is the API's run store, where prepared explanations
    are kept as shared answers; without one none are prepared. explanations=False switches their preparation off
    while ingestion runs as usual (cli.py reads it from its own setting, off unless set to "on"). explanations_cap is
    their cap per edition in dollars, and assistant answers them (run_question by default). news_attention=True reads
    GDELT's daily files for the news history (cli.py: off unless its setting is "on"). briefing_since is the day the
    briefing's trial nights were turned on (cli.py, from its setting), None while they are off. Tests pass a fake embedder and
    summary client, fake collectors through the collector modules, and a fake GDELT as fetch_news_file.
    """

    def __init__(self, paths, *, spend_cap, today=None, sources=DAILY_SOURCES, registry=REGISTRY, embedder=None,
                 summary_client=None, sanity_searches=None, run_store=None, explanations=True,
                 explanations_cap=EXPLANATIONS_CAP_USD, assistant=None, allow_growth=False, news_attention=False,
                 briefing_since=None):
        self.paths = paths
        self.spend_cap = spend_cap
        self.budget = None
        self.today = today or date.today()
        self.sources = sources
        self.registry = registry
        self.embedder = embedder
        self.summary_client = summary_client
        self.sanity_searches = sanity_searches  # None: the fixed list in sanity_searches.json
        self.run_store = run_store
        self.prepares_explanations = explanations
        self.explanations_cap = explanations_cap
        self.assistant = assistant
        self.allow_growth = allow_growth  # a backfill run by hand may pass the growth limits
        self.version = new_version(paths, datetime.now(UTC))
        self.added = {}
        self.coverage = None  # set once the new index is served
        self._chroma = None
        self.read_feed = feeds.read  # tests answer in the outlets' place
        self.reads_news_attention = news_attention
        self.fetch_news_file, self.news_sleep = news_collect.fetch, time.sleep  # tests answer in GDELT's place
        self.checked_at = None  # when a source was last read
        self.changed, self.not_rebuilt = set(), set()  # sections of the pages (sections.py), set by the forecasts step
        self.forecasts_sha256 = None  # the staged Explorer files' digest, set by the forecasts step
        # The briefing's night after its list. briefing_models(index, withheld, spend) makes its models in the night's
        # own process, metered against the night's spend. None: the real ones (scripts/briefing/models.py: make_models)
        # when briefing_since says so (paid_models), else no model is called.
        # briefing_next replaces the whole night after the list (tests hand the list to a fake).
        self.briefing_since = briefing_since
        self.briefing_models = None
        self.briefing_next = None
        # Until the briefing step has run to its end, the pages say tonight's briefing failed: a run stopped before it
        # made none.
        self.briefing_failed = True
        self.briefing_held = False

    @property
    def corpus(self):
        return corpus_path(self.paths.archive)

    def chroma(self):
        if self._chroma is None:
            self._chroma = chromadb.PersistentClient(path=str(self.paths.chroma))
        return self._chroma

    def backup(self):
        return {"file": back_up(self.paths.archive, self.version, BACKUP_SUFFIX, KEEP_BACKUPS).name}

    def collect(self):
        """Collect each source on its own: one that fails keeps its checkpoint and is retried by the next run."""
        for source in self.sources:
            if source == sections.FED_PROJECTIONS:
                self.added[source] = self.read_projections()
                continue
            try:
                run = refresh(source, None, self.today, self.paths.archive, server=True, registry=self.registry)
            except Exception as error:
                self.added[source] = {"error": f"{type(error).__name__}: {error}"}
                continue
            self.checked_at = timestamp()
            self.added[source] = {"documents": run.added, "checked": run.processed, "files": run.files}
            if run.notes:
                self.added[source].update(noted(self.paths.records, self.today, source, run.notes))
            if run.not_collected:
                self.added[source]["not_collected"] = run.not_collected
            if run.observations:
                self.added[source]["observations"] = run.observations
        failed = {source: gave["error"] for source, gave in self.added.items() if "error" in gave}
        if not failed:
            return self.added
        reason = "; ".join(f"Collecting {source} failed: {error}" for source, error in failed.items())
        # Reading pages already held says nothing about whether any publisher could be reached.
        publishers = set(self.sources) - {sections.FED_PROJECTIONS} or set(self.sources)
        if publishers <= failed.keys():
            raise RuntimeError(reason)
        return Partial(self.added, reason)

    def read_projections(self):
        """Read the Fed's projections from the pages held, tonight's included. A page that cannot be read is an error,
        though the other meetings' figures are saved."""
        try:
            with closing(sqlite3.connect(self.paths.archive, timeout=30)) as db:
                changed, problems = fed_projections.save(db)
        except Exception as error:
            return {"error": f"{type(error).__name__}: {error}"}
        gave = {"documents": 0}
        if changed:
            gave["observations"] = changed
        if problems:
            gave["error"] = " ".join(problems)
        return gave

    def headlines(self):
        """Read the outlets Karim switched on and publish their headlines. They rest on no later step, so a night that
        fails after this one still refreshes them, and nothing that goes wrong here stops the run."""
        if not self.paths.public:
            return {"skipped": "no public folder"}
        root, detail = self.paths.bundle_root, {}
        try:
            on = [outlet for outlet in strip.outlets(self.registry) if outlet in strip.switched_on(root)]
            found, failed = strip.refresh(on, timestamp(), read=self.read_feed, registry=self.registry)
            detail = {"read": {outlet: len(each["headlines"]) for outlet, each in found.items()}} if on else \
                {"skipped": "no outlet is switched on"}
            if failed:
                detail["notice"] = ("Headlines not read, so the last ones stay until they are three days old: "
                                    + "; ".join(f"{outlet} ({error})" for outlet, error in failed.items()) + ".")
            with publish_lock(root):
                strip.save(root, found)
                strip.publish(root, self.paths.public, registry=self.registry)
        except Exception as error:
            detail["notice"] = f"The headlines were not updated ({type(error).__name__}: {error})."
        return detail

    def news_attention(self):
        """Read the GDELT files the weekly news history still needs. Nothing that goes wrong here stops the run."""
        detail = {"skipped": "switched off (RAG_DAILY_NEWS_ATTENTION is not on)"}
        try:
            if self.reads_news_attention:
                detail = news_collect.nightly(self.paths.bundle_root / news_history.FILE, self.paths.archive, self.today,
                                              fetch=self.fetch_news_file, sleep=self.news_sleep)
        except Exception as error:
            return {"notice": f"News attention was not updated ({type(error).__name__}: {error})."[:500]}
        if self.paths.public:
            try:
                with publish_lock(self.paths.bundle_root):
                    # The setting this run was given is kept for the publishes outside it (meter.py): off shows nothing.
                    news_meter.switch(self.paths.bundle_root, on=self.reads_news_attention, now=timestamp())
                    problem = news_meter.publish(self.paths.bundle_root, self.paths.public, registry=self.registry)
            except Exception as error:
                problem = f"{type(error).__name__}: {error}"
            if problem:
                notice = f"The news meter was not published ({problem})."[:500]
                detail["notice"] = f"{detail['notice']} {notice}" if "notice" in detail else notice
        return detail

    def summarize(self):
        if self.summary_client is None:
            from openai import OpenAI
            self.summary_client = OpenAI(max_retries=0)  # a retried call would be billed but charged once
        encoding = tiktoken.encoding_for_model(MODEL)
        client = MeteredResponses(self.summary_client, self.budget, encoding)
        return {source: summarize_source(self.paths.archive, source, client, encoding)
                for source in SUMMARIZED if source in self.sources}

    def export(self):
        detail = {"passages": export_corpus(self.paths.archive, self.corpus, tiktoken.encoding_for_model(MODEL))}
        if not bundle.status(self.paths.bundle_root)["current"]:
            return detail  # nothing to compare with before the first index is served
        served = bundle.served(self.paths.bundle_root).corpus
        detail["new_passages"], notice = check_growth(
            self.paths.archive, self.corpus, served, public_publishers(self.registry), allow=self.allow_growth)
        return {**detail, "notice": notice} if notice else detail

    def keywords(self):
        return {"passages": build_keyword_index_apart(keyword_index_path(self.paths.archive), self.corpus,
                                                unless_unchanged=True)}

    def embed(self):
        metered = MeteredEmbeddings(self.budget, MODEL, tiktoken.encoding_for_model(MODEL))
        added, skipped = embed_corpus(self.chroma(), self.corpus, self.embedder, metered)
        return {"embedded": added, "already_embedded": skipped}

    def public_index(self):
        if (self.paths.bundle_root / RESTORED).exists():
            # The passages served before the restore that are no longer in the archive would be deleted from the
            # collection, but stay in its files, and the switch refuses to copy those. Its vectors are copied again
            # from the full collection, so nothing is paid for.
            self.close_chroma()
            drop_collection(self.paths.chroma, self.built().collection)
        return build_public(self.chroma(), self.paths.archive, self.embedder, self.registry)

    def built(self):
        """The public index the public_index step builds."""
        return bundle.Index(public_name(self.paths.archive), self.paths.chroma,
                            public_index(self.paths.archive, self.registry).collection)

    def check(self):
        """Raise CheckFailed, naming the check, unless the new public index is fit to replace the served one."""
        served = None  # nothing to compare with before the first index is served
        if bundle.status(self.paths.bundle_root)["current"]:
            served = bundle.served(self.paths.bundle_root)
        found = check_index(self.built(), served and served.corpus, registry=self.registry,
                            searches=self.sanity_searches, restored=(self.paths.bundle_root / RESTORED).exists(),
                            unread=[source for source, added in self.added.items()
                                    if "error" in added and source not in sections.WITHOUT_DOCUMENTS])
        if gone := found.get("restored_archive", {}).get("gone"):
            found["notice"] = (f"The archive was restored, and {gone:,} passages of the index served until now are not in "
                               "the new one: their publishers have replaced or removed those texts since.")
        self.close_chroma()  # the check opens one index at a time
        bundle.check_vector_index(self.built())  # as the switch does, but before anything more is paid for
        found["vector_search"], problem = check_vector_search(self.built(), served, seed=self.version)
        return Partial(found, problem) if problem else found

    @property
    def served_files(self):
        return self.paths.bundle_root / "current" / "forecasts"

    @property
    def staging(self):
        return self.paths.bundle_root / f".staging-{self.version}"

    def close_chroma(self):
        if self._chroma is not None:
            self._chroma.close()
            self._chroma = None

    def forecasts(self):
        # Release the full and public indexes before opening workbooks on the small server.
        self.close_chroma()
        self.staging.mkdir(parents=True)
        out = self.staging / "forecasts"
        try:
            problem = None
            try:
                try:
                    details = forecasts.build(self, out)
                finally:
                    self.close_chroma()  # a new report may have reopened the public collection
            except Exception as error:  # CapReached included: the index still switches, with yesterday's files
                problem = f"Explorer files not rebuilt, the served ones are kept: {type(error).__name__}: {error}"
                shutil.rmtree(out, ignore_errors=True)
                details = {"kept_previous": forecasts.keep_previous(self.paths.bundle_root / "current", out)}
                self.not_rebuilt = {"explorer", "forecast_changes"}
            shutil.rmtree(out.with_name(out.name + ".partial"), ignore_errors=True)
            for section in forecasts.ECONOMY_PAGES:
                if economy_problem := forecasts.build_economy(self, out, section):
                    problem = "; ".join(filter(None, (problem, economy_problem)))
                    self.not_rebuilt = self.not_rebuilt | {section}
            forecasters_problem, left_out = forecasts.build_forecasters(self, out)
            if forecasters_problem:
                self.not_rebuilt = self.not_rebuilt | {"forecasters"}
            problem = "; ".join(filter(None, (problem, forecasters_problem, left_out))) or None
            details["documents"] = documents.write_documents(
                self.built(), out, self.today, self.registry, since=last_published(self.paths.records))
            if news_problem := self.write_news(out, details):
                problem = "; ".join(filter(None, (problem, news_problem)))
            try:
                self.changed = sections.write_change_dates(out, self.served_files, timestamp())
            except Exception as error:  # only words on the pages: the index still switches
                details["notice"] = f"When the pages' sections changed was not worked out ({type(error).__name__}: {error})."
            self.forecasts_sha256 = bundle.forecast_digest(self.staging)
            return Partial(details, problem) if problem else details
        except BaseException:
            shutil.rmtree(self.staging, ignore_errors=True)
            raise

    def write_news(self, out, details):
        """Stage the news list; what went wrong, or None. The index still switches without it, with the served list,
        and the next night takes over what this one would have listed (news.FAILED)."""
        root = self.paths.bundle_root
        try:
            served = bundle.served(root).corpus if bundle.status(root)["current"] else None
            details["news"] = news.write_news(self.built(), self.paths.archive, out, published_runs(self.paths.records),
                                              self.today, self.registry, served=served, built_at=timestamp())
        except Exception as error:
            (out / news.NEWS).unlink(missing_ok=True)
            if (kept := self.served_files / news.NEWS).is_file():
                shutil.copyfile(kept, out / news.NEWS)
            details[news.FAILED] = True
            self.not_rebuilt = self.not_rebuilt | {"news"}
            return f"The news list was not rebuilt, the served one is kept: {type(error).__name__}: {error}"

    def explanations(self):
        """Prepare the staged cards' explanations. Nothing that goes wrong here stops the switch."""
        if not self.prepares_explanations:
            return {"skipped": "switched off (RAG_DAILY_EXPLANATIONS is not on)"}
        if self.run_store is None:
            return {"skipped": "no run store was given"}
        if not (self.staging / "forecasts" / "cards.json").is_file():
            return {"skipped": "no cards are staged"}
        try:
            # Imported here: they load the assistant, which no other step needs.
            from scripts.daily.explanations import prepare_explanations
            from scripts.indexing.embeddings import article_embedder
            from scripts.rag_assistant.research_agent.runner import run_question
            index = public_index(self.paths.archive, self.registry)
            detail, problem = prepare_explanations(
                self.staging / "forecasts", self.paths.archive, index, self.run_store, self.explanations_cap,
                answer=self.assistant or run_question,
                withheld=lambda: permissions(self.paths.bundle_root, self.registry).withheld_publishers(),
                open_collection=lambda: self.chroma().get_collection(
                    index.collection, embedding_function=self.embedder or article_embedder()))
        except Exception as error:
            detail, problem = {}, f"Explanations not prepared: {type(error).__name__}: {error}"
        finally:
            self.close_chroma()
        self.forecasts_sha256 = bundle.forecast_digest(self.staging)  # the cards now name their answers
        return Partial(detail, problem) if problem else detail

    def events(self):
        """List the dated events that wait for Karim's yes or no, and stage the approved ones that still check out for
        the pages. Nothing that goes wrong here stops the switch."""
        detail, problems = {}, []
        try:
            # Imported here: the quote check loads the assistant, which no other step needs.
            from scripts.dated_events.nightly import list_candidates, write_events
        except Exception as error:
            self.without_events()
            return Partial({}, f"Dated events not listed or published: {type(error).__name__}: {error}")
        try:
            detail |= list_candidates(self.paths.archive, self.built().corpus)
        except Exception as error:
            problems.append(f"Dated events not listed: {type(error).__name__}: {error}")
        try:
            counts, dropped = write_events(self.paths.archive, self.built().corpus, self.staging / "forecasts")
            detail["approved"] = counts
            if dropped:
                problems.append("Approved dated events left out: " + "; ".join(dropped))
        except Exception as error:
            self.without_events()
            problems.append(f"Approved dated events not published: {type(error).__name__}: {error}")
        self.forecasts_sha256 = bundle.forecast_digest(self.staging)  # the switch checks the staged files against it
        return Partial(detail, "; ".join(problems)) if problems else detail

    def without_events(self):
        """The pages then show no events, rather than yesterday's unchecked ones, which come with files that were kept."""
        (self.staging / "forecasts" / "events.json").unlink(missing_ok=True)
        self.forecasts_sha256 = bundle.forecast_digest(self.staging)

    def briefing(self):
        """List what a briefing could be about tonight and make its private draft in a process of its own. Nothing that
        goes wrong here stops the switch: it is recorded, and the run ends as partial, which alerts."""
        try:
            # Imported here: the briefing's night loads the assistant, which no other step needs.
            from scripts.briefing import night, nightly, publishing
            root = self.paths.bundle_root
            then, (make_models, held) = self.briefing_next, self.paid_models(root)
            if then is None and make_models is not None:
                then = partial(night.in_own_process, make_models=make_models, store=self.paths.briefings,
                               archive=self.paths.archive, index=public_index(self.paths.archive, self.registry),
                               day=self.today, withheld=partial(night.withheld_now, root, self.registry))
            detail = nightly.brief(
                self.built(), self.paths.archive, self.paths.briefings, records=published_runs(self.paths.records),
                served=bundle.served(root).corpus if bundle.status(root)["current"] else None, day=self.today,
                version=self.version, cutoff=datetime.now(UTC), registry=self.registry,
                perms=permissions(root, self.registry), cards=self.staging / "forecasts" / "cards.json",
                publishing=publishing.described(root), then=then, held=held)
            if detail.get("briefing") and (ended := self.trial_ended(root)):
                detail["notice"] = ended
        except Exception as error:
            return Partial({}, f"Briefing not made: {type(error).__name__}: {error}")
        problems = list(detail.get("briefing", {}).get("problems") or ())  # a failed night, or a question that failed
        if problem := self.publish_briefing(detail):
            problems.append(problem)
        if problems:
            return Partial(detail, "Briefing: " + "; ".join(problems))
        return detail

    def paid_models(self, root):
        """(what makes the briefing's models, or None to call none; why none are called). While publishing is off the
        nights are trials, which end by themselves (scripts/briefing/trials.py: over)."""
        from scripts.briefing import models, nightly, trials  # with the step's other briefing imports
        if self.briefing_models is not None:
            return self.briefing_models, None
        if self.briefing_since is None:
            return None, nightly.HELD
        if not briefing_publishing.is_on(root) and (
                over := trials.over(self.paths.briefings, self.briefing_since, self.today)):
            return None, f"held: {over}"
        return models.make_models, None

    def trial_ended(self, root):
        """What the email of the trial's last night says, or None on any other: the nights after it make none."""
        from scripts.briefing import trials
        if self.briefing_since is None or briefing_publishing.is_on(root):
            return None
        over = trials.over(self.paths.briefings, self.briefing_since, self.today + timedelta(1))
        return over and (f"Daily briefing: {over}. Read and mark them on the dashboard. No more are written until "
                         "publishing is on or a new trial begins (site.sh briefing-trials-on).")

    def publish_briefing(self, detail):
        """Publish tonight's draft if publishing is on, and say how the night went for the pages' briefing section:
        updated when a briefing was published, failed when the night failed or was capped, held when it had no models to
        call (and whenever publishing is off: write_status), and otherwise nothing new (the list was quiet, or nothing
        picked was left after checking). Returns a problem."""
        from scripts.briefing import published  # with the step's other briefing imports
        made = detail.get("briefing") or {}
        self.briefing_failed = made.get("state") in ("failed", "capped")
        self.briefing_held = bool(detail.get("next"))  # the briefing's models are off
        root = self.paths.bundle_root
        try:
            if made.get("state") == published.DRAFTED:
                detail["published"] = published.publish_night(root, self.paths.briefings, self.version,
                                                              self.paths.archive, published_at=timestamp(),
                                                              registry=self.registry)
                if detail["published"]["published"]:
                    self.changed = self.changed | {"briefing"}
            if self.paths.public:  # at once, so the briefing opens while the rest of the run goes on
                with publish_lock(root):
                    published.write_public(root, self.paths.public)
            if skipped := published.skipped(root):  # left out of the public copy; the rest is published
                detail["skipped_briefings"] = skipped
                return f"left out of the public copy: {', '.join(f'{s['file']} ({s['problem']})' for s in skipped)}"
        except Exception as error:
            self.briefing_failed = True
            return f"not published: {type(error).__name__}: {error}"
        return None

    def switch(self):
        """Serve the public index just built, once its staged copy matches its manifest; until then nothing changes."""
        root, staging = self.paths.bundle_root, self.staging
        try:
            index = self.built()
            manifest = bundle.describe(index, self.version)
            bundle.stage(index, staging)
            # Image rollback must still be able to parse the original manifest schema.
            bundle.activate(root, staging, manifest, registry=self.registry, forecasts_sha256=self.forecasts_sha256)
            (root / RESTORED).unlink(missing_ok=True)  # the served index is now one built from the restored archive
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        try:  # the new index is served now, so a failure here must not mark the run failed
            self.coverage = coverage(self.paths)
        except Exception as error:
            self.coverage = {"error": f"{type(error).__name__}: {error}"}
        detail = {"bundle": manifest.version, "passages": manifest.passage_count, "publishers": list(manifest.publishers)}
        if lines := self.quiet_sources():
            detail["notice"] = " ".join(lines)
        if self.paths.public:
            try:
                detail["published_files"] = len(publish(root, self.paths.public, registry=self.registry))
            except Exception as error:
                detail["notice"] = " ".join([*lines, "The pages' files were not published; the next start of the site "
                                             f"publishes them ({type(error).__name__}: {error})."])
        return detail

    def quiet_sources(self):
        """The sources read tonight that have released nothing for too long, told like a collector's notes. The new index
        is served by now, so nothing that goes wrong here fails the run."""
        try:
            read = [source for source in self.sources if "error" not in self.added.get(source, {})]
            last = max(published_runs(self.paths.records), key=lambda record: datetime.fromisoformat(record["ended_at"]),
                       default={"day": self.today.isoformat()})
            return untold(self.today, quiet(self.coverage, read, self.today),
                          quiet(last.get("coverage") or {}, read, date.fromisoformat(last["day"])))
        except Exception as error:
            return [f"No check was made for sources that have gone quiet ({type(error).__name__}: {error})."]


def clear_stale_staging(root):
    """Remove what a run killed before its cleanup (out of memory, a timeout) left staged. Only one run holds the
    archive at a time, so no other run is staging meanwhile."""
    for folder in Path(root).glob(".staging-*"):
        shutil.rmtree(folder, ignore_errors=True)


def ended_runs(records):
    """The records of the runs that ended, in no order. A run's record is saved before the next run starts, so a run
    never finds itself."""
    found = []
    for path in Path(records).glob("*.json"):
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if record.get("ended_at"):
            found.append(record)
    return found


def published_runs(records):
    """The records of the runs that served their index, in no order."""
    return [record for record in ended_runs(records) if record.get("status") in PUBLISHED]


def untold(today, notes, before):
    """The notes for the night's email. One that stands, so that the last run had it too, is told again only on Mondays:
    one that lasts for weeks does not make every night's email look the same."""
    return notes if today.weekday() == 0 else [note for note in notes if note not in before]


def noted(records, today, source, notes):
    """What a source's collector wants seen, with the notice for the night's email."""
    new = untold(today, notes, last_notes(records, source))
    return {"notes": notes, **({"notice": f"{source}: {' '.join(new)}"} if new else {})}


def last_notes(records, source):
    """What a source's collector noted when it was last read."""
    reads = [(datetime.fromisoformat(record["ended_at"]), record["added"][source]) for record in ended_runs(records)
             if "error" not in (record.get("added") or {}).get(source, {"error": None})]
    return max(reads, key=lambda read: read[0])[1].get("notes", []) if reads else []


def last_published(records):
    """When the last run that served its index ended, or None before the first."""
    return max((datetime.fromisoformat(record["ended_at"]) for record in published_runs(records)), default=None)


def coverage(paths):
    """Per publisher in the served index: the latest release date it holds, the latest without the downloads of whole data
    series, which are dated the day they were collected (file_dates.py), and the date collection has reached."""
    served = bundle.served(paths.bundle_root)
    with closing(sqlite3.connect(paths.archive)) as db:
        through = dict(db.execute("SELECT source_id, through_date FROM source_refresh_state"))
        series = [snapshot for snapshot, in db.execute(
            "SELECT id FROM snapshots WHERE url IN (SELECT url FROM source_assets WHERE kind = ?)", (SERIES_KIND,))]
    with closing(sqlite3.connect(served.corpus)) as db:
        latest = dict(db.execute("SELECT source_id, max(published_on) FROM releases GROUP BY source_id"))
        besides = dict(db.execute("SELECT source_id, max(published_on) FROM releases WHERE snapshot_id NOT IN "
                                  "(SELECT value FROM json_each(?)) GROUP BY source_id", (json.dumps(series),)))
    return {source: {"latest_release": latest[source], "latest_besides_series": besides.get(source),
                     "collected_through": through.get(source)}
            for source in sorted(latest)}


@contextmanager
def take_archive(archive, record, sleep):
    """Hold the writer lock with the archive not checked out, waiting while the Mac has it checked out.

    The wait is recorded. A check-out older than checkout.STALE_AFTER raises StaleCheckout and is left in place:
    only Karim knows whether that refresh is still running. The writer lock taken while a check-out file exists
    means the Mac is writing that file or checking in, so the run waits then too; with no check-out it means
    another daily run, and this one stops (Busy).
    """
    lock = writer_lock(archive)
    while True:
        try:
            take_writer_lock(lock, archive)
        except Busy:
            held = current_checkout(archive)
            if held is None:
                raise
        else:
            held = current_checkout(archive)
            if held is None:
                break
            lock.release()
        if is_stale(held):
            raise StaleCheckout(held)
        print(f"The archive is {describe(held)}; waiting.", flush=True)
        sleep(WAIT_POLL_SECONDS)
        waited = record.get("waited_for_checkout", {}).get("seconds", 0) + WAIT_POLL_SECONDS
        record["waited_for_checkout"] = {"holder": held["holder"], "checked_out_at": held["checked_out_at"],
                                         "seconds": waited}
    try:
        yield
    finally:
        lock.release()


def run_step(step, entry):
    """Run one step and put its outcome in its entry. Only what ends the whole run, such as Ctrl-C, is raised."""
    try:
        detail = step()
    except CapReached as error:
        entry.update(outcome="capped", error=str(error))
    except (Exception, SystemExit) as error:  # summarizing exits when the archive lacks its table
        entry.update(outcome="failed", error=f"{type(error).__name__}: {error}",
                     where=traceback.format_exc(limit=-3).splitlines()[-8:])
        if isinstance(error, CheckFailed):
            entry["failed_check"] = error.check
    except BaseException as error:
        entry["error"] = f"{type(error).__name__}: {error}"
        raise
    else:
        if isinstance(detail, Partial):
            entry.update(outcome="partial", detail=detail.detail, error=detail.error)
        else:
            entry.update(outcome="ok", detail=detail)
            del entry["error"]


def run(steps, *, sleep=time.sleep, on_step=lambda record: None):
    """Run every step in order, stopping at the first failure or at the spend cap, and save the record.

    Returns the record, whose status is succeeded, failed, capped or blocked. The run first waits while the archive
    is checked out (`take_archive`). The record is saved even if the run is interrupted, which it then reports as
    such, or blocked by a stale check-out. It is also saved as each step starts, and handed to on_step, so a run killed
    for memory leaves what the steps before it took, and names the step it was killed in.
    """
    record = {"version": steps.version, "day": steps.today.isoformat(), "started_at": datetime.now(UTC).isoformat(),
              "status": "interrupted", "machine": machine(), "steps": []}
    busy = False
    try:
        with take_archive(steps.paths.archive, record, sleep):
            # Read once the archive is held, so a run that ended just before this one is counted.
            steps.paths.records.mkdir(parents=True, exist_ok=True)
            steps.budget = Budget(steps.spend_cap, spent_on(steps.paths.records, steps.today),
                                  journal=steps.paths.records / f"{steps.version}{JOURNAL}", day=steps.today.isoformat())
            clear_stale_staging(steps.paths.bundle_root)  # first, since the steps before staging need the disk too
            failed = False
            for name in STEPS:
                if failed:
                    record["steps"].append({"step": name, "outcome": "not run"})
                    continue
                print(f"Daily run {steps.version}: {name}.", flush=True)
                entry = {"step": name, "outcome": "interrupted", "error": KILLED}
                record["steps"].append(entry)
                save_progress(steps, record, on_step)
                with measured(entry, steps.paths.archive.parent):  # the index is on the same disk
                    run_step(getattr(steps, name), entry)
                failed = entry["outcome"] in ("failed", "capped")
            outcomes = [entry["outcome"] for entry in record["steps"]]
            record["status"] = next((status for status in ("capped", "failed", "partial") if status in outcomes),
                                    "succeeded")
            if not failed:
                record["coverage"] = steps.coverage
    except StaleCheckout as error:
        record.update(status="blocked", error=str(error),
                      blocked_by={**error.held, "stale": True, "hours": round(age(error.held).total_seconds() / 3600, 1)})
    except Busy:
        # Another daily run is writing and keeps its own record; one that waited first records that it gave up.
        busy = "waited_for_checkout" not in record
        record.update(status="busy", error="Another daily run took the archive after the check-in.")
        raise
    finally:
        if not busy:
            write_status(steps, record)
            save(steps, record)
    return record


def write_status(steps, record):
    """Tell the pages how the run went for each section. A failure here is noted and changes nothing else."""
    if not steps.paths.public:
        return
    try:
        # By what is served, not by the run's status: one interrupted after its switch did publish. And by what the
        # pages read: an index switched to whose files were not published is not shown yet, so the dates are those of
        # the publication they still read, and a page says updated once a start has published the files.
        served = steps.served_files
        published = bundle.status(steps.paths.bundle_root)["current"] == steps.version
        if published and (shown := pointed(steps.paths.public)["version"]) is not None \
                and not shown.startswith(re.sub("[^A-Za-z0-9]+", "-", steps.version) + "-"):
            published, served = False, Path(steps.paths.public) / FORECASTS / shown
        sections.write_status(steps.paths.public, served, added=steps.added, checked_at=steps.checked_at,
                              published=published, changed=steps.changed,
                              not_rebuilt=steps.not_rebuilt | ({"briefing"} if steps.briefing_failed else set()),
                              held={"briefing"} if steps.briefing_held
                              or not briefing_publishing.is_on(steps.paths.bundle_root) else set())
    except Exception as error:
        record["notice"] = f"The pages' status file was not written ({type(error).__name__}: {error})."


def save(steps, record):
    record["ended_at"] = datetime.now(UTC).isoformat()
    write_record(steps, record)


def save_progress(steps, record, on_step):
    """Keep the record of a run still going. It has no end, and failing to keep it does not stop the run."""
    try:
        write_record(steps, record)
        on_step(record)
    except Exception as error:
        print(f"Could not save the run's progress: {type(error).__name__}: {error}", file=sys.stderr, flush=True)


def write_record(steps, record):
    record["added"] = steps.added
    if steps.budget is not None:
        record["spend"] = steps.budget.record()
    steps.paths.records.mkdir(parents=True, exist_ok=True)
    path = steps.paths.records / f"{steps.version}.json"
    # Renamed into place: a run killed while writing leaves its previous record whole.
    unfinished = path.with_suffix(".partial")
    unfinished.write_text(json.dumps(record, indent=2, default=str))
    unfinished.replace(path)
