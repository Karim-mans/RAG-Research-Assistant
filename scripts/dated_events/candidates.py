"""List the dated events EIA's outlooks and articles report, each with its checked quote and its availability level.

Everything listed is a candidate only: nothing here is shown until it is in the reviewed file (review.py).
"""

from collections import defaultdict
from datetime import date
import hashlib
import json
import re

from scripts.ingestion.availability import ESTIMATED, UNKNOWN, snapshot_availability
from scripts.rag_assistant.research_agent.utils.citations import comparable, compared_quote, quoted_in
from scripts.retrieval.corpus import Passage
from scripts.retrieval.refs import passage_ref
from scripts.retrieval.search import evidence_record
from scripts.sources.publishers import PUBLISHERS

from .finder import DAY, MONTHS, find_events, named_day

FIRST_DAY = date(2025, 1, 1)  # the replay starts with the January 2025 edition
LABEL_LENGTH = 80

# A line in which EIA says it changed an article or an outlook's report after publishing it.
_EDITED = re.compile(rf"\b(?:reposted|This (?:TIE|article) was updated)\b[^.]*? on (?:\w+day, )?(?={DAY.pattern})", re.I)


def find_candidates(archive, corpus):
    """Every event the corpus's outlooks and articles report since 2025, oldest first, and how many sentences were
    left out because their passage does not hold them. Both databases are only read."""
    found, unverified = {}, 0
    edits = _edit_days(corpus)
    for passage, published, period in _passages(corpus):
        source = evidence_record(passage)
        report = source.get("evidence_type") == "pdf_text"
        if passage.metadata["source_id"] == "eia_steo" and not report:
            continue  # a notice page, not the outlook
        body = source["text"].partition("\n\n")[2]
        for event in find_events(body, published, wrapped=report):
            if event.day < FIRST_DAY:
                continue
            if not quoted_in(compared_quote(event.quote), source):
                unverified += 1
                continue
            url = source["canonical_url"]
            key = _event_id(event, url)
            if key in found:
                continue
            level = snapshot_availability(archive, source["snapshot_id"], published)
            if level == ESTIMATED and any(day > published for day in edits[_document(passage, published)]):
                level = UNKNOWN
            found[key] = {
                "id": key, "day": event.day.isoformat(), "year_stated": event.year_stated,
                "commodities": list(event.commodities), "label": label(event.quote), "quote": event.quote,
                "passage_ref": passage_ref(passage.id), "source_id": source["source_id"],
                "publisher": PUBLISHERS[source["source_id"]],
                "title": _outlook(period) if report and period else source["title"],
                "url": f"{url}#page={source['pdf_page']}" if report and source.get("pdf_page") else url,
                "published_on": published.isoformat(), "collected_on": source["retrieved_at"][:10],
                "availability": level}
    return {"candidates": sorted(found.values(), key=lambda event: (event["day"], event["published_on"], event["id"])),
            "unverified": unverified}


def label(quote):
    """A short name for the event in EIA's words: the start of the sentence, without its opening day."""
    text = re.sub(rf"^On {DAY.pattern} ?, ", "", quote).rstrip(".! ")
    if len(text) > LABEL_LENGTH:
        text = text[:LABEL_LENGTH].rpartition(" ")[0] + "…"
    return text[:1].upper() + text[1:]


def _event_id(event, url):
    """The same for the same sentence of the same document in any archive, whose snapshot numbers differ."""
    return hashlib.sha256("\n".join((event.day.isoformat(), comparable(event.quote), url)).encode()).hexdigest()[:10]


def _passages(corpus):
    """The text passages of dated outlooks and articles, with the publication day and the outlook's month. Workbook
    and table rows, most of the outlook's passages, are left out."""
    rows = corpus.execute("""
        SELECT p.id, p.text, p.metadata, r.published_on, r.reference_period
        FROM releases r JOIN passages p USING (snapshot_id)
        WHERE r.source_id IN ('eia_news', 'eia_steo') AND r.published_on IS NOT NULL
          AND coalesce(p.metadata ->> '$.evidence_type', '') NOT IN ('workbook', 'pdf_table')
        ORDER BY r.published_on, p.position""")
    for key, text, metadata, published, period in rows:
        yield Passage(key, text, json.loads(metadata)), date.fromisoformat(published), period


def _edit_days(corpus):
    """The days EIA says it changed a document, which its pages carry only in words: in the article itself, or in a
    notice beside the outlook's report."""
    days = defaultdict(set)
    for passage, published, _ in _passages(corpus):
        for match in _EDITED.finditer(passage.text):
            if day := named_day(DAY.match(passage.text, match.end()), "", published):
                days[_document(passage, published)].add(day)
    return days


def _document(passage, published):
    """What an edit applies to: one article, or the outlook edition of that day with its notices."""
    meta = passage.metadata
    return (meta["source_id"], published if meta["source_id"] == "eia_steo" else meta["snapshot_id"])


def _outlook(period):
    year, month = period.split("-")
    return f"Short-Term Energy Outlook, {MONTHS[int(month) - 1]} {year}"
