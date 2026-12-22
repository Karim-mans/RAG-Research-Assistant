"""Reading GDELT's daily files into the weekly news history, for the nightly step and the backfill.

A day's file is downloaded to a temporary file beside the history (on the data disk, not in memory), counted as it
streams and deleted at once, so at most one file is ever on disk. Requests are spaced at least SPACING seconds apart,
as GDELT asks, counted from the start of one request to the next. A file that cannot be read is saved as such with its reason, and read again later.
"""

from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import tempfile
import time

from . import daily_files, history

SPACING = 5  # seconds between requests (GDELT asks for at most one every five seconds)
NIGHTLY_FILES = 10  # the most a night reads
RETRY_WEEKS = 4  # how far back a night reads days again
FILE_DELAY = timedelta(days=2)  # a day's file appears the next morning at about 07:00 UTC, after the 03:30 run


def fetch(day, path):
    """Download one day's file from GDELT."""
    return daily_files.download(daily_files.day_address(day), path)


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def last_complete_sunday(today):
    """The Sunday ending the last week whose seven files are out by the night of `today`."""
    return history.last_sunday(today - FILE_DELAY)


def nightly_days(data, today):
    """The days a night reads: those of the last complete week not yet read to their end, then those of the three
    weeks before, newest week first, NIGHTLY_FILES at most."""
    sunday = last_complete_sunday(today)
    wanted = []
    for back in range(RETRY_WEEKS):
        monday = sunday - timedelta(days=6, weeks=back)
        wanted += [day for day in (monday + timedelta(days=n) for n in range(7)) if history.needs_reading(data, day)]
    return wanted[:NIGHTLY_FILES]


def read_days(data, days, folder, *, fetch=fetch, sleep=time.sleep, backfilled=False, after_each=None):
    """Read each day's file and save its counts, or why it could not be read. Returns {day: error} for the days that
    failed. after_each(day) runs once a day is saved, so a long backfill can keep what it has."""
    for leftover in Path(folder).glob(".gdelt-*.zip"):  # from a run that was killed while reading
        leftover.unlink(missing_ok=True)
    failed, started = {}, None
    for day in days:
        if started is not None:  # the next request starts at least SPACING seconds after the last one did
            sleep(max(0.0, SPACING - (time.monotonic() - started)))
        started = time.monotonic()
        descriptor, name = tempfile.mkstemp(dir=folder, prefix=".gdelt-", suffix=".zip")
        os.close(descriptor)
        path = Path(name)
        try:
            fetch(day, path)
            counts = daily_files.count_day(path)
        except Exception as error:  # whatever one file does, the others are read
            failed[day] = f"{type(error).__name__}: {error}"[:200]
            counts = {"read_to_end": False, "error": failed[day]}
        finally:
            path.unlink(missing_ok=True)
        history.record_day(data, day, counts, at=now(), backfilled=backfilled)
        if after_each:
            after_each(day)
    return failed


def nightly(file, archive, today, *, fetch=fetch, sleep=time.sleep):
    """One night: read the days still needed, work out the weeks again and save. Returns the step's detail."""
    file = Path(file)
    data = history.load(file)
    days = nightly_days(data, today)
    file.parent.mkdir(parents=True, exist_ok=True)
    failed = read_days(data, days, file.parent, fetch=fetch, sleep=sleep)
    data["checked_at"] = now()  # when the files were last looked for, which the meter's page shows
    history.save(file, data)  # what was read is kept, whatever happens next
    sunday = last_complete_sunday(today)
    history.build_weeks(data, history.read_prices(archive), sunday, now=now())
    history.save(file, data)
    monday = (sunday - timedelta(days=6)).isoformat()
    detail = {"read": len(days) - len(failed), "week": monday,
              "weeks": {topic: summary(weeks.get(monday)) for topic, weeks in history.current(data)["weeks"].items()}}
    if failed:
        detail["notice"] = ("News attention: files not read, so their weeks stay missing and later nights try again: "
                            + "; ".join(f"{day} ({error})" for day, error in failed.items()) + ".")
    return detail


def summary(versions):
    if not versions:
        return None
    week = versions[-1]
    return {"attention": week["attention"], "movement": week["movement"] and week["movement"]["percent"],
            "complete": week["complete"]}
