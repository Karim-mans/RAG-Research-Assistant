"""Export the archive's snapshots as the passage corpus that both search indexes are built from."""

from contextlib import closing
from datetime import date
from itertools import groupby
import json
import re
import sqlite3

from scripts.dated_events.finder import EDITED, named_day
from scripts.ingestion.availability import last_edit
from scripts.ingestion.common import table_titles
from scripts.ingestion.evidence import unprepared_files
from scripts.ingestion.pdf_tables import saved_rows
from scripts.ingestion.sections import evidence_sections, located_text, source_location
from scripts.retrieval.corpus import Passage, open_corpus, save_corpus
from scripts.sources.cpi import MONTHS, monthly_metadata, superseded_metadata
from scripts.sources.file_dates import file_date, file_dates
from scripts.sources.meetings import meeting_metadata
from scripts.sources.publishers import PUBLISHERS
from scripts.sources.registry import unsearched_publishers

from .chunking import chunks_with_overlap, row_chunks
from .summaries import current_summaries, is_workbook, with_summary


def asset_editions(db):
    """The edition month of each registered file that has one, such as an outlook report or workbook, by digest.

    A file registered under two editions is left untagged rather than guessed.
    """
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='source_assets'").fetchone():
        return {}
    editions = {}
    for digest, month in db.execute("""SELECT sha256, metadata_json->>'$.edition' FROM source_assets
                                       WHERE metadata_json->>'$.edition' IS NOT NULL"""):
        editions.setdefault(digest, set()).add(month)
    return {digest: months.pop() for digest, months in editions.items() if len(months) == 1}


ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def in_words(match):
    year, month, day = match.groups()
    return f"{int(day)} {MONTHS[int(month) - 1]} {year}"


def context_line(metadata):
    """The publisher and a date in words, which many titles lack or give as an ISO date only.

    An edition tagged with the month it reports on names that month and not its publication date, so a March
    bulletin published in April does not match searches for April. Otherwise a date in the title (a Fed meeting)
    is written in words, or else the publication date.
    """
    parts = [PUBLISHERS.get(metadata["source_id"], metadata["source_id"])]
    if month := metadata.get("reference_period"):
        year, number = month.split("-")
        parts.append(f"reports on {MONTHS[int(number) - 1]} {year}")
    elif match := ISO_DATE.search(metadata.get("title") or ""):
        parts.append(in_words(match))
    elif match := ISO_DATE.match(metadata.get("published_on") or ""):
        parts.append(f"published {in_words(match)}")
    return " · ".join(parts)


def with_context(text, metadata):
    """Add the context line under the heading. Chunks are cut with the plain heading first, so their
    boundaries and IDs do not change; a passage can end up a few tokens over the chunk limit."""
    heading, _, body = text.partition("\n\n")
    return f"{heading}\n{context_line(metadata)}\n\n{body}"


def with_table_title(text, ordinal, title):
    """Add the table's label to the heading block, so a bare "Median" row says which variable it is the median of."""
    heading, _, body = text.partition("\n\n")
    return f"{heading}\nTable {ordinal} · {title}\n\n{body}"


def labelled_tables(doc, raw):
    """The page's label of each of the document's tables, by ordinal. A table is matched by its rows, so a table the
    collector left out of the snapshot cannot shift a label onto the wrong one; tables with the same rows but
    different labels stay unlabelled, since there is no telling which is which."""
    raw = raw.encode() if isinstance(raw, str) else raw
    if not raw or b"aria-labelledby" not in raw:
        return {}
    labels = {}
    for rows, title in table_titles(raw):
        labels.setdefault(json.dumps(rows, sort_keys=True), set()).add(title)
    return {n: next(iter(found)) for n, table in enumerate(doc.get("tables", []), 1)
            if len(found := labels.get(json.dumps(table["rows"], sort_keys=True), ())) == 1}


def edited_on(doc, collected):
    """The last day the publisher is known to have edited this copy's text, or None. An edit without a day that can be
    read counts as made by the day the copy was collected."""
    published = doc["published_on"]
    days = [last_edit(doc["metadata"].get("updated_at"), doc.get("correction_notices") or [])]
    if doc["source"] == "eia_news" and published:
        # EIA says so only in the article's own words.
        days += [named_day(notice, "", date.fromisoformat(published)) if notice[1] else None
                 for paragraph in doc["paragraphs"] for notice in EDITED.finditer(paragraph)]
    return collected[:10] if None in days else max(map(str, days)) or None


