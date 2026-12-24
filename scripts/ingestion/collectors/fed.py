"""Federal Reserve FOMC statements, minutes and economic projections."""

from datetime import datetime, timedelta
from functools import partial
import re
from urllib.parse import urljoin

from lxml.etree import LxmlError

from ..common import clean_text, document, endpoints, extract_body, parse_html


TITLES = {
    "monetary": ("policy_statement", "FOMC policy statement"),
    "fomcminutes": ("meeting_minutes", "Minutes of the Federal Open Market Committee"),
    "fomcprojtabl": ("economic_projections", "FOMC economic projections"),
}

# How long a release is read again, for a correction or for one the calendar listed late: about four requests a night.
READ_AGAIN = timedelta(days=60)


def release_page(raw, url, title, day, kind, meeting_day):
    page = parse_html(raw)
    doc = document("fed", url, f"{title} — {meeting_day}", day, kind)
    extract_body(doc, body(page, kind))
    if not is_release(page, doc, kind, day):
        raise ValueError(f"it is another page than the {kind.replace('_', ' ')} of {day}")
    # Cloudflare re-encodes email links with a new key on every request, so keeping them would save
    # an unchanged page as a new revision each time it is collected.
    doc["links"] = [ref for ref in doc["links"] if "/cdn-cgi/l/email-protection" not in ref["url"]]
    doc["meeting_ended_on"] = meeting_day.isoformat()
    return doc


def is_release(page, doc, kind, day):
    """Whether a page is the release its address stands for, and not a notice or an error page in its place. A statement
    carries its release date; one that shows none must speak of the target range."""
    text = " ".join(doc["paragraphs"]).lower()
    if kind == "economic_projections":
        return bool(doc["tables"])
    if kind == "meeting_minutes":
        return "minutes of the" in text or "federal open market committee" in text
    shown = parsed_day(" ".join(clean_text(line) for line in page.find_class("article__time")[:1]), "%B %d, %Y")
    return shown == day if shown else "target range" in text


def parsed_day(text, *forms):
    for form in forms:
        try:
            return datetime.strptime(text, form).date()
        except ValueError:
            continue
    return None


def meeting_end(meeting):
    """The last day of a meeting on the calendar, or None for a row that is no ordinary meeting, such as a notation
    vote: "8-9*" in December under "2026 FOMC Meetings", or "30-1" in "Apr/May"."""
    year = re.match(r"\d{4}", " ".join(clean_text(line) for line in meeting.xpath(
        'ancestor::*[contains(@class, "panel")][1]//h4')))
    month, days = (" ".join(clean_text(cell) for cell in meeting.find_class(f"fomc-meeting__{part}"))
                   for part in ("month", "date"))
    days = re.fullmatch(r"(?:\d+-)?(\d+)\*?", days)
    return parsed_day(f"{month.rpartition('/')[2]} {days[1]} {year[0]}", "%B %d %Y", "%b %d %Y") if year and days else None


def collect(run):
    since = run.since_again(READ_AGAIN)
    # A release the archive does not hold is collected however late the calendar lists it.
    earliest = run.reconcile_since or run.since
    archive = endpoints("fed")["Backfill"]
    meetings = parse_html(run.read(archive)).find_class("fomc-meeting")
    if not meetings:
        raise ValueError(f"No meeting calendar found at {archive}")
    seen, wrong = set(), []
    for meeting in meetings:
        ended = meeting_end(meeting)
        if (ended and earliest <= ended < run.until
                and not meeting.xpath('.//a[contains(@href, "/monetary") and contains(@href, "a.htm")]')):
            run.note(f"The Federal Reserve's calendar lists no statement for its meeting that ended on {ended}, so the "
                     "Interest rates page may show an older target range. It is looked for again on every run.")
        for link in meeting.xpath(".//a[@href]"):
            url = urljoin(archive, link.get("href"))
            match = re.search(r"/(monetary|fomcminutes|fomcprojtabl)(\d{8})(a?)\.htm$", url)
            if not match or url in seen or (match[1] == "monetary" and match[3] != "a"):
                continue
            seen.add(url)
            meeting_day = datetime.strptime(match[2], "%Y%m%d").date()
            kind, title = TITLES[match[1]]
            day = meeting_day
            if kind == "meeting_minutes":
                release = re.search(r"Released\s+([A-Za-z]+ \d+, \d{4})", clean_text(link.getparent()), re.I)
                if not release:
                    raise ValueError(f"Missing release date for {url}")
                day = datetime.strptime(release[1], "%B %d, %Y").date()
            if not run.includes(day, earliest) or day < since and run.held(url):
                continue
            # Links are not what the Fed revises: the archive's copies still hold the email links that `release_page`
            # drops, so comparing them would save every archived statement again on a backfill.
            # The cost: a page whose only change is a link is not saved again.
            try:
                run.page(url, partial(release_page, url=url, title=title, day=day, kind=kind, meeting_day=meeting_day),
                         since=earliest, unrevised=("links",))
            except (ValueError, LxmlError) as error:  # one wrong or empty page keeps no other from being collected
                wrong.append(f"{url}: {error}")
    if not seen:
        raise ValueError(f"No releases linked from the meeting calendar at {archive}")
    if wrong:
        raise ValueError("; ".join(wrong))


def body(page, kind):
    """The part of the page the archive's copies were read from: a statement's text without the release-date and
    headline lines, and the projections' accessible tables without the site's menus. A page laid out otherwise is
    read from its article, as a whole."""
    article = page.xpath('//*[@id="article"]') or page.xpath("//main") or page.xpath("//body")
    if kind == "policy_statement":
        return page.xpath('(//*[@id="article"]//p[contains(.,"target range")])[1]/parent::div') or article
    if kind == "economic_projections":
        return page.xpath('(//h3[contains(translate(.,"ABCDEFGHIJKLMNOPQRSTUVWXYZ","abcdefghijklmnopqrstuvwxyz"),'
                          '"accessible version")])[1]/parent::*') or article
    return article
