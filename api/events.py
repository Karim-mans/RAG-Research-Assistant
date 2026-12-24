"""The event store: one row per question asked through the API, for the monitoring dashboard.

Its own SQLite file (RAG_API_EVENT_STORE), apart from the archive and the run store. Ingestion never writes the
question events here; the daily run writes its own table, ingestion_runs, in the same file (scripts/daily/report.py).
A row holds the anonymised visitor ID (api/visitors.py), never an address, and the question as the run saved it,
redacted. Timings, tokens, models and costs are read from the saved run: each call's cost is the one the model
gateway reported (scripts/gateway.py), else an estimate from its tokens (run_figures.run_cost).

Each piece of feedback leaves one row in its own table, feedback, once its investigation (and any retry) has ended.
Each call to the MCP server (api/mcp.py) leaves one row in mcp_calls, apart from the questions: no query is kept.

Writing an event never fails the visitor's question: an error is logged, without the question, and dropped.
"""

from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import sqlite3

from scripts.rag_assistant.research_agent.utils.question_checks import REFUSED_OUTCOMES, saved_question
from scripts.rag_assistant.research_agent.utils.run_figures import calls_cost, run_cost, steps, tokens
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    event TEXT NOT NULL,          -- question (the assistant answered, refused or was capped) or error
    at TEXT NOT NULL,             -- when the run ended, UTC
    visitor TEXT NOT NULL,        -- the anonymised visitor ID
    ask_id TEXT,                  -- the ID the page asked with
    run_id TEXT,
    question TEXT,                -- redacted
    outcome TEXT NOT NULL,        -- see OUTCOMES
    refusal_kind TEXT,            -- a refusal's saved-run outcome; a capped question's cap
    error TEXT,                   -- an error's exception type, or the run's outcome (missing_index, ...)
    seconds REAL,
    steps TEXT,                   -- JSON: each model call and search with its seconds
    input_tokens INTEGER,
    cached_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd REAL,                -- the sum of cost_by_model
    models TEXT,                  -- JSON: the models called, in order of first use
    escalated TEXT,               -- why the run used the stronger model (citation_repair or retry), or None
    cost_by_model TEXT,           -- JSON: dollars per model, reranker and embedder included
    unpriced_calls INTEGER,       -- calls with no cost from the gateway and no price, left out of cost_usd
    clarified INTEGER             -- 1 when the question was answered after a clarifying question (or its skip)
)
"""
# One row per piece of feedback once its investigation (and any retry) has ended, for the weekly review.
FEEDBACK_SCHEMA = """
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,             -- when the investigation ended, UTC
    visitor TEXT NOT NULL,        -- the anonymised visitor ID
    ask_id TEXT NOT NULL,         -- the answer the feedback is about
    run_id TEXT,                  -- that answer's saved run
    question TEXT,                -- the question as its run saved it, redacted
    reason TEXT,                  -- redacted
    stage TEXT,                   -- the investigator's diagnosis stage, or None when it failed
    retry TEXT NOT NULL,          -- no_retry, retried, kept_first, retry_failed, or failed (the investigation raised)
    retry_run_id TEXT,            -- the retry's saved run, when one was saved
    cost_usd REAL,                -- what the investigation and the retry cost, a failed one's calls included
    unpriced_calls INTEGER        -- calls with no price, left out of cost_usd
)
"""
# One row per health check (GET /api/health), so the dashboard can show uptime as the share of checks that passed.
# A check that never reached the API (the server down) leaves no row; the AWS alarm covers that case.
HEALTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS health_checks (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,             -- UTC
    ok INTEGER NOT NULL           -- 1 when the index was loaded and the API could answer
)
"""
# One row per MCP call (api/mcp.py). The query is not kept: a caller's search text is not the site's to keep.
MCP_SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_calls (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,             -- when the call ended, UTC
    caller TEXT NOT NULL,         -- the anonymised caller ID, as a visitor's
    kind TEXT NOT NULL,           -- see MCP_KINDS
    outcome TEXT NOT NULL,        -- see MCP_OUTCOMES
    seconds REAL,
    cost_usd REAL                 -- the embedding and rerank calls' dollars; None when none was priced
)
"""
# The tools, and what came of a call: served (results or a note such as an unknown publisher), screened (refused by
# the length cap or the instruction screen), capped (a caller's limit or the spend cap) or error.
MCP_KINDS = ("search", "publishers", "expansion")
MCP_OUTCOMES = ("served", "screened", "capped", "error")
# A day's dashboard figures, kept once its rows are older than 90 days and deleted (api/retention.py).
DAY_TOTALS_SCHEMA = """
CREATE TABLE IF NOT EXISTS day_totals (
    day TEXT PRIMARY KEY,         -- UTC
    figures TEXT NOT NULL         -- JSON: the day as the dashboard showed it (api/dashboard.py by_day)
)
"""
# An MCP day's dashboard figures, kept once its calls are older than 90 days and deleted (api/retention.py).
MCP_DAY_TOTALS_SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_day_totals (
    day TEXT PRIMARY KEY,         -- UTC
    figures TEXT NOT NULL         -- JSON: the day as the dashboard showed it (api/dashboard.py mcp_by_day)
)
"""
# Columns added after the table was first created, with their types; a store made earlier gains them on opening.
ADDED_COLUMNS = {"cost_by_model": "TEXT", "unpriced_calls": "INTEGER", "clarified": "INTEGER"}
FEEDBACK_ADDED_COLUMNS = {"cost_usd": "REAL", "unpriced_calls": "INTEGER"}

