"""The API's run store: one SQLite file, apart from the runs under data/, holding each visitor's question and run,
and each piece of feedback with its outcome, and the list of answers shared for browsing.

A finished run is kept as the saved-run row (`SavedRun.to_row`), the same JSON the live and eval folders write,
so `SavedRun.from_row` reads it back unchanged. The store is also the run location the graph's investigate and
retry steps are given (see `LiveRuns` in scripts/rag_assistant/steps.py): they load the first run from it and save
the retry to it. The investigator reads a run from a folder, so `folder` gives it one beside the SQLite file.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from scripts.rag_assistant.investigator_agent.utils.triggers import live_folder
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun, write_saved_runs
from scripts.rag_assistant.research_agent.utils.question_checks import saved_question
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
);
"""

FEEDBACK_TABLE = """
CREATE TABLE IF NOT EXISTS feedback (
    id TEXT PRIMARY KEY,          -- the ID the page follows the investigation with
    ask_id TEXT NOT NULL,         -- the answer the feedback is about
    reason TEXT NOT NULL,         -- screened and redacted
    status TEXT NOT NULL,         -- running, finished or failed
    given_at TEXT NOT NULL,
    finished_at TEXT,
    outcome TEXT,                 -- no_retry, retried, kept_first (the retry found no answer) or retry_failed
    investigation TEXT,           -- the investigator's record as JSON
    retry_id TEXT,                -- the runs row of the retry's answer, when one was saved
    error TEXT
)"""

SCHEMA += FEEDBACK_TABLE + """;
-- One feedback per answer that is running or has finished, so a question is retried at most once; a failed
-- investigation leaves the answer open to a new one.
CREATE UNIQUE INDEX IF NOT EXISTS one_feedback_per_answer ON feedback (ask_id) WHERE status != 'failed';
-- Answers taken down by hand (python -m api.shared remove): off the list of shared answers, their links closed. Kept
-- apart so hiding never edits a run. (Stores made before the shared-list check also hold an unused `shared` table of hand-marked answers.)
-- Investigations of forecast changes that may be reused (api/investigations.py), by the inputs that decide them.
CREATE TABLE IF NOT EXISTS explanations (
    ask_id TEXT PRIMARY KEY REFERENCES runs (id),
    change TEXT NOT NULL,         -- the change's key (scripts.forecasts.investigation.Change.key)
    cutoff TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    publishers TEXT,              -- the publishers its searches named, as JSON; NULL when it searched them all
    documents TEXT NOT NULL,      -- the digest of the documents those publishers had published by the cutoff
    saved_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS explanations_by_inputs ON explanations (change, cutoff, model, prompt_version);
CREATE TABLE IF NOT EXISTS hidden (
    id TEXT PRIMARY KEY REFERENCES runs (id),
    hidden_at TEXT NOT NULL
);
"""
# Columns added after the runs table was first created; a store made earlier gains them on opening, its rows reading
# as asks with no clarifying question.
ADDED_COLUMNS = {
    "clarify_run": "TEXT",        # an ask continued after a clarifying question: the run that asked it, as JSON
    "reply": "TEXT",              # the visitor's reply to it, screened like the question; NULL if they skipped it
}
# An entry's columns, in the order _entry reads them.
COLUMNS = "id, status, saved_run, error, finished_at, clarify_run, reply, id IN (SELECT id FROM hidden)"


@dataclass
class Entry:
    id: str
    status: str
    run: SavedRun | None = None
    error: str | None = None
    finished_at: str | None = None
    # An ask continued after a clarifying question: the run that asked it, and the visitor's reply (None if skipped).
    clarifying: SavedRun | None = None
    reply: str | None = None
    hidden: bool = False  # taken down by hand: neither listed nor opened by its link


