"""Extract a local PDF as a Docling document with tables and page citations.

From the repository root:
    python -m scripts.ingestion.pdf data/research_sources/bls/2025-04.pdf --pages 9 9 --format markdown
"""

import argparse
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import unquote, urlsplit

from docling.datamodel.base_models import ConversionStatus, DocumentStream, InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.datamodel.settings import DEFAULT_PAGE_RANGE, settings
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling.exceptions import ConversionError
from docling_core.types.doc import DoclingDocument

from .storage import ROOT


@lru_cache(maxsize=2)
def _converter(ocr: bool) -> DocumentConverter:
    # A prefetched model directory lets repeated conversions run offline.
    local_models = ROOT / "data" / "models" / "docling"
    options = PdfPipelineOptions(do_ocr=ocr, do_table_structure=True)
    if settings.artifacts_path is None and local_models.is_dir():
        options.artifacts_path = local_models
    return DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)},
    )


def parse_pdf(
    path: str | Path | DocumentStream, *, pages: tuple[int, int] = DEFAULT_PAGE_RANGE, ocr: bool = False
) -> DoclingDocument:
    """Parse all pages or an inclusive, one-based range. Enable OCR for scans."""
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


def parse_download(raw: bytes, url: str, data_dir: Path) -> tuple[DoclingDocument, Path]:
    """Keep one complete structured extraction per PDF revision and parser version."""
    filename = Path(unquote(urlsplit(url).path)).name or "document.pdf"
    folder = data_dir / "parsed_pdfs" / version("docling") / sha256(raw).hexdigest()
    target = folder / (filename + ".json")
    if target.is_file():
        return DoclingDocument.load_from_json(target), target

    with BytesIO(raw) as stream:
        parsed = parse_pdf(DocumentStream(name=filename, stream=stream))
    if ((parsed.pictures or parsed.tables) and not any(t.text.strip() for t in parsed.texts)
            and not any(cell.text.strip() for table in parsed.tables for cell in table.data.table_cells)):
        with BytesIO(raw) as stream:
            parsed = parse_pdf(DocumentStream(name=filename, stream=stream), ocr=True)
    folder.mkdir(parents=True, exist_ok=True)
    output = NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False)
    temp = Path(output.name)
    try:
        with output:
            # Merged-cell grids are reconstructed from table_cells when loaded.
            output.write(parsed.model_dump_json(by_alias=True, exclude_none=True, round_trip=True))
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    return parsed, target


def text_by_page(parsed: DoclingDocument) -> dict[int, str]:
    """Collect text blocks in document order, with their original PDF page numbers."""
    blocks = defaultdict(list)
    for item in parsed.texts:
        if item.prov and item.text.strip():
            blocks[item.prov[0].page_no].append(item.text.strip())
    return {page: "\n\n".join(blocks[page]) for page in sorted(blocks)}


def labeled_rows(parsed: DoclingDocument, title: str, labels):
    """Find the requested rows in a titled table and keep their headers and page."""
    def clean(text: str) -> str:
        return " ".join(text.split()).rstrip(" .").casefold()

    title = clean(title)
    # Some PDFs store the table title as a separate heading on its page.
    title_pages = {p.page_no for item in parsed.texts if clean(item.text).startswith(title)
                   for p in item.prov}
    names = {clean(label): label for label in labels}
    found = {}
    for table in parsed.tables:
        pages = {p.page_no for p in table.prov}
        caption = clean(table.caption_text(parsed))
        if not (caption.startswith(title) or (not caption and pages & title_pages)):
            continue
        frame = table.export_to_dataframe(parsed)
        for row in frame.itertuples(index=False, name=None):
            matches = names.keys() & {clean(value) for value in row}
            for key in matches:
                name = names[key]
                if len(matches) != 1 or len(pages) != 1 or name in found:
                    raise ValueError(f"Ambiguous row or page for {name} in {title}")
                found[name] = (next(iter(pages)), list(zip(frame.columns, row, strict=True)))
    missing = set(names.values()) - found.keys()
    if missing:
        raise ValueError(f"Missing rows in {title}: {', '.join(sorted(missing))}")
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--pages", type=int, nargs=2, metavar=("FIRST", "LAST"),
                        default=DEFAULT_PAGE_RANGE, help="Inclusive PDF page numbers")
    parser.add_argument("--ocr", action="store_true", help="Recognize text in scanned pages")
    parser.add_argument("--format", choices=("json", "markdown"), default="json",
                        help="Print structured JSON (default) or readable Markdown")
    args = parser.parse_args()
    try:
        document = parse_pdf(args.pdf, pages=tuple(args.pages), ocr=args.ocr)
    except (OSError, ValueError, ConversionError) as error:
        parser.exit(1, f"{error}\n")
    if args.format == "markdown":
        print(document.export_to_markdown())
    else:
        json.dump(document.export_to_dict(), sys.stdout, ensure_ascii=False)
        print()


if __name__ == "__main__":
    main()
