"""Retrieve archive evidence and read its original source locations."""

from collections import defaultdict
from contextlib import closing
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
from time import perf_counter
from urllib.parse import urlsplit

from scripts.ingestion.sections import evidence_sections, located_text, source_location
from scripts.ingestion import pdf_tables
from scripts.sources.filings.statements import index_path
from scripts.sources.filings.panels import aligned_panels
from scripts.sources.filings.lookup import resolve_filings, statement_evidence
from scripts.retrieval import rerank
from scripts.retrieval.hybrid import RESULTS, hybrid_search

# Fused passages sent to Cohere. A wider pool lets the reranker recover passages that keyword and vector
# ranks both placed low; Cohere bills by search units, which cover up to 100 documents each.
RERANK_CANDIDATES = 40
from scripts.retrieval.keyword import open_keyword_index
from scripts.security_patterns import evidence_for_model, redact_pii
from scripts.sources.releases import release_openings
from scripts.sources.steo import search_steo_editions


def rank_evidence(query, found, *, groups=(), run=None):
    """Screen the passages, rerank them with Cohere, and return the original citation records.

    Only screened text (instruction overrides removed, personal data masked) is sent to Cohere. With groups,
    such as the editions of a multi-month question or the line items of a filing, each group keeps its
    best-ranked passage even below the top results, so every requested part reaches the model.
    """
    passages = {}
    for ref, source in found.items():
        visible = evidence_for_model(source)
        if visible:
            passages[ref] = "\n".join(str(visible[k]) for k in ("title", "reference_period", "text") if visible.get(k))

    query = redact_pii(query)
    trace = run.searches.setdefault(f"search-{run.retrievals}", {"route": "table_inspection"}) if run else {}
    trace.update(query_for_reranking=query, candidate_refs=list(passages), ranked_refs=[], selected_refs=[])
    if not passages:
        return {}

    limit = len(passages) if groups else min(RESULTS, len(passages))
    try:
        ranked = _rerank(query, passages, limit, run)
    except Exception as error:
        if run:
            run.outcome = "rerank_error"
        if isinstance(error, rerank.RerankError):
            raise
        status = getattr(error, "status_code", None)
        detail = f"HTTP {status}" if status else type(error).__name__
        raise rerank.RerankError(f"Cohere reranking failed ({detail}).") from error
    selected = _include_each_group(ranked, groups) if groups else ranked
    trace.update(ranked_refs=ranked, ranking_requested=limit, selected_refs=selected)
    return {ref: found[ref] for ref in selected}


def _rerank(query, passages, limit, run):
    """Call Cohere, recording the request, its time and its billed search units on the run."""
    started = perf_counter()
    units = None
    try:
        client = rerank.cohere_client()
        if run:
            run.rerank_calls += 1
        ranked, units = rerank.rerank_passages(query, passages, client, top_n=limit)
        return ranked
    finally:
        if run:
            run.rerank_ms += (perf_counter() - started) * 1000
            # One unreported total makes the run's total unknown rather than understated.
            if run.rerank_search_units is not None:
                run.rerank_search_units = None if units is None else run.rerank_search_units + units


def _include_each_group(ranked, groups):
    selected = set()
    for group in groups:
        best = next((ref for ref in ranked if ref in group), None)
        if best is not None:
            selected.add(best)
    for ref in ranked:
        if len(selected) >= RESULTS:
            break
        selected.add(ref)
    return [ref for ref in ranked if ref in selected]


def passage_candidates(collection, query, keywords, filters, run):
    hits = hybrid_search(collection, query, keywords, filters=filters, candidates=50, limit=RERANK_CANDIDATES)
    if run is not None:
        run.record_search(hits)
    found = {}
    scores = {}
    for hit in hits.fused:
        meta = hit.metadata
        ref = f"P{meta['snapshot_id']}.{hit.id.rsplit(':', 1)[-1]}"
        if not meta.get("evidence_type") and urlsplit(meta["canonical_url"]).path.lower().endswith(".xlsx"):
            meta = {**meta, "evidence_type": "workbook"}
        if not meta.get("evidence_type"):
            # Legacy structured PDF chunks can still point at a single unambiguous page.
            spans = meta.get("locator", "").split(" – ")
            matches = [re.fullmatch(r"PDF p\. (\d+)(?:, table \d+, row \d+)?", loc) for loc in spans]
            if all(matches) and len({match[1] for match in matches}) == 1:
                meta = {**meta, "evidence_type": "pdf_text", "pdf_page": int(matches[0][1])}
        found[ref] = {**meta, "text": hit.text}
        if hits.keyword_ms is None:
            scores[ref] = f"{ref} {hit.cosine:.4f} (cosine, vector only)"
        else:
            scores[ref] = f"{ref} RRF {hit.rrf:.5f} (keyword #{hit.keyword_rank or '–'}, vector #{hit.vector_rank or '–'})"
    return found, scores


