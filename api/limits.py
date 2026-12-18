"""The visitor's daily limit (spec 4): each anonymised visitor (api/visitors.py) asks at most DAILY_QUESTIONS a day.
The MCP server's callers (api/mcp.py) have their own daily limit, counted in a table of its own (MCP_CALLS), and a
limit per minute (MinuteLimit).

A day is a UTC day, as on the dashboard. The count is kept in the event store's file, so it outlives a restart: one
row per visitor and day holding only the number asked, and rows of earlier days are dropped as the next is counted.
A question is counted when it is accepted, before its run starts, so questions running at once cannot slip past it.

A count that cannot be read or written lets the question through and logs the error's type: like a failed event
write, it never fails the visitor's question (the global spend cap, guardrails 06, is meant to bound the day).
"""

from collections import defaultdict, deque
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
import logging
import math
import sqlite3
import threading
import time

logger = logging.getLogger(__name__)

DAILY_QUESTIONS = 20  # decided for the public site (deployed-product decisions, Q11)
# Requests to investigate a forecast change, from one visitor in any minute. Each reads the archive before the daily
# limit applies (a saved explanation or an unknown change uses no question), so this bounds that reading.
INVESTIGATIONS_PER_MINUTE = 6
# Looks for a saved explanation, which the Explorer makes for every point a visitor selects and the Latest changes
# cards when they open. Counted apart, so browsing never uses up the requests above.
LOOKUPS_PER_MINUTE = 60

# One table per limit: the site's questions, and the MCP server's calls (api/mcp.py), which are counted apart.
QUESTIONS, MCP_CALLS = "visitor_days", "mcp_caller_days"
SCHEMA = """
CREATE TABLE IF NOT EXISTS {table} (
    visitor TEXT NOT NULL,        -- the anonymised visitor ID
    day TEXT NOT NULL,            -- the UTC day, YYYY-MM-DD
    questions INTEGER NOT NULL,   -- questions asked, or MCP calls made
    PRIMARY KEY (visitor, day)
)
"""


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


class DailyLimit:
    # `table` is one of this module's names, never caller input, so it can be written into the SQL.
    def __init__(self, path: Path, per_day: int = DAILY_QUESTIONS, today=utc_today, table: str = QUESTIONS):
        self.path, self.per_day, self.today, self.table = Path(path), per_day, today, table
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(SCHEMA.format(table=table))

    def _connect(self):
        # A connection per call, as in the event store: requests arrive on several threads.
        return closing(sqlite3.connect(self.path, timeout=10))

    def take(self, visitor: str) -> str | None:
        """Count one question for the visitor today: the day it was counted on, or None when today's are used up."""
        day = self.today().isoformat()
        try:
            with self._connect() as db, db:
                db.execute(f"DELETE FROM {self.table} WHERE day < ?", (day,))
                # One statement, so two questions arriving together cannot both take the last one.
                taken = db.execute(f"INSERT INTO {self.table} (visitor, day, questions) VALUES (?, ?, 1) "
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
                db.execute(f"UPDATE {self.table} SET questions = questions - 1 WHERE visitor = ? AND day = ? "
                           "AND questions > 0", (visitor, day))
        except sqlite3.Error as error:
            logger.error("Could not give back a question to the daily limit: %s", type(error).__name__)


class MinuteLimit:
    """At most `per_minute` calls from one caller in any 60 seconds, for the MCP server (api/mcp.py).

    Kept in memory: a restart forgets at most a minute of calls. Only calls let through are counted, so a caller's
    assistant that keeps calling while refused is let in again once its earlier calls are a minute old.
    """

    def __init__(self, per_minute: int, clock=time.monotonic):
        self.per_minute, self.clock = per_minute, clock
        self.calls, self.lock = defaultdict(deque), threading.Lock()

    def take(self, caller: str) -> int:
        """Count one call: 0 when it was let through, else the whole seconds until the caller's next one can be."""
        now = self.clock()
        with self.lock:
            calls = self.calls[caller]
            while calls and calls[0] <= now - 60:
                calls.popleft()
            if len(calls) >= self.per_minute:
                return max(1, math.ceil(calls[0] + 60 - now))
            calls.append(now)
            # Callers who stopped calling are forgotten, so the map holds only the last minute's.
            for idle in [c for c, times in self.calls.items() if not times or times[-1] <= now - 60]:
                del self.calls[idle]
            return 0
