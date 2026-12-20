"""EIA's two weekly reports: the highlights of the Weekly Petroleum Status Report (a PDF) and the summary of the Weekly
Natural Gas Storage Report (a paragraph of its page). Their tables, spreadsheets and charts are never downloaded or kept.

WRITTEN WITHOUT SEEING EIA'S PAGES, which refused this project when it was built (2026-12-20). What is supposed about
their form stands in the block of constants below and in `highlights_text` and `storage_summary`; docs/ingestion.md lists
it with the dry run that checks it. A page in any other form raises UnexpectedForm, which says what was seen, and
nothing of it is saved.

Each week's report is a document of its own, named by the Friday its week ended on and dated by its release. The current
pages are read on every run, so a corrected report is saved as a new copy of the same document. Past petroleum reports
come from EIA's archive. No archive of the storage report's text is known, so one starts with the first collection.
"""

import calendar
from datetime import date, timedelta
from itertools import pairwise
import re
from urllib.parse import urljoin

from ..common import clean_text, document, endpoints, parse_html
from ..pdf import read_pages

REQUEST_INTERVAL = 1
_PLACES = endpoints("eia_weekly")
PETROLEUM_PAGE, PETROLEUM_ARCHIVE, STORAGE_PAGE = (
    _PLACES[role] for role in ("Petroleum report", "Petroleum archive", "Storage report"))

# The form EIA's pages are supposed to have.
EDITION = re.compile(re.escape(PETROLEUM_ARCHIVE) + r"(\d{4})/(\1_\d\d_\d\d)/wpsr_\2\.php")
HIGHLIGHTS = re.compile(re.escape(PETROLEUM_PAGE) + r"(archive/(\d{4})/\2_\d\d_\d\d/)?pdf/highlights\.pdf")
DAY = r"([A-Z][a-z]{2,8})\.?\s+(\d{1,2}),\s+(\d{4})"
WEEK_ENDING = re.compile(r"\bweek ending:?\s+" + DAY)
RELEASED = re.compile(r"(?<!Next )\b(?:Release Date|Released):?\s+" + DAY)
PETROLEUM_OPENING = "U.S. crude oil refinery inputs averaged "
STORAGE_OPENING = "Working gas in storage was "
STORAGE_WEEK = re.compile(r"\bas of Friday,\s+" + DAY)
TABLE_ROW = re.compile(r"(\s[-+(]?[\d,]*\.?\d+%?\)?){3,}$")  # a line that ends in three figures or more
WEEK = timedelta(days=7)
LONGEST_GAP = timedelta(days=14)  # from a week's end to its release, and between two releases, with a holiday

# Everything the collector may read: these pages and one PDF of each petroleum report.
ALLOWED = (*(re.compile(re.escape(page)) for page in (PETROLEUM_PAGE, PETROLEUM_ARCHIVE, STORAGE_PAGE)), EDITION, HIGHLIGHTS)


class UnexpectedForm(ValueError):
    """EIA's page is not in the form this collector knows. Nothing of it is saved."""

    def __init__(self, url, problem, seen):
        super().__init__(f"{url}: {problem}. Seen: {seen[:300]!r}")


def read_allowed(run, url):
    if not any(allowed.fullmatch(url) for allowed in ALLOWED):
        raise ValueError(f"{url} is not among the addresses this collector may read")
    return run.read(url)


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


def save(run, report, title, url, week, released, paragraphs, raw, media_type):
    # A resumed run also takes a correction to a report released before its window. One asked for by hand does not.
    earliest = run.reconcile_since or run.since
    if not run.includes(released, earliest):
        return
    doc = document("eia_weekly", url, f"{title}, week ending {written_out(week)}", released, "weekly_report")
    doc["paragraphs"] = paragraphs
    doc["metadata"].update(document_id=f"eia_weekly:{report}-{week}", raw_media_type=media_type)
    run.save(doc, raw, since=earliest)


