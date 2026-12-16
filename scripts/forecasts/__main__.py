"""Rebuild the forecast values table from the archive's STEO workbooks: uv run python -m scripts.forecasts.

Reads only the archive, makes no paid calls and replaces every row of forecast_values. The archive must already
be at the current schema (the ingestion command migrates it; back it up first).
"""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from scripts.ingestion.storage import ROOT, SCHEMA_VERSION, schema_version

from .steo import build_forecast_values


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3", help="archive to rebuild in")
    args = parser.parse_args(argv)
    if not args.db.is_file():
        sys.exit(f"No archive at {args.db}")
    with closing(sqlite3.connect(args.db)) as db:
        if schema_version(db) != SCHEMA_VERSION:
            sys.exit(f"{args.db} is at schema {schema_version(db)}, not {SCHEMA_VERSION}: migrate it first")
        report = build_forecast_values(db)
    print(f"{report['rows']} values from {len(report['editions'])} editions "
          f"({report['editions'][0] if report['editions'] else '-'} to "
          f"{report['editions'][-1] if report['editions'] else '-'})")
    for edition, code in report["missing"]:
        print(f"Missing: {code} in the {edition} edition")


if __name__ == "__main__":
    main()