# What the visitor got. An evidence gap is a cited answer with a gap line; out of scope is apart from refusals.
# Clarify is a question that ended with a clarifying question and has had no reply yet: once it has, its event is
# replaced by the answer's, flagged clarified, so a clarified question counts once.
OUTCOMES = ("cited_answer", "evidence_gap", "refusal", "citation_failure", "out_of_scope", "clarify", "capped",
            "error")
# Saved-run outcomes the visitor reads as a refusal, kept as the event's refusal_kind.
REFUSALS = {"insufficient_evidence", *REFUSED_OUTCOMES} - {"out_of_scope"}
JSON_COLUMNS = ("steps", "models", "cost_by_model")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def outcome_of(run: SavedRun) -> str:
    if run.outcome == "cited_answer":
        return "evidence_gap" if (run.cited or {}).get("gap") else "cited_answer"
    if run.outcome in REFUSALS:
        return "refusal"
    if run.outcome in ("citation_failure", "out_of_scope"):
        return run.outcome
    if run.outcome == "needs_detail":
        return "clarify"
    # An empty or missing index and the like: the assistant could not run.
    return "error"


def run_event(visitor: str, ask_id: str, run: SavedRun, clarifying: SavedRun | None = None) -> dict:
    """The event of a finished run. After a clarifying question (`clarifying`, the run that asked it), the event is
    the question's whole: its seconds, tokens and costs add the clarifying run's to the answer's."""
    if clarifying is not None:
        return {**run_event(visitor, ask_id, with_calls_of(clarifying, run)), "clarified": 1}
    calls, outcome = run.model_call_log or [], outcome_of(run)
    used, spent = tokens(calls), run_cost(run)
    return {"event": "error" if outcome == "error" else "question", "visitor": visitor, "ask_id": ask_id,
            "run_id": run.run_id, "question": run.question, "outcome": outcome,
            "refusal_kind": run.outcome if outcome == "refusal" else None,
            "error": run.outcome if outcome == "error" else None, "seconds": run.elapsed_seconds,
            "steps": steps(run), "input_tokens": used["input"], "cached_tokens": used["cached"],
            "output_tokens": used["output"], "cost_usd": spent["total"], "cost_by_model": spent["by_model"],
            "unpriced_calls": spent["unpriced_calls"],
            "models": list(dict.fromkeys(c["model"] for c in calls if c["model"])), "escalated": run.escalated}


def with_calls_of(first: SavedRun, run: SavedRun) -> SavedRun:
    """The run with the calls and seconds of an earlier run of the same question added: the figures of both."""
    return replace(run, model_call_log=(first.model_call_log or []) + (run.model_call_log or []),
                   service_call_log=(first.service_call_log or []) + (run.service_call_log or []),
                   elapsed_seconds=round((first.elapsed_seconds or 0) + (run.elapsed_seconds or 0), 3))