def saved_weeks(run, report):
    """The week of every copy of this report the archive holds, by its release date."""
    prefix = f"eia_weekly:{report}-"
    return {date.fromisoformat(day): date.fromisoformat(key.removeprefix(prefix)) for day, key in run.db.execute(
        "SELECT published_on, document_id FROM document_metadata WHERE source_id = 'eia_weekly' "
        "AND document_id LIKE ? || '%'", (prefix,))}


def week_before(saved, week):
    return max((other for other in saved.values() if other < week), default=None)


def check_current(run, url, released):
    """A current page that stays the same for weeks is not being updated, or is an old copy of it."""
    if run.until - released > LONGEST_GAP:
        raise ValueError(f"{url}: the current report is still {released}'s on {run.until}")


def ends_sentence(line):
    return line.endswith(".") and not line.endswith("U.S.")


def lower_case_words(line):
    return len(re.findall(r"(?<!\S)[a-z]", line))


def highlights_text(url, raw, week):
    """The written paragraphs of the highlights PDF: from the known opening to the last full sentence before a table."""
    if not raw.startswith(b"%PDF-"):
        raise UnexpectedForm(url, "this is not a PDF", raw[:300].decode("utf-8", "replace"))
    pages = [page for _, page in read_pages(raw, allow_ocr=False)]
    lines = [line for page in pages for text in page["text"].splitlines() if (line := " ".join(text.split()))]
    seen = " / ".join(lines)
    if not pages or any(page["method"] != "native" for page in pages):
        raise UnexpectedForm(url, "a page has no readable text", seen)
    start = next((n for n, line in enumerate(lines) if line.startswith(PETROLEUM_OPENING)), None)
    if start is None:
        raise UnexpectedForm(url, f'no line opens with "{PETROLEUM_OPENING.strip()}"', seen)
    table = next((n for n in range(start, len(lines)) if TABLE_ROW.search(lines[n])), len(lines))
    end = max((n + 1 for n in range(start, table) if ends_sentence(lines[n])), default=None)
    if end is None:
        raise UnexpectedForm(url, "no line of the text ends in a full stop", seen)
    # Headings and tables may stand around the text. Writing there means that the text was not cut where it ends.
    for line in lines[:start] + lines[end:]:
        if lower_case_words(line) >= 4 or re.search(r"[a-z)]\.(\s|$)", line):
            raise UnexpectedForm(url, "a written line stands outside the text", line)
    for line in lines[start:end]:
        if not lower_case_words(line) and not ends_sentence(line):
            raise UnexpectedForm(url, "a heading or page footer stands inside the text", line)
    paragraphs = [""]
    for line in lines[start:end]:
        paragraphs[-1] = f"{paragraphs[-1]} {line}".strip()
        if ends_sentence(line):
            paragraphs.append("")
    paragraphs.pop()
    if the_day(WEEK_ENDING, "week ending in the first paragraph", url, paragraphs[0]) != week:
        raise UnexpectedForm(url, f"the text is not of the week that ended on {week}", paragraphs[0])
    return paragraphs


def petroleum_edition(run, url, listed=None):
    """Read and save the report whose page this is; returns its week and release date. `listed` is the archive's date
    for it."""
    page = parse_html(read_allowed(run, url))
    week, released = report_days(url, page)
    if listed and released != listed:
        raise UnexpectedForm(url, f"the page is dated {released} and its address {listed}", clean_text(page))
    files = {urljoin(url, href) for href in page.xpath("//a/@href")}
    found = sorted(file for file in files if file.endswith("/highlights.pdf"))
    if len(found) != 1:
        raise UnexpectedForm(url, f"expected one link to highlights.pdf, found {', '.join(found) or 'none'}",
                             ", ".join(sorted(file for file in files if file.endswith(".pdf"))))
    raw = read_allowed(run, found[0])
    save(run, "petroleum", "Weekly Petroleum Status Report", found[0], week, released,
         highlights_text(found[0], raw, week), raw, "application/pdf")
    return week, released


