"""Embed passages into the Chroma collection with OpenAI."""

from itertools import batched

from chromadb.utils.embedding_functions import OpenAIEmbeddingFunction


MODEL = "text-embedding-3-small"
# Change the collection version when changing the model or chunk boundaries.
COLLECTION = "article-passages-openai-3-small-v2"


def article_embedder():
    return OpenAIEmbeddingFunction(
        model_name=MODEL, api_key_env_var="OPENAI_API_KEY", api_base="https://api.openai.com/v1"
    )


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
