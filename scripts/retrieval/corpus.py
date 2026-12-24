"""Local passage text, stable citation IDs and release metadata."""

from contextlib import closing
from dataclasses import dataclass
from datetime import date
from itertools import batched
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

from filelock import FileLock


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
        if not conditions and not self.stand_ins:
            return None
        sql = "SELECT snapshot_id FROM releases" + (" WHERE " + " AND ".join(conditions) if conditions else "")
        found = [row[0] for row in db.execute(sql, values)]
        held = {row[0] for row in db.execute("SELECT snapshot_id FROM releases WHERE snapshot_id IN (SELECT value "
                                             "FROM json_each(?))", (json.dumps([o for _, o in self.stand_ins]),))}
        pairs = [(replaced, offered) for replaced, offered in self.stand_ins if offered in held]
        replaced = {each for each, _ in pairs}
        offered = [each for gone, each in pairs if gone in found]
        return [each for each in found if each not in replaced and each not in offered] + list(dict.fromkeys(offered))

    def periods(self, by_snapshot):
        """The edition months by snapshot, an untagged offered copy labelled with the month of the one it replaces."""
        return {**{offered: by_snapshot[replaced] for replaced, offered in self.stand_ins if replaced in by_snapshot},
                **by_snapshot}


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
                        release_family TEXT, reference_period TEXT)""")
            count = 0
            for batch in batched(records, 512):
                rows, releases = [], {}
                for position, record in enumerate(batch, count):
                    # Monthly edition metadata belongs to the release, regardless of its passage count.
                    meta = record.metadata.copy()
                    family = meta.pop("release_family", None)
                    period = meta.pop("reference_period", None)
                    snapshot = meta["snapshot_id"]
                    rows.append((position, record.id, record.text, snapshot, json.dumps(meta, ensure_ascii=False)))
                    releases[snapshot] = (snapshot, meta["source_id"], meta.get("published_on"), family, period)
                db.executemany("INSERT INTO passages VALUES(?, ?, ?, ?, ?)", rows)
                db.executemany("INSERT OR IGNORE INTO releases VALUES(?, ?, ?, ?, ?)", releases.values())
                count += len(rows)
            db.execute("CREATE INDEX by_release_period ON releases(source_id, release_family, reference_period)")
            db.execute("CREATE INDEX by_snapshot ON passages(snapshot_id)")
        staged.replace(path)
    return count
