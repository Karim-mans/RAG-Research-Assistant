"""Structured run summaries for the research assistant.

Adapted to the Responses API and LangGraph from the monitoring patterns in
https://github.com/pdichone/production-course-main-code/blob/main/monitoring.py
"""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import logging
from time import perf_counter
from uuid import uuid4

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import ToolMessage
from langsmith import trace, tracing_context
from langsmith.utils import tracing_is_enabled
from openai import APIError

from scripts.gateway import metering
from scripts.retrieval.search import NO_EDITION
from scripts.security_patterns import evidence_for_model


logger = logging.getLogger("rag.monitoring")
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())
logger.setLevel(logging.INFO)
logger.propagate = False


class RetrievedContext(BaseCallbackHandler):
    """Capture the screened evidence supplied to each answer-model call."""

    raise_error = True

    def __init__(self):
        self.passages = {}
        self.model_contexts = {}

    def on_chat_model_start(self, serialized, messages, **kwargs):
        for conversation in messages:
            refs = []
            for message in conversation:
                if not isinstance(message, ToolMessage):
                    continue
                refs.extend(self.observe(json.loads(message.content)))
            self.model_contexts[f"call-{len(self.model_contexts) + 1}"] = {"ordered_evidence": refs}

    def observe(self, payload):
        refs = []
        for ref, entry in payload.items():
            if isinstance(entry, dict) and entry.get("text"):
                self.passages[ref] = f"[{ref}] {json.dumps(entry, ensure_ascii=False)}"
                refs.append(ref)
            elif ref == "message" and isinstance(entry, str) and NO_EDITION in entry:
                self.passages[entry] = entry
        return refs

    def cited_unshown(self, found):
        """Record cited passages ({ref: source}) that no model call saw, screened like the rest and marked.

        The citation check can cite a passage the model never read: a table value quoted from a PDF page's row
        cites the table passage holding that row. Saving it lets the investigator and readers of the run open it.
        """
        for ref, source in found.items():
            view = None if ref in self.passages else evidence_for_model(source)
            if view:
                self.passages[ref] = f"[{ref}] {json.dumps({**view, 'shown_to_model': False}, ensure_ascii=False)}"


@dataclass
class ModelUsage:
    """Tokens sum only calls with provider-reported usage, including tool calls.

    calls keeps one record per call (model, seconds, input, output and cached tokens, and the dollars the gateway
    reported) for the saved run; a figure that was not reported stays None. service_calls holds the run's reranks and
    embeddings with their cost (scripts.gateway.charge), apart from the model calls the counts above describe, and what a
    model call that was never answered may have cost.
    """

    model_calls: int = 0
    calls_with_usage: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    model_ms: float = 0.0
    calls: list = field(default_factory=list)
    service_calls: list = field(default_factory=list)

    @contextmanager
    def measure_call(self, model=None):
        self.model_calls += 1
        self.calls.append({"model": model, "seconds": None, "input_tokens": None, "output_tokens": None,
                           "cached_tokens": None, "cost_usd": None})
        started = perf_counter()
        try:
            yield
        finally:
            elapsed = perf_counter() - started
            self.model_ms += elapsed * 1000
            self.calls[-1]["seconds"] = round(elapsed, 3)

    def record_tokens(self, inputs, outputs, cached=None):
        """Add the reported tokens of the call measure_call just timed to the totals and to its record."""
        if isinstance(inputs, int) and isinstance(outputs, int):
            self.input_tokens += inputs
            self.output_tokens += outputs
            self.calls_with_usage += 1
            self.calls[-1].update(input_tokens=inputs, output_tokens=outputs,
                                  cached_tokens=cached if isinstance(cached, int) else None)

    def record_cost(self, dollars):
        """Keep the gateway's cost of the call measure_call just timed (None: not reported)."""
        self.calls[-1]["cost_usd"] = dollars

    def add_call(self, model, seconds, inputs, outputs, dollars=None):
        """Count a call made outside measure_call (the scope check, on its own thread). Its seconds overlap the
        run's other calls, so they stay out of model_ms."""
        self.model_calls += 1
        self.calls.append({"model": model, "seconds": seconds, "input_tokens": None, "output_tokens": None,
                           "cached_tokens": None, "cost_usd": dollars})
        self.record_tokens(inputs, outputs)

    def totals(self):
        """The counts without the per-call records, for the content-free run summary."""
        return {key: value for key, value in asdict(self).items() if key not in ("calls", "service_calls")}

    def call(self, method, **kwargs):
        with self.measure_call(kwargs.get("model")):
            response = method(**kwargs)
        usage = getattr(response, "usage", None)
        details = getattr(usage, "input_tokens_details", None)
        self.record_tokens(getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None),
                           getattr(details, "cached_tokens", None))
        return response


