"""Rerank candidate passages for a query with Cohere."""

import math
import os
from functools import lru_cache

import cohere

from scripts import gateway

RERANK_MODEL = "rerank-v5.0-pro"
# Fused passages sent to Cohere, by the live agent and the retrieval eval alike. A wider pool lets the
# reranker recover passages that keyword and vector ranks both placed low; every passage sent is billed.
RERANK_CANDIDATES = 40
# Seconds per request. The client already retries 408, 409, 429 and 5xx responses twice with backoff,
# but its default timeout of 300 seconds lets one stalled request hold up a search for five minutes.
RERANK_TIMEOUT = 30
# Without the gateway a reply says what was billed, not what it cost, so it is priced here (docs/gateway.md). Rerank 5 is
# billed by the token, at $0.05 per million for Pro (https://cohere.com/blog/rerank-5, read 2026-12-24); a new
# RERANK_MODEL needs its own price.
USD_PER_MILLION_TOKENS = 0.05
# Older rerankers are billed by the search, of up to 100 documents. This price is also what a caller sets aside before a
# search: it buys 50,000 tokens, and forty of the longest passages with the longest query seen come to about 22,000.
DOCUMENTS_PER_UNIT = 100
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
    call's cost goes to the run's meter: the gateway's figure through it, else `billed_usd`'s estimate.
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
        gateway.charge("rerank", RERANK_MODEL, billed_usd(billing, query, request["documents"], price), "estimate")
    positions = [row.index for row in response.results]
    if len(positions) != limit or len(set(positions)) != limit or any(not 0 <= i < len(refs) for i in positions):
        raise RerankError("Cohere returned an incomplete or invalid ranking.")
    return [refs[i] for i in positions], units


def billed_usd(billing, query, documents, search_price):
    """Dollars for one rerank: its billed tokens, else its billed search units, else the most it can have cost, so that
    the spend cap never takes a call for free. The query is billed again with every document, and a token is at least
    one byte (the 2 are for what Cohere adds to each pair). A count that cannot be right (not a number, or under one
    token a document) is not believed: it would lower the day's total or leave the question without one."""
    tokens, units = getattr(billing, "input_tokens", None), getattr(billing, "search_units", None)
    if _is_count(tokens, len(documents)):
        usd = tokens * USD_PER_MILLION_TOKENS / 1_000_000
    elif tokens is None and _is_count(units, 1):
        usd = units * search_price
    else:
        most_tokens = sum(len(query.encode()) + len(document.encode()) + 2 for document in documents)
        usd = max(math.ceil(len(documents) / DOCUMENTS_PER_UNIT) * search_price,
                  most_tokens * USD_PER_MILLION_TOKENS / 1_000_000)
    return round(usd, 9)


def _is_count(value, least):
    return isinstance(value, (int, float)) and math.isfinite(value) and value >= least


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
