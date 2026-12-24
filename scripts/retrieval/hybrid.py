"""Combine independent keyword and dense rankings using reciprocal rank fusion."""

from dataclasses import dataclass
import json
from time import perf_counter

import bm25s

from .corpus import Passage, SearchFilters, reference_periods
from .dense import DenseHit, vector_hits
from .fusion import reciprocal_rank_fusion
from .keyword import TOKEN_OPTIONS, KeywordHit, keyword_hits, open_keyword_index


CANDIDATES = 20
RESULTS = 5
# Up to about this many spare results, asking Chroma for them is faster than naming every other passage in the index.
MOST_SPARE = 4_000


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
    vector: list[DenseHit]
    fused: list[Hit]
    keyword_ms: float | None
    vector_ms: float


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


def passage_ids(db, snapshots):
    return [key for (key,) in db.execute("SELECT id FROM passages WHERE snapshot_id IN (SELECT value FROM json_each(?))",
                                         (json.dumps(snapshots),))]


def vector_scope(db, snapshots):
    """What limits a vector search to these snapshots, as options of vector_hits: spare results when they leave out few
    passages (older copies, usually), otherwise the IDs of the passages they hold."""
    chosen = set(snapshots)
    others = [key for (key,) in db.execute("SELECT snapshot_id FROM releases") if key not in chosen]
    if len(others) < len(chosen):
        spare, = db.execute("SELECT COUNT(*) FROM (SELECT 1 FROM passages WHERE snapshot_id IN (SELECT value FROM "
                            "json_each(?)) LIMIT ?)", (json.dumps(others), MOST_SPARE + 1)).fetchone()
        if spare <= MOST_SPARE:
            return {"within": chosen, "spare": spare}
    return {"ids": passage_ids(db, snapshots)}


def fuse(keyword, vector, limit):
    by_id = {}
    keyword_ranks = {}
    vector_ranks = {}
    for h in keyword:
        keyword_ranks[h.id] = h.keyword_rank
        by_id[h.id] = Hit(h.id, h.text, h.metadata, keyword_rank=h.keyword_rank, bm25=h.bm25)
    for h in vector:
        vector_ranks[h.id] = h.vector_rank
        hit = by_id.setdefault(h.id, Hit(h.id, h.text, h.metadata))
        hit.vector_rank, hit.cosine = h.vector_rank, h.cosine
    selected = []
    for passage_id, score in reciprocal_rank_fusion(keyword_ranks, vector_ranks):
        hit = by_id[passage_id]
        hit.rrf = score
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
    filters = filters or SearchFilters()
    keyword, keyword_ms, periods = [], None, {}
    scope = {"source_id": filters.source_id, "without": filters.without}
    if keyword_path is not None:
        start = perf_counter()
        with open_keyword_index(keyword_path) as (model, db):
            snapshots = filters.snapshot_ids(db)
            tokens = bm25s.tokenize(query, return_ids=False, **TOKEN_OPTIONS)[0]
            keyword = keyword_hits(model, db, tokens, candidates, snapshots)
            scope = {} if snapshots is None else vector_scope(db, snapshots)
            periods = filters.periods(reference_periods(db))
        keyword_ms = (perf_counter() - start) * 1000
    elif (filters.published_from or filters.published_through or filters.reference_months
                      or filters.snapshots or filters.stand_ins):
        raise ValueError("Build the keyword index to use publication-date, reference-month, document or stand-in "
                         "filters.")
    start = perf_counter()
    vector = vector_hits(collection, query, candidates, query_embedding=query_embedding, **scope)
    vector_ms = (perf_counter() - start) * 1000
    for hit in (*keyword, *vector):
        # The edition's reference month lives in the releases table, not in each passage's metadata.
        if period := periods.get(hit.metadata["snapshot_id"]):
            hit.metadata = {**hit.metadata, "reference_period": period}
    return SearchResult(keyword, vector, fuse(keyword, vector, limit), keyword_ms, vector_ms)
