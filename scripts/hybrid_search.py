"""Combine independent keyword and dense rankings using reciprocal rank fusion."""

from dataclasses import dataclass, replace
from datetime import date
from time import perf_counter

import bm25s

from scripts.keyword_search import TOKEN_OPTIONS, KeywordHit, keyword_hits, open_keyword_index
from scripts.passage_corpus import Passage


CANDIDATES = 20
RESULTS = 5
RRF_K = 60


@dataclass(frozen=True)
class SearchFilters:
    source_id: str | None = None
    published_from: str | None = None
    published_through: str | None = None

    def __post_init__(self):
        for value in (self.published_from, self.published_through):
            if value is not None and date.fromisoformat(value).isoformat() != value:
                raise ValueError("Use ISO publication dates (YYYY-MM-DD).")
        if self.published_from and self.published_through and self.published_from > self.published_through:
            raise ValueError("The publication start date must precede or equal the end date.")

    def snapshot_ids(self, db):
        conditions, values = [], []
        for condition, value in (("source_id = ?", self.source_id), ("published_on >= ?", self.published_from),
                                 ("published_on <= ?", self.published_through)):
            if value is not None:
                conditions.append(condition)
                values.append(value)
        if not conditions:
            return None
        sql = "SELECT snapshot_id FROM releases WHERE " + " AND ".join(conditions)
        return [row[0] for row in db.execute(sql, values)]


@dataclass
class Hit(Passage):
    keyword_rank: int | None = None
    bm25: float | None = None
    vector_rank: int | None = None
    cosine: float | None = None
    rrf: float = 0.0


@dataclass
class SearchResult:
    keyword: list[KeywordHit]
    vector: list[Hit]
    fused: list[Hit]
    keyword_ms: float | None
    vector_ms: float


def vector_hits(collection, query, limit, snapshots, query_embedding):
    if snapshots == []:
        return []
    count = min(limit, collection.count())
    if not count:
        return []
    inputs = {"query_texts": [query]} if query_embedding is None else {"query_embeddings": [query_embedding]}
    if snapshots is not None:
        inputs["where"] = {"snapshot_id": {"$in": snapshots}}
    response = collection.query(**inputs, n_results=count, include=["metadatas", "documents", "distances"])
    rows = zip(*(response[k][0] for k in ("ids", "documents", "metadatas", "distances")), strict=True)
    return [Hit(key, text, meta, vector_rank=i, cosine=1.0 - distance)
            for i, (key, text, meta, distance) in enumerate(rows, 1)]


def redundant(hit, previous):
    """Only collapse repeated source text. A split workbook row can contain different values."""
    a, b = hit.metadata, previous.metadata
    if (a["snapshot_id"], a.get("section")) != (b["snapshot_id"], b.get("section")):
        return False
    x, y = (item.text.partition("\n\n")[2] or item.text for item in (hit, previous))
    if x == y:
        return True
    if a["paragraph_end"] < b["paragraph_start"] or b["paragraph_end"] < a["paragraph_start"]:
        return False
    first, second = x.split(), y.split()
    shorter = min(len(first), len(second))
    # Drop a passage only if most of its words repeat at the shared boundary.
    for size in range(shorter, max(4, (shorter * 3 + 3) // 4) - 1, -1):
        if first[-size:] == second[:size] or second[-size:] == first[:size]:
            return True
    return False


def fuse(keyword, vector, limit):
    by_id = {h.id: Hit(h.id, h.text, h.metadata, keyword_rank=h.keyword_rank, bm25=h.bm25) for h in keyword}
    for h in vector:
        if h.id in by_id:
            by_id[h.id].vector_rank = h.vector_rank
            by_id[h.id].cosine = h.cosine
        else:
            by_id[h.id] = replace(h)
    for hit in by_id.values():
        hit.rrf = sum(1 / (RRF_K + r) for r in (hit.keyword_rank, hit.vector_rank) if r is not None)
    # Equal scores break on passage ID so repeated searches have a stable order.
    ranked = sorted(by_id.values(), key=lambda h: (-h.rrf, h.id))
    selected = []
    for hit in ranked:
        if not any(redundant(hit, prior) for prior in selected):
            selected.append(hit)
            if len(selected) == limit:
                break
    return selected


def hybrid_search(collection, query, keyword_path, *, filters=None, candidates=CANDIDATES, limit=RESULTS,
                  query_embedding=None):
    """Retrieve on both branches, retaining their raw rankings for inspection.

    With no keyword_path, legacy archives can still perform an explicitly vector-only search.
    """
    if not query.strip() or not 1 <= limit <= candidates:
        raise ValueError("Provide a question and choose 1 <= limit <= candidates.")
    snapshots, keyword, keyword_ms = None, [], None
    if keyword_path is not None:
        start = perf_counter()
        with open_keyword_index(keyword_path) as (model, db):
            snapshots = (filters or SearchFilters()).snapshot_ids(db)
            tokens = bm25s.tokenize(query, return_ids=False, **TOKEN_OPTIONS)[0]
            keyword = keyword_hits(model, db, tokens, candidates, snapshots)
        keyword_ms = (perf_counter() - start) * 1000
    elif filters and filters != SearchFilters():
        raise ValueError("Build the keyword index to use publisher or publication-date filters.")
    start = perf_counter()
    vector = vector_hits(collection, query, candidates, snapshots, query_embedding)
    vector_ms = (perf_counter() - start) * 1000
    return SearchResult(keyword, vector, fuse(keyword, vector, limit), keyword_ms, vector_ms)
