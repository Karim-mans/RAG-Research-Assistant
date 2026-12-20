"""Changes between consecutive STEO editions, read from the forecast values table.

Each change compares one series' value for one target period in two consecutive editions, and its kind follows
from what each edition recorded: a revision (forecast to forecast), a realisation (forecast to history) or a
correction (history to history). Plain arithmetic, no model.
"""

from fractions import Fraction

from .series import TRACKED
from .steo import edition_chronology

KINDS = {("forecast", "forecast"): "revision", ("forecast", "history"): "realisation",
         ("history", "history"): "correction"}


def previous_editions(db):
    """Each edition mapped to the one before it in edition chronology, so a re-issued edition published after the
    next one is still compared with its neighbours by month. Consecutive means next to each other in this order, so
    an edition lacking a series leaves a gap rather than a change across it."""
    order = edition_chronology(db)
    return dict(zip(order[1:], order[:-1]))


def read_values(db):
    """Every forecast value keyed by (series, edition, target period), with its kind and cell."""
    return {(series, edition, period): {"value": value, "kind": kind, "snapshot_id": snapshot, "file_name": name,
                                        "sheet": sheet, "cell": cell}
            for series, edition, period, value, kind, snapshot, name, sheet, cell
            in db.execute("SELECT * FROM forecast_values")}


def read_value(db, series_id, edition, period):
    """One forecast value with its kind and cell, or None: a primary-key lookup, for callers that need one cell and
    not the whole table."""
    row = db.execute("SELECT value, kind, snapshot_id, file_name, sheet, cell FROM forecast_values "
                     "WHERE series_id = ? AND edition = ? AND target_period = ?", (series_id, edition, period)).fetchone()
    return None if row is None else dict(zip(("value", "kind", "snapshot_id", "file_name", "sheet", "cell"), row))


def kind_of_change(old, new):
    kind = KINDS.get((old["kind"], new["kind"]))
    if kind is None:  # the newer edition forecasts a month the older recorded as history
        raise ValueError(f"A month recorded as {old['kind']} became {new['kind']}: {old['file_name']} "
                         f"{old['sheet']}!{old['cell']} to {new['file_name']} {new['sheet']}!{new['cell']}")
    return kind


def changes(db):
    """Every change between consecutive editions for each series and target period both editions value, with its
    kind, its size (newer minus older) and the cells of both values."""
    values, previous = read_values(db), previous_editions(db)
    if stray := {edition for _, edition, _ in values} - set(edition_chronology(db)):
        raise ValueError(f"forecast_values holds the {min(stray)} edition, which has no workbook in the archive: "
                         "rebuild the table")
    found = []
    for (series, edition, period), new in values.items():
        old = values.get((series, previous.get(edition), period))
        if old is None:
            continue
        found.append({"series_id": series, "target_period": period, "from_edition": previous[edition],
                      "to_edition": edition, "kind": kind_of_change(old, new), "size": new["value"] - old["value"],
                      "from": old, "to": new})
    return sorted(found, key=lambda c: (c["series_id"], c["target_period"], c["to_edition"]))


def weights(rule, year):
    """How much each month counts towards a year under a series' rule: a twelfth for a mean, one for a sum and,
    for an end-of-year value, December alone. Linear rules, so a yearly change splits exactly into its months'."""
    months = [f"{year}-{month:02d}" for month in range(1, 13)]
    if rule == "mean":
        return dict.fromkeys(months, Fraction(1, 12))
    if rule == "sum":
        return dict.fromkeys(months, Fraction(1))
    if rule == "december":
        return {months[-1]: Fraction(1)}
    raise ValueError(f"Unknown yearly rule {rule!r}")


# The units the legacy price table writes for the report's Table 2 yearly figures. Table 2 holds prices, so of the
# tracked series only Henry Hub and Brent appear there.
TABLE_2_UNITS = {"NGHHUUS": "USD/MMBtu", "BREPUUS": "USD/barrel"}


