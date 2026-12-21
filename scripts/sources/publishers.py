"""Publisher names written into passage headings, so keyword and dense search can match a publisher by name."""

import re

PUBLISHERS = {
    "eia_news": "U.S. Energy Information Administration (EIA), Today in Energy",
    "eia_steo": "U.S. Energy Information Administration (EIA), Short-Term Energy Outlook",
    "bls": "U.S. Bureau of Labor Statistics (BLS)",
    "ons": "UK Office for National Statistics (ONS)",
    "fed": "Federal Reserve, Federal Open Market Committee (FOMC)",
    "boe": "Bank of England, Monetary Policy Committee",
    "boe_database": "Bank of England Database, interest rate statistics",
    "ofgem": "Ofgem, Great Britain energy regulator",
    "clew": "Clean Energy Wire",
    "commons_library": "House of Commons Library, UK Parliament",
    "desnz": "UK Department for Energy Security and Net Zero (DESNZ)",
    "eia_weekly": "U.S. Energy Information Administration (EIA), weekly petroleum and natural gas storage reports",
}

# What each publisher's documents are, shown to the research agent in the search tool's schema. Kept apart from the
# names above because those are written into passage text. Checked against the titles in the corpus.
DESCRIPTIONS = {
    "eia_news": "Today in Energy articles that describe and explain what happened, including annual reviews and reported outcomes",
    "eia_steo": "monthly Short-Term Energy Outlook editions (PDF and workbook) with forecasts and forecast tables",
    "bls": "US Consumer Price Index releases",
    "ons": "UK consumer price inflation bulletins",
    "fed": "FOMC policy statements, minutes and economic projection tables",
    "boe": "Monetary Policy Committee summaries and minutes with the Bank Rate decision",
    "boe_database": "UK interest rate series: Bank Rate change dates, SONIA, 10-year gilt yield and mortgage rates",
    "ofgem": "GB energy price cap announcements, summaries of changes, cap levels and rate models",
    "clew": "Clean Energy Wire news and in-brief digests on Germany and Europe",
    "commons_library": "House of Commons Library briefings on UK Bank Rate, interest rates, inflation and monetary policy",
    "desnz": "UK energy department news stories and press releases on energy policy, projects, auctions and household schemes",
    "eia_weekly": "highlights of the Weekly Petroleum Status Report and summaries of the Weekly Natural Gas Storage Report, one document a week",
}
SOURCE_IDS = tuple(PUBLISHERS)


def is_eia(source_id):
    """Whether a registry source is EIA's, told by its ID or name, so one added later needs no list edited."""
    name = PUBLISHERS.get(source_id, "")
    return source_id.startswith("eia") or bool(re.search(r"\bEIA\b|Energy Information Administration", name))


def eia_publishers():
    """EIA's publishers, whose text can state the figures of any of its data series (permissions.py)."""
    return frozenset(filter(is_eia, PUBLISHERS))


def source_id_help():
    """Field description listing every publisher ID with what it holds."""
    listing = "; ".join(f"{source_id}: {text}" for source_id, text in DESCRIPTIONS.items())
    return (f"Publisher ID, or null to search all. Use only when the question names the publisher; if the evidence "
            f"could be in more than one, leave null or search each separately. {listing}.")
