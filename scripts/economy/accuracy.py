"""How past economy forecasts did, by lead time: the bias and average size of their errors, worked out when the page files
are written. What each forecast is compared with is in forecast_rules.py; this file reads the outcomes and compares.

An error is the forecast minus the outcome, so a positive error means the forecast ran high. Two figures are given and
named apart: the bias, the average error with its sign (did forecasts run high or low?), and the average size of error,
which ignores the sign (how far off were they?). A bias near zero says only that misses high and low cancelled.

Many editions forecast the same target period, so within a band each period's errors are averaged first and the band's
figures are the average over periods: ten editions for one year weigh as one. Lead time is counted in months from the
edition to the target month, or for a year-end or fourth-quarter target to December of its year; a forecast published
after its target period ended is left out. A target the publisher never gave a figure for is left out and counted as
missing. Nothing is pooled across countries, measures or sources: each call scores one series of one publisher.
"""

from datetime import date, timedelta
from math import fsum

from scripts.economy.forecast_rules import (RULES, TREASURY_BANK_RATE_READING, TREASURY_BANK_RATE_READINGS,
                                            TREASURY_CPI_READING, TREASURY_CPI_READINGS, TREASURY_CPI_UNSETTLED,
                                            reading_outcome)
from scripts.forecasts.accuracy import BANDS as MONTHLY_BANDS
from scripts.forecasts.accuracy import MIN_TARGET_PERIODS as FEW_MONTHS
from scripts.forecasts.accuracy import months_between
from scripts.forecasts.files import tidy

YEARLY_BANDS = (("0-5", 0, 5), ("6-11", 6, 11), ("12-23", 12, 23), ("24+", 24, None))
# For year-end and fourth-quarter targets: a band resting on fewer separate years than FEW_YEARS is marked as few, and
# one on fewer than MIN_YEARS shows no average at all. Starting choices, to be shown to Karim with real figures. Monthly
# targets keep the energy pages' limit instead: fewer than FEW_MONTHS target months is marked as few.
FEW_YEARS = 5
MIN_YEARS = 3
OUTCOMES = ("latest", "first")  # the latest published figure is the default; the first is given where the source has it
LEAD_TIME = {True: "months from publication to December of the target year", False: "months from the edition to the target month"}


def lead_time(edition, period, yearly):
    """Months from the edition (YYYY-MM) to the target month, or to December of a yearly target's year."""
    return months_between(edition, f"{period[:4]}-12" if yearly else period)


def band_of(lead, bands):
    return next(name for name, first, last in bands if lead >= first and (last is None or lead <= last))


def score(forecasts, outcomes, yearly, missing=None, scale=1, few_years=None, min_years=None):
    """Per lead-time band, the bias and average size of error against each outcome given.

    `forecasts` are {edition, period, value}; `outcomes` maps a target period to {"latest": value} and, where the source
    gives it, {"first": value}; `missing` maps a target period the publisher never gave a figure for to the reason. A
    period in neither is not known yet and is passed over. Errors are multiplied by `scale`, 100 for hundredths of a
    point. Each band counts its forecasts, target periods and years, and the missing targets it left out. Every outcome
    has a latest figure, which the counts follow."""
    missing = missing or {}
    few_years = FEW_YEARS if few_years is None else few_years
    min_years = MIN_YEARS if min_years is None else min_years
    if any("latest" not in outcome for outcome in outcomes.values()):
        raise ValueError("Every outcome needs its latest figure")
    bands = MONTHLY_BANDS if not yearly else YEARLY_BANDS
    held = {name: {"errors": {}, "missing": {}} for name, _, _ in bands}
    for f in forecasts:
        lead = lead_time(f["edition"], f["period"], yearly)
        if lead < 0:  # published after its target period ended
            continue
        place = held[band_of(lead, bands)]
        if f["period"] in missing:
            place["missing"].setdefault(f["period"], missing[f["period"]])
        elif outcome := outcomes.get(f["period"]):
            for name, value in outcome.items():
                place["errors"].setdefault(name, {}).setdefault(f["period"], []).append(scale * (f["value"] - value))
    figures = [summary(name, held[name], yearly, few_years, min_years) for name, _, _ in bands]
    # Year ends differ by the years they rest on; months, as on the energy pages, by their first and last month.
    spans = [sorted(held[name]["errors"].get("latest", {})) for name, _, _ in bands]
    covered = {tuple(b["years"]) if yearly else (span[0], span[-1]) for b, span in zip(figures, spans) if span}
    return {"bands": figures, "years_differ": len(covered) > 1}


