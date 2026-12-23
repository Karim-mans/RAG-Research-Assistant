"""Report passages for each STEO edition and tracked series: where the edition's report discusses the series.

The time machine shows them beside an edition's numbers, so a visitor reads EIA's assumptions in its own words. They
are found with the archive's hybrid search and reranker, limited to the publisher and to that edition's report: its
PDF and notices, never its workbook or another edition. The selection is the Explorer's own and leaves the research
agent's search policy (scripts/retrieval/search.py) alone: table passages and passages that never name the series
are dropped before ranking, so they cannot fill the shown places, and an edition whose report says nothing about the
series keeps no passage rather than an unrelated one. The search is paid, so its results are kept in a cache file and
reused until the edition's report passages or the selection settings change.
"""

import hashlib
import json
import os
from pathlib import Path
import re
from typing import NamedTuple

import chromadb

import tiktoken

from scripts.daily.spend import price
from scripts.indexing.embeddings import COLLECTION, MODEL, article_embedder
from scripts.ingestion.sections import source_location
from scripts.retrieval.corpus import SearchFilters
from scripts.retrieval.hybrid import RESULTS, hybrid_search
from scripts.retrieval.refs import passage_ref
from scripts.retrieval.rerank import RERANK_CANDIDATES, RERANK_MODEL, rerank_passages, usd_per_search
from scripts.retrieval.search import evidence_record, reranker_texts
from scripts.security_patterns import evidence_for_model, redact_pii

from .series import SERIES

PUBLISHER = "eia_steo"
# Bump when how passages are chosen changes in a way the settings below do not show, so every edition is searched again.
FINDER = "edition-report-search/3"
CACHE_FORMAT = "steo-edition-passages/1"
# Passages kept as the edition's words: the report's page text, and a data notice's text, which the export gives no
# evidence type. Extracted tables are numbers, so they are left out.
KEPT_TYPES = ("pdf_text", None)
# Candidates each branch of the hybrid search returns from one report (about 1,300 passages, half of them tables), so
# enough words about the series remain once tables and other topics are dropped; at most RERANK_CANDIDATES are ranked.
POOL = 200
KEPT = RESULTS


class Selection(NamedTuple):
    """How the Explorer finds a series in a report: the query it searches and ranks with, and the words a passage
    must use to be about the series at all (regular expressions, case ignored, each of which must match)."""

    query: str
    words: tuple


SELECTION = {
    "NGHHUUS": Selection("Henry Hub natural gas spot price forecast: why we expect natural gas prices to rise or fall",
                         (r"henry hub|natural gas (spot )?prices?",)),
    "BREPUUS": Selection("Brent crude oil price forecast: why we expect crude oil prices to rise or fall",
                         (r"\bbrent\b|crude oil prices?",)),
    # The report's "crude oil prices" are Brent's, so a passage must name WTI. It names it as often in table notes and
    # chart captions (sources, futures prices) that read as prose, so a passage with their words is left out.
    "WTIPUUS": Selection("West Texas Intermediate (WTI) crude oil price forecast: why we expect the WTI price to rise or fall",
                         (r"\bwti\b|west\s+texas\s+intermediate", r"\bprices?\b",
                          r"(?s)\A(?!.*(\bnymex\b|belvieu|front month|minor discrepancies))")),
    "TSEOTWH": Selection("U.S. electricity generation forecast: total generation and the mix of energy sources",
                         (r"\bgenerat(e|es|ed|ion|ing)\b",)),
    "RTEPGEN_US": Selection("Renewable electricity generation forecast: solar, wind and hydropower generation",
                            (r"\bsolar\b|\bwind\b|hydro|renewable",)),
    # Inventories and storage are as often oil's, so the passage must also be about natural gas; the report's natural
    # gas section speaks of "U.S. inventories" without repeating whose.
    "NGWGPUS": Selection("Natural gas inventories in storage forecast: injections, withdrawals and storage levels",
                         (r"\binventor(y|ies)\b|\bstorage\b", r"natural gas")),
    # A table's footnote speaks of "sales of electricity to ultimate customers"; the report's text of consumption.
    "ELCOTWH": Selection("U.S. electricity consumption forecast: retail sales and demand for electricity",
                         (r"electricity (consumption|demand)|(demand|consumption) (of|for) electricity|"
                          r"retail sales of electricity|retail electricity sales",)),
    # Searched only when asked for by name. Most editions say nothing of inflation but that prices are "not adjusted for
    # inflation", with the index named as a source, so the passage must speak of it as part of the economy.
    "CICPIUS": Selection("U.S. consumer price index inflation forecast: macroeconomic assumptions for inflation, GDP "
                         "and interest rates",
                         (r"(?<!adjusted for\s)\binflation\b(?!.?adjusted)",
                          r"consumer prices?\b|\bCPI\b|\bGDP\b|macroeconomic")),
}
# Prose, not a chart's axis labels or a table's dotted rows that the PDF text holds as well: most of a passage's
# words are words, and it has at least one sentence.
MIN_WORD_SHARE = 0.7


