"""A trial of GDELT as the source for news attention: for seven nights, one request a night for oil, with at most two
spaced retries. It passes if at least six nights got a usable answer. It shows visitors nothing.

  plan    the request tonight would send, without sending it
  night   ask for tonight; does nothing if tonight was already asked or the seven nights are done
  report  what each night got, and the verdict after the seventh
"""

import argparse
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
import os
from pathlib import Path
from time import monotonic, sleep

from . import gdelt

NIGHTS = 7
NIGHTS_TO_PASS = 6
ATTEMPTS = 3  # the night's request and at most two retries
RETRY_SECONDS = 20 * 60


def now():
    return datetime.now(timezone.utc)


def window(night):
    """The 14 days before the night, which always hold the last complete week."""
    return night - timedelta(days=14), night - timedelta(days=1)


def last_complete_week(night):
    """The seven days, Monday to Sunday in UTC, of the last week that had ended by the night."""
    monday = night - timedelta(days=night.weekday() + 7)
    return [monday + timedelta(days=day) for day in range(7)]


def judge(status, reply, night):
    """The outcome of an answer, its reason when it is not usable, and its daily counts. Usable means what the meter
    would need: figures for every day of the last complete week."""
    if status == 429:
        return "refused", "too many requests", {}
    if status != 200:
        return "failed", f"HTTP status {status}", {}
    try:
        counts = gdelt.daily_counts(reply)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        return "failed", f"unreadable answer ({type(error).__name__}: {error})", {}
    if not counts:
        return "empty", "no figures at all", {}
    absent = [day.isoformat() for day in last_complete_week(night) if day not in counts]
    if absent:
        return "partial", f"no figures for {', '.join(absent)}", counts
    return "usable", None, counts


def attempt(night):
    """Ask once and describe what came back."""
    url = gdelt.request_url(gdelt.OIL, *window(night))
    asked_at, started = now(), monotonic()
    try:
        status, reply = gdelt.ask(url)
    except (OSError, HTTPException) as error:  # no connection, or no complete answer in time
        status, reply = None, ""
        outcome, reason, counts = "failed", f"no answer ({type(error).__name__}: {error})", {}
    else:
        outcome, reason, counts = judge(status, reply, night)
    return {"night": night.isoformat(), "asked_at": asked_at.isoformat(timespec="seconds"),
            "seconds": round(monotonic() - started, 1), "request": url, "status": status,
            "outcome": outcome, "reason": reason, "days": {day.isoformat(): counts[day] for day in sorted(counts)},
            "reply": reply}


def saved_nights(log):
    """The records so far, by night, in the order they were asked. A line cut off while it was written is skipped.
    A request's answer takes the place of the line written before it was sent; that line stays when no answer came, as
    the request may have gone out."""
    nights = {}
    for line in log.read_text().splitlines() if log.exists() else []:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        records = nights.setdefault(record["night"], [])
        if "attempt" in record and records and records[-1].get("attempt") == record["attempt"]:
            records[-1] = record
        else:
            records.append(record)
    return nights


def _save(log, record):
    with log.open("a") as file:  # on a line of its own even after one that was cut off
        file.write("\n" + json.dumps(record))
        file.flush()
        os.fsync(file.fileno())


def run_night(log):
    """Ask for tonight, up to the first usable answer. A night cut short goes on with the requests it has left."""
    night = now().date()
    nights = saved_nights(log)
    asked = nights.get(night.isoformat(), [])
    if len(asked) >= ATTEMPTS or (asked and asked[-1]["outcome"] == "usable"):
        print(f"{night} was already asked.")
        return
    if not asked and len(nights) >= NIGHTS:
        print(f"The trial's {NIGHTS} nights are done.")
        return
    for number in range(len(asked), ATTEMPTS):
        if number:
            sleep(RETRY_SECONDS)
        # Counted before it is sent, so a run killed while waiting for the answer cannot ask more than three times.
        _save(log, {"night": night.isoformat(), "attempt": number + 1, "asked_at": now().isoformat(timespec="seconds"),
                    "seconds": None, "request": gdelt.request_url(gdelt.OIL, *window(night)), "status": None,
                    "outcome": "interrupted", "reason": "no answer was recorded; the request may have gone out",
                    "days": {}, "reply": ""})
        record = {**attempt(night), "attempt": number + 1}
        _save(log, record)
        print(f"{night} request {number + 1}: {record['outcome']} ({record['reason'] or 'complete'})")
        if record["outcome"] == "usable":
            break


def print_plan():
    night = now().date()
    print(f"Tonight ({night}): at most {ATTEMPTS} requests, {RETRY_SECONDS // 60} minutes apart, stopping at the first "
          f"usable answer. Free.\n{gdelt.request_url(gdelt.OIL, *window(night))}")


def print_report(log):
    nights = saved_nights(log)
    for night, records in nights.items():
        last = records[-1]
        requests = "1 request" if len(records) == 1 else f"{len(records)} requests"
        took = "had no answer" if last["seconds"] is None else f"took {last['seconds']} s"
        print(f"{night}  {last['outcome']}  {requests}, the last {took}"
              + (f": {last['reason']}" if last["reason"] else ""))
    usable = sum(records[-1]["outcome"] == "usable" for records in nights.values())
    if len(nights) < NIGHTS:
        print(f"{len(nights)} of {NIGHTS} nights so far, {usable} usable.")
    else:
        print(f"{'PASS' if usable >= NIGHTS_TO_PASS else 'FAIL'}: {usable} of {NIGHTS} nights got a usable answer "
              f"({NIGHTS_TO_PASS} needed).")
    print_repeats(nights)


def print_repeats(nights):
    """Whether a past day's figures are the same when a later night asks for it again."""
    answers = {}
    for records in nights.values():
        for day, counts in records[-1]["days"].items():
            answers.setdefault(day, []).append(counts)
    repeated = [counts for counts in answers.values() if len(counts) > 1]
    changed = sum(any(other != counts[0] for other in counts) for counts in repeated)
    print(f"{len(repeated)} days were answered on more than one night, {changed} of them with different figures.")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m scripts.news_attention", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["plan", "night", "report"])
    parser.add_argument("--log", type=Path, required=True, help="the trial's record: a JSON line before each request, and one with its answer")
    args = parser.parse_args(argv)
    if args.command == "plan":
        print_plan()
    elif args.command == "night":
        run_night(args.log)
    else:
        print_report(args.log)
