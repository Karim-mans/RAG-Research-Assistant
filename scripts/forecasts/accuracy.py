"""Forecast errors and accuracy by horizon, read from the forecast values table and its outcomes.

A forecast error is a forecast minus its target period's outcome, so a positive error means the forecast was too
high. The horizon is the target month minus the edition's reference month. Only STEO outcomes are used: a month no edition has
recorded as history has no outcome and so no error, and latest observations from EIA's data API never count. Only the
energy series are scored here: an economy series' forecast is judged by the yearly rate worked out from it, not by its index.
Plain arithmetic, no model.
"""

from math import fsum

from .outcomes import outcomes
from .series import ECONOMY, SERIES

# The two outcomes a forecast is scored against; the latest is the default.
OUTCOMES = ("latest", "first_reported")

# Horizon bands in months ahead, as (name, first, last); the last band is open-ended.
BANDS = (("0-3", 0, 3), ("4-6", 4, 6), ("7-12", 7, 12), ("13+", 13, None))

# A band resting on fewer target months than this is flagged thin; its figures are still shown. The count of
# forecasts would overstate the evidence: consecutive editions forecast the same months, so their errors move
# together. Twelve is a practical coverage threshold (at least a year of months, so every season once), not a
# statistical confidence guarantee. The archive starts in January 2025, so the longest horizons cover only its
# latest months, and each band's evaluation period says which.
MIN_TARGET_PERIODS = 12


def months_between(earlier, later):
    """Whole months from one YYYY-MM period to another."""
    (y1, m1), (y2, m2) = (map(int, p.split("-")) for p in (earlier, later))
    return (y2 - y1) * 12 + m2 - m1


def scored(forecast, outcome):
    """A forecast's error against one outcome, in the series' unit and as a percentage of the outcome's size (so it
    has the error's sign). An outcome of zero has no percentage error rather than an infinite one."""
    error = forecast["value"] - outcome["value"]
    return {"outcome": outcome, "error": error,
            "percentage_error": None if outcome["value"] == 0 else 100 * error / abs(outcome["value"])}


def forecast_errors(db):
    """Every forecast whose target period has an outcome: its horizon, the cell it came from, and its error against
    the latest outcome and against the first-reported one, each with the outcome's edition and cell."""
    units, economy = {series.code: series.unit for series in SERIES}, {series.code for series in ECONOMY}
    estimated = {series.code for series in SERIES if series.estimated_months}
    known = {(o["series_id"], o["target_period"]): o for o in outcomes(db)}
    errors = []
    for series_id, edition, period, value, snapshot_id, file_name, sheet, cell in db.execute(
            "SELECT series_id, edition, target_period, value, snapshot_id, file_name, sheet, cell "
            "FROM forecast_values WHERE kind = 'forecast' ORDER BY series_id, edition, target_period"):
        outcome = known.get((series_id, period))
        if outcome is None or series_id in economy:
            continue
        if series_id not in units:
            raise ValueError(f"forecast_values holds {series_id}, which is not an energy series: rebuild the table")
        horizon = months_between(edition, period)
        if horizon < 0 and series_id in estimated:
            continue  # an estimate of a month already over is no forecast, and scoring it would flatter the rest
        if horizon < 0:  # STEO forecasts start at its own month; anything earlier is a misread workbook
            raise ValueError(f"The {edition} edition forecasts {series_id} for {period}, before its own month "
                             f"({file_name} {sheet}!{cell})")
        forecast = {"edition": edition, "value": value, "snapshot_id": snapshot_id, "file_name": file_name,
                    "sheet": sheet, "cell": cell}
        errors.append({"series_id": series_id, "edition": edition, "target_period": period, "horizon": horizon,
                       "unit": units[series_id], "forecast": forecast, "latest": scored(forecast, outcome["latest"]),
                       "first_reported": scored(forecast, outcome["first_reported"])})
    return errors


def band_of(horizon):
    return next(name for name, first, last in BANDS if horizon >= first and (last is None or horizon <= last))


def accuracy(db, outcome="latest", min_target_periods=MIN_TARGET_PERIODS):
    """Per series and horizon band, in the series' unit: the mean error (positive when forecasts ran high), the mean
    absolute percentage error and the number of forecasts, editions and target months they rest on, against the
    latest outcome by default or the first-reported one. A band covering fewer than `min_target_periods` target
    months is flagged thin but keeps its figures; one with none has no figures rather than zeros. Each band states
    its evaluation period (first and last target month) and whether the series' bands cover different periods, so
    a longer horizon is not read as worse when it was scored on other months. Each band lists the forecasts it used
    as (edition, target period) and their cells."""
    if outcome not in OUTCOMES:
        raise ValueError(f"Unknown outcome {outcome!r}: latest or first_reported")
    grouped = {}
    for e in forecast_errors(db):
        grouped.setdefault((e["series_id"], band_of(e["horizon"])), []).append(e)
    figures = []
    for series in SERIES:
        for band, _, _ in BANDS:
            errors = grouped.get((series.code, band), [])
            scores = [e[outcome] for e in errors]
            percentages = [abs(s["percentage_error"]) for s in scores if s["percentage_error"] is not None]
            periods = sorted({e["target_period"] for e in errors})
            months = len(periods)
            figures.append({
                "series_id": series.code, "unit": series.unit, "band": band, "outcome": outcome, "count": len(errors),
                "editions": len({e["edition"] for e in errors}),
                "target_periods": months,
                "evaluation_period": {"from": periods[0], "through": periods[-1]} if periods else None,
                "mean_error": fsum(s["error"] for s in scores) / len(scores) if scores else None,
                "mean_absolute_percentage_error": fsum(percentages) / len(percentages) if percentages else None,
                "percentage_count": len(percentages),  # fewer than count only where an outcome is zero
                "thin": months < min_target_periods, "min_target_periods": min_target_periods,
                "forecasts": [(e["edition"], e["target_period"]) for e in errors],
                "cells": [{"forecast": e["forecast"], "outcome": s["outcome"]} for e, s in zip(errors, scores)]})
        mark_differing_periods(figures[-len(BANDS):])
    return figures


def mark_differing_periods(bands):
    """Mark one series' bands when those with forecasts were scored over different target months."""
    differ = len({tuple(b["evaluation_period"].values()) for b in bands if b["evaluation_period"]}) > 1
    for band in bands:
        band["periods_differ_between_bands"] = differ