def summary(name, held, yearly, few_years, min_years):
    """One band: its counts, and each outcome's bias and size, averaged within each target period first."""
    by_period = held["errors"].get("latest", {})
    periods = sorted(by_period)
    years = sorted({period[:4] for period in periods})
    few = len(years) < few_years if yearly else len(periods) < FEW_MONTHS
    shown = bool(periods) and (len(years) >= min_years if yearly else True)
    figures = {"band": name, "forecasts": sum(len(errors) for errors in by_period.values()), "target_periods": len(periods),
               "years": years, "few": few, "missing": len(held["missing"]),
               "missing_why": sorted(set(held["missing"].values()))}
    for outcome in OUTCOMES:
        errors = held["errors"].get(outcome)
        figures[outcome] = {"bias": tidy(mean(mean(e) for e in errors.values())),
                            "size": tidy(mean(mean(abs(x) for x in e) for e in errors.values()))} if errors and shown else None
    return figures


def mean(values):
    values = list(values)
    return fsum(values) / len(values)


def uk_cpi_outcomes(series, reading):
    """{YYYY-Q4: {"latest": per cent}} from a saved copy of the ONS series D7G7 under one of TREASURY_CPI_READINGS: the
    ONS's own figure for the fourth quarter, or the average of its October, November and December rates. A year
    lacking any of the three months has no average. The ONS rarely revises consumer prices and the copy holds only its
    newest figures, so there is no first figure to give beside them."""
    if reading_outcome(reading, TREASURY_CPI_READINGS) is None:
        raise ValueError("No reading of the Treasury's inflation forecasts was given")
    if reading == "quarter_index":
        return {f"{q['year']}-Q4": {"latest": float(q["value"])} for q in series.get("quarters", ()) if q["quarter"] == "Q4"}
    months = {(m["year"], m["month"]): float(m["value"]) for m in series["months"]}  # the monthly average
    found = {}
    for year in sorted({year for year, _ in months}):
        quarter = [months.get((year, month)) for month in ("October", "November", "December")]
        if None not in quarter:
            found[f"{year}-Q4"] = {"latest": tidy(mean(quarter))}
    return found


def bank_rate_outcomes(values, read_on, reading):
    """{YYYY-Q4: {"latest": per cent}} from Bank Rate as the days it changed, oldest first, under one of
    TREASURY_BANK_RATE_READINGS: the rate in force on 31 December, or its average over every day of October to
    December. A quarter counts once the rate is known to its last day (`read_on`, the last day the Database was read)
    and, for the average, from its first day."""
    if reading_outcome(reading, TREASURY_BANK_RATE_READINGS) is None:
        raise ValueError("No reading of the Treasury's Bank Rate forecasts was given")
    found = {}
    for year in range(int(values[0]["day"][:4]), int(read_on[:4]) + 1):
        first, last = date(year, 10, 1), date(year, 12, 31)
        if read_on < last.isoformat() or values[0]["day"] > (first if reading == "quarter_average" else last).isoformat():
            continue
        if reading == "quarter_end":
            found[f"{year}-Q4"] = {"latest": in_force(values, last)}
        else:
            days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
            found[f"{year}-Q4"] = {"latest": tidy(mean(in_force(values, day) for day in days))}
    return found


def in_force(values, day):
    """The rate set on or before a day."""
    return [v["value"] for v in values if v["day"] <= day.isoformat()][-1]


