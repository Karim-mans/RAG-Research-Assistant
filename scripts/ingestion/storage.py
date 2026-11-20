"""SQLite snapshots, revision detection and legacy schema migration."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[2]


def store_article(db, document, raw, *, retrieved_at=None):
    evidence = {k: v for k, v in document.items() if k != "metadata"}
    digest = hashlib.sha256(json.dumps(evidence, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    metadata = document["metadata"].copy()
    with db:
        db.execute("BEGIN IMMEDIATE")
        latest = db.execute(
            "SELECT id, content_hash, json_extract(document_json, '$.metadata'), "
            "json_extract(document_json, '$.published_on') FROM snapshots "
            "WHERE json_extract(document_json, '$.metadata.document_id') = ? ORDER BY id DESC LIMIT 1",
            (metadata["document_id"],),
        ).fetchone()
        if latest:
            row_id, previous_hash, previous_json, previous_day = latest
            previous = json.loads(previous_json)
            # Removing derived fields from a collector does not create a publisher revision.
            if previous_hash != digest and metadata == previous:
                same_raw = db.execute("SELECT document_json FROM snapshots WHERE id=? AND raw_html=?",
                                      (row_id, raw)).fetchone()
                if same_raw:
                    saved = json.loads(same_raw[0])
                    if all(k in saved and v == saved[k] for k, v in evidence.items()):
                        return False
            if previous_day == document["published_on"] and previous["published_at"]:
                if not metadata["published_at"] or (metadata["published_at_source"] == "rss"
                                                    and previous["published_at_source"] == "article"):
                    metadata["published_at"] = previous["published_at"]
                    metadata["published_at_source"] = previous["published_at_source"]
            if previous_hash == digest:
                if metadata == previous:
                    return False
                # Feed evidence can improve the precision without creating a publisher revision.
                with_feed_time = dict(previous, published_at=metadata["published_at"], published_at_source="rss")
                if previous["published_at"] is None and metadata == with_feed_time:
                    db.execute("UPDATE snapshots SET document_json = json_set(document_json, '$.metadata', "
                               "json(?)) WHERE id = ?", (json.dumps(metadata, ensure_ascii=False), row_id))
                    return False
        content = json.dumps(dict(document, metadata=metadata), ensure_ascii=False, sort_keys=True)
        db.execute(
            "INSERT INTO snapshots (url, retrieved_at, content_hash, document_json, raw_html) "
            "VALUES (?, ?, ?, ?, ?)",
            (document["url"], retrieved_at or datetime.now(timezone.utc).isoformat(), digest, content, raw),
        )
    return True


def prepare_database(db):
    """Upgrade saved snapshots in a single transaction, entirely from local evidence."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 1:
            return 0
        if version != 0:
            raise ValueError(f"Unsupported database schema version {version}")
        db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY, url TEXT NOT NULL, retrieved_at TEXT NOT NULL,
            content_hash TEXT NOT NULL, document_json TEXT NOT NULL, raw_html BLOB NOT NULL
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS snapshots_by_url ON snapshots(url, id)")
        count = 0
        for row_id, url, source, raw in db.execute(
                "SELECT id, url, json_extract(document_json, '$.source'), raw_html FROM snapshots ORDER BY id"):
            if source != "eia_news":
                raise ValueError(f"No metadata migration for {source} at snapshot {row_id}")
            from scripts.ingest_eia import legacy_metadata
            metadata = legacy_metadata(raw, url)
            db.execute("UPDATE snapshots SET document_json = json_set(document_json, '$.metadata', json(?)) "
                       "WHERE id = ?", (json.dumps(metadata, ensure_ascii=False), row_id))
            count += 1
        db.execute("CREATE INDEX snapshots_by_document ON snapshots("
                   "json_extract(document_json, '$.metadata.document_id'), id)")
        db.execute((ROOT / "schema/document_metadata.sql").read_text())
        db.execute("PRAGMA user_version = 1")
        return count


def store_asset(db, data_dir, source, kind, url, raw, directory, filename, metadata):
    """Keep each published version and register its location, including on retry."""
    digest = hashlib.sha256(raw).hexdigest()
    folder = data_dir / directory / digest[:16]
    if not filename or Path(filename).name != filename or filename in {".", ".."}:
        raise ValueError(f"Invalid asset filename: {filename}")
    path = folder / filename
    folder.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        output = NamedTemporaryFile(dir=folder, delete=False)
        temp = Path(output.name)
        try:
            with output:
                output.write(raw)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Asset checksum mismatch: {path}")
    stamp = datetime.now(timezone.utc).isoformat()
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS source_assets (
            source_id TEXT NOT NULL, kind TEXT NOT NULL, url TEXT NOT NULL, sha256 TEXT NOT NULL,
            local_path TEXT NOT NULL, retrieved_at TEXT NOT NULL, metadata_json TEXT NOT NULL,
            PRIMARY KEY(source_id, url, sha256))""")
        db.execute("""INSERT INTO source_assets VALUES (?, ?, ?, ?, ?, ?, ?)
                      ON CONFLICT(source_id, url, sha256) DO UPDATE SET metadata_json =
                          json_set(source_assets.metadata_json, '$.parsed_file', excluded.metadata_json->>'$.parsed_file')
                      WHERE excluded.metadata_json->>'$.parsed_file' IS NOT NULL
                        AND source_assets.metadata_json->>'$.parsed_file' IS NOT excluded.metadata_json->>'$.parsed_file'""",
                   (source, kind, url, digest, str(path), stamp, json.dumps(metadata, sort_keys=True)))
    return path, digest, stamp
