"""Produce citable source text from published files without selecting topics or metrics."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .common import extract_body, parse_html
from .storage import store_article


def html_table_blocks(tables):
    for n, table in enumerate(tables, 1):
        headings = {}
        occupied = {}
        previous_header = False
        for r, row in enumerate(table.get("rows", []), 1):
            col = 0
            nonempty = [c for c in row if c["text"].strip()]
            header_row = bool(nonempty) and all(c.get("element") == "th" for c in nonempty)
            if header_row and not previous_header:
                headings.clear()
            previous_header = header_row
            parts = []
            for cell in row:
                while occupied.get(col, 0) >= r:
                    col += 1
                value = cell["text"].strip()
                width = max(1, int(cell.get("colspan") or 1))
                for c in range(col, col + width):
                    occupied[c] = r + max(1, int(cell.get("rowspan") or 1)) - 1
                    if header_row and value:
                        headings.setdefault(c, []).append(value)
                if value:
                    parts.append(" / ".join([*(() if header_row else headings.get(col, [])), value]))
                col += width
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


@dataclass
class SourceFile:
    source: str
    url: str
    digest: str
    retrieved_at: str
    metadata: dict
    path: Path | None = None
    raw: bytes | None = None


def source_files(db, data_dir):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "source_assets" in tables:
        for source, url, digest, stamp, path, meta in db.execute(
                "SELECT source_id,url,sha256,retrieved_at,local_path,metadata_json FROM source_assets WHERE kind!='archive'"):
            yield SourceFile(source, url, digest, stamp, json.loads(meta), Path(path))
    # Earlier collections used a per-edition registry and a file manifest.
    if "steo_assets" in tables:
        for url, digest, stamp, path, day in db.execute(
                "SELECT url,sha256,retrieved_at,local_path,released_on FROM steo_assets"):
            yield SourceFile("eia_steo", url, digest, stamp, {"published_on": day}, Path(path))
    manifest = data_dir / "research_sources" / "assets.json"
    if manifest.is_file():
        for entry in json.loads(manifest.read_text()):
            path = Path(entry["path"])
            relative = path.parts[path.parts.index("research_sources") + 1:]
            yield SourceFile(relative[0], entry["url"], entry["sha256"], entry["retrieved_at"], entry,
                             manifest.parent.joinpath(*relative))
    if "ons_series_snapshots" in tables:
        for url, digest, stamp, raw, series in db.execute(
                "SELECT url,sha256,retrieved_at,raw_json,cdid FROM ons_series_snapshots"):
            yield SourceFile("ons", url, digest, stamp, {"title": series}, raw=raw)


def prepare_files(db, data_dir):
    """Materialize each source revision once, alongside article snapshots for the indexer."""
    from . import pdf, pdf_tables

    seen = set()
    previous = {}
    for snapshot, key, attachment, text_version in db.execute("""
            SELECT id, document_json->>'$.metadata.document_id', document_json->>'$.metadata.attachment_id',
                   document_json->>'$.metadata.pdf_text_version' FROM snapshots
            WHERE document_json->>'$.metadata.document_type'='source_file'
               OR document_json->>'$.metadata.attachment_id' IS NOT NULL"""):
        previous[attachment or key] = (snapshot, text_version)
    added = 0
    for asset in source_files(db, data_dir):
        document_id = f"file:{asset.source}:{asset.url}:{asset.digest}"
        prior = previous.get(document_id)
        if document_id in seen or (prior and prior[1] == pdf.PAGE_TEXT_VERSION):
            continue
        seen.add(document_id)
        path = asset.path
        if path and not path.is_absolute() and path.parts[0] == "data":
            path = data_dir.joinpath(*path.parts[1:])
        raw = path.read_bytes() if path else asset.raw
        if sha256(raw).hexdigest() != asset.digest:
            raise ValueError(f"Checksum mismatch for {asset.url}")
        meta = asset.metadata
        filename = Path(unquote(urlsplit(asset.url).path)).name
        title = meta.get("archive_label") or meta.get("title") or meta.get("series_id") or filename
        metadata = {"document_id": document_id, "document_type": "source_file", "published_at": None,
                    "published_at_source": None, "original_file": str(path) if path else None,
                    "source_sha256": asset.digest, "publisher_url": meta.get("publisher_url")}
        if raw.startswith(b"%PDF"):
            pages, parsed_path = pdf.parse_download(raw, asset.url, data_dir)
            page_text = [p["text"] for p in pages]
            page_meta = {"pdf_text_version": pdf.PAGE_TEXT_VERSION, "pdf_url": asset.url,
                         "source_sha256": asset.digest, "page_text_file": str(parsed_path),
                         "ocr_pages": [i for i, p in enumerate(pages, 1) if p["method"] == "ocr"]}
            pdf_tables.reuse_full_parse(data_dir, asset.digest)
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
                    added += 1
                    continue
            metadata.update(page_meta)
            blocks = [(f"PDF p. {i}", text) for i, text in enumerate(page_text, 1)]
        elif prior:
            continue
        elif filename.lower().endswith(".xlsx"):
            blocks = workbook_blocks(raw)
        elif raw.lstrip().startswith((b"{", b"[")):
            blocks = json_blocks(json.loads(raw))
        else:
            page = parse_html(raw)
            html = {"url": asset.url, "paragraphs": [], "tables": [], "visuals": []}
            extract_body(html, page.xpath("//main") or page.xpath("//body") or [page])
            blocks = [(f"Paragraph {i}", line) for i, line in enumerate(html["paragraphs"], 1)]
            blocks.extend(html_table_blocks(html["tables"]))
        locations, paragraphs = [], []
        for location, text in blocks:
            locations.append(location)
            paragraphs.append(text)
        if not paragraphs:
            raise ValueError(f"No readable text or table cells in {asset.url}")
        doc = {"source": asset.source, "title": title, "url": asset.url,
               "published_on": meta.get("published_on") or meta.get("released_on"),
               "paragraphs": paragraphs, "locations": locations, "metadata": metadata}
        added += store_article(db, doc, raw, retrieved_at=asset.retrieved_at)
    return added
