"""The format of the forecast data files, and the checks every build and the frontend's fixture files must pass.

Each build checks what it wrote and keeps nothing that fails. The checks read only the files: every field the format
requires is present, nothing is null where a value is required, units and periods are the series' own, every value
names its cell, every reference to a value or an error points at one the file holds, every calculated number agrees
with the cells it names, and each file is within its size budget. The format is described in docs/forecast-files.md.
The checks recompute the calculations from the files' own values on purpose, apart from changes.py and accuracy.py,
so a mistake in those modules is caught rather than repeated.
"""

from datetime import date
import gzip
from itertools import pairwise
import json
import math
from pathlib import Path
import re

from scripts.ingestion.collectors.eia_api import FEEDS
from scripts.retrieval import refs

from .accuracy import BANDS, OUTCOMES, months_between
from .changes import KINDS, TABLE_2_UNITS, weights
from .series import SERIES
from .steo import publication_key

FORMAT = "steo-forecast-files/1"  # changes whenever a field changes meaning or is removed

# The daily or weekly history of a series has a file of its own, named after EIA's data API series. The Explorer's files
# neither hold nor name it, so it can be taken off the site alone (scripts/deploy/permitted.py).
OBSERVATIONS_FORMAT = "observation-files/1"
# Only a series that a page draws has one, since its whole history is public there. Publishing leaves out any other such
# file a bundle holds.
DRAWN = ("RNGWHHD", "RBRTE", "RWTC", "NW2_EPG0_SWO_R48_BCF")
OBSERVATION_FILES = {f"{feed.api_series}.json": feed for feed in FEEDS if feed.api_series in DRAWN}

# How each yearly rule makes a year, as the page labels the calculated figure (EIA's own may differ).
YEARLY_LABELS = {"mean": "Calculated: mean of the twelve months", "sum": "Calculated: sum of the twelve months",
                 "december": "Calculated: the December (end-of-year) value"}

# What a phone downloads (the site gzips JSON) and what it parses; see docs/forecast-files.md for the sizes today.
BUDGETS = {"series": {"bytes": 768_000, "gzipped": 64_000}, "index": {"bytes": 32_000, "gzipped": 4_000},
           "observations": {"bytes": 96_000, "gzipped": 16_000}}

# Calculated numbers are written to ten significant digits, so they agree with their cells to about this fraction.
TOLERANCE = 1e-9


def dump(data):
    """Compact JSON with keys in the order written, so the same archive gives the same bytes."""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"


class Nullable:
    """A field the format lets be null, such as the figure of an incomplete year."""

    def __init__(self, shape):
        self.shape = shape


class Optional:
    """A field the format lets be absent, as it is from files built before the field existed."""

    def __init__(self, shape):
        self.shape = shape


def matches(pattern, name):
    regex = re.compile(pattern)
    return lambda v: None if isinstance(v, str) and regex.fullmatch(v) else f"{v!r} is not {name}"


def number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return f"{v!r} is not a number"


def count(v):
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        return f"{v!r} is not a count"


def text(v):
    if not isinstance(v, str) or not v:
        return f"{v!r} is not text"


def flag(v):
    if not isinstance(v, bool):
        return f"{v!r} is not true or false"


def true(v):
    if v is not True:
        return f"{v!r} is not true"


def one_of(*allowed):
    return lambda v: None if v in allowed else f"{v!r} is not one of {', '.join(allowed)}"


