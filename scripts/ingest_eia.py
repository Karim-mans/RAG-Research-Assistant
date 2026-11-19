"""Collect EIA Today in Energy articles from its dated archives or current RSS feed."""

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from lxml import html


ROOT = Path(__file__).resolve().parents[1]
ARTICLE = "https://www.eia.gov/todayinenergy/detail.php"


def fetch(url):
    request = Request(url, headers={"User-Agent": "MacroEnergyResearchAssistant/0.1"})
    with urlopen(request, timeout=30) as response:
        return response.read()


def clean_text(element):
    # Preserve spaces across explicit line breaks and inline markup.
    return " ".join(" ".join(element.itertext()).split())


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


def links(node, url):
    return [
        {"label": clean_text(a), "url": urljoin(url, a.get("href"))}
        for a in node.xpath('.//a[@href]')
        if urlsplit(urljoin(url, a.get("href"))).scheme in {"http", "https"}
    ]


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
    if not paragraphs:
        raise ValueError("Article has no text passages")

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
    return {
        "source": "eia_news", "url": url, "published_on": published.isoformat(),
        "metadata": eia_metadata(doc, article, url, expected_date),
        "title": clean_text(title), "paragraphs": paragraphs, "visuals": visuals,
        "tables": tables, "links": links(article, url),
    }


def store_article(db, document, raw):
    evidence = {k: v for k, v in document.items() if k != "metadata"}
    digest = hashlib.sha256(json.dumps(evidence, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    metadata = document["metadata"].copy()
    with db:
        db.execute("BEGIN IMMEDIATE")
        latest = db.execute(
            "SELECT id, content_hash, json_extract(document_json, '$.metadata'), "
            "json_extract(document_json, '$.published_on') FROM snapshots "
            "WHERE json_extract(document_json, '$.metadata.document_id') = ? ORDER BY id DESC LIMIT 1",
            (metadata["document_id"],),
        ).fetchone()
        if latest:
            row_id, previous_hash, previous_json, previous_day = latest
            previous = json.loads(previous_json)
            if previous_day == document["published_on"] and previous["published_at"]:
                if not metadata["published_at"] or (metadata["published_at_source"] == "rss"
                                                    and previous["published_at_source"] == "article"):
                    metadata["published_at"] = previous["published_at"]
                    metadata["published_at_source"] = previous["published_at_source"]
            if previous_hash == digest:
                if metadata == previous:
                    return False
                # Feed evidence can improve the precision without creating a publisher revision.
                with_feed_time = dict(previous, published_at=metadata["published_at"], published_at_source="rss")
                if previous["published_at"] is None and metadata == with_feed_time:
                    db.execute("UPDATE snapshots SET document_json = json_set(document_json, '$.metadata', "
                               "json(?)) WHERE id = ?", (json.dumps(metadata, ensure_ascii=False), row_id))
                    return False
        content = json.dumps(dict(document, metadata=metadata), ensure_ascii=False, sort_keys=True)
        db.execute(
            "INSERT INTO snapshots (url, retrieved_at, content_hash, document_json, raw_html) "
            "VALUES (?, ?, ?, ?, ?)",
            (document["url"], datetime.now(timezone.utc).isoformat(), digest, content, raw),
        )
    return True


def prepare_database(db):
    """Upgrade saved snapshots in a single transaction, entirely from local evidence."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 1:
            return 0
        if version != 0:
            raise ValueError(f"Unsupported database schema version {version}")
        db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY, url TEXT NOT NULL, retrieved_at TEXT NOT NULL,
            content_hash TEXT NOT NULL, document_json TEXT NOT NULL, raw_html BLOB NOT NULL
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS snapshots_by_url ON snapshots(url, id)")
        count = 0
        for row_id, url, source, raw in db.execute(
                "SELECT id, url, json_extract(document_json, '$.source'), raw_html FROM snapshots ORDER BY id"):
            if source != "eia_news":
                raise ValueError(f"No metadata migration for {source} at snapshot {row_id}")
            doc = html.fromstring(raw)
            metadata = eia_metadata(doc, article_body(doc), url)
            db.execute("UPDATE snapshots SET document_json = json_set(document_json, '$.metadata', json(?)) "
                       "WHERE id = ?", (json.dumps(metadata, ensure_ascii=False), row_id))
            count += 1
        db.execute("CREATE INDEX snapshots_by_document ON snapshots("
                   "json_extract(document_json, '$.metadata.document_id'), id)")
        db.execute((ROOT / "schema/document_metadata.sql").read_text())
        db.execute("PRAGMA user_version = 1")
        return count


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
    catalog = json.loads((ROOT / "sources.json").read_text())
    source = next(s for s in catalog["sources"] if s["id"] == "eia_news")
    urls = {endpoint["role"]: endpoint["url"] for endpoint in source["access"]}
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
