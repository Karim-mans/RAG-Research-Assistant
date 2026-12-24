"""Clean Energy Wire articles and newsroom roundups."""

from datetime import date, timedelta
from functools import partial
from urllib.parse import urljoin, urlsplit

from scripts.sources.roundups import is_roundup

from ..common import clean_text, document, endpoints, extract_body, parse_html


REQUEST_INTERVAL = 1  # A small newsroom's site: stay gentle.
# How long an article is read again for a correction: about seven requests a night.
READ_AGAIN = timedelta(days=3)
# What one unattended night may ask for. Thirty days were 70 requests and 72 seconds (22 December 2026).
SERVER_CATCH_UP = timedelta(days=60)
MAX_REQUESTS = 250
MAX_SECONDS = 900
# The publisher has used two Drupal templates in the collection period.
FIELDS = ("field--name-field-global-teaser", "field--name-field-global-text",
          "field-name-field-global-text", "field--name-field-title", "field-name-field-title")
FIELD_SELECTOR = ".//*[" + " or ".join(f'contains(concat(" ",@class," ")," {name} ")' for name in FIELDS) + "]"


def story(raw, url, title, day, timestamp):
    article = parse_html(raw).xpath("//article")[0]
    doc = document("clew", url, title, day, "news_roundup" if is_roundup("clew", url) else "news_article")
    fields = article.xpath(FIELD_SELECTOR)
    extract_body(doc, fields)
    doc["source_labels"] = [clean_text(f) for f in fields if
                            any(c in f.classes for c in FIELDS[-2:]) and clean_text(f)]
    authors = list(dict.fromkeys(clean_text(a) for a in article.find_class("clewBlogAuthorTextFullname")
                                 if clean_text(a)))
    doc["metadata"].update(authors=authors, byline=", ".join(authors) or None, published_at=timestamp,
                           published_at_source="publisher_archive", publisher_document_type="News",
                           publisher_tags=[clean_text(a) for a in article.find_class("clewTag")],
                           license_url="https://creativecommons.org/licenses/by/4.0/")
    return doc


def collect(run):
    since = run.since_again(READ_AGAIN)
    url = endpoints("clew")["Discover and backfill"]
    pages, stories = set(), set()
    while url:
        if url in pages:
            raise ValueError(f"Archive pagination cycle: {url}")
        pages.add(url)
        page = parse_html(run.read(url))
        rows = [row for row in page.find_class("views-row") if row.xpath(".//h2/a") and row.xpath(".//time")]
        if not rows:
            raise ValueError(f"No dated news listings at {url}")
        dates = []
        for row in rows:
            link = row.xpath(".//h2/a")[0]
            timestamp = row.xpath(".//time/@datetime")[0]
            day = date.fromisoformat(timestamp[:10])
            dates.append(day)
            article_url = urljoin(url, link.get("href"))
            if not run.includes(day, since) or article_url in stories:
                continue
            stories.add(article_url)
            if urlsplit(article_url).path == "/news/testsjfhioeurhfiuh":
                continue  # Publisher test placeholder in the February 2025 listing.
            # Articles saved before the server collected this source may hold another label for the same text.
            run.page(article_url, partial(story, url=article_url, title=clean_text(link), day=day, timestamp=timestamp),
                     since=since, unrevised=("metadata.document_type",))
        if min(dates) < since:
            break
        following = page.xpath('//a[@rel="next" or @title="Go to next page" or contains(@class,"pager-next")]/@href'
                               ' | //li[contains(@class,"pager__item--next")]/a/@href')
        url = urljoin(url, following[0]) if following else None
