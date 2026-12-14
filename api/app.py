"""The public site's API: ask a question, follow its progress and answer as a stream, fetch it by ID, read a
shared answer or the first page's worked example, give feedback on an answer and follow the investigation, list the
sources, and a health check.

A question runs through `run_question` alone, the answering step: no judge review and no automatic
investigation or retry (those follow a visitor's feedback). Runs are answered on threads of this one process,
which holds the index's Chroma collection; beyond `max_runs` at once, a question gets a "busy" reply.

The stream sends progress steps while the run works (api/progress.py), and the answer only once the run has
finished and its citation check has passed: an `answer` event, one `claim` event per claim, then `end`.

Feedback (a reason about a finished answer) runs the assistant graph's own investigate and retry steps
(scripts/rag_assistant/graph.py) with the run store as their run location: the investigator diagnoses the run, and
at most one retry answers again with its hint. Its stream sends progress, a `diagnosis` event (the stage and what
happened), and after a retry that answered, the new answer the same way as a question's.
"""

from functools import cache, partial
from typing import Annotated
import json
import logging
import sqlite3
import threading
from uuid import uuid4

from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse
from langsmith import tracing_context
from pydantic import BaseModel, StringConstraints

from scripts.rag_assistant.graph import pipeline
from scripts.rag_assistant.investigator_agent.agent import agent as investigator
from scripts.rag_assistant.research_agent.agent import graph as research_graph
from scripts.rag_assistant.research_agent.runner import local_collection, run_question
from scripts.rag_assistant.research_agent.utils.question_checks import feedback_refusal
from scripts.retrieval.index import named_index

from .answer import answer_view
from .config import Settings, from_environment
from .progress import Channel, Progress
from .sources import source_list
from .store import RunStore

logger = logging.getLogger(__name__)

BUSY = "The assistant is busy answering other questions. Please try again shortly."
FAILED = "Something went wrong while answering this question. Please try again later."
NO_SHARED_ANSWER = "No shared answer has this ID."
NO_EXAMPLE = "No example answer is set."
FEEDBACK_FAILED = "Something went wrong while looking into this answer. The answer above is unchanged."
NO_FEEDBACK = "Feedback can be given on a finished answer."
FEEDBACK_GIVEN = "Feedback was already given on this answer."


