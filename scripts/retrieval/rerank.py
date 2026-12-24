"""Rerank candidate passages for a query with Cohere."""

import math
import os
from functools import lru_cache

import cohere

from scripts import gateway

RERANK_MODEL = "rerank-v5.0-pro"
# Fused passages sent to Cohere, by the live agent and the retrieval eval alike. A wider pool lets the
# reranker recover passages that keyword and vector ranks both placed low; Cohere bills by search units,
# which cover up to 100 documents each.
RERANK_CANDIDATES = 40
DOCUMENTS_PER_UNIT = 100
# Seconds per request. The client already retries 408, 409, 429 and 5xx responses twice with backoff,
# but its default timeout of 300 seconds lets one stalled request hold up a search for five minutes.
RERANK_TIMEOUT = 30
# Without the gateway Cohere bills search units, not dollars, so each unit is priced here. The newest rerankers report
# no units, so a call that reports none is priced as the units its documents fill. The default is unconfirmed and set
# high so the spend cap errs on the safe side (docs/gateway.md); set the real rate in this setting.
PRICE_SETTING = "RAG_RERANK_USD_PER_SEARCH"
DEFAULT_USD_PER_SEARCH = 0.0025


class RerankError(RuntimeError):
    # The search's log entry up to the failure, filed by the caller: a failed search can still be saved with its run.
    search_log = None


class MissingKeyError(RerankError):
    """No API key, so no request was sent (and none is counted on the run)."""


def cohere_client():
    """Cohere's client, or one pointed at the gateway when RAG_GATEWAY_URL is set (scripts/gateway.py)."""
    base_url, key_setting = gateway.cohere_endpoint()
    return _client(base_url, key_setting, os.getenv(key_setting))


@lru_cache(maxsize=2)
def _client(base_url, key_setting, key):
    if not key:
        raise MissingKeyError(f"Set {key_setting} in the project .env or environment to rerank evidence.")
    return cohere.ClientV2(api_key=key, base_url=base_url, timeout=RERANK_TIMEOUT)


def rerank_passages(query, passages, client=None, *, top_n):
    """Rank a mapping of passage IDs to text for the query.

    Return the top_n IDs, best first, and the search units Cohere billed (None if it did not report them). The
    call's cost goes to the run's meter: the gateway's figure through it, else its search units priced (an estimate),
    reported or not, so that no call is taken for free by the spend cap.
    """
    if top_n < 1 or not query.strip():
        raise ValueError("Enter a question and a positive number of results.")
    if not passages:
        return [], 0
    refs = list(passages)
    limit = min(top_n, len(refs))
    request = {"model": RERANK_MODEL, "query": query, "documents": list(passages.values()), "top_n": limit}
    client = client or cohere_client()
    price = usd_per_search()  # read first, so a bad setting stops the search before Cohere bills it
    if gateway.gateway_url():
        # The raw response carries the gateway's cost header. Without a gateway there is none to read, so the plain
        # call is kept (and the fake clients of the offline tests need only .rerank).
        raw = client.with_raw_response.rerank(**request)
        response, cost = raw.data, gateway.reported_cost(raw.headers)
    else:
        response, cost = client.rerank(**request), None
    billing = getattr(getattr(response, "meta", None), "billed_units", None)
    units = getattr(billing, "search_units", None)
    if cost is not None:
        gateway.charge("rerank", RERANK_MODEL, cost, "gateway")
    else:
        billed = math.ceil(len(refs) / DOCUMENTS_PER_UNIT) if units is None else units
        gateway.charge("rerank", RERANK_MODEL, round(billed * price, 6), "estimate")
    positions = [row.index for row in response.results]
    if len(positions) != limit or len(set(positions)) != limit or any(not 0 <= i < len(refs) for i in positions):
        raise RerankError("Cohere returned an incomplete or invalid ranking.")
    return [refs[i] for i in positions], units


def usd_per_search():
    """Dollars per Cohere search unit: the setting, else the default above."""
    given = os.getenv(PRICE_SETTING) or DEFAULT_USD_PER_SEARCH
    try:
        price = float(given)
    except ValueError:
        price = math.nan
    if not math.isfinite(price) or price < 0:
        raise ValueError(f"Set {PRICE_SETTING} to dollars per search unit, 0 or more; it is {given!r}.")
    return price
