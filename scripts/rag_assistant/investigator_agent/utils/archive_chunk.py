"""Inspect the indexed chunks and original source in the local research archive."""

from contextlib import closing
from io import BytesIO
import json
import logging
from pathlib import Path
import sqlite3

from scripts.ingestion.storage import ROOT
from scripts.retrieval import refs


REF_HELP = ("Use a passage ref such as P2164.page-1.3, or an expansion ref such as P2164.page-1.3-context, "
             "P2164.page-10-table-1.1-table or P2194.1-cells2.")
# The archive holds passages, not the agent's readings of them, so an expansion ref opens its passage with a note.
EXPANSION_NOTES = {
    **{kind: f"The answer cited this passage expanded by read_context ({what})."
       for kind, what in ((refs.CONTEXT, "adjacent paragraphs"), (refs.TABLE, "the whole table"))},
    refs.CELLS: "The answer cited cells that read_workbook_cells read from this workbook passage. The archive can't "
                "rebuild which ranges were read: the values are in the run's evidence under {ref} "
                "(get_model_context with that ref).",
}


def lookup(location: str, archive=None) -> dict:
    """Open a cited ref's passage in the local archive. The saved run has no chunk layout."""
    ref = refs.parse(location)
    if ref is None:
        return {"status": "unknown", "detail": REF_HELP}
    try:
        result = inspect(Path(archive).expanduser() if archive else ROOT / "data/eia.sqlite3", ref)
    except Exception:
        # A missing or unreadable archive is optional evidence for the investigation.
        logging.getLogger(__name__).debug("Archive lookup failed for %r", location, exc_info=True)
        return {"status": "unknown", "detail": "The local archive reader was unavailable."}
    if ref.expansion and result["status"] == "archive_lookup":
        result |= {"cited_expansion": location.removeprefix(ref.passage_ref),
                   "expansion_note": EXPANSION_NOTES[ref.expansion].format(ref=location)}
    return result


def saved_table_reader(source):
    """The row rules a source's collector applied when it saved its tables."""
    from scripts.ingestion.collectors import eia_news, ons
    from scripts.ingestion.common import table_rows

    return {"eia_news": eia_news.saved_table_rows, "ons": ons.saved_table_rows}.get(source, table_rows)


def original_excerpt(raw, document, section, paragraphs, locations, start, end):
    """Read the corresponding source material only when we can align it to the parsed location."""
    from scripts.ingestion.common import clean_text, parse_html

    if not raw:
        return None
    if isinstance(raw, str):
        raw = raw.encode()
    if raw.startswith(b"%PDF") and section.startswith("page-"):
        from pypdf import PdfReader

        page_no = int(section.removeprefix("page-"))
        # Tool calls can run concurrently. Each lookup owns its reader and byte stream.
        reader = PdfReader(BytesIO(raw))
        return {"location": f"PDF p. {page_no}", "text": reader.pages[page_no - 1].extract_text()}

    if raw.startswith(b"PK") and section == "file" and locations:
        from openpyxl import load_workbook
        from openpyxl.utils.cell import range_boundaries

        rows = []
        with closing(load_workbook(BytesIO(raw), read_only=True, data_only=True)) as book:
            for location in locations[start:end]:
                sheet, sep, cells = location.rpartition("!")
                if sep and sheet in book.sheetnames:
                    x1, y1, x2, y2 = range_boundaries(cells)
                    for row in book[sheet].iter_rows(min_row=y1, max_row=y2, min_col=x1, max_col=x2):
                        rows.append(" | ".join(f"{c.coordinate}={c.value}" for c in row if c.value is not None))
        return {"location": locations[start:end], "text": "\n".join(rows)} if rows else None

    if not raw.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"):
        return None
    root = parse_html(raw)
    if section.startswith("table-"):
        # HTML may contain layout tables. Match the extracted table's cell contents
        # before trusting a row number in the raw page. Read each table with its collector's own rules,
        # so row numbers count the same rows as the saved citation.
        table = document["tables"][int(section.removeprefix("table-")) - 1]
        expected = [[c["text"] for c in row] for row in table["rows"]]
        row_numbers = {int(loc.rsplit(" ", 1)[-1]) for loc in locations[start:end]}
        saved_rows = saved_table_reader(document.get("source"))
        for element in root.xpath("//table"):
            rows = saved_rows(element)
            if [[c["text"] for c in row] for row in rows] == expected:
                selected = [f"Row {i}: " + " | ".join(c["text"] for c in row)
                            for i, row in enumerate(rows, 1) if i in row_numbers or all(c["element"] == "th" for c in row)]
                return {"location": section, "text": "\n".join(selected)}
    elif section == "body":
        nodes = root.xpath("//p[not(ancestor::li) and not(ancestor::table)] | "
                           "//li[not(.//li) and not(ancestor::table)] | //h1 | //h2 | //h3 | //h4 | "
                           "//blockquote[not(.//p)]")
        lines = [clean_text(node) for node in nodes]
        # Include intervening source text even when the parser skipped it.
        anchors = paragraphs[start:end]
        spans = []
        for first, line in enumerate(lines):
            if not anchors or line != anchors[0]:
                continue
            last = first
            try:
                for anchor in anchors[1:]:
                    last = lines.index(anchor, last + 1)
            except ValueError:
                continue
            spans.append((first, last))
        if len(spans) == 1:
            first, last = spans[0]
            return {"location": "archived HTML", "text": "\n\n".join(lines[first:last + 1])}
    return None


