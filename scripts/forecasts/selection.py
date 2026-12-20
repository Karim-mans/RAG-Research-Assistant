"""What each tracked series is called in an outlook's report: how its passages are searched for (passages.py), and
which text goes with a series that is taken off the site (scripts/deploy/permitted.py). No project imports, so that publishing
needs none of the search's."""

from typing import NamedTuple


class Selection(NamedTuple):
    """How the Explorer finds a series in a report: the query it searches and ranks with, and the words a passage
    must use to be about the series at all (regular expressions, case ignored, each of which must match)."""

    query: str
    words: tuple


SELECTION = {
    "NGHHUUS": Selection("Henry Hub natural gas spot price forecast: why we expect natural gas prices to rise or fall",
                         (r"henry hub|natural gas (spot )?prices?",)),
    "BREPUUS": Selection("Brent crude oil price forecast: why we expect crude oil prices to rise or fall",
                         (r"\bbrent\b|crude oil prices?",)),
    "TSEOTWH": Selection("U.S. electricity generation forecast: total generation and the mix of energy sources",
                         (r"\bgenerat(e|es|ed|ion|ing)\b",)),
    "RTEPGEN_US": Selection("Renewable electricity generation forecast: solar, wind and hydropower generation",
                            (r"\bsolar\b|\bwind\b|hydro|renewable",)),
    # Inventories and storage are as often oil's, so the passage must also be about natural gas; the report's natural
    # gas section speaks of "U.S. inventories" without repeating whose.
    "NGWGPUS": Selection("Natural gas inventories in storage forecast: injections, withdrawals and storage levels",
                         (r"\binventor(y|ies)\b|\bstorage\b", r"natural gas")),
    # A table's footnote speaks of "sales of electricity to ultimate customers"; the report's text of consumption.
    "ELCOTWH": Selection("U.S. electricity consumption forecast: retail sales and demand for electricity",
                         (r"electricity (consumption|demand)|(demand|consumption) (of|for) electricity|"
                          r"retail sales of electricity|retail electricity sales",)),
}