def error_event(visitor: str, ask_id: str, question: str, error: BaseException, kind: str | None = None,
                clarifying: SavedRun | None = None) -> dict:
    """The event of a run that raised: its kind (provider_unavailable, api/provider.py) or only the exception's type,
    since its message may quote the question. It keeps the cost of the calls made before it raised, which run_question
    leaves on the error, and after a clarifying question the clarifying run's too: both were spent."""
    usage, costs = getattr(error, "usage", None), {}
    if usage is not None or clarifying is not None:
        spent = calls_cost(((clarifying and clarifying.model_call_log) or []) + (usage.calls if usage else []),
                           ((clarifying and clarifying.service_call_log) or []) + (usage.service_calls if usage else []))
        costs = {"cost_usd": spent["total"], "cost_by_model": spent["by_model"],
                 "unpriced_calls": spent["unpriced_calls"]}
    if clarifying is not None:
        costs["clarified"] = 1
    return {**costs, "event": "error", "visitor": visitor, "ask_id": ask_id, "run_id": getattr(error, "run_id", None),
            "question": saved_question(question), "outcome": "error", "error": kind or type(error).__name__}


def capped_event(visitor: str, question: str, cap: str) -> dict:
    """The event of a question turned away by a cap (the visitor's daily limit or the spend cap), with no run."""
    return {"event": "question", "visitor": visitor, "question": saved_question(question), "outcome": "capped",
            "refusal_kind": cap}


def feedback_event(visitor: str, ask_id: str, run: SavedRun, reason: str, investigation: dict | None, retry: str,
                   retry_run_id: str | None = None, spent: dict | None = None) -> dict:
    """The event of feedback whose investigation ended: only the diagnosis stage is kept, a fixed vocabulary.
    `spent` is what the investigation and its retry cost (calls_cost)."""
    stage = ((investigation or {}).get("diagnosis") or {}).get("stage")
    return {"visitor": visitor, "ask_id": ask_id, "run_id": run.run_id, "question": run.question,
            "reason": saved_question(reason), "stage": stage, "retry": retry, "retry_run_id": retry_run_id,
            "cost_usd": spent and spent["total"], "unpriced_calls": spent and spent["unpriced_calls"]}


def mcp_event(caller: str, kind: str, outcome: str, seconds: float | None = None, calls=()) -> dict:
    """An MCP call's event; `calls` are the embedding and rerank calls it charged (scripts/gateway.py)."""
    priced = [call["cost_usd"] for call in calls if call["cost_usd"] is not None]
    return {"caller": caller, "kind": kind, "outcome": outcome,
            "seconds": None if seconds is None else round(seconds, 3),
            "cost_usd": round(sum(priced), 6) if priced else None}


def health_event(ok: bool) -> dict:
    """A health check's result: only whether it passed."""
    return {"ok": int(ok)}


class EventStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(SCHEMA)
            db.execute(FEEDBACK_SCHEMA)
            db.execute(HEALTH_SCHEMA)
            db.execute(DAY_TOTALS_SCHEMA)
            db.execute(MCP_SCHEMA)
            db.execute(MCP_DAY_TOTALS_SCHEMA)
            for table, added in (("events", ADDED_COLUMNS), ("feedback", FEEDBACK_ADDED_COLUMNS)):
                present = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
                for column, kind in added.items():
                    if column not in present:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

    @contextmanager
    def _connect(self, timeout=10):
        # A connection per call: events are written on the runs' worker threads.
        db = sqlite3.connect(self.path, timeout=timeout)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def record_run(self, visitor: str, ask_id: str, run: SavedRun, clarifying: SavedRun | None = None) -> None:
        """Record a finished run. After a clarifying question, its event replaces the clarifying question's."""
        self._record(run_event, visitor, ask_id, run, clarifying, replaces=ask_id if clarifying else None)

    def record_error(self, visitor: str, ask_id: str, question: str, error: BaseException,
                     kind: str | None = None, clarifying: SavedRun | None = None) -> None:
        self._record(error_event, visitor, ask_id, question, error, kind, clarifying,
                     replaces=ask_id if clarifying else None)

    def record_capped(self, visitor: str, question: str, cap: str) -> None:
        self._record(capped_event, visitor, question, cap)

    def record_feedback(self, visitor: str, ask_id: str, run: SavedRun, reason: str, investigation: dict | None,
                        retry: str, retry_run_id: str | None = None, spent: dict | None = None) -> None:
        self._record(feedback_event, visitor, ask_id, run, reason, investigation, retry, retry_run_id, spent,
                     table="feedback")

    def record_mcp_call(self, caller: str, kind: str, outcome: str, seconds: float | None = None, calls=()) -> None:
        self._record(mcp_event, caller, kind, outcome, seconds, calls, table="mcp_calls")

    def record_health(self, ok: bool) -> None:
        # A probe waits at most a second for a busy store: a slow health check would read as an outage.
        self._record(health_event, ok, table="health_checks", timeout=1)

    def _record(self, build, *args, table="events", replaces=None, timeout=10) -> None:
        """Build one event and write it, in place of the clarify event of the ask `replaces` when given. Any failure is
        logged and dropped, so the visitor's question never fails on it."""
        event = {}
        try:
            event = build(*args)
            row = {"at": _now(), **event}
            for column in JSON_COLUMNS:
                if column in row:
                    row[column] = json.dumps(row[column], ensure_ascii=False)
            with self._connect(timeout) as db:
                if replaces:
                    db.execute("DELETE FROM events WHERE ask_id = ? AND outcome = 'clarify'", (replaces,))
                db.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                           tuple(row.values()))
        except Exception as error:
            # The type only: the message of a failed insert can quote the row, question included.
            logger.error("Could not record a %s event: %s", event.get("outcome") or table, type(error).__name__)

    def spent(self, day: date) -> float:
        """The dollars the questions, feedback and MCP calls ended on a UTC day cost, those that failed included: the
        spend cap's measure when there is no gateway (api/spend.py)."""
        start, end = day.isoformat(), (day + timedelta(days=1)).isoformat()
        with self._connect() as db:
            # `at` is an ISO time in UTC (_now), so it sorts with the bare dates.
            return sum(db.execute(f"SELECT COALESCE(SUM(cost_usd), 0) FROM {table} WHERE at >= ? AND at < ?",
                                  (start, end)).fetchone()[0] for table in ("events", "feedback", "mcp_calls"))

    def events(self) -> list[dict]:
        """Every event, oldest first, with the JSON columns read back."""
        with self._connect() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM events ORDER BY id")]
        for row in rows:
            for column in JSON_COLUMNS:
                row[column] = json.loads(row[column]) if row[column] is not None else None
        return rows


def read_only_events(path: Path) -> list[dict]:
    """The time, UTC day, visitor, outcome, timings, escalation and costs of every event, for the dashboard: the
    store is opened read-only, so a reader can never change it. A store not yet created has no events."""
    if not Path(path).is_file():
        return []
    db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        # A store the API has not opened since costs by model were added lacks those columns: read them as empty.
        present = {row["name"] for row in db.execute("PRAGMA table_info(events)")}
        added = ", ".join(column if column in present else f"NULL AS {column}" for column in ADDED_COLUMNS)
        # `at` is written in UTC (_now), so its first ten characters are the UTC day.
        rows = [dict(row) for row in db.execute(f"SELECT at, substr(at, 1, 10) AS day, visitor, outcome, seconds, "
                                                f"steps, escalated, cost_usd, {added} FROM events ORDER BY id")]
    finally:
        db.close()
    for row in rows:
        row["cost_by_model"] = json.loads(row["cost_by_model"]) if row["cost_by_model"] else {}
        row["steps"] = json.loads(row["steps"]) if row["steps"] else []
    return rows


def read_only_feedback(path: Path) -> list[dict]:
    """Every piece of feedback, newest first, for the dashboard's review list; the store is opened read-only."""
    if not Path(path).is_file():
        return []
    db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        # A store the API has not opened since feedback was recorded has no feedback table yet.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'feedback'").fetchone():
            return []
        return [dict(row) for row in db.execute("SELECT at, ask_id, run_id, question, reason, stage, retry, "
                                                "retry_run_id FROM feedback ORDER BY at DESC, id DESC")]
    finally:
        db.close()


def read_only_health(path: Path) -> list[dict]:
    """Every health check, oldest first, for the dashboard's uptime; the store is opened read-only."""
    if not Path(path).is_file():
        return []
    db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        # A store the API has not opened since health checks were recorded has no table for them yet.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'health_checks'").fetchone():
            return []
        return [{"at": row["at"], "ok": bool(row["ok"])}
                for row in db.execute("SELECT at, ok FROM health_checks ORDER BY id")]
    finally:
        db.close()


