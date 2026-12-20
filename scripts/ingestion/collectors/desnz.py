"""UK Department for Energy Security and Net Zero: its news stories and press releases on GOV.UK.

GOV.UK's search lists them, newest change first, and its Content API gives each one's text. Only the title, the summary
line and the body are kept: attachments, pictures and linked pages are never downloaded.

An announcement is dated by its first publication. GOV.UK updates one in place and then lists it under the time of the
update, so a changed one comes back in a later night's listing and is saved as a new copy of the same document.
"""

from datetime import date, datetime, timedelta, timezone
import json
import re
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

from ..common import document, endpoints, extract_body, parse_html


REQUEST_INTERVAL = 1  # GOV.UK allows ten requests a second and limits clients that make too many.
SITE = "https://www.gov.uk"
DEPARTMENT = "department-for-energy-security-and-net-zero"
KINDS = ("news_story", "press_release")
PAGE = 100
# Read this far back before the window: the department can give an item a time earlier than the moment it appeared.
OVERLAP = timedelta(days=7)
LICENCE_URL = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
# GOV.UK gives an item no field for third-party material. Its terms say that it usually credits the copyright holder of
# content outside the Open Government Licence, so an item whose text carries such a credit is left out.
OTHERS_COPYRIGHT = re.compile(r"©(?!\s*crown\b)|\ball rights reserved\b"
                              r"|\bcopyright (?:of|held by|owned by|belongs to)\b"
                              r"|\b(?:reproduced|reprinted|republished) with (?:the |kind )*permission\b", re.I)
LONDON = ZoneInfo("Europe/London")


def listing(run, since):
    """Every listed item changed on or after `since`, newest change first."""
    start = 0
    while True:
        page = json.loads(run.read(f"{endpoints('desnz')['Discover and backfill']}&filter_public_timestamp=from:{since}"
                                   f"&count={PAGE}&start={start}"))
        for result in page["results"]:
            # The search API is unsupported and can change without notice: a filter it ignored would list all of GOV.UK.
            if result["format"] not in KINDS or not result["link"].startswith("/government/news/"):
                raise ValueError(f"GOV.UK's listing holds more than news: {result['format']} at {result['link']}")
            yield result
        start += len(page["results"])
        if start >= page["total"]:
            return
        if not page["results"]:
            raise ValueError(f"GOV.UK's listing ended at {start} of {page['total']} items")


def utc_time(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def announcement(item, link):
    first = utc_time(item["first_published_at"])
    doc = document("desnz", SITE + link, " ".join(item["title"].split()), first.astimezone(LONDON).date(),
                   item["document_type"])
    if item.get("description"):
        doc["paragraphs"].append(" ".join(item["description"].split()))
    body = parse_html(item["details"]["body"])
    for figure in body.xpath(".//figure"):  # with its caption, where GOV.UK credits other people's pictures
        figure.drop_tree()
    extract_body(doc, [body])
    # The content ID stays the same when a new title gives the page a new address.
    doc["metadata"].update(document_id=f"desnz:{item['content_id']}", published_at=first.isoformat(),
                           published_at_source="article", updated_at=utc_time(item["public_updated_at"]).isoformat(),
                           license_url=LICENCE_URL, raw_media_type="application/json")
    return doc


def item_reply(run, link):
    """The item's reply, or None for one taken down since GOV.UK's search last looked."""
    try:
        return run.read(f"{SITE}/api/content{link}")
    except HTTPError as error:
        if error.code in (404, 410):
            return None
        raise


def collect(run):
    # A resumed run also takes the changes to items first published before its window. One asked for by hand does not.
    earliest = run.reconcile_since or run.since
    # Read whole before any item, so that an item withdrawn meanwhile does not move another off the next page.
    listed = {result["link"]: result for result in listing(run, run.since - OVERLAP)}
    own = [link for link, result in listed.items() if result.get("primary_publishing_organisation") == [DEPARTMENT]]
    print(f"desnz: {len(listed)} items listed, {len(listed) - len(own)} not published by the department left out.")
    for link, result in listed.items():  # GOV.UK's search leaves out a field that a result lacks
        if not result.get("primary_publishing_organisation"):
            print(f"desnz: left out, names no publishing body: {link}")
    for link in own:
        raw = item_reply(run, link)
        item = json.loads(raw) if raw else {}
        if item.get("document_type") not in KINDS or item["locale"] != "en" or item.get("withdrawn_notice"):
            print(f"desnz: left out, withdrawn, moved or not in English: {link}")
            continue
        doc = announcement(item, link)
        if not run.includes(date.fromisoformat(doc["published_on"]), earliest):
            continue
        if OTHERS_COPYRIGHT.search(json.dumps([doc["title"], doc["paragraphs"], doc["tables"]], ensure_ascii=False)):
            print(f"desnz: left out, credits another copyright holder: {link}")
            continue
        run.save(doc, raw, since=earliest)
