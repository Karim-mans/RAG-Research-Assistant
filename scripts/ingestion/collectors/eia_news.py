"""Collect EIA Today in Energy articles from its dated archives or current RSS feed."""

import re
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from functools import partial
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from xml.etree import ElementTree

from lxml import html

from ..common import clean_text, endpoints, links, table_rows

ARTICLE = "https://www.eia.gov/todayinenergy/detail.php"
# How long an article is read again for a correction: about ten requests a night.
READ_AGAIN = timedelta(days=14)


def article_url(base, href):
    url = urlsplit(urljoin(base, href))
    ids = parse_qs(url.query).get("id", [])
    if (url.hostname in {"eia.gov", "www.eia.gov"}
            and url.path.lower() == "/todayinenergy/detail.php"
            and len(ids) == 1 and ids[0].isascii() and ids[0].isdigit()):
        return f"{ARTICLE}?id={ids[0]}"
    return None


def day(text):
    return datetime.strptime(text, "%B %d, %Y").date()


class NoArticles(ValueError):
    """A year's archive that lists no article."""


def archive_articles(read, base, year):
    doc = html.fromstring(read(f"{base}?{urlencode({'my': year})}"))
    entries = []
    for link in doc.xpath('//li/h2/a[contains(@href, "detail.php")]'):
        date_node = link.getparent().getparent().find_class("date")
        url = article_url(base, link.get("href"))
        if not url or not date_node:
            raise ValueError("Archive entry has no article ID or date")
        entries.append((day(clean_text(date_node[0])), clean_text(link), url))
    if not any(entry[0].year == year for entry in entries):
        raise NoArticles(f"No article entries in the {year} archive")
    return entries


# How far into January a new year's archive may still be empty. The first article of 2026 came on 5 January.
FIRST_ARTICLE_BY = 10


def awaiting_first_article(run, urls, year, since):
    """Whether an empty archive for a new year only means that EIA has published nothing in it yet: it is early January,
    last year's archive reads as before, and the feed has no article of the new year either."""
    if (run.until.year, run.until.month) != (year, 1) or run.until.day > FIRST_ARTICLE_BY:
        return False
    if since.year == year:  # otherwise it was read just before this one
        archive_articles(run.read, urls["Backfill"], year - 1)
    for item in feed_items(run.read, urls["Discover"]):
        stamp = item.findtext("pubDate", "")
        published = feed_time(stamp)
        # The feed reaches back some weeks, so an item that omits its year and names January is of this one.
        if published.year == year if published else " Jan " in stamp:
            return False
    return True


def archive_window(run, urls, since):
    """Yield the dated archive entries from `since` to the window's end."""
    for year in range(since.year, run.until.year + 1):
        try:
            entries = archive_articles(run.read, urls["Backfill"], year)
        except NoArticles:
            if not awaiting_first_article(run, urls, year, since):
                raise
            # An empty list cannot show that nothing is missing: the next run looks at these days again.
            run.complete_through = date(year - 1, 12, 31)
            entries = []
        for entry in entries:
            if run.includes(entry[0], since):
                yield entry


def feed_items(read, feed_url):
    items = ElementTree.fromstring(read(feed_url)).findall("./channel/item")
    if not items:
        raise ValueError("The RSS feed contains no items")
    return items


def feed_time(stamp):
    """An RSS item's publication time, or None: some items omit the year."""
    try:
        return parsedate_to_datetime(stamp)
    except ValueError:
        return None


def feed_articles(read, feed_url, archive_url):
    archives = {}
    for item in feed_items(read, feed_url):
        published = feed_time(item.findtext("pubDate", ""))  # without one, the date on the linked article counts
        title = " ".join(item.findtext("title", "").split())
        url = article_url(feed_url, item.findtext("link", ""))
        if published is not None:
            # The archive is authoritative: feed links can lack an ID or carry the wrong one
            # (on 2026-12-14 the 25 November item linked the 24 November article).
            if published.year not in archives:
                try:
                    archives[published.year] = archive_articles(read, archive_url, published.year)
                except ValueError:
                    # A new year's archive can still be empty. The feed link stands, and the article's own
                    # date is checked against the feed's when it is read.
                    archives[published.year] = []
            matches = {u for d, t, u in archives[published.year] if (d, t) == (published.date(), title)}
            if len(matches) == 1:
                url = matches.pop()
        if not url:
            if published is None:
                raise ValueError(f"RSS item has neither a usable date nor an ID: {title}")
            raise ValueError(f"Cannot resolve RSS item {published} {title}")
        yield published, title, url


def figure_captions(media, article):
    figures = media.xpath("ancestor::figure[1]")
    if figures:
        captions = figures[0].xpath("./figcaption")
        if captions:
            return captions
    # EIA also places a .source immediately after an image or its wrapper.
    node = media
    while node is not article:
        sibling = node.getnext()
        while sibling is not None and (not isinstance(sibling.tag, str) or sibling.tag == "br"):
            sibling = sibling.getnext()
        if sibling is not None:
            if "source" in sibling.classes or sibling.tag == "figcaption":
                return [sibling]
            break
        node = node.getparent()
    return []


def article_body(doc):
    articles = doc.find_class("tie-article")
    if len(articles) != 1:
        raise ValueError("Expected one EIA article body")
    return articles[0]


