"""The visitor's daily limit (spec 4): each anonymised visitor (api/visitors.py) asks at most DAILY_QUESTIONS a day.

A day is a UTC day, as on the dashboard. The count is kept in the event store's file, so it outlives a restart: one
row per visitor and day holding only the number asked, and rows of earlier days are dropped as the next is counted.
A question is counted when it is accepted, before its run starts, so questions running at once cannot slip past it.

A count that cannot be read or written lets the question through and logs the error's type: like a failed event
write, it never fails the visitor's question (the global spend cap, guardrails 06, is meant to bound the day).
"""

from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
import logging
import sqlite3

logger = logging.getLogger(__name__)

DAILY_QUESTIONS = 20  # decided for the public site (deployed-product decisions, Q11)

SCHEMA = """
CREATE TABLE IF NOT EXISTS visitor_days (
    visitor TEXT NOT NULL,        -- the anonymised visitor ID
    day TEXT NOT NULL,            -- the UTC day, YYYY-MM-DD
    questions INTEGER NOT NULL,
    PRIMARY KEY (visitor, day)
)
"""


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


class DailyLimit:
    def __init__(self, path: Path, per_day: int = DAILY_QUESTIONS, today=utc_today):
        self.path, self.per_day, self.today = Path(path), per_day, today
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(SCHEMA)

    def _connect(self):
        # A connection per call, as in the event store: requests arrive on several threads.
        return closing(sqlite3.connect(self.path, timeout=10))

    def take(self, visitor: str) -> str | None:
        """Count one question for the visitor today: the day it was counted on, or None when today's are used up."""
        day = self.today().isoformat()
        try:
            with self._connect() as db, db:
                db.execute("DELETE FROM visitor_days WHERE day < ?", (day,))
                # One statement, so two questions arriving together cannot both take the last one.
                taken = db.execute("INSERT INTO visitor_days (visitor, day, questions) VALUES (?, ?, 1) "
                                   "ON CONFLICT (visitor, day) DO UPDATE SET questions = questions + 1 "
                                   "WHERE questions < ?", (visitor, day, self.per_day)).rowcount
        except sqlite3.Error as error:
            logger.error("Could not count a question against the daily limit: %s", type(error).__name__)
            return day
        return day if taken else None

    def give_back(self, visitor: str, day: str) -> None:
        """Return a question counted on `day` that never ran (the site was busy, or the feedback was already given)."""
        try:
            with self._connect() as db, db:
                db.execute("UPDATE visitor_days SET questions = questions - 1 WHERE visitor = ? AND day = ? "
                           "AND questions > 0", (visitor, day))
        except sqlite3.Error as error:
            logger.error("Could not give back a question to the daily limit: %s", type(error).__name__)
