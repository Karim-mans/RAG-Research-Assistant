"""What each economy forecast is, what it may be compared with, and in what its error is measured: one place, written
down before any comparison is made. The accuracy work reads them; this file compares nothing.

Each rule quotes the publisher's own words and says where they were read. `outcome` is None while the publisher's words
do not settle which figure the forecast is about: then no error may be worked out, and the page says why. A later ticket
adds the Federal Reserve's projections and EIA's monthly index here.
"""

from dataclasses import asdict, dataclass

TREASURY_PDF = ("HM Treasury, Forecasts for the UK economy, December 2026 (No. 473): Table 2, its accompanying data "
                "tables and Annex 2 (Data definitions), as GOV.UK served them on 2026-12-18")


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
        outcome=None,
        error_in="percentage points",
        why_not_scored="Its data definitions name “CPI (Q4) Consumer Price Indices release, Table 2, Code D7G7”, the "
                       "monthly yearly rate. Whether the outcome is the quarter's index against a year earlier or the "
                       "average of the quarter's three monthly rates is to be settled before any comparison."),
    "HMT_BANK_RATE_Q4": Rule(
        measures="The average, highest and lowest of independent forecasts of Bank Rate in the fourth quarter.",
        stated="Official Bank rate (level in Q4, %)",
        read_in=TREASURY_PDF,
        outcome=None,
        error_in="hundredths of a percentage point",
        why_not_scored="Its data definitions add only “Official Bank Rate (Q4) (Previously Bank of England repo rate "
                       "(Q4)), Code BEDR”. Neither says whether the level in the fourth quarter is the rate at the end "
                       "of the quarter or its average over the quarter, and the forecasters it collects may not all "
                       "mean the same. Until that is settled no forecast is compared with what Bank Rate was."),
}
