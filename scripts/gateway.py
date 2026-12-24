"""Where paid model calls go, and what each one cost.

By default the chat model and embeddings go to OpenAI and reranking to Cohere, each with its own key, so local runs,
evals and the CLI need no gateway. On the server, RAG_GATEWAY_URL names the self-hosted LiteLLM gateway
(deploy/gateway/config.yaml), which holds the provider keys; the app then sends every call there with
RAG_GATEWAY_KEY. The privacy screening happens before a call is built, so the gateway receives the same screened text
the provider would.

The gateway reports each call's cost in a response header. Chat calls read it from the response; reranks and
embeddings, which run inside the search, add theirs to the run's meter (`metering`) through `charge`, as does a chat call
that is never answered, at the most it can have cost (research_agent/utils/models.py). A call the
gateway did not cost is recorded with no cost, and the run's figures estimate it from its tokens where they can
(research_agent/utils/run_figures.py).
"""

from contextlib import contextmanager
from contextvars import ContextVar
import math
import os

OPENAI_URL = "https://api.openai.com/v1"
URL_SETTING = "RAG_GATEWAY_URL"
KEY_SETTING = "RAG_GATEWAY_KEY"
# LiteLLM's header with the call's cost in dollars (litellm/proxy/common_request_processing.py, v1.113.4).
COST_HEADER = "x-litellm-response-cost"

_meter: ContextVar[list | None] = ContextVar("gateway_meter", default=None)


def gateway_url(env=os.environ):
    """The gateway's base URL without a trailing slash, or None when calls go straight to the providers."""
    url = (env.get(URL_SETTING) or "").strip().rstrip("/")
    return url or None


def openai_endpoint(env=os.environ):
    """(base URL, name of the variable holding the key) for OpenAI-style chat and embedding calls."""
    url = gateway_url(env)
    return (f"{url}/v1", KEY_SETTING) if url else (OPENAI_URL, "OPENAI_API_KEY")


def cohere_endpoint(env=os.environ):
    """(base URL or None for Cohere's own, name of the key variable) for reranking."""
    url = gateway_url(env)
    return (url, KEY_SETTING) if url else (None, "COHERE_API_KEY")


def reported_cost(headers):
    """The dollars the gateway reported for a call, or None when it reported none (no gateway, or no price)."""
    try:
        cost = float((headers or {}).get(COST_HEADER))
    except (TypeError, ValueError):
        return None
    return cost if math.isfinite(cost) and cost >= 0 else None


@contextmanager
def metering(calls: list):
    """Collect the calls charged in this context (a run and the graph steps it starts) in calls."""
    token = _meter.set(calls)
    try:
        yield calls
    finally:
        _meter.reset(token)


def charge(kind, model, cost_usd, cost_source):
    """Record one rerank, embedding or unanswered model call on the current run's meter; outside a run (ingestion,
    evals) it is dropped.

    cost_source is "gateway" (reported by it), "estimate" (priced in the app) or None (not priced).
    """
    calls = _meter.get()
    if calls is not None:
        calls.append({"kind": kind, "model": model, "cost_usd": cost_usd, "cost_source": cost_source})
