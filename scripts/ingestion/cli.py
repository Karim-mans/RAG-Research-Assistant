"""Refresh one publisher for an inclusive publication-date window, or its current feed.

Each run ends by preparing citable snapshots from the downloaded files, so the indexer only reads the archive.
"""

import argparse
from contextlib import closing
from datetime import date, timedelta
from importlib import import_module
import json
from pathlib import Path
import sqlite3

from scripts.sources.registry import REGISTRY, LicenceError, check_server_source

from .common import Collection, fetch, limited, limited_waits, paced
from .evidence import prepare_files
from .pdf_tables import prepare_tables
from .storage import ROOT, SCHEMA_VERSION, prepare_database


SOURCES = ("eia_news", "eia_steo", "ons", "boe", "boe_database", "fed", "ofgem", "bls", "clew", "commons_library",
           "desnz", "eia_api", "eia_gas_storage", "eia_petroleum", "hmt_forecasts", "bea",
           "world_bank", "ecb_spf")


def report(source, run):
    print(f"{source}: {run.processed} records checked, {run.added} new, {run.files} source files verified."
          + (f" {run.observations} observations new or revised." if run.observations else ""))


# All registered files are prepared after each source, including interrupted downloads from other sources.
NATIVE_ONLY_ON_SERVER = frozenset({"eia_steo", "ofgem"})


def prepare(db, data_dir, *, server=False, source=None):
    """Snapshot every registered file that lacks one, including files left by an earlier failed run. With a source, a
    file that cannot be read is an error only if it is that source's."""
    count = prepare_files(db, data_dir, native_only=NATIVE_ONLY_ON_SERVER if server else (), source=source)
    print(f"Prepared {count} source files for indexing.", flush=True)
    return count


def extract(db, data_dir, source=None):
    """Extract the table rows on every PDF page without saved rows. Dense tables take about 10-20 seconds a page."""
    pages, failed = prepare_tables(db, data_dir, source=source)
    print(f"Extracted tables from {pages} PDF pages." + (
        f" {failed} pages failed; run --extract-tables again to retry them." if failed else ""), flush=True)


@limited_waits()
def refresh(source, since, until, db_path, *, recent=False, server=False, registry=REGISTRY, read=None):
    """Collect and prepare the source. Server STEO and Ofgem runs leave OCR and PDF tables to the Mac.

    Every collector module exposes collect(run); feeds also expose recent(run). On the server a source must first
    pass the licence gate in the source registry; a local run does not consult it.
    `read` replaces the HTTP reader (a dry run's keeps every reply). Returns the collection's counts.
    """
    def finish(db, data_dir):
        try:
            prepare(db, data_dir, server=server, source=source)
        finally:  # an unreadable file does not keep the others from having their tables
            if not server or source not in NATIVE_ONLY_ON_SERVER:
                extract(db, data_dir, source)

    if source not in SOURCES:
        raise ValueError(f"Unknown source: {source}")
    if server:
        check_server_source(source, registry)
    collector = import_module(f"scripts.ingestion.collectors.{source}")
    if recent and not hasattr(collector, "recent"):
        raise ValueError(f"{source} has no current feed to collect.")
    read = paced(read or fetch, getattr(collector, "REQUEST_INTERVAL", 0))
    baseline = date.fromisoformat(json.loads((ROOT / "sources.json").read_text())["coverage_start"])
    data_dir = db_path.resolve().parent
    data_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path, timeout=30)) as db:
        prepare_database(db)
        db.execute("PRAGMA foreign_keys=ON")
        if recent:
            # A feed is not a contiguous date window, so it never advances the resume checkpoint.
            print(f"Collecting the current {source} feed.", flush=True)
            run = Collection(db, data_dir, date.min, date.max, read)
            collector.recent(run)
            report(source, run)
            finish(db, data_dir)
            return run
        left_out = None
        if server and since is None and hasattr(collector, "SERVER_CATCH_UP"):
            left_out = server_start(db, source, until, collector.SERVER_CATCH_UP)
            read = limited(read, collector.MAX_REQUESTS, collector.MAX_SECONDS)
            if left_out:
                print(f"{source}: {left_out} is too far back for one night and was not collected. Collect it by hand "
                      "with --since and --until.", flush=True)
        last = db.execute("SELECT through_date FROM source_refresh_state WHERE source_id=?", (source,)).fetchone()
        checkpoint = date.fromisoformat(last[0]) if last else baseline
        start = since or (checkpoint if checkpoint <= until else baseline)
        if start > until:
            raise ValueError("--since must be on or before --until")
        print(f"Collecting {source} releases from {start} through {until}.", flush=True)
        run = Collection(db, data_dir, start, until, read, reconcile_since=baseline if since is None else None,
                         not_collected=left_out)
        collector.collect(run)
        report(source, run)
        # Advance only after a complete, contiguous run. An isolated backfill
        # or an interrupted request must not mark an unvisited window complete.
        next_uncollected = checkpoint + timedelta(days=1) if last else baseline
        if start <= next_uncollected and until >= checkpoint:
            reached = min(until, date.today(), run.complete_through or until)
            with db:
                db.execute("""INSERT INTO source_refresh_state VALUES (?, ?) ON CONFLICT(source_id)
                              DO UPDATE SET through_date=max(through_date, excluded.through_date)""",
                           (source, reached.isoformat()))
        # Collection is complete and checkpointed. A preparation or extraction failure is retried by the next run.
        finish(db, data_dir)
        return run