def search_evidence(collection, query, keywords=None, filters=None, *, run=None, rank_query=None):
    found, scores = passage_candidates(collection, query, keywords, filters, run)
    ranked = rank_evidence(rank_query or query, found, run=run)
    return ranked, ", ".join(scores[ref] for ref in ranked)


def search_filing(ctx, filters, filing, query, question="", *, rank_query=None):
    path = index_path(ctx.db_path)
    if not path.is_file() or not ctx.keywords:
        return {}, "The active archive has no prepared corporate filing index."
    with open_keyword_index(ctx.keywords) as (_, catalog):
        eligible = set(filters.snapshot_ids(catalog) or [])
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        filings, message = resolve_filings(db, filing.company, filing.period, eligible, question)
        if not filings:
            return {}, message
        groups = []
        rows, missing = statement_evidence(db, filings, filing.line_items, filing.statement, query,
                                           limit=8, groups=groups)
    if missing or not rows:
        scoped = replace(filters, snapshots=tuple(r["snapshot"] for r in filings))
        passages, _ = passage_candidates(ctx.collection, query, ctx.keywords, scoped, ctx.run)
        rows.update(passages)
        if missing:
            groups.append(set(passages))
            message = " ".join(filter(None, [message, "No structured match for: " + ", ".join(missing)]))
    return rank_evidence(rank_query or query, rows, groups=groups, run=ctx.run), message


def search_monthly_releases(ctx, filters, request, query, *, rank_query=None):
    """Rerank release passages while retaining evidence from each available edition."""
    found, gaps = read_monthly_releases(ctx.keywords, filters, request, query=query, archive=ctx.db_path)
    editions = defaultdict(set)
    for ref, passage in found.items():
        editions[passage.get("reference_period") or passage["snapshot_id"]].add(ref)
    ranked = rank_evidence(rank_query or query, found, groups=list(editions.values()), run=ctx.run)
    return ranked, gaps


def read_monthly_releases(keywords, filters, request, *, query, archive):
    if keywords is None:
        raise ValueError("Monthly release lookup needs the keyword index. Use publisher-scoped passage search instead.")
    with open_keyword_index(keywords) as (model, db):
        if filters.source_id == "eia_steo" and request.release_family in (None, "short_term_energy_outlook"):
            found, gaps = search_steo_editions(model, db, archive, filters, request.months, query, request.steo_section)
        else:
            if request.steo_section or request.release_family == "short_term_energy_outlook":
                raise ValueError("EIA outlook editions require source_id=eia_steo.")
            return release_openings(db, filters, request.title_contains, request.months, release_family=request.release_family)
    # Read table rows after releasing the search index lock.
    evidence = {}
    for month in dict.fromkeys(request.months):
        passages = {ref: p for ref, p in found.items() if p["reference_period"] == month}
        verified = {}
        for ref, p in passages.items():
            if p.get("evidence_type") == "pdf_table_preview":
                table = load_pdf_table_rows(archive, p, query, ref)
                verified.update((k, row) for k, row in table.items() if row["evidence_type"] == "pdf_table")
        evidence.update(verified)
        if not verified or request.steo_section != "overview":
            for ref, p in passages.items():
                if not verified or p.get("evidence_type") != "pdf_table_preview":
                    evidence[ref] = p
    return evidence, gaps


def saved_snapshot(db_path, passage, fields="document_json"):
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute(f"SELECT {fields} FROM snapshots WHERE id=? AND content_hash=? AND url=?",
                         (passage["snapshot_id"], passage["content_hash"], passage["canonical_url"])).fetchone()
    if row is None:
        raise ValueError("The indexed passage does not match a saved snapshot.")
    return row


