"""Report passages for each STEO edition and tracked series: where the edition's report discusses the series.

The time machine shows them beside an edition's numbers, so a visitor reads EIA's assumptions in its own words. They
are found by the normal search (hybrid candidates, then the reranker), limited to the publisher and to that edition's
report: its PDF and notices, never its workbook (numbers, not words) or another edition. The search is paid, so its
results are kept in a cache file and reused until the edition's report passages or the search settings change.
"""

import hashlib
import json
import os
from pathlib import Path
from typing import NamedTuple

import chromadb

import tiktoken

from scripts.daily.spend import price
from scripts.indexing.embeddings import COLLECTION, MODEL, article_embedder
from scripts.monitoring import AgentRun
from scripts.retrieval.corpus import SearchFilters
from scripts.retrieval.hybrid import CANDIDATES, RESULTS
from scripts.retrieval.rerank import RERANK_CANDIDATES, RERANK_MODEL, rerank_passages, usd_per_search
from scripts.retrieval.search import MAX_PER_DOCUMENT, SearchRequest, shown_passages

from .series import SERIES

PUBLISHER = "eia_steo"
# Bump when how passages are chosen changes in a way the settings below do not show, so every edition is searched again.
FINDER = "edition-report-search/1"
CACHE_FORMAT = "steo-edition-passages/1"
# Passages a search shows that are kept as the edition's words: the report's page text, and a data notice's text,
# which the export gives no evidence type. Extracted tables are numbers, so they are left out.
KEPT_TYPES = ("pdf_text", None)


def query(series):
    return f"{series.label}: what the outlook expects and why"


def settings_fingerprint(series):
    """Everything about the search that decides its result, apart from the documents searched.

    The keyword index's generation is left out: it changes with every nightly export, and the search is limited to
    the edition's report, whose passages the documents fingerprint already covers. A change to the search policy in
    scripts/retrieval/search.py (rank query, selection) shows in none of these, so it bumps FINDER."""
    return digest({"finder": FINDER, "publisher": PUBLISHER, "query": query(series), "collection": COLLECTION,
                   "candidates": CANDIDATES, "rerank_model": RERANK_MODEL, "rerank_candidates": RERANK_CANDIDATES,
                   "results": RESULTS, "max_per_document": MAX_PER_DOCUMENT, "kept_types": KEPT_TYPES})


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Report(NamedTuple):
    """An edition's report in the search index: its snapshots (none until indexed), a fingerprint of their passages,
    and EIA's link to the report PDF (None until indexed)."""

    snapshots: list
    documents: str
    url: str | None


def edition_reports(catalog, editions):
    """Each edition's report snapshots in the search index's catalog (its passages and releases), and a fingerprint
    of their passages.

    A snapshot holding workbook rows is the edition's spreadsheet, not its report. The fingerprint covers every
    passage's ID and text, so a re-collected report or a re-exported passage searches the edition again. Read before
    searching: the search opens the catalog itself.
    """
    reports = {}
    for edition in editions:
        snapshots = [snapshot for (snapshot,) in catalog.execute(
            "SELECT snapshot_id FROM releases r WHERE source_id = ? AND reference_period = ? AND NOT EXISTS ("
            "SELECT 1 FROM passages p WHERE p.snapshot_id = r.snapshot_id AND (json_extract(metadata, "
            "'$.evidence_type') = 'workbook' OR json_extract(metadata, '$.canonical_url') LIKE '%.xlsx')) "
            "ORDER BY snapshot_id", (PUBLISHER, edition))]
        passages = catalog.execute(
            "SELECT id, text FROM passages WHERE snapshot_id IN (SELECT value FROM json_each(?)) ORDER BY position",
            (json.dumps(snapshots),)).fetchall()
        url = catalog.execute(
            "SELECT json_extract(metadata, '$.canonical_url') FROM passages WHERE snapshot_id IN (SELECT value FROM "
            "json_each(?)) AND json_extract(metadata, '$.evidence_type') = 'pdf_text' ORDER BY position LIMIT 1",
            (json.dumps(snapshots),)).fetchone()
        reports[edition] = Report(snapshots, digest(passages), url and url[0])
    return reports


def kept(edition, snapshots, shown):
    """The shown passages to keep, as the series file holds them. A passage from anywhere but the edition's report
    fails the run: the search was limited to it, so one from elsewhere means the limit did not hold."""
    found = []
    for ref, record in shown.items():
        if record.get("snapshot_id") not in snapshots or record.get("reference_period") != edition:
            raise ValueError(f"The search for the {edition} edition returned {ref}, which is not from its report")
        if record.get("evidence_type") in KEPT_TYPES:
            found.append({"ref": ref, "locator": record["locator"], "url": record["canonical_url"]})
    return found


