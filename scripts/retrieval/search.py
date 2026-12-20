"""Turn a search request into its shown passages: request checks, candidates, reranking, the per-document cap and openings.

The research agent's search tool and the retrieval eval both call shown_passages, so the eval measures the search
the agent runs. The reranker is passed in: rerank.rerank_passages (Cohere) in production, a pretend one in tests.
"""

from collections import Counter
from dataclasses import dataclass, replace
from time import perf_counter
from urllib.parse import urlsplit
import re

from scripts.indexing.summaries import split_summary, with_summary
from scripts.security_patterns import evidence_for_model, has_instruction_override, redact_pii
from scripts.sources.permissions import withheld_note
from scripts.sources.publishers import SOURCE_IDS

from . import rerank
from .corpus import SearchFilters, has_reference_months, opening_passage
from .hybrid import RESULTS, hybrid_search
from .keyword import open_keyword_index
from .refs import passage_ref
from .rerank import RERANK_CANDIDATES

# One article can fill every shown slot with passages that say much the same. Two per document leave room for
# others, and a search whose candidates all come from one document still shows its best five.
MAX_PER_DOCUMENT = 2
# How a search's note says a requested month has no edition. Run records find missing months by this phrase.
NO_EDITION = "no indexed edition"
# A search's timed parts and the run totals (milliseconds) they are read from; bm25_ms stays None without a
# keyword index.
TIMED_PARTS = {"keyword": "bm25_ms", "vector": "vector_ms", "rerank": "rerank_ms"}


@dataclass(frozen=True)
class SearchRequest:
    """One ask for evidence: a query, optionally narrowed to one publisher and to reference months."""

    query: str
    source_id: str | None = None
    reference_months: tuple[str, ...] = ()


@dataclass
class Shown:
    passages: dict  # ref → citation record, in shown order
    passage_ids: dict  # ref → passage ID in the index
    scores: dict  # ref → fusion score line, for shown passages that came from the search (not openings)
    missing_months: list
    notes: list
    log: dict  # the search's entry in the run's search log
    declined: str | None = None  # why the request was not searched; its notes say how to fix it


def _declined(reason, note=None):
    return Shown({}, {}, {}, [], [note] if note else [], {}, declined=reason)


def shown_passages(collection, request, keywords, filters=None, *, question, multi_part, reranker, run,
                   withheld=frozenset):
    """Check a search request, search it, and keep the passages the answer model will see.

    filters are the run's active limits; the request narrows them. With reference months, each month is searched on
    its own and keeps its best passage after reranking, so one edition cannot crowd the others out of a multi-month
    comparison. Each month's edition (the document of that best passage) also contributes its opening passage, which
    usually holds the headline figures. Without reference months at most MAX_PER_DOCUMENT passages of one document
    are shown while others can take the place.

    withheld() gives the publishers whose text may not be read now. Their passages are left out before candidates are
    picked, so others take their place. It is asked again before the reranker and at the end, for a series switched off
    meanwhile. While there are any, the notes say so.

    A failed search raises with the log entry so far as the error's search_log, so the run can still save it.
    """
    query = request.query.strip()
    if not query:
        return _declined("Search needs a nonempty query.")
    if has_instruction_override(query):
        return _declined("Search query declined.")
    filters = filters or SearchFilters()
    # The agent's schema only offers valid IDs, but one can still arrive through the active filters or an old saved call.
    unknown = next((s for s in (request.source_id, filters.source_id) if s and s not in SOURCE_IDS), None)
    if unknown:
        return _declined("Search needs a different publisher.",
                        f"Unknown publisher {unknown!r}. Valid source_id values: {', '.join(SOURCE_IDS)}.")
    if request.source_id:
        if filters.source_id and filters.source_id != request.source_id:
            return _declined("Requested publisher is outside the active source filter.")
        filters = replace(filters, source_id=request.source_id)
    months = tuple(dict.fromkeys(request.reference_months))
    if len(months) > 6:
        return _declined("Search needs at most six reference months.")
    try:
        filters = replace(filters, reference_months=months)
    except ValueError as error:
        return _declined("Search needs different parameters.", str(error))
    filters = replace(filters, without=withheld())
    if filters.source_id in filters.without:
        log = {"route": "hybrid", "query": query, "source_id": filters.source_id, "requested": {}, "candidate_refs": [],
               "ranked_refs": [], "selected_refs": []}
        return Shown({}, {}, {}, [], [withheld_note({filters.source_id})], log)
    filters, notes = _applicable_months(filters, keywords)
    log = {"route": "hybrid", "query": query, "source_id": filters.source_id,
           "requested": {"reference_months": list(request.reference_months)} if request.reference_months else {}}
    # In a multi-part question the whole question would favour one article for every part, so each part is judged alone.
    with_question = question and question != query and not multi_part
    rank_query = f"{question}\nSearch focus: {query}" if with_question else query
    started, before = perf_counter(), {name: getattr(run, name) for name in TIMED_PARTS.values()}
    try:
        shown = _search(collection, query, rank_query, keywords, filters, reranker, run, log, withheld)
    except Exception as error:
        error.search_log = log
        raise
    finally:
        log["seconds"] = _seconds(run, started, before)
    shown.notes = shown.notes or notes
    if left_out := withheld():
        shown.passages = _readable(shown.passages, left_out)
        shown.notes = [*shown.notes, withheld_note(left_out)]
    return shown