class ModelCalls(BaseCallbackHandler):
    """Keeps each chat-model call made under it in `calls`, as ModelUsage does: for the investigator, whose agent calls
    its model itself. A call that failed stays without tokens, so it is counted as unpriced."""

    def __init__(self, calls):
        self.calls, self.going = calls, {}

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        model = (kwargs.get("invocation_params") or {}).get("model")
        self.going[run_id] = {"model": model, "seconds": None, "input_tokens": None, "output_tokens": None,
                              "cached_tokens": None, "cost_usd": None}
        self.calls.append(self.going[run_id])

    def on_llm_end(self, response, *, run_id, **kwargs):
        usage = getattr(response.generations[0][0].message, "usage_metadata", None)
        if usage and (call := self.going.get(run_id)):
            call.update(input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"],
                        cached_tokens=(usage.get("input_token_details") or {}).get("cache_read"))


@dataclass
class AgentRun:
    model: str
    run_id: str = field(default_factory=lambda: str(uuid4()))
    # The stronger model a failure escalates to (None: off), and why this run used it: citation_repair or retry.
    escalation_model: str | None = None
    escalated: str | None = None
    outcome: str = "application_error"
    usage: ModelUsage = field(default_factory=ModelUsage)
    retrievals: int = 0
    citation_repairs: int = 0
    # The finish step asked for a citation repair; the next answer-model call is that repair.
    repair_due: bool = False
    # Asked once to search without filters before finishing with no answer or a gap; the next step must search.
    search_nudges: int = 0
    open_search_due: bool = False
    fallback: dict | None = None
    # The claims the finish step left out of the answer: [{"statement", "missing"}] (see wording.held_claims).
    left_out: list = field(default_factory=list)
    # A briefing's question: the claims that failed that check and went back for their one correction, in the same form.
    # While `correction_due`, the next answer-model call is that correction.
    sent_back: list = field(default_factory=list)
    correction_due: bool = False
    # The first search listed several parts, so every search of the run is reranked against its own query alone.
    multi_part: bool = False
    # The scope check's verdict, model tokens and seconds (see question_checks.scope_verdict); None when not run.
    scope_check: dict | None = None
    searches: dict = field(default_factory=dict)
    # The publishers of searches refused because the index holds nothing of theirs. Those never ran, so they are not
    # among the searches; only the finish step reads this, and it is not saved.
    turned_away: list = field(default_factory=list)
    bm25_ms: float | None = None
    vector_ms: float | None = None
    rerank_calls: int = 0
    rerank_search_units: float | None = 0
    rerank_ms: float = 0.0

    def record_search(self, result):
        if result.keyword_ms is not None:
            self.bm25_ms = (self.bm25_ms or 0.0) + result.keyword_ms
        self.vector_ms = (self.vector_ms or 0.0) + result.vector_ms


def summary_export_enabled():
    """Follow the configured LangSmith setting, or a caller that turns tracing on.

    A surrounding tracing_context(enabled=False) keeps prompts and evidence out of traces. It must not
    also hide the content-free summary, so a disabled context falls back to the configured setting.
    """
    return bool(tracing_is_enabled() or tracing_is_enabled({"enabled": None}))


@contextmanager
def agent_run(model):
    """Export only the summary, including early exits and failed runs."""
    started = perf_counter()
    run = AgentRun(model)
    try:
        # Keep prompts, tool arguments and evidence out of automatic graph traces.
        # The run's reranks and embeddings report their cost to its meter from inside the search.
        with tracing_context(enabled=False, parent=False), metering(run.usage.service_calls):
            yield run
    except APIError:
        run.outcome = "provider_error"
        raise
    finally:
        summary = {
            "event": "research_agent.summary", "timestamp": datetime.now(timezone.utc).isoformat(),
            "run_id": run.run_id, "model": run.model, "escalated": run.escalated, "outcome": run.outcome,
            "scope_check": (run.scope_check or {}).get("verdict"),
            "elapsed_ms": round((perf_counter() - started) * 1000, 2),
            "retrievals": run.retrievals, "citation_repairs": run.citation_repairs, "search_nudges": run.search_nudges,
            "left_out": len(run.left_out), "sent_back": len(run.sent_back),
            "rerank_calls": run.rerank_calls, "rerank_search_units": run.rerank_search_units,
            "rerank_ms": round(run.rerank_ms, 2), "bm25_ms": run.bm25_ms, "vector_ms": run.vector_ms, **run.usage.totals(),
        }
        logger.info(json.dumps(summary))
        try:
            if summary_export_enabled():
                # The summary holds counts only, so it may leave a content boundary such as Studio's.
                with tracing_context(enabled=True, parent=False), \
                     trace("research_agent.summary", inputs={}, run_id=run.run_id) as span:
                    span.end(outputs=summary)
        except Exception:
            # A telemetry outage must neither mask a failure nor discard a valid answer.
            logger.warning('{"event":"monitoring.export_failed","sink":"langsmith","run_id":"%s"}', run.run_id)