def block(series_id, outcome_series, labels, forecasts=(), outcomes=None, yearly=True, missing=None, scale=1, why=None,
          outcome=None):
    """A forecast series' accuracy as the page files carry it: what it is compared with, by lead time, and how few the
    figures rest on; or, with `why`, that it is not scored and why. `labels` names each outcome given; `outcome` says
    what they are where the rule does not, as for a Treasury reading not yet decided."""
    rule = RULES[series_id]
    base = {"outcome_series": outcome_series, "outcome": outcome or rule.outcome, "error_in": rule.error_in,
            "lead_time": LEAD_TIME[yearly], "outcomes": labels,
            "few_below": FEW_YEARS if yearly else FEW_MONTHS, "few_in": "years" if yearly else "target months",
            "no_average_below": MIN_YEARS if yearly else None}
    if why:
        return {**base, "scored": False, "why_not_scored": why, "bands": [], "years_differ": False}
    return {**base, "scored": True, "why_not_scored": None, **score(forecasts, outcomes, yearly, missing, scale)}


def held_forecasts(db, source, series_id, statistic):
    """Every edition's middle figure for a yearly series: the Treasury's average or the Fed's median."""
    return [{"edition": edition, "period": period, "value": value} for edition, period, value in db.execute(
        "SELECT edition, target_period, value FROM yearly_forecasts WHERE source_id = ? AND series_id = ? "
        "AND statistic = ? ORDER BY edition, target_period", (source, series_id, statistic))]


def treasury_cpi(db, series, reading=TREASURY_CPI_READING):
    """The Treasury's inflation forecasts against the ONS figures (`series`, the saved copy of D7G7, or None), under the
    reading decided in forecast_rules.py or the one given. Not scored while there is none."""
    why = (TREASURY_CPI_UNSETTLED if reading is None else None) or (
        None if series else "The ONS figures have not been collected, so no forecast can be compared with them.")
    return block("HMT_CPI_Q4", "D7G7", {"latest": "the ONS's figures"},
                 held_forecasts(db, "hmt_forecasts", "HMT_CPI_Q4", "average"),
                 None if why else uk_cpi_outcomes(series, reading), why=why,
                 outcome=reading_outcome(reading, TREASURY_CPI_READINGS))


def treasury_bank_rate(db, rate, reading=TREASURY_BANK_RATE_READING):
    """The Treasury's Bank Rate forecasts against Bank Rate (`rate`, the rates file's block, or None), in hundredths of
    a point, under the reading decided in forecast_rules.py or the one given. Not scored while there is none."""
    rule = RULES["HMT_BANK_RATE_Q4"]
    why = (rule.why_not_scored if reading is None else None) or (
        None if rate else "Bank Rate has not been collected, so no forecast can be compared with it.")
    return block("HMT_BANK_RATE_Q4", "IUDBEDR", {"latest": "Bank Rate as the Bank of England Database gives it"},
                 held_forecasts(db, "hmt_forecasts", "HMT_BANK_RATE_Q4", "average"),
                 None if why else bank_rate_outcomes(rate["values"], rate["read_on"], reading), scale=100, why=why,
                 outcome=reading_outcome(reading, TREASURY_BANK_RATE_READINGS))


def fed_rate(db, rate):
    """The Fed's median year-end rate against the middle of the target range at each year's end (`rate`, the rates
    file's block, or None), in hundredths of a point."""
    why = None if rate else "No policy statement has been collected, so the projections cannot be compared with the rate."
    return block("FED_RATE_YEAR_END", "FED_TARGET_RANGE", {"latest": "the middle of the target range the statements set"},
                 held_forecasts(db, "fed", "FED_RATE_YEAR_END", "median"),
                 {end["year"]: {"latest": end["middle"]} for end in (rate or {}).get("year_ends", ())}, scale=100, why=why)


def fed_pce(db, pce):
    """The Fed's median PCE inflation projections against BEA's fourth quarter on the fourth quarter before (`pce`, the
    inflation file's block, or None): the latest figures and, beside them, the first this site held."""
    why = None if pce else ("This site holds no published PCE figures, so the projections cannot be compared with what "
                            "followed.")
    outcomes = {f"{year['year']}-Q4": {"latest": year["value"],
                                       "first": (year["first"] or {"value": year["value"]})["value"]}
                for year in (pce or {}).get("years", ()) if year["value"] is not None}
    return block("FED_PCE_Q4", "DPCERG", {"latest": "BEA's latest figures", "first": "the first figures this site held"},
                 held_forecasts(db, "fed", "FED_PCE_Q4", "median"), outcomes, why=why)
