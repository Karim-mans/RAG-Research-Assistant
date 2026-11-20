"""Collect EIA Today in Energy articles from its dated archives or current RSS feed."""

import argparse
import re
import sqlite3
import sys
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from xml.etree import ElementTree

from lxml import html


if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.ingestion.common import clean_text, endpoints, fetch, links
from scripts.ingestion.storage import ROOT, prepare_database, store_article

ARTICLE = "https://www.eia.gov/todayinenergy/detail.php"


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


def archive_articles(base, year):
    doc = html.fromstring(fetch(f"{base}?{urlencode({'my': year})}"))
    entries = []
    for link in doc.xpath('//li/h2/a[contains(@href, "detail.php")]'):
        date_node = link.getparent().getparent().find_class("date")
        url = article_url(base, link.get("href"))
        if not url or not date_node:
            raise ValueError("Archive entry has no article ID or date")
        entries.append((day(clean_text(date_node[0])), clean_text(link), url))
    if not entries:
        raise ValueError(f"No article entries in the {year} archive")
    return entries


def feed_articles(feed_url, archive_url):
    items = ElementTree.fromstring(fetch(feed_url)).findall("./channel/item")
    if not items:
        raise ValueError("The RSS feed contains no items")
    fallback = {}
    for item in items:
        try:
            published = parsedate_to_datetime(item.findtext("pubDate", ""))
        except ValueError:
            # Some RSS items omit the year. Read the date on the linked article.
            published = None
        title = " ".join(item.findtext("title", "").split())
        url = article_url(feed_url, item.findtext("link", ""))
        if not url:
            if published is None:
                raise ValueError(f"RSS item has neither a usable date nor an ID: {title}")
            if published.year not in fallback:
                fallback[published.year] = archive_articles(archive_url, published.year)
            matches = {u for d, t, u in fallback[published.year] if (d, t) == (published.date(), title)}
            if len(matches) != 1:
                raise ValueError(f"Cannot resolve RSS item {published} {title}")
            url = matches.pop()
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
            stamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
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
        rows = []
        for row in table.xpath("./tr | ./thead/tr | ./tbody/tr | ./tfoot/tr"):
            cells = [{"text": clean_text(c), "element": c.tag, "rowspan": c.get("rowspan", "1"),
                      "colspan": c.get("colspan", "1")} for c in row.xpath("./th | ./td")]
            if cells:
                rows.append(cells)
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


def legacy_metadata(raw, url):
    doc = html.fromstring(raw)
    return eia_metadata(doc, article_body(doc), url)


def ingest(entries, db_path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path)
    saved = unchanged = visuals = 0
    try:
        prepare_database(db)
        for published, _, url in entries:
            try:
                raw = fetch(url)
                document = parse_article(raw, url, published)
                if store_article(db, document, raw):
                    saved += 1
                else:
                    unchanged += 1
                visuals += len(document["visuals"])
            except (OSError, ValueError) as exc:
                raise RuntimeError(f"Failed to ingest {url}: {exc}") from exc
    finally:
        db.close()
    print(f"New snapshots: {saved}. Unchanged: {unchanged}. Visual references seen: {visuals}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--since", type=date.fromisoformat, help="First archive date (inclusive)")
    mode.add_argument("--recent", action="store_true", help="Collect items in the current RSS feed")
    mode.add_argument("--migrate-metadata", action="store_true", help="Upgrade saved snapshots offline")
    parser.add_argument("--until", type=date.fromisoformat, help="Last archive date (inclusive)")
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3")
    args = parser.parse_args()
    end = args.until or date.today()
    if args.until and not args.since or args.since and args.since > end:
        parser.error("Use --until with an archive start date on or before it")
    if args.migrate_metadata:
        if not args.db.is_file():
            parser.error(f"Database does not exist: {args.db}")
        db = sqlite3.connect(args.db)
        try:
            print(f"Snapshots upgraded: {prepare_database(db)}")
        finally:
            db.close()
        return
    urls = endpoints("eia_news")
    if args.recent:
        entries = feed_articles(urls["Discover"], urls["Backfill"])
    else:
        entries = (entry for year in range(args.since.year, end.year + 1)
                   for entry in archive_articles(urls["Backfill"], year)
                   if args.since <= entry[0] <= end)
    ingest(entries, args.db)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, ElementTree.ParseError) as error:
        sys.exit(str(error))
