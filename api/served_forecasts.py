"""Investigations follow the Explorer files the API serves, not the archive alone.

The archive's forecast values can run ahead of the served files: a night whose Explorer build failed serves the new
index with the previous night's forecast files, while the archive already holds what that night collected or
rebuilt. A visitor can only see, and so only ask about, what the served files show, and a saved explanation is
reused by its figures. So an investigation is accepted only for a change the served files list, with the same two
cells, values and release dates as the archive gives: the figures the run states, its cutoff and the explanation it
saves then match what the page shows.

Each series file is read once per version of it (by size and modification time) and kept only as the few keys this
check needs, a small fraction of the file.
"""

import json
import threading

from scripts.forecasts.investigation import NotInvestigable

NOT_SERVED = "This site serves no forecast files, so there is no change to investigate."
NOT_LISTED = "The forecast files this site serves list no such change."
OUTDATED = ("The forecast figures for this change were updated after the Explorer's files were published. "
            "It can be investigated once the files are refreshed.")


class Outdated(Exception):
    """The served files list the change, but with figures other than the archive's."""


class ServedForecasts:
    def __init__(self, served_directory):
        self.served_directory = served_directory  # a function: the folder served now, or None
        self.lock = threading.Lock()
        self.kept = {}  # series file name -> (its size and modification time, its summary)

    def check(self, investigation):
        """Raise NotInvestigable when the served files do not list the change, Outdated when they list it with other
        figures than the investigation's (read from the archive)."""
        summary = self.summary(investigation.change.series_id)
        change = investigation.change
        if change.kind == "forecast_error":
            listed = change.to_edition in summary["errors"].get((change.from_edition, change.target_period), ())
        else:
            listed = (change.target_period, change.from_edition, change.to_edition, change.kind) in summary["changes"]
        if not listed:
            raise NotInvestigable(NOT_LISTED)
        for figure in investigation.figures:
            served = summary["editions"].get(figure.edition)
            shown = served and served["values"].get(figure.target_period)
            if not shown or (served["released_on"], served["file_name"], served["sheet"], *shown) != (
                    figure.released_on, figure.file_name, figure.sheet, figure.value, figure.cell):
                raise Outdated(OUTDATED)

    def summary(self, series_id):
        # One version for both files, whatever is published between reading them.
        directory = self.served_directory()
        if not directory:
            raise NotInvestigable(NOT_SERVED)
        try:
            index = json.loads((directory / "index.json").read_text(encoding="utf-8"))
            name = next(entry["file"] for entry in index["series"] if entry["id"] == series_id)
            path = directory / name
            if path.parent != directory:
                raise ValueError(name)
            stat = path.stat()
            stamp = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
            with self.lock:
                kept = self.kept.get(name)
            if kept and kept[0] == stamp:
                return kept[1]
            summary = summarize(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError, StopIteration):
            raise NotInvestigable(NOT_SERVED) from None
        with self.lock:
            self.kept[name] = (stamp, summary)
        return summary


def summarize(data):
    """The keys of one series file that an investigation is checked against."""
    errors = {}
    for error in data["errors"]:
        errors[(error["edition"], error["period"])] = {error["latest"]["edition"], error["first_reported"]["edition"]}
    return {
        "editions": {edition["edition"]: {"released_on": edition["released_on"], "file_name": edition["file_name"],
                                          "sheet": edition["sheet"],
                                          "values": {v["period"]: (v["value"], v["cell"]) for v in edition["values"]}}
                     for edition in data["editions"]},
        "changes": {(c["period"], c["from_edition"], c["to_edition"], c["kind"]) for c in data["changes"]},
        "errors": errors,
    }
