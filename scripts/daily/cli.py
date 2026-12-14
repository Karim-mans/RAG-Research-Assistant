"""Run the day's ingestion: back up, collect the daily sources, rebuild the indexes and serve the new public index.

Paid: embeds new or changed passages and summarizes new EIA news documents (OpenAI). Karim's standing OK for unattended
paid calls covers this run on the server only; run it locally only on a copy, with his OK. The result is saved in
data/daily-runs/<version>.json. While the Mac has the archive checked out (scripts.mac_refresh) the run waits and
records the wait. Exits with status 1 if a step failed (the previous index keeps serving), 2 if another run holds
the archive, 3 if a check-out is stale (older than a day; reported, never broken).
"""

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv

from scripts.ingestion.storage import ROOT

from .checkout import Busy
from .run import DAILY_SOURCES, Paths, Steps, run


def main(argv=None):
    parser = argparse.ArgumentParser(prog="uv run python -m scripts.daily", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bundle-root", type=Path, required=True,
                        help="Folder the app serves its index from (bundles/, current, previous)")
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3", help="The archive")
    parser.add_argument("--chroma-dir", type=Path, default=ROOT / "data/chroma")
    parser.add_argument("--sources", nargs="+", choices=DAILY_SOURCES, default=DAILY_SOURCES,
                        help="Daily sources to collect (default: all of them)")
    args = parser.parse_args(argv)
    if not args.db.is_file():
        parser.error(f"Archive does not exist: {args.db}")
    load_dotenv(ROOT / ".env")
    if not os.getenv("OPENAI_API_KEY"):
        parser.error("Set OPENAI_API_KEY: the run embeds new passages and summarizes new EIA news documents.")
    try:
        record = run(Steps(Paths(args.db, args.chroma_dir, args.bundle_root), sources=tuple(args.sources)))
    except Busy as error:
        parser.exit(2, f"{error}\n")
    if record["status"] == "blocked":
        parser.exit(3, f"Daily run {record['version']} did not start: {record['error']}\n")
    failed = next((step for step in record["steps"] if step["outcome"] == "failed"), None)
    if failed:
        parser.exit(1, f"Daily run {record['version']} failed at {failed['step']}: {failed['error']}. "
                       "The previous index is still served.\n")
    print(f"Daily run {record['version']} succeeded; serving it.")