def passages(db, encoding):
    """Yield every snapshot's passages in snapshot order, with the metadata needed to cite each one.

    A PDF's extracted tables follow its page text, so the text passages keep their IDs as tables are added.
    A document's summary, when it has a current one, is added to each text passage after the chunks are cut, so
    it never changes a passage ID or boundary. Table and workbook passages get none: a table's heading names
    its table, and one summary repeated on thousands of table passages would only make them alike.

    A source the registry marks "searched": false (BEA's PCE table) is left out: its snapshots hold figures that only
    the pages read, straight from the archive, so they get no passages, no embeddings and no place in either index.
    """
    has_tables = db.execute("SELECT 1 FROM sqlite_master WHERE name='pdf_table_pages'").fetchone()
    editions = asset_editions(db)
    dates = file_dates(db)
    summaries = current_summaries(db)
    unsearched = sorted(unsearched_publishers())
    rows = db.execute(f"""
        SELECT m.document_id, m.source_id, m.snapshot_id, m.content_hash, m.title,
               m.canonical_url, m.published_on, m.retrieved_at, m.byline, s.document_json,
               CASE WHEN json_array_length(s.document_json, '$.tables') > 0 THEN s.raw_html END AS raw_html
        FROM document_metadata AS m JOIN snapshots AS s ON s.id = m.snapshot_id
        WHERE m.source_id NOT IN ({", ".join("?" * len(unsearched))})
        ORDER BY m.snapshot_id""", unsearched)
    for row in rows:
        metadata = dict(row)
        doc = json.loads(metadata.pop("document_json"))
        titles = labelled_tables(doc, metadata.pop("raw_html"))
        metadata.update(monthly_metadata(doc))
        if month := editions.get(doc["metadata"].get("source_sha256")):
            metadata.setdefault("reference_period", month)
        # A meeting's month, that of a version an ONS bulletin replaced and the day of an edit go only to the releases
        # table. In `metadata`, the context line would say that the passage "reports on" the month, and change the text
        # of passages that are embedded already.
        release = {**meeting_metadata(doc), **superseded_metadata(doc)}
        if edited := edited_on(doc, row["retrieved_at"]):
            release["edited_on"] = edited
        byline = metadata.pop("byline")
        if not metadata["document_id"]:
            raise ValueError("Document ID missing. Run uv run python -m scripts.ingestion --migrate-metadata.")
        metadata = {key: value for key, value in metadata.items() if value is not None}
        # An undated file's date is kept apart from `metadata`, which the context line is built from: there it would
        # change the passage text, which would then need embedding again.
        day = None if "published_on" in metadata else file_date(doc, dates)
        dated = {"published_on": day} if day else {}
        prefix = f"{row['document_id']}:{row['snapshot_id']}:{row['content_hash']}"
        for section, texts, locations in evidence_sections(doc):
            page = int(section[5:]) if section.startswith("page-") else None
            title = f"{row['title']} · PDF p. {page}" if page else row["title"]
            chunks = chunks_with_overlap(title, texts if page else located_text(texts, locations), byline, encoding)
            for ordinal, chunk in enumerate(chunks, 1):
                suffix = str(ordinal) if section == "body" else f"{section}.{ordinal}"
                detail = {"section": section} if section != "body" else {}
                if page:
                    detail.update(pdf_page=page, evidence_type="pdf_text")
                elif section.startswith("table-"):
                    detail["evidence_type"] = "html_table"
                    if title := titles.get(int(section.removeprefix("table-"))):
                        detail["table_title"] = title
                elif is_workbook(doc["metadata"].get("document_type"), row["canonical_url"]):
                    detail["evidence_type"] = "workbook"
                if locations:
                    detail["locator"] = source_location(locations, chunk.paragraph_start, chunk.paragraph_end)
                # Workbook rows are searched by edition month and are two thirds of the corpus: they keep the plain heading.
                text = chunk.text if detail.get("evidence_type") == "workbook" else with_context(chunk.text, metadata)
                if "table_title" in detail:
                    text = with_table_title(text, section.removeprefix("table-"), detail["table_title"])
                summary = summaries.get(row["snapshot_id"])
                if summary and detail.get("evidence_type") != "workbook":
                    text = with_summary(text, summary)
                yield Passage(f"{prefix}:{suffix}", text, {
                    **metadata, **dated, **release, **detail, "paragraph_start": chunk.paragraph_start, "paragraph_end": chunk.paragraph_end,
                    "overlap_tokens": len(encoding.encode_ordinary(chunk.overlap)),
                })
        if has_tables and doc["metadata"].get("pdf_text_version"):
            yield from table_passages(db, prefix, doc, metadata, encoding, {**dated, **release})


def table_passages(db, prefix, doc, metadata, encoding, release):
    """One passage per detected table, split between rows to stay within the token limit. `release` holds what the
    context line leaves out: a publication date the export gave an undated file, and the release's tags (see passages)."""
    link = doc["metadata"].get("pdf_url") or metadata["canonical_url"]
    for page, rows in saved_rows(db, doc["metadata"]["source_sha256"]):
        for table, entries in groupby(rows, key=lambda r: r["table"]):
            entries = list(entries)
            heading = f"{metadata['title']} · PDF p. {page}, table {table}"
            section = f"page-{page}-table-{table}"
            start = 0
            for ordinal, group in enumerate(row_chunks(heading, [r["text"] for r in entries], encoding), 1):
                first, last = entries[start]["row"], entries[start + len(group) - 1]["row"]
                start += len(group)
                rows_label = f"row {first}" if first == last else f"rows {first}\u2013{last}"
                yield Passage(f"{prefix}:{section}.{ordinal}", with_context("\n".join([heading, "", *group]), metadata), {
                    **metadata, **release, "section": section, "pdf_page": page, "table": table, "evidence_type": "pdf_table",
                    "locator": f"PDF p. {page}, detected table {table}, {rows_label}",
                    "source_link": f"{link}#page={page}", "paragraph_start": page, "paragraph_end": page,
                    "overlap_tokens": 0,
                })


def export_corpus(db_path, corpus, encoding):
    """Write the passage corpus from the archive's snapshots. The archive is opened read-only."""
    with closing(open_corpus(db_path)) as db:
        pending = unprepared_files(db)
        db.row_factory = sqlite3.Row
        count = save_corpus(corpus, passages(db, encoding))
    if pending:
        print(f"{pending} downloaded source files have no prepared snapshot and are missing from the corpus. "
              "Run uv run python -m scripts.ingestion --prepare-only, then index again.")
    return count
