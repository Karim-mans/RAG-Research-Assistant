"""EIA's Weekly Natural Gas Storage Report: the summary paragraph of its page. Its tables, spreadsheets and charts are
never downloaded or kept.

No archive of the report's text is known: the page shows one week at a time, so the collection starts with the first run
and a week it misses is lost.
"""

import re

from ..common import clean_text, endpoints, parse_html
from ..weekly_reports import (DAY, WEEK, WEEK_ENDING, UnexpectedForm, check_current, report_days, save, saved_weeks,
                              the_day, week_before)

REQUEST_INTERVAL = 1
SOURCE = "eia_gas_storage"
PAGE = endpoints(SOURCE)["Storage report"]  # the one address the collector reads
OPENING = "Working gas in storage was "
SUMMARY_WEEK = re.compile(r"\bas of Friday,\s+" + DAY)


def summary(page, week):
    """The summary paragraph. Other written paragraphs are named in the output, so that none is dropped unseen."""
    lines = [clean_text(node) for node in page.iter("p")]
    found = [line for line in lines if line.startswith(OPENING)]
    if len(found) != 1:
        raise UnexpectedForm(PAGE, f'expected one paragraph that opens with "{OPENING.strip()}", found {len(found)}',
                             " / ".join(lines))
    if the_day(SUMMARY_WEEK, "week in the summary", PAGE, found[0]) != week:
        raise UnexpectedForm(PAGE, f"the summary is not of the week that ended on {week}", found[0])
    for line in lines:
        if line not in found and len(line.split()) >= 8 and not WEEK_ENDING.search(line):
            print(f"{SOURCE}: left out: {line}")
    return found


def collect(run):
    raw = run.read(PAGE)
    page = parse_html(raw)
    week, released = report_days(PAGE, page)
    saved = saved_weeks(run, SOURCE)
    before = week_before(saved, week)
    save(run, SOURCE, "Weekly Natural Gas Storage Report", PAGE, week, released, summary(page, week), raw, "text/html")
    check_current(run, PAGE, released)
    # Said once, when the next report is first saved: nothing can fetch the lost one any more.
    if week not in saved.values() and before and week - before > WEEK:
        raise ValueError(f"{PAGE}: the reports between the weeks that ended on {before} and {week} were not collected, "
                         "and this page no longer shows them")
