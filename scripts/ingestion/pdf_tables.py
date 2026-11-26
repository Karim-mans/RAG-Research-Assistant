"""Extract the table rows on every PDF page at ingest time, and read them back when answering."""

from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
import json
import logging
import re

from filelock import FileLock

from . import pdf

# Pages per Docling conversion. One conversion amortizes the model overhead across a run of pages.
RUN_SIZE = 20
NOT_EXTRACTED = "No table rows were extracted for this page."

logger = logging.getLogger(__name__)


def cache_path(directory, digest, page):
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or page < 1:
        raise ValueError("Invalid PDF revision or page.")
    return directory / "pdf_tables" / (version("docling") + "-v1") / digest / f"{page}.json"


def cached(directory, digest, page):
    """Return the saved rows and notes for a page, or None if the page has not been extracted."""
    path = cache_path(directory, digest, page)
    return json.loads(path.read_text()) if path.is_file() else None


def lookup(directory, digest, page):
    """Read a page's table rows. A page without saved rows has no verified table evidence."""
    return cached(directory, digest, page) or {"rows": [], "notes": [NOT_EXTRACTED]}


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


def extract_tables(raw, digest, directory, page_count, ocr_pages=(), *, size=RUN_SIZE):
    """Save the rows on each uncached page of one PDF revision. Return (pages saved, pages failed).

    A failed page is left uncached rather than saved as empty, so the next preparation retries it.
    """
    from docling.datamodel.base_models import DocumentStream

    ocr = set(ocr_pages)
    missing = [n for n in range(1, page_count + 1) if not cache_path(directory, digest, n).is_file()]
    pending = list(page_runs(missing, ocr, size))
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
        for page in run:
            pdf.write_json(cache_path(directory, digest, page), results.get(page, {"rows": [], "notes": []}))
        saved += len(run)
    return saved, failed


def prepare_tables(db, data_dir, *, report=lambda message: print(message, flush=True)):
    """Extract tables for every PDF revision in the archive with uncached pages. Return (pages saved, pages failed)."""
    revisions = {}
    for snapshot, digest, pages, ocr_pages in db.execute("""
            SELECT id, document_json->>'$.metadata.source_sha256',
                   json_array_length(coalesce(document_json->'$.metadata.pdf_pages', document_json->'$.paragraphs')),
                   coalesce(document_json->'$.metadata.ocr_pages', '[]')
            FROM snapshots WHERE document_json->>'$.metadata.pdf_text_version' IS NOT NULL ORDER BY id"""):
        revisions.setdefault(digest, (snapshot, pages, json.loads(ocr_pages)))
    saved = failed = 0
    root = data_dir / "pdf_tables"
    root.mkdir(parents=True, exist_ok=True)
    # One extraction at a time keeps a single set of models in memory.
    with FileLock(str(root / "extract.lock")):
        for digest, (snapshot, pages, ocr_pages) in revisions.items():
            if all(cache_path(data_dir, digest, n).is_file() for n in range(1, pages + 1)):
                continue
            raw = db.execute("SELECT raw_html FROM snapshots WHERE id=?", (snapshot,)).fetchone()[0]
            if sha256(raw).hexdigest() != digest:
                report(f"Skipped tables for snapshot {snapshot}: the saved PDF does not match its digest.")
                failed += pages
                continue
            done, errors = extract_tables(raw, digest, data_dir, pages, ocr_pages)
            report(f"Extracted tables from {done} pages of snapshot {snapshot}" + (f"; {errors} failed." if errors else "."))
            saved += done
            failed += errors
    return saved, failed
