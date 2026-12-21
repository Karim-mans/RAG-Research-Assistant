"""The STEO series the Forecast Explorer tracks. Adding a series is one more line here."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Series:
    code: str  # STEO's code in column A of the sheet; rows are found by it, since row numbers move between editions
    label: str
    unit: str  # as the workbook writes it in the row label, a heading above or the sheet title
    sheet: str
    yearly: str  # how twelve months make a year: "mean", "sum" or "december" (the end-of-year value)
    short: str  # the name in an investigation's title, read after a month: "April 2026 gas storage"
    # Series that usually move together share a place: one card a year among the ranked changes (cards.py).
    place: str | None = None
    # True while the paid searches for its report passages are not approved. The nightly build then makes none and uses
    # what `python -m scripts.forecasts --find-passages` has found. Deleting it from the series' line lets the build search.
    searches_on_hold: bool = False


SERIES = (
    Series("NGHHUUS", "Henry Hub natural gas spot price", "dollars per million Btu", "2tab", "mean", "Henry Hub"),
    Series("BREPUUS", "Brent crude oil spot price", "dollars per barrel", "2tab", "mean", "Brent", place="oil"),
    Series("WTIPUUS", "WTI crude oil spot price", "dollars per barrel", "2tab", "mean", "WTI", place="oil",
           searches_on_hold=True),
    Series("TSEOTWH", "Total US electricity generation", "billion kilowatthours", "7atab", "sum",
           "US electricity generation"),
    Series("RTEPGEN_US", "Renewable generation in the power sector", "billion kilowatthours", "7d(1)tab", "sum",
           "renewable generation"),
    Series("NGWGPUS", "Working natural gas in storage, end of month", "billion cubic feet", "5atab", "december",
           "gas storage"),
    Series("ELCOTWH", "US electricity consumption", "billion kilowatthours", "7atab", "sum",
           "US electricity consumption"),
)
