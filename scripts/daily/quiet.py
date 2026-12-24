"""Publishers that have released nothing for longer than they ever go without a release: the sign of a page that has
changed so that its collector no longer finds what is new, though every night ends well."""

from datetime import date

# The most days between two releases that a publisher's own calendar and the year-end holidays leave, and a week or more
# besides. EIA's articles and Clean Energy Wire's pause around New Year; Ofgem announces a cap every quarter, with up to
# 96 days between two in 2025 and 2026. EIA's data API gives values, not documents, and looks after its own
# (collectors/eia_api.py). The collectors of EIA's weekly reports fail before their limit: after 14 days with the same
# current page (ingestion/weekly_reports.py). BLS has no limit: only its data series are collected now, not its releases.
LONGEST = {"eia_news": 21, "clew": 21, "desnz": 21, "eia_steo": 45, "ons": 45, "fed": 45, "boe_database": 60,
           "commons_library": 75, "ofgem": 110, "eia_gas_storage": 21, "eia_petroleum": 21}


def quiet(coverage, sources, day):
    """A line for each of these sources whose newest release in the index (`coverage` of a run's record) is too old. A data
    series does not count as a release: it changes every month, whether or not the publisher's page is still understood."""
    lines = []
    for source in sources:
        dates = coverage.get(source)  # none for a source outside the index; a coverage that failed holds only its error
        if not isinstance(dates, dict):
            continue
        latest = dates.get("latest_release")
        newest = dates.get("latest_besides_series", latest)  # a record from before the two were told apart has only one
        if newest and source in LONGEST and (day - date.fromisoformat(newest)).days > LONGEST[source]:
            besides = " apart from its data series" if latest != newest else ""
            lines.append(f"{source} has given nothing published after {newest}{besides}, and it never goes "
                         f"{LONGEST[source]} days without a release. Its page may have changed so that the collector no "
                         "longer finds what is new.")
    return lines