def read_only_ingestion(path: Path) -> list[dict]:
    """Every daily ingestion run, oldest first, as the daily run's report step wrote it (scripts/daily/report.py) into
    its own table of this file; the store is opened read-only. Coverage is left out: the sources API reads it
    (read_only_freshness). The columns are report.py's SCHEMA, and `added` and `measurements` two of its JSON_COLUMNS;
    measurements is None for a run from before they were kept."""
    if not Path(path).is_file():
        return []
    db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        # No table until the first daily run has been recorded.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ingestion_runs'").fetchone():
            return []
        # A store no run has written to since the measurements were added lacks their column.
        measured = any(column[1] == "measurements" for column in db.execute("PRAGMA table_info(ingestion_runs)"))
        rows = [dict(row) for row in db.execute(
            "SELECT version, day, started_at, ended_at, status, step, reason, documents_added, passages_embedded, "
            f"spend_usd, added, {'measurements' if measured else 'NULL AS measurements'} FROM ingestion_runs ORDER BY id")]
    finally:
        db.close()
    for row in rows:
        row["added"] = json.loads(row["added"]) if row["added"] else {}
        row["measurements"] = json.loads(row["measurements"]) if row["measurements"] else None
    return rows


def read_only_day_totals(path: Path, table: str = "day_totals") -> dict[str, dict]:
    """The figures of each day already reduced to counts, by day: the site's, or with table="mcp_day_totals" the MCP
    server's. The store is opened read-only; `table` is one of those two names, never caller input."""
    if not Path(path).is_file():
        return {}
    db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
            return {}
        return {day: json.loads(figures) for day, figures in db.execute(f"SELECT day, figures FROM {table}")}
    finally:
        db.close()


def read_only_mcp_calls(path: Path) -> list[dict]:
    """Every MCP call, oldest first, with its UTC day, for the dashboard's MCP line; the store is opened read-only."""
    if not Path(path).is_file():
        return []
    db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        # A store the API has not opened since MCP calls were recorded has no table for them yet.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'mcp_calls'").fetchone():
            return []
        return [dict(row) for row in db.execute("SELECT at, substr(at, 1, 10) AS day, caller, kind, outcome, seconds, "
                                                "cost_usd FROM mcp_calls ORDER BY id")]
    finally:
        db.close()


RUN_LIMIT = timedelta(hours=4)  # the server stops a daily run then (deploy/aws/server/daily-run.service)


def read_only_freshness(path: Path) -> tuple[dict | None, dict[str, str]]:
    """The last daily run (its day, finish time and status, nothing of its error) and, per publisher, the date
    collection has reached as the last successful run recorded it, the run whose index is served. A run that gave up
    because another held the archive (busy) was never a run of its own and is skipped, as is one still going. One with no
    end that started longer ago than a run may take was killed: it is the last run, interrupted, with no finish time.
    A successful run whose coverage could not be read (run.py records the error instead) is passed over for the one before: collection dates only
    move forward, so its dates are a safe lower bound. The store is opened read-only; before the first run there is
    neither."""
    if not Path(path).is_file():
        return None, {}
    db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ingestion_runs'").fetchone():
            return None, {}
        killed = datetime.now(timezone.utc) - RUN_LIMIT
        last = next(((day, ended, status if ended else "interrupted") for day, started, ended, status in db.execute(
            "SELECT day, started_at, ended_at, status FROM ingestion_runs WHERE status != 'busy' ORDER BY id DESC")
            if ended or (started and datetime.fromisoformat(started) < killed)), None)
        coverages = [json.loads(text) for (text,) in db.execute(
            "SELECT coverage FROM ingestion_runs WHERE status IN ('succeeded', 'partial') AND coverage IS NOT NULL "
            "ORDER BY id DESC")]
    finally:
        db.close()
    coverage = next((c for c in coverages if isinstance(c, dict) and "error" not in c), {})
    return (dict(zip(("day", "finished_at", "status"), last)) if last else None,
            {source: dates.get("collected_through") for source, dates in coverage.items()
             if isinstance(dates, dict) and dates.get("collected_through")})
