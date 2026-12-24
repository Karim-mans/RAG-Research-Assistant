"""Produce citable source text from published files without selecting topics or metrics."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

from .common import extract_body, parse_html
from .storage import SCHEMA_VERSION, schema_version, asset_path, store_article


def html_table_blocks(tables):
    for n, table in enumerate(tables, 1):
        headings = {}
        occupied = {}
        previous_header = False
        table_width = 0
        for r, row in enumerate(table.get("rows", []), 1):
            col = 0
            nonempty = [c for c in row if c["text"].strip()]
            header_row = bool(nonempty) and all(c.get("element") == "th" for c in nonempty)
            # One heading across the whole table ("Memo: Projected appropriate policy path") labels the rows below
            # it; it is not a new set of column headings, so the years and statistics above stay attached.
            if header_row and len(row) == 1 and table_width > 1 and int(row[0].get("colspan") or 1) >= table_width:
                yield f"Table {table.get('ordinal', n)}, row {r}", " | ".join(filter(None, [table.get("caption"), row[0]["text"].strip()]))
                continue
            if header_row and not previous_header:
                headings.clear()
            previous_header = header_row
            parts = []
            for cell in row:
                while occupied.get(col, 0) >= r:
                    col += 1
                value = cell["text"].strip()
                span = max(1, int(cell.get("colspan") or 1))
                for c in range(col, col + span):
                    occupied[c] = r + max(1, int(cell.get("rowspan") or 1)) - 1
                    if header_row and value:
                        headings.setdefault(c, []).append(value)
                if value:
                    parts.append(" / ".join([*(() if header_row else headings.get(col, [])), value]))
                col += span
            table_width = max(table_width, col)
            if parts:
                yield f"Table {table.get('ordinal', n)}, row {r}", " | ".join(filter(None, [table.get("caption"), *parts]))


def workbook_blocks(raw):
    from openpyxl import load_workbook

    book = load_workbook(BytesIO(raw), read_only=True, data_only=False)
    values = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        for sheet in book.worksheets:
            # Some publishers include formatting far beyond the last data cell.
            sheet.reset_dimensions()
            cached = values[sheet.title]
            cached.reset_dimensions()
            for row, evaluated in zip(sheet.rows, cached.rows, strict=True):
                parts = []
                coordinates = []
                for cell, result in zip(row, evaluated, strict=True):
                    value = result.value if result.value is not None else cell.value
                    if value is not None:
                        if result.value is None and cell.data_type == "f" and not isinstance(value, str):
                            value = getattr(value, "text", None) or dict(value)
                        coordinates.append(cell.coordinate)
                        parts.append(f"{cell.column_letter}={value}")
                if parts:
                    address = coordinates[0] if len(coordinates) == 1 else f"{coordinates[0]}:{coordinates[-1]}"
                    yield f"{sheet.title}!{address}", " | ".join(parts)
    finally:
        book.close()
        values.close()


def json_blocks(node, path="$", context=()):
    # Group scalar fields of each object and carry parent fields into nested records.
    if isinstance(node, dict):
        fields = [f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in node.items()
                  if not isinstance(v, (dict, list))]
        if fields or not node:
            yield path, " | ".join((*context, *fields)) or "{}"
        for k, v in node.items():
            if isinstance(v, (dict, list)):
                yield from json_blocks(v, f"{path}[{json.dumps(k, ensure_ascii=False)}]", (*context, *fields))
    elif isinstance(node, list):
        if not node:
            yield path, " | ".join((*context, "[]"))
        for i, v in enumerate(node):
            yield from json_blocks(v, f"{path}[{i}]", context)
    else:
        yield path, " | ".join((*context, json.dumps(node, ensure_ascii=False)))


class Unreadable(ValueError):
    """Downloaded files that cannot be read, each named by its address."""

    def __init__(self, files):
        """`files` maps each address to the error reading it gave."""
        super().__init__("Could not read " + "; ".join(
            f"{url} ({type(error).__name__}: {' '.join(str(error).split())[:200]})" for url, error in files.items()))


def file_name(url):
    return Path(unquote(urlsplit(url).path)).name


def file_blocks(raw, url):
    """The location and text of each piece of a file other than a PDF."""
    if file_name(url).lower().endswith(".xlsx"):
        return workbook_blocks(raw)
    if raw.lstrip().startswith((b"{", b"[")):
        return json_blocks(json.loads(raw))
    page = parse_html(raw)
    html = {"url": url, "paragraphs": [], "tables": [], "visuals": []}
    extract_body(html, page.xpath("//main") or page.xpath("//body") or [page])
    return [*((f"Paragraph {i}", line) for i, line in enumerate(html["paragraphs"], 1)), *html_table_blocks(html["tables"])]


def check_readable(raw, url):
    """Raise Unreadable for a download that prepare_files could not read, such as a web page in a workbook's place, so
    that it is never saved. A PDF and a workbook are only opened here."""
    from openpyxl import load_workbook

    from . import pdf

    try:
        if raw.startswith(b"%PDF"):
            pdf.check_opens(raw)
        elif file_name(url).lower().endswith(".pdf"):
            raise ValueError("not a PDF")
        elif file_name(url).lower().endswith(".xlsx"):
            with ZipFile(BytesIO(raw)) as parts:
                if damaged := parts.testzip():
                    raise ValueError(f"{damaged} is damaged")
            load_workbook(BytesIO(raw), read_only=True).close()
        elif not any(True for _ in file_blocks(raw, url)):
            raise ValueError("no readable text or table cells")
    except MemoryError:
        raise
    except Exception as error:
        raise Unreadable({url: error}) from error


@dataclass
class SourceFile:
    source: str
    url: str
    digest: str
    retrieved_at: str
    metadata: dict
    path: Path


def source_files(db):
    for source, url, digest, stamp, path, meta in db.execute(
            "SELECT source_id,url,sha256,retrieved_at,local_path,metadata_json FROM source_assets WHERE kind!='archive'"):
        yield SourceFile(source, url, digest, stamp, json.loads(meta), Path(path))


def file_id(source, url, digest):
    return f"file:{source}:{url}:{digest}"


def prepared_files(db):
    """Map each prepared file identity to its snapshot ID and PDF text version (None for other formats)."""
    return {attachment or key: (snapshot, version) for snapshot, key, attachment, version in db.execute("""
            SELECT id, document_json->>'$.metadata.document_id', document_json->>'$.metadata.attachment_id',
                   document_json->>'$.metadata.pdf_text_version' FROM snapshots
            WHERE document_json->>'$.metadata.document_type'='source_file'
               OR document_json->>'$.metadata.attachment_id' IS NOT NULL""")}


def replaced_files(db, prepared):
    """A test of whether a file's address has given a later copy that is among the `prepared`: an earlier one that could
    not be read then no longer matters."""
    latest = {}
    for source, url, digest, stamp in db.execute("SELECT source_id, url, sha256, retrieved_at FROM source_assets"):
        if file_id(source, url, digest) in prepared:
            latest[source, url] = max(stamp, latest.get((source, url), ""))
    return lambda source, url, stamp: latest.get((source, url), "") > stamp


def unprepared_files(db):
    """Count registered files without a current snapshot, except copies that a later one replaced. Reads no files, so a
    legacy unversioned PDF counts as prepared, and so does one whose OCR was deferred: its native text is in the corpus."""
    from .pdf import OCR_DEFERRED_VERSION, PAGE_TEXT_VERSION

    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_assets'").fetchone():
        return 0
    prepared = prepared_files(db)
    replaced = replaced_files(db, prepared)
    count = 0
    for source, url, digest, stamp in db.execute(
            "SELECT source_id, url, sha256, retrieved_at FROM source_assets WHERE kind!='archive'"):
        prior = prepared.get(file_id(source, url, digest))
        count += (not replaced(source, url, stamp) if prior is None else
                  prior[1] not in (None, PAGE_TEXT_VERSION, OCR_DEFERRED_VERSION))
    return count


def _keep_published_pages(db, snapshot, page_text):
    """A page whose native text is already published keeps it, since a served passage may not change its text under
    the same ID; OCR text only fills the pages that had none."""
    (saved,) = db.execute("SELECT coalesce(document_json->'$.metadata.pdf_pages', document_json->'$.paragraphs') "
                          "FROM snapshots WHERE id=?", (snapshot,)).fetchone()
    saved = json.loads(saved or "[]")
    if len(saved) != len(page_text):
        raise ValueError(f"Snapshot {snapshot} has {len(saved)} pages, its PDF {len(page_text)}")
    return [old if old.strip() else new for old, new in zip(saved, page_text)]


def _prepare_file(db, data_dir, asset, prior, *, allow_ocr):
    """Save one file's snapshot, or bring its earlier one up to date. Returns how many it saved."""
    from . import pdf

    document_id = file_id(asset.source, asset.url, asset.digest)
    path = asset_path(asset.path, data_dir)
    if prior and not path.exists():
        if prior[1] != pdf.OCR_DEFERRED_VERSION:
            # Prepared where the file was downloaded (the Mac); the server's archive has the snapshot, not the file.
            return 0
        # Downloaded on the server, whose archive travels without its files: the snapshot holds the PDF.
        raw = db.execute("SELECT raw_html FROM snapshots WHERE id=?", (prior[0],)).fetchone()[0]
    else:
        raw = path.read_bytes()
    if sha256(raw).hexdigest() != asset.digest:
        raise ValueError("the saved file does not match its digest")
    meta = asset.metadata
    title = meta.get("archive_label") or meta.get("title") or meta.get("series_id") or file_name(asset.url)
    metadata = {"document_id": document_id, "document_type": "source_file", "published_at": None,
                "published_at_source": None, "original_file": str(path),
                "source_sha256": asset.digest, "publisher_url": meta.get("publisher_url")}
    if raw.startswith(b"%PDF"):
        pages, parsed_path = pdf.parse_download(raw, asset.url, data_dir, allow_ocr=allow_ocr)
        page_text = [p["text"] for p in pages]
        if prior and prior[1] == pdf.OCR_DEFERRED_VERSION:
            page_text = _keep_published_pages(db, prior[0], page_text)
        deferred = any(p["method"] == "deferred" for p in pages)
        page_meta = {"pdf_text_version": pdf.OCR_DEFERRED_VERSION if deferred else pdf.PAGE_TEXT_VERSION,
                     "pdf_url": asset.url,
                     "source_sha256": asset.digest, "page_text_file": str(parsed_path),
                     "ocr_pages": [i for i, p in enumerate(pages, 1) if p["method"] in ("ocr", "deferred")]}
        # Preserve the old body, hash and citation offsets when upgrading an existing snapshot.
        with db:
            if prior:
                match = prior[0]
            else:
                existing = db.execute("SELECT id FROM snapshots WHERE url=? AND raw_html=? ORDER BY id DESC LIMIT 1",
                                      (meta.get("publisher_url"), raw)).fetchone()
                match = existing[0] if existing else None
            if match is not None:
                patch = dict(page_meta, pdf_pages=page_text, attachment_id=document_id)
                db.execute("""UPDATE snapshots SET document_json=json_patch(document_json, json(?)) WHERE id=?""",
                           (json.dumps({"metadata": patch}, ensure_ascii=False), match))
                return 1
        metadata.update(page_meta)
        blocks = [(f"PDF p. {i}", text) for i, text in enumerate(page_text, 1)]
    elif prior:
        return 0
    else:
        blocks = file_blocks(raw, asset.url)
    locations, paragraphs = [], []
    for location, text in blocks:
        locations.append(location)
        paragraphs.append(text)
    if not paragraphs:
        raise ValueError("no readable text or table cells")
    doc = {"source": asset.source, "title": title, "url": asset.url,
           "published_on": meta.get("published_on") or meta.get("released_on"),
           "paragraphs": paragraphs, "locations": locations, "metadata": metadata}
    return store_article(db, doc, raw, retrieved_at=asset.retrieved_at)


