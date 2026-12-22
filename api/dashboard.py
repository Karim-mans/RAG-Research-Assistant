"""The monitoring dashboard's API: use, quality and money figures read from the event store, for Karim only.

Every dashboard endpoint needs the password held in the server's secrets (RAG_API_DASHBOARD_PASSWORD), sent in the
X-Dashboard-Password header, never in the URL, where it would reach logs and history. Unset, the dashboard refuses
every request. Five wrong passwords within ten minutes lock it for ten minutes, for everyone, the right password
included (`Lockout`). The store is opened read-only, so nothing here can change it.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import hmac
import json
import logging
import math
from pathlib import Path
from statistics import median
import threading
from time import monotonic

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from scripts.briefing import published, publishing, trials
from scripts.dated_events.nightly import waiting_events
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun

from .events import (MCP_KINDS, MCP_OUTCOMES, OUTCOMES, read_only_day_totals, read_only_events, read_only_feedback,
                     read_only_health, read_only_ingestion, read_only_mcp_calls)

logger = logging.getLogger(__name__)

PASSWORD_HEADER = "X-Dashboard-Password"
REFUSED = "The dashboard needs its password."
LOCKED = "Too many wrong passwords. The dashboard is locked for a few minutes; try again later."
WRONG_PASSWORDS = 5  # within GUESS_WINDOW_SECONDS lock the dashboard (Karim's default, 2026-12-14)
GUESS_WINDOW_SECONDS = 10 * 60
LOCKOUT_SECONDS = 10 * 60


def allowed(request: Request, password: str | None) -> bool:
    """Whether the request carries the password; compared in constant time, so timing reveals nothing of it."""
    given = request.headers.get(PASSWORD_HEADER, "")
    return bool(password) and hmac.compare_digest(given.encode(), password.encode())


class Lockout:
    """Counts wrong passwords across every visitor, so a guesser who changes address gains nothing; the cost is that a
    guesser can keep Karim out too, of this page only. Kept in memory: the API is one process, and a restart, which
    clears it, is no faster than waiting."""

    def __init__(self):
        self.wrong, self.until, self.lock = [], 0.0, threading.Lock()

    def locked(self) -> bool:
        with self.lock:
            return monotonic() < self.until

    def wrong_password(self) -> None:
        with self.lock:
            now = monotonic()
            self.wrong = [at for at in self.wrong if now - at < GUESS_WINDOW_SECONDS] + [now]
            if len(self.wrong) >= WRONG_PASSWORDS:
                self.wrong, self.until = [], now + LOCKOUT_SECONDS
                # No address and no password: only that it happened.
                logger.warning("Dashboard locked for %d minutes after %d wrong passwords.", LOCKOUT_SECONDS // 60,
                               WRONG_PASSWORDS)


def by_day(events: list[dict], feedback=(), totals=None) -> list[dict]:
    """Use and quality for each day from the first event to the last, days without events included: questions,
    visitors, returning visitors (seen on an earlier day), the count of each outcome and of feedback given. Every
    event is a question asked, capped and failed ones included. A day in totals was reduced to counts after 90 days
    and is shown as it was kept; its visitor IDs are gone, so a visitor back later counts as new."""
    grouped, given, totals = defaultdict(list), defaultdict(int), totals or {}
    for event in events:
        grouped[event["day"]].append(event)
    for item in feedback:
        given[item["at"][:10]] += 1
    seen, days = set(), []
    for day in _every_day({**grouped, **given, **totals}):
        day_events = [] if day in totals else grouped.get(day, [])
        visitors = {event["visitor"] for event in day_events}
        outcomes = dict.fromkeys(OUTCOMES, 0)
        for event in day_events:
            outcomes[event["outcome"]] = outcomes.get(event["outcome"], 0) + 1
        figures = {"day": day, "questions": len(day_events), "visitors": len(visitors),
                   "returning_visitors": len(visitors & seen), "outcomes": outcomes, **money(day_events),
                   "feedback": given.get(day, 0)}
        # A kept day is shown as kept; a figure added to the dashboard since reads as zero for it.
        days.append({**figures, **totals[day]} if day in totals else figures)
        seen |= visitors
    return days


def mcp_by_day(calls: list[dict], totals=None) -> list[dict]:
    """The MCP server's line, apart from the site's questions: for each day from the first call to the last, the calls
    by kind and outcome, the callers (anonymised IDs), the refusals (screened or capped) and the spend. A day in
    totals was reduced to counts after 90 days and is shown as it was kept."""
    grouped, totals = defaultdict(list), totals or {}
    for call in calls:
        grouped[call["day"]].append(call)
    days = []
    for day in _every_day({**grouped, **totals}):
        if day in totals:
            days.append(totals[day])
            continue
        day_calls = grouped.get(day, [])
        by_kind, outcomes = dict.fromkeys(MCP_KINDS, 0), dict.fromkeys(MCP_OUTCOMES, 0)
        for call in day_calls:
            by_kind[call["kind"]] = by_kind.get(call["kind"], 0) + 1
            outcomes[call["outcome"]] = outcomes.get(call["outcome"], 0) + 1
        days.append({"day": day, "calls": len(day_calls), "callers": len({call["caller"] for call in day_calls}),
                     "by_kind": by_kind, "outcomes": outcomes, "refusals": outcomes["screened"] + outcomes["capped"],
                     "spend_usd": round(sum(call["cost_usd"] or 0 for call in day_calls), 6)})
    return days


def money(events: list[dict]) -> dict:
    """What a day's questions cost: the spend, the spend by model, and the cost per question that ran (a capped
    question has no cost and is not averaged in; a run that raised has what it spent before). unpriced_calls counts calls left out of the
    spend because neither the gateway nor a price list gave them a cost."""
    costed = [event for event in events if event["cost_usd"] is not None]
    spend = round(sum(event["cost_usd"] for event in costed), 6)
    by_model = defaultdict(float)
    for event in costed:
        for model, dollars in event["cost_by_model"].items():
            by_model[model] += dollars
    return {"spend_usd": spend, "questions_costed": len(costed),
            "cost_per_question_usd": round(spend / len(costed), 6) if costed else None,
            "spend_by_model": {model: round(dollars, 6) for model, dollars in sorted(by_model.items())},
            "unpriced_calls": sum(event["unpriced_calls"] or 0 for event in costed)}


def waits(seconds: list[float]) -> dict:
    """How many waits, their median and the slow case: the 95th percentile by nearest rank, so it is a real wait."""
    if not seconds:
        return {"count": 0, "median_seconds": None, "p95_seconds": None}
    ordered = sorted(seconds)
    return {"count": len(ordered), "median_seconds": median(ordered),
            "p95_seconds": ordered[math.ceil(0.95 * len(ordered)) - 1]}


def speed(events: list[dict]) -> dict:
    """How long visitors waited, over every run that ran (a capped question or a run that raised has no wait), and
    how long each kind of step took (model call or search), counting each step of each run."""
    ran = [event for event in events if event["seconds"] is not None]
    by_step = defaultdict(list)
    for event in ran:
        for step in event["steps"]:
            by_step[step["step"]].append(step["seconds"])
    return {"overall": waits([event["seconds"] for event in ran]),
            "steps": {step: waits(seconds) for step, seconds in sorted(by_step.items())}}


def throughput(events: list[dict]) -> dict:
    """Questions asked (capped ones included, as on the daily rows) a day and an hour, averaged over every day from
    the first event to the last, and the busiest clock hour."""
    days = len(_every_day({event["day"] for event in events}))
    hours = defaultdict(int)
    for event in events:
        hours[event["at"][:13]] += 1  # `at` is ISO in UTC: its first 13 characters are the hour
    busiest = max(sorted(hours), key=hours.get, default=None)
    return {"questions": len(events), "days": days,
            "per_day": round(len(events) / days, 3) if days else None,
            "per_hour": round(len(events) / (days * 24), 3) if days else None,
            "busiest_hour": {"hour": busiest, "questions": hours[busiest]} if busiest else None}


def that_ran(events: list[dict]) -> list[dict]:
    """The questions that reached a run: a capped one was turned away before it ran."""
    return [event for event in events if event["outcome"] != "capped"]


def error_rate(events: list[dict]) -> dict:
    """The share of runs that failed. A capped question never ran, so it is neither a run nor an error."""
    ran = that_ran(events)
    errors = sum(event["outcome"] == "error" for event in ran)
    return {"ran": len(ran), "errors": errors, "error_rate": round(errors / len(ran), 3) if ran else None}


def uptime(checks: list[dict]) -> dict:
    """The share of recorded health checks that passed, and the last check, so a silence (no checks lately) shows."""
    passed = sum(check["ok"] for check in checks)
    last = checks[-1] if checks else None
    return {"checks": len(checks), "passed": passed, "uptime": round(passed / len(checks), 4) if checks else None,
            "last_check": last and last["at"], "last_ok": last and last["ok"]}


CITED = ("cited_answer", "evidence_gap")  # an evidence gap is a cited answer with a gap line


def routing(events: list[dict]) -> dict:
    """How often a run escalated to the stronger model, by why (citation_repair or retry), and how many of those runs
    ended in a cited answer."""
    ran = that_ran(events)
    escalated = [event for event in ran if event["escalated"]]
    by_reason = defaultdict(lambda: {"escalated": 0, "cited": 0})
    for event in escalated:
        by_reason[event["escalated"]]["escalated"] += 1
        by_reason[event["escalated"]]["cited"] += event["outcome"] in CITED
    return {"ran": len(ran), "escalated": len(escalated),
            "cited": sum(event["outcome"] in CITED for event in escalated),
            "by_reason": dict(sorted(by_reason.items()))}


RECENT_FAILURES = 10
MEASURED_RUNS = 5


def ingestion(runs: list[dict]) -> dict:
    """The last daily ingestion run that started, with what it added per source, and the latest runs that did not
    succeed (failed, capped, busy, interrupted, blocked...), newest first. A busy run never started (another held the
    archive), so it is listed as a failure but does not hide the last run that did; the last run, if it failed, is
    also the first failure. Then what each step of the latest measured runs took, newest first; a run that never
    reached a step has nothing to measure."""
    measured = [{"version": run["version"], "started_at": run["started_at"], "status": run["status"],
                 **run["measurements"]} for run in reversed(runs) if (run["measurements"] or {}).get("steps")]
    runs = [{key: value for key, value in run.items() if key != "measurements"} for run in runs]
    started = [run for run in runs if run["started_at"]]
    failures = [run for run in reversed(runs) if run["status"] != "succeeded"]
    return {"last": started[-1] if started else None, "failures": failures[:RECENT_FAILURES],
            "measured_runs": measured[:MEASURED_RUNS]}


def utc_today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _every_day(grouped) -> list[str]:
    """Every day from the first with events to the last, so a quiet day shows as zeros rather than missing."""
    if not grouped:
        return []
    first, last = date.fromisoformat(min(grouped)), date.fromisoformat(max(grouped))
    return [(first + timedelta(days=n)).isoformat() for n in range((last - first).days + 1)]


def feedback_export(feedback: list[dict], runs) -> str:
    """Each piece of feedback with the saved run it is about and the retry's saved run, if one was saved, as one JSON
    file to turn into graded examples. Runs are the saved-run rows, so load_feedback_export reads them back whole."""
    def row(run_id):
        entry = runs.find(run_id) if run_id else None
        return entry.run.to_row() if entry and entry.run else None
    return json.dumps({"feedback": [{**item, "run": row(item["run_id"]), "retry_run": row(item["retry_run_id"])}
                                    for item in feedback]}, ensure_ascii=False, indent=1)


def load_feedback_export(text: str) -> list[dict]:
    """A feedback export read back, each run as a SavedRun."""
    def run(row):
        return SavedRun.from_row(row) if row else None
    return [{**item, "run": run(item["run"]), "retry_run": run(item["retry_run"])}
            for item in json.loads(text)["feedback"]]


def briefing_trials(store: Path, archive: Path, bundle_root: Path | None) -> dict:
    """Whether briefings are published, and every night's trial from the private briefing store
    (scripts/briefing/trials.py). Without a bundle root (local use) nothing is published."""
    return {"publishing": publishing.described(bundle_root) if bundle_root else "off",
            # Published files the public copy leaves out because they are not whole briefings.
            "skipped": published.skipped(bundle_root) if bundle_root else [],
            "trials": trials.trials(store, root=bundle_root, archive=archive)}


def add_dashboard(app: FastAPI, event_store: Path, password: str | None, runs, spend_against_cap, archive: Path,
                  bundle_root: Path | None = None) -> None:
    """Add the dashboard's routes to the API. Kept here rather than in create_app, so later sections land in this file."""
    lockout = Lockout()
    # The daily run's briefing store (scripts/daily/run.py Paths.briefings), beside the archive.
    briefing_store = Path(archive).parent / "briefings"

    def refusal(request: Request) -> JSONResponse | None:
        """The reply to a request the dashboard turns away, or None to let it in. While locked even the right password
        is refused. A request with no password at all is not a guess and is not counted."""
        if lockout.locked():
            return JSONResponse({"status": "locked", "message": LOCKED}, status_code=429)
        if allowed(request, password):
            return None
        if request.headers.get(PASSWORD_HEADER):
            lockout.wrong_password()
        return JSONResponse({"status": "refused", "message": REFUSED}, status_code=401)

    @app.get("/api/dashboard")
    def dashboard(request: Request):
        if refused := refusal(request):
            return refused
        events, feedback, today = read_only_events(event_store), read_only_feedback(event_store), utc_today()
        return {"outcome_kinds": list(OUTCOMES),
                "days": by_day(events, feedback, read_only_day_totals(event_store)),
                "today": {"day": today, **money([event for event in events if event["day"] == today])},
                # Today's spend as the cap counts it: feedback's investigations and retries and MCP calls included.
                "spend_cap": spend_against_cap(),
                "speed": speed(events),
                "service": {"throughput": throughput(events), "errors": error_rate(events),
                            "uptime": uptime(read_only_health(event_store))},
                "routing": routing(events), "ingestion": ingestion(read_only_ingestion(event_store)),
                "feedback": feedback,
                # Dated events no visitor sees until Karim accepts them (scripts/dated_events).
                "events": waiting_events(archive),
                # Briefing trials, private until publishing is on, and the publishing setting itself.
                "briefings": briefing_trials(briefing_store, archive, bundle_root),
                "mcp": {"kinds": list(MCP_KINDS), "outcome_kinds": list(MCP_OUTCOMES),
                        "days": mcp_by_day(read_only_mcp_calls(event_store),
                                           read_only_day_totals(event_store, "mcp_day_totals"))}}

    @app.post("/api/dashboard/briefings/{night}/mark")
    async def mark_trial(night: str, request: Request):
        """Karim's mark on one night's trial: {"good": true or false, "reason": "..."}, kept in the private store."""
        if refused := refusal(request):
            return refused
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return JSONResponse({"status": "refused", "message": "Send the mark as a JSON object."}, status_code=422)
        try:
            saved = trials.mark(briefing_store, night, good=body.get("good"),
                                reason=body.get("reason"))
        except trials.NoSuchTrial:
            return JSONResponse({"status": "not_found", "message": "No trial was made that night."}, status_code=404)
        except ValueError as error:
            return JSONResponse({"status": "refused", "message": str(error)}, status_code=422)
        return {"status": "saved", "mark": saved}

    @app.get("/api/dashboard/feedback/export")
    def export_feedback(request: Request):
        if refused := refusal(request):
            return refused
        return Response(feedback_export(read_only_feedback(event_store), runs), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="feedback-{utc_today()}.json"'})
