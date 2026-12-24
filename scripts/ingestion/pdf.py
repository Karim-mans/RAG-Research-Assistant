"""Read PDF page text or explicitly export a structured Docling document.

From the repository root:
    uv run python -m scripts.ingestion.pdf data/research_sources/bls/2025-04.pdf --pages 9 9 --format markdown
"""

from __future__ import annotations

import argparse
from collections import Counter
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING
import unicodedata

import pypdfium2 as pdfium

if TYPE_CHECKING:
    from docling.datamodel.base_models import DocumentStream
    from docling.document_converter import DocumentConverter
    from docling_core.types.doc import DoclingDocument

from .storage import ROOT

PAGE_TEXT_VERSION = "native-v1"
# Pages that needed OCR were left as their native text (the server); a later run that may OCR prepares them again.
OCR_DEFERRED_VERSION = PAGE_TEXT_VERSION + "-ocr-deferred"


@lru_cache(maxsize=3)
def _converter(ocr: bool, tables: bool = True) -> DocumentConverter:
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import OcrMode, PdfPipelineOptions
    from docling.datamodel.settings import settings
    from docling.document_converter import DocumentConverter, PdfFormatOption

    # A prefetched model directory lets repeated conversions run offline.
    local_models = ROOT / "data" / "models" / "docling"
    options = PdfPipelineOptions(do_ocr=ocr, do_table_structure=tables, generate_parsed_pages=ocr)
    if ocr:
        options.ocr_options.mode = OcrMode.FULL_PAGE
    if settings.artifacts_path is None and local_models.is_dir():
        options.artifacts_path = local_models
    return DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)},
    )


def parse_pdf(
    path: str | Path | DocumentStream, *, pages: tuple[int, int] | None = None, ocr: bool = False
) -> DoclingDocument:
    """Parse all pages or an inclusive, one-based range. Enable OCR for scans."""
    from docling.datamodel.base_models import ConversionStatus, DocumentStream
    from docling.datamodel.settings import DEFAULT_PAGE_RANGE
    from docling.exceptions import ConversionError

    pages = pages or DEFAULT_PAGE_RANGE
    source = path if isinstance(path, DocumentStream) else Path(path).expanduser()
    if isinstance(source, Path) and not source.is_file():
        raise FileNotFoundError(f"PDF file does not exist: {source}")
    if not 1 <= pages[0] <= pages[1]:
        raise ValueError("Page numbers must start at 1 and be in ascending order.")
    result = _converter(ocr).convert(source, page_range=pages)
    if result.status != ConversionStatus.SUCCESS:
        details = "; ".join(error.error_message for error in result.errors)
        raise ConversionError(f"{source}: {result.status.value}. {details}".rstrip())
    return result.document


def _ocr_page(raw, number):
    from docling.datamodel.base_models import ConversionStatus, DocumentStream

    result = _converter(True, tables=False).convert(
        DocumentStream(name="source.pdf", stream=BytesIO(raw)), page_range=(number, number))
    if result.status != ConversionStatus.SUCCESS:
        raise ValueError(f"OCR failed on PDF page {number}: {result.status.value}")
    return "\n".join(cell.text for page in result.pages for cell in page.cells if cell.text.strip())


def _needs_ocr(page, text):
    visible = "".join(text.split())
    if not visible:
        return True
    bad = sum(ch == "\ufffd" or unicodedata.category(ch) in {"Co", "Cc"} for ch in visible)
    if bad * 10 > len(visible) or text.count("(cid:") * 8 > len(visible) // 2 or not any(c.isalnum() for c in visible):
        return True
    # Scanned pages can have a perfectly readable, but isolated, footer or page number.
    if sum(ch.isalnum() for ch in text) < 80:
        area = page.get_width() * page.get_height()
        for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]):
            l, b, r, t = obj.get_bounds()
            if (r - l) * (t - b) > area / 2:
                return True
    return False


def write_json(target, value):
    target.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            json.dump(value, stream, ensure_ascii=False, separators=(",", ":"))
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def check_opens(raw):
    """Raise an error unless the PDF opens and has a page."""
    with pdfium.PdfDocument(raw) as document:
        if not len(document):
            raise ValueError("the PDF has no pages")


