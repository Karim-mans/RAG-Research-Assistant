"""Refresh one publisher for an inclusive publication-date window."""

import argparse
from contextlib import closing
from datetime import date, timedelta
from importlib import import_module
import json
from pathlib import Path
import sqlite3
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import ingest_eia, ingest_ons_cpi
from scripts.ingestion.common import Collection, endpoints
from scripts.ingestion.storage import ROOT, prepare_database


SOURCES = ("eia_news", "eia_steo", "ons", "boe", "fed", "ofgem", "bls", "clew")


def refresh(source, since, until, db_path):
    if source not in SOURCES:
        raise ValueError(f"Unknown source: {source}")
    baseline = date.fromisoformat(json.loads((ROOT / "sources.json").read_text())["coverage_start"])
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path, timeout=30)) as db:
        prepare_database(db)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("""CREATE TABLE IF NOT EXISTS source_refresh_state (
                      source_id TEXT PRIMARY KEY, through_date TEXT NOT NULL)""")
        last = db.execute("SELECT through_date FROM source_refresh_state WHERE source_id=?", (source,)).fetchone()
        checkpoint = date.fromisoformat(last[0]) if last else baseline
        start = since or (checkpoint if checkpoint <= until else baseline)
        if start > until:
            raise ValueError("--since must be on or before --until")
        print(f"Collecting {source} releases from {start} through {until}.", flush=True)
        if source == "eia_news":
            archive = endpoints(source)["Backfill"]
            entries = (entry for year in range(start.year, until.year + 1)
                       for entry in ingest_eia.archive_articles(archive, year) if start <= entry[0] <= until)
            ingest_eia.ingest(entries, db_path)
        elif source == "ons":
            releases, editions, added, checked, differences = ingest_ons_cpi.collect(db, start, until)
            print(f"ons: {releases} releases, {editions} editions, {added} new snapshots. "
                  f"{checked - len(differences)}/{checked} rates match.")
            for difference in differences:
                print(*difference)
        else:
            module = "steo" if source == "eia_steo" else source
            run = Collection(db, db_path.parent, start, until)
            import_module("scripts.ingestion." + module).collect(run)
            print(f"{source}: {run.processed} records checked, {run.added} new, {run.files} source files verified.")
        # Advance only after a complete, contiguous run. An isolated backfill
        # or an interrupted request must not mark an unvisited window complete.
        next_uncollected = checkpoint + timedelta(days=1) if last else baseline
        if start <= next_uncollected and until >= checkpoint:
            with db:
                db.execute("""INSERT INTO source_refresh_state VALUES (?, ?) ON CONFLICT(source_id)
                              DO UPDATE SET through_date=max(through_date, excluded.through_date)""",
                           (source, min(until, date.today()).isoformat()))


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog="Example: python -m scripts.ingest fed --since 2025-01-01")
    parser.add_argument("source", choices=SOURCES)
    parser.add_argument("--since", type=date.fromisoformat,
                        help="First publication date (default: resume, or start at the inventory coverage date)")
    parser.add_argument("--until", type=date.fromisoformat, default=date.today(), help="Last publication date (default: today)")
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3",
                        help="SQLite database. Supplementary files are saved alongside it.")
    args = parser.parse_args()
    if args.since and args.since > args.until:
        parser.error("--since must be on or before --until")
    refresh(args.source, args.since, args.until, args.db)


if __name__ == "__main__":
    main()
