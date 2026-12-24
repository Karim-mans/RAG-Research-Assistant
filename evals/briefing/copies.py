"""Which saved copies of a document a replayed day could have had: one rule for the day's list, the searches of its
research and the leakage check, so that a search never hands the research a copy the check then calls a leak.

A search limited to a day goes by the date a document carries, and a copy can hold later text than that date: the
document was corrected or rewritten afterwards, or it is filed under another document's date. `problems` says why a
copy was not available on a day (scripts/ingestion/availability.py has the levels), and `later_copies` lists the
copies such a search would still find. DayFilters keeps them out of every search of the day.

Both read `dated_copies`, a small copy of the archive in memory that holds only what those rules read. An edit counts
there as the search counts it (scripts/indexing/export.py: edited_on), so by the publisher's own words too: an article
that says "This article was updated" and gives no day was edited at an unknown time, up to its collection. Without that
the list would offer an article that no search of its day finds. Two kinds of file take another date there than their
own copy carries:

- a file its publisher did not date takes the date the export gives it, which is the one searches go by
  (scripts/sources/file_dates.py). Without it every such file, Ofgem's price cap files among them, would count as
  unknown on the day it was announced;
- a data notice of EIA's outlook is filed under the release day of the edition it corrects, but was written later: it
  takes the day its address names, and without one it has no date.
"""

from contextlib import closing
from dataclasses import dataclass, fields
from functools import lru_cache
import json
from pathlib import Path
import sqlite3

from scripts.indexing.export import edited_on
from scripts.ingestion.availability import (UNKNOWN, _notice_day, changed_text_seen_on, document_at,
                                            snapshot_availability)
from scripts.ingestion.storage import DOCUMENT_METADATA_SQL
from scripts.retrieval.corpus import SearchFilters
from scripts.sources.file_dates import file_date, file_dates
from scripts.sources.steo import notice_day

# What the availability rules read of a copy: fields of the document, then of its metadata.
FIELDS = ("source", "title", "published_on", "correction_notices")
METADATA = ("document_id", "document_type", "updated_at", "pdf_url", "source_sha256")


def dated_copies(db):
    """An archive in memory with every saved copy of the open archive `db`, its text left out and dated as above."""
    path = next(path for _, name, path in db.execute("PRAGMA database_list") if name == "main")
    dated = sqlite3.connect(":memory:")
    dated.execute("CREATE TABLE snapshots (id INTEGER PRIMARY KEY, url TEXT, retrieved_at TEXT, content_hash TEXT, "
                  "document_json TEXT)")
    dated.executemany("INSERT INTO snapshots VALUES (?, ?, ?, ?, ?)", saved_copies(path, written(path)))
    for name, on in (("url", "url"), ("document", "json_extract(document_json, '$.metadata.document_id')"),
                     ("pdf", "json_extract(document_json, '$.metadata.pdf_url')")):
        dated.execute(f"CREATE INDEX snapshots_by_{name} ON snapshots({on}, id)")
    dated.execute(DOCUMENT_METADATA_SQL)
    return dated


def written(path):
    """What changes whenever the archive is written to: its header holds SQLite's own count of changes, and a write
    still in the write-ahead log changes that file."""
    log = Path(f"{path}-wal")
    with open(path, "rb") as archive:
        return archive.read(100), (log.stat().st_size, log.stat().st_mtime_ns) if log.exists() else None


