"""Embed passages into the Chroma collection with OpenAI, directly or through the gateway (scripts/gateway.py)."""

from itertools import batched
import os
import warnings

from chromadb.utils.embedding_functions import OpenAIEmbeddingFunction
import openai

from scripts import gateway


MODEL = "text-embedding-3-small"
# Change the collection version when changing the model or chunk boundaries.
COLLECTION = "article-passages-openai-3-small-v2"
# Dollars per million tokens, from OpenAI's price list (as in scripts/daily/spend.py); prices an embedding the
# gateway did not cost.
PRICE = 0.02


class CostedEmbedder(OpenAIEmbeddingFunction):
    """Chroma's OpenAI embedder, whose calls are charged to the current run's meter.

    The request is Chroma's own, so vectors match the index. Only the HTTP client changes: a response hook reads
    each embedding call's cost. Chroma keeps the settings the collection was created with; this one only queries.
    """

    def __init__(self, *, api_key_env_var, **settings):
        # Chroma reads OPENAI_API_KEY whenever it is set, whatever api_key_env_var says; through the gateway the key
        # must be the gateway's, so it is read here and passed in.
        key = os.getenv(api_key_env_var)
        if not key:
            raise ValueError(f"The {api_key_env_var} environment variable is not set.")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)  # "api_key will not be persisted": it never should be
            super().__init__(api_key=key, api_key_env_var=api_key_env_var, **settings)
        self.api_key_env_var = api_key_env_var
        self.client = openai.OpenAI(api_key=self.api_key, base_url=self.api_base,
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
    gateway.charge("embedding", MODEL, tokens * PRICE / 1e6 if isinstance(tokens, int) else None,
                   "estimate" if isinstance(tokens, int) else None)


def article_embedder(env=os.environ):
    base_url, key_setting = gateway.openai_endpoint(env)
    return CostedEmbedder(model_name=MODEL, api_key_env_var=key_setting, api_base=base_url)


def index_passages(collection, records, before_embedding=None):
    """Embed passages that are new or whose text changed (an ID keeps its chunk, but its heading can change).

    before_embedding, if given, is called with each batch's texts before they are sent; the daily run uses it to
    price them against its spend cap, and stops by raising.
    """
    added = skipped = 0
    for batch in batched(records, 64):
        existing = collection.get(ids=[record.id for record in batch], include=["documents"])
        stored = dict(zip(existing["ids"], existing["documents"]))
        changed = [record for record in batch if stored.get(record.id) != record.text]
        if changed:
            if before_embedding:
                before_embedding([record.text for record in changed])
            collection.upsert(
                ids=[record.id for record in changed],
                documents=[record.text for record in changed],
                metadatas=[record.metadata for record in changed],
            )
        added += len(changed)
        skipped += len(batch) - len(changed)
    return added, skipped
