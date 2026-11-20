"""Federal Reserve FOMC statements, minutes and economic projections."""

from datetime import datetime
import re
from urllib.parse import urljoin

from .common import clean_text, document, endpoints, extract_body, parse_html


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
            roots = page.xpath('//*[@id="article"]')
            if kind == "policy_statement":
                if any("longer-run" in clean_text(h).lower() for h in page.find_class("title")):
                    continue
                roots = page.xpath('(//*[@id="article"]//p[contains(.,"target range")])[1]/parent::div') or roots
            elif kind == "economic_projections":
                roots = page.xpath('(//h3[contains(translate(.,"ABCDEFGHIJKLMNOPQRSTUVWXYZ",'
                                   '"abcdefghijklmnopqrstuvwxyz"),"accessible version")])[1]/parent::*')
            doc = document("fed", url, f"{title} — {meeting_day}", day, kind)
            extract_body(doc, roots)
            doc["meeting_ended_on"] = meeting_day.isoformat()
            if kind == "policy_statement":
                passage = next((p for p in doc["paragraphs"] if "target range" in p.lower()), None)
                if passage is None:
                    raise ValueError(f"Missing policy decision: {url}")
                doc["policy_decision_passage"] = passage
            if kind == "economic_projections" and not doc["tables"]:
                raise ValueError(f"Missing projection tables: {url}")
            run.save(doc, raw)