def page_timestamp(doc, article, og_property, itemprop):
    values = doc.xpath('//head/meta[@property=$key]/@content | //head/meta[@itemprop=$prop]/@content',
                       key=og_property, prop=itemprop)
    values += article.xpath('.//time[@itemprop=$prop]/@datetime', prop=itemprop)
    for value in values:
        try:
            stamp = datetime.fromisoformat(value.strip())
        except ValueError:
            continue
        if stamp.tzinfo is not None:
            return stamp.astimezone(timezone.utc).isoformat()
    return None


def eia_metadata(doc, article, url, discovered=None):
    canonical = article_url(ARTICLE, url)
    if canonical is None:
        raise ValueError(f"Invalid EIA article URL: {url}")
    native_id = parse_qs(urlsplit(canonical).query)["id"][0]
    byline = None
    authors = []
    tags = []
    for paragraph in article.iter("p"):
        label = " ".join(paragraph.text_content().split())
        credit = re.match(r"^(?:principal contributors?|authors?)\s*:\s*(.+)$", label, re.I)
        if credit:
            byline = label
            authors = [name.strip() for name in re.split(r",\s*(?:and\s+)?|\s+and\s+", credit[1])
                       if name.strip()]
        if label.casefold().startswith("tags:"):
            tag_labels = [clean_text(a) for a in paragraph.xpath(".//a[@href]")]
            tags.extend(t.strip() for t in (tag_labels or label.partition(":")[2].split(",")) if t.strip())
    types = article.find_class("article-type")
    language = doc.get("lang") or doc.xpath(
        'string(//head/meta[translate(@http-equiv, "ABCDEFGHIJKLMNOPQRSTUVWXYZ", '
        '"abcdefghijklmnopqrstuvwxyz")="content-language"]/@content)')
    published_at = page_timestamp(doc, article, "article:published_time", "datePublished")
    time_source = "article" if published_at else None
    if not published_at and isinstance(discovered, datetime) and discovered.tzinfo is not None:
        published_at = discovered.astimezone(timezone.utc).isoformat()
        time_source = "rss"
    return {
        "document_id": f"eia_news:{native_id}", "document_type": "article",
        "publisher_document_type": clean_text(types[0]) if types else article.get("data-type"),
        "byline": byline, "authors": authors, "publisher_tags": list(dict.fromkeys(tags)),
        "language": language.strip().lower() if language else None,
        "published_at": published_at, "published_at_source": time_source,
        "updated_at": page_timestamp(doc, article, "article:modified_time", "dateModified"),
    }


def parse_article(raw, url, expected_date):
    doc = html.fromstring(raw)
    article = article_body(doc)
    title = article.find("h1")
    dates = article.find_class("date")
    if title is None or not dates:
        raise ValueError("Article is missing its heading or publication date")
    published = day(clean_text(dates[0]))
    discovered_day = expected_date.date() if isinstance(expected_date, datetime) else expected_date
    if discovered_day is not None and published != discovered_day:
        raise ValueError("Article publication date disagrees with discovery")

    paragraphs = []
    for node in article.xpath(".//p | .//li[not(.//li)] | .//h2 | .//h3"):
        if node.xpath("ancestor::table | ancestor::figcaption | ancestor::li | ancestor::p"):
            continue
        if any("source" in a.classes or "do-not-print" in a.classes
               for a in [node, *node.iterancestors()]):
            continue
        text = clean_text(node)
        if text:
            paragraphs.append(text)
    visuals = []
    for media in article.xpath(".//img[@src] | .//iframe[@src] | .//svg"):
        if any("do-not-print" in a.classes for a in media.iterancestors()):
            continue
        captions = figure_captions(media, article)
        visuals.append({
            "ordinal": len(visuals) + 1,
            "element": media.tag,
            "asset_url": urljoin(url, media.get("src")) if media.get("src") else None,
            "description": media.get("alt") or media.get("title") or media.findtext("title"),
            "caption_and_credit": " ".join(clean_text(c) for c in captions).strip() or None,
            "caption_links": [link for c in captions for link in links(c, url)],
        })
    tables = []
    for table in article.xpath(".//table[not(ancestor::table)]"):
        rows = saved_table_rows(table)
        if rows:
            tables.append({"ordinal": len(tables) + 1, "caption": table.findtext("caption"), "rows": rows})
    if not (paragraphs or tables or visuals):
        raise ValueError("Article has no source content")
    return {
        "source": "eia_news", "url": url, "published_on": published.isoformat(),
        "metadata": eia_metadata(doc, article, url, expected_date),
        "title": clean_text(title), "paragraphs": paragraphs, "visuals": visuals,
        "tables": tables, "links": links(article, url),
    }


def saved_table_rows(table):
    """EIA tables drop rows without cells (and keep the caption's own text)."""
    return [row for row in table_rows(table) if row]


def legacy_metadata(raw, url):
    doc = html.fromstring(raw)
    return eia_metadata(doc, article_body(doc), url)


def save_articles(run, entries, since=None):
    for published, _, url in entries:
        try:
            run.page(url, partial(parse_article, url=url, expected_date=published), since=since)
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Failed to ingest {url}: {exc}") from exc


def collect(run):
    """Collect articles from the dated yearly archives."""
    since = run.since_again(READ_AGAIN)
    save_articles(run, archive_window(run, endpoints("eia_news"), since), since)


def recent(run):
    """Collect the items currently in the RSS feed."""
    urls = endpoints("eia_news")
    save_articles(run, feed_articles(run.read, urls["Discover"], urls["Backfill"]))