def load_adjacent_paragraphs(db_path: Path, passage):
    row = saved_snapshot(db_path, passage)
    section = passage.get("section", "body")
    for key, texts, locations in evidence_sections(json.loads(row[0]), include_original=True):
        if key == section:
            paragraphs = located_text(texts, locations)
            break
    else:
        raise ValueError("The cited section is unavailable.")
    first = max(1, passage["paragraph_start"] - 1)
    last = min(len(paragraphs), passage["paragraph_end"] + 1)
    text = "\n\n".join(paragraphs[first - 1:last])
    if len(text) > 12000:
        raise ValueError("The source window is too large. Use the indexed passage or refine the search.")
    return {**passage, "paragraph_start": first, "paragraph_end": last, "text": text,
            "locator": source_location(locations, first, last)}


def load_pdf_table_rows(db_path, passage, focus, ref, *, limit=5):
    page = passage.get("pdf_page")
    if not isinstance(page, int) or passage.get("evidence_type") not in {"pdf_text", "pdf_table_preview"}:
        raise ValueError("Choose a PDF page returned by search.")
    doc = json.loads(saved_snapshot(db_path, passage)[0])
    meta = doc["metadata"]
    pages = meta.get("pdf_pages", doc.get("paragraphs", []))
    if not meta.get("pdf_text_version") or not 1 <= page <= len(pages):
        raise ValueError("The cited PDF page is unavailable.")
    result = pdf_tables.lookup(db_path.parent, meta["source_sha256"], page)
    if passage.get("source_id") == "company_filings" and result["rows"]:
        result = aligned_panels(pages[page - 1], result)
    base = {**passage, "locator": f"PDF p. {page}", "source_link": f"{meta['pdf_url']}#page={page}"}
    words = set(re.findall(r"[^\W_]+", focus.casefold()))
    rows = result["rows"]
    vocab = [set(re.findall(r"[^\W_]+", row["text"].casefold())) for row in rows]
    weights = {w: 1 / max(1, sum(w in terms for terms in vocab)) for w in words}
    ranked = sorted(range(len(rows)), key=lambda i: -sum(weights[w] for w in words & vocab[i]))
    found = {}
    for i in ranked[:limit]:
        r = rows[i]
        if len(r["text"]) > 6000 or (words and not words & vocab[i]):
            continue
        found[f"{ref}-t{r['table']}r{r['row']}"] = {
            **base, "evidence_type": "pdf_table", "text": r["text"],
            "locator": f"PDF p. {page}, detected table {r['table']}, row {r['row']}"}
    if not found or result["notes"]:
        found[f"{ref}-page"] = {**base, "evidence_type": "unverified",
            "text": " ".join(result["notes"]) or "No matching structured table row was verified on this page."}
    return found


def load_workbook_range_values(db_path, passage, sheet, ranges):
    from openpyxl import load_workbook
    from openpyxl.utils.cell import range_boundaries

    if passage.get("evidence_type") != "workbook" or not 1 <= len(ranges) <= 4:
        raise ValueError("Choose a retrieved workbook and one to four cell ranges.")
    bounds = []
    for address in ranges:
        if not re.fullmatch(r"[A-Za-z]{1,3}[1-9]\d{0,6}(:[A-Za-z]{1,3}[1-9]\d{0,6})?", address):
            raise ValueError("Use A1 cell addresses with an optional end cell.")
        x, y, x2, y2 = range_boundaries(address)
        if x > x2 or y > y2 or x2 > 16384 or y2 > 1048576 or (x2-x+1)*(y2-y+1) > 64:
            raise ValueError("Each range must contain at most 64 cells within the worksheet.")
        bounds.append((x, y, x2, y2))
    raw = saved_snapshot(db_path, passage, "raw_html")[0]
    with closing(load_workbook(BytesIO(raw), data_only=True, read_only=True)) as book:
        if sheet not in book.sheetnames:
            raise ValueError("Unknown worksheet. Available sheets: " + ", ".join(book.sheetnames))
        worksheet = book[sheet]
        lines = []
        for x, y, x2, y2 in bounds:
            for row in worksheet.iter_rows(min_col=x, min_row=y, max_col=x2, max_row=y2):
                lines.extend(f"{cell.coordinate} = {cell.value}" for cell in row if cell.value is not None)
    if not lines:
        raise ValueError("The requested cells contain no published values.")
    text = "\n".join(lines)
    if len(text) > 12000:
        raise ValueError("Request smaller cell ranges.")
    return {**passage, "evidence_type": "workbook_cells",
            "locator": ", ".join(f"{sheet}!{r.upper()}" for r in ranges), "text": text}
