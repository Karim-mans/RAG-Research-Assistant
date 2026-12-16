"""Read a cited passage again from the snapshot it was made from: its neighbours, paragraphs, whole table, cells or
the original excerpt.

Every caller asks with a passage ref (P2164.page-1.3). The index's passage catalog turns the ref into its passage,
and the archive's snapshot gives the text around it and the original download it was parsed from. Text comes back
without the summary line and unscreened: the quote checks compare against the original, so each caller screens what
it passes on (a model, a visitor).
Searching lives in scripts.retrieval.search.
"""

from contextlib import closing, contextmanager
from dataclasses import dataclass
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3

from scripts.ingestion.pdf_tables import saved_rows
from scripts.ingestion.sections import evidence_sections, located_text, source_location

from . import refs
from .corpus import Passage, open_corpus
from .index import serves
from .keyword import open_catalog
from .search import evidence_record

# A reading longer than this would crowd the answer model's context; the agent is told to narrow it instead.
MAX_READING = 12000


class NoPassage(ValueError):
    """The ref names no passage in the reader's passage table."""


class NotServed(ValueError):
    """The ref's document is from a publisher the index leaves out."""

    def __init__(self, publisher):
        super().__init__(f"This index does not serve {publisher or 'this'} documents.")
        self.publisher = publisher


class AfterCutoff(ValueError):
    """The ref's document was published after the reader's cutoff (or has no publication date)."""


