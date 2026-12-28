"""The format of forecasters.json and the check that every build and the page's fixture must pass. It reads only the
file. The format is described in docs/forecast-files.md."""

from datetime import date
from itertools import groupby, pairwise

from scripts.forecasts.file_format import (DATE, PERIOD, URL, YEAR, Nullable, Optional, count, flag, number,
                                           shape_problems, size_problems, text, true)

from .registry import FORECASTERS, PRICES

FILE = "forecasters.json"
FORMAT = "forecaster-figures/1"  # changes whenever a field changes meaning or is removed
BUDGET = {"bytes": 256_000, "gzipped": 32_000}

FIGURE = {"year": YEAR, "value": number, "locator": text, "available_from": DATE,
          # Another copy of a figure this edition gave before, with a different value.
          "corrected": Optional(true),
          "recorded_months": Optional(count),  # EIA's alone: how many of the year's months had already happened
          "contributors": Optional(count)}  # the survey's alone: how many forecasters gave a figure
EDITION = {"edition": PERIOD, "name": text, "published_on": DATE, "url": URL, "reissued": Optional(true), "figures": [FIGURE]}
FORECASTER = {"series_id": text, "name": text, "publication": text, "counted": flag, "note": Nullable(text),
              "read_on": Nullable(DATE), "editions": [EDITION]}
REAL_YEAR = {"year": YEAR, "value": number, "edition": PERIOD, "published_on": DATE, "url": URL}
SHAPE = {"format": text, "prices": [{
    "id": text, "label": text, "unit": text,
    "real": Nullable({"series_id": text, "years": [REAL_YEAR]}), "forecasters": [FORECASTER]}]}


def problems(data):
    """Everything wrong with the file, as messages naming the field; none for a good one."""
    if found := shape_problems(data, SHAPE):
        return found
    if data["format"] != FORMAT:
        found.append(f"format: {data['format']!r}, expected {FORMAT!r}")
    if [price["id"] for price in data["prices"]] != [price.id for price in PRICES]:
        return [*found, "prices: not the registry's, in its order"]
    for held, price in zip(data["prices"], PRICES, strict=True):
        found += [f"{price.id}: {problem}" for problem in price_problems(held, price)]
    return found + size_problems(FILE, data, BUDGET)


def price_problems(held, price):
    found = [f"{field}: {held[field]!r}, expected {getattr(price, field)!r}" for field in ("label", "unit")
             if held[field] != getattr(price, field)]
    known = {f.series: f for f in FORECASTERS if f.price == price.id}
    listed = [f["series_id"] for f in held["forecasters"]]
    if listed != [series for series in known if series in listed]:
        found.append(f"forecasters: {listed} are not the registry's, each once and in its order")
        return found
    if held["real"]:
        years = [y["year"] for y in held["real"]["years"]]
        if held["real"]["series_id"] != price.outcome or years != sorted(set(years)):
            found.append("real: another series, or its years are not in order")
        for year in held["real"]["years"]:
            if not _day(year["published_on"]) or year["published_on"] <= f"{year['year']}-12-31":
                found.append(f"real {year['year']}: published before the year was over")
    for forecaster in held["forecasters"]:
        expected = known[forecaster["series_id"]]
        for field in ("name", "publication", "counted", "note"):
            if forecaster[field] != getattr(expected, field):
                found.append(f"{expected.series}.{field}: differs from the registry's")
        order = [(e["edition"], e["published_on"]) for e in forecaster["editions"]]
        if len({edition for edition, _ in order}) != len(order) or order != sorted(order):
            found.append(f"{expected.series}: its editions are repeated or out of order")
        for edition in forecaster["editions"]:
            found += [f"{expected.series} {edition['edition']}: {problem}"
                      for problem in edition_problems(edition, expected, price)]
    return found


def edition_problems(edition, forecaster, price):
    if not _day(edition["published_on"]):
        return [f"{edition['published_on']} is no day"]
    found = []
    figures = edition["figures"]
    if [f["year"] for f in figures] != sorted(f["year"] for f in figures):
        found.append("its years are out of order")
    for year, copies in groupby(figures, key=lambda f: f["year"]):
        copies = list(copies)
        if copies[0]["available_from"] != edition["published_on"] or "corrected" in copies[0]:
            found.append(f"{year}: the first copy counts from the edition's publication")
        for before, after in pairwise(copies):
            if "corrected" not in after or after["available_from"] <= before["available_from"]:
                found.append(f"{year}: a second copy is not marked as corrected, or is no later than the first")
        for figure in copies:
            if not _day(figure["available_from"]) or figure["available_from"] > f"{year}-12-31":
                found.append(f"{year}: a figure from after the year was over")
            if not price.lowest <= figure["value"] <= price.highest:
                found.append(f"{year}: {figure['value']} is no plausible price")
            if ("recorded_months" in figure) != (forecaster.source == "eia_steo") or figure.get("recorded_months", 0) > 11:
                found.append(f"{year}: recorded_months is EIA's alone, and a year with all twelve is no forecast")
            if ("contributors" in figure) != (forecaster.source == "ecb_spf"):
                found.append(f"{year}: contributors is the ECB survey's alone")
    return found


def _day(text):
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None
