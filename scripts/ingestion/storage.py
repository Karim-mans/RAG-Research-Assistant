"""The source archive's SQLite schema and migrations, snapshots with revision detection, and saved files."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[2]


# The archive schema is defined only here. prepare_database applies MIGRATIONS[user_version:] in order.
# Add a migration for every change, and never edit one that has shipped.

SNAPSHOTS_SQL = """CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY, url TEXT NOT NULL, retrieved_at TEXT NOT NULL,
    content_hash TEXT NOT NULL, document_json TEXT NOT NULL, raw_html BLOB NOT NULL)"""

# One row per saved snapshot with the common publisher metadata. See docs/ingestion.md.
DOCUMENT_METADATA_SQL = """CREATE VIEW IF NOT EXISTS document_metadata AS
SELECT
    id AS snapshot_id,
    document_json ->> '$.metadata.document_id' AS document_id,
    document_json ->> '$.source' AS source_id,
    url AS canonical_url,
    document_json ->> '$.title' AS title,
    document_json ->> '$.published_on' AS published_on,
    document_json ->> '$.metadata.published_at' AS published_at,
    document_json ->> '$.metadata.published_at_source' AS published_at_source,
    document_json ->> '$.metadata.updated_at' AS updated_at,
    retrieved_at,
    content_hash,
    document_json ->> '$.metadata.document_type' AS document_type,
    document_json ->> '$.metadata.publisher_document_type' AS publisher_document_type,
    document_json ->> '$.metadata.language' AS language,
    document_json ->> '$.metadata.byline' AS byline,
    document_json -> '$.metadata.authors' AS authors,
    document_json -> '$.metadata.publisher_tags' AS publisher_tags
