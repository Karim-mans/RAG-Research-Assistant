"""The API's run store: one SQLite file, apart from the runs under data/, holding each visitor's question and run.

A finished run is kept as the saved-run row (`SavedRun.to_row`), the same JSON the live and eval folders write,
so `SavedRun.from_row` reads it back unchanged and the investigator can work from it.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun
from scripts.security_patterns import redact_pii

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,          -- the ID the page asks with; the saved run keeps its own run_id
    question TEXT NOT NULL,
    status TEXT NOT NULL,         -- running, finished or failed
    asked_at TEXT NOT NULL,
    finished_at TEXT,
    run_id TEXT,
    saved_run TEXT,               -- the saved-run row as JSON
    error TEXT                    -- why a run failed, screened; for the log reader, never sent to the page
)
"""


@dataclass
class Entry:
    id: str
    status: str
    run: SavedRun | None = None
    error: str | None = None


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RunStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(SCHEMA)

    @contextmanager
    def _connect(self):
        # A connection per call: runs finish on worker threads, and sqlite3 connections stay on their own thread.
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def start(self, ask_id: str, question: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO runs (id, question, status, asked_at) VALUES (?, ?, 'running', ?)",
                       (ask_id, redact_pii(question), _now()))

    def finish(self, ask_id: str, run: SavedRun) -> None:
        with self._connect() as db:
            # The run's own screened copy of the question replaces the one saved on asking.
            db.execute("UPDATE runs SET status = 'finished', finished_at = ?, run_id = ?, question = ?, saved_run = ? "
                       "WHERE id = ?", (_now(), run.run_id, run.question,
                                        json.dumps(run.to_row(), ensure_ascii=False), ask_id))

    def fail(self, ask_id: str, error: str, run_id: str | None = None) -> None:
        with self._connect() as db:
            db.execute("UPDATE runs SET status = 'failed', finished_at = ?, run_id = ?, error = ? WHERE id = ?",
                       (_now(), run_id, redact_pii(error), ask_id))

    def abandon_running(self) -> None:
        """Mark runs left running by an earlier process as failed: no thread of this one will finish them."""
        with self._connect() as db:
            db.execute("UPDATE runs SET status = 'failed', finished_at = ?, error = 'The API restarted mid-run.' "
                       "WHERE status = 'running'", (_now(),))

    def get(self, ask_id: str) -> Entry | None:
        with self._connect() as db:
            row = db.execute("SELECT status, saved_run, error FROM runs WHERE id = ?", (ask_id,)).fetchone()
        if row is None:
            return None
        status, saved, error = row
        return Entry(ask_id, status, SavedRun.from_row(json.loads(saved)) if saved else None, error)