def inspect(archive: Path, ref: refs.Ref) -> dict:
    from scripts.ingestion.sections import evidence_sections
    from scripts.indexing.summaries import split_summary
    from scripts.retrieval.corpus import corpus_path, open_corpus
    from scripts.security_patterns import evidence_for_model

    def excerpt(text):
        # Apply the same screening to archive text as the research agent applies to model evidence.
        passage = evidence_for_model({"text": text})
        return passage["text"] if passage else "[passage omitted]"

    # Read the passage's whole section, so its neighbours can be shown too.
    with closing(open_corpus(corpus_path(archive))) as db:
        chunks = [(key, text, json.loads(metadata)) for key, text, metadata in db.execute("""
            SELECT id, text, metadata FROM passages
            WHERE snapshot_id = ? AND coalesce(json_extract(metadata, '$.section'), 'body') = ?
            ORDER BY position
        """, (ref.snapshot_id, ref.section))]
    matches = [i for i, (key, _, _) in enumerate(chunks) if refs.passage_ref(key) == ref.passage_ref]
    if not matches:
        return {"status": "unknown", "detail": "No passage at that location in the local passage export."}

    def chunk_view(i):
        key, text, meta = chunks[i]
        return {"passage_id": key, "ref": refs.passage_ref(key),
                "paragraph_start": meta["paragraph_start"], "paragraph_end": meta["paragraph_end"],
                "text": excerpt(split_summary(text)[0])}

    first, last = matches[0], matches[-1]
    meta = chunks[first][2]
    neighbors = [i for i in (first - 1, last + 1) if 0 <= i < len(chunks)]
    result = {
        "status": "archive_lookup", "snapshot_id": ref.snapshot_id, "section": ref.section,
        "snapshot_hash": meta["content_hash"], "source_url": meta["canonical_url"],
        "indexed_chunks": [chunk_view(i) for i in matches], "neighboring_chunks": [chunk_view(i) for i in neighbors],
        "parsed_excerpt": None, "original_excerpt": None,
    }
    with closing(sqlite3.connect(archive.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT document_json, raw_html FROM snapshots WHERE id=? AND content_hash=? AND url=?",
                         (ref.snapshot_id, meta["content_hash"], meta["canonical_url"])).fetchone()
    if row is None:
        return result
    document = json.loads(row[0])
    for name, paragraphs, locations in evidence_sections(document, include_original=True):
        if name != ref.section:
            continue
        # Paragraph numbers are one-based and inclusive. Add one on either side for boundary inspection.
        start = max(0, chunks[first][2]["paragraph_start"] - 2)
        end = min(len(paragraphs), chunks[last][2]["paragraph_end"] + 1)
        result["parsed_excerpt"] = [
            {"paragraph": i + 1, "location": locations[i] if locations else f"paragraph {i + 1}",
             "text": excerpt(paragraphs[i])} for i in range(start, end)
        ]
        original = original_excerpt(row[1], document, ref.section, paragraphs, locations, start, end)
        if original:
            result["original_excerpt"] = {**original, "text": excerpt(original["text"])}
        break
    return result
