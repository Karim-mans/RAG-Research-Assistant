"""Federal Reserve FOMC statements, minutes and economic projections."""

from datetime import datetime
import re
from urllib.parse import urljoin

from ..common import clean_text, document, endpoints, extract_body, parse_html


TITLES = {
    "monetary": ("policy_statement", "FOMC policy statement"),
    "fomcminutes": ("meeting_minutes", "Minutes of the Federal Open Market Committee"),
    "fomcprojtabl": ("economic_projections", "FOMC economic projections"),
}


def collect(run):
    archive = endpoints("fed")["Backfill"]
    meetings = parse_html(run.read(archive)).find_class("fomc-meeting")
    if not meetings:
        raise ValueError(f"No meeting calendar found at {archive}")
    seen = set()
    for meeting in meetings:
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
            if not run.includes(day):
                continue
            raw = run.read(url)
            page = parse_html(raw)
            doc = document("fed", url, f"{title} — {meeting_day}", day, kind)
            extract_body(doc, body(page, kind))
            # Cloudflare re-encodes email links with a new key on every request, so keeping them would save
            # an unchanged page as a new revision each time it is collected.
            doc["links"] = [ref for ref in doc["links"] if "/cdn-cgi/l/email-protection" not in ref["url"]]
            doc["meeting_ended_on"] = meeting_day.isoformat()
            # Links are not what the Fed revises: the archive's copies still hold the email links dropped above, so
            # comparing them would save every archived statement again on a backfill.
            # The cost: a page whose only change is a link is not saved again.
            run.save(doc, raw, unrevised=("links",))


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
