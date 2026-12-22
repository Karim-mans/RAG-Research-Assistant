"""The public Explorer files as the API reads and serves them. On the server they are the published copy that the web
server hands out itself (scripts/deploy/publish.py); the routes here answer the same addresses for a page opened with no
web server in front."""

from datetime import date
import json
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse, JSONResponse

from scripts.briefing import published as briefings
from scripts.deploy.publish import FORECASTS, HEADLINES, METER, POINTER, STATUS, is_public, pointed
from scripts.forecasts.file_format import BUDGETS, problems_in_index
from scripts.forecasts.series import SERIES


class PublishedFiles:
    """The publications in the public folder, or with no such folder (local use) the served bundle's own files as the
    only one. The version is read each time, since a switch or rollback can move it."""

    def __init__(self, public: Path | None, bundle: Path):
        self.public, self.bundle = public, bundle

    def version(self):
        return pointed(self.public)["version"] if self.public else self.bundle.name

    def directory(self, version=None) -> Path | None:
        """The folder of a version (the current one by default), or None if it is gone or never was."""
        version = version or self.version()
        if not version or version.startswith("."):
            return None
        if self.public:
            directory = self.public / FORECASTS / version
        else:
            directory = self.bundle / FORECASTS if version == self.bundle.name else None
        return directory if directory and directory.is_dir() and not directory.is_symlink() else None


def forecast_freshness(directory: Path | None) -> dict:
    """Read once per loaded bundle, every series included (dates_shown leaves some out). A missing forecast index must not hide the publisher list."""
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


def dates_shown(freshness: dict, allowed) -> dict:
    """The dates for a visitor, and which series' observations are not shown."""
    dates = {code: day for code, day in freshness["observed_through"].items() if allowed.shows_observations(code)}
    return {**freshness, "latest_observation": max(dates.values(), default=None), "observed_through": dates,
            "not_shown": [series.code for series in SERIES if not allowed.shows_observations(series.code)]}


def mount_forecasts(app, published: PublishedFiles):
    def beside(name):
        path = published.public and published.public / name
        if not path or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="application/json", headers={"Cache-Control": "no-store"})

    @app.api_route(f"/api/{STATUS}", methods=["GET", "HEAD"])
    def section_status():
        """How the last nightly run went for each section of the pages (scripts/daily/sections.py)."""
        return beside(STATUS)

    @app.api_route(f"/api/{HEADLINES}", methods=["GET", "HEAD"])
    def outside_headlines():
        """Other outlets' headlines, for the pages only: no question or investigation reads them."""
        return beside(HEADLINES)

    @app.api_route(f"/api/{METER}", methods=["GET", "HEAD"])
    def news_meter():
        """The Oil and Gas pages' news meter (scripts/news_attention/meter.py)."""
        return beside(METER)

    @app.api_route("/api/briefings/{name}", methods=["GET", "HEAD"])
    def briefing_file(name: str):
        """A published briefing, an earlier version of one, or their list, from the public folder's copy
        (scripts/briefing/published.py): any other name answers as a day that never had a briefing."""
        if name != briefings.LIST and not briefings.DAY_NAME.fullmatch(name) and not briefings.VERSION_NAME.fullmatch(name):
            raise HTTPException(404)
        path = published.public and published.public / briefings.STORE / name
        if not path or path.is_symlink() or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="application/json", headers={"Cache-Control": "no-cache"})

    @app.get(f"/api/forecasts/{POINTER}")
    def pointer():
        if not (version := published.version()):
            raise HTTPException(404)
        return JSONResponse({"version": version}, headers={"Cache-Control": "no-store"})

    @app.api_route("/api/forecasts/{version}/{name}", methods=["GET", "HEAD"])
    def forecast_file(version: str, name: str):
        directory = published.directory(version)
        if directory is None or not is_public(name):
            raise HTTPException(404)
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="application/json", headers={"Cache-Control": "no-cache"})
