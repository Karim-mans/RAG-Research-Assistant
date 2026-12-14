"""The public site's API: ask a question, fetch its answer by ID, list the sources, and a health check.

A question runs through `run_question` alone, the answering step: no judge review and no automatic
investigation or retry (those follow a visitor's feedback). Runs are answered on threads of this one process,
which holds the index's Chroma collection; beyond `max_runs` at once, a question gets a "busy" reply.
"""

from functools import cache
from typing import Annotated
import logging
import threading
from uuid import uuid4

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StringConstraints

from scripts.rag_assistant.research_agent.runner import local_collection, run_question
from scripts.retrieval.index import named_index

from .answer import answer_view
from .config import Settings, from_environment
from .sources import source_list
from .store import RunStore

logger = logging.getLogger(__name__)

BUSY = "The assistant is busy answering other questions. Please try again shortly."
FAILED = "Something went wrong while answering this question. Please try again later."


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

    def run(ask_id, question):
        try:
            store.finish(ask_id, answer(question, index=index, collection=collection()))
        except Exception as error:
            # The visitor gets a plain message; the error, with the run's ID when it has one, goes to the log.
            run_id = getattr(error, "run_id", None)
            logger.exception("Run %s (saved run %s) failed", ask_id, run_id)
            store.fail(ask_id, f"{type(error).__name__}: {error}", run_id)
        finally:
            slots.release()

    @app.post("/api/questions", status_code=202)
    def ask(body: Question):
        if not slots.acquire(blocking=False):
            return JSONResponse({"status": "busy", "message": BUSY}, status_code=503)
        ask_id = str(uuid4())
        try:
            store.start(ask_id, body.question)
            threading.Thread(target=run, args=(ask_id, body.question), daemon=True).start()
        except BaseException:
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

    @app.get("/api/sources")
    def list_sources():
        return {"sources": source_list(index)}

    @app.get("/api/health")
    def health():
        return {"status": "ok", "index": index.name}

    return app
