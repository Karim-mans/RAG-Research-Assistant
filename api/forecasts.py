"""Read only the public Explorer files in the same immutable bundle as the loaded index."""

import re

from fastapi import HTTPException
from fastapi.responses import FileResponse

from scripts.forecasts import SERIES

FILES = {"index.json", "cards.json", "documents.json", *(f"{series.code}.json" for series in SERIES)}


def mount_forecasts(app, directory):
    @app.api_route("/api/forecasts/{name}", methods=["GET", "HEAD"])
    def forecast_file(name: str):
        if name not in FILES and not re.fullmatch(r"report_[0-9]{4}_(0[1-9]|1[0-2])\.json", name):
            raise HTTPException(404)
        path = directory / name
        if directory.is_symlink() or path.is_symlink() or not path.is_file():
            raise HTTPException(404)
        headers = {"Cache-Control": "no-cache"}
        if name == "cards.json" and any(getattr(route, "path", None) == "/api/investigations" and "POST" in getattr(route, "methods", ())
                                        for route in app.routes):
            headers["X-Investigations"] = "available"
        return FileResponse(path, media_type="application/json", headers=headers)
