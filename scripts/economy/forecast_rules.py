"""What each economy forecast is, what it may be compared with, and in what its error is measured: one place, written
down before any comparison is made. The accuracy work (accuracy.py) reads them and does every comparison.

Each rule quotes the publisher's own words and says where they were read. `outcome` is None while the publisher's words
do not settle which figure the forecast is about: then no error may be worked out, and the page says why.

The Treasury never says which figure its two fourth-quarter forecasts are about. Each has one setting below, with the
two readings it may take; scripts/economy/accuracy.py can work out the outcome under either. Karim chose the ONS's own
fourth-quarter figure for inflation (2026-12-22); Bank Rate's stays None, so its forecasts are not scored.
"""

from dataclasses import asdict, dataclass

FED_TABLE = ("Federal Reserve, Summary of Economic Projections, Table 1 and the note under it, on each meeting's page "
             "(federalreserve.gov/monetarypolicy/fomcprojtabl<date>.htm), as the pages from March 2025 to September 2026 "
             "were saved")
STEO_TABLE = ("EIA, Short-Term Energy Outlook, Table 9a (U.S. Macroeconomic Indicators and CO2 Emissions), row CICPIUS, "
              "in each edition's workbook")
TREASURY_PDF = ("HM Treasury, Forecasts for the UK economy, December 2026 (No. 473): Table 2, its accompanying data "
                "tables and Annex 2 (Data definitions), as GOV.UK served them on 2026-12-18")


# What the Treasury's fourth-quarter inflation forecast is compared with under each reading.
TREASURY_CPI_READINGS = {
    # Starts with "The": the pages lower-case the first letter to put it in a sentence.
    "quarter_index": "The ONS's official figure for UK consumer price inflation in the fourth quarter, as series D7G7 "
                     "gives it for the quarter: the quarter's prices against the same quarter a year earlier",
    "monthly_average": "The average of the ONS's yearly rates for October, November and December (series D7G7)",
}
# The ONS's official fourth-quarter figure, as saved in the copy of D7G7. None would compare nothing.
TREASURY_CPI_READING = "quarter_index"
# Why nothing is compared while there is no reading.
TREASURY_CPI_UNSETTLED = ("Its data definitions name “CPI (Q4) Consumer Price Indices release, Table 2, Code D7G7”, the "
                          "monthly yearly rate. Whether the outcome is the quarter's index against a year earlier or the "
                          "average of the quarter's three monthly rates is to be settled before any comparison.")

# What the Treasury's fourth-quarter Bank Rate forecast is compared with under each reading.
TREASURY_BANK_RATE_READINGS = {
    "quarter_end": "Bank Rate in force at the end of the fourth quarter, on 31 December",
    "quarter_average": "Bank Rate averaged over every day of the fourth quarter, 1 October to 31 December",
}
TREASURY_BANK_RATE_READING = None  # one of TREASURY_BANK_RATE_READINGS, once decided; nothing is compared while None


def reading_outcome(reading, readings):
    """The outcome a reading names, or None while it is not decided. A reading that is not one of the two is refused."""
    if reading is not None and reading not in readings:
        raise ValueError(f"{reading!r} is not one of the readings {sorted(readings)}")
    return readings.get(reading)


@dataclass(frozen=True)
class Rule:
    measures: str  # what the forecast is of, in plain words
    stated: str  # the publisher's own words for it
    read_in: str
    outcome: str | None  # the figure it is compared with, or None while that is not settled
    error_in: str
    why_not_scored: str | None = None

    def shown(self):
        """The rule as the page files carry it."""
        return asdict(self)


RULES = {
    "HMT_CPI_Q4": Rule(
        measures="The average, highest and lowest of independent forecasts of UK consumer price inflation in the fourth "
                 "quarter, compared with the fourth quarter a year earlier.",
        stated="CPI (Q4 on Q4 year ago, %)",
        read_in=TREASURY_PDF,
        outcome=reading_outcome(TREASURY_CPI_READING, TREASURY_CPI_READINGS),
        error_in="percentage points",
        why_not_scored=TREASURY_CPI_UNSETTLED if TREASURY_CPI_READING is None else None),
    "HMT_BANK_RATE_Q4": Rule(
        measures="The average, highest and lowest of independent forecasts of Bank Rate in the fourth quarter.",
        stated="Official Bank rate (level in Q4, %)",
        read_in=TREASURY_PDF,
        outcome=reading_outcome(TREASURY_BANK_RATE_READING, TREASURY_BANK_RATE_READINGS),
        error_in="hundredths of a percentage point",
        why_not_scored="Its data definitions add only “Official Bank Rate (Q4) (Previously Bank of England repo rate "
                       "(Q4)), Code BEDR”. Neither says whether the level in the fourth quarter is the rate at the end "
                       "of the quarter or its average over the quarter, and the forecasters it collects may not all "
                       "mean the same. Until that is settled no forecast is compared with what Bank Rate was."
                       if TREASURY_BANK_RATE_READING is None else None),
    "FED_RATE_YEAR_END": Rule(
        measures="The middle projection (median) of what Federal Reserve officials thought the appropriate federal funds "
                 "rate would be at the end of each year: their view of appropriate policy, not a promise or a prediction.",
        stated="The projections for the federal funds rate are the value of the midpoint of the projected appropriate "
               "target range for the federal funds rate or the projected appropriate target level for the federal funds "
               "rate at the end of the specified calendar year",
        read_in=FED_TABLE,
        outcome="The middle of the target range for the federal funds rate at the end of the year, as set by the last "
                "policy statement of that year",
        error_in="hundredths of a percentage point"),
    "FED_PCE_Q4": Rule(
        measures="The middle projection (median) of Federal Reserve officials' projections of PCE inflation: the price "
                 "index for personal consumption expenditures in the fourth quarter, compared with the fourth quarter a "
                 "year earlier. It is not the consumer price index (CPI).",
        stated="PCE inflation; projections for both measures of inflation are percent changes from the fourth quarter "
               "of the previous year to the fourth quarter of the year indicated",
        read_in=FED_TABLE,
        outcome="Published PCE inflation on the same basis, fourth quarter on fourth quarter",
        error_in="percentage points"),
    "CICPIUS": Rule(
        measures="EIA's monthly forecast of the US consumer price index for all urban consumers. The yearly rate is worked "
                 "out from it, a month's index against the same edition's index twelve months earlier.",
        stated="Consumer Price Index (all urban consumers) (index, 1982-1984=1.00)",
        read_in=STEO_TABLE,
        outcome="The yearly rate in the newest outlook that records the month as history, worked out within that outlook, "
                "as for the energy series",
        error_in="percentage points of the yearly rate"),
}
