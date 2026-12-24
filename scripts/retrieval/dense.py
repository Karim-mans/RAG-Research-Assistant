"""Search the Chroma collection of embedded passages."""

from dataclasses import dataclass

from .corpus import Passage


@dataclass
class DenseHit(Passage):
    vector_rank: int
    cosine: float


# Chroma scans its table to count, which takes over two seconds on 218,000 passages, and the answer changes only
# when the index is rebuilt. Each collection is counted once per process. An empty one is counted again, so an
# index built while the assistant is running is found.
_counts = {}


def passage_count(collection):
    if not _counts.get(collection.id):
        _counts[collection.id] = collection.count()
    return _counts[collection.id]


def vector_hits(collection, query, limit, ids=None, query_embedding=None, *, source_id=None, without=frozenset(),
                within=None, spare=0):
    """Rank passages by cosine similarity, within the given passage IDs or publisher, or outside the publishers in `without`.

    Restricting by IDs is much faster in Chroma than a metadata filter, which scans every record's metadata. To leave
    out only a few passages, naming all the others is slow too: `within` holds the snapshots to keep and `spare` how
    many passages the others have, so this many more results are asked for and theirs dropped.
    """
    if ids == []:
        return []
    count = min(limit + spare, passage_count(collection) if ids is None else len(ids))
    if not count:
        return []
    inputs = {"query_texts": [query]} if query_embedding is None else {"query_embeddings": [query_embedding]}
    if ids is not None:
        inputs["ids"] = ids
    elif source_id:
        inputs["where"] = {"source_id": source_id}
    elif without:
        inputs["where"] = {"source_id": {"$nin": sorted(without)}}
    response = collection.query(**inputs, n_results=count, include=["metadatas", "documents", "distances"])
    rows = zip(*(response[k][0] for k in ("ids", "documents", "metadatas", "distances")), strict=True)
    kept = [row for row in rows if within is None or row[2]["snapshot_id"] in within][:limit]
    return [DenseHit(key, text, meta, vector_rank=i, cosine=1.0 - distance)
            for i, (key, text, meta, distance) in enumerate(kept, 1)]
