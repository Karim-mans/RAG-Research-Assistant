"""The public site's API: ask a question, follow its progress and answer as a stream, fetch it by ID, read a
shared answer or the Research Assistant page's worked example, give feedback on an answer and follow the investigation, list the
shared answers, list the sources, investigate a forecast change, and a health check.

A question runs through `run_question` alone, the answering step: no judge review and no automatic
investigation or retry (those follow a visitor's feedback). Runs are answered on threads of this one process,
which holds the index's Chroma collection; beyond `max_runs` at once, a question gets a "busy" reply.

The stream sends progress steps while the run works (api/progress.py), and the answer only once the run has
finished and its citation check has passed: an `answer` event, one `claim` event per claim, then `end`.

Feedback (a reason about a finished answer) runs the assistant graph's own investigate and retry steps
(scripts/rag_assistant/graph.py) with the run store as their run location: the investigator diagnoses the run, and
at most one retry answers again with its hint. Its stream sends progress, a `diagnosis` event (the stage and what
happened), and after a retry that answered, the new answer the same way as a question's.

An investigation of a forecast change (scripts/forecasts/investigation.py) is a question the API writes from the
change's identifiers, run as a visitor's question is with the change's two checked figures and its date cutoff. An
explanation saved with the same inputs is returned instead, without a run or a question used (api/investigations.py).
"""

from contextlib import asynccontextmanager, closing
from datetime import date
from functools import cache, partial
from typing import Annotated, Literal
import json
import logging
from pathlib import Path
import secrets
import sqlite3
import threading
import traceback
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.routing import Route
from langsmith import tracing_context
from pydantic import BaseModel, StringConstraints

from scripts.deploy.bundle import served_index
from scripts.deploy.publish import FORECASTS
from scripts.forecasts.investigation import KINDS, Change, NotInvestigable, prepare
from scripts.gateway import metering
from scripts.monitoring import ModelCalls
from scripts.rag_assistant.graph import pipeline
from scripts.rag_assistant.investigator_agent.agent import agent as investigator
from scripts.rag_assistant.research_agent.agent import graph as research_graph
from scripts.rag_assistant.research_agent.runner import local_collection, run_question
from scripts.rag_assistant.research_agent.utils.question_checks import feedback_refusal, over_length
from scripts.rag_assistant.research_agent.utils.run_figures import calls_cost
from scripts.retrieval.corpus import SearchFilters
from scripts.retrieval.index import PUBLIC, named_index
from scripts.retrieval.reader import Reader
from scripts.sources.permissions import TakenOff, WithheldText, permissions

from .answer import answer_view, cited_passage, listable, may_show, run_titles, shared_view
from .config import Settings, from_environment
from .dashboard import add_dashboard
from .events import EventStore, read_only_freshness
from .investigations import current_inputs, keep_explanation, run_options, saved_explanation
from .limits import INVESTIGATIONS_PER_MINUTE, LOOKUPS_PER_MINUTE, MCP_CALLS, DailyLimit, MinuteLimit, utc_today
from .mcp import McpEndpoint, Refused, archive_reading, archive_search, publisher_list
from .progress import Channel, Progress, StopWhenTakenOff
from .provider import failure_kind
from .forecasts import PublishedFiles, dates_shown, forecast_freshness, mount_forecasts
from .served_forecasts import Outdated, ServedForecasts
from .sources import held_figures, site_sources
from .spend import SpendCap, spend_meter
from .store import RunStore
from .visitors import visitor_id

logger = logging.getLogger(__name__)

BUSY = "The assistant is busy answering other questions. Please try again shortly."
FAILED = "Something went wrong while answering this question. Please try again later."
NO_QUESTION = "No question has this ID."
NO_SHARED_ANSWER = "No shared answer has this ID."
NO_EXAMPLE = "No example answer is set."
NO_PASSAGE = "This passage cannot be shown."
# While one of EIA's data series is off the site, all text of EIA's reports is withheld (scripts/sources/permissions.py).
NOT_SHOWN = ("This answer is not shown at present: a data series was taken off this site, and the answer may rest on EIA's "
             "reports, which can state its figures.")
# Taken down by hand (api/shared.py).
TAKEN_DOWN = "This answer was taken down from this site."
UNAVAILABLE = ("EIA's reports are not available here at present, because a data series was taken off this site. Questions "
               "are answered from the other publishers.")
INVESTIGATIONS_PAUSED = ("Investigations are paused while a data series is not shown on this site, because their evidence "
                         "comes from EIA's reports.")
TAKEN_OFF = ("EIA's reports were taken off this site while this question was being answered, so it was stopped. It was not "
             "counted against today's questions.")
FEEDBACK_FAILED = "Something went wrong while looking into this answer. The answer above is unchanged."
FEEDBACK_STOPPED = ("EIA's reports were taken off this site while this answer was being looked into, so that was stopped. "
                    "The answer above is unchanged.")
