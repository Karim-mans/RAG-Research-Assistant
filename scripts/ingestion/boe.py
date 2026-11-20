"""Bank of England Monetary Policy Committee decisions and minutes."""

from datetime import datetime
import re
from urllib.parse import urljoin, urlsplit

from .common import clean_text, document, endpoints, extract_body, parse_html


def collect(run):
    archive = endpoints("boe")["Find decisions"]
    page = parse_html(run.read(archive))
    urls = dict.fromkeys(urljoin(archive, href) for href in page.xpath("//a/@href"))
    decisions = 0
    for url in urls:
        match = re.fullmatch(r"/monetary-policy-summary-and-minutes/(\d{4})/[^/]+", urlsplit(url).path)
        if not match:
            continue
        decisions += 1
        if not run.since.year <= int(match[1]) <= run.until.year:
            continue
        raw = run.read(url)
        page = parse_html(raw)
        dates = [clean_text(node) for node in page.find_class("published-date")]
        published = next((label.removeprefix("Published on ") for label in dates if label.startswith("Published on ")), None)
        title = clean_text(page.xpath("//main//h1")[0])
        if "to be published" in title.lower():
            continue
        if not published:
            raise ValueError(f"Missing Bank of England publication date: {url}")
        day = datetime.strptime(published, "%d %B %Y").date()
        if not run.includes(day):
            continue
        doc = document("boe", url, title, day, "decision_and_minutes")
        roots = page.xpath('//*[@id="output"]')
        if not roots:
            roots = page.xpath('(//main//p[contains(.,"voted")])[1]/parent::*')
        extract_body(doc, roots)
        rate = re.search(r"(\d+(?:\.\d+)?)%", title)
        vote = next((p for p in doc["paragraphs"] if re.search(r"\bvoted\b", p, re.I)
                     and ("Bank Rate" in p or "majority" in p)), None)
        if not rate or not vote or not any("minutes" in p.lower() for p in doc["paragraphs"]):
            raise ValueError(f"Incomplete policy decision: {url}")
        doc.update(bank_rate_percent=float(rate[1]), vote_passage=vote)
        run.save(doc, raw)
    if not decisions:
        raise ValueError(f"No monetary policy decisions in {archive}")