FROM snapshots"""

# Downloaded publisher files. Older archives can already hold this table from earlier collector runs.
SOURCE_ASSETS_SQL = """CREATE TABLE IF NOT EXISTS source_assets (
    source_id TEXT NOT NULL, kind TEXT NOT NULL, url TEXT NOT NULL, sha256 TEXT NOT NULL,
    local_path TEXT NOT NULL, retrieved_at TEXT NOT NULL, metadata_json TEXT NOT NULL,
    PRIMARY KEY(source_id, url, sha256))"""

# The last publication date each source has been collected through without a gap.
REFRESH_STATE_SQL = """CREATE TABLE IF NOT EXISTS source_refresh_state (
    source_id TEXT PRIMARY KEY, through_date TEXT NOT NULL)"""

# Table rows detected on each page of a saved PDF revision, kept per extractor version. Rows live outside the
# snapshot document so that extracting them never changes a snapshot's content hash or its passage IDs.
PDF_TABLE_PAGES_SQL = """CREATE TABLE IF NOT EXISTS pdf_table_pages (
    sha256 TEXT NOT NULL, page INTEGER NOT NULL, extractor TEXT NOT NULL,
    rows_json TEXT NOT NULL, notes_json TEXT NOT NULL,
    PRIMARY KEY(sha256, extractor, page))"""

# A model-written summary of each whole document, used by indexing. A summary is current only while the
# snapshot's content hash still equals the one it was written for.
DOCUMENT_SUMMARIES_SQL = """CREATE TABLE IF NOT EXISTS document_summaries (
    snapshot_id INTEGER PRIMARY KEY, content_hash TEXT NOT NULL, model TEXT NOT NULL,
    summary TEXT NOT NULL, created_at TEXT NOT NULL)"""

# One value per tracked series, STEO edition and target period, read from that edition's tables workbook and rebuilt
# from the archive's snapshots. Months are YYYY-MM. Kind says whether the edition recorded the month as history or
# forecast it. A month an edition leaves blank has no row: a missing value is never stored as zero. The provenance
# (snapshot, file, sheet, cell) points to the exact cell.
# The checks refuse anything else, since a malformed month would sort and join wrongly and SQLite would keep text
# such as 'n/a' in a REAL column.
FORECAST_VALUES_SQL = """CREATE TABLE IF NOT EXISTS forecast_values (
    series_id TEXT NOT NULL,
    edition TEXT NOT NULL CHECK (edition GLOB '[0-9][0-9][0-9][0-9]-[01][0-9]'),
    target_period TEXT NOT NULL CHECK (target_period GLOB '[0-9][0-9][0-9][0-9]-[01][0-9]'),
    value REAL NOT NULL CHECK (typeof(value) = 'real'),
    kind TEXT NOT NULL CHECK (kind IN ('history', 'forecast')),
    snapshot_id INTEGER NOT NULL, file_name TEXT NOT NULL, sheet TEXT NOT NULL, cell TEXT NOT NULL,
    PRIMARY KEY(series_id, edition, target_period))"""

# Provisional daily or weekly values from EIA's data API for periods no edition has recorded yet. They are shown as
# latest observations and never used as outcomes. Dates are YYYY-MM-DD. The request is the API query without
# its key.
LATEST_OBSERVATIONS_SQL = """CREATE TABLE IF NOT EXISTS latest_observations (
    series_id TEXT NOT NULL,
    observed_on TEXT NOT NULL CHECK (observed_on GLOB '[0-9][0-9][0-9][0-9]-[01][0-9]-[0-3][0-9]'),
    frequency TEXT NOT NULL CHECK (frequency IN ('daily', 'weekly')),
    value REAL NOT NULL CHECK (typeof(value) = 'real'), request TEXT NOT NULL,
    PRIMARY KEY(series_id, frequency, observed_on))"""

# Every value a latest observation has had, each with the UTC time the archive first held it. latest_observations keeps
# the current value alone, so a revision replaces the row there and adds one here. availability.py reads this table.
OBSERVATION_VERSIONS_SQL = """CREATE TABLE IF NOT EXISTS observation_versions (
    series_id TEXT NOT NULL,
    observed_on TEXT NOT NULL CHECK (observed_on GLOB '[0-9][0-9][0-9][0-9]-[01][0-9]-[0-3][0-9]'),
    frequency TEXT NOT NULL CHECK (frequency IN ('daily', 'weekly')),
    value REAL NOT NULL CHECK (typeof(value) = 'real'), request TEXT NOT NULL,
    first_seen TEXT NOT NULL CHECK (first_seen GLOB '[0-9][0-9][0-9][0-9]-[01][0-9]-[0-3][0-9]T*'),
    PRIMARY KEY(series_id, frequency, observed_on, first_seen))"""

# Forecasts for a whole year (YYYY) or its fourth quarter (YYYY-Q4) that a publisher gives as a summary of many views:
# an average or median with a range. The statistic is checked, so one forecaster's own figure, which may not be
# reproduced, has no place to go. Where the figure was read is the file's address, its digest and the place in it.
YEARLY_FORECASTS_SQL = """CREATE TABLE IF NOT EXISTS yearly_forecasts (
    source_id TEXT NOT NULL, series_id TEXT NOT NULL,
    edition TEXT NOT NULL CHECK (edition GLOB '[0-9][0-9][0-9][0-9]-[01][0-9]'),
    target_period TEXT NOT NULL CHECK (target_period GLOB '[0-9][0-9][0-9][0-9]'
                                       OR target_period GLOB '[0-9][0-9][0-9][0-9]-Q4'),
    statistic TEXT NOT NULL CHECK (statistic IN ('average', 'median', 'highest', 'lowest')),
    value REAL NOT NULL CHECK (typeof(value) = 'real'),
    url TEXT NOT NULL, sha256 TEXT NOT NULL, locator TEXT NOT NULL, retrieved_at TEXT NOT NULL,
    PRIMARY KEY(source_id, series_id, edition, target_period, statistic))"""

# What one publisher, or the average of a survey, expects a price to be on average in a calendar year: for the Compare
# forecasters view (scripts/forecasters). A row is never changed: a corrected figure is a further copy beside the first.
# `published_on` is the edition's own publication day. `available_from` is the day the figure could first be known:
# the publication for copy 1, the day of collection for a later one. `contributors` is how many a survey's average is of.
FORECASTER_FIGURES_SQL = """CREATE TABLE IF NOT EXISTS forecaster_figures (
    source_id TEXT NOT NULL, series_id TEXT NOT NULL,
    edition TEXT NOT NULL CHECK (edition GLOB '[0-9][0-9][0-9][0-9]-[01][0-9]'), edition_name TEXT NOT NULL,
    target_year TEXT NOT NULL CHECK (target_year GLOB '[0-9][0-9][0-9][0-9]'),
    copy INTEGER NOT NULL CHECK (typeof(copy) = 'integer' AND copy >= 1),
    value REAL NOT NULL CHECK (typeof(value) = 'real'),
    contributors INTEGER CHECK (contributors IS NULL OR typeof(contributors) = 'integer'),
    published_on TEXT NOT NULL CHECK (published_on GLOB '[0-9][0-9][0-9][0-9]-[01][0-9]-[0-3][0-9]'),
    available_from TEXT NOT NULL CHECK (available_from GLOB '[0-9][0-9][0-9][0-9]-[01][0-9]-[0-3][0-9]'),
    url TEXT NOT NULL, sha256 TEXT NOT NULL, locator TEXT NOT NULL, retrieved_at TEXT NOT NULL,
    PRIMARY KEY(source_id, series_id, edition, target_year, copy))"""


def store_article(db, document, raw, *, retrieved_at=None, unrevised=()):
    """Save a snapshot unless it matches the latest one of its document; True if saved. Fields in `unrevised` are
    left out of that match (a collector's reading of them changed, not the publisher's page); a saved snapshot keeps
    them all, and so does its content hash. "metadata.NAME" names a metadata field."""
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
            for name in (field.removeprefix("metadata.") for field in unrevised if field.startswith("metadata.")):
                previous[name] = metadata.get(name)
            # Removing derived fields from a collector does not create a publisher revision. The raw page is not
            # compared: ONS and Fed pages carry a new script token on every request.
            if previous_hash != digest and metadata == previous:
                saved = json.loads(db.execute("SELECT document_json FROM snapshots WHERE id=?", (row_id,)).fetchone()[0])
                if all(k in saved and v == saved[k] for k, v in evidence.items() if k not in unrevised):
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


def schema_version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


def prepare_database(db):
    """Apply pending migrations in one transaction. Return the number of legacy snapshots upgraded."""
    if schema_version(db) == SCHEMA_VERSION:
        return 0
    with db:
        db.execute("BEGIN IMMEDIATE")
        # Another process may have migrated while this one waited for the write lock.
        version = schema_version(db)
        if not 0 <= version <= SCHEMA_VERSION:
            raise ValueError(f"Unsupported database schema version {version}")
        count = sum(migration(db) for migration in MIGRATIONS[version:])
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return count


def _upgrade_snapshots(db):
    """Version 1: snapshots with a common metadata view. Archives from the first EIA collector gain metadata."""
    db.execute(SNAPSHOTS_SQL)
    db.execute("CREATE INDEX IF NOT EXISTS snapshots_by_url ON snapshots(url, id)")
    count = 0
    for row_id, url, source, raw in db.execute(
            "SELECT id, url, json_extract(document_json, '$.source'), raw_html FROM snapshots ORDER BY id"):
        if source != "eia_news":
            raise ValueError(f"No metadata migration for {source} at snapshot {row_id}")
        from .collectors.eia_news import legacy_metadata
        metadata = legacy_metadata(raw, url)
        db.execute("UPDATE snapshots SET document_json = json_set(document_json, '$.metadata', json(?)) "
                   "WHERE id = ?", (json.dumps(metadata, ensure_ascii=False), row_id))
        count += 1
    db.execute("CREATE INDEX snapshots_by_document ON snapshots("
               "json_extract(document_json, '$.metadata.document_id'), id)")
    db.execute(DOCUMENT_METADATA_SQL)
    return count


def asset_path(path, data_dir):
    path = Path(path)
    if path.parts[:1] == ("data",):
        return data_dir / path.relative_to("data")
    # Older archives can contain absolute paths from the machine that collected them.
    if path.is_absolute() and not path.exists():
        for parent in path.parents:
            if parent.name == "data":
                return data_dir / path.relative_to(parent)
    return path


def _migrate_assets(db):
    """Version 2: register every downloaded file in source_assets, including legacy registries."""
    db.execute(SOURCE_ASSETS_SQL)
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    filename = next(path for _, name, path in db.execute("PRAGMA database_list") if name == "main")
    data_dir = Path(filename).parent if filename else None
    if "steo_assets" in tables:
        for edition, day, kind, digest, url, path, stamp in db.execute(
                "SELECT edition,released_on,kind,sha256,url,local_path,retrieved_at FROM steo_assets"):
            meta = {"edition": edition, "released_on": day}
            added = db.execute("INSERT OR IGNORE INTO source_assets VALUES (?, ?, ?, ?, ?, ?, ?)",
                               ("eia_steo", kind, url, digest, path, stamp, json.dumps(meta)))
            if not added.rowcount:
                key = "source_id='eia_steo' AND url=? AND sha256=?"
                saved = json.loads(db.execute(f"SELECT metadata_json FROM source_assets WHERE {key}",
                                              (url, digest)).fetchone()[0])
                if any(k in saved and saved[k] != v for k, v in meta.items()):
                    raise ValueError(f"Conflicting STEO edition or release date for {url} ({digest})")
                if not meta.keys() <= saved.keys():
                    db.execute("UPDATE source_assets SET metadata_json = "
                               f"json_set(metadata_json, '$.edition', ?, '$.released_on', ?) WHERE {key}",
                               (edition, day, url, digest))

    # Keep metadata from newer collectors and fill in fields held only by the legacy registry.
    register = """INSERT INTO source_assets VALUES (?, ?, ?, ?, ?, ?, ?)
                  ON CONFLICT(source_id, url, sha256) DO UPDATE SET
                    metadata_json = json_patch(excluded.metadata_json, source_assets.metadata_json)"""
    manifest = data_dir / "research_sources/assets.json" if data_dir else None
    if manifest and manifest.is_file():
        for entry in json.loads(manifest.read_text()):
            path = Path(entry["path"])
            source = path.parts[path.parts.index("research_sources") + 1]
            resolved = asset_path(path, data_dir)
            if hashlib.sha256(resolved.read_bytes()).hexdigest() != entry["sha256"]:
                raise ValueError(f"Asset checksum mismatch: {resolved}")
            meta = {k: v for k, v in entry.items() if k not in {"url", "sha256", "path", "retrieved_at", "kind"}}
            db.execute(register, (source, entry["kind"], entry["url"], entry["sha256"], entry["path"],
                                entry["retrieved_at"], json.dumps(meta)))

    if "ons_series_snapshots" in tables:
        for series, url, stamp, digest, raw in db.execute(
                "SELECT cdid,url,retrieved_at,sha256,raw_json FROM ons_series_snapshots"):
            if data_dir is None:
                raise ValueError("Migrating ONS series requires a file-backed database for the downloaded files.")
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError(f"ONS series checksum mismatch: {url}")
            path = _write_asset(data_dir / "research_sources/ons", f"{series}.json", raw, digest)
            db.execute(register, ("ons", "index_series", url, digest, str(path), stamp,
                                json.dumps({"series_id": series, "title": series})))
    return 0


def _add_refresh_state(db):
    """Version 3: resume checkpoints for date-window collection."""
    db.execute(REFRESH_STATE_SQL)
    return 0


def _add_pdf_table_pages(db):
    """Version 4: extracted PDF table rows, so indexing reads them from the archive."""
    db.execute(PDF_TABLE_PAGES_SQL)
    return 0


def _add_document_summaries(db):
    """Version 5: model-written document summaries, which indexing adds to every passage heading."""
    db.execute(DOCUMENT_SUMMARIES_SQL)
    return 0


def _add_forecast_tables(db):
    """Version 6: STEO forecast values with their cells, and the latest observations from EIA's data API."""
    db.execute(FORECAST_VALUES_SQL)
    db.execute(LATEST_OBSERVATIONS_SQL)
    return 0


