"""The public site's API: ask a question, follow its progress and answer as a stream, fetch it by ID, read a
shared answer or the first page's worked example, list the shared answers, list the sources, and a health check.

A question runs through `run_question` alone, the answering step: no judge review and no automatic
investigation or retry (those follow a visitor's feedback). Runs are answered on threads of this one process,
which holds the index's Chroma collection; beyond `max_runs` at once, a question gets a "busy" reply.

The stream sends progress steps while the run works (api/progress.py), and the answer only once the run has
finished and its citation check has passed: an `answer` event, one `claim` event per claim, then `end`.
"""

from functools import cache
from typing import Annotated
import json
import logging
import threading
from uuid import uuid4

from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, StringConstraints

from scripts.rag_assistant.research_agent.runner import local_collection, run_question
from scripts.retrieval.index import named_index

from .answer import answer_view, shared_view
from .config import Settings, from_environment
from .progress import Channel, Progress
from .sources import source_list
from .store import RunStore

logger = logging.getLogger(__name__)

BUSY = "The assistant is busy answering other questions. Please try again shortly."
FAILED = "Something went wrong while answering this question. Please try again later."
NO_SHARED_ANSWER = "No shared answer has this ID."
NO_EXAMPLE = "No example answer is set."
CAPPED = ("You have used today's questions. You can still browse the answers others have shared, "
          "and ask again tomorrow.")


def capped_reply() -> JSONResponse:
    """The reply to a question (or feedback) refused by a daily limit; the page shows it with a link to the shared
    answers. The limits that send it are spec 4's."""
    return JSONResponse({"status": "capped", "message": CAPPED}, status_code=429)


class Question(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def create_app(settings: Settings | None = None, *, answer=None, open_collection=None) -> FastAPI:
    """Build the API. Tests pass a fake `answer` (in place of run_question) and `open_collection`."""
    settings = settings or from_environment()
    answer = answer or run_question
    index = named_index(settings.index)
    store = RunStore(settings.run_store)
    store.abandon_running()
    # Each run holds a slot until it ends; a question that finds none free is turned away rather than queued.
    slots = threading.BoundedSemaphore(settings.max_runs)
    # The progress of runs still working, by ask ID; a run's channel is dropped once it has finished.
    channels = {}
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
        yield _sse("answer", {**view, "claims": []})
        for claim in view["claims"]:
            yield _sse("claim", claim)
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
        view = shared_view(store.get(ask_id))
        if view is None:
            return JSONResponse({"status": "not_found", "message": NO_SHARED_ANSWER}, status_code=404)
        return {"id": ask_id, **view}

    @app.get("/api/answers")
    def shared_list():
        """The answers marked for browsing (python -m api.shared), newest first: open to every visitor, capped or not."""
        return {"answers": [{"id": entry.id, "question": entry.run.question, "answered_at": entry.finished_at}
                            for entry in store.shared() if shared_view(entry)]}

    @app.get("/api/sources")
    def list_sources():
        return {"sources": source_list(index)}

    @app.get("/api/health")
    def health():
        return {"status": "ok", "index": index.name}

    return app


def _sse(name, data):
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
