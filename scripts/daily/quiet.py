"""Publishers that have released nothing for longer than they ever go without a release: the sign of a page that has
changed so that its collector no longer finds what is new, though every night ends well."""

from datetime import date

# The most days between two releases that a publisher's own calendar and the year-end holidays leave, and a week or more
# besides. EIA's articles and Clean Energy Wire's pause around New Year; Ofgem announces a cap every quarter. EIA's data
# API gives values, not documents, and looks after its own (collectors/eia_api.py).
LONGEST = {"eia_news": 21, "clew": 21, "desnz": 21, "eia_steo": 45, "ons": 45, "fed": 45, "boe_database": 60,
           "commons_library": 75, "ofgem": 100}


def quiet(coverage, sources, day):
    """A line for each of these sources whose newest release in the index (`coverage` of a run's record) is too old."""
    lines = []
    for source in sources:
        dates = coverage.get(source)  # none for a source outside the index; a coverage that failed holds only its error
        newest = dates.get("latest_release") if isinstance(dates, dict) else None
        if newest and source in LONGEST and (day - date.fromisoformat(newest)).days > LONGEST[source]:
            lines.append(f"{source} has given nothing published after {newest}, and it never goes {LONGEST[source]} days "
                         "without a release. Its page may have changed so that the collector no longer finds what is new.")
    return lines
