"""Run one question through the research graph and return its saved run."""

from datetime import date
import json
import os
from time import perf_counter

import chromadb
from langchain_core.messages import HumanMessage

from scripts.gateway import openai_endpoint
from scripts.indexing.chroma_store import readable
from scripts.indexing.embeddings import article_embedder
from scripts.monitoring import RetrievedContext, agent_run
from scripts.retrieval.corpus import latest_reference_months
from scripts.retrieval.dense import passage_count
from scripts.retrieval.index import FULL, served_without
from scripts.retrieval.keyword import open_catalog
from scripts.retrieval.rerank import RERANK_MODEL, rerank_passages
from scripts.security_patterns import evidence_for_model, redact_pii
from scripts.sources.permissions import WithheldText, stop_if_taken_off

from .agent import graph as research_graph
from .utils import figures as checked_figures
from .utils.citations import INSUFFICIENT, render, source_entry
from .utils.objects import CitedAnswer
from .utils.models import ANSWER_MODEL, as_of_date, escalation_model, llm
from .utils.question_checks import check_scope, refusal, saved_question, settle_scope_check, start_scope_check
from .utils.saved_run import SavedRun
from .utils.states import AgentContext
from .utils.tools import executed_calls


# A retry's hint follows the question in the prompt, after this note.
RETRY_NOTE = "A review of an earlier attempt at this question suggests: "


# The visitor's reply to a clarifying question follows the question, after this note, as the visitor's own words.
REPLY_NOTE = "Asked a clarifying question about this, the visitor replied: "


def retry_prompt(question, hint=None, detail=None):
    """The prompt the agent reads: the question, the visitor's reply to a clarifying question, then a retry's hint."""
    prompt = f"{question}\n\n{REPLY_NOTE}{detail}" if detail else question
    return f"{prompt}\n\n{RETRY_NOTE}{hint}" if hint else prompt


