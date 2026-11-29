"""Extract the table rows on every PDF page during ingestion and keep them in the archive for indexing."""

from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
import json
import logging

from filelock import FileLock

from . import pdf

# Pages per Docling conversion. One conversion amortizes the model overhead across a run of pages.
RUN_SIZE = 20
# Rows are saved per extractor, so a Docling upgrade or a change to the row rules extracts the pages again.
# v2 numbers tables within their page (v1, a file cache, numbered some of them across the whole document).
EXTRACTOR = version("docling") + "-v2"

logger = logging.getLogger(__name__)


def extracted_pages(db, digest):
    rows = db.execute("SELECT page FROM pdf_table_pages WHERE sha256=? AND extractor=?", (digest, EXTRACTOR))
    return {page for (page,) in rows}


def saved_rows(db, digest, page=None):
    """Yield (page, rows) for one PDF revision in page order, from the current extractor."""
    sql = "SELECT page, rows_json FROM pdf_table_pages WHERE sha256=? AND extractor=?"
    values = [digest, EXTRACTOR]
    if page is not None:
        sql += " AND page=?"
        values.append(page)
    for number, rows in db.execute(sql + " ORDER BY page", values).fetchall():
        yield number, json.loads(rows)


def save_pages(db, digest, results):
    with db:
        db.executemany("INSERT OR REPLACE INTO pdf_table_pages VALUES (?, ?, ?, ?, ?)", [
            (digest, page, EXTRACTOR, json.dumps(result["rows"], ensure_ascii=False),
             json.dumps(result["notes"], ensure_ascii=False)) for page, result in results.items()])


def page_runs(pages, ocr_pages, size=RUN_SIZE):
    """Group consecutive pages that share an OCR setting, at most size pages per group."""
    run = []
    for page in pages:
        if run and (page != run[-1] + 1 or (page in ocr_pages) != (run[0] in ocr_pages) or len(run) == size):
            yield run
            run = []
        run.append(page)
    if run:
        yield run


def extract_tables(raw, digest, db, page_count, ocr_pages=(), *, size=RUN_SIZE):
    """Save the rows on each unextracted page of one PDF revision. Return (pages saved, pages failed).

    A failed page is left unsaved rather than saved as empty, so the next run retries it. Each run of pages
    is committed on its own, so an interrupted extraction keeps what it finished.
    """
    from docling.datamodel.base_models import DocumentStream

    ocr = set(ocr_pages)
    done = extracted_pages(db, digest)
    pending = list(page_runs([n for n in range(1, page_count + 1) if n not in done], ocr, size))
    saved = failed = 0
    while pending:
        run = pending.pop(0)
        try:
            stream = DocumentStream(name="source.pdf", stream=BytesIO(raw))
            parsed = pdf.parse_pdf(stream, pages=(run[0], run[-1]), ocr=run[0] in ocr)
            results = pdf.table_pages(parsed)
        except Exception as error:
            if len(run) > 1:
                # Retry page by page so one unreadable page does not lose the rest of the run.
                pending[:0] = [[page] for page in run]
            else:
                failed += 1
                logger.warning("Table extraction failed on page %d of %s (%s)", run[0], digest[:12], type(error).__name__)
            continue
        save_pages(db, digest, {page: results.get(page, {"rows": [], "notes": []}) for page in run})
        saved += len(run)
    return saved, failed


def prepare_tables(db, data_dir, *, source=None, report=lambda message: print(message, flush=True)):
    """Extract tables for every PDF revision with unextracted pages, optionally for one publisher only.

    Return (pages saved, pages failed).
    """
    revisions = {}
    for snapshot, digest, pages, ocr_pages in db.execute("""
            SELECT id, document_json->>'$.metadata.source_sha256',
                   json_array_length(coalesce(document_json->'$.metadata.pdf_pages', document_json->'$.paragraphs')),
                   coalesce(document_json->'$.metadata.ocr_pages', '[]')
            FROM snapshots WHERE document_json->>'$.metadata.pdf_text_version' IS NOT NULL
              AND (? IS NULL OR document_json->>'$.source' = ?) ORDER BY id""", (source, source)).fetchall():
        revisions.setdefault(digest, (snapshot, pages, json.loads(ocr_pages)))
    saved = failed = 0
    # One extraction at a time keeps a single set of models in memory.
    with FileLock(str(data_dir / "pdf_tables.lock")):
        for digest, (snapshot, pages, ocr_pages) in revisions.items():
            if len(extracted_pages(db, digest)) >= pages:
                continue
            raw = db.execute("SELECT raw_html FROM snapshots WHERE id=?", (snapshot,)).fetchone()[0]
            if sha256(raw).hexdigest() != digest:
                report(f"Skipped tables for snapshot {snapshot}: the saved PDF does not match its digest.")
                failed += pages
                continue
            done, errors = extract_tables(raw, digest, db, pages, ocr_pages)
            report(f"Extracted tables from {done} pages of snapshot {snapshot}" + (f"; {errors} failed." if errors else "."))
            saved += done
            failed += errors
    return saved, failed