def report_search(keywords, collection, reranker=rerank_passages):
    """The finder's search: the agent's search policy (shown_passages) for the publisher, limited to the snapshots
    given, each query ranked on its own. `keywords` is the index's keyword path, `collection` its Chroma collection."""
    def search(text, snapshots):
        shown = shown_passages(collection, SearchRequest(text, PUBLISHER), keywords,
                               SearchFilters(snapshots=tuple(snapshots)), question="", multi_part=False,
                               reranker=reranker, run=AgentRun("none"))  # a run record for the search's timings
        if shown.declined:
            raise ValueError(" ".join([shown.declined, *shown.notes]))
        return shown.passages
    return search


def index_search(index):
    """report_search over a SearchIndex: its keyword index and its Chroma collection, embedding queries as the
    agent does. Opening it makes no call; each search embeds its query and reranks (paid)."""
    chroma = chromadb.PersistentClient(path=str(index.chroma))
    return report_search(index.keywords, chroma.get_collection(index.collection, embedding_function=article_embedder()))


def read_cache(path):
    """The saved cache, or an empty one when there is none yet or it is in an older format (so all is searched)."""
    path = Path(path)
    cache = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return cache if cache.get("format") == CACHE_FORMAT else {"format": CACHE_FORMAT, "entries": {}}


def write_cache(path, cache):
    """Save the cache whole or not at all: written beside the file, then moved over it."""
    path = Path(path)
    staged = path.with_name(path.name + ".partial")
    staged.write_text(json.dumps(cache, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(staged, path)


def key(edition, series):
    return f"{edition} {series.code}"


def to_search(cache, reports, series=SERIES):
    """The (edition, series) pairs whose cached passages are missing or stale: their edition's report or the
    search settings changed since. `reports` is edition_reports' answer. An edition with no report in the index
    needs no search: it keeps no passages until its report is indexed."""
    entries = cache.get("entries", {})
    stale = []
    for edition, (_, documents, _) in reports.items():
        for one in series:
            entry = entries.get(key(edition, one))
            if not (entry and entry["documents"] == documents and entry["settings"] == settings_fingerprint(one)):
                stale.append((edition, one))
    return stale


def estimate(stale, reports):
    """What searching the stale pairs costs: one rerank search each (forty candidates fit in one search unit) and
    the embedding of its query. A pair whose edition has no report in the index is not searched."""
    searched = [(edition, one) for edition, one in stale if reports[edition].snapshots]
    tokens = sum(len(tiktoken.encoding_for_model(MODEL).encode(query(one))) for _, one in searched)
    rerank_usd, embedding_usd = round(len(searched) * usd_per_search(), 6), round(price(MODEL, tokens), 6)
    return {"searches": len(searched), "editions": len({e for e, _ in searched}),
            "series": len({one.code for _, one in searched}), "rerank_usd": rerank_usd, "embedding_tokens": tokens,
            "embedding_usd": embedding_usd, "total_usd": round(rerank_usd + embedding_usd, 6)}


def find_passages(cache, reports, search, series=SERIES, *, save=None):
    """The cache with every edition and series current: cached passages are reused, and the pairs to_search names
    are searched with `search(query, snapshots)`, which returns the shown passages as citation records by ref.
    `save`, if given, is called with the cache after each search, so a failure part way keeps what was paid for."""
    entries = dict(cache.get("entries", {}))
    for edition, one in to_search(cache, reports, series):
        snapshots, documents, url = reports[edition]
        shown = search(query(one), snapshots) if snapshots else {}
        entries[key(edition, one)] = {"edition": edition, "series": one.code, "documents": documents,
                                      "settings": settings_fingerprint(one), "report_url": url,
                                      "passages": kept(edition, snapshots, shown)}
        if save and snapshots:
            save(cached(entries))
    return cached(entries)


def cached(entries):
    return {"format": CACHE_FORMAT, "entries": dict(sorted(entries.items()))}


def edition_passages(cache):
    """The cached passages by (edition, series code), as write_files takes them."""
    return {(e["edition"], e["series"]): e["passages"] for e in cache.get("entries", {}).values()}


def report_links(cache):
    """Each searched edition's link to its report PDF, None while its report is not indexed, as write_files takes them."""
    return {e["edition"]: e["report_url"] for e in cache.get("entries", {}).values()}
