"""Fill the weekly news history from GDELT's past daily files, on the Mac.

By default a free dry run: it reads only GDELT's list of files and says how many files the days need, their size,
which days have no file, and about how long and how much disk it would take. Downloading needs --download, a hard
--max-gb limit (it stops before the file that would pass it) and the history --file. It resumes: days already read
to their end are skipped. The weeks it fills are marked as backfilled. Prices come from --db, opened read-only;
without it the weeks have no price movement until the nightly step works them out again on the server.

Ask Karim before downloading anything beyond what he approved.
"""

import argparse
from datetime import date, timedelta
from pathlib import Path
import time

from . import collect, daily_files, history

# Measured on the Mac on 2026-12-21: 14 files (362 MB) downloaded and counted in 315 s. A day earlier one 31 MB file
# downloaded in 5.4 s, so the connection varies; this errs on the slow side.
SECONDS_PER_MB = 0.9


def spans(days):
    """Consecutive days as "first to last (n days)"."""
    runs = []
    for day in sorted(days):
        if runs and day == runs[-1][1] + timedelta(days=1):
            runs[-1][1] = day
        else:
            runs.append([day, day])
    return ", ".join(f"{first} to {last} ({(last - first).days + 1} days)" if first != last else f"{first}"
                     for first, last in runs)


def plan(files, first, last, data):
    """The days to read, in order, with their sizes; the days with no file; and how many are already saved."""
    days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    to_read = [(day, files[day]) for day in days if day in files and history.needs_reading(data, day)]
    absent = [day for day in days if day not in files]
    saved = sum(not history.needs_reading(data, day) for day in days)
    return to_read, absent, saved


def describe(to_read, absent, saved):
    total = sum(size for _, size in to_read)
    largest = max((size for _, size in to_read), default=0)
    seconds = sum(max(collect.SPACING, size / 1e6 * SECONDS_PER_MB) for _, size in to_read)
    lines = [f"{len(to_read)} files to read, {total / 1e9:.2f} GB, the largest {largest / 1e6:.1f} MB.",
             f"Already read: {saved} days."]
    if absent:
        lines.append(f"Not in GDELT's list, so their weeks will be missing: {spans(absent)}.")
    duration = f"{seconds / 3600:.1f} hours" if seconds >= 3600 else f"{seconds / 60:.0f} minutes"
    lines.append(f"About {duration}. Disk: one file at a time, so at most {largest / 1e6:.1f} MB, "
                 "plus the history (well under 1 MB).")
    return "\n".join(lines)


def within_limit(to_read, max_bytes):
    """The days whose files fit under the limit together, stopping before the first that would pass it."""
    kept, total = [], 0
    for day, size in to_read:
        if total + size > max_bytes:
            break
        kept.append(day)
        total += size
    return kept


def last_sunday(day):
    return day - timedelta(days=(day.weekday() - 6) % 7)


def main(argv=None, *, read_listing=daily_files.listing_text, fetch=collect.fetch, sleep=time.sleep):
    parser = argparse.ArgumentParser(prog="python -m scripts.news_attention backfill", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="first", type=date.fromisoformat, required=True, help="First day, YYYY-MM-DD")
    parser.add_argument("--to", dest="last", type=date.fromisoformat, required=True, help="Last day, YYYY-MM-DD")
    parser.add_argument("--file", type=Path, help="The history (news-attention.json); needed to download")
    parser.add_argument("--db", type=Path, help="The archive, read-only, for Brent and Henry Hub prices")
    parser.add_argument("--download", action="store_true", help="Download and count the files (not a dry run)")
    parser.add_argument("--max-gb", type=float, help="Stop before the downloads would pass this many GB")
    args = parser.parse_args(argv)
    if args.last < args.first:
        parser.error("--to is before --from")
    if args.download and (args.max_gb is None or args.file is None):
        parser.error("--download needs --max-gb and --file")
    data = history.load(args.file) if args.file else history.empty()
    files = daily_files.listing(read_listing())
    to_read, absent, saved = plan(files, args.first, args.last, data)
    print(f"GDELT's daily files from {args.first} to {args.last}:")
    print(describe(to_read, absent, saved))
    if not args.download:
        print("Nothing was downloaded (a dry run). Add --download --max-gb N --file PATH to read them.")
        return 0
    days = within_limit(to_read, args.max_gb * 1e9)
    for day in absent:
        history.record_day(data, day, {"read_to_end": False, "error": "not in GDELT's list of files"},
                           at=collect.now(), backfilled=True)
    args.file.parent.mkdir(parents=True, exist_ok=True)
    failed = collect.read_days(data, days, args.file.parent, fetch=fetch, sleep=sleep, backfilled=True,
                               after_each=lambda day: (print(f"{day} read.", flush=True), history.save(args.file, data)))
    prices = history.read_prices(args.db) if args.db else {topic: {} for topic in history.TOPICS}
    history.build_weeks(data, prices, last_sunday(args.last), now=collect.now())
    history.save(args.file, data)
    print(f"Read {len(days) - len(failed)} files into {args.file}.")
    for day, error in failed.items():
        print(f"Not read, tried again by the next backfill: {day} ({error})")
    if len(days) < len(to_read):
        print(f"Stopped before {to_read[len(days)][0]}: its file would pass --max-gb {args.max_gb:g}.")
    return 0