PERIOD = matches(r"\d{4}-(0[1-9]|1[0-2])", "a month (YYYY-MM)")
DATE = matches(r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", "a date (YYYY-MM-DD)")
YEAR = matches(r"\d{4}", "a year")
CELL = matches(r"[A-Z]{1,3}[1-9]\d*", "a cell")
URL = matches(r"https://\S+", "an https link")


def own_passage_ref(v):
    """A passage's own ref (P2239.page-3.1), not an expansion of one."""
    parsed = isinstance(v, str) and refs.parse(v)
    if not parsed or parsed.expansion:
        return f"{v!r} is not a passage ref"

EDITION_ENTRY = {"edition": PERIOD, "released_on": DATE, "file_name": text, "url": URL}
OUTCOME_REF = {"edition": PERIOD, "value": number}
SCORED = {"edition": PERIOD, "error": number, "percentage_error": Nullable(number)}
BAND = {"band": one_of(*(name for name, _, _ in BANDS)), "count": count, "editions": count, "target_periods": count,
        "evaluation_period": Nullable({"from": PERIOD, "through": PERIOD}), "mean_error": Nullable(number),
        "mean_absolute_percentage_error": Nullable(number), "percentage_count": count, "thin": flag,
        "min_target_periods": count, "forecasts": [[PERIOD, PERIOD]], "periods_differ_between_bands": flag}
SERIES_FILE = {
    "format": text,
    "series": {"id": text, "label": text, "unit": text, "sheet": text, "yearly_rule": text, "yearly_label": text},
    "updated": {"edition": Nullable(PERIOD), "observed_through": Nullable(DATE)},
    "editions": [{**EDITION_ENTRY, "sheet": text, "history_through": Nullable(PERIOD),
                  "values": [{"period": PERIOD, "value": number, "cell": CELL}], "report_url": Nullable(URL),
                  "passages": [{"ref": own_passage_ref, "locator": text, "url": URL}],
                  "reissued": Optional(true)}],
    "outcomes": [{"period": PERIOD, "latest": OUTCOME_REF, "first_reported": OUTCOME_REF}],
    "latest_observations": [{"date": DATE, "frequency": one_of("daily", "weekly"), "value": number,
                             "request": text}],
    "changes": [{"period": PERIOD, "from_edition": PERIOD, "to_edition": PERIOD,
                 "kind": one_of(*KINDS.values()), "size": number}],
    "yearly": [{"edition": PERIOD, "year": YEAR, "complete": flag, "value": Nullable(number), "missing": [PERIOD],
                "history_months": count, "months": [PERIOD],
                "reported": Nullable({"value": number, "unit": text, "locator": text, "url": URL})}],
    "yearly_changes": [{"year": YEAR, "from_edition": PERIOD, "to_edition": PERIOD, "from_value": number,
                        "to_value": number, "total": number,
                        "parts": {kind: number for kind in KINDS.values()}}],
    "errors": [{"edition": PERIOD, "period": PERIOD, "horizon": count, "latest": SCORED, "first_reported": SCORED}],
    "accuracy": {"latest": [BAND], "first_reported": [BAND]},
}
INDEX_FILE = {
    "format": text, "built_at": text, "newest_edition": Nullable(PERIOD), "editions": [EDITION_ENTRY],
    "series": [{"id": text, "label": text, "unit": text, "file": text,
                "updated": {"edition": Nullable(PERIOD), "observed_through": Nullable(DATE)}}],
}

OBSERVATIONS_FILE = {
    "format": text, "series": {"id": text, "explorer_series": text, "unit": text, "frequency": one_of("daily", "weekly")},
    "observed_through": DATE, "published_by": Nullable(DATE), "request": text,
    "values": [{"date": DATE, "value": number}],
}


def at(path, key):
    return f"{path}[{key}]" if isinstance(key, int) else f"{path}.{key}" if path else key


def shape_problems(data, shape, path=""):
    """Where `data` departs from `shape`: a missing or unexpected field, a null where a value is required, or a value
    of the wrong kind."""
    if isinstance(shape, Nullable):
        return [] if data is None else shape_problems(data, shape.shape, path)
    if isinstance(shape, Optional):
        return shape_problems(data, shape.shape, path)  # it is there: a dict lets it be absent, below
    if isinstance(shape, dict):
        if not isinstance(data, dict):
            return [f"{path or 'file'}: {data!r} is not an object"]
        found = [f"{path or 'file'}: lacks {key}" for key, part in shape.items()
                 if key not in data and not isinstance(part, Optional)]
        found += [f"{path or 'file'}: unexpected {key}" for key in data if key not in shape]
        for key in shape:
            if key in data:
                found += shape_problems(data[key], shape[key], at(path, key))
        return found
    if isinstance(shape, list):
        if not isinstance(data, list):
            return [f"{path}: {data!r} is not a list"]
        if len(shape) > 1:  # a fixed-length pair, such as (edition, target period)
            if len(data) != len(shape):
                return [f"{path}: {data!r} is not a pair"]
            return [p for n, (item, part) in enumerate(zip(data, shape)) for p in shape_problems(item, part, at(path, n))]
        return [p for n, item in enumerate(data) for p in shape_problems(item, shape[0], at(path, n))]
    problem = shape(data)
    return [f"{path}: {problem}"] if problem else []


def close(found, expected, scale):
    return abs(found - expected) <= TOLERANCE * max(1.0, abs(scale))


def size_problems(name, data, budget):
    raw = dump(data).encode()
    zipped = len(gzip.compress(raw, mtime=0))
    found = [f"{name}: {len(raw)} bytes, over the budget of {budget['bytes']}"] if len(raw) > budget["bytes"] else []
    if zipped > budget["gzipped"]:
        found.append(f"{name}: {zipped} bytes gzipped, over the budget of {budget['gzipped']}")
    return found


def problems_in_index(index):
    found = shape_problems(index, INDEX_FILE)
    if found:
        return found
    if index["format"] != FORMAT:
        found.append(f"format: {index['format']!r}, expected {FORMAT!r}")
    editions = [e["edition"] for e in index["editions"]]
    if editions != sorted(set(editions)):
        found.append("editions: not one per edition in edition chronology")
    for entry in index["editions"]:
        try:
            date.fromisoformat(entry["released_on"])
        except ValueError:
            found.append(f"editions: invalid release date for {entry['edition']}")
    newest = max(index["editions"], key=publication_key, default=None)
    if index["newest_edition"] != (newest["edition"] if newest else None):
        found.append("newest_edition: does not match publication chronology")
    listed = [(s["id"], s["label"], s["unit"], s["file"]) for s in index["series"]]
    # Files from before a series was tracked lack it and are still served; a build may not (check_files).
    if listed != [known for s in SERIES if (known := (s.code, s.label, s.unit, f"{s.code}.json")) in listed]:
        found.append("series: not tracked series with their labels, units and files")
    return found + size_problems("index", index, BUDGETS["index"])


def problems_in_series_file(data, index):
    """Everything wrong with one series file, as messages naming the field; none for a good file. `index` is the
    index file it is served with, whose editions it must agree with."""
    found = shape_problems(data, SERIES_FILE)
    if found:
        return found  # the checks below read the fields the shape guarantees
    series = next((s for s in SERIES if s.code == data["series"]["id"]), None)
    if series is None:
        return [f"series: {data['series']['id']} is not a tracked series"]
    if data["format"] != FORMAT:
        found.append(f"format: {data['format']!r}, expected {FORMAT!r}")
    stated = data["series"]
    if stated["unit"] != series.unit:
        found.append(f"series: {series.code} is in {stated['unit']!r}, expected {series.unit!r}")
    for key, expected in (("label", series.label), ("sheet", series.sheet), ("yearly_rule", series.yearly),
                          ("yearly_label", YEARLY_LABELS[series.yearly])):
        if stated[key] != expected:
            found.append(f"series: {key} {stated[key]!r}, expected {expected!r}")
    values, kinds = {}, {}
    found += edition_problems(data, series, index, values, kinds)
    found += outcome_problems(data, values, kinds)
    found += change_problems(data, index, values, kinds)
    errors = {}
    found += error_problems(data, values, kinds, errors)
    found += yearly_problems(data, series, values, kinds)
    found += accuracy_problems(data, errors)
    if data["updated"]["edition"] not in {e["edition"] for e in data["editions"]} | {None}:
        found.append(f"updated.edition: {data['updated']['edition']} is not among the file's editions")
    return found + size_problems(series.code, data, BUDGETS["series"])


def edition_problems(data, series, index, values, kinds):
    """Each edition is in the index with the same workbook, and its months run one after another."""
    listed = {e["edition"]: e for e in index["editions"]}
    order = list(listed)
    found, seen = [], []
    for n, edition in enumerate(data["editions"]):
        path, name = f"editions[{n}]", edition["edition"]
        entry = listed.get(name)
        if entry is None:
            found.append(f"{path}: {name} is not in the index")
        elif any(edition[k] != entry[k] for k in entry):
            found.append(f"{path}: its workbook differs from the index's")
        elif seen and order.index(name) <= order.index(seen[-1]):
            found.append(f"{path}: {name} is out of edition chronology")
        seen.append(name)
        if edition["sheet"] != series.sheet:
            found.append(f"{path}.sheet: {edition['sheet']!r}, expected {series.sheet!r}")
        periods = [v["period"] for v in edition["values"]]
        if edition["history_through"] is not None and edition["history_through"] not in periods:
            found.append(f"{path}.history_through: {edition['history_through']} has no value")
        for m, value in enumerate(edition["values"]):
            if m and value["period"] <= periods[m - 1]:  # a blank cell leaves a gap, never a zero
                found.append(f"{path}.values[{m}]: {value['period']} does not come after {periods[m - 1]}")
            values[name, value["period"]] = value["value"]
            history = edition["history_through"] is not None and value["period"] <= edition["history_through"]
            kinds[name, value["period"]] = "history" if history else "forecast"
    return found


def outcome_problems(data, values, kinds):
    found = []
    for n, outcome in enumerate(data["outcomes"]):
        for which in OUTCOMES:
            path, ref = f"outcomes[{n}].{which}", (outcome[which]["edition"], outcome["period"])
            if kinds.get(ref) != "history":
                found.append(f"{path}: no history value for {ref[1]} in the {ref[0]} edition")
            elif outcome[which]["value"] != values[ref]:
                found.append(f"{path}.value: {outcome[which]['value']}, but the cell holds {values[ref]}")
    recorded = {o["period"] for o in data["outcomes"]}
    for n, observation in enumerate(data["latest_observations"]):
        month = observation["date"][:7]
        if month in recorded or month <= max(recorded, default=""):
            found.append(f"latest_observations[{n}]: {month} has an outcome")
    return found


def change_problems(data, index, values, kinds):
    order = [e["edition"] for e in index["editions"]]
    following = dict(pairwise(order))
    found = []
    for n, change in enumerate(data["changes"]):
        path, period = f"changes[{n}]", change["period"]
        old, new = (change["from_edition"], period), (change["to_edition"], period)
        if following.get(change["from_edition"]) != change["to_edition"]:
            found.append(f"{path}: {change['from_edition']} and {change['to_edition']} are not consecutive editions")
        missing = [ref for ref in (old, new) if ref not in values]
        if missing:
            found.append(f"{path}: no value for {period} in the {missing[0][0]} edition")
            continue
        if KINDS.get((kinds[old], kinds[new])) != change["kind"]:
            found.append(f"{path}.kind: {change['kind']}, but the editions record {kinds[old]} then {kinds[new]}")
        expected = values[new] - values[old]
        if not close(change["size"], expected, expected):
            found.append(f"{path}.size: {change['size']}, but the cells give {expected}")
    return found


def error_problems(data, values, kinds, errors):
    found = []
    for n, error in enumerate(data["errors"]):
        path, forecast = f"errors[{n}]", (error["edition"], error["period"])
        errors[forecast] = error
        if kinds.get(forecast) != "forecast":
            found.append(f"{path}: no forecast for {error['period']} in the {error['edition']} edition")
            continue
        if error["horizon"] != months_between(*forecast):
            found.append(f"{path}.horizon: {error['horizon']}, expected {months_between(*forecast)}")
        for which in OUTCOMES:
            outcome = (error[which]["edition"], error["period"])
            if kinds.get(outcome) != "history":
                found.append(f"{path}.{which}: no history value for {outcome[1]} in the {outcome[0]} edition")
                continue
            expected = values[forecast] - values[outcome]
            if not close(error[which]["error"], expected, expected):
                found.append(f"{path}.{which}.error: {error[which]['error']}, but the cells give {expected}")
            percentage = error[which]["percentage_error"]
            if (percentage is None) != (values[outcome] == 0) or (
                    percentage is not None and not close(percentage, 100 * expected / abs(values[outcome]), percentage)):
                found.append(f"{path}.{which}.percentage_error: {percentage} does not match the cells")
    return found


def yearly_problems(data, series, values, kinds):
    found, figures = [], {}
    for n, year in enumerate(data["yearly"]):
        path, edition = f"yearly[{n}]", year["edition"]
        figures[edition, year["year"]] = year
        rule = weights(series.yearly, year["year"])
        if sorted(year["months"] + year["missing"]) != list(rule):
            found.append(f"{path}: its months and missing months are not the months of {year['year']}")
            continue
        if year["complete"] == bool(year["missing"]) or (year["value"] is None) == year["complete"]:
            found.append(f"{path}: a complete year has a figure and an incomplete one none")
        if unknown := [m for m in year["months"] if (edition, m) not in values]:
            found.append(f"{path}.months: no value for {unknown[0]} in the {edition} edition")
            continue
        if year["history_months"] != sum(kinds[edition, m] == "history" for m in year["months"]):
            found.append(f"{path}.history_months: not the number of its months recorded as history")
        if year["complete"] and year["value"] is not None:
            expected = sum(float(rule[m]) * values[edition, m] for m in year["months"])
            if not close(year["value"], expected, expected):
                found.append(f"{path}.value: {year['value']}, but the cells give {expected}")
        reported = year["reported"]
        if reported and reported["unit"] != TABLE_2_UNITS.get(series.code):
            found.append(f"{path}.reported.unit: {reported['unit']!r} is not the report's unit for {series.code}")
    for n, change in enumerate(data["yearly_changes"]):
        path = f"yearly_changes[{n}]"
        old, new = (figures.get((change[f"{end}_edition"], change["year"])) for end in ("from", "to"))
        if not (old and new and old["complete"] and new["complete"]):
            found.append(f"{path}: the {change['year']} figures of both editions are not complete in the file")
            continue
        if not (close(change["from_value"], old["value"], old["value"]) and
                close(change["to_value"], new["value"], new["value"])):
            found.append(f"{path}: its values differ from the yearly figures")
        whole = change["to_value"] - change["from_value"]
        scale = max(abs(change["from_value"]), abs(change["to_value"]))
        if not (close(change["total"], whole, scale) and close(sum(change["parts"].values()), whole, scale)):
            found.append(f"{path}: its total and parts do not add up to the change in the figure")
    return found


def accuracy_problems(data, errors):
    found = []
    for outcome, bands in data["accuracy"].items():
        if [b["band"] for b in bands] != [name for name, _, _ in BANDS]:
            found.append(f"accuracy.{outcome}: not one entry per horizon band in order")
        for n, band in enumerate(bands):
            path, used, periods = f"accuracy.{outcome}[{n}]", [], sorted({p for _, p in band["forecasts"]})
            for m, (edition, period) in enumerate(band["forecasts"]):
                if (edition, period) not in errors:
                    found.append(f"{path}.forecasts[{m}]: no error for {period} in the {edition} edition")
                else:
                    used.append(errors[edition, period][outcome])
            if band["count"] != len(band["forecasts"]):
                found.append(f"{path}.count: {band['count']}, but it lists {len(band['forecasts'])} forecasts")
            if band["target_periods"] != len(periods):
                found.append(f"{path}.target_periods: not the number of months its forecasts cover")
            if band["editions"] != len({edition for edition, _ in band["forecasts"]}):
                found.append(f"{path}.editions: not the number of editions its forecasts come from")
            if band["evaluation_period"] != ({"from": periods[0], "through": periods[-1]} if periods else None):
                found.append(f"{path}.evaluation_period: not the first and last month of its forecasts")
            if band["thin"] != (band["target_periods"] < band["min_target_periods"]):
                found.append(f"{path}.thin: does not follow from its target months")
            if (band["mean_error"] is None) != (band["count"] == 0):
                found.append(f"{path}.mean_error: a band has a mean error exactly when it has forecasts")
            elif used and len(used) == band["count"]:
                expected = math.fsum(u["error"] for u in used) / len(used)
                scale = max(abs(u["error"]) for u in used)
                if not close(band["mean_error"], expected, scale):
                    found.append(f"{path}.mean_error: {band['mean_error']}, but its errors give {expected}")
                percentages = [abs(u["percentage_error"]) for u in used if u["percentage_error"] is not None]
                mape = math.fsum(percentages) / len(percentages) if percentages else None
                if band["percentage_count"] != len(percentages) or (mape is None) != (
                        band["mean_absolute_percentage_error"] is None) or (
                        mape is not None and not close(band["mean_absolute_percentage_error"], mape, max(percentages))):
                    found.append(f"{path}.mean_absolute_percentage_error: "
                                 f"{band['mean_absolute_percentage_error']} does not match its errors")
    return found


def observation_series(feed):
    """What a file of daily or weekly values says about its series."""
    return {"id": feed.api_series, "explorer_series": feed.series_id,
            "unit": next(s.unit for s in SERIES if s.code == feed.series_id), "frequency": feed.frequency}


def problems_in_observations(data, feed):
    """Everything wrong with one file of daily or weekly values."""
    found = shape_problems(data, OBSERVATIONS_FILE)
    if found:
        return found
    if data["format"] != OBSERVATIONS_FORMAT:
        found.append(f"format: {data['format']!r}, expected {OBSERVATIONS_FORMAT!r}")
    if data["series"] != observation_series(feed):
        found.append(f"series: {data['series']}, expected {observation_series(feed)}")
    days = [v["date"] for v in data["values"]]
    if not days:
        return [*found, "values: no values, so there should be no file"]
    found += [f"values[{n}]: {day} does not come after {before}"
              for n, (before, day) in enumerate(pairwise(days), 1) if day <= before]
    if data["observed_through"] != days[-1]:
        found.append(f"observed_through: {data['observed_through']}, but the last value is for {days[-1]}")
    return found + size_problems(feed.api_series, data, BUDGETS["observations"])


def check_files(folder):
    """Every problem in a folder of forecast files (index.json, one file per tracked series and any files of daily or
    weekly values); none if good."""
    folder = Path(folder)
    index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    found = [f"index.json: {p}" for p in problems_in_index(index)]
    if not found:
        listed = {entry["id"] for entry in index["series"]}
        found = [f"index.json: series: lacks {s.code}" for s in SERIES if s.code not in listed]
    if found:
        return found
    allowed = {}
    for entry in index["series"]:
        path = folder / entry["file"]
        if not path.is_file():
            found.append(f"{entry['file']}: missing")
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        found += [f"{entry['file']}: {p}" for p in problems_in_series_file(data, index)]
        if not found and data["updated"] != entry["updated"]:
            found.append(f"{entry['file']}: updated differs from the index's")
        if not found:
            for edition in data["editions"]:
                name = "report_" + edition["edition"].replace("-", "_") + ".json"
                allowed.setdefault(name, set()).update(p["ref"] for p in edition["passages"])
    for name, feed in OBSERVATION_FILES.items():
        if (folder / name).is_file():  # there is none for a series without values
            data = json.loads((folder / name).read_text(encoding="utf-8"))
            found += [f"{name}: {p}" for p in problems_in_observations(data, feed)]
    if found:
        return found
    for path in folder.glob("report_*.json"):
        texts = json.loads(path.read_text(encoding="utf-8"))
        if (path.name not in allowed or not isinstance(texts, dict) or
                any(ref not in allowed[path.name] or not isinstance(text, str) or not text.strip()
                    for ref, text in texts.items())):
            found.append(f"{path.name}: expected selected refs for this edition and nonempty text")
    return found