def _add_observation_versions(db):
    """Version 7: every version of a daily or weekly value. The archive never recorded when it collected the values it
    already has, so they count as first seen now: later than the truth, never earlier."""
    db.execute(OBSERVATION_VERSIONS_SQL)
    db.execute("INSERT INTO observation_versions SELECT series_id, observed_on, frequency, value, request, ? "
               "FROM latest_observations", (datetime.now(timezone.utc).isoformat(),))
    return 0


def revert_observation_versions(db):
    """The way back from version 7 to 6, for code that only knows version 6. The kept versions are lost; every current
    value stays in latest_observations. An archive at version 8 goes back through revert_yearly_forecasts first."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        if (version := schema_version(db)) != 7:
            raise ValueError(f"The archive is at schema version {version}, not 7: "
                             "observation_versions cannot be taken back")
        db.execute("DROP TABLE observation_versions")
        db.execute("PRAGMA user_version = 6")


def _add_yearly_forecasts(db):
    """Version 8: forecasts for a year or its fourth quarter, for the Economy pages. The table arrives empty."""
    db.execute(YEARLY_FORECASTS_SQL)
    return 0


def revert_yearly_forecasts(db):
    """The way back from the version that added yearly_forecasts (8) to the one before, for code that only knows that
    one. The collected forecasts are lost; nothing else changes. An archive at version 9 goes back through
    revert_forecaster_figures first."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        before = MIGRATIONS.index(_add_yearly_forecasts)
        if (version := schema_version(db)) != before + 1:
            raise ValueError(f"The archive is at schema version {version}, not {before + 1}: "
                             "yearly_forecasts cannot be taken back")
        lost = db.execute("SELECT count(*) FROM yearly_forecasts").fetchone()[0]
        db.execute("DROP TABLE yearly_forecasts")
        db.execute(f"PRAGMA user_version = {before}")
    print(f"The archive is back at schema version {before}. Dropped yearly_forecasts with {lost:,} collected forecasts; "
          "hmt_forecasts can collect them again for free.")