def _readable(records, withheld):
    """The citation records whose publisher is known and not withheld."""
    if not withheld:
        return records
    return {ref: record for ref, record in records.items()
            if record.get("source_id") and record["source_id"] not in withheld}


def _seconds(run, started, before):
    """The search's seconds in all and per part, read as the growth of the run's totals during the search."""
    def part(name):
        now = getattr(run, name)
        return None if now is None else round((now - (before[name] or 0.0)) / 1000, 3)
    return {"total": round(perf_counter() - started, 3), **{key: part(name) for key, name in TIMED_PARTS.items()}}


def _applicable_months(filters, keywords):
    """The filters without their months, and a note saying so, when no edition could match them."""
    if not filters.reference_months:
        return filters, []
    if keywords is None:
        # Reference months live in the keyword index's catalog; without it, search dense vectors unfiltered.
        return replace(filters, reference_months=()), [
            "The keyword index is not built, so this searched without reference_months. Name the period in the query."]
    with open_keyword_index(keywords) as (_, db):
        tagged = has_reference_months(db, filters.source_id, filters.without)
    if tagged:
        return filters, []
    # The filter cannot match this publisher, so search it as a whole rather than spend a search on nothing.
    return replace(filters, reference_months=()), [
        f"No editions from {filters.source_id or 'any publisher'} are tagged with a reference month, so this "
        "searched without reference_months. Name the period in the query."]


