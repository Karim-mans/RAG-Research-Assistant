"""Run one question through the research graph and return its saved run."""

import os
from time import perf_counter

import chromadb
from langchain_core.messages import HumanMessage

from scripts.gateway import openai_endpoint
from scripts.indexing.embeddings import article_embedder
from scripts.monitoring import RetrievedContext, agent_run
from scripts.retrieval.corpus import latest_reference_months
from scripts.retrieval.dense import passage_count
from scripts.retrieval.index import FULL
from scripts.retrieval.keyword import open_catalog
from scripts.retrieval.rerank import RERANK_MODEL, rerank_passages
from scripts.security_patterns import redact_pii

from .agent import graph as research_graph
from .utils.citations import INSUFFICIENT
from .utils.models import ANSWER_MODEL, as_of_date, escalation_model, llm
from .utils.question_checks import check_scope, refusal, saved_question, settle_scope_check, start_scope_check
from .utils.saved_run import SavedRun
from .utils.states import AgentContext
from .utils.tools import executed_calls


# A retry's hint follows the question in the prompt, after this note.
RETRY_NOTE = "A review of an earlier attempt at this question suggests: "


def retry_prompt(question, hint=None):
    """The prompt the agent reads: the question, then a retry's hint when there is one."""
    return f"{question}\n\n{RETRY_NOTE}{hint}" if hint else question


def local_collection(index=None):
    """Open an index's Chroma collection (the full index's by default)."""
    index = index or FULL
    chroma = chromadb.PersistentClient(path=str(index.chroma))
    return chroma.get_collection(index.collection, embedding_function=article_embedder())


def default_scope_check(client):
    """The scope check on the default model (through the caller's client, if any), or None when turned off.

    RAG_SCOPE_CHECK=off turns it off; the offline test suite does, so no test reaches a provider by default.
    """
    if os.getenv("RAG_SCOPE_CHECK", "").lower() == "off":
        return None
    model = llm if client is None else llm.model_copy(update={"root_client": client})
    return lambda question: check_scope(question, model)


def run_question(question, *, hint=None, index=None, collection=None, client=None, model=None, filters=None,
                 callbacks=(), graph=None, escalate=False, scope_check=None, as_of=None):
    """Answer one question and return its saved run. Nothing is written: the caller decides where it goes.

    index is the SearchIndex to answer from; without one it uses the repository's full index. A collection,
    if given, is that index's collection already open. The saved run records a named index. The run summary
    covers this call only. If the run raises, the error carries the run's ID as `run_id`, so a caller can
    still name it. A retry's `hint` is added to the prompt; the length cap counts the question alone. With an
    escalation model set, a citation repair uses it, and `escalate` (the retry after an investigation) runs the
    whole question on it. `scope_check(question) -> {"verdict": ...}` replaces the default scope check (tests
    pass a fake); it reads the screened question without the hint, alongside the first search. A retry (with a
    hint) skips the default check: its question already passed one, and an out-of-scope verdict there would replace
    the first attempt's answer. `as_of` (a date or YYYY-MM-DD) is the date the agent is told is today, so "latest"
    and "this winter" are read from it; without one it is the date an evaluation pinned (models.set_as_of), else
    today. The saved run records it.
    """
    as_of = as_of_date(as_of)
    escalation = escalation_model()
    retrying = bool(escalate and escalation)
    model = escalation if retrying else model or os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL
    seen = RetrievedContext()
    started = perf_counter()
    with agent_run(model) as run:
        run.escalation_model = escalation
        run.escalated = "retry" if retrying else None
        try:
            answer = _answer(graph or research_graph, question, hint, index or FULL, collection, run, client, filters,
                             [seen, *callbacks], scope_check or (None if hint else default_scope_check(client)), as_of)
        except Exception as error:
            error.run_id = run.run_id
            raise
    # A cited passage no model call saw (a citation moved to a table row) is saved too, marked as not shown.
    seen.cited_unshown(answer.get("cited_evidence", {}))
    return SavedRun(
        run_id=run.run_id, question=saved_question(question), actual_answer=answer["answer"], answer_model=model,
        outcome=run.outcome, escalated=run.escalated, scope_check=run.scope_check, cited=answer["cited"], trace=answer["trace"], tool_calls=answer["tool_calls"],
        context=list(seen.passages.values()), model_contexts=seen.model_contexts, searches=run.searches,
        retrievals=run.retrievals, model_calls=run.usage.model_calls, calls_with_usage=run.usage.calls_with_usage,
        input_tokens=run.usage.input_tokens, output_tokens=run.usage.output_tokens, model_call_log=run.usage.calls,
        service_call_log=run.usage.service_calls,
        rerank_model=RERANK_MODEL, rerank_calls=run.rerank_calls, rerank_search_units=run.rerank_search_units,
        rerank_ms=round(run.rerank_ms, 2), archive=str(index.archive.resolve()) if index else None,
        index=index.name if index else None, as_of=as_of.isoformat(),
        elapsed_seconds=round(perf_counter() - started, 3))


def _answer(graph, question, hint, index, collection, run, client, filters, callbacks, scope_check, as_of):
    key_setting = openai_endpoint()[1]
    if client is None and not os.getenv(key_setting):
        run.outcome = "configuration_error"
        raise ValueError(f"Set {key_setting} in the project .env or environment.")
    try:
        if collection is None:
            collection = local_collection(index)
    except chromadb.errors.NotFoundError:
        run.outcome = "missing_index"
        raise
    if not question.strip():
        run.outcome = "invalid_input"
        raise ValueError("Enter a research question.")
    prompt = retry_prompt(question, hint)
    refused = refusal(question, prompt)
    if refused:
        run.outcome = refused.outcome
        return _ended(refused.answer, refused.note)
    prompt = redact_pii(prompt)
    if not passage_count(collection):
        run.outcome = "empty_index"
        return _ended(INSUFFICIENT, "The collection is empty.")
    # Without its keyword index (or its archive) an index is searched by vectors alone.
    keywords = index.keywords if index.archive.is_file() and index.keywords.is_file() else None

    # Started before the graph, so the check overlaps the first decision and search instead of delaying them.
    scope = start_scope_check(scope_check, redact_pii(question)) if scope_check else None
    context = AgentContext(collection, index.archive, client, run, keywords, filters, rerank_passages, index.publishers,
                           scope, as_of, latest_editions(keywords, as_of, index.publishers))
    result = graph.with_config(callbacks=callbacks).invoke({"messages": [HumanMessage(content=prompt)]},
                                                          context=context)
    if scope is not None and run.scope_check is None:  # the run ended without a first search
        settle_scope_check(run, scope, 0)
    evidence = result.get("evidence") or {}
    calls = [executed for message in result["messages"] for call in getattr(message, "tool_calls", None) or []
             for executed in executed_calls(call)]
    cited = result.get("cited")
    return {"answer": result["answer"], "trace": result["trace"], "tool_calls": calls, "cited": cited,
            "cited_evidence": {ref: evidence[ref] for ref in (cited or {}).get("sources", {}) if ref in evidence}}


def latest_editions(keywords, as_of, publishers):
    """Each month-tagged publisher's latest edition month on `as_of`, read from the keyword index's catalog."""
    if keywords is None:
        return None
    with open_catalog(keywords) as (_, db):
        return latest_reference_months(db, as_of, publishers)


def _ended(answer, note):
    return {"answer": answer, "trace": [note], "tool_calls": [], "cited": None}
