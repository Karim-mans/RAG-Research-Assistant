"""What the collectors of EIA's two weekly reports share (collectors/eia_gas_storage.py, collectors/eia_petroleum.py).

Each week's report is a document of its own, named by the Friday its week ended on and dated by its release. The current
page is read on every run, so a corrected report is saved as a new copy of the same document. A page in a form that its
collector does not know raises UnexpectedForm, which says what was seen, and nothing of it is saved.
"""

import calendar
from datetime import date, timedelta
import re

from .common import clean_text, document

DAY = r"([A-Z][a-z]{2,8})\.?\s+(\d{1,2}),\s+(\d{4})"
WEEK_ENDING = re.compile(r"\bweek ending:?\s+" + DAY)
RELEASED = re.compile(r"(?<!Next )\b(?:Release Date|Released):?\s+" + DAY)
WEEK = timedelta(days=7)
LONGEST_GAP = timedelta(days=14)  # from a week's end to its release, and between two releases, with a holiday


class UnexpectedForm(ValueError):
    """EIA's page is not in the form this collector knows. Nothing of it is saved."""

    def __init__(self, url, problem, seen):
        super().__init__(f"{url}: {problem}. Seen: {seen[:300]!r}")


def written_day(month, day, year):
    """The date, from a full month name or a shortened one. ValueError if it is neither, or no such day."""
    numbers = [n for n in range(1, 13) if calendar.month_name[n].startswith(month)]
    if len(numbers) != 1:
        raise ValueError(f"no month is called {month}")
    return date(int(year), numbers[0], int(day))


def written_out(day):
    return f"{calendar.month_name[day.month]} {day.day}, {day.year}"


def the_day(pattern, name, url, text):
    """The one date the text gives after a label. A text that gives none, or several, is not in the known form."""
    found = set()
    for match in pattern.finditer(text):
        try:
            found.add(written_day(*match.groups()))
        except ValueError as error:
            raise UnexpectedForm(url, f"the {name} cannot be read ({error})", match[0]) from None
    if len(found) != 1:
        days = ", ".join(map(str, sorted(found))) or "none"
        raise UnexpectedForm(url, f"expected one {name}, found {days}", text)
    return found.pop()


def report_days(url, page):
    """The Friday a report's week ended on, and the day the report came out."""
    text = clean_text(page)
    week = the_day(WEEK_ENDING, "week ending", url, text)
    released = the_day(RELEASED, "release date", url, text)
    if week.weekday() != calendar.FRIDAY:
        raise UnexpectedForm(url, f"the week ends on {week}, which is no Friday", text)
    if not timedelta(0) < released - week <= LONGEST_GAP:
        raise UnexpectedForm(url, f"a release on {released} does not fit a week that ended on {week}", text)
    return week, released


def save(run, source, title, url, week, released, paragraphs, raw, media_type):
    # A resumed run also takes a correction to a report released before its window. One asked for by hand does not.
    earliest = run.reconcile_since or run.since
    if not run.includes(released, earliest):
        return
    doc = document(source, url, f"{title}, week ending {written_out(week)}", released, "weekly_report")
    doc["paragraphs"] = paragraphs
    doc["metadata"].update(document_id=f"{source}:{week}", raw_media_type=media_type)
    run.save(doc, raw, since=earliest)


def saved_weeks(run, source):
    """The week of every copy of the source's report the archive holds, by its release date."""
    return {date.fromisoformat(day): date.fromisoformat(key.removeprefix(f"{source}:")) for day, key in run.db.execute(
        "SELECT published_on, document_id FROM document_metadata WHERE source_id = ?", (source,))}


def week_before(saved, week):
    return max((other for other in saved.values() if other < week), default=None)


def check_current(run, url, released):
    """A current page that stays the same for weeks is not being updated, or is an old copy of it."""
    if run.until - released > LONGEST_GAP:
        raise ValueError(f"{url}: the current report is still {released}'s on {run.until}")
