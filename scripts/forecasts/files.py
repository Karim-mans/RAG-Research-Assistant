"""Write the forecast data files the site serves: an index, one file per tracked series, and one per series of daily
or weekly values.

Every number is read from the forecast values table and the calculations beside it (outcomes, changes, yearly
figures, errors, accuracy); nothing is computed per request. The format is documented in docs/forecast-files.md and
checked in file_format.py; files that fail the check are not kept.
"""

from pathlib import Path
import re
import shutil

from scripts.ingestion.availability import observations_at

from .accuracy import OUTCOMES, accuracy, forecast_errors
from .changes import changes, weights, yearly_changes, yearly_figures
from .file_format import (FORMAT, OBSERVATION_FILES, OBSERVATIONS_FORMAT, YEARLY_LABELS, check_files, dump,
                          observation_series)
from .outcomes import outcomes
from .series import SERIES
from .steo import edition_chronology, one_per_edition, reissued_editions, steo_workbooks

# EIA's workbooks sometimes write an unchanged value with different last digits from one edition to the next
# (351.05317197, then 351.053172). A change smaller than this fraction of the value is such a rounding difference
# and is left out of the files' changes and yearly changes (a realisation is kept whatever its size, since the month
# became history); the smallest real change on the archive is about a million times larger. The calculations in
# changes.py keep every difference, so the yearly split still adds up exactly.
MIN_RELATIVE_CHANGE = 1e-7

# Calculated numbers (changes, errors, yearly figures, accuracy) keep this many significant digits, which drops
# float noise such as 0.010952610000003915 and keeps every digit a workbook writes. Values read from a cell are
# written exactly as read.
SIGNIFICANT_DIGITS = 10


def tidy(number):
    return None if number is None else float(f"{number:.{SIGNIFICANT_DIGITS}g}")


def by_series(rows):
    grouped = {}
    for row in rows:
        grouped.setdefault(row["series_id"], []).append(row)
    return grouped


def calculations(db):
    """Everything the files hold, calculated once for all series and grouped by series."""
    # Workbooks in publication chronology (one_per_edition's order), so the last is the newest edition.
    return {"workbooks": {w["edition"]: w for w in one_per_edition(steo_workbooks(db))},
            "edition_chronology": edition_chronology(db),
            "reissued": reissued_editions(db), "outcomes": by_series(outcomes(db)), "changes": by_series(changes(db)),
            "yearly": by_series(yearly_figures(db)), "yearly_changes": by_series(yearly_changes(db)),
            "errors": by_series(forecast_errors(db)),
            "accuracy": {outcome: by_series(accuracy(db, outcome=outcome)) for outcome in OUTCOMES}}


def series_editions(db, series, calc, passages, reports):
    """The series' values in each edition holding it, in edition chronology, with the workbook they come from, the
    link to the edition's report and its passages found for the series (none until that edition has been searched)."""
    editions = {}
    for edition, period, value, kind, cell in db.execute(
            "SELECT edition, target_period, value, kind, cell FROM forecast_values WHERE series_id = ? "
            "ORDER BY edition, target_period", (series.code,)):
        workbook = calc["workbooks"][edition]
        entry = editions.setdefault(edition, {
            "edition": edition, "released_on": workbook["released_on"], "file_name": workbook["file_name"],
            "url": workbook["url"], "sheet": series.sheet, "history_through": None, "values": [],
            "report_url": reports.get(edition), "passages": passages.get((edition, series.code), []),
            **({"reissued": True} if edition in calc["reissued"] else {})})
        if kind == "history":
            entry["history_through"] = period
        entry["values"].append({"period": period, "value": value, "cell": cell})
    return [editions[e] for e in calc["edition_chronology"] if e in editions]


def series_outcomes(rows):
    """Per target period with an outcome: the edition and value of the latest and of the first-reported one."""
    return [{"period": o["target_period"],
             **{which: {"edition": o[which]["edition"], "value": o[which]["value"]} for which in OUTCOMES}}
            for o in rows]


def beyond_rounding(size, old, new):
    return abs(size) > MIN_RELATIVE_CHANGE * max(abs(old), abs(new))


def counts_as_change(change):
    return change["kind"] == "realisation" or beyond_rounding(change["size"], change["from"]["value"],
                                                               change["to"]["value"])


def series_changes(rows):
    """Each change between consecutive editions in a target period's value. A month that stays forecast or stays
    history with the same value (up to rounding) is left out."""
    return [{"period": c["target_period"], "from_edition": c["from_edition"], "to_edition": c["to_edition"],
             "kind": c["kind"], "size": tidy(c["size"])}
            for c in rows if counts_as_change(c)]


def latest_observations(db, series, recorded):
    """The data API's values for months after the last one any edition records as history; never outcomes."""
    after = max(recorded, default="")
    return [observation for observation in observations_at(db, series.code) if observation["date"][:7] > after]


def series_errors(rows):
    """Every forecast whose target period has an outcome, with its error against the latest and the first-reported
    outcome. The forecast and both outcomes are values in the editions named, so each points to its cell."""
    return [{"edition": e["edition"], "period": e["target_period"], "horizon": e["horizon"],
             **{which: {"edition": e[which]["outcome"]["edition"], "error": tidy(e[which]["error"]),
                        "percentage_error": tidy(e[which]["percentage_error"])}
                for which in OUTCOMES}}
            for e in rows]


def series_accuracy(calc, series):
    """Accuracy by horizon band against each outcome. A band lists its forecasts as (edition, target period),
    which are its entries in the errors list, rather than repeating their cells."""
    return {outcome: [{k: tidy(v) if k.startswith("mean_") else v for k, v in band.items()
                       if k not in ("series_id", "unit", "outcome", "cells")}
                      for band in calc["accuracy"][outcome].get(series.code, [])]
            for outcome in OUTCOMES}


