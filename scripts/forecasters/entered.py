"""The forecasts entered by hand, Australia's and the IMF's (entered.json beside this): no code here visits either
publisher. figures() checks the file and gives each figure as a row of the archive's forecaster_figures table."""

import hashlib
import json
from pathlib import Path

from scripts.forecasts.file_format import DATE, PERIOD, URL, YEAR, number, one_of, shape_problems, text

from .file_format import edition_problems
from .registry import BY_SERIES, PRICE_BY_ID

FILE = Path(__file__).with_name("entered.json")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December")
BY_HAND = ("AU_REQ_BRENT", "IMF_WEO_OIL")  # Australia's site drops scripted downloads; the IMF bans bulk ones
FIGURE = {"year": YEAR, "value": number, "locator": text}
EDITION = {"edition": PERIOD, "name": text, "published_on": DATE, "url": URL, "read_on": DATE, "figures": [FIGURE]}
# Stated in the file for each series, so whoever adds an edition says what was read. A figure is a calendar year's
# average in nominal dollars: July to June years and real prices, which Australia also prints, are never taken.
SHAPE = {"series": [{"series_id": text, "years": one_of("calendar"), "prices": one_of("nominal"), "editions": [EDITION]}]}


class EnteredError(ValueError):
    """The file of hand-entered figures has a fault, so none of it is taken."""


def figures(path=FILE):
    """Every figure in the file as a forecaster_figures row (sha256 fingerprints the row, as no publisher file is kept).
    Raises EnteredError naming every fault, and then gives none."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if found := shape_problems(data, SHAPE):
        raise EnteredError(f"{path}: " + "; ".join(found))
    listed = [series["series_id"] for series in data["series"]]
    found += [f"{each}: given twice" for each in sorted({each for each in listed if listed.count(each) > 1})]
    for series in data["series"]:
        if series["series_id"] not in BY_HAND:
            found.append(f"{series['series_id']}: not a series entered by hand ({', '.join(BY_HAND)})")
            continue
        forecaster = BY_SERIES[series["series_id"]]
        order = [(e["edition"], e["published_on"]) for e in series["editions"]]
        if len({edition for edition, _ in order}) != len(order) or order != sorted(order):
            found.append(f"{forecaster.series}: its editions are repeated or out of order")
        for edition in series["editions"]:
            found += [f"{forecaster.series} {edition['edition']}: {problem}" for problem in _edition_problems(edition)]
            found += [f"{forecaster.series} {edition['edition']}: {problem}"
                      for problem in edition_problems(_as_published(edition), forecaster, PRICE_BY_ID[forecaster.price])]
    if found:
        raise EnteredError(f"{path}: " + "; ".join(found))
    rows = []
    for series in data["series"]:
        for edition in series["editions"]:
            for figure in edition["figures"]:
                row = {"source_id": BY_SERIES[series["series_id"]].source, "series_id": series["series_id"],
                       "edition": edition["edition"], "edition_name": edition["name"], "target_year": figure["year"],
                       "copy": 1, "value": figure["value"], "contributors": None,
                       "published_on": edition["published_on"], "available_from": edition["published_on"],
                       "url": edition["url"], "locator": figure["locator"], "retrieved_at": edition["read_on"]}
                row["sha256"] = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
                rows.append(row)
    return rows


def _edition_problems(edition):
    """What the published file cannot see: the edition is named for its month, and published and read after it began."""
    year, month = edition["edition"].split("-")
    found = []
    if edition["name"] != f"{MONTHS[int(month) - 1]} {year}":
        found.append(f"{edition['name']!r} is not the name of {edition['edition']}")
    if edition["published_on"] < f"{edition['edition']}-01":
        found.append("published before its month")
    if edition["read_on"] < edition["published_on"]:
        found.append("read before it was published")
    return found


def _as_published(edition):
    """The edition as forecasters.json holds it, for the checks that file must pass."""
    figures = [{**figure, "available_from": edition["published_on"]} for figure in edition["figures"]]
    return {"edition": edition["edition"], "name": edition["name"], "published_on": edition["published_on"],
            "url": edition["url"], "figures": figures}