def query(series):
    return SELECTION[series.code].query


def prose(body):
    tokens = body.split()
    words = sum(bool(re.fullmatch(r"[A-Za-z][A-Za-z'’-]+[.,;:)]?", token)) for token in tokens)
    return bool(tokens) and words / len(tokens) >= MIN_WORD_SHARE and re.search(r"[a-z)]{2}[.](\s|$)", body) is not None


def about(series, record):
    """Whether a passage's own text (below its heading lines) is prose that uses the series' words."""
    body = record["text"].partition("\n\n")[2] or record["text"]
    return prose(body) and all(re.search(words, body, re.IGNORECASE) for words in SELECTION[series.code].words)


def settings_fingerprint(series):
    """Everything about the selection that decides its result, apart from the documents searched.

    The keyword index's generation is left out: it changes with every nightly export, and the search is limited to
    the edition's report, whose passages the documents fingerprint already covers. A change in how the hybrid search
    fuses or the reranker reads shows in none of these, so it bumps FINDER."""
    return digest({"finder": FINDER, "publisher": PUBLISHER, "selection": SELECTION[series.code], "pool": POOL,
                   "collection": COLLECTION, "rerank_model": RERANK_MODEL, "rerank_candidates": RERANK_CANDIDATES,
                   "kept": KEPT, "kept_types": KEPT_TYPES, "min_word_share": MIN_WORD_SHARE})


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


def kept(edition, series, snapshots, shown):
    """The shown passages to keep, as the series file holds them: report text about the series, in ranked order.

    A passage from anywhere but the edition's report fails the run: the search was limited to it, so one from
    elsewhere means the limit did not hold."""
    found = []
    for ref, record in shown.items():
        if record.get("snapshot_id") not in snapshots or record.get("reference_period") != edition:
            raise ValueError(f"The search for the {edition} edition returned {ref}, which is not from its report")
        if record.get("evidence_type") in KEPT_TYPES and about(series, record):
            locator = record.get("locator") or source_location([], record["paragraph_start"], record["paragraph_end"])
            found.append({"ref": ref, "locator": locator, "url": record["canonical_url"]})
    return found[:KEPT]


class ReportSearch:
    """The Explorer's search of one edition's report for a series: hybrid candidates from the report alone, tables
    and passages not about the series dropped, the rest (screened, as every search sends them) ranked by the
    reranker on the series' query, and the best KEPT shown. With nothing about the series it ranks nothing.

    `usage` counts searches, reranker calls and the search units the reranker reported (provider-reported) or
    did not report."""

    def __init__(self, keywords, collection, reranker=rerank_passages):
        self.keywords, self.collection, self.reranker = keywords, collection, reranker
        self.usage = {"searches": 0, "reranked": 0, "search_units": 0, "unreported_units": 0}

    def __call__(self, series, snapshots):
        self.usage["searches"] += 1
        text = query(series)
        candidates = hybrid_search(self.collection, text, self.keywords, candidates=POOL, limit=POOL,
                                   filters=SearchFilters(PUBLISHER, snapshots=tuple(snapshots)))
        records = {passage_ref(hit.id): evidence_record(hit) for hit in candidates.fused}
        words = {ref: r for ref, r in records.items() if r.get("evidence_type") in KEPT_TYPES and about(series, r)}
        texts = reranker_texts(dict(list(words.items())[:RERANK_CANDIDATES]))
        if not texts:
            return {}
        ranked, units = self.reranker(redact_pii(text), texts, top_n=len(texts))
        self.usage["reranked"] += 1
        if units is None:
            self.usage["unreported_units"] += 1
        else:
            self.usage["search_units"] += units
        return {ref: words[ref] for ref in ranked[:KEPT]}