def read_pages(raw, page_range=None, force_ocr=False, *, allow_ocr=True):
    """Yield physical page numbers and text, including empty pages."""
    with pdfium.PdfDocument(raw) as document:
        first, last = page_range or (1, len(document))
        if not 1 <= first <= last <= len(document):
            raise ValueError(f"Choose PDF pages between 1 and {len(document)}.")
        for number in range(first, last + 1):
            page = document[number - 1]
            try:
                textpage = page.get_textpage()
                try:
                    text = textpage.get_text_bounded().replace("\r\n", "\n").strip()
                finally:
                    textpage.close()
                use_ocr = force_ocr or _needs_ocr(page, text)
            finally:
                page.close()
            method = "native"
            if use_ocr and not allow_ocr and not force_ocr:
                # Keep the page number and tell the Mac which tables need OCR.
                yield number, {"text": text, "method": "deferred"}
                continue
            if use_ocr:
                recognized = _ocr_page(raw, number).strip()
                if recognized:
                    text, method = recognized, "ocr"
            yield number, {"text": text, "method": method if text else "empty"}


def parse_download(raw: bytes, url: str, data_dir: Path, *, allow_ocr=True) -> tuple[list[dict], Path]:
    """Read native text in page order. Only pages with inadequate text go through OCR."""
    digest = sha256(raw).hexdigest()
    mode = PAGE_TEXT_VERSION if allow_ocr else PAGE_TEXT_VERSION + "-no-ocr"
    target = data_dir / "pdf_pages" / mode / (digest + ".json")
    if target.is_file():
        return json.loads(target.read_text()), target
    pages = [record for _, record in read_pages(raw, allow_ocr=allow_ocr)]
    write_json(target, pages)
    return pages, target


def table_pages(parsed: DoclingDocument):
    """Keep structured rows with their page, headings and nearest group label."""
    pages = {n: {"rows": [], "notes": []} for n in parsed.pages}
    # Tables are numbered within their page, so a page reads the same in a multi-page conversion.
    per_page = Counter()
    for table in parsed.tables:
        numbers = {p.page_no for p in table.prov}
        if len(numbers) != 1:
            continue
        number = numbers.pop()
        per_page[number] += 1
        table_id = per_page[number]
        page = pages.setdefault(number, {"rows": [], "notes": []})
        data = table.data
        headers = [[] for _ in range(data.num_cols)]
        for cell in data.table_cells:
            if cell.column_header and cell.text.strip():
                for col in range(cell.start_col_offset_idx, cell.end_col_offset_idx):
                    headers[col].append(cell)
        if data.num_rows < 2 or data.num_cols < 2 or not any(headers):
            page["notes"].append(f"Detected table {table_id} has unresolved columns.")
            continue
        caption = table.caption_text(parsed)
        group = ""
        for i, row in enumerate(data.grid):
            parts, values = [], []
            for col, cell in enumerate(row):
                if cell.start_col_offset_idx != col or not cell.text.strip():
                    continue
                values.append(cell.text)
                headings = [h.text for h in headers[col] if h.end_row_offset_idx <= i]
                if headings:
                    parts.append(" / ".join([*headings, cell.text]))
                elif not cell.column_header:
                    parts.append(cell.text)
            if len(values) == 1 and not any(ch.isdigit() for ch in values[0]):
                group = values[0]
            if len(values) > 1 and any(" / " in part for part in parts):
                page["rows"].append({"table": table_id, "row": i + 1,
                                     "text": " | ".join(filter(None, [caption, group, *parts]))})
    return pages


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--pages", type=int, nargs=2, metavar=("FIRST", "LAST"),
                        help="Inclusive PDF page numbers")
    parser.add_argument("--ocr", action="store_true", help="Recognize text in scanned pages")
    parser.add_argument("--format", choices=("text", "json", "markdown"), default="json",
                        help="Read page text quickly, or export structured JSON (default) or Markdown")
    args = parser.parse_args()
    if args.format == "text":
        for number, record in read_pages(args.pdf.read_bytes(), args.pages, args.ocr):
            print(f"PDF p. {number}\n{record['text']}\n")
        return
    from docling.exceptions import ConversionError
    try:
        document = parse_pdf(args.pdf, pages=args.pages, ocr=args.ocr)
    except (OSError, ValueError, ConversionError) as error:
        parser.exit(1, f"{error}\n")
    if args.format == "markdown":
        print(document.export_to_markdown())
    else:
        json.dump(document.export_to_dict(), sys.stdout, ensure_ascii=False)
        print()


if __name__ == "__main__":
    main()
