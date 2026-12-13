"""Retrieve archive evidence and read its original source locations."""

from collections import Counter
from contextlib import closing
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
from time import perf_counter
from urllib.parse import urlsplit

from scripts.indexing.summaries import split_summary, with_summary
from scripts.ingestion.sections import evidence_sections, located_text, source_location
from scripts.ingestion.pdf_tables import saved_rows
from scripts.retrieval import rerank
from scripts.retrieval.corpus import opening_passage
from scripts.retrieval.hybrid import RESULTS, SearchResult, hybrid_search
from scripts.retrieval.keyword import open_keyword_index
from scripts.retrieval.rerank import RERANK_CANDIDATES
from scripts.security_patterns import evidence_for_model, has_instruction_override, redact_pii


def reranker_text(source, visible):
    """What Cohere reads for a passage: its title, edition month and screened text, with the document summary.

    The summary is model-written, so it is kept out of the evidence text (see evidence_record) and joins the
    heading only here, where it helps tell similar documents apart and nothing can quote it.
    """
    summary = redact_pii(source.get("summary") or "")
    text = visible["text"] if not summary or has_instruction_override(summary) else with_summary(visible["text"], summary)
    return "\n".join(str(value) for value in (visible.get("title"), visible.get("reference_period"), text) if value)


# One article can fill every shown slot with passages that say much the same. Two per document leave room for
# others, and a search whose candidates all come from one document still shows its best five.
MAX_PER_DOCUMENT = 2


def rank_evidence(query, found, *, reranker, groups=(), run=None, per_document=MAX_PER_DOCUMENT):
    """Screen the passages, rerank them, and return the original citation records.

    The reranker is passed in (rerank.rerank_passages for Cohere) so tests can rank offline. Only screened text
    (instruction overrides removed, personal data masked) is sent to it. With groups, such as the editions of a
    multi-month question, each group keeps its best-ranked passage even below the top results, so every requested
    part reaches the model. At most per_document passages of one document are kept while others can take the place.
    """
    passages = {}
    for ref, source in found.items():
        visible = evidence_for_model(source)
        if visible:
            passages[ref] = reranker_text(source, visible)

    query = redact_pii(query)
    trace = run.searches.setdefault(f"search-{run.retrievals}", {"route": "table_inspection"}) if run else {}
    trace.update(query_for_reranking=query, candidate_refs=list(passages), ranked_refs=[], selected_refs=[])
    if not passages:
        return {}

    # Cohere bills per search, not per result, so ask for the whole order and apply the per-document cap here.
    limit = len(passages)
    try:
        ranked = _rerank(reranker, query, passages, limit, run)
    except Exception as error:
        if run:
            run.outcome = "rerank_error"
        if isinstance(error, rerank.RerankError):
            raise
        status = getattr(error, "status_code", None)
        detail = f"HTTP {status}" if status else type(error).__name__
        raise rerank.RerankError(f"Cohere reranking failed ({detail}).") from error
    selected = _select(ranked, found, groups, per_document)
    trace.update(ranked_refs=ranked, ranking_requested=limit, selected_refs=selected)
    return {ref: found[ref] for ref in selected}


def _rerank(reranker, query, passages, limit, run):
    """Call the reranker, recording the request, its time and its billed search units on the run."""
    started = perf_counter()
    units = None
    sent = True
    try:
        ranked, units = reranker(query, passages, top_n=limit)
        return ranked
    except rerank.MissingKeyError:
        sent = False
        raise
    finally:
        if run:
            run.rerank_calls += sent
            run.rerank_ms += (perf_counter() - started) * 1000
            # One unreported total makes the run's total unknown rather than understated.
            if run.rerank_search_units is not None:
                run.rerank_search_units = None if units is None else run.rerank_search_units + units


def _select(ranked, found, groups, per_document=MAX_PER_DOCUMENT):
    """The passages to keep, in ranked order: each group's best, then the best of the rest up to RESULTS.

    The rest skips a passage whose document already has per_document kept, unless too few others exist.
    """
    kept = []
    for group in groups:
        best = next((ref for ref in ranked if ref in group), None)
        if best is not None and best not in kept:
            kept.append(best)
    documents = Counter(found[ref].get("snapshot_id", ref) for ref in kept)
    skipped = []
    for ref in ranked:
        if len(kept) >= RESULTS:
            break
        if ref in kept:
            continue
        document = found[ref].get("snapshot_id", ref)
        if documents[document] < per_document:
            kept.append(ref)
            documents[document] += 1
        else:
            skipped.append(ref)
    kept += skipped[:RESULTS - len(kept)]
    return [ref for ref in ranked if ref in kept]


def passage_ref(hit):
    """The short ref the model cites: snapshot and the passage's place in it."""
    return f"P{hit.metadata['snapshot_id']}.{hit.id.rsplit(':', 1)[-1]}"


