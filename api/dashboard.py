"""The monitoring dashboard's API: use, quality and money figures read from the event store, for Karim only.

Every dashboard endpoint needs the password held in the server's secrets (RAG_API_DASHBOARD_PASSWORD), sent in the
X-Dashboard-Password header, never in the URL, where it would reach logs and history. Unset, the dashboard refuses
every request. The store is opened read-only, so nothing here can change it.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import hmac
import json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun

from .events import OUTCOMES, read_only_day_totals, read_only_events, read_only_feedback

PASSWORD_HEADER = "X-Dashboard-Password"
REFUSED = "The dashboard needs its password."


def allowed(request: Request, password: str | None) -> bool:
    """Whether the request carries the password; compared in constant time, so timing reveals nothing of it."""
    given = request.headers.get(PASSWORD_HEADER, "")
    return bool(password) and hmac.compare_digest(given.encode(), password.encode())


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


def money(events: list[dict]) -> dict:
    """What a day's questions cost: the spend, the spend by model, and the cost per question that ran (a capped
    question or a run that raised has no cost and is not averaged in). unpriced_calls counts calls left out of the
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


def add_dashboard(app: FastAPI, event_store: Path, password: str | None, runs) -> None:
    """Add the dashboard's routes to the API. Kept here rather than in create_app, so later sections land in this file."""
    @app.get("/api/dashboard")
    def dashboard(request: Request):
        if not allowed(request, password):
            return JSONResponse({"status": "refused", "message": REFUSED}, status_code=401)
        events, feedback, today = read_only_events(event_store), read_only_feedback(event_store), utc_today()
        return {"outcome_kinds": list(OUTCOMES),
                "days": by_day(events, feedback, read_only_day_totals(event_store)),
                "today": {"day": today, **money([event for event in events if event["day"] == today])},
                "feedback": feedback}

    @app.get("/api/dashboard/feedback/export")
    def export_feedback(request: Request):
        if not allowed(request, password):
            return JSONResponse({"status": "refused", "message": REFUSED}, status_code=401)
        return Response(feedback_export(read_only_feedback(event_store), runs), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="feedback-{utc_today()}.json"'})
