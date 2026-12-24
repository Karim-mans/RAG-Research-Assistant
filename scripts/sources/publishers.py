"""Publisher names written into passage headings, so keyword and dense search can match a publisher by name."""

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
    "eia_gas_storage": "U.S. Energy Information Administration (EIA), Weekly Natural Gas Storage Report",
    "eia_petroleum": "U.S. Energy Information Administration (EIA), Weekly Petroleum Status Report",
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
    "eia_gas_storage": "summaries of the Weekly Natural Gas Storage Report, one document a week",
    "eia_petroleum": "highlights of the Weekly Petroleum Status Report, one document a week",
}
SOURCE_IDS = tuple(PUBLISHERS)

# How a briefing sentence may name the publisher of a checked figure it rests on (scripts/briefing/checking.py), by
# the figure's source id. Only the figure's own publisher: a name no claim or figure is from still fails the check.
FIGURE_PUBLISHERS = {"eia_steo": "EIA, the Energy Information Administration, Short-Term Energy Outlook",
                     "eia_api": "EIA, the Energy Information Administration"}


def source_id_help():
    """Field description listing every publisher ID with what it holds."""
    listing = "; ".join(f"{source_id}: {text}" for source_id, text in DESCRIPTIONS.items())
    return (f"Publisher ID, or null to search all. Use only when the question names the publisher; if the evidence "
            f"could be in more than one, leave null or search each separately. {listing}.")
