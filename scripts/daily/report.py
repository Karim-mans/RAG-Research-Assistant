"""After each daily run: send an alert email if it did not succeed, and record it for the dashboard.

Any status other than succeeded alerts, read from the run's record rather than the exit status: failed, capped,
busy (another run held the archive, so this one did not happen), interrupted (it crashed or was stopped partway) and any status added later, such as blocked. The email names the step that stopped the run, the reason
and when the run started.

A sender is anything with send(subject, body). On the server the run sits in a container that cannot reach AWS, so it
writes the alert to a file (AlertFile) and the server's script emails it through the site's alert topic
(deploy/aws/server/daily.sh); elsewhere AlertChannelNotSetUp writes it to standard error. `cli.py` picks one.

Every run, successful or not, is written to the dashboard's event store (spec 5) as a row of its own table,
ingestion_runs, beside the question events and never in them; the archive is not touched. A run still going has a row
with no end, rewritten as each step starts: all that is left of it if it is killed, which leaves this module no chance to alert (daily.sh emails that). Neither the alert nor the
row can change the run's outcome: a failure of either is reported on standard error and the other still happens.
"""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from typing import Protocol

from scripts.daily.measure import MEASUREMENTS

SCHEMA = """
CREATE TABLE IF NOT EXISTS ingestion_runs (
    id INTEGER PRIMARY KEY,
    version TEXT,                 -- the run's name, and its bundle's; None for a run that never started (busy)
    day TEXT,
    started_at TEXT,
    ended_at TEXT,
    status TEXT NOT NULL,         -- succeeded, failed, capped, busy, or a later status such as blocked
    step TEXT,                    -- the step that stopped the run; None if it succeeded
    reason TEXT,
    documents_added INTEGER,      -- new documents over every source
    passages_embedded INTEGER,    -- None unless the embed step ran
    spend_usd REAL,
    added TEXT,                   -- JSON: per source, documents added and checked, files
    measurements TEXT,            -- JSON: the machine's memory, and what each step took (measure.py)
    coverage TEXT                 -- JSON: per publisher, latest release and collection date (succeeded runs only)
)
"""
JSON_COLUMNS = ("added", "measurements", "coverage")


class Sender(Protocol):
    def send(self, subject: str, body: str) -> None: ...


class AlertChannelNotSetUp:
    """Off the server: the alert goes to standard error, which the scheduler logs."""

    def send(self, subject, body):
        print(f"ALERT (no email channel here): {subject}\n{body}", file=sys.stderr, flush=True)


class AlertFile:
    """The alert written to a file, subject on the first line, for deploy/aws/server/daily.sh to email."""

    def __init__(self, path):
        self.path = Path(path)

    def send(self, subject, body):
        self.path.write_text(f"{subject}\n{body}\n")


def stopped(record):
    """The step that stopped the run and why, or (None, None) for a run that ended with every step ok."""
    for step in record.get("steps", []):
        if step.get("outcome") not in ("ok", "not run"):
            return step["step"], step.get("error") or step["outcome"]
    if record["status"] == "succeeded":
        return None, None
    return None, record.get("error") or record["status"]


def notices(record):
    """What a source, a step or the run as it ended wants seen though nothing failed, such as a page that could not be
    read again or an unusually large addition (`growth.py`)."""
    details = [*(record.get("added") or {}).values(), *(step.get("detail") for step in record.get("steps", [])), record]
    return [detail["notice"] for detail in details if isinstance(detail, dict) and detail.get("notice")]


def alert(record):
    """The email for a run, as (subject, body), or None for a run that succeeded with nothing to notice."""
    noticed = notices(record)
    if record["status"] == "succeeded" and not noticed:
        return None
    step, reason = stopped(record)
    at = " with a notice" if record["status"] == "succeeded" else f" at {step}" if step else ""
    subject = f"Daily ingestion {record['status']}{at} ({record.get('day')})"
    spend = record.get("spend") or {}
    lines = [f"Run: {record.get('version') or 'not started'}",
             f"Status: {record['status']}",
             f"Step: {step or 'none'}",
             f"Reason: {reason or 'none'}",
             *(f"Notice: {notice}" for notice in noticed),
             f"Started: {record.get('started_at')}",
             f"Ended: {record.get('ended_at')}"]
    if "dollars" in spend:
        lines.append(f"Spent: ${spend['dollars']:.4f} (earlier today ${spend.get('spent_earlier_today', 0):.4f}, "
                     f"cap ${spend.get('cap', 0):.2f})")
    # A partial step does not end the run, so a later one can have failed as well.
    lines += [f"Also {entry['outcome']} at {entry['step']}: {entry.get('error')}" for entry in record.get("steps", [])
              if entry.get("outcome") not in ("ok", "not run") and entry["step"] != step]
    if record["status"] == "succeeded":
        lines.append("The new index is served.")
    elif record["status"] == "partial":
        lines.append("The new index is served; a part named above that was not updated is retried by the next run.")
    else:
        lines.append("The previous index is still served.")
    return subject, "\n".join(lines)


def measurements(record):
    """What each step took, without the rest of its entry."""
    return {"machine": record.get("machine"),
            "steps": [{key: entry[key] for key in ("step", "outcome", *MEASUREMENTS) if key in entry} for entry in record.get("steps", [])]}


def row(record):
    step, reason = stopped(record)
    added = record.get("added") or {}
    embedded = next((s["detail"]["embedded"] for s in record.get("steps", [])
                     if s["step"] == "embed" and s.get("outcome") == "ok"), None)
    return {"version": record.get("version"), "day": record.get("day"), "started_at": record.get("started_at"),
            "ended_at": record.get("ended_at"), "status": record["status"], "step": step, "reason": reason,
            "documents_added": sum(source.get("documents", 0) for source in added.values()),
            "passages_embedded": embedded, "spend_usd": (record.get("spend") or {}).get("dollars"),
            "added": json.dumps(added), "measurements": json.dumps(measurements(record)),
            "coverage": json.dumps(record.get("coverage"))}


class IngestionRuns:
    """The dashboard's table of ingestion runs, in the event store's SQLite file."""

    def __init__(self, path):
        self.path = Path(path)

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.execute(SCHEMA)
        if "measurements" not in [column[1] for column in db.execute("PRAGMA table_info(ingestion_runs)")]:
            db.execute("ALTER TABLE ingestion_runs ADD COLUMN measurements TEXT")  # a store from before them
        return closing(db)

    def add(self, record):
        """Add the run's row, in place of the one kept while it was still going (the one with no end)."""
        values = row(record)
        with self._connect() as db, db:
            db.execute("DELETE FROM ingestion_runs WHERE version = ? AND ended_at IS NULL", (record.get("version"),))
            db.execute(f"INSERT INTO ingestion_runs ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                       tuple(values.values()))

    def runs(self):
        """Every run, oldest first, with the JSON columns read back."""
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            rows = [dict(r) for r in db.execute("SELECT * FROM ingestion_runs ORDER BY id")]
        for r in rows:
            for column in JSON_COLUMNS:
                r[column] = json.loads(r[column]) if r[column] is not None else None
        return rows


def report(record, sender: Sender, event_store):
    """Record the run for the dashboard and, unless it succeeded, send one alert. Never raises."""
    try:
        IngestionRuns(event_store).add(record)
    except Exception as error:
        print(f"Could not record the daily run for the dashboard: {type(error).__name__}: {error}", file=sys.stderr)
    try:
        message = alert(record)
        if message is not None:
            sender.send(*message)
    except Exception as error:
        print(f"Could not send the daily run's alert: {type(error).__name__}: {error}", file=sys.stderr)
