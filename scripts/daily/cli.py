"""Run the day's ingestion: back up, collect the daily sources, rebuild the indexes and serve the new public index.

Paid: embeds new or changed passages, summarizes new EIA news documents and prepares a new STEO edition's explanations
(OpenAI and Cohere; explanations have their own cap per edition, `run.EXPLANATIONS_CAP_USD`), and writes the night's
briefing once its trial nights are on (under a cap of its own, `scripts/briefing/money.py`). Karim's standing OK for unattended
paid calls covers this run on the server only; run it locally only on a copy, with his OK. The result is saved in
data/daily-runs/<version>.json. While the Mac has the archive checked out (scripts.mac_refresh) the run waits and
records the wait. Exits with status 1 if a step failed (the previous index keeps serving), 2 if another run holds
the archive or a setting is missing, 3 if the run stopped at its spend cap (the previous index keeps serving), 4 if a
check-out is stale (older than a day; reported, never broken). A partial run (a source, the Explorer files or an
explanation failed, or vector search lost a passage or two; the new index served) alerts and exits 0.

Set INGESTION_DAILY_CAP_USD to ingestion's daily spend cap in dollars (Karim set $0.20 on 2026-12-14). It has no
default, so the run cannot spend without a limit; earlier runs the same day count against it.

Every run, busy and blocked ones included, is recorded for the dashboard in the event store (RAG_API_EVENT_STORE, by
default beside the API's run store, as `api/config.py` places it), and a run that did not succeed sends an alert
(`report.py`).
"""

import argparse
from datetime import date, datetime, UTC
import os
from pathlib import Path

from dotenv import load_dotenv

from api.config import DEFAULT_RUN_STORE
from scripts.briefing import trials
from scripts.ingestion.storage import ROOT

from .checkout import Busy, StaleCheckout
from .report import AlertChannelNotSetUp, AlertFile, IngestionRuns, report, stopped
from .run import DAILY_SOURCES, PAUSED_SOURCES, Paths, Steps, run
from .spend import parse_cap

CAP_SETTING = "INGESTION_DAILY_CAP_USD"
EVENT_STORE_SETTING = "RAG_API_EVENT_STORE"
# "on" lets the run prepare the Latest changes cards' explanations (paid, with their own cap per edition); anything
# else, or unset, switches only that step off. On the server: deploy/aws/site.sh explanations-on or explanations-off.
EXPLANATIONS_SETTING = "RAG_DAILY_EXPLANATIONS"
# "on" lets the run read GDELT's daily files for the weekly news history (free, at most 10 files a night); anything
# else, or unset, switches only that step off. On the server: deploy/aws/site.sh news-on or news-off.
NEWS_ATTENTION_SETTING = "RAG_DAILY_NEWS_ATTENTION"
# The day `deploy/aws/site.sh briefing-trials-on` was run lets each night write a briefing with the paid models, kept as
# a private trial until briefings are published (at most $0.10 a night and $1.00 a trial: scripts/briefing/trials.py);
# anything else, or unset, calls none of them. briefing-trials-off sets "off".
BRIEFING_TRIALS_SETTING = "RAG_DAILY_BRIEFING_TRIALS"
# "on" lets this one run embed more new passages than growth.py allows, for a backfill started by hand.
GROWTH_SETTING = "RAG_DAILY_ALLOW_GROWTH"
# Set on the server (deploy/aws/server/daily.sh): the alert goes to this file, which the server emails.
ALERT_FILE_SETTING = "RAG_DAILY_ALERT_FILE"


def switched_on(value):
    """A setting switches something on only if it says "on"; unset or anything else is off."""
    return (value or "").strip().lower() == "on"


def run_store():
    """The API's run store, where api/config.py places it: prepared explanations are kept there as shared answers."""
    return Path(os.getenv("RAG_API_RUN_STORE") or DEFAULT_RUN_STORE).expanduser()


def event_store():
    """The dashboard's event store, where dashboard 01's API (`api/config.py` on its branch) places it: its own
    setting, else events.sqlite3 beside the API's run store."""
    given = os.getenv(EVENT_STORE_SETTING)
    if given:
        return Path(given).expanduser()
    return run_store().parent / "events.sqlite3"


