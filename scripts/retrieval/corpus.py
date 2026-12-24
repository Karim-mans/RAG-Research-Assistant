"""Local passage text, stable citation IDs and release metadata."""

from contextlib import closing
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from itertools import batched
import json
import math
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

from filelock import FileLock

from scripts.ingestion.availability import available_from


@dataclass
class Passage:
    id: str
    text: str
    metadata: dict


@dataclass(frozen=True)
class SearchFilters:
    """Publisher, publication-date, reference-month and document limits, resolved against the corpus's releases table.

    A reference month is the period an edition reports on, such as the month of a CPI bulletin or of an outlook
    edition, which differs from the day it was published. Only editions tagged at export have one. Snapshots limit a
    search to those documents, such as one edition's report without its workbook. Publishers in `without` are left out.
    Of the copies of a document these limits admit, only the newest is searched, and up to a day only one that the
    archive held or could have held by then (newest_copies). A search limited to snapshots reads exactly those.
    `stand_ins` are (replaced, offered) snapshot pairs for a replay of a past day: the offered copy, the one readers
    had that day, is searched wherever the replaced one (a bulletin corrected later, say) would have been, and an
    untagged offered copy takes the replaced one's month. A pair whose offered copy this index lacks is ignored.
    """

    source_id: str | None = None
    published_from: str | None = None
    published_through: str | None = None
    reference_months: tuple[str, ...] = ()
    snapshots: tuple[int, ...] = ()
    without: frozenset[str] = frozenset()
    stand_ins: tuple[tuple[int, int], ...] = ()

    def __post_init__(self):
        for value in (self.published_from, self.published_through):
            if value is not None and date.fromisoformat(value).isoformat() != value:
                raise ValueError("Use ISO publication dates (YYYY-MM-DD).")
        if self.published_from and self.published_through and self.published_from > self.published_through:
            raise ValueError("The publication start date must precede or equal the end date.")
        if any(not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month) for month in self.reference_months):
            raise ValueError("Use reference months as YYYY-MM.")

    def snapshot_ids(self, db):
        """The snapshots to search, or None when that is every one the index holds."""
        conditions, values = [], []
        for condition, value in (("source_id = ?", self.source_id), ("published_on >= ?", self.published_from),
                                 ("published_on <= ?", self.published_through)):
            if value is not None:
                conditions.append(condition)
                values.append(value)
        if self.reference_months:
            conditions.append("reference_period IN (SELECT value FROM json_each(?))")
            values.append(json.dumps(self.reference_months))
        if self.snapshots:
            conditions.append("snapshot_id IN (SELECT value FROM json_each(?))")
            values.append(json.dumps(self.snapshots))
        if self.without:
            conditions.append("source_id NOT IN (SELECT value FROM json_each(?))")
            values.append(json.dumps(sorted(self.without)))
        sql = "SELECT snapshot_id FROM releases" + (" WHERE " + " AND ".join(conditions) if conditions else "")
        matched = [row[0] for row in db.execute(sql + " ORDER BY snapshot_id", values)]
        found = matched if self.snapshots else newest_copies(db, matched, self.published_through)
        if not conditions and not self.stand_ins:
            return found if len(found) < len(matched) else None
        held = {row[0] for row in db.execute("SELECT snapshot_id FROM releases WHERE snapshot_id IN (SELECT value "
                                             "FROM json_each(?))", (json.dumps([o for _, o in self.stand_ins]),))}
        pairs = [(replaced, offered) for replaced, offered in self.stand_ins if offered in held]
        replaced = {each for each, _ in pairs}
        offered = [each for gone, each in pairs if gone in matched]
        return [each for each in found if each not in replaced and each not in offered] + list(dict.fromkeys(offered))

    def periods(self, by_snapshot):
        """The edition months by snapshot, an untagged offered copy labelled with the month of the one it replaces."""
        return {**{offered: by_snapshot[replaced] for replaced, offered in self.stand_ins if replaced in by_snapshot},
                **by_snapshot}