def local_collection(index=None):
    """Open an index's Chroma collection (the full index's by default), without letting Chroma write to it
    (chroma_store.readable): the served index is a checked bundle."""
    index = index or FULL
    chroma = chromadb.PersistentClient(path=str(readable(index.chroma, index.collection)))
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
                 callbacks=(), graph=None, escalate=False, scope_check=None, as_of=None, detail=None, clarify=True,
                 figures=None, reranker=None, withheld=frozenset, briefing=False):
    """Answer one question and return its saved run. Nothing is written: the caller decides where it goes.

    index is the SearchIndex to answer from; without one it uses the repository's full index. A collection,
    if given, is that index's collection already open. The saved run records a named index. The run summary
    covers this call only. If the run raises, the error carries the run's ID as `run_id`, so a caller can
    still name it, and its calls so far as `usage` (monitoring.ModelUsage), which were paid for. A retry's `hint` is added to the prompt; the length cap counts the question alone. With an
    escalation model set, a citation repair uses it, and `escalate` (the retry after an investigation) runs the
    whole question on it. `scope_check(question) -> {"verdict": ...}` replaces the default scope check (tests
    pass a fake); it reads the screened question without the hint, alongside the first search. A retry (with a
    hint) skips the default check: its question already passed one, and an out-of-scope verdict there would replace
    the first attempt's answer. `as_of` (a date or YYYY-MM-DD) is the date the agent is told is today, so "latest"
    and "this winter" are read from it; without one it is the date an evaluation pinned (models.set_as_of), else
    today. The saved run records it. `filters` limit every search (SearchFilters); their publication-date limit is the
    run's cutoff, which the saved run records too, so a retry and the investigator keep to it, and the prompt's latest
    editions are read on it when it comes before `as_of`.

    A question that needs a detail the visitor did not give (the scope check's needs_detail verdict) ends with a
    fixed clarifying question, outcome needs_detail. `detail` is the visitor's reply to it: the original question
    is answered with the reply in the prompt and is never asked about again. The reply passes the same checks as a
    question and is redacted the same way. `clarify=False` answers the question as asked (the visitor skipped the
    question): it already passed the scope check, so the default check is skipped, as on a retry. A reply is checked
    again, with the question, since it adds words of the visitor's to the prompt.

    `figures` are checked figures (figures.CheckedFigure, ObservedFigure or ComputedFigure, or their saved dicts)
    handed in to an investigation of a forecast change or a briefing's question: stated to the model apart from
    retrieved text, citable as figure-1, figure-2, ... with where they were read, and saved with the run (also as shown
    passages, so the investigator can open them). Figures need a cutoff, and one released or first seen after it is
    refused, both before any model call. With figures, each claim is
    labelled by what it cites (figures.label_claims) and every figure is listed with its cell among the sources.

    `client` (an OpenAI client) and `reranker` (called as rerank.rerank_passages is) replace the defaults for every
    paid call of their kind, so a caller with a budget can refuse one before it is sent.

    `withheld()` gives the publishers whose text may not be read now (scripts.sources.permissions). The run searches the
    others, records those it could not read, and raises TakenOff if text it has read is withheld before a model call.

    `briefing` asks it as the daily briefing does: quotes are whole sentences, statements keep a forecast's course and a
    source's conditions, and one that gives a figure or date its sources do not goes back once to be corrected, where
    any other run leaves it out at once.
    """
    figures = checked_figures.as_figures(figures)
    cutoff = filters.published_through if filters else None
    checked_figures.check_cutoff(figures, cutoff)
    check_scope_by_default = not hint and (clarify or detail is not None)
    # Checked STEO figures already identify the market. Keep scope screening above.
    clarify = clarify and detail is None and not hint and not figures
    as_of = as_of_date(as_of)
    escalation = escalation_model()
    retrying = bool(escalate and escalation)
    model = escalation if retrying else model or os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL
    withheld = WithheldText(withheld)
    seen = RetrievedContext()
    started = perf_counter()
    with agent_run(model) as run:
        run.escalation_model = escalation
        run.escalated = "retry" if retrying else None
        try:
            answer = _answer(graph or research_graph, question, hint, index or FULL, collection, run, client, filters,
                             [seen, *callbacks], scope_check or (default_scope_check(client) if check_scope_by_default else None), as_of, detail,
                             clarify, figures, reranker or rerank_passages, withheld, briefing)
        except Exception as error:
            error.run_id, error.usage = run.run_id, run.usage
            raise
    asked_for = run.scope_check["detail"] if run.outcome == "needs_detail" else None
    # A cited passage no model call saw (a citation moved to a table row) is saved too, marked as not shown.
    seen.cited_unshown({ref: source for ref, source in answer.get("cited_evidence", {}).items()
                        if not checked_figures.is_figure_ref(ref)})
    shown_figures = [f"[{ref}] {json.dumps(evidence_for_model(record), ensure_ascii=False)}"
                     for ref, record in checked_figures.evidence(figures).items()]
    return SavedRun(
        run_id=run.run_id, question=saved_question(question), actual_answer=answer["answer"], answer_model=model,
        outcome=run.outcome, escalated=run.escalated, scope_check=run.scope_check,
        detail_kind=asked_for, detail_reply=saved_question(detail) if detail else None, cited=answer["cited"],
        left_out=run.left_out or None, sent_back=run.sent_back or None, trace=answer["trace"], tool_calls=answer["tool_calls"],
        context=shown_figures + list(seen.passages.values()), model_contexts=seen.model_contexts, searches=run.searches,
        retrievals=run.retrievals, model_calls=run.usage.model_calls, calls_with_usage=run.usage.calls_with_usage,
        input_tokens=run.usage.input_tokens, output_tokens=run.usage.output_tokens, model_call_log=run.usage.calls,
        service_call_log=run.usage.service_calls,
        rerank_model=RERANK_MODEL, rerank_calls=run.rerank_calls, rerank_search_units=run.rerank_search_units,
        rerank_ms=round(run.rerank_ms, 2), archive=str(index.archive.resolve()) if index else None,
        index=index.name if index else None, as_of=as_of.isoformat(),
        figures=checked_figures.saved(figures), cutoff=cutoff,
        withheld=sorted(withheld.publishers) or None,
        publishers=sorted(index.publishers) if index and index.publishers is not None else None, elapsed_seconds=round(perf_counter() - started, 3))