def past_editions(run, since, current):
    """The archive's editions released from `since` to the window's end, as {release date: address}, without the current
    one."""
    addresses = [urljoin(PETROLEUM_ARCHIVE, href) for href in
                 parse_html(read_allowed(run, PETROLEUM_ARCHIVE)).xpath("//a/@href")]
    listed = {date.fromisoformat(match[2].replace("_", "-")): match[0]
              for match in map(EDITION.fullmatch, addresses) if match}
    if not listed:
        raise UnexpectedForm(PETROLEUM_ARCHIVE, "the archive links to no past edition", ", ".join(addresses))
    days = sorted(day for day in {*listed, current} if run.includes(day, since))
    # The report is weekly, so a long gap means that the listing was not read whole.
    for earlier, later in pairwise([since, *days, run.until]):
        if later - earlier > LONGEST_GAP:
            raise UnexpectedForm(PETROLEUM_ARCHIVE, f"the archive lists none between {earlier} and {later}",
                                 ", ".join(listed.values()))
    return {day: listed[day] for day in days if day != current}


def petroleum(run):
    saved = saved_weeks(run, "petroleum")
    week, current = petroleum_edition(run, PETROLEUM_PAGE)
    check_current(run, PETROLEUM_PAGE, current)
    since, before = run.since, week_before(saved, week)
    if run.reconcile_since and before and week - before > WEEK:
        since = min(since, before + WEEK)  # a week was skipped on earlier nights, whose window has passed
    if since >= current:
        return
    weeks = {week} if run.includes(current, since) else set()
    for released, url in past_editions(run, since, current).items():
        # One already saved is not fetched again: while another report keeps the run failing, its window stays open.
        weeks.add(saved.get(released) or petroleum_edition(run, url, released)[0])
    for earlier, later in pairwise(sorted(weeks)):
        if later - earlier != WEEK:
            raise ValueError(f"{PETROLEUM_ARCHIVE}: no report between the weeks that ended on {earlier} and {later}")


def storage_summary(url, page, week):
    """The summary paragraph. Other written paragraphs are named in the output, so that none is dropped unseen."""
    lines = [clean_text(node) for node in page.iter("p")]
    found = [line for line in lines if line.startswith(STORAGE_OPENING)]
    if len(found) != 1:
        raise UnexpectedForm(url, f'expected one paragraph that opens with "{STORAGE_OPENING.strip()}", '
                                  f"found {len(found)}", " / ".join(lines))
    if the_day(STORAGE_WEEK, "week in the summary", url, found[0]) != week:
        raise UnexpectedForm(url, f"the summary is not of the week that ended on {week}", found[0])
    for line in lines:
        if line not in found and len(line.split()) >= 8 and not WEEK_ENDING.search(line):
            print(f"eia_weekly: left out: {line}")
    return found


def storage(run):
    raw = read_allowed(run, STORAGE_PAGE)
    page = parse_html(raw)
    week, released = report_days(STORAGE_PAGE, page)
    saved = saved_weeks(run, "storage")
    before = week_before(saved, week)
    save(run, "storage", "Weekly Natural Gas Storage Report", STORAGE_PAGE, week, released,
         storage_summary(STORAGE_PAGE, page, week), raw, "text/html")
    check_current(run, STORAGE_PAGE, released)
    # Said once, when the next report is first saved: nothing can fetch the lost one any more.
    if week not in saved.values() and before and week - before > WEEK:
        raise ValueError(f"{STORAGE_PAGE}: the reports between the weeks that ended on {before} and {week} were not "
                         "collected, and this page no longer shows them")


def collect(run):
    """Read both reports. One that fails does not keep the other from being saved, but the run still ends in an error,
    so its window is asked for again."""
    failed = []
    for report in (petroleum, storage):
        try:
            report(run)
        except Exception as error:
            failed.append((report.__name__, error))
    if failed:
        raise ValueError("; ".join(f"{name} report: {type(error).__name__}: {error}" for name, error in failed)
                         ) from failed[0][1]
