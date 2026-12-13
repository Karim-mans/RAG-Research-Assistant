"""Read a cited passage's original source location again: its neighbouring paragraphs, whole table or cells.

Searching (candidates, reranking, the shown passages) lives in scripts.retrieval.search.
"""

from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3

from scripts.ingestion.sections import evidence_sections, located_text, source_location
from scripts.ingestion.pdf_tables import saved_rows


def saved_snapshot(db_path, passage, fields="document_json"):
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute(f"SELECT {fields} FROM snapshots WHERE id=? AND content_hash=? AND url=?",
                         (passage["snapshot_id"], passage["content_hash"], passage["canonical_url"])).fetchone()
    if row is None:
        raise ValueError("The indexed passage does not match a saved snapshot.")
    return row


def load_adjacent_paragraphs(db_path: Path, passage):
    row = saved_snapshot(db_path, passage)
    section = passage.get("section", "body")
    for key, texts, locations in evidence_sections(json.loads(row[0]), include_original=True):
        if key == section:
            paragraphs = located_text(texts, locations)
            break
    else:
        raise ValueError("The cited section is unavailable.")
    first = max(1, passage["paragraph_start"] - 1)
    last = min(len(paragraphs), passage["paragraph_end"] + 1)
    text = "\n\n".join(paragraphs[first - 1:last])
    if len(text) > 12000:
        raise ValueError("The source window is too large. Use the indexed passage or refine the search.")
    return {**passage, "paragraph_start": first, "paragraph_end": last, "text": text,
            "locator": source_location(locations, first, last)}


def load_whole_table(db_path, passage):
    """Every saved row of the detected table that a table passage belongs to."""
    page, table = passage["pdf_page"], passage["table"]
    digest = json.loads(saved_snapshot(db_path, passage)[0])["metadata"]["source_sha256"]
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = [row for _, saved in saved_rows(db, digest, page) for row in saved if row["table"] == table]
    if not rows:
        raise ValueError("The table's rows are unavailable in the archive.")
    text = "\n".join(row["text"] for row in rows)
    if len(text) > 12000:
        raise ValueError("The table is too large to read whole. Use the indexed table passages.")
    first, last = rows[0]["row"], rows[-1]["row"]
    return {**passage, "text": text, "locator": f"PDF p. {page}, detected table {table}, rows {first}\u2013{last}"}


def load_workbook_range_values(db_path, passage, sheet, ranges):
    from openpyxl import load_workbook
    from openpyxl.utils.cell import range_boundaries

    if passage.get("evidence_type") != "workbook" or not 1 <= len(ranges) <= 4:
        raise ValueError("Choose a retrieved workbook and one to four cell ranges.")
    bounds = []
    for address in ranges:
        if not re.fullmatch(r"[A-Za-z]{1,3}[1-9]\d{0,6}(:[A-Za-z]{1,3}[1-9]\d{0,6})?", address):
            raise ValueError("Use A1 cell addresses with an optional end cell.")
        x, y, x2, y2 = range_boundaries(address)
        if x > x2 or y > y2 or x2 > 16384 or y2 > 1048576 or (x2-x+1)*(y2-y+1) > 64:
            raise ValueError("Each range must contain at most 64 cells within the worksheet.")
        bounds.append((x, y, x2, y2))
    raw = saved_snapshot(db_path, passage, "raw_html")[0]
    with closing(load_workbook(BytesIO(raw), data_only=True, read_only=True)) as book:
        if sheet not in book.sheetnames:
            raise ValueError("Unknown worksheet. Available sheets: " + ", ".join(book.sheetnames))
        worksheet = book[sheet]
        lines = []
        for x, y, x2, y2 in bounds:
            for row in worksheet.iter_rows(min_col=x, min_row=y, max_col=x2, max_row=y2):
                lines.extend(f"{cell.coordinate} = {cell.value}" for cell in row if cell.value is not None)
    if not lines:
        raise ValueError("The requested cells contain no published values.")
    text = "\n".join(lines)
    if len(text) > 12000:
        raise ValueError("Request smaller cell ranges.")
    return {**passage, "evidence_type": "workbook_cells",
            "locator": ", ".join(f"{sheet}!{r.upper()}" for r in ranges), "text": text}