NO_FEEDBACK = "Feedback can be given on a finished answer."
FEEDBACK_GIVEN = "Feedback was already given on this answer."
NO_CLARIFYING_QUESTION = "This question is not waiting for a reply."
TOO_MANY_INVESTIGATIONS = "Too many investigation requests in the last minute. Please try again in {seconds} seconds."
# The list of shared answers shows the newest this many; older ones stay open by their links.
SHARED_LIST_LENGTH = 100
CAPPED = ("You have used today's questions. You can still browse the answers others have shared, "
          "and ask again tomorrow.")
SPEND_CAPPED = ("The assistant has reached today's spending limit. You can still browse the answers others have "
                "shared, and ask again tomorrow.")
MCP_SPEND_CAPPED = ("This archive's search has reached today's spending limit for all callers. "
                    "It resets at midnight UTC.")
PROVIDER_DOWN = ("The language model the assistant relies on is not answering right now. Please try again later; "
                 "this question was not counted against today's.")
# What a visitor reads when a run failed, by the kind of provider failure that stopped it (api/provider.py).
FAILURE_MESSAGES = {"gateway_budget": SPEND_CAPPED, "provider_unavailable": PROVIDER_DOWN, "taken_off": TAKEN_OFF}


MONTH = r"^[0-9]{4}-(0[1-9]|1[0-2])$"


def capped_reply(message: str = CAPPED) -> JSONResponse:
    """The reply to a question (or feedback) refused by a daily limit; the page shows it with a link to the shared
    answers. The limits that send it are spec 4's: the visitor's (CAPPED) and the global spend cap's (SPEND_CAPPED)."""
    return JSONResponse({"status": "capped", "message": message}, status_code=429)