def evidence_record(hit):
    """The citation record of a passage: its metadata, text and evidence type.

    The document summary is taken out of the text and kept under "summary": it is not what the publisher wrote, so
    the answer model must not see it as evidence and a quote from it must not verify a claim. Only the reranker
    reads it (reranker_text); evidence_for_model passes on a fixed list of fields that does not include it.
    """
    meta = hit.metadata
    if not meta.get("evidence_type") and urlsplit(meta["canonical_url"]).path.lower().endswith(".xlsx"):
        meta = {**meta, "evidence_type": "workbook"}
    if not meta.get("evidence_type"):
        # Legacy structured PDF chunks can still point at a single unambiguous page.
        spans = meta.get("locator", "").split(" – ")
        matches = [re.fullmatch(r"PDF p\. (\d+)(?:, table \d+, row \d+)?", loc) for loc in spans]
        if all(matches) and len({match[1] for match in matches}) == 1:
            meta = {**meta, "evidence_type": "pdf_text", "pdf_page": int(matches[0][1])}
    text, summary = split_summary(hit.text)
    return {**meta, "text": text, **({"summary": summary} if summary else {})}


def passage_candidates(collection, query, keywords, filters, run, limit=RERANK_CANDIDATES):
    hits = hybrid_search(collection, query, keywords, filters=filters, candidates=50, limit=limit)
    if run is not None:
        run.record_search(hits)
    found = {}
    scores = {}
    for hit in hits.fused:
        ref = passage_ref(hit)
        found[ref] = evidence_record(hit)
        if hits.keyword_ms is None:
            scores[ref] = f"{ref} {hit.cosine:.4f} (cosine, vector only)"
        else:
            scores[ref] = f"{ref} RRF {hit.rrf:.5f} (keyword #{hit.keyword_rank or '–'}, vector #{hit.vector_rank or '–'})"
    return found, scores


def with_openings(ranked, groups, keywords, run):
    """Put each month's edition opening before that month's best passage, unless it is already there.

    The edition is the document of the month's best-ranked passage. Its opening is usually the headline, which a
    reranker often prefers to leave out in favour of passages deeper in the document. The opening comes from the
    keyword index's catalog, so no passage is sent to Cohere for this.
    """
    openings = {}
    with open_keyword_index(keywords) as (_, db):
        for group in groups:
            best = next((ref for ref in ranked if ref in group), None)
            opening = best and opening_passage(db, ranked[best]["snapshot_id"])
            if opening and (ref := passage_ref(opening)) not in ranked and ref not in openings:
                openings[best] = (ref, opening)
    if openings and run is not None:
        # Recording them as a search result lets a run's passage log (and the retrieval eval) resolve their refs.
        run.record_search(SearchResult([], [], [opening for _, opening in openings.values()], None, 0.0))
        run.searches.setdefault(f"search-{run.retrievals}", {})["opening_refs"] = [ref for ref, _ in openings.values()]
    result = {}
    for ref, source in ranked.items():
        if ref in openings:
            opening_ref, opening = openings[ref]
            result[opening_ref] = evidence_record(opening)
        result[ref] = source
    return result


def search_evidence(collection, query, keywords=None, filters=None, *, reranker, run=None, rank_query=None):
    """Hybrid search and rerank. Return the ranked passages, their fusion scores and the months with no edition.

    With reference months, each month is searched on its own and keeps its best passage after reranking, so one
    edition cannot crowd the others out of a multi-month comparison. Each month's edition (the document of that
    best passage) also contributes its opening passage, which usually holds the headline figures. Without
    reference months the result is the reranked passages alone.
    """
    months = filters.reference_months if filters else ()
    parts = [replace(filters, reference_months=(month,)) for month in months] or [filters]
    found, scores, groups, missing = {}, {}, [], []
    for part in parts:
        hits, part_scores = passage_candidates(collection, query, keywords, part, run,
                                               limit=max(10, RERANK_CANDIDATES // len(parts)))
        if months and not hits:
            missing.append(part.reference_months[0])
        found.update(hits)
        scores.update(part_scores)
        groups.append(set(hits))
    # The per-document cap is for open searches across many articles. A search with reference months already names
    # its documents, and capping it pushed passages of other meetings or editions into the five.
    ranked = rank_evidence(rank_query or query, found, reranker=reranker, groups=groups if len(parts) > 1 else (),
                           run=run, per_document=RESULTS if months else MAX_PER_DOCUMENT)
    if months and keywords is not None:
        ranked = with_openings(ranked, groups, keywords, run)
    return ranked, ", ".join(scores[ref] for ref in ranked if ref in scores), missing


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


def load_whole_table(db_path, passage):
    """Every saved row of the detected table that a table passage belongs to."""
    page, table = passage["pdf_page"], passage["table"]
    digest = json.loads(saved_snapshot(db_path, passage)[0])["metadata"]["source_sha256"]
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = [row for _, saved in saved_rows(db, digest, page) for row in saved if row["table"] == table]
    if not rows:
        raise ValueError("The table's rows are unavailable in the archive.")
    text = "\n".join(row["text"] for row in rows)
    if len(text) > 12000:
        raise ValueError("The table is too large to read whole. Use the indexed table passages.")
    first, last = rows[0]["row"], rows[-1]["row"]
    return {**passage, "text": text, "locator": f"PDF p. {page}, detected table {table}, rows {first}\u2013{last}"}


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
