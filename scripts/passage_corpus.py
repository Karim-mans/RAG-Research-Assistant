"""Local passage text, stable citation IDs and release metadata."""

from contextlib import closing
from dataclasses import dataclass
from itertools import batched
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from filelock import FileLock


@dataclass
class Passage:
    id: str
    text: str
    metadata: dict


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
            db.execute("CREATE TABLE releases(snapshot_id INTEGER PRIMARY KEY, source_id TEXT, published_on TEXT)")
            count = 0
            for batch in batched(records, 512):
                rows, releases = [], {}
                for position, record in enumerate(batch, count):
                    meta = record.metadata
                    snapshot = meta["snapshot_id"]
                    rows.append((position, record.id, record.text, snapshot, json.dumps(meta, ensure_ascii=False)))
                    releases[snapshot] = (snapshot, meta["source_id"], meta.get("published_on"))
                db.executemany("INSERT INTO passages VALUES(?, ?, ?, ?, ?)", rows)
                db.executemany("INSERT OR IGNORE INTO releases VALUES(?, ?, ?)", releases.values())
                count += len(rows)
            db.execute("CREATE INDEX by_snapshot ON passages(snapshot_id)")
        staged.replace(path)
    return count