def report_unrecorded(status, error, sender, version=None, so_far=None):
    """Report a run that returned no record: one that never started, or one that crashed, with the record so_far."""
    now = datetime.now(UTC).isoformat()
    report({"version": version, "day": date.today().isoformat(), "started_at": now, "steps": [], **(so_far or {}),
            "ended_at": now, "status": status, "error": error}, sender, event_store())


def main(argv=None, sender=None):
    """sender: what sends the alert; by default the alert file the server emails, else standard error."""
    alert_file = os.getenv(ALERT_FILE_SETTING)
    sender = sender or (AlertFile(alert_file) if alert_file else AlertChannelNotSetUp())
    parser = argparse.ArgumentParser(prog="uv run python -m scripts.daily", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bundle-root", type=Path, required=True,
                        help="Folder the app serves its index from (bundles/, current, previous)")
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3", help="The archive")
    parser.add_argument("--chroma-dir", type=Path, default=ROOT / "data/chroma")
    parser.add_argument("--sources", nargs="+", choices=DAILY_SOURCES,
                        default=[source for source in DAILY_SOURCES if source not in PAUSED_SOURCES],
                        help=f"Daily sources to collect (default: all but the paused {', '.join(PAUSED_SOURCES)})")
    args = parser.parse_args(argv)
    if not args.db.is_file():
        parser.error(f"Archive does not exist: {args.db}")
    load_dotenv(ROOT / ".env")
    try:
        cap = parse_cap(os.getenv(CAP_SETTING, "not set"))
    except ValueError as error:
        parser.error(f"Set {CAP_SETTING} to ingestion's daily spend cap in dollars, above zero; it is {error}.")
    if not os.getenv("OPENAI_API_KEY"):
        parser.error("Set OPENAI_API_KEY: the run embeds new passages and summarizes new EIA news documents.")
    public = os.getenv("RAG_API_PUBLIC_DIR")  # set in the API's container, where the server runs this
    paths = Paths(args.db, args.chroma_dir, args.bundle_root, Path(public) if public else None)
    steps = Steps(paths, sources=tuple(args.sources), spend_cap=cap,
                  run_store=run_store(), explanations=switched_on(os.getenv(EXPLANATIONS_SETTING)),
                  allow_growth=switched_on(os.getenv(GROWTH_SETTING)),
                  news_attention=switched_on(os.getenv(NEWS_ATTENTION_SETTING)),
                  briefing_since=trials.since(os.getenv(BRIEFING_TRIALS_SETTING)))
    so_far = {}

    def on_step(record):
        so_far.update(record)
        IngestionRuns(event_store()).add(record)

    try:
        record = run(steps, on_step=on_step)
    except Busy as error:
        report_unrecorded("busy", str(error), sender, version=steps.version)  # the run did not happen, so it alerts
        parser.exit(2, f"{error}\n")
    except StaleCheckout as error:  # run() records this as blocked; reported here too should it ever escape
        report_unrecorded("blocked", str(error), sender, version=steps.version)
        parser.exit(4, f"Daily run {steps.version} did not start: {error}\n")
    except BaseException as error:  # killed or crashed outside a step: its record, if saved, says interrupted
        report_unrecorded("interrupted", f"{type(error).__name__}: {error}", sender, version=steps.version,
                          so_far=so_far)
        raise
    # Alerts and the dashboard go by the recorded status; the exit status is for the scheduler.
    report(record, sender, event_store())
    if record["status"] == "succeeded":
        print(f"Daily run {record['version']} succeeded; serving it.")
        return
    step, reason = stopped(record)
    if record["status"] == "partial":  # alerted above; the new index is served, so the scheduler sees success
        print(f"Daily run {record['version']} served its index, but {step} was partial: {reason}")
        return
    if record["status"] == "blocked":
        parser.exit(4, f"Daily run {record['version']} did not start: {reason}\n")
    parser.exit(3 if record["status"] == "capped" else 1,
                f"Daily run {record['version']} {record['status']} at {step}: {reason.rstrip('.')}. "
                "The previous index is still served.\n")
