"""Rerank candidate passages for a query with Cohere."""

import os
from functools import lru_cache

import cohere

RERANK_MODEL = "rerank-v5.0-pro"
# Fused passages sent to Cohere, by the live agent and the retrieval eval alike. A wider pool lets the
# reranker recover passages that keyword and vector ranks both placed low; Cohere bills by search units,
# which cover up to 100 documents each.
RERANK_CANDIDATES = 40
# Seconds per request. The client already retries 408, 409, 429 and 5xx responses twice with backoff,
# but its default timeout of 300 seconds lets one stalled request hold up a search for five minutes.
RERANK_TIMEOUT = 30


class RerankError(RuntimeError):
    # The search's log entry up to the failure, filed by the caller: a failed search can still be saved with its run.
    search_log = None


class MissingKeyError(RerankError):
    """No API key, so no request was sent (and none is counted on the run)."""


@lru_cache(maxsize=1)
def cohere_client():
    key = os.getenv("COHERE_API_KEY")
    if not key:
        raise MissingKeyError("Set COHERE_API_KEY in the project .env or environment to rerank evidence.")
    return cohere.ClientV2(api_key=key, timeout=RERANK_TIMEOUT)


def rerank_passages(query, passages, client=None, *, top_n):
    """Rank a mapping of passage IDs to text for the query.

    Return the top_n IDs, best first, and the search units Cohere billed (None if it did not report them).
    """
    if top_n < 1 or not query.strip():
        raise ValueError("Enter a question and a positive number of results.")
    if not passages:
        return [], 0
    refs = list(passages)
    limit = min(top_n, len(refs))
    response = (client or cohere_client()).rerank(model=RERANK_MODEL, query=query,
                                                  documents=list(passages.values()), top_n=limit)
    positions = [row.index for row in response.results]
    if len(positions) != limit or len(set(positions)) != limit or any(not 0 <= i < len(refs) for i in positions):
        raise RerankError("Cohere returned an incomplete or invalid ranking.")
    billing = getattr(getattr(response, "meta", None), "billed_units", None)
    return [refs[i] for i in positions], getattr(billing, "search_units", None)