def server_start(db, source, until, longest):
    """Set where an unattended run of a collector with a SERVER_CATCH_UP starts: at the checkpoint, or without one at
    the newest publication day the archive holds, but never more than `longest` ago. Returns the days left out, or None.

    The start is saved as the checkpoint before anything is read. Listings come newest first, so after a run that broke
    off, the newest document held no longer says where the archive was complete."""
    known = (db.execute("SELECT through_date FROM source_refresh_state WHERE source_id=?", (source,)).fetchone()
             or db.execute("SELECT max(published_on) FROM document_metadata WHERE source_id=? AND published_on <= ?",
                           (source, until.isoformat())).fetchone())[0]
    reached = date.fromisoformat(known) if known else None
    earliest = until - longest
    start = min(max(reached or earliest, earliest), until)
    missed = reached + timedelta(days=1) if reached else start
    left_out = f"{missed} to {start - timedelta(days=1)}" if missed < start else None
    with db:
        db.execute("INSERT INTO source_refresh_state VALUES (?, ?) ON CONFLICT(source_id) "
                   "DO UPDATE SET through_date=excluded.through_date", (source, start.isoformat()))
    return left_out


def migrate(db_path):
    """Return the starting schema version, snapshots given metadata, and files in the registry."""
    with closing(sqlite3.connect(db_path, timeout=30)) as db:
        before = db.execute("PRAGMA user_version").fetchone()[0]
        snapshots = prepare_database(db)
        files = db.execute("SELECT count(*) FROM source_assets").fetchone()[0]
    return before, snapshots, files


def main():
    parser = argparse.ArgumentParser(
        prog="uv run python -m scripts.ingestion", description=__doc__,
        epilog="Examples: uv run python -m scripts.ingestion fed --since 2025-01-01 · "
               "uv run python -m scripts.ingestion eia_news --recent · uv run python -m scripts.ingestion --prepare-only")
    parser.add_argument("source", nargs="?", choices=SOURCES)
    parser.add_argument("--since", type=date.fromisoformat,
                        help="First publication date (default: resume, or start at the inventory coverage date)")
    parser.add_argument("--until", type=date.fromisoformat, help="Last publication date (default: today)")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--recent", action="store_true", help="Collect the items in the publisher's current feed")
    modes.add_argument("--migrate-metadata", action="store_true",
                       help="Upgrade the archive schema offline and exit. Collection also does this automatically.")
    modes.add_argument("--prepare-only", action="store_true",
                       help="Prepare downloaded files that lack a snapshot, without collecting. Runs locally.")
    modes.add_argument("--extract-tables", action="store_true",
                       help="Extract table rows on every PDF page without saved rows. Runs locally and can take hours.")
    parser.add_argument("--server", action="store_true",
                        help="Run as the server's unattended job: refuse a source whose licence, credit line or "
                             "public display flag is missing in sources.json, or whose public display is not allowed")
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3",
                        help="SQLite database. Supplementary files are saved alongside it.")
    args = parser.parse_args()
    if args.migrate_metadata or args.prepare_only or args.extract_tables:
        if args.source or args.since or args.until:
            parser.error("--migrate-metadata, --prepare-only and --extract-tables take no source or dates")
        if args.server:
            # These modes work on every source's files at once, so the per-source licence gate cannot apply.
            parser.error("--server applies to collecting one source; it does not gate "
                         "--migrate-metadata, --prepare-only or --extract-tables")
        if not args.db.is_file():
            parser.error(f"Database does not exist: {args.db}")
    if args.prepare_only or args.extract_tables:
        with closing(sqlite3.connect(args.db, timeout=30)) as db:
            prepare_database(db)
            (prepare if args.prepare_only else extract)(db, args.db.resolve().parent)
        return
    if args.migrate_metadata:
        before, snapshots, files = migrate(args.db)
        if before == SCHEMA_VERSION:
            print(f"Already at schema version {SCHEMA_VERSION}. {files} source files registered.")
        else:
            print(f"Upgraded schema version {before} → {SCHEMA_VERSION}. Snapshot metadata upgraded: {snapshots}. "
                  f"Source files registered: {files}.")
        return
    if not args.source:
        parser.error("Choose a source")
    if args.recent and (args.since or args.until):
        parser.error("--recent collects the current feed and takes no dates")
    until = args.until or date.today()
    if args.since and args.since > until:
        parser.error("--since must be on or before --until")
    try:
        refresh(args.source, args.since, until, args.db, recent=args.recent, server=args.server)
    except LicenceError as error:
        parser.exit(2, f"{error}\n")