def series_yearly(rows):
    """Each edition's yearly figures, calculated from the months its rule uses, which are values in that edition.
    A year lacking a month has no figure and names the months it lacks. The report's own figure, where the archive
    has it, is beside it with where it was read."""
    return [{"edition": f["edition"], "year": f["year"], "complete": f["complete"], "value": tidy(f["value"]),
             "missing": f["missing"], "history_months": f["history_months"],
             "months": [m for m in weights(f["rule"], f["year"]) if m not in f["missing"]],
             "reported": f["reported"] and {k: f["reported"][k] for k in ("value", "unit", "locator", "url")}}
            for f in rows]


def series_yearly_changes(rows):
    """Each change in a complete yearly figure between consecutive editions, split into its revision, realisation
    and correction parts (which add up to it before rounding). The months behind it are the figures' months. A year
    unchanged up to rounding is left out."""
    return [{"year": c["year"], "from_edition": c["from_edition"], "to_edition": c["to_edition"],
             "from_value": tidy(c["from_value"]), "to_value": tidy(c["to_value"]), "total": tidy(c["total"]),
             "parts": {kind: tidy(part) for kind, part in c["parts"].items()}}
            for c in rows if beyond_rounding(c["total"], c["from_value"], c["to_value"])]


def series_file(db, series, calc, passages, reports):
    known = series_outcomes(calc["outcomes"].get(series.code, []))
    observations = latest_observations(db, series, [o["period"] for o in known])
    editions = series_editions(db, series, calc, passages, reports)
    by_publication = [w["edition"] for w in calc["workbooks"].values()]
    holding = {e["edition"] for e in editions}
    return {"format": FORMAT,
            "series": {"id": series.code, "label": series.label, "unit": series.unit, "sheet": series.sheet,
                       "yearly_rule": series.yearly, "yearly_label": YEARLY_LABELS[series.yearly]},
            "updated": {"edition": next((e for e in reversed(by_publication) if e in holding), None),
                        "observed_through": observations[-1]["date"] if observations else None},
            "editions": editions,
            "outcomes": known,
            "latest_observations": observations,
            "changes": series_changes(calc["changes"].get(series.code, [])),
            "yearly": series_yearly(calc["yearly"].get(series.code, [])),
            "yearly_changes": series_yearly_changes(calc["yearly_changes"].get(series.code, [])),
            "errors": series_errors(calc["errors"].get(series.code, [])),
            "accuracy": series_accuracy(calc, series)}


def observation_file(db, feed):
    """The whole daily or weekly history EIA's data API gave for a series, or None if the archive holds none. For the
    topic pages' charts alone: nothing here is an outcome, an error or part of the Explorer's files.

    EIA's replies do not say when it published a value. `published_by` is the day the archive first held the newest one
    as it stands, so EIA had published it by then; null where the archive does not say. `request` is the one the newest
    value came from: earlier values came from the same request over earlier dates."""
    values = observations_at(db, feed.series_id)
    if not values:
        return None
    newest = values[-1]
    seen, = db.execute("SELECT max(first_seen) FROM observation_versions WHERE series_id = ? AND observed_on = ?",
                       (feed.series_id, newest["date"])).fetchone()
    return {"format": OBSERVATIONS_FORMAT, "series": observation_series(feed),
            "observed_through": newest["date"], "published_by": seen and seen[:10], "request": newest["request"],
            "values": [{"date": v["date"], "value": v["value"]} for v in values]}


def index_file(calc, files, built_at):
    """The editions in edition chronology with their release dates, the newest edition by publication chronology,
    each series' file and how far it is updated, and when the files were built."""
    by_publication = list(calc["workbooks"])
    return {"format": FORMAT, "built_at": built_at, "newest_edition": by_publication[-1] if by_publication else None,
            "editions": [{k: calc["workbooks"][e][k] for k in ("edition", "released_on", "file_name", "url")}
                         for e in calc["edition_chronology"]],
            "series": [{**{k: file["series"][k] for k in ("id", "label", "unit")}, "file": name,
                        "updated": file["updated"]} for name, file in files.items()]}


def write_files(db, out, *, built_at, passages=None, reports=None, texts=None):
    """Write the index, every series file and the daily and weekly values into `out`, a folder that must not exist
    yet. The files are written beside it first and moved into place only once all are written, so a failed build
    leaves nothing at `out`.
    `built_at` is the build time the index states; the same archive and build time give the same bytes.
    `passages` are the report passages found for each (edition, series code) and `reports` each edition's link to
    its report, as passages.edition_passages and report_links give them from the cache; reading them makes no search."""
    out = Path(out)
    if out.exists():
        raise FileExistsError(f"{out} already exists")
    calc = calculations(db)
    files = {f"{series.code}.json": series_file(db, series, calc, passages or {}, reports or {}) for series in SERIES}
    files["index.json"] = index_file(calc, files, built_at)
    files |= {name: data for name, feed in OBSERVATION_FILES.items() if (data := observation_file(db, feed))}
    # Use only the validated archive edition keys for filenames. A reader loads one small file on demand.
    for entry in files["index.json"]["editions"]:
        edition = entry["edition"]
        if texts and edition in texts:
            if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", edition):
                raise ValueError("Invalid report edition")
            files["report_" + edition.replace("-", "_") + ".json"] = texts[edition]
    staging = out.with_name(out.name + ".partial")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    for name, data in files.items():
        (staging / name).write_text(dump(data), encoding="utf-8")
    if problems := check_files(staging):
        shutil.rmtree(staging)
        raise ValueError("The forecast files fail their check:\n" + "\n".join(problems[:20]))
    staging.rename(out)