def _search(collection, query, rank_query, keywords, filters, reranker, run, log, withheld):
    """Hybrid search each month (or the whole filter), rerank, and keep the shown passages."""
    months = filters.reference_months
    parts = [replace(filters, reference_months=(month,)) for month in months] or [filters]
    found, ids, scores, groups, missing = {}, {}, {}, [], []
    for part in parts:
        candidates = hybrid_search(collection, query, keywords, filters=part, candidates=50,
                                   limit=max(10, RERANK_CANDIDATES // len(parts)))
        run.record_search(candidates)
        if months and not candidates.fused:
            missing.append(part.reference_months[0])
        for hit in candidates.fused:
            ref = passage_ref(hit.id)
            found[ref], ids[ref] = evidence_record(hit), hit.id
            scores[ref] = (f"{ref} {hit.cosine:.4f} (cosine, vector only)" if candidates.keyword_ms is None else
                           f"{ref} RRF {hit.rrf:.5f} (keyword #{hit.keyword_rank or '–'}, vector #{hit.vector_rank or '–'})")
        groups.append({passage_ref(hit.id) for hit in candidates.fused})
    # The per-document cap is for open searches across many articles. A search with reference months already names
    # its documents, and capping it pushed passages of other meetings or editions into the five.
    ranked = _rank(rank_query, _readable(found, withheld()), reranker, run, log, groups=groups if len(parts) > 1 else (),
                   per_document=RESULTS if months else MAX_PER_DOCUMENT)
    if months and keywords is not None:
        ranked = _with_openings(ranked, groups, keywords, ids, log)
    publisher = f" from {filters.source_id}" if filters.source_id else ""
    notes = [", ".join(f"{month}: {NO_EDITION}{publisher} reports on this month" for month in missing)] if missing else []
    return Shown(ranked, {ref: ids[ref] for ref in ranked}, {ref: scores[ref] for ref in ranked if ref in scores},
                 missing, notes, log)


def reranker_texts(records):
    """What the reranker reads for each citation record: its title, reference month and screened text, with the summary.

    Only screened text is sent (instruction overrides removed, personal data masked); a record that cannot be shown
    is left out. The summary is model-written, so it is kept out of the evidence text (see evidence_record) and joins
    the heading only here, where it helps tell similar documents apart and nothing can quote it. The retrieval eval's
    single-search baseline ranks this same text.
    """
    texts = {}
    for key, source in records.items():
        visible = evidence_for_model(source)
        if not visible:
            continue
        summary = redact_pii(source.get("summary") or "")
        text = visible["text"] if not summary or has_instruction_override(summary) else with_summary(visible["text"], summary)
        texts[key] = "\n".join(str(value) for value in (visible.get("title"), visible.get("reference_period"), text) if value)
    return texts


def screened_for_reranking(question, passages):
    """The rerank query and reranker text for one unfiltered search of the question, screened as a search is.

    The retrieval eval's single-search baseline ranks these, so it reads what the agent's search sends the reranker.
    """
    if has_instruction_override(question):
        raise ValueError("Search query declined.")
    return redact_pii(question), reranker_texts({passage.id: evidence_record(passage) for passage in passages})


def _rank(query, found, reranker, run, log, *, groups, per_document):
    """Screen the candidates, rerank them, and return the kept citation records in ranked order.

    Only screened text (instruction overrides removed, personal data masked) is sent to the reranker. With groups,
    such as the editions of a multi-month question, each group keeps its best-ranked passage even below the top
    results, so every requested part reaches the model. At most per_document passages of one document are kept
    while others can take the place.
    """
    passages = reranker_texts(found)
    query = redact_pii(query)
    log.update(query_for_reranking=query, candidate_refs=list(passages), ranked_refs=[], selected_refs=[])
    if not passages:
        return {}

    # Cohere bills per search, not per result, so ask for the whole order and apply the per-document cap here.
    limit = len(passages)
    try:
        ranked = _rerank(reranker, query, passages, limit, run)
    except Exception as error:
        run.outcome = "rerank_error"
        if isinstance(error, rerank.RerankError):
            raise
        status = getattr(error, "status_code", None)
        raise rerank.RerankError(f"Cohere reranking failed ({f'HTTP {status}' if status else type(error).__name__}).") from error
    selected = _select(ranked, found, groups, per_document)
    log.update(ranked_refs=ranked, ranking_requested=limit, selected_refs=selected)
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
        run.rerank_calls += sent
        run.rerank_ms += (perf_counter() - started) * 1000
        # One unreported total makes the run's total unknown rather than understated.
        if run.rerank_search_units is not None:
            run.rerank_search_units = None if units is None else run.rerank_search_units + units


def _select(ranked, found, groups, per_document):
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


def _with_openings(ranked, groups, keywords, ids, log):
    """Put each month's edition opening before that month's best passage, unless it is already there.

    The edition is the document of the month's best-ranked passage. Its opening is usually the headline, which a
    reranker often prefers to leave out in favour of passages deeper in the document. The opening comes from the
    keyword index's catalog, so no passage is sent to the reranker for this.
    """
    openings = {}
    with open_keyword_index(keywords) as (_, db):
        for group in groups:
            best = next((ref for ref in ranked if ref in group), None)
            opening = best and opening_passage(db, ranked[best]["snapshot_id"])
            if opening and (ref := passage_ref(opening.id)) not in ranked and ref not in openings:
                openings[best] = (ref, opening)
    if openings:
        log["opening_refs"] = [ref for ref, _ in openings.values()]
    result = {}
    for ref, source in ranked.items():
        if ref in openings:
            opening_ref, opening = openings[ref]
            result[opening_ref], ids[opening_ref] = evidence_record(opening), opening.id
        result[ref] = source
    return result


def evidence_record(hit):
    """The citation record of a passage: its metadata, text and evidence type.

    The document summary is taken out of the text and kept under "summary": it is not what the publisher wrote, so
    the answer model must not see it as evidence and a quote from it must not verify a claim. Only the reranker
    reads it (reranker_texts); evidence_for_model passes on a fixed list of fields that does not include it.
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
