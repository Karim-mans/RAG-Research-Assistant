"""Export the archive's snapshots as the passage corpus that both search indexes are built from."""

from contextlib import closing
import json
import sqlite3

from scripts.ingestion.evidence import unprepared_files
from scripts.ingestion.sections import evidence_sections, located_text, source_location
from scripts.retrieval.corpus import Passage, open_corpus, save_corpus
from scripts.sources.cpi import monthly_metadata

from .chunking import chunks_with_overlap


def passages(db, encoding):
    """Yield every snapshot's passages in snapshot order, with the metadata needed to cite each one."""
    rows = db.execute("""
        SELECT m.document_id, m.source_id, m.snapshot_id, m.content_hash, m.title,
               m.canonical_url, m.published_on, m.retrieved_at, m.byline, s.document_json
        FROM document_metadata AS m JOIN snapshots AS s ON s.id = m.snapshot_id
        ORDER BY m.snapshot_id""")
    for row in rows:
        metadata = dict(row)
        doc = json.loads(metadata.pop("document_json"))
        metadata.update(monthly_metadata(doc))
        byline = metadata.pop("byline")
        if not metadata["document_id"]:
            raise ValueError("Document ID missing. Run uv run python -m scripts.ingestion --migrate-metadata.")
        metadata = {key: value for key, value in metadata.items() if value is not None}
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
                elif doc["metadata"].get("document_type") == "source_file" and row["canonical_url"].split("?")[0].lower().endswith(".xlsx"):
                    detail["evidence_type"] = "workbook"
                if locations:
                    detail["locator"] = source_location(locations, chunk.paragraph_start, chunk.paragraph_end)
                yield Passage(f"{prefix}:{suffix}", chunk.text, {
                    **metadata, **detail, "paragraph_start": chunk.paragraph_start, "paragraph_end": chunk.paragraph_end,
                    "overlap_tokens": len(encoding.encode_ordinary(chunk.overlap)),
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
