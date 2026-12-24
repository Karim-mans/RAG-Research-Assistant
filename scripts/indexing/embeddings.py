"""Embed passages into the Chroma collection with OpenAI, directly or through the gateway (scripts/gateway.py)."""

from itertools import batched
import os
import warnings

from chromadb.utils.embedding_functions import OpenAIEmbeddingFunction
import httpx
import openai

from scripts import gateway
from scripts.daily.spend import price


MODEL = "text-embedding-3-small"
# Change the collection version when changing the model or chunk boundaries.
COLLECTION = "article-passages-openai-3-small-v2"
# How long one request may stay silent before it is sent again, at most twice: a question waits on its own, and OpenAI's
# client would allow ten minutes each time.
EMBEDDING_SECONDS = 60


class CostedEmbedder(OpenAIEmbeddingFunction):
    """Chroma's OpenAI embedder, whose calls are charged to the current run's meter.

    The request is Chroma's own, so vectors match the index. Only the HTTP client changes: a response hook reads
    each embedding call's cost. Chroma keeps the settings the collection was created with; this one only queries.
    """

    def __init__(self, *, key, api_key_env_var, **settings):
        # Chroma reads OPENAI_API_KEY whenever it is set, whatever api_key_env_var says; through the gateway the key
        # must be the gateway's, so the caller reads it and passes it in.
        if not key:
            raise ValueError(f"The {api_key_env_var} environment variable is not set.")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)  # "api_key will not be persisted": it never should be
            super().__init__(api_key=key, api_key_env_var=api_key_env_var, **settings)
        self.api_key_env_var = api_key_env_var
        self.client = openai.OpenAI(api_key=self.api_key, base_url=self.api_base,
                                    timeout=httpx.Timeout(EMBEDDING_SECONDS, connect=5),
                                    http_client=openai.DefaultHttpxClient(event_hooks={"response": [charge_embedding]}))


def charge_embedding(response):
    """Charge one embeddings response to the run's meter: the gateway's cost, else the provider's token count priced."""
    if not response.request.url.path.endswith("/embeddings") or response.status_code != 200:
        return
    cost = gateway.reported_cost(response.headers)
    if cost is not None:
        gateway.charge("embedding", MODEL, cost, "gateway")
        return
    response.read()
    try:
        tokens = response.json()["usage"]["prompt_tokens"]
    except (ValueError, KeyError, TypeError):
        tokens = None
    priced = isinstance(tokens, int)
    gateway.charge("embedding", MODEL, price(MODEL, tokens) if priced else None, "estimate" if priced else None)


def article_embedder(env=os.environ):
    base_url, key_setting = gateway.openai_endpoint(env)
    return CostedEmbedder(key=env.get(key_setting), model_name=MODEL, api_key_env_var=key_setting, api_base=base_url)


def replacing(old, new):
    """Metadata to write so that only new's keys remain: Chroma merges metadata on write, and removes a key set to None."""
    return {**dict.fromkeys(old or {}), **(new or {})}


def index_passages(collection, records, before_embedding=None):
    """Embed passages that are new or whose text changed (an ID keeps its chunk, but its heading can change).

    A passage whose text is unchanged but whose metadata changed (say an export that dates a file) gets the new
    metadata without being embedded again: the vector depends on the text alone. It counts as skipped.

    before_embedding, if given, is called with each batch's texts before they are sent; the daily run uses it to
    price them against its spend cap, and stops by raising.
    """
    added = skipped = 0
    for batch in batched(records, 64):
        existing = collection.get(ids=[record.id for record in batch], include=["documents", "metadatas"])
        stored = dict(zip(existing["ids"], existing["documents"]))
        stored_metadata = dict(zip(existing["ids"], existing["metadatas"]))
        changed = [record for record in batch if stored.get(record.id) != record.text]
        relabelled = [record for record in batch
                      if stored.get(record.id) == record.text and (stored_metadata[record.id] or {}) != record.metadata]
        if relabelled:
            collection.update(
                ids=[record.id for record in relabelled],
                metadatas=[replacing(stored_metadata[record.id], record.metadata) for record in relabelled],
            )
        if changed:
            if before_embedding:
                before_embedding([record.text for record in changed])
            collection.upsert(
                ids=[record.id for record in changed],
                documents=[record.text for record in changed],
                metadatas=[replacing(stored_metadata.get(record.id), record.metadata) for record in changed],
            )
        added += len(changed)
        skipped += len(batch) - len(changed)
    return added, skipped
