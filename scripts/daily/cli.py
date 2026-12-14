"""Run the day's ingestion: back up, collect the daily sources, rebuild the indexes and serve the new public index.

Paid: embeds new or changed passages and summarizes new EIA news documents (OpenAI). Karim's standing OK for unattended
paid calls covers this run on the server only; run it locally only on a copy, with his OK. The result is saved in
data/daily-runs/<version>.json. While the Mac has the archive checked out (scripts.mac_refresh) the run waits and
records the wait. Exits with status 1 if a step failed (the previous index keeps serving), 2 if another run holds
the archive or a setting is missing, 3 if the run stopped at its spend cap (the previous index keeps serving), 4 if a
check-out is stale (older than a day; reported, never broken).

Set INGESTION_DAILY_CAP_USD to ingestion's daily spend cap in dollars (Karim set $0.20 on 2026-12-14). It has no
default, so the run cannot spend without a limit; earlier runs the same day count against it.
"""

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv

from scripts.ingestion.storage import ROOT

from .checkout import Busy
from .run import DAILY_SOURCES, Paths, Steps, run
from .spend import parse_cap

CAP_SETTING = "INGESTION_DAILY_CAP_USD"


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
    try:
        cap = parse_cap(os.getenv(CAP_SETTING, "not set"))
    except ValueError as error:
        parser.error(f"Set {CAP_SETTING} to ingestion's daily spend cap in dollars, above zero; it is {error}.")
    if not os.getenv("OPENAI_API_KEY"):
        parser.error("Set OPENAI_API_KEY: the run embeds new passages and summarizes new EIA news documents.")
    try:
        record = run(Steps(Paths(args.db, args.chroma_dir, args.bundle_root), sources=tuple(args.sources),
                           spend_cap=cap))
    except Busy as error:
        parser.exit(2, f"{error}\n")
    if record["status"] == "blocked":
        parser.exit(4, f"Daily run {record['version']} did not start: {record['error']}\n")
    stopped = next((step for step in record["steps"] if step["outcome"] in ("failed", "capped")), None)
    if record["status"] == "capped":
        parser.exit(3, f"Daily run {record['version']} stopped at {stopped['step']}: {stopped['error']} "
                       "The previous index is still served.\n")
    if record["status"] == "failed":
        parser.exit(1, f"Daily run {record['version']} failed at {stopped['step']}: {stopped['error']}. "
                       "The previous index is still served.\n")
    print(f"Daily run {record['version']} succeeded; serving it.")
