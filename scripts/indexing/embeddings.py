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


def index_passages(collection, records):
    added = skipped = 0
    for batch in batched(records, 64):
        existing = set(collection.get(ids=[record.id for record in batch], include=[])["ids"])
        missing = [record for record in batch if record.id not in existing]
        if missing:
            collection.upsert(
                ids=[record.id for record in missing],
                documents=[record.text for record in missing],
                metadatas=[record.metadata for record in missing],
            )
        added += len(missing)
        skipped += len(existing)
    return added, skipped