def _drop_once_per_answer(db):
    """Rebuild a feedback table made when ask_id was UNIQUE (one feedback per answer, even after a failure)."""
    unique = [row for row in db.execute("PRAGMA index_list(feedback)") if row[3] == "u"]
    if not unique:
        return
    # One transaction, so a stop halfway leaves the old table as it was.
    db.execute("BEGIN")
    db.execute("ALTER TABLE feedback RENAME TO feedback_once_per_answer")
    db.execute(FEEDBACK_TABLE)
    db.execute("INSERT INTO feedback SELECT * FROM feedback_once_per_answer")
    db.execute("DROP TABLE feedback_once_per_answer")
    db.commit()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RunStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            _drop_once_per_answer(db)
            db.executescript(SCHEMA)
            present = {row[1] for row in db.execute("PRAGMA table_info(runs)")}
            for column, kind in ADDED_COLUMNS.items():
                if column not in present:
                    db.execute(f"ALTER TABLE runs ADD COLUMN {column} {kind}")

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
            # The run's own screened copy of the question (and of a reply) replaces the one saved on asking.
            db.execute("UPDATE runs SET status = 'finished', finished_at = ?, run_id = ?, question = ?, saved_run = ?, "
                       "reply = COALESCE(?, reply) WHERE id = ?",
                       (_now(), run.run_id, run.question, json.dumps(run.to_row(), ensure_ascii=False),
                        run.detail_reply, ask_id))

    def continue_ask(self, ask_id: str, reply: str | None) -> bool:
        """Set an ask that ended with a clarifying question running again, to answer with the visitor's reply (None:
        they skipped it). The clarifying run is kept beside the answer to come. False, and nothing changes, unless the
        ask ended with a clarifying question and has not been continued: one reply per ask, even sent twice at once."""
        with self._connect() as db:
            return db.execute(
                "UPDATE runs SET status = 'running', clarify_run = saved_run, saved_run = NULL, run_id = NULL, "
                "finished_at = NULL, reply = ? WHERE id = ? AND status = 'finished' AND clarify_run IS NULL "
                "AND json_extract(saved_run, '$.outcome') = 'needs_detail'",
                (saved_question(reply) if reply is not None else None, ask_id)).rowcount == 1

    def asked_on(self, ask_id: str) -> str | None:
        """The UTC day the ask was first asked: the day its question was counted against the visitor's limit."""
        with self._connect() as db:
            row = db.execute("SELECT substr(asked_at, 1, 10) FROM runs WHERE id = ?", (ask_id,)).fetchone()
        return row[0] if row else None

    def fail(self, ask_id: str, error: str, run_id: str | None = None) -> None:
        with self._connect() as db:
            db.execute("UPDATE runs SET status = 'failed', finished_at = ?, run_id = ?, error = ? WHERE id = ?",
                       (_now(), run_id, redact_pii(error), ask_id))

    def abandon_running(self) -> None:
        """Mark runs and feedback left running by an earlier process as failed: no thread of this one will finish them."""
        with self._connect() as db:
            for table in ("runs", "feedback"):
                db.execute(f"UPDATE {table} SET status = 'failed', finished_at = ?, "
                           "error = 'The API restarted mid-run.' WHERE status = 'running'", (_now(),))

    def get(self, ask_id: str) -> Entry | None:
        with self._connect() as db:
            row = db.execute(f"SELECT {COLUMNS} FROM runs WHERE id = ?", (ask_id,)).fetchone()
        return _entry(row) if row else None

    def find(self, run_id: str) -> Entry | None:
        """An entry by its ask ID (the one in its share link) or by the saved run's own run ID."""
        with self._connect() as db:
            # An ask ID that matches wins over a run whose saved run_id happens to be the same text.
            row = db.execute(f"SELECT {COLUMNS} FROM runs WHERE id = ? OR run_id = ? ORDER BY id = ? DESC",
                             (run_id, run_id, run_id)).fetchone()
        return _entry(row) if row else None

    def hide(self, ask_id: str) -> bool:
        """Take an answer down, off the shared list and closed to its link; False if it was already hidden."""
        with self._connect() as db:
            return db.execute("INSERT OR IGNORE INTO hidden (id, hidden_at) VALUES (?, ?)",
                              (ask_id, _now())).rowcount > 0

    def unhide(self, ask_id: str) -> bool:
        """Put a hidden answer back; False if it was not hidden."""
        with self._connect() as db:
            return db.execute("DELETE FROM hidden WHERE id = ?", (ask_id,)).rowcount > 0

    def also_answers(self, ask_id: str) -> list[str]:
        """The other entries still up that answer the same question: the retry made after feedback on this one, or the
        answer this one is the retry of."""
        with self._connect() as db:
            rows = db.execute("SELECT retry_id FROM feedback WHERE ask_id = :id UNION SELECT ask_id FROM feedback "
                              "WHERE retry_id = :id", {"id": ask_id}).fetchall()
            return [other for (other,) in rows if other and db.execute(
                "SELECT 1 FROM runs WHERE id = ? AND id NOT IN (SELECT id FROM hidden)", (other,)).fetchone()]

    def listed(self, keep, limit: int) -> list[Entry]:
        """The newest `limit` finished entries that `keep(entry)` accepts and were not hidden by hand, most recently
        answered first. Rows are decoded one at a time, so a long store is read only as far as the list needs."""
        entries = []
        with self._connect() as db:
            for row in db.execute(f"SELECT {COLUMNS} FROM runs WHERE status = 'finished' "
                                  "AND id NOT IN (SELECT id FROM hidden) ORDER BY finished_at DESC, rowid DESC"):
                if len(entries) == limit:
                    break
                entry = _entry(row)
                if keep(entry):
                    entries.append(entry)
        return entries

    # The run location the graph's steps are given: has, load, save and folder, by the saved run's own run_id.

    def has(self, run_id: str) -> bool:
        with self._connect() as db:
            return db.execute("SELECT 1 FROM runs WHERE run_id = ? AND saved_run IS NOT NULL",
                              (run_id,)).fetchone() is not None

    def load(self, run_id: str) -> SavedRun | None:
        with self._connect() as db:
            row = db.execute("SELECT saved_run FROM runs WHERE run_id = ? AND saved_run IS NOT NULL",
                             (run_id,)).fetchone()
        return SavedRun.from_row(json.loads(row[0])) if row else None

    def save(self, run: SavedRun) -> None:
        """Keep a run the graph answered (a retry) as a finished entry with its own ID, so it has its own link."""
        ask_id = str(uuid4())
        self.start(ask_id, run.question)
        self.finish(ask_id, run)

    def ask_id(self, run_id: str) -> str | None:
        """The entry ID (the one in links) of a saved run."""
        with self._connect() as db:
            row = db.execute("SELECT id FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return row[0] if row else None

    def folder(self, run_id: str) -> Path:
        """The folder the investigator reads a run from and keeps its diagnoses in, written from the store."""
        # live_folder checks the ID is a safe folder name; only its last part is used here.
        folder = self.path.parent / "investigations" / live_folder(run_id).name
        if not (folder / "answers.jsonl").is_file():
            run = self.load(run_id)
            if run is None:
                raise KeyError(f"Run {run_id!r} is not in the run store.")
            write_saved_runs(folder / "answers.jsonl", [run])
        return folder

    def save_explanation(self, ask_id: str, inputs: tuple, publishers: list[str] | None, documents: str) -> None:
        """Keep a finished investigation for reuse; `inputs` is (change key, cutoff, model, prompt version)."""
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO explanations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (ask_id, *inputs, None if publishers is None else json.dumps(publishers), documents, _now()))

    def explanations(self, inputs: tuple) -> list[tuple[str, list[str] | None, str]]:
        """The finished investigations saved with these inputs, newest first: (ask ID, publishers, documents). One
        hidden by hand, or answered again after feedback, is not offered for reuse."""
        with self._connect() as db:
            rows = db.execute("SELECT e.ask_id, e.publishers, e.documents FROM explanations e JOIN runs r "
                              "ON r.id = e.ask_id WHERE r.status = 'finished' AND e.change = ? AND e.cutoff = ? "
                              "AND e.model = ? AND e.prompt_version = ? AND e.ask_id NOT IN (SELECT id FROM hidden) "
                              "AND e.ask_id NOT IN (SELECT ask_id FROM feedback WHERE outcome = 'retried') ORDER BY e.saved_at DESC, e.rowid DESC",
                              inputs).fetchall()
        return [(ask_id, None if publishers is None else json.loads(publishers), documents)
                for ask_id, publishers, documents in rows]

    def start_feedback(self, feedback_id: str, ask_id: str, reason: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO feedback (id, ask_id, reason, status, given_at) VALUES (?, ?, ?, 'running', ?)",
                       (feedback_id, ask_id, redact_pii(reason), _now()))

    def finish_feedback(self, feedback_id: str, outcome: str, investigation: dict | None, retry_id: str | None):
        with self._connect() as db:
            db.execute("UPDATE feedback SET status = 'finished', finished_at = ?, outcome = ?, investigation = ?, "
                       "retry_id = ? WHERE id = ?", (_now(), outcome, json.dumps(investigation, ensure_ascii=False),
                                                     retry_id, feedback_id))
            # The answer was taken down while its retry was being written: the retry answers the same question.
            db.execute("INSERT OR IGNORE INTO hidden (id, hidden_at) SELECT retry_id, ? FROM feedback "
                       "WHERE id = ? AND retry_id IS NOT NULL AND ask_id IN (SELECT id FROM hidden)", (_now(), feedback_id))

    def fail_feedback(self, feedback_id: str, error: str) -> None:
        with self._connect() as db:
            db.execute("UPDATE feedback SET status = 'failed', finished_at = ?, error = ? WHERE id = ?",
                       (_now(), redact_pii(error), feedback_id))

    def feedback(self, feedback_id: str) -> dict | None:
        """A piece of feedback as saved, with its investigation decoded; None for an unknown ID."""

        with self._connect() as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM feedback WHERE id = ?", (feedback_id,)).fetchone()
        if row is None:
            return None
        return {**dict(row), "investigation": json.loads(row["investigation"]) if row["investigation"] else None}


def _entry(row):
    ask_id, status, saved, error, finished_at, clarifying, reply, hidden = row
    return Entry(ask_id, status, _run(saved), error, finished_at, _run(clarifying), reply, bool(hidden))


def _run(saved):
    return SavedRun.from_row(json.loads(saved)) if saved else None
