"""Read a cited passage again from the snapshot it was made from: its neighbouring paragraphs, whole table or cells.

Every caller asks with a passage ref (P2164.page-1.3). The index's passage catalog turns the ref into its passage,
and the archive's snapshot gives the text around it. Text comes back without the summary line and unscreened: the
quote checks compare against the original, so each caller screens what it passes on (a model, a visitor).
Searching lives in scripts.retrieval.search.
"""

from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3

from scripts.ingestion.pdf_tables import saved_rows
from scripts.ingestion.sections import evidence_sections, located_text, source_location

from . import refs
from .index import serves
from .keyword import open_catalog
from .search import evidence_record

# A reading longer than this would crowd the answer model's context; the agent is told to narrow it instead.
MAX_READING = 12000


@dataclass(frozen=True)
class Reader:
    """Reads refs of one index: its archive (the snapshots), its keyword index (whose catalog resolves refs) and the
    publishers it serves (SearchIndex.publishers; None for all)."""
    archive: Path
    keywords: Path | None
    publishers: frozenset[str] | None = None

    def passage(self, ref):
        """The citation record of a ref's passage (an expansion ref gives the passage it expands)."""
        if not (self.keywords and self.keywords.is_file()):
            raise ValueError("This index has no passage catalog to read refs from.")
        with open_catalog(self.keywords) as (_, db):
            found = refs.find_passage(db, ref)
            period = found and db.execute("SELECT reference_period FROM releases WHERE snapshot_id = ?",
                                          (found.metadata["snapshot_id"],)).fetchone()
        if found is None:
            raise ValueError(f"No passage at {ref} in this index.")
        # Search adds an edition's reference month to its passages (hybrid_search); a reading carries it the same way.
        passage = evidence_record(found)
        if period and period[0]:
            passage = {**passage, "reference_period": period[0]}
        if not serves(self.publishers, passage.get("source_id")):
            # The public index reads the full archive, which still holds publishers it leaves out.
            raise ValueError(f"This index does not serve {passage.get('source_id') or 'this'} documents.")
        return passage

    def context(self, ref):
        """The passage's paragraphs with one more on each side, from its section of the snapshot."""
        passage = self.passage(ref)
        section = passage.get("section", "body")
        for key, texts, locations in evidence_sections(json.loads(self._snapshot(passage)[0]), include_original=True):
            if key == section:
                paragraphs = located_text(texts, locations)
                break
        else:
            raise ValueError("The cited section is unavailable.")
        first = max(1, passage["paragraph_start"] - 1)
        last = min(len(paragraphs), passage["paragraph_end"] + 1)
        text = "\n\n".join(paragraphs[first - 1:last])
        if len(text) > MAX_READING:
            raise ValueError("The source window is too large. Use the indexed passage or refine the search.")
        return {**passage, "paragraph_start": first, "paragraph_end": last, "text": text,
                "locator": source_location(locations, first, last)}

    def table(self, ref):
        """Every saved row of the detected PDF table a table passage belongs to."""
        passage = self.passage(ref)
        page, table = passage["pdf_page"], passage["table"]
        digest = json.loads(self._snapshot(passage)[0])["metadata"]["source_sha256"]
        with closing(self._open_archive()) as db:
            rows = [row for _, saved in saved_rows(db, digest, page) for row in saved if row["table"] == table]
        if not rows:
            raise ValueError("The table's rows are unavailable in the archive.")
        text = "\n".join(row["text"] for row in rows)
        if len(text) > MAX_READING:
            raise ValueError("The table is too large to read whole. Use the indexed table passages.")
        first, last = rows[0]["row"], rows[-1]["row"]
        return {**passage, "text": text, "locator": f"PDF p. {page}, detected table {table}, rows {first}–{last}"}

    def cells(self, ref, sheet, ranges):
        """The published values in up to four A1 ranges on one sheet of a workbook passage's workbook."""
        from openpyxl import load_workbook
        from openpyxl.utils.cell import range_boundaries

        passage = self.passage(ref)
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
        raw = self._snapshot(passage, "raw_html")[0]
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
        if len(text) > MAX_READING:
            raise ValueError("Request smaller cell ranges.")
        return {**passage, "evidence_type": "workbook_cells",
                "locator": ", ".join(f"{sheet}!{r.upper()}" for r in ranges), "text": text}

    def _open_archive(self):
        return sqlite3.connect(self.archive.resolve().as_uri() + "?mode=ro", uri=True)

    def _snapshot(self, passage, fields="document_json"):
        """The snapshot a passage was made from. Its content hash must still match, so a passage is never read
        against another version of its document."""
        with closing(self._open_archive()) as db:
            row = db.execute(f"SELECT {fields} FROM snapshots WHERE id=? AND content_hash=? AND url=?",
                             (passage["snapshot_id"], passage["content_hash"], passage["canonical_url"])).fetchone()
        if row is None:
            raise ValueError("The indexed passage does not match a saved snapshot.")
        return row