@lru_cache(maxsize=1)
def saved_copies(path, _written):
    """dated_copies' rows. Reading them takes the whole archive, so a pass over many days reads it once."""
    paths = ", ".join([f"'$.{each}'" for each in FIELDS] + [f"'$.metadata.{each}'" for each in METADATA])
    rows = []
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        dates = file_dates(db)
        for snapshot, url, retrieved_at, content_hash, read, stated in db.execute(f"""
                SELECT id, url, retrieved_at, content_hash, json_extract(document_json, {paths}),
                       CASE WHEN document_json ->> '$.source' = 'eia_news' OR document_json ->> '$.source' = 'ofgem'
                                 AND document_json ->> '$.published_on' IS NULL
                            THEN document_json -> '$.paragraphs' END FROM snapshots"""):
            values = json.loads(read)
            doc = {**dict(zip(FIELDS, values)), "metadata": dict(zip(METADATA, values[len(FIELDS):]))}
            whole = {**doc, "url": url, "paragraphs": json.loads(stated or "[]")}
            doc["metadata"]["updated_at"] = edited_on(whole, retrieved_at)
            doc["published_on"] = own_date(whole, dates)
            rows.append((snapshot, url, retrieved_at, content_hash, json.dumps(doc)))
    return rows


def own_date(doc, dates):
    """The day a copy counts from by its publisher (see the module text), or None."""
    if doc["source"] == "eia_steo" and doc["metadata"]["document_type"] == "source_file" and is_notice(doc["url"]):
        return notice_day(doc["url"])
    return doc["published_on"] or file_date(doc, dates)


def is_notice(url):
    """Whether an outlook file is a data notice: a page, not the edition's report or its workbook."""
    return not url.lower().endswith((".pdf", ".xlsx"))


def problems(dated, snapshot, day):
    """Why a copy was not available by the end of `day`; empty when it was. `dated` is dated_copies."""
    row = dated.execute("SELECT document_json FROM snapshots WHERE id = ?", (snapshot,)).fetchone()
    if row is None:
        return ["the archive does not hold this copy"]
    why, doc = [], json.loads(row[0])
    for notice in doc["correction_notices"] or []:
        on = _notice_day(notice)
        if on is None or on > day.isoformat():
            why.append(f"a correction notice dated {on or 'at an unknown time'}")
    try:
        seen = changed_text_seen_on(dated, snapshot)
    except StopIteration:  # an address saved first as a page and then as a file: the rules cannot order its copies
        return [*why, "its place among its document's copies is unknown"]
    if seen and seen > day.isoformat():
        why.append(f"a changed copy first seen on {seen}")
    if not why and snapshot_availability(dated, snapshot, day) == UNKNOWN:
        why.append(f"dated {doc['published_on']}, after the day" if (doc["published_on"] or "") > day.isoformat()
                   else "not shown to be available by the cutoff (its level on the day is unknown)")
    return why


def later_copies(dated, corpus, day):
    """The snapshots a search limited to `day` would find in the passage corpus though no reader had them then."""
    with closing(sqlite3.connect(f"file:{corpus}?mode=ro", uri=True)) as db:
        found = [snapshot for snapshot, in db.execute(
            "SELECT snapshot_id FROM releases WHERE published_on <= ? ORDER BY snapshot_id", (day.isoformat(),))]
    return [snapshot for snapshot in found if problems(dated, snapshot, day)]


def days_copy(dated, snapshot, day):
    """The copy readers had on `day` of the document a later copy is of, or None when the archive kept none."""
    document_id, = dated.execute("SELECT document_id FROM document_metadata WHERE snapshot_id = ?",
                                 (snapshot,)).fetchone()
    copy = document_at(dated, document_id, day)
    return copy["snapshot_id"] if copy and copy["availability"] != UNKNOWN else None


@dataclass(frozen=True)
class DayFilters(SearchFilters):
    """Search filters for a replayed day: `later` are the snapshots no search of the day may find."""

    later: frozenset[int] = frozenset()

    @classmethod
    def of(cls, filters, *, stand_ins, later):
        """The filters a search was given, with the day's stand-ins and later copies."""
        given = {each.name: getattr(filters, each.name) for each in fields(SearchFilters)}
        return cls(**{**given, "stand_ins": stand_ins, "later": later})

    def snapshot_ids(self, db):
        found = super().snapshot_ids(db)
        if found is None:
            found = [snapshot for snapshot, in db.execute("SELECT snapshot_id FROM releases")]
        return [snapshot for snapshot in found if snapshot not in self.later]
