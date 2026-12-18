"""Read only the public Explorer files in the same immutable bundle as the loaded index."""

from datetime import date
import json
from pathlib import Path
import re

from fastapi import HTTPException
from fastapi.responses import FileResponse

from scripts.forecasts import SERIES
from scripts.forecasts.file_format import BUDGETS, problems_in_index

FILES = {"index.json", "cards.json", "documents.json", *(f"{series.code}.json" for series in SERIES)}


def forecast_freshness(directory: Path | None) -> dict:
    """Read once per loaded bundle. A missing forecast index must not hide the publisher list."""
    unavailable = {"newest_edition": None, "latest_observation": None, "observed_through": {}}
    if directory is None:
        return unavailable
    path = directory / "index.json"
    try:
        if directory.is_symlink() or path.is_symlink() or not path.is_file():
            return unavailable
        if path.stat().st_size > BUDGETS["index"]["bytes"]:
            return unavailable
        index = json.loads(path.read_text(encoding="utf-8"))
        if problems_in_index(index):
            return unavailable
        # A weekly storage observation can predate both daily prices.
        dates = {row["id"]: date.fromisoformat(day).isoformat() for row in index["series"]
                 if (day := row["updated"]["observed_through"])}
    except (OSError, ValueError, RecursionError):
        return unavailable
    return {"newest_edition": index["newest_edition"], "latest_observation": max(dates.values(), default=None),
            "observed_through": dates}


def mount_forecasts(app, directory):
    @app.api_route("/api/forecasts/{name}", methods=["GET", "HEAD"])
    def forecast_file(name: str):
        if name not in FILES and not re.fullmatch(r"report_[0-9]{4}_(0[1-9]|1[0-2])\.json", name):
            raise HTTPException(404)
        path = directory / name
        if directory.is_symlink() or path.is_symlink() or not path.is_file():
            raise HTTPException(404)
        headers = {"Cache-Control": "no-cache"}
        if name in ("cards.json", "index.json"):
            endpoints = {route.path for route in app.routes if "POST" in (getattr(route, "methods", None) or ())}
            if name == "cards.json" and "/api/investigations" in endpoints:
                headers["X-Investigations"] = "available"
            if name == "index.json" and "/api/investigations/follow-up" in endpoints:
                headers["X-Investigations"] = "follow-up"
        return FileResponse(path, media_type="application/json", headers=headers)
