"""Keep visitors' text for 90 days, then only the counts: uv run python -m api.retention.

The Privacy page promises it (decisions Q55). Past the cutoff the job removes the question text of question events and
the question and reason of feedback events. Every other column stays, so the dashboard's figures for an old day (questions,
visitors, returning visitors, outcomes, spend) are unchanged. Shared answer links stay up after 90 days (Karim,
2026-12-14), so a cited answer's saved run is kept; the API serves the job once a day (api/__main__.py).

Old health checks are deleted too: they hold no text, but a row per probe would grow without end.

Running it again changes nothing: it only touches text that is still there.
"""

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import shutil
import sqlite3

from dotenv import load_dotenv

from .answer import shared_view
from .config import from_environment
from .store import RunStore

logger = logging.getLogger(__name__)

KEEP_DAYS = 90
DAY_SECONDS = 24 * 60 * 60


def cutoff(now: datetime) -> str:
    """The time before which text is removed, written like the stores write times, so the strings compare in order."""
    return (now - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")


def reduce_old_records(event_store: Path, run_store: Path, now: datetime | None = None) -> dict:
    """Remove text older than KEEP_DAYS from both stores; how many rows lost text, by kind."""
    now = now or datetime.now(timezone.utc)
    before = cutoff(now)
    removed = {"questions": 0, "feedback": 0, "health_checks": 0}
    if Path(event_store).is_file():
        with closing(sqlite3.connect(event_store, timeout=10)) as db, db:
            removed["questions"] = db.execute("UPDATE events SET question = NULL WHERE at < ? AND question IS NOT NULL",
                                              (before,)).rowcount
            # A store the API has not opened since feedback was recorded has no feedback table yet.
            if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'feedback'").fetchone():
                removed["feedback"] = db.execute(
                    "UPDATE feedback SET question = NULL, reason = NULL WHERE at < ? "
                    "AND (question IS NOT NULL OR reason IS NOT NULL)", (before,)).rowcount
            # Health checks hold no text, but one every few seconds would grow without end; uptime covers 90 days.
            if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'health_checks'").fetchone():
                removed["health_checks"] = db.execute("DELETE FROM health_checks WHERE at < ?", (before,)).rowcount
    return {**removed, **reduce_run_store(Path(run_store), before, now)}


def reduce_run_store(path: Path, before: str, now: datetime) -> dict:
    """The run store's side: a run no share link can open (a refusal, a failed run) is deleted, while a cited
    answer's is kept so its link still opens; feedback keeps its outcome but loses its reason and the investigator's record; the
    investigator's folders beside the store, copies of runs and diagnoses, are deleted once untouched for 90 days."""
    removed = {"runs": 0, "feedback_reasons": 0, "investigations": 0}
    if not path.is_file():
        return removed
    store = RunStore(path)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        # A run still marked running is left alone: the API fails it on its next start (RunStore.abandon_running).
        old = [ask_id for (ask_id,) in db.execute("SELECT id FROM runs WHERE asked_at < ? AND status != 'running'",
                                                   (before,))]
        # Deleted rather than emptied, so its ID reads as unknown, like any link that never existed.
        unshareable = [(ask_id,) for ask_id in old if shared_view(store.get(ask_id)) is None]
        removed["runs"] = db.executemany("DELETE FROM runs WHERE id = ?", unshareable).rowcount
        removed["feedback_reasons"] = db.execute(
            "UPDATE feedback SET reason = '', investigation = NULL, error = NULL WHERE given_at < ? "
            "AND (reason != '' OR investigation IS NOT NULL OR error IS NOT NULL)", (before,)).rowcount
    investigations = path.parent / "investigations"
    oldest = (now - timedelta(days=KEEP_DAYS)).timestamp()
    for folder in sorted(investigations.iterdir()) if investigations.is_dir() else ():
        if folder.is_dir() and _last_change(folder) < oldest:
            shutil.rmtree(folder)
            removed["investigations"] += 1
    return removed


def _last_change(folder: Path) -> float:
    """When anything in the folder last changed: an investigation still being added to is kept."""
    return max([folder.stat().st_mtime, *(item.stat().st_mtime for item in folder.rglob("*"))])


def run_daily(job, stop) -> None:
    """Run the job now and then once a day until stop (a threading.Event) is set. A failed run is logged with its
    error's type only and tried again the next day; it never stops the API that runs this on a thread."""
    while True:
        try:
            job()
        except Exception as error:
            logger.error("The 90-day retention job failed: %s", type(error).__name__)
        if stop.wait(DAY_SECONDS):
            return


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    load_dotenv()
    settings = from_environment()
    print(json.dumps(reduce_old_records(settings.event_store, settings.run_store)))


if __name__ == "__main__":
    main()
