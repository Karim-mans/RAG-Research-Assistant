"""The public Explorer files as the API reads and serves them. On the server they are the published copy that the web
server hands out itself (scripts/deploy/publish.py); the route here serves a page opened with no web server in front."""

from datetime import date
import json
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse

from scripts.deploy.publish import is_public
from scripts.forecasts.file_format import BUDGETS, problems_in_index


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
        if not is_public(name):
            raise HTTPException(404)
        path = directory / name
        if directory.is_symlink() or path.is_symlink() or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="application/json", headers={"Cache-Control": "no-cache"})