# The ONS keeps the versions a corrected bulletin replaced, saved as documents of their own: <bulletin>:previous/v1, ...
PREVIOUS_VERSION = re.compile(r"(ons:.+):previous/v([0-9]+)")


@dataclass(frozen=True)
class Copy:
    document: object  # what the copies of one document share
    place: tuple  # its place among them, the current copy's the highest
    available_from: str | None  # the first day the archive held it or could have held it (scripts.ingestion.availability)


@lru_cache(maxsize=4)
def _copies(path, *_state):
    """Every snapshot's Copy, by snapshot. Kept for an index file until it changes, since it takes a passage of every
    document to work out."""
    copies, texts = {}, {}
    with closing(open_corpus(path)) as db:
        # A corpus exported before edits were recorded has no such column until the next export.
        recorded = any(column[1] == "edited_on" for column in db.execute("PRAGMA table_info(releases)"))
        for snapshot, source, published, period, edited, key, url, digest, collected in db.execute(f"""
                SELECT r.snapshot_id, r.source_id, r.published_on, r.reference_period,
                       {"r.edited_on" if recorded else "NULL"}, p.metadata ->> '$.document_id',
                       p.metadata ->> '$.canonical_url', p.metadata ->> '$.content_hash', p.metadata ->> '$.retrieved_at'
                FROM releases r LEFT JOIN passages p ON p.position = (
                    SELECT MIN(position) FROM passages WHERE snapshot_id = r.snapshot_id)
                ORDER BY r.snapshot_id"""):
            if key is None:
                key = snapshot
            elif key.startswith("file:"):
                # Each revision of a file has a document ID of its own. Its copies share the address and the edition.
                key = (source, url, period)
            earlier = texts.setdefault(key, set())
            first_day = collected and available_from(collected, published, changed=bool(earlier - {digest}), edited_on=edited)
            earlier.add(digest)
            previous = PREVIOUS_VERSION.fullmatch(key) if isinstance(key, str) else None
            document, version = (previous[1], int(previous[2])) if previous else (key, math.inf)
            copies[snapshot] = Copy(document, (version, snapshot), first_day)
    return copies


def newest_copies(db, snapshots, day=None):
    """These snapshots, in order, without any that another of them replaced: an article corrected since, a file
    replaced at its address, a version of an ONS bulletin from before its correction. With a day (YYYY-MM-DD), only the
    copies the archive held or could have held by the end of it count, so an edit made later is never read as if it had
    been there. The index keeps every copy, so an answer that cites an older one still opens it."""
    path = Path(db.execute("PRAGMA database_list").fetchone()[2])
    state = path.stat()
    copies = _copies(path, state.st_ino, state.st_mtime_ns, state.st_size)
    newest = {}
    for snapshot in snapshots:
        copy = copies[snapshot]
        if day and copy.available_from and copy.available_from > day:
            continue
        newest[copy.document] = max(newest.get(copy.document, copy.place), copy.place)
    return [each for each in snapshots if copies[each].place == newest.get(copies[each].document)]


def has_reference_months(db, source_id=None, without=frozenset()):
    """Whether any edition, of this publisher if given and of none in `without`, is tagged with the month it reports on."""
    return bool(db.execute("SELECT 1 FROM releases WHERE reference_period IS NOT NULL AND (? IS NULL OR source_id = ?) "
                           "AND source_id NOT IN (SELECT value FROM json_each(?)) LIMIT 1",
                           (source_id, source_id, json.dumps(sorted(without)))).fetchone())


def latest_reference_months(db, as_of, publishers=None):
    """Each month-tagged publisher's latest edition month published on or before `as_of`, by source ID.

    `publishers` limits it to the publishers an index serves (None for all).
    """
    rows = db.execute("SELECT source_id, MAX(reference_period) FROM releases WHERE reference_period IS NOT NULL "
                      "AND published_on <= ? GROUP BY source_id ORDER BY source_id", (as_of.isoformat(),))
    return {source: month for source, month in rows if publishers is None or source in publishers}


