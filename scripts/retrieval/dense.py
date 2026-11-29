"""Search the Chroma collection of embedded passages."""

from dataclasses import dataclass

from .corpus import Passage


@dataclass
class DenseHit(Passage):
    vector_rank: int
    cosine: float


def vector_hits(collection, query, limit, ids=None, query_embedding=None, *, source_id=None):
    """Rank passages by cosine similarity, within the given passage IDs or publisher.

    Restricting by IDs is much faster in Chroma than a metadata filter, which scans every record's metadata.
    """
    if ids == []:
        return []
    count = min(limit, collection.count() if ids is None else len(ids))
    if not count:
        return []
    inputs = {"query_texts": [query]} if query_embedding is None else {"query_embeddings": [query_embedding]}
    if ids is not None:
        inputs["ids"] = ids
    elif source_id:
        inputs["where"] = {"source_id": source_id}
    response = collection.query(**inputs, n_results=count, include=["metadatas", "documents", "distances"])
    rows = zip(*(response[k][0] for k in ("ids", "documents", "metadatas", "distances")), strict=True)
    return [DenseHit(key, text, meta, vector_rank=i, cosine=1.0 - distance)
            for i, (key, text, meta, distance) in enumerate(rows, 1)]
