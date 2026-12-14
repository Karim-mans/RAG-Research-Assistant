"""The monitoring dashboard's API: use and quality figures read from the event store, for Karim only.

Every dashboard endpoint needs the password held in the server's secrets (RAG_API_DASHBOARD_PASSWORD), sent in the
X-Dashboard-Password header, never in the URL, where it would reach logs and history. Unset, the dashboard refuses
every request. The store is opened read-only, so nothing here can change it.
"""

from collections import defaultdict
from datetime import date, timedelta
import hmac
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .events import OUTCOMES, read_only_events

PASSWORD_HEADER = "X-Dashboard-Password"
REFUSED = "The dashboard needs its password."


def allowed(request: Request, password: str | None) -> bool:
    """Whether the request carries the password; compared in constant time, so timing reveals nothing of it."""
    given = request.headers.get(PASSWORD_HEADER, "")
    return bool(password) and hmac.compare_digest(given.encode(), password.encode())


def by_day(events: list[dict]) -> list[dict]:
    """Use and quality for each day from the first event to the last, days without events included: questions,
    visitors, returning visitors (seen on an earlier day) and the count of each outcome. Every event is a question
    asked, capped and failed ones included."""
    grouped = defaultdict(list)
    for event in events:
        grouped[event["day"]].append(event)
    seen, days = set(), []
    for day in _every_day(grouped):
        day_events = grouped.get(day, [])
        visitors = {event["visitor"] for event in day_events}
        outcomes = dict.fromkeys(OUTCOMES, 0)
        for event in day_events:
            outcomes[event["outcome"]] = outcomes.get(event["outcome"], 0) + 1
        days.append({"day": day, "questions": len(day_events), "visitors": len(visitors),
                     "returning_visitors": len(visitors & seen), "outcomes": outcomes})
        seen |= visitors
    return days


def _every_day(grouped) -> list[str]:
    """Every day from the first with events to the last, so a quiet day shows as zeros rather than missing."""
    if not grouped:
        return []
    first, last = date.fromisoformat(min(grouped)), date.fromisoformat(max(grouped))
    return [(first + timedelta(days=n)).isoformat() for n in range((last - first).days + 1)]


def add_dashboard(app: FastAPI, event_store: Path, password: str | None) -> None:
    """Add the dashboard's routes to the API. Kept here rather than in create_app, so later sections land in this file."""
    @app.get("/api/dashboard")
    def dashboard(request: Request):
        if not allowed(request, password):
            return JSONResponse({"status": "refused", "message": REFUSED}, status_code=401)
        return {"outcome_kinds": list(OUTCOMES), "days": by_day(read_only_events(event_store))}
