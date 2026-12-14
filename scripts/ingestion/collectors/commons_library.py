"""House of Commons Library research briefings on Bank Rate, interest rates, inflation and monetary policy.

The Library's pages and PDFs sit behind a bot check that this client cannot pass, but its WordPress topic feed is
open and carries each briefing's summary page in full. A briefing is updated in place: the feed lists it once, under
its latest publication date, so each collection saves the current version and a changed one becomes a new snapshot.
"""

from email.utils import parsedate_to_datetime
import re
from urllib.error import HTTPError
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from ..common import document, endpoints, extract_body, parse_html


REQUEST_INTERVAL = 2  # A public body's site with no stated crawl delay: stay gentle.
LICENCE_URL = "https://www.parliament.uk/site-information/copyright-parliament/open-parliament-licence/"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
# Title words that put a briefing in scope. The topic also holds budget, debt and trade briefings.
IN_SCOPE = re.compile(r"\b(interest rates?|bank rate|monetary policy|inflation)\b", re.I)
LONDON = ZoneInfo("Europe/London")


def feed_items(run, feed):
    """Yield (publication time, London day, item) from each feed page, newest first, until a page reaches before
    the window."""
    page = 1
    while True:
        url = feed if page == 1 else f"{feed}?paged={page}"
        try:
            raw = run.read(url)
        except HTTPError as error:
            if error.code == 404 and page > 1:
                return  # Past the last page.
            raise
        items = ElementTree.fromstring(raw).findall("./channel/item")
        if not items:
            if page == 1:
                raise ValueError(f"No briefings in {feed}")
            return
        stamps = [parsedate_to_datetime(item.findtext("pubDate")) for item in items]
        days = [stamp.astimezone(LONDON).date() for stamp in stamps]
        yield from zip(stamps, days, items)
        if min(days) < run.since:
            return
        page += 1


def collect(run):
    feed = endpoints("commons_library")["Discover and backfill"]
    seen = set()
    for stamp, day, item in feed_items(run, feed):
        url, title = item.findtext("link").strip(), " ".join(item.findtext("title").split())
        if "/research-briefings/" not in url or not IN_SCOPE.search(title) or not run.includes(day) or url in seen:
            continue
        seen.add(url)
        doc = document("commons_library", url, title, day, "research_briefing")
        extract_body(doc, [parse_html(item.findtext(CONTENT) or "<p></p>")])
        doc["metadata"].update(published_at=stamp.isoformat(), published_at_source="rss",
                               publisher_tags=[" ".join(c.text.split()) for c in item.findall("category") if c.text],
                               license_url=LICENCE_URL, raw_media_type="application/rss+xml")
        # The raw record is the briefing's feed item; the snapshot hash covers only the parsed document.
        run.save(doc, ElementTree.tostring(item))