def reference_periods(db):
    """The reference month of every tagged edition, by snapshot."""
    return dict(db.execute("SELECT snapshot_id, reference_period FROM releases WHERE reference_period IS NOT NULL"))


# A first passage with less text than this under its heading is a cover page or a title block, not an opening.
MIN_OPENING_CHARS = 300


def opening_passage(db, snapshot_id):
    """The first passage of a document in reading order, or None if it is not prose.

    Table and workbook passages are not openings, and a very short first passage is a cover page. Position order
    is document order, with extracted tables after the page text. The edition's reference month is added to the
    metadata, as a search does.
    """
    row = db.execute("SELECT id, text, metadata FROM passages WHERE snapshot_id=? ORDER BY position LIMIT 1",
                     (snapshot_id,)).fetchone()
    if row is None:
        return None
    key, text, metadata = row
    meta = json.loads(metadata)
    if meta.get("evidence_type") in ("workbook", "pdf_table") or len(text.partition("\n\n")[2]) < MIN_OPENING_CHARS:
        return None
    period = db.execute("SELECT reference_period FROM releases WHERE snapshot_id=?", (snapshot_id,)).fetchone()
    return Passage(key, text, {**meta, "reference_period": period[0]} if period and period[0] else meta)


def page_table_passages(db, snapshot_id, section):
    """The table passages extracted from one PDF page of a snapshot, in order: page-36 has page-36-table-1.1, ...

    The edition's reference month is added to the metadata, as a search does.
    """
    period = db.execute("SELECT reference_period FROM releases WHERE snapshot_id=?", (snapshot_id,)).fetchone()
    month = {"reference_period": period[0]} if period and period[0] else {}
    rows = db.execute("SELECT id, text, metadata FROM passages WHERE snapshot_id=? AND id GLOB ? ORDER BY position",
                      (snapshot_id, f"*:{section}-table-*"))
    return [Passage(key, text, {**json.loads(metadata), **month}) for key, text, metadata in rows]


def corpus_path(archive: Path) -> Path:
    return archive.with_suffix(".passages.sqlite3")


def open_corpus(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def read_passages(db):
    for key, text, metadata in db.execute("SELECT id, text, metadata FROM passages ORDER BY position"):
        yield Passage(key, text, json.loads(metadata))


def save_corpus(path, records):
    """Replace the text corpus only when all positions and IDs have been written."""
    with FileLock(str(path) + ".lock"), TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        with closing(sqlite3.connect(staged)) as db, db:
            db.execute("""CREATE TABLE passages(position INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL,
                        text TEXT NOT NULL, snapshot_id INTEGER NOT NULL, metadata TEXT NOT NULL)""")
            db.execute("""CREATE TABLE releases(snapshot_id INTEGER PRIMARY KEY, source_id TEXT, published_on TEXT,
                        release_family TEXT, reference_period TEXT, edited_on TEXT)""")
            count = 0
            for batch in batched(records, 512):
                rows, releases = [], {}
                for position, record in enumerate(batch, count):
                    # Edition months and edits belong to the release, regardless of its passage count.
                    meta = record.metadata.copy()
                    family = meta.pop("release_family", None)
                    period = meta.pop("reference_period", None)
                    edited = meta.pop("edited_on", None)
                    snapshot = meta["snapshot_id"]
                    rows.append((position, record.id, record.text, snapshot, json.dumps(meta, ensure_ascii=False)))
                    releases[snapshot] = (snapshot, meta["source_id"], meta.get("published_on"), family, period, edited)
                db.executemany("INSERT INTO passages VALUES(?, ?, ?, ?, ?)", rows)
                db.executemany("INSERT OR IGNORE INTO releases VALUES(?, ?, ?, ?, ?, ?)", releases.values())
                count += len(rows)
            db.execute("CREATE INDEX by_release_period ON releases(source_id, release_family, reference_period)")
            db.execute("CREATE INDEX by_snapshot ON passages(snapshot_id)")
        staged.replace(path)
    return count