class Question(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Reason(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def create_app(settings: Settings | None = None, *, answer=None, open_collection=None) -> FastAPI:
    """Build the API. Tests pass a fake `answer` (in place of run_question) and `open_collection`."""
    settings = settings or from_environment()
    answer = answer or run_question
    index = named_index(settings.index)
    store = RunStore(settings.run_store)
    store.abandon_running()
    # Each run holds a slot until it ends; a question that finds none free is turned away rather than queued.
    slots = threading.BoundedSemaphore(settings.max_runs)
    # The progress of runs and feedback still working, by ID; a channel is dropped once its work has finished.
    channels, feedback_channels = {}, {}
    app = FastAPI(title="RAG research assistant")

    opening = threading.Lock()

    @cache
    def open_once():
        return (open_collection or local_collection)(index)

    def collection():
        # Opened on the first question, then shared by every run of this process. The lock stops two first
        # questions arriving together from each loading the index.
        with opening:
            return open_once()

    def run(ask_id, question, channel):
        try:
            store.finish(ask_id, answer(question, index=index, collection=collection(), callbacks=[Progress(channel)]))
        except Exception as error:
            # The visitor gets a plain message; the error, with the run's ID when it has one, goes to the log.
            run_id = getattr(error, "run_id", None)
            logger.exception("Run %s (saved run %s) failed", ask_id, run_id)
            store.fail(ask_id, f"{type(error).__name__}: {error}", run_id)
        finally:
            # The store holds the outcome before the channel closes, so a stream that sees it closed finds the end.
            channel.close()
            channels.pop(ask_id, None)
            slots.release()

    @app.post("/api/questions", status_code=202)
    def ask(body: Question):
        if not slots.acquire(blocking=False):
            return JSONResponse({"status": "busy", "message": BUSY}, status_code=503)
        ask_id = str(uuid4())
        channel = channels[ask_id] = Channel()
        channel.add({"step": "start"})
        try:
            store.start(ask_id, body.question)
            threading.Thread(target=run, args=(ask_id, body.question, channel), daemon=True).start()
        except BaseException:
            channels.pop(ask_id, None)
            slots.release()
            raise
        return {"id": ask_id}

    @app.get("/api/runs/{ask_id}")
    def fetch(ask_id: str):
        entry = store.get(ask_id)
        if entry is None:
            return JSONResponse({"status": "not_found", "message": "No question has this ID."}, status_code=404)
        if entry.status == "running":
            return JSONResponse({"id": ask_id, "status": "running"}, status_code=202)
        if entry.status == "failed":
            return {"id": ask_id, "status": "failed", "message": FAILED}
        return {"id": ask_id, "status": "finished", "answer": answer_view(entry.run)}

    @app.get("/api/runs/{ask_id}/events")
    def follow(ask_id: str):
        """Server-sent events: progress while the run works, then its verified answer claim by claim, then end.

        A visitor who reconnects to a working run gets its steps so far and follows on; to a finished run, the answer.
        """
        channel = channels.get(ask_id)
        if store.get(ask_id) is None:
            return JSONResponse({"status": "not_found", "message": "No question has this ID."}, status_code=404)
        return StreamingResponse(events(ask_id, channel), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    def events(ask_id, channel):
        for event in channel.follow() if channel else ():
            yield _sse("progress", event) if event else ": keep-alive\n\n"
        entry = store.get(ask_id)
        if entry.status != "finished":
            yield _sse("end", {"status": "failed", "message": FAILED})
            return
        view = answer_view(entry.run)
        yield from _answer_events(view)
        yield _sse("end", {"status": "finished", "kind": view["kind"]})

    @app.get("/api/answers/{ask_id}")
    def shared(ask_id: str):
        return shared_answer(ask_id)

    @app.get("/api/example")
    def example():
        """The first page's worked example: a real shared answer, chosen by its ID in the settings."""
        if not settings.example_answer:
            return JSONResponse({"status": "not_found", "message": NO_EXAMPLE}, status_code=404)
        return shared_answer(settings.example_answer)

    def shared_answer(ask_id):
        """A finished answer for its share link, read from the run store: nothing runs and nothing is spent.

        Only a cited answer is shared: a refusal, a declined question, a citation failure, or a run still working
        or failed reads as not found, like an unknown ID.
        """
        entry = store.get(ask_id)
        view = answer_view(entry.run) if entry and entry.status == "finished" else None
        if view is None or view["kind"] != "answer":
            return JSONResponse({"status": "not_found", "message": NO_SHARED_ANSWER}, status_code=404)
        return {"id": ask_id, **view}

    @app.post("/api/runs/{ask_id}/feedback", status_code=202)
    def give_feedback(ask_id: str, body: Reason):
        """A thumbs-down with a reason: investigate the answer, and retry it once if the diagnosis allows."""
        entry = store.get(ask_id)
        if entry is None:
            return JSONResponse({"status": "not_found", "message": "No question has this ID."}, status_code=404)
        if entry.status != "finished" or answer_view(entry.run)["kind"] == "declined":
            return JSONResponse({"status": "not_finished", "message": NO_FEEDBACK}, status_code=409)
        # The same checks as a question; the investigate step screens it again, so a reason it would decline
        # gets the visitor's message here rather than an empty investigation.
        declined = feedback_refusal(body.reason)
        if declined:
            return JSONResponse({"status": "declined", "message": declined["answer"]}, status_code=422)
        # Spec 4: count this feedback against the visitor's daily limit here, before a slot or a model call is spent.
        if not slots.acquire(blocking=False):
            return JSONResponse({"status": "busy", "message": BUSY}, status_code=503)
        feedback_id = str(uuid4())
        try:
            # One feedback per answer (the table's ask_id is unique), so a question is retried at most once.
            store.start_feedback(feedback_id, ask_id, body.reason)
        except sqlite3.IntegrityError:
            slots.release()
            return JSONResponse({"status": "given", "message": FEEDBACK_GIVEN}, status_code=409)
        except BaseException:
            slots.release()
            raise
        channel = feedback_channels[feedback_id] = Channel()
        channel.add({"step": "start"})
        try:
            threading.Thread(target=run_feedback, args=(feedback_id, entry.run.run_id, body.reason, channel),
                             daemon=True).start()
        except BaseException:
            feedback_channels.pop(feedback_id, None)
            slots.release()
            raise
        return {"id": feedback_id}

    def run_feedback(feedback_id, run_id, reason, channel):
        try:
            # The graph's investigate and retry steps, reading and saving runs in this store. No judge grades the
            # retry (empty limits): the page shows the retry's verified answer as it is. One progress handler
            # serves both graphs: the retry's research graph also inherits the outer one, and LangChain only
            # leaves out a handler it already has when it is the same object.
            progress = Progress(channel)
            ask = partial(answer, collection=collection(), callbacks=[progress])
            workflow = pipeline(research_graph, investigator, index, runs=store, limits={}, ask=ask)
            # The reason is visitor text: keep the whole graph out of automatic traces, as Studio does.
            with tracing_context(enabled=False, parent=False):
                result = workflow.invoke({"run_id": run_id, "reason": reason}, {"callbacks": [progress]})
            outcome, retry_run_id = feedback_outcome(result)
            retry_id = store.ask_id(retry_run_id) if retry_run_id else None
            if outcome == "retried" and retry_id is None:
                # A declined retry is not saved (as in the CLI), so there is no second answer to show.
                outcome = "kept_first"
            # A retry consumes the investigation; the graph keeps it with the first attempt.
            investigation = result.get("investigation") or (result.get("first_attempt") or {}).get("investigation")
            store.finish_feedback(feedback_id, outcome, investigation, retry_id)
        except Exception as error:
            logger.exception("Feedback %s on run %s failed", feedback_id, run_id)
            store.fail_feedback(feedback_id, f"{type(error).__name__}: {error}")
        finally:
            channel.close()
            feedback_channels.pop(feedback_id, None)
            slots.release()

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
        for event in channel.follow() if channel else ():
            yield _sse("progress", event) if event else ": keep-alive\n\n"
        entry = store.feedback(feedback_id)
        if entry["status"] != "finished":
            yield _sse("end", {"status": "failed", "message": FEEDBACK_FAILED})
            return
        # Only the stage, a fixed vocabulary, leaves the API; the investigator's own text stays in the store.
        diagnosis = (entry["investigation"] or {}).get("diagnosis") or {}
        yield _sse("diagnosis", {"stage": diagnosis.get("stage"), "outcome": entry["outcome"]})
        retry = store.get(entry["retry_id"]) if entry["outcome"] == "retried" else None
        if retry:
            yield from _answer_events({**answer_view(retry.run), "id": retry.id})
        yield _sse("end", {"status": "finished", "outcome": entry["outcome"]})

    @app.get("/api/sources")
    def list_sources():
        return {"sources": source_list(index)}

    @app.get("/api/health")
    def health():
        return {"status": "ok", "index": index.name}

    return app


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