@dataclass(frozen=True)
class Reader:
    """Reads refs of one index: its archive (the snapshots), its keyword index (whose catalog resolves refs) and the
    publishers it serves (SearchIndex.publishers; None for all).

    corpus: a passage corpus to resolve refs from when there is no keyword index. The investigator reads the
    archive's own corpus, which holds every publisher, so a left-out publisher is refused rather than not found.
    published_through: a run's publication-date cutoff (YYYY-MM-DD); a later or undated document is refused, as a
    search with that limit would not find it.
    """
    archive: Path
    keywords: Path | None
    publishers: frozenset[str] | None = None
    corpus: Path | None = None
    published_through: str | None = None

    def passage(self, ref):
        """The citation record of a ref's passage (an expansion ref gives the passage it expands)."""
        return self.find(ref)[1]

    def find(self, ref):
        """A ref's passage ID and citation record, for a caller that keeps the passage ID (benchmark evidence)."""
        with self._passages() as db:
            return self._find(db, ref)

    def expand(self, ref, source=None):
        """The expansion a reading around a passage gives, as {expansion ref: record}: a table passage's whole table,
        any other passage's neighbouring paragraphs. Nothing for a ref that already is an expansion, or for workbook
        cells, which are read with `cells`. `source` is the passage's record when the caller holds it (the search
        result the agent was shown); otherwise it is read by its ref.
        """
        parsed = refs.parse(ref)
        source = source if source is not None else self.passage(ref)
        if (parsed and parsed.expansion) or source.get("evidence_type") == "workbook_cells":
            return {}
        if source.get("evidence_type") == "pdf_table":
            return {refs.expansion_ref(ref, refs.TABLE): self.table(ref)}
        return {refs.expansion_ref(ref, refs.CONTEXT): self.context(ref)}

    def section(self, ref):
        """Every passage of the section a ref's passage is in, in reading order, as (passage ID, record) pairs: the
        passage and its neighbours."""
        with self._passages() as db:
            _, passage = self._find(db, ref)
            rows = db.execute("""SELECT id, text, metadata FROM passages
                                 WHERE snapshot_id = ? AND coalesce(json_extract(metadata, '$.section'), 'body') = ?
                                 ORDER BY position""", (passage["snapshot_id"], passage.get("section", "body")))
            return [(key, evidence_record(Passage(key, text, json.loads(meta)))) for key, text, meta in rows]

    def context(self, ref):
        """The passage's paragraphs with one more on each side, from its section of the snapshot."""
        passage = self.passage(ref)
        texts, locations = _section(json.loads(self._snapshot(passage)[0]), passage.get("section", "body"))
        paragraphs = located_text(texts, locations)
        first = max(1, passage["paragraph_start"] - 1)
        last = min(len(paragraphs), passage["paragraph_end"] + 1)
        text = "\n\n".join(paragraphs[first - 1:last])
        if len(text) > MAX_READING:
            raise ValueError("The source window is too large. Use the indexed passage or refine the search.")
        return {**passage, "paragraph_start": first, "paragraph_end": last, "text": text,
                "locator": source_location(locations, first, last)}

    def excerpt(self, ref):
        """The passage's paragraphs with one more on each side, as the parser saved them with their locations, and
        the same text in the original download when it can be aligned (None when it cannot)."""
        passage = self.passage(ref)
        document_json, raw = self._snapshot(passage, "document_json, raw_html")
        document, section = json.loads(document_json), passage.get("section", "body")
        paragraphs, locations = _section(document, section)
        # Paragraph numbers are one-based and inclusive; start and end are a zero-based slice.
        start = max(0, passage["paragraph_start"] - 2)
        end = min(len(paragraphs), passage["paragraph_end"] + 1)
        return {"paragraphs": [{"paragraph": i + 1, "location": locations[i] if locations else f"paragraph {i + 1}",
                                "text": paragraphs[i]} for i in range(start, end)],
                "original": original_excerpt(raw, document, section, paragraphs, locations, start, end)}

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

    @contextmanager
    def _passages(self):
        """The passage table refs are resolved in: the keyword index's catalog, or else the corpus."""
        if self.keywords and self.keywords.is_file():
            with open_catalog(self.keywords) as (_, db):
                yield db
        elif self.corpus and self.corpus.is_file():
            with closing(open_corpus(self.corpus)) as db:
                yield db
        else:
            raise ValueError("This index has no passage catalog to read refs from.")

    def _find(self, db, ref):
        """A ref's passage ID and citation record, refused when the index does not serve its publisher."""
        found = refs.find_passage(db, ref)
        if found is None:
            raise NoPassage(f"No passage at {ref} in this index.")
        # Search adds an edition's reference month to its passages (hybrid_search); a reading carries it the same way.
        period = db.execute("SELECT reference_period FROM releases WHERE snapshot_id = ?",
                            (found.metadata["snapshot_id"],)).fetchone()
        passage = evidence_record(found)
        if period and period[0]:
            passage = {**passage, "reference_period": period[0]}
        if not serves(self.publishers, passage.get("source_id")):
            # The public index reads the full archive, which still holds publishers it leaves out.
            raise NotServed(passage.get("source_id"))
        published = passage.get("published_on")
        if self.published_through and (published is None or published > self.published_through):
            raise AfterCutoff(f"This run reads documents published on or before {self.published_through}.")
        return found.id, passage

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


def _section(document, section):
    """The paragraphs and locations of one section of a parsed snapshot."""
    for key, paragraphs, locations in evidence_sections(document, include_original=True):
        if key == section:
            return paragraphs, locations
    raise ValueError("The cited section is unavailable.")


def table_rules(source):
    """The row rules a publisher's collector applied when it saved its tables, or the common rules.

    Collectors are named by source ID (scripts.ingestion.cli), so the rules are found without a list to keep in step.
    """
    from importlib import import_module
    from importlib.util import find_spec
    from scripts.ingestion.common import table_rows

    name = f"scripts.ingestion.collectors.{source}"
    if source and source.isidentifier() and find_spec(name):
        return getattr(import_module(name), "saved_table_rows", table_rows)
    return table_rows


def original_excerpt(raw, document, section, paragraphs, locations, start, end):
    """The source material a parsed excerpt came from, only when it can be aligned to the parsed location."""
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
        rows_of = table_rules(document.get("source"))
        for element in root.xpath("//table"):
            rows = rows_of(element)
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