class Question(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Reply(BaseModel):
    reply: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class DisplayedCell(BaseModel):
    released_on: str
    file_name: str
    sheet: str
    cell: str
    value: float


class ChangeRequest(BaseModel):
    """A forecast change to investigate, by its identifiers (scripts.forecasts.investigation.Change)."""
    series_id: Annotated[str, StringConstraints(pattern=r"^[A-Z0-9_]{1,32}$")]
    target_period: Annotated[str, StringConstraints(pattern=MONTH)]
    kind: Literal[KINDS]
    from_edition: Annotated[str, StringConstraints(pattern=MONTH)]
    to_edition: Annotated[str, StringConstraints(pattern=MONTH)]
    expected_cutoff: date | None = None
    expected_cells: tuple[DisplayedCell, DisplayedCell] | None = None


class FollowUp(ChangeRequest):
    expected_cutoff: date
    expected_cells: tuple[DisplayedCell, DisplayedCell]
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class Reason(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def loaded_collection(index):
    """Open the index's Chroma collection and load its vectors with one search by a stored vector (no API call).

    Raises if a part of the index is missing or the collection is empty: without the archive or the keyword index
    a run would quietly search vectors alone.
    """
    for part in (index.archive, index.keywords):
        if not part.is_file():
            raise FileNotFoundError(f"The {index.name} index has no {part}.")
    collection = local_collection(index)
    first = collection.get(limit=1, include=["embeddings"])
    if not first["ids"]:
        raise ValueError(f"The {index.name} index's collection {index.collection} is empty.")
    collection.query(query_embeddings=first["embeddings"], n_results=1, include=[])
    return collection


def create_app(settings: Settings | None = None, *, answer=None, open_collection=None, today=None,
               spend=None, mcp_search=None) -> FastAPI:
    """Build the API. Tests pass a fake `answer` (in place of run_question), `open_collection`, a fixed `today`
    (the UTC date the visitor limit and the spend cap count on), a fake `spend` meter (api/spend.py) and a fake
    `mcp_search` (in place of api/mcp.py's archive_search, given the index and its collection)."""
    settings = settings or from_environment()
    answer = answer or run_question
    # A bundle is resolved once: this process keeps answering from it until it restarts, whatever is switched.
    index = (served_index(settings.bundle_root, settings.archive) if settings.bundle_root
             else named_index(settings.index))
    store = RunStore(settings.run_store)
    store.abandon_running()
    event_store = EventStore(settings.event_store)
    today = today or utc_today
    daily_limit = DailyLimit(settings.event_store, today=today)
    spend_cap = SpendCap(spend or spend_meter(event_store), settings.spend_cap_usd)
    if not settings.visitor_key:
        logger.warning("RAG_API_VISITOR_KEY is not set: visitor IDs last only until this process restarts.")
    visitor_key = settings.visitor_key or secrets.token_hex(32)
    # Each run holds a slot until it ends; a question that finds none free is turned away rather than queued.
    slots = threading.BoundedSemaphore(settings.max_runs)
    # The progress of runs and feedback still working, by ID; a channel is dropped once its work has finished.
    channels, feedback_channels = {}, {}
    # The MCP server searches only the public index: the one the API serves on the server, opened apart locally.
    mcp_index = index if index.name == PUBLIC.name else PUBLIC
    mcp_minute = MinuteLimit(settings.mcp_per_minute)
    investigation_minute = MinuteLimit(INVESTIGATIONS_PER_MINUTE)
    lookup_minute = MinuteLimit(LOOKUPS_PER_MINUTE)
    # The Explorer files the visitor sees, which every investigation must match (api/served_forecasts.py): the
    # published ones, else those beside the index.
    published = None
    if settings.bundle_root and "eia_steo" in index.publishers:
        published = PublishedFiles(settings.public_dir, index.chroma.parent)
    served_directory = published.directory if published else lambda: None
    served_forecasts = ServedForecasts(served_directory)

    def allowed():
        """What may be done with each data series, read for each request: switching one off needs no restart."""
        return permissions(settings.bundle_root)

    def withheld():
        """The publishers whose text may not be shown or read now."""
        return allowed().withheld_publishers()

    def on_show(entry):
        """Whether an entry's answer may be shown now: not taken down, and see api/answer.py."""
        return not entry.hidden and (entry.run is None or may_show(entry.run, withheld(), index.publishers))

    def stored(ask_id):
        """A question's entry in the run store, or None if it has none or its answer may not be shown."""
        entry = store.get(ask_id)
        return entry if entry and on_show(entry) else None

    def nothing_to_show(ask_id, message):
        """The reply to an ID whose answer cannot be shown: that it is not shown at present, or else `message`."""
        entry = store.get(ask_id)
        if entry and not on_show(entry):
            return JSONResponse({"status": "not_shown", "message": why_not_shown(ask_id)}, status_code=404)
        return JSONResponse({"status": "not_found", "message": message}, status_code=404)

    def why_not_shown(ask_id):
        entry = store.get(ask_id)
        return TAKEN_DOWN if entry and entry.hidden else NOT_SHOWN

    def while_shown(entry, events):
        """An answer's events, ended early if it may no longer be shown."""
        for event in events:
            if not on_show(entry):
                yield _sse("end", {"status": "failed", "message": NOT_SHOWN})
                return
            yield event

    mcp_daily = DailyLimit(settings.event_store, settings.mcp_per_day, today, table=MCP_CALLS)
    mcp_endpoint = McpEndpoint(lambda *request: mcp_search_once()(*request),
                               lambda: publisher_list(mcp_index, withheld=withheld),
                               archive_reading(mcp_index, withheld=withheld), lambda *call: mcp_call(*call))

    @asynccontextmanager
    async def lifespan(app):
        async with mcp_endpoint.running():
            yield

    app = FastAPI(title="RAG research assistant", lifespan=lifespan)

    @app.middleware("http")
    async def log_failures_privately(request: Request, call_next):
        # A request that raises would otherwise reach the server, which logs the error's message: it is logged here
        # without one, and the visitor gets a plain failure.
        try:
            return await call_next(request)
        except Exception as error:
            logger.error("%s %s failed: %s", request.method, request.url.path, traceback_without_message(error))
            return JSONResponse({"status": "failed", "message": FAILED}, status_code=500)

    opening = threading.Lock()

    @cache
    def open_once():
        return (open_collection or loaded_collection)(index)

    def collection():
        # Opened on the first question, then shared by every run of this process. The lock stops two first
        # questions arriving together from each loading the index.
        with opening:
            return open_once()

    mcp_opening = threading.Lock()

    def mcp_search_once():
        with mcp_opening:
            return open_mcp_once()

    @cache
    def open_mcp_once():
        # Built on the first MCP search, so a local API does not load the public index before it is needed.
        loaded = collection() if mcp_index is index else (open_collection or loaded_collection)(mcp_index)
        return mcp_search(mcp_index, loaded) if mcp_search else archive_search(mcp_index, loaded, withheld=withheld)

    def visitor(request: Request) -> str:
        """The anonymised ID of the visitor sending the request; the address itself is kept nowhere."""
        return visitor_id(request.client.host if request.client else "unknown", visitor_key)

    def mcp_call(request, kind, work):
        """One MCP call (api/mcp.py): its limits, keyed by the caller's anonymised ID as a visitor's questions are,
        then its work, metered, and one event for it, whatever came of it."""
        who, started, charged = visitor(request), perf_counter(), []
        try:
            admit_mcp(who)
            with metering(charged):
                result = work()
        except Exception as error:
            outcome = error.outcome if isinstance(error, Refused) else "error"
            event_store.record_mcp_call(who, kind, outcome, perf_counter() - started, charged)
            raise
        event_store.record_mcp_call(who, kind, "served", perf_counter() - started, charged)
        return result

    def admit_mcp(who):
        """Refuse an MCP call over the caller's limits or the spend cap."""
        if wait := mcp_minute.take(who):
            raise Refused("capped", f"This caller has made {settings.mcp_per_minute} calls in the last minute, the "
                                    f"most allowed. Try again in {wait} seconds.")
        day = mcp_daily.take(who)
        if day is None:
            raise Refused("capped", f"This caller has used today's {settings.mcp_per_day} calls, the most allowed. "
                                    "The limit resets at midnight UTC.")
        # The searches' embeddings and reranks count under the same daily cap as the site's questions: on the server
        # through the gateway's spend log, which the cap reads, and locally through the calls' events.
        if spend_cap.reached(date.fromisoformat(day)):
            mcp_daily.give_back(who, day)
            raise Refused("capped", MCP_SPEND_CAPPED)

    def run(ask_id, question, channel, visitor, day=None, clarifying=None, explanation=None, **options):
        """Answer on this thread. `day` is the day the question was counted on, handed back when the provider fails.
        `options` continue an ask after a clarifying question (`clarifying`, its run): the visitor's reply as
        `detail`, or `clarify=False` when they skipped it; or they investigate a forecast change, whose `explanation`
        inputs keep its answer for reuse."""
        try:
            try:
                saved = answer(question, index=index, collection=collection(), callbacks=[Progress(channel)],
                               withheld=withheld, **options)
            finally:
                # The run's work is done: free its slot before the outcome can show, so a visitor who asks again the
                # instant the answer appears is not told "busy" while the store and event log are still written.
                slots.release()
            if explanation:
                # Kept before the run reads as finished, so the same change asked the instant it shows is reused.
                keep_explanation(store, index, ask_id, saved, explanation)
            store.finish(ask_id, saved)
            event_store.record_run(visitor, ask_id, saved, clarifying)
        except Exception as error:
            # The visitor gets a plain message; the error, with the run's ID when it has one, goes to the log.
            run_id = getattr(error, "run_id", None)
            logger.error("Run %s (saved run %s) failed: %s", ask_id, run_id, traceback_without_message(error))
            kind = "taken_off" if isinstance(error, TakenOff) else failure_kind(error)
            if kind:
                # The provider or the switch, not the question, stopped it: the visitor did not get an answer, so it is
                # handed back, before the failure shows, so a visitor who asks again at once finds it returned.
                give_back(visitor, day)
            # The stored error starts with the kind, which picks the visitor's message (failed_message).
            store.fail(ask_id, f"{kind + ': ' if kind else ''}{type(error).__name__}: {error}", run_id)
            if kind == "gateway_budget":
                # The gateway's budget is the spend cap's backstop: the visitor reads the capped message.
                event_store.record_capped(visitor, question, kind)
            else:
                event_store.record_error(visitor, ask_id, question, error, kind, clarifying)
        finally:
            # The store holds the outcome before the channel closes, so a stream that sees it closed finds the end.
            channel.close()
            channels.pop(ask_id, None)

    def admit(who, text, question):
        """The API's share of the checks before a run, in question_checks' order: (the day the question was counted
        on, or None; the capped reply, or None).

        Over-long text is left to the length check, which refuses it at no cost, so it is not counted. Otherwise the
        visitor limit counts it, and refuses it once today's are used up, recorded under `question` with its own
        outcome. Then the global spend cap refuses it once today's spend has reached the cap, giving the visitor's
        question back. The screens and the scope check follow.
        """
        if over_length(text):
            return None, None
        day = daily_limit.take(who)
        if day is None:
            event_store.record_capped(who, question, "visitor_limit")
            return None, capped_reply()
        if spend_cap.reached(date.fromisoformat(day)):
            give_back(who, day)
            event_store.record_capped(who, question, "spend_cap")
            return None, capped_reply(SPEND_CAPPED)
        return day, None

    def give_back(who, day):
        """Return a counted question that never ran."""
        if day:
            daily_limit.give_back(who, day)

    @app.post("/api/questions", status_code=202)
    def ask(body: Question, request: Request):
        return start_run(visitor(request), body.question)

    def start_run(who, question, options=None):
        """Count a question, take a slot and answer it on its own thread: {"id": ...}, or the refusal to send."""
        day, refused = admit(who, question, question)
        if refused:
            return refused
        if not slots.acquire(blocking=False):
            give_back(who, day)
            return JSONResponse({"status": "busy", "message": BUSY}, status_code=503)
        ask_id = str(uuid4())
        channel = channels[ask_id] = Channel()
        channel.add({"step": "start"})
        try:
            store.start(ask_id, question)
            threading.Thread(target=run, args=(ask_id, question, channel, who, day), kwargs=options or {},
                             daemon=True).start()
        except BaseException:
            channels.pop(ask_id, None)
            slots.release()
            give_back(who, day)
            raise
        return {"id": ask_id}

    @app.get("/api/investigations")
    def investigations():
        """Whether a forecast change can be investigated here, which the pages ask before they offer it."""
        directory = served_directory()
        if withheld():
            return {"available": False, "message": INVESTIGATIONS_PAUSED}
        return {"available": directory is not None and (directory / "index.json").is_file()}

    @app.get("/api/notice")
    def notice():
        """What the Research Assistant cannot read at present, for its page to say; null with every series on."""
        return {"message": UNAVAILABLE if withheld() else None}

    @app.post("/api/investigations", status_code=202)
    def investigate(body: ChangeRequest, request: Request):
        """Investigate a forecast change: the prepared question with the two checked figures, searched only within
        documents published on or before the cutoff, which is also the day the run takes as today. It then runs as a
        question does, so the page follows /api/runs/{id}/events."""
        return start_investigation(body, request)

    @app.post("/api/investigations/follow-up", status_code=202)
    def follow_up(body: FollowUp, request: Request):
        return start_investigation(body, request)

    @app.post("/api/investigations/saved")
    def saved(body: ChangeRequest, request: Request):
        """The ID of the change's saved explanation, or null: what POST /api/investigations would reuse. Never starts
        a run, so the Explorer asks it for each point a visitor selects and a card without an explanation when it
        opens."""
        investigation, refused = checked_investigation(body, visitor(request), lookup_minute)
        return refused or {"id": saved_explanation(store, index, current_inputs(investigation))}

    def checked_investigation(body, who, limit):
        """(the investigation a request names, None), or (None, the refusal to send)."""
        # Before any archive read: a saved explanation or an unknown change is free, so only this bounds them.
        if wait := limit.take(who):
            return None, JSONResponse({"status": "busy", "message": TOO_MANY_INVESTIGATIONS.format(seconds=wait)},
                                      status_code=429, headers={"Retry-After": str(wait)})
        if withheld():
            # Nearly all of an investigation's evidence is EIA's, so none starts, whichever of its series is off.
            return None, JSONResponse({"status": "paused", "message": INVESTIGATIONS_PAUSED}, status_code=404)
        change = Change(body.series_id, body.target_period, body.kind, body.from_edition, body.to_edition)
        try:
            investigation = prepare_investigation(change)
            # Only a change the served Explorer files list, with the archive's figures: a partial night can leave
            # the archive ahead of the files the page shows.
            served_forecasts.check(investigation)
        except NotInvestigable as error:
            return None, JSONResponse({"status": "unknown_change", "message": str(error)}, status_code=404)
        except Outdated as error:
            return None, JSONResponse({"status": "outdated", "message": str(error)}, status_code=409)
        # The browser may still show an earlier release. Its date can reject a stale request,
        # but it can never choose the search limit or supply a figure.
        cutoff = investigation.cutoff
        changed = body.expected_cells and any(
            shown != DisplayedCell.model_validate(checked, from_attributes=True)
            for shown, checked in zip(body.expected_cells, investigation.figures, strict=True))
        if changed or (body.expected_cutoff and body.expected_cutoff.isoformat() != cutoff):
            return None, JSONResponse({"message": "This edition has changed. Reload the Explorer."}, status_code=409)
        return investigation, None

    def start_investigation(body, request):
        who = visitor(request)
        investigation, refused = checked_investigation(body, who, investigation_minute)
        if refused:
            return refused
        options = run_options(investigation)
        if isinstance(body, FollowUp):
            # New question, no previous answer and no read or write of the explanation cache.
            return start_run(who, investigation.follow_up(body.question), options)
        inputs = current_inputs(investigation)
        if reused := saved_explanation(store, index, inputs):
            return JSONResponse({"id": reused, "reused": True})
        started = start_run(who, investigation.question, {**options, "explanation": inputs})
        return {**started, "reused": False} if isinstance(started, dict) else started

    def prepare_investigation(change):
        with closing(sqlite3.connect(Path(settings.archive).resolve().as_uri() + "?mode=ro", uri=True)) as db:
            # An archive from before the forecast tables (or one never migrated) holds no change to investigate.
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'forecast_values'").fetchone():
                raise NotInvestigable("The archive has no forecast values yet.")
            return prepare(db, change)

    @app.post("/api/runs/{ask_id}/reply", status_code=202)
    def reply(ask_id: str, body: Reply, request: Request):
        """The visitor's reply to the ask's clarifying question: the question is answered again with it, on the same
        ID, so the page follows /api/runs/{ask_id}/events as for a question. The reply is checked like a question by
        the run; it does not use one of the visitor's questions (the question was counted), but is turned away once
        the day's spend has reached the cap."""
        return continue_ask(ask_id, visitor(request), {"detail": body.reply}, body.reply)

    @app.post("/api/runs/{ask_id}/skip", status_code=202)
    def skip(ask_id: str, request: Request):
        """"Answer without it": the question is answered as asked, never asked about again."""
        return continue_ask(ask_id, visitor(request), {"clarify": False}, None)

    def continue_ask(ask_id, who, options, reply):
        entry = stored(ask_id)
        if entry is None:
            return nothing_to_show(ask_id, NO_QUESTION)
        if entry.status != "finished" or entry.run.outcome != "needs_detail":
            return JSONResponse({"status": "refused", "message": NO_CLARIFYING_QUESTION}, status_code=409)
        if spend_cap.reached(today()):
            return capped_reply(SPEND_CAPPED)
        if not slots.acquire(blocking=False):
            return JSONResponse({"status": "busy", "message": BUSY}, status_code=503)
        try:
            # Checked again in the same statement that takes it, so of two replies sent at once only one runs.
            if not store.continue_ask(ask_id, reply):
                slots.release()
                return JSONResponse({"status": "refused", "message": NO_CLARIFYING_QUESTION}, status_code=409)
            channel = channels[ask_id] = Channel()
            channel.add({"step": "start"})
            # The question was counted when first asked: a provider failure now hands it back to that day.
            # The answer searches within the clarifying run's cutoff, if it had one.
            limit = {"filters": SearchFilters(published_through=entry.run.cutoff)} if entry.run.cutoff else {}
            threading.Thread(target=run, args=(ask_id, entry.run.question, channel, who, store.asked_on(ask_id)),
                             kwargs={"clarifying": entry.run, **limit, **options}, daemon=True).start()
        except BaseException:
            channels.pop(ask_id, None)
            slots.release()
            raise
        return {"id": ask_id}

    @app.get("/api/runs/{ask_id}")
    def fetch(ask_id: str):
        entry = stored(ask_id)
        if entry is None:
            return nothing_to_show(ask_id, NO_QUESTION)
        if entry.status == "running":
            return JSONResponse({"id": ask_id, "status": "running"}, status_code=202)
        if entry.status == "failed":
            return {"id": ask_id, "status": "failed", "message": failed_message(entry.error)}
        return {"id": ask_id, "status": "finished", "answer": answer_view(entry.run)}

    @app.get("/api/runs/{ask_id}/events")
    def follow(ask_id: str):
        """Server-sent events: progress while the run works, then its verified answer claim by claim, then end.

        A visitor who reconnects to a working run gets its steps so far and follows on; to a finished run, the answer.
        """
        channel = channels.get(ask_id)
        if stored(ask_id) is None:
            return nothing_to_show(ask_id, NO_QUESTION)
        return StreamingResponse(events(ask_id, channel), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    def progress(channel):
        """A channel's events; False once they end because newer streams took this one's place, not with the run."""
        for event in channel.follow() if channel else ():
            yield _sse("progress", event) if event else ": keep-alive\n\n"
        return channel is None or channel.closed

    def events(ask_id, channel):
        if not (yield from progress(channel)):
            return  # without an `end`, so the page takes it as a dropped connection
        entry = stored(ask_id)
        if entry is None:  # EIA's text was taken off the site while it ran, or the answer was
            yield _sse("end", {"status": "failed", "message": why_not_shown(ask_id)})
            return
        if entry.status != "finished":
            yield _sse("end", {"status": "failed", "message": failed_message(entry.error)})
            return
        view = answer_view(entry.run)
        yield from while_shown(entry, [*_answer_events(view), _sse("end", {"status": "finished", "kind": view["kind"]})])

    @app.get("/api/answers/{ask_id}")
    def shared(ask_id: str):
        return shared_answer(ask_id)

    @app.get("/api/example")
    def example():
        """The Research Assistant page's worked example: a real shared answer, chosen by its ID in the settings."""
        if not settings.example_answer:
            return JSONResponse({"status": "not_found", "message": NO_EXAMPLE}, status_code=404)
        return shared_answer(settings.example_answer)

    def shared_answer(ask_id):
        """A finished answer for its share link, read from the run store: nothing runs and nothing is spent.

        Only a cited answer is shared: a refusal, a declined question, a citation failure, or a run still working
        or failed reads as not found, like an unknown ID.
        """
        entry = stored(ask_id)
        view = shared_view(entry)
        if view is None:
            return nothing_to_show(ask_id, NO_SHARED_ANSWER)
        return {"id": ask_id, "answered_at": entry.finished_at, **view}

    @app.get("/api/runs/{ask_id}/citations/{ref}")
    def citation(ask_id: str, ref: str):
        """A passage the answer cited, for the citation viewer; the ref is only the request key."""
        passage = cited_passage(stored(ask_id), ref, index.publishers,
                                Reader(index.archive, index.keywords, index.publishers))
        if passage is None:
            return JSONResponse({"status": "not_found", "message": NO_PASSAGE}, status_code=404)
        return passage

    @app.post("/api/runs/{ask_id}/feedback", status_code=202)
    def give_feedback(ask_id: str, body: Reason, request: Request):
        """A thumbs-down with a reason: investigate the answer, and retry it once if the diagnosis allows."""
        # Read before the entry: an answer taken off after this stops the investigation instead.
        reading = WithheldText(withheld, steady=True)
        entry = stored(ask_id)
        if entry is None:
            return nothing_to_show(ask_id, NO_QUESTION)
        # A declined or out-of-scope question was never answered, so there is nothing to investigate; one waiting for
        # its clarifying question's reply has not been answered yet.
        if entry.status != "finished" or answer_view(entry.run)["kind"] in ("declined", "out_of_scope", "clarify"):
            return JSONResponse({"status": "not_finished", "message": NO_FEEDBACK}, status_code=409)
        # The same checks as a question, in the same order; the investigate step screens it again, so a reason it
        # would decline gets the visitor's message here rather than an empty investigation.
        declined = feedback_refusal(body.reason)
        # Feedback runs the investigator and maybe a retry, so every piece counts as a question (decisions, Q12),
        # in the same order as a question: a reason the screens decline has used one, as a declined question has.
        # A capped piece is recorded under the question it would have retried, the reason being only about it.
        who = visitor(request)
        day, refused = admit(who, body.reason, entry.run.question)
        if refused:
            return refused
        if declined:
            return JSONResponse({"status": "declined", "message": declined["answer"]}, status_code=422)
        if not slots.acquire(blocking=False):
            give_back(who, day)
            return JSONResponse({"status": "busy", "message": BUSY}, status_code=503)
        feedback_id = str(uuid4())
        try:
            # One feedback per answer (the table's ask_id is unique), so a question is retried at most once.
            store.start_feedback(feedback_id, ask_id, body.reason)
        except sqlite3.IntegrityError:
            slots.release()
            give_back(who, day)
            return JSONResponse({"status": "given", "message": FEEDBACK_GIVEN}, status_code=409)
        except BaseException:
            slots.release()
            give_back(who, day)
            raise
        channel = feedback_channels[feedback_id] = Channel()
        channel.add({"step": "start"})
        try:
            threading.Thread(target=run_feedback, args=(feedback_id, who, ask_id, entry.run, body.reason, channel, reading),
                             daemon=True).start()
        except BaseException:
            feedback_channels.pop(feedback_id, None)
            slots.release()
            give_back(who, day)
            raise
        return {"id": feedback_id}

    def run_feedback(feedback_id, who, ask_id, run, reason, channel, reading):
        """`reading` is what the investigation and its retry may not read: both stop if that grows."""
        run_id = run.run_id
        # Every paid call of the feedback, for the day's spend: the investigator's, then the retry's, failed or not.
        calls, services = [], []

        def ask(*args, **options):
            try:
                saved = answer(*args, collection=collection(), callbacks=handlers[:1], withheld=reading, **options)
            except Exception as error:
                if usage := getattr(error, "usage", None):
                    calls.extend(usage.calls)
                    services.extend(usage.service_calls)
                raise
            calls.extend(saved.model_call_log or [])
            services.extend(saved.service_call_log or [])
            return saved

        try:
            # The graph's investigate and retry steps, reading and saving runs in this store. No judge grades the
            # retry (empty limits): the page shows the retry's verified answer as it is. One progress handler
            # serves both graphs: the retry's research graph also inherits the outer one, and LangChain only
            # leaves out a handler it already has when it is the same object.
            try:
                handlers = [Progress(channel), StopWhenTakenOff(reading)]
                # A retry of a clarified question answers with the visitor's reply too.
                # (A skipped one needs nothing: a retry, having a hint, never asks a clarifying question.)
                with_reply = {"detail": run.detail_reply} if run.detail_reply else {}
                workflow = pipeline(research_graph, investigator.with_config(callbacks=[ModelCalls(calls)]),
                                    index.without(reading.publishers), runs=store, limits={},
                                    ask=partial(ask, **with_reply))
                # The reason is visitor text: keep the whole graph out of automatic traces, as Studio does. The meter
                # takes what the investigator's own calls charge (scripts/gateway.py); the retry has its own.
                with tracing_context(enabled=False, parent=False), metering(services):
                    result = workflow.invoke({"run_id": run_id, "reason": reason}, {"callbacks": handlers})
            finally:
                # Freed before the outcome is stored, as for a question.
                slots.release()
            outcome, retry_run_id = feedback_outcome(result)
            retry_id = store.ask_id(retry_run_id) if retry_run_id else None
            if outcome == "retried" and retry_id is None:
                # A declined retry is not saved (as in the CLI), so there is no second answer to show.
                outcome = "kept_first"
            # A retry consumes the investigation; the graph keeps it with the first attempt.
            investigation = result.get("investigation") or (result.get("first_attempt") or {}).get("investigation")
            store.finish_feedback(feedback_id, outcome, investigation, retry_id)
            event_store.record_feedback(who, ask_id, run, reason, investigation, outcome, retry_run_id,
                                        calls_cost(calls, services))
        except Exception as error:
            logger.error("Feedback %s on run %s failed: %s", feedback_id, run_id, traceback_without_message(error))
            # The stored error starts with the kind, as a run's does.
            kind = "taken_off: " if isinstance(error, TakenOff) else ""
            store.fail_feedback(feedback_id, f"{kind}{type(error).__name__}: {error}")
            event_store.record_feedback(who, ask_id, run, reason, None, "failed",
                                        spent=calls_cost(calls, services))
        finally:
            channel.close()
            feedback_channels.pop(feedback_id, None)

    @app.get("/api/feedback/{feedback_id}/events")
    def follow_feedback(feedback_id: str):
        """Server-sent events: progress while the investigation and any retry work, then the diagnosis, then a
        retry's answer claim by claim, then end."""
        channel = feedback_channels.get(feedback_id)
        if store.feedback(feedback_id) is None:
            return JSONResponse({"status": "not_found", "message": "No feedback has this ID."}, status_code=404)
        return StreamingResponse(feedback_events(feedback_id, channel), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    def feedback_events(feedback_id, channel):
        if not (yield from progress(channel)):
            return
        entry = store.feedback(feedback_id)
        retried = entry["outcome"] == "retried"
        # A retry hidden since is not replaced by the first answer, which the visitor has rejected.
        for answer_id in (entry["ask_id"], *([entry["retry_id"]] if retried else [])):
            if stored(answer_id) is None:
                yield _sse("end", {"status": "failed", "message": why_not_shown(answer_id)})
                return
        if entry["status"] != "finished":
            yield _sse("end", {
                "status": "failed",
                "message": FEEDBACK_STOPPED if (entry["error"] or "").startswith("taken_off: ") else FEEDBACK_FAILED})
            return
        # Only the stage, a fixed vocabulary, leaves the API; the investigator's own text stays in the store.
        diagnosis = (entry["investigation"] or {}).get("diagnosis") or {}
        yield _sse("diagnosis", {"stage": diagnosis.get("stage"), "outcome": entry["outcome"]})
        end = _sse("end", {"status": "finished", "outcome": entry["outcome"]})
        if not retried:
            yield end
            return
        retry = store.get(entry["retry_id"])
        yield from while_shown(retry, [*_answer_events({**answer_view(retry.run), "id": retry.id}), end])

    @app.get("/api/answers")
    def shared_list():
        """The newest answers that pass the shared-list check (`listable`) and were not taken down
        (python -m api.shared remove): open to every visitor, capped or not."""
        left_out = withheld()
        return {"answers": [{"id": entry.id, "question": entry.run.question, "answered_at": entry.finished_at,
                             **run_titles(entry.run)}
                            for entry in store.listed(lambda e: listable(e) and may_show(e.run, left_out, index.publishers),
                                                      SHARED_LIST_LENGTH)]}

    if published:
        mount_forecasts(app, published)
    # From the bundle itself: the published copy may lack a series that is switched on again before the next restart.
    forecast_dates = forecast_freshness(index.chroma.parent / FORECASTS if published else None)

    figures = held_figures(index.chroma.parent / FORECASTS if published else None)

    @app.get("/api/sources")
    def list_sources():
        last_run, collected = read_only_freshness(settings.event_store)
        folders = (settings.bundle_root, settings.public_dir) if published else (None, None)
        return {"sources": site_sources(index, figures, *folders, collected=collected), "last_run": last_run,
                **dates_shown(forecast_dates, allowed())}

    def healthy():
        if not opening.acquire(blocking=False):
            return False
        try:
            open_once()
            return True
        except Exception:
            logger.exception("The %s index could not be loaded", index.name)
            return False
        finally:
            opening.release()

    @app.get("/api/health")
    def health():
        # Healthy only once the index is loaded, so a deploy is not healthy until it can answer. A failed load is
        # retried on the next check; the error goes to the log, not to the caller.
        # A probe never waits for a load in progress: it says unavailable at once rather than tie up a thread.
        # Each result is recorded for the dashboard's uptime.
        ok = healthy()
        event_store.record_health(ok)
        if not ok:
            return JSONResponse({"status": "unavailable", "index": index.name}, status_code=503)
        return {"status": "ok", "index": index.name}

    add_dashboard(app, settings.event_store, settings.dashboard_password, store,
                  spend_against_cap=lambda: spend_cap.against_cap(today()), archive=settings.archive,
                  bundle_root=settings.bundle_root)
    app.router.routes.append(Route("/mcp", endpoint=mcp_endpoint))
    return app


def failed_message(error: str | None) -> str:
    """The visitor's message for a failed run: a provider failure's own (FAILURE_MESSAGES), else the plain one."""
    kind = (error or "").split(":", 1)[0]
    return FAILURE_MESSAGES.get(kind, FAILED)


def traceback_without_message(error: BaseException) -> str:
    """The error's type and where it was raised, and the same for each error it was raised from, without any message:
    a message can quote the visitor's question (a provider's rejection, a validation error), which the page promises
    is kept only in the stores. The frames hold file names and source lines, never the values passed."""
    parts = []
    while error is not None:
        frames = "".join(traceback.format_tb(error.__traceback__))
        parts.append(f"{type(error).__name__}\nTraceback (most recent call last):\n{frames}".rstrip())
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return "\n... which came from ".join(parts)


def feedback_outcome(result):
    """What the graph did after the diagnosis, and the run ID of a retry that was saved."""
    kept = result.get("kept_first")
    if kept:
        # A retry that raised saved nothing; one that found no answer was saved but is not shown.
        return ("retry_failed", None) if kept.get("retry_error") else ("kept_first", kept["retry_run_id"])
    if result.get("first_attempt"):
        return "retried", result["run_id"]
    return "no_retry", None


def _answer_events(view):
    """A verified answer without its claims, then one event per claim."""
    yield _sse("answer", {**view, "claims": []})
    for claim in view["claims"]:
        yield _sse("claim", claim)


def _sse(name, data):
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