def table_2_figures(db):
    """The report's own yearly figures keyed by (series, edition, year), from the legacy price table where the
    archive has it. Of an edition's republished reports, the one collected last is read."""
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"steo_prices", "steo_assets"} <= tables:
        return {}
    found = {}
    for series, edition, year, value, unit, locator, digest, url in db.execute(
            "SELECT p.series, p.edition, p.reference_period, p.value, p.unit, p.locator, p.sha256, a.url "
            "FROM steo_prices p JOIN steo_assets a USING (edition, kind, sha256) "
            "WHERE p.kind = 'report' AND p.frequency = 'annual' AND p.locator LIKE '%Table 2,%' ORDER BY a.retrieved_at, p.sha256"):
        if series not in TABLE_2_UNITS:
            continue
        if unit != TABLE_2_UNITS[series]:
            raise ValueError(f"Table 2 gives {series} in the unit {unit!r} ({locator}), "
                             f"expected {TABLE_2_UNITS[series]!r}")
        found[series, edition, year] = {"value": value, "unit": unit, "locator": locator, "sha256": digest,
                                        "url": url}
    return found


def exact_figure(rule, year, cells):
    """A complete year's figure in exact arithmetic from its cells, given in the rule's month order."""
    rule_weights = weights(rule, year).values()
    return sum(weight * Fraction(cell["value"]) for weight, cell in zip(rule_weights, cells, strict=True))


def yearly_figures(db):
    """Each series' yearly figure in each edition, for every year the edition has a month of. A year lacking a
    month its rule needs is flagged incomplete and has no value: a missing month is never read as zero. Each
    figure carries the cells it used and how many of them the edition recorded as history."""
    values, rules = read_values(db), {series.code: series.yearly for series in TRACKED}
    reported = table_2_figures(db)
    years = sorted({(series, edition, period[:4]) for series, edition, period in values})
    figures = []
    for series, edition, year in years:
        rule = rules[series]
        needed = list(weights(rule, year))
        cells = [values[series, edition, month] for month in needed if (series, edition, month) in values]
        missing = [month for month in needed if (series, edition, month) not in values]
        figures.append({
            "series_id": series, "edition": edition, "year": year, "rule": rule, "complete": not missing,
            "value": None if missing else float(exact_figure(rule, year, cells)),
            "missing": missing, "history_months": sum(c["kind"] == "history" for c in cells), "cells": cells,
            "reported": reported.get((series, edition, year))})
    return figures


def yearly_changes(db):
    """Each change in a yearly figure between consecutive editions, split into its revision, realisation and
    correction parts. Every month's change counts as the series' rule weights it (a twelfth for a mean, once for
    a sum, December alone for an end-of-year value) and joins the part of its kind, so the three parts add up
    exactly to the whole change. Only years complete in both editions are split. Each change lists its months'
    contributions with both cells as its working."""
    figures = {(f["series_id"], f["edition"], f["year"]): f for f in yearly_figures(db)}
    monthly = {(c["series_id"], c["to_edition"], c["target_period"]): c for c in changes(db)}
    previous = previous_editions(db)
    found = []
    for (series, edition, year), new in figures.items():
        old = figures.get((series, previous.get(edition), year))
        if old is None or not (old["complete"] and new["complete"]):
            continue
        parts = dict.fromkeys(("revision", "realisation", "correction"), Fraction(0))
        working = []
        for month, weight in weights(new["rule"], year).items():
            change = monthly[series, edition, month]
            contribution = weight * (Fraction(change["to"]["value"]) - Fraction(change["from"]["value"]))
            parts[change["kind"]] += contribution
            working.append({"target_period": month, "kind": change["kind"], "weight": str(weight),
                            "contribution": float(contribution), "from": change["from"], "to": change["to"]})
        total = exact_figure(new["rule"], year, new["cells"]) - exact_figure(old["rule"], year, old["cells"])
        if sum(parts.values()) != total:  # cannot happen while every rule is linear; a guard for a new rule
            raise ValueError(f"The parts of the {year} change in {series} do not add up to it")
        found.append({"series_id": series, "year": year, "rule": new["rule"], "from_edition": old["edition"],
                      "to_edition": edition, "from_value": old["value"], "to_value": new["value"],
                      "total": float(total), "parts": {kind: float(part) for kind, part in parts.items()},
                      "months": working})
    return sorted(found, key=lambda c: (c["series_id"], c["year"], c["to_edition"]))