def _add_forecaster_figures(db):
    """Version 9: several forecasters' yearly prices, for the Compare forecasters view. The table arrives empty."""
    db.execute(FORECASTER_FIGURES_SQL)
    return 0


def revert_forecaster_figures(db):
    """The way back from version 9 to 8, for code that only knows version 8. The collected figures are lost; nothing
    else changes."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        if (version := schema_version(db)) != 9:
            raise ValueError(f"The archive is at schema version {version}, not 9: forecaster_figures cannot be taken back")
        lost = db.execute("SELECT count(*) FROM forecaster_figures").fetchone()[0]
        db.execute("DROP TABLE forecaster_figures")
        db.execute("PRAGMA user_version = 8")
    print(f"The archive is back at schema version 8. Dropped forecaster_figures with {lost:,} collected figures. They can "
          "be collected again for free, but a corrected figure's first copy cannot.")


MIGRATIONS = (_upgrade_snapshots, _migrate_assets, _add_refresh_state, _add_pdf_table_pages, _add_document_summaries,
              _add_forecast_tables, _add_observation_versions, _add_yearly_forecasts,
              _add_forecaster_figures)
SCHEMA_VERSION = len(MIGRATIONS)


def _write_asset(directory, filename, raw, digest):
    folder = directory / digest[:16]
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
    return path


def store_asset(db, data_dir, source, kind, url, raw, directory, filename, metadata):
    """Keep each published version and register its location, including on retry."""
    digest = hashlib.sha256(raw).hexdigest()
    path = _write_asset(data_dir / directory, filename, raw, digest)
    stored_path = Path("data") / path.relative_to(data_dir)
    stamp = datetime.now(timezone.utc).isoformat()
    with db:
        db.execute("INSERT OR IGNORE INTO source_assets VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (source, kind, url, digest, str(stored_path), stamp, json.dumps(metadata, sort_keys=True)))
    return path, digest, stamp