def _answer(graph, question, hint, index, collection, run, client, filters, callbacks, scope_check, as_of, detail,
            clarify, figures, reranker, withheld, briefing):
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
    prompt = retry_prompt(question, hint, detail)
    # A reply to a clarifying question is screened as a question of its own, with the same refusals.
    refused = refusal(question, prompt) or (refusal(detail, detail) if detail else None)
    if refused:
        run.outcome = refused.outcome
        return _ended(refused.answer, refused.note)
    prompt = redact_pii(prompt)
    if not passage_count(collection):
        run.outcome = "empty_index"
        return _ended(INSUFFICIENT, "The collection is empty.")
    # Without its keyword index (or its archive) an index is searched by vectors alone.
    keywords = index.keywords if index.archive.is_file() and index.keywords.is_file() else None

    stop_if_taken_off(checked_figures.evidence(figures), withheld())
    # Started before the graph, so the check overlaps the first decision and search instead of delaying them.
    # The check reads the visitor's words (the question and any reply), without a retry's hint.
    scope = start_scope_check(scope_check, redact_pii(retry_prompt(question, detail=detail))) if scope_check else None
    # The latest editions are read on the cutoff when it comes first, so the prompt names no later edition.
    cutoff = filters and filters.published_through and date.fromisoformat(filters.published_through)
    editions_on = min(as_of, cutoff) if cutoff else as_of
    context = AgentContext(collection, index.archive, client, run, keywords, filters, reranker, index.publishers,
                           scope, as_of, clarify,
                           latest_editions(keywords, editions_on, served_without(index.publishers, withheld())),
                           tuple(figures), withheld, briefing)
    # The figures join the evidence so a claim can cite them; the model reads them in the system prompt.
    start = {"messages": [HumanMessage(content=prompt)], "evidence": checked_figures.evidence(figures)}
    try:
        result = graph.with_config(callbacks=callbacks).invoke(start, context=context)
    finally:
        if scope is not None and run.scope_check is None:  # the run ended without a first search, or raised before it
            settle_scope_check(run, scope, 0)
    evidence = result.get("evidence") or {}
    calls = [executed for message in result["messages"] for call in getattr(message, "tool_calls", None) or []
             for executed in executed_calls(call)]
    cited, answer = result.get("cited"), result["answer"]
    if figures and cited:
        cited = investigation_answer(cited, evidence, figures)
        answer = render(CitedAnswer(**cited))
    return {"answer": answer, "trace": result["trace"], "tool_calls": calls, "cited": cited,
            "cited_evidence": {ref: evidence[ref] for ref in (cited or {}).get("sources", {}) if ref in evidence}}


def investigation_answer(cited, evidence, figures):
    """A cited answer (a dict) given checked figures: each claim labelled, and every figure among the sources after
    the cited ones, so the answer shows both values being explained with their cells even when no claim cites one."""
    cited = checked_figures.label_claims(cited, evidence, figures)
    listed = {ref: source_entry(record) for ref, record in checked_figures.evidence(figures).items()}
    return {**cited, "sources": {**cited["sources"], **{ref: s for ref, s in listed.items() if ref not in cited["sources"]}}}


def latest_editions(keywords, as_of, publishers):
    """Each month-tagged publisher's latest edition month on `as_of`, read from the keyword index's catalog."""
    if keywords is None:
        return None
    with open_catalog(keywords) as (_, db):
        return latest_reference_months(db, as_of, publishers)


def _ended(answer, note):
    return {"answer": answer, "trace": [note], "tool_calls": [], "cited": None}