def index_search(index):
    """The ReportSearch of a SearchIndex: its keyword index and its Chroma collection, embedding queries as the
    agent does. Opening it makes no call; each search embeds its query and reranks (paid)."""
    chroma = chromadb.PersistentClient(path=str(index.chroma))
    return ReportSearch(index.keywords, chroma.get_collection(index.collection, embedding_function=article_embedder()))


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
    """What searching the stale pairs costs at most: one rerank search each (forty candidates fit in one search unit)
    and the embedding of its query. A pair whose edition has no report in the index is not searched, and one whose
    report has no passage about the series is embedded but not reranked, so the real cost can be lower."""
    searched = [(edition, one) for edition, one in stale if reports[edition].snapshots]
    tokens = sum(len(tiktoken.encoding_for_model(MODEL).encode(query(one))) for _, one in searched)
    rerank_usd, embedding_usd = round(len(searched) * usd_per_search(), 6), round(price(MODEL, tokens), 6)
    return {"searches": len(searched), "editions": len({e for e, _ in searched}),
            "series": len({one.code for _, one in searched}), "rerank_usd": rerank_usd, "embedding_tokens": tokens,
            "embedding_usd": embedding_usd, "total_usd": round(rerank_usd + embedding_usd, 6)}


def find_passages(cache, reports, search, series=SERIES, *, save=None):
    """The cache with every edition and series current: cached passages are reused, and the pairs to_search names
    are searched with `search(series, snapshots)`, which returns the shown passages as citation records by ref.
    `save`, if given, is called with the cache after each search, so a failure part way keeps what was paid for."""
    entries = dict(cache.get("entries", {}))
    for edition, one in to_search(cache, reports, series):
        snapshots, documents, url = reports[edition]
        shown = search(one, snapshots) if snapshots else {}
        entries[key(edition, one)] = {"edition": edition, "series": one.code, "documents": documents,
                                      "settings": settings_fingerprint(one), "report_url": url,
                                      "passages": kept(edition, one, snapshots, shown)}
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


def report_texts(catalog, cache):
    """Screen only the cached report refs in the matching edition, never an arbitrary visitor-supplied ref."""
    # The Explorer's series alone: the nightly run keeps only their searches current, and a stale one is refused below.
    explorer = {series.code for series in SERIES}
    entries = [e for e in cache.get("entries", {}).values() if e["passages"] and e["series"] in explorer]
    reports = edition_reports(catalog, sorted({e["edition"] for e in entries}))
    result = {}
    for edition, report in reports.items():
        selected = {}
        for entry in entries:
            if entry["edition"] != edition:
                continue
            if entry["documents"] != report.documents:
                raise ValueError(f"Refresh the stale passage cache for {edition}")
            selected.update({p["ref"]: p["url"] for p in entry["passages"]})
        texts = {}
        rows = catalog.execute(
            "SELECT id, text, metadata FROM passages WHERE snapshot_id IN (SELECT value FROM json_each(?))",
            (json.dumps(report.snapshots),))
        for key, text, metadata in rows:
            ref = passage_ref(key)
            if ref not in selected:
                continue
            meta = json.loads(metadata)
            if meta.get("canonical_url") != selected[ref] or meta.get("evidence_type") not in KEPT_TYPES:
                continue
            safe = evidence_for_model({"text": text})
            if safe:
                texts[ref] = safe["text"]
        result[edition] = texts
    return result
