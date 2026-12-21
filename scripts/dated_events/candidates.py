"""List the dated events EIA's outlooks and articles report, each with its checked quote and its availability level.

Everything listed is a candidate only: nothing here is shown until it is in the reviewed file (review.py).
"""

from datetime import date
import hashlib
import json
import re

from scripts.ingestion.availability import ESTIMATED, UNKNOWN, snapshot_availability
from scripts.rag_assistant.research_agent.utils.citations import comparable, compared_quote, quoted_in
from scripts.retrieval.corpus import Passage
from scripts.retrieval.refs import passage_ref
from scripts.retrieval.search import evidence_record
from scripts.sources.cpi import MONTHS
from scripts.sources.publishers import PUBLISHERS

from .finder import DAY, find_events, named_day

FIRST_DAY = date(2025, 1, 1)  # the replay starts with the January 2025 edition

# EIA saying it changed an article or an outlook's report after publishing it, often with the day (DAY's groups).
_EDITED = re.compile(rf"\b(?:reposted|(?:TIE|article) (?:was|has been) (?:updated|modified|corrected))\b"
                     rf"(?:[^.]*? on (?:\w+day, )?{DAY.pattern})?", re.I)


def find_candidates(archive, corpus):
    """Every event the corpus's outlooks and articles report since 2025, oldest first, and how many sentences were
    left out because their passage does not hold them. Both databases are only read."""
    found, unverified = {}, 0
    edited = edited_later(corpus)
    for passage, published, period in text_passages(corpus):
        source = {**evidence_record(passage), "id": passage.id}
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
            key = _event_id(event, source["canonical_url"])
            if key in found:
                continue
            found[key] = {"id": key, **_candidate(event, source, published, period),
                          "availability": availability_on_date(archive, passage, published, edited)}
    return {"candidates": sorted(found.values(), key=lambda event: (event["day"], event["published_on"], event["id"])),
            "unverified": unverified}


def availability_on_date(archive, passage, published, edited):
    """The availability of a passage's copy on its document's date. `edited` is edited_later(corpus): a document EIA
    says it changed after its date is unknown then, even where the archive shows nothing."""
    found = snapshot_availability(archive, passage.metadata["snapshot_id"], published)
    return UNKNOWN if found == ESTIMATED and _document(passage, published) in edited else found


def _candidate(event, source, published, period):
    """What the list shows of an event: the sentence, and the document it comes from."""
    url, report = source["canonical_url"], source.get("evidence_type") == "pdf_text"
    return {"day": event.day.isoformat(), "year_stated": event.year_stated, "commodities": list(event.commodities),
            "quote": event.quote, "passage_ref": passage_ref(source["id"]),
            "source_id": source["source_id"], "publisher": PUBLISHERS[source["source_id"]],
            "title": _outlook(period) if report and period else source["title"],
            "url": f"{url}#page={source['pdf_page']}" if report and source.get("pdf_page") else url,
            "published_on": published.isoformat(), "collected_on": source["retrieved_at"][:10]}


def _event_id(event, url):
    """The same for the same sentence of the same document in any archive, whose snapshot numbers differ."""
    return hashlib.sha256("\n".join((event.day.isoformat(), comparable(event.quote), url)).encode()).hexdigest()[:10]


def text_passages(corpus):
    """The text passages of dated outlooks and articles, with the publication day and the outlook's reference
    month. Workbook and table rows, most of the outlook's passages, are left out."""
    rows = corpus.execute("""
        SELECT p.id, p.text, p.metadata, r.published_on, r.reference_period
        FROM releases r JOIN passages p USING (snapshot_id)
        WHERE r.source_id IN ('eia_news', 'eia_steo') AND r.published_on IS NOT NULL
          AND coalesce(p.metadata ->> '$.evidence_type', '') NOT IN ('workbook', 'pdf_table')
        ORDER BY r.published_on, p.position""")
    for key, text, metadata, published, period in rows:
        yield Passage(key, text, json.loads(metadata)), date.fromisoformat(published), period


def edited_later(corpus):
    """The documents EIA says it changed after their date, which its pages carry only in words: in the article itself,
    or in a notice beside the outlook's report. A notice that gives no day counts, since the change may have been later."""
    return {_document(passage, published) for passage, published, _ in text_passages(corpus)
            for notice in _EDITED.finditer(passage.text)
            if not notice[1] or (day := named_day(notice, "", published)) is None or day > published}


def _document(passage, published):
    """What an edit applies to: one article, or the outlook edition of that day with its notices."""
    meta = passage.metadata
    return (meta["source_id"], published if meta["source_id"] == "eia_steo" else meta["snapshot_id"])


def _outlook(period):
    year, month = period.split("-")
    return f"Short-Term Energy Outlook, {MONTHS[int(month) - 1]} {year}"
