"""Collect ONS monthly inflation bulletins and source series by release date."""

from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from urllib.parse import urljoin

from ..common import endpoints, links, parse_html, source_entry, table_rows


# Seconds between requests to the ONS website.
REQUEST_INTERVAL = 2
# How long a bulletin is read again for a correction. ONS corrected April 2025's 15 days after its release.
READ_AGAIN = timedelta(days=62)


def text(node):
    return " ".join(node.text_content().split())


def saved_table_rows(table):
    """ONS reads each cell's text as one string, so inline markup does not add spaces."""
    return table_rows(table, text)


def discover(archive, since, until, read):
    url = archive
    seen = set()
    releases = {}
    while url:
        if url in seen:
            raise ValueError(f"Repeated ONS archive page: {url}")
        seen.add(url)
        page = parse_html(read(url))
        entries = page.xpath('//li[.//h2/a[@data-gtm-search-result-release-date]]//h2/a')
        if not entries:
            raise ValueError(f"No dated release entries at {url}")
        dates = []
        for entry in entries:
            released = datetime.strptime(entry.get("data-gtm-search-result-release-date"), "%Y%m%d").date()
            dates.append(released)
            if since <= released <= until:
                releases[urljoin(url, entry.get("href"))] = released
        if min(dates) < since:
            break
        following = page.xpath('//a[@rel="next"]/@href')
        url = urljoin(url, following[0]) if following else None
    return releases


def read_bulletin(raw, url, release_url, release_day):
    page = parse_html(raw)
    title = text(page.xpath("//h1")[0])
    sections = page.find_class("section__content--markdown") or page.xpath("//main") or page.xpath("//body")
    paragraphs, visuals, tables, article_links, notices = [], [], [], [], []
    for section in sections:
        article_links.extend(links(section, url))
        if section.find_class("alert-bulletins__date"):
            notice = {"date_as_displayed": text(section.find_class("alert-bulletins__date")[0]),
                      "text": text(section), "links": links(section, url)}
            notices.append(notice)
            paragraphs.append(notice["text"])
            continue
        for node in section.xpath(".//h2 | .//h3 | .//p[not(ancestor::li)] | .//li[not(.//li)]"):
            if node.xpath("ancestor::table") or any("print--hide" in a.classes for a in node.iterancestors()):
                continue
            if line := text(node):
                paragraphs.append(line)
        for chart in section.find_class("markdown-chart-container"):
            headings = chart.xpath(".//h3 | .//h4[1]")
            imgs = chart.xpath(".//img/@src")
            visuals.append({"ordinal": len(visuals) + 1, "element": "chart",
                            "description": text(headings[0]) if headings else None,
                            "asset_url": urljoin(url, imgs[0]) if imgs else None,
                            "caption_links": links(chart, url)})
        # ONS keeps nested and empty tables.
        for table in section.xpath(".//table"):
            captions = table.xpath("./caption")
            tables.append({"ordinal": len(tables) + 1, "caption": text(captions[0]) if captions else None,
                           "rows": saved_table_rows(table)})

    version_path = re.compile(re.escape(release_url) + r"/previous/v\d+")
    previous = sorted({link for href in page.xpath("//a/@href")
                       if version_path.fullmatch(link := urljoin(url, href)) and link != url})
    release_id = "ons:" + release_url.rstrip("/").rsplit("/", 1)[-1]
    edition = url.removeprefix(release_url).strip("/") or "current"
    return {
        "source": "ons", "url": url, "title": title, "published_on": release_day.isoformat(),
        "correction_notices": notices,
        "paragraphs": paragraphs, "tables": tables, "visuals": visuals, "links": article_links,
        "metadata": {"document_id": release_id if edition == "current" else f"{release_id}:{edition}",
                     "release_id": release_id, "release_url": release_url, "edition": edition,
                     "document_type": "statistical_bulletin", "publisher_document_type": "Statistical bulletin",
                     "language": "en-gb", "published_at": None, "published_at_source": None, "updated_at": None},
    }, previous


def collect_edition(run, url, release_url, release_day, release_id, since):
    """Save one version of a bulletin, and give the addresses of the versions it says came before it."""
    previous = []

    def parse(raw):
        doc, found = read_bulletin(raw, url, release_url, release_day)
        if release_id:
            meta = doc["metadata"]
            meta["release_id"] = release_id
            meta["document_id"] = release_id if url == release_url else f"{release_id}:{meta['edition']}"
        previous.extend(found)
        return doc

    run.page(url, parse, since=since)
    return previous


def collect(run):
    urls = endpoints("ons")
    since = run.since_again(READ_AGAIN)
    releases = discover(urls["Discover and backfill"], since, run.until, run.read)
    for cdid in source_entry("ons")["series_ids"]:
        url = urls["Series URL template"].format(series_id=cdid.lower())
        raw = run.read(url)
        payload = json.loads(raw)
        if payload["description"]["cdid"] != cdid:
            raise ValueError(f"Unexpected series at {url}")
        run.asset("ons", "index_series", url, raw, Path("research_sources/ons"), f"{cdid}.json",
                  series_id=cdid, title=cdid)
    for release_url, release_day in sorted(releases.items(), key=lambda entry: entry[1]):
        prior = run.db.execute("""SELECT document_json->>'$.metadata.release_id' FROM snapshots
                                  WHERE url=? ORDER BY id DESC LIMIT 1""", (release_url,)).fetchone()
        pending = [release_url]
        visited = set()
        while pending:
            url = pending.pop()
            if url in visited:
                continue
            visited.add(url)
            pending.extend(collect_edition(run, url, release_url, release_day, prior and prior[0], since))