def prepare_files(db, data_dir, *, native_only=(), source=None):
    """Create a citable snapshot for each registered file revision that does not have a current one.

    A source in native_only is read without OCR: pages that need it keep their native text and the snapshot is marked
    OCR_DEFERRED_VERSION, so a later run that may OCR (the Mac's) prepares it again from the PDF saved in the snapshot.

    A file that cannot be read holds up no other: once the rest are prepared, Unreadable names each one, or only those
    of `source` if one is given, and the others are printed. An unreadable copy that has since been replaced at its
    address is left out of both.
    """
    if schema_version(db) < SCHEMA_VERSION:
        raise ValueError("Run uv run python -m scripts.ingestion --migrate-metadata before preparing source files.")
    from . import pdf

    seen = set()
    previous = prepared_files(db)
    added, unread = 0, []
    for asset in source_files(db):
        document_id = file_id(asset.source, asset.url, asset.digest)
        prior = previous.get(document_id)
        done = {pdf.PAGE_TEXT_VERSION} | ({pdf.OCR_DEFERRED_VERSION} if asset.source in native_only else set())
        if document_id in seen or (prior and prior[1] in done):
            continue
        seen.add(document_id)
        try:
            added += _prepare_file(db, data_dir, asset, prior, allow_ocr=asset.source not in native_only)
        except (sqlite3.Error, MemoryError):
            raise  # the machine's fault, not the file's
        except Exception as error:
            unread.append((asset, error))
    if unread:
        replaced = replaced_files(db, prepared_files(db))
        unread = [(asset, error) for asset, error in unread if not replaced(asset.source, asset.url, asset.retrieved_at)]
    if others := {asset.url: error for asset, error in unread if source and asset.source != source}:
        print(f"{Unreadable(others)}. The run of the source each came from reports it.")
    if own := {asset.url: error for asset, error in unread if not source or asset.source == source}:
        raise Unreadable(own)
    return added
