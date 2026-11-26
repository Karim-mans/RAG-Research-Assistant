"""Prepare searchable financial-statement rows from the headings and tables of complete filings."""

from contextlib import closing
import json
from importlib.metadata import version
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

from filelock import FileLock

from scripts.ingestion import pdf_tables

from .panels import aligned_panels


HEADINGS = {
    "balance": r"(?:balance sheets?|statements? of financial (?:position|condition))",
    "income": r"statements? of (?:operations|earnings|income|profit (?:and|or) loss)(?: \(loss\))?",
    "cash_flow": r"statements? of cash flows?",
    "segments": r"(?:(?:business |operating |reportable )?segments? (?:results|information|performance|data|reporting)|results by segment)",
}
PREFIX = r"^(?:(?:interim|condensed|consolidated|combined|unaudited|comparative)\s+)*"
SUFFIX = r"(?:\s*(?:\((?:continued|unaudited)\)|[–—-] managed basis))*\s*$"
PATTERNS = {kind: re.compile(PREFIX + expr + SUFFIX, re.I) for kind, expr in HEADINGS.items()}


def statement_heading(page):
    lines = [s.strip() for s in page.splitlines() if s.strip()]
    if sum(bool(re.search(r"\d[\d,.]*\s+.*\d", line)) for line in lines) < 3:
        return None
    for i in range(min(12, len(lines))):
        # Some native PDF texts split the heading across several short lines.
        for j in range(i + 1, min(i + 7, len(lines)) + 1):
            title = " ".join(lines[i:j])
            for kind, pattern in PATTERNS.items():
                if pattern.fullmatch(title):
                    after = lines[j:j + 10]
                    units = next((line for line in after if len(line) <= 105 and re.match(
                        r"^\(?\$?\s*(?:amounts |dollars )?in (?:thousands|millions|billions)\b|^\((?:thousands|millions|billions)\b",
                        line, re.I)), "")
                    if units.startswith("(") and ")" in units:
                        units = units.split(")", 1)[0] + ")"
                    parent = next((line for line in lines[:i] if re.search(r"financial (?:information|statements) of (?:the )?parent\b|parent company only", line, re.I)), "")
                    return kind, " ".join(filter(None, [parent, title])), units
    return None


def registrant_name(page):
    """SEC cover pages identify the legal name immediately before the registrant legend."""
    match = re.search(r"([^\n]+)\n\s*\(exact name of (?:the )?registrant", page, re.I)
    if not match:
        return ""
    name = re.split(r"_{2,}", match[1].strip().strip("_"))[-1].strip()
    return name if len(name) <= 90 and not re.search(r"commission file|form 10-", name, re.I) else ""


def row_label(text):
    parts = text.split(" | ")
    for i, part in enumerate(parts):
        if " / " in part:
            return parts[i - 1] if i else part.rsplit(" / ", 1)[-1]
    return parts[0]


def index_path(archive):
    return archive.with_suffix(".statements.sqlite3")


def prepare_filing_tables(archive, documents):
    target = index_path(archive)
    with FileLock(str(target) + ".lock"), closing(sqlite3.connect(archive.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        filings = list(db.execute("""SELECT m.snapshot_id, m.document_id, m.title, m.canonical_url, m.content_hash,
                   m.retrieved_at, json_extract(s.document_json,'$.metadata.source_sha256')
                   FROM document_metadata m JOIN snapshots s ON s.id=m.snapshot_id
                   WHERE m.source_id='company_filings' ORDER BY m.snapshot_id"""))
        info = {doc["doc_name"]: doc for doc in documents}
        stamp = json.dumps([3, version("docling"),
                            [(x[0], x[1], x[-1], info[x[1]]["company"], info[x[1]]["doc_period"]) for x in filings]])
        if target.is_file():
            with closing(sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True)) as previous:
                if previous.execute("SELECT stamp FROM build").fetchone() == (stamp,):
                    return
        with TemporaryDirectory(dir=target.parent) as temp:
            staged = Path(temp) / target.name
            with closing(sqlite3.connect(staged)) as out, out:
                out.executescript("""CREATE TABLE build(stamp TEXT);
                    CREATE TABLE filings(snapshot INTEGER PRIMARY KEY, name TEXT, company TEXT, registrant TEXT, period TEXT,
                                         title TEXT, url TEXT, content_hash TEXT, retrieved_at TEXT);
                    CREATE VIRTUAL TABLE statement_rows USING fts5(label, text, heading, units UNINDEXED,
                        kind UNINDEXED, snapshot UNINDEXED, page UNINDEXED, table_no UNINDEXED, row_no UNINDEXED,
                        tokenize='porter unicode61');""")
                for snapshot, name, title, url, content_hash, retrieved, digest in filings:
                    doc = info[name]
                    match = re.search(r"_(\d{4}Q[1-4])(?:_|$)", name, re.I)
                    period = match[1].upper() if match else str(doc["doc_period"])
                    pages = json.loads(db.execute("SELECT json_extract(document_json,'$.paragraphs') FROM snapshots WHERE id=?",
                                                  (snapshot,)).fetchone()[0])
                    out.execute("INSERT INTO filings VALUES (?,?,?,?,?,?,?,?,?)",
                                (snapshot, name, doc["company"], registrant_name(pages[0]) if pages else "", period,
                                 title, url, content_hash, retrieved))
                    count = 0
                    for number, page in enumerate(pages, 1):
                        heading = statement_heading(page)
                        if not heading:
                            continue
                        kind, label, units = heading
                        cached = pdf_tables.cached(archive.parent, digest, number)
                        if cached is None:
                            raise ValueError(f"Extract the PDF tables before indexing statements: {name} p. {number}")
                        table = aligned_panels(page, cached)
                        out.executemany("INSERT INTO statement_rows VALUES (?,?,?,?,?,?,?,?,?)", (
                            (row_label(r["text"]), r["text"], label, units, kind, snapshot, number, r["table"], r["row"])
                            for r in table["rows"] if r["text"] and len(r["text"]) <= 6000))
                        count += 1
                    print(f"Prepared {count} statement pages in {name}.", flush=True)
                out.execute("INSERT INTO build VALUES (?)", (stamp,))
            staged.replace(target)
