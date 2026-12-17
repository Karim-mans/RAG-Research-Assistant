"""Rebuild the forecast values table from the archive's STEO workbooks: uv run python -m scripts.forecasts.

Reads only the archive, makes no paid calls and replaces every row of forecast_values. The archive must already
be at the current schema (the ingestion command migrates it; back it up first). With --files DIR it then writes the
forecast data files into DIR, a new folder (format in docs/forecast-files.md); --check DIR checks such a folder,
for example the frontend's fixture files, and changes nothing.
"""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys

from scripts.ingestion.storage import ROOT, SCHEMA_VERSION, schema_version

from .file_format import check_files
from .files import write_files
from .steo import build_forecast_values


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3", help="archive to rebuild in")
    parser.add_argument("--files", type=Path, help="also write the forecast data files into this new folder")
    parser.add_argument("--built-at", help="build time the index states (default: now, UTC)")
    parser.add_argument("--check", type=Path, help="only check a folder of forecast data files")
    args = parser.parse_args(argv)
    if args.check:
        if problems := check_files(args.check):
            sys.exit("\n".join(problems))
        print(f"{args.check}: the forecast data files pass their check")
        return
    if not args.db.is_file():
        sys.exit(f"No archive at {args.db}")
    with closing(sqlite3.connect(args.db)) as db:
        if schema_version(db) != SCHEMA_VERSION:
            sys.exit(f"{args.db} is at schema {schema_version(db)}, not {SCHEMA_VERSION}: migrate it first")
        report = build_forecast_values(db)
        if args.files:
            built_at = args.built_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            write_files(db, args.files, built_at=built_at)
    editions = report["editions"] or ["-"]
    print(f"{report['rows']} values from {len(report['editions'])} editions ({editions[0]} to {editions[-1]})")
    for edition, code in report["missing"]:
        print(f"Missing: {code} in the {edition} edition")
    if args.files:
        print(f"Forecast data files written to {args.files}")


if __name__ == "__main__":
    main()
