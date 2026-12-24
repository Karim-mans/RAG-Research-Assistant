"""The highlights of EIA's Weekly Petroleum Status Report (a PDF). Its tables, spreadsheets and charts are never downloaded
or kept.

DOES NOT READ THE REAL PAGES YET, so the source stays paused (PAUSED_SOURCES in scripts/daily/run.py). It was written
without seeing them, since EIA refused this project then (2026-12-20). Read on 2026-12-24, the current page has no dates
until a script fills them in, neither it nor a past edition links to highlights.pdf any more, and that file was of the week
that ended on 2026-09-11. docs/ingestion.md says what is found where and which file may take its place. What is supposed
about the pages stands in the block of constants below and in `highlights_text`.

Past reports come from EIA's archive.
"""

from datetime import date
from itertools import pairwise
import re
from urllib.parse import urljoin

from ..common import clean_text, endpoints, parse_html
from ..pdf import read_pages
from ..weekly_reports import (LONGEST_GAP, WEEK, WEEK_ENDING, UnexpectedForm, check_current, report_days, save, saved_weeks,
                              the_day, week_before)

REQUEST_INTERVAL = 1
SOURCE = "eia_petroleum"
PAGE, ARCHIVE = (endpoints(SOURCE)[role] for role in ("Petroleum report", "Petroleum archive"))

# The form EIA's pages are supposed to have.
EDITION = re.compile(re.escape(ARCHIVE) + r"(\d{4})/(\1_\d\d_\d\d)/wpsr_\2\.php")
HIGHLIGHTS = re.compile(re.escape(PAGE) + r"(archive/(\d{4})/\2_\d\d_\d\d/)?pdf/highlights\.pdf")
OPENING = "U.S. crude oil refinery inputs averaged "
TABLE_ROW = re.compile(r"(\s[-+(]?[\d,]*\.?\d+%?\)?){3,}$")  # a line that ends in three figures or more

# Everything the collector may read: these pages and one PDF of each petroleum report.
ALLOWED = (*(re.compile(re.escape(page)) for page in (PAGE, ARCHIVE)), EDITION, HIGHLIGHTS)


def read_allowed(run, url):
    if not any(allowed.fullmatch(url) for allowed in ALLOWED):
        raise ValueError(f"{url} is not among the addresses this collector may read")
    return run.read(url)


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
    start = next((n for n, line in enumerate(lines) if line.startswith(OPENING)), None)
    if start is None:
        raise UnexpectedForm(url, f'no line opens with "{OPENING.strip()}"', seen)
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


def edition(run, url, listed=None):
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
    save(run, SOURCE, "Weekly Petroleum Status Report", found[0], week, released, highlights_text(found[0], raw, week), raw,
         "application/pdf")
    return week, released


def past_editions(run, since, current):
    """The archive's editions released from `since` to the window's end, as {release date: address}, without the current
    one."""
    addresses = [urljoin(ARCHIVE, href) for href in
                 parse_html(read_allowed(run, ARCHIVE)).xpath("//a/@href")]
    listed = {date.fromisoformat(match[2].replace("_", "-")): match[0]
              for match in map(EDITION.fullmatch, addresses) if match}
    if not listed:
        raise UnexpectedForm(ARCHIVE, "the archive links to no past edition", ", ".join(addresses))
    days = sorted(day for day in {*listed, current} if run.includes(day, since))
    # The report is weekly, so a long gap means that the listing was not read whole.
    for earlier, later in pairwise([since, *days, run.until]):
        if later - earlier > LONGEST_GAP:
            raise UnexpectedForm(ARCHIVE, f"the archive lists none between {earlier} and {later}",
                                 ", ".join(listed.values()))
    return {day: listed[day] for day in days if day != current}


def collect(run):
    saved = saved_weeks(run, SOURCE)
    week, current = edition(run, PAGE)
    check_current(run, PAGE, current)
    since, before = run.since, week_before(saved, week)
    if run.reconcile_since and before and week - before > WEEK:
        since = min(since, before + WEEK)  # a week was skipped on earlier nights, whose window has passed
    if since >= current:
        return
    weeks = {week} if run.includes(current, since) else set()
    for released, url in past_editions(run, since, current).items():
        # One already saved is not fetched again: while another report keeps the run failing, its window stays open.
        weeks.add(saved.get(released) or edition(run, url, released)[0])
    for earlier, later in pairwise(sorted(weeks)):
        if later - earlier != WEEK:
            raise ValueError(f"{ARCHIVE}: no report between the weeks that ended on {earlier} and {later}")
