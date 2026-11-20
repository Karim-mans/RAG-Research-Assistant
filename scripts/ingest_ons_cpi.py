"""Collect ONS monthly inflation bulletins by release date and check their annual rates."""

import argparse
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
import sys
from urllib.parse import urljoin


if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.ingestion.common import endpoints, fetch, links, parse_html
from scripts.ingestion.storage import ROOT, prepare_database, store_article


SERIES_IDS = {"CPI": "D7G7", "CPIH": "L55O"}
RATE = re.compile(
    r"^The Consumer Prices Index[^()]*\((CPIH?)\) (rose|fell) by (\d+(?:\.\d+)?)% "
    r"in the 12 months to ([A-Za-z]+ \d{4})\b"
)


def download(url):
    time.sleep(2)
    return fetch(url)


def text(node):
    return " ".join(node.text_content().split())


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
    month_label = title.rsplit(":", 1)[-1].strip()
    month = datetime.strptime(month_label, "%B %Y").strftime("%Y-%m")
    date_line = text(page.xpath('//span[normalize-space(.)="Release date:"]/parent::*')[0])
    published = datetime.strptime(date_line.split(":", 1)[1].strip(), "%d %B %Y").date()
    if published != release_day:
        raise ValueError(f"Release date disagrees with archive at {url}")

    rates = {}
    for ordinal, item in enumerate(page.xpath('//*[@id="main-points"]//li'), 1):
        quote = text(item)
        match = RATE.match(quote)
        if match:
            name, direction, value, period = match.groups()
            if period != month_label or name in rates:
                raise ValueError(f"Ambiguous {name} rate at {url}")
            rates[name] = {"cdid": SERIES_IDS[name], "percent": float(value) * (-1 if direction == "fell" else 1),
                           "quote": quote, "source_url": url + "#main-points", "list_item": ordinal}
    if rates.keys() != SERIES_IDS.keys():
        raise ValueError(f"Missing a headline annual rate at {url}")

    sections = page.find_class("section__content--markdown")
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
        for table in section.xpath(".//table"):
            captions = table.xpath("./caption")
            rows = [[{"element": cell.tag, "text": text(cell), "colspan": cell.get("colspan", "1"),
                      "rowspan": cell.get("rowspan", "1")} for cell in row.xpath("./th | ./td")]
                    for row in table.xpath("./tr | ./thead/tr | ./tbody/tr | ./tfoot/tr")]
            tables.append({"ordinal": len(tables) + 1, "caption": text(captions[0]) if captions else None,
                           "rows": rows})

    version_path = re.compile(re.escape(release_url) + r"/previous/v\d+")
    previous = sorted({link for href in page.xpath("//a/@href")
                       if version_path.fullmatch(link := urljoin(url, href)) and link != url})
    release_id = "ons:cpi:" + month
    edition = url.removeprefix(release_url).strip("/") or "current"
    return {
        "source": "ons", "url": url, "title": title, "published_on": published.isoformat(),
        "reference_month": month, "annual_rates": rates, "correction_notices": notices,
        "paragraphs": paragraphs, "tables": tables, "visuals": visuals, "links": article_links,
        "metadata": {"document_id": release_id if edition == "current" else f"{release_id}:{edition}",
                     "release_id": release_id, "release_url": release_url, "edition": edition,
                     "document_type": "statistical_bulletin", "publisher_document_type": "Statistical bulletin",
                     "language": "en-gb", "published_at": None, "published_at_source": None, "updated_at": None},
    }, previous


def collect(db, since, until, read=download):
    urls = endpoints("ons")
    archive = urls["Discover and backfill"]
    cpi_series = urls["Check figures"]
    releases = discover(archive, since, until, read)
    prepare_database(db)
    db.execute("""CREATE TABLE IF NOT EXISTS ons_series_snapshots (
        cdid TEXT NOT NULL, url TEXT NOT NULL, retrieved_at TEXT NOT NULL,
        sha256 TEXT NOT NULL, raw_json BLOB NOT NULL, PRIMARY KEY (cdid, sha256))""")
    db.execute((ROOT / "schema/ons_headline_rates.sql").read_text())
    series = {}
    for name, cdid in SERIES_IDS.items():
        url = cpi_series.replace("/d7g7/", f"/{cdid.lower()}/")
        raw = read(url)
        payload = json.loads(raw)
        if payload["description"]["cdid"] != cdid:
            raise ValueError(f"Unexpected series at {url}")
        series[name] = {datetime.strptime(v["date"], "%Y %b").strftime("%Y-%m"): v["value"]
                        for v in payload["months"]}
        with db:
            db.execute("INSERT OR IGNORE INTO ons_series_snapshots VALUES (?, ?, ?, ?, ?)",
                       (cdid, url, datetime.now(timezone.utc).isoformat(), hashlib.sha256(raw).hexdigest(), raw))
    saved = editions = checked = 0
    differences = []
    for release_url, release_day in sorted(releases.items(), key=lambda entry: entry[1]):
        pending = [release_url]
        visited = set()
        while pending:
            url = pending.pop()
            if url in visited:
                continue
            visited.add(url)
            raw = read(url)
            doc, previous = read_bulletin(raw, url, release_url, release_day)
            pending.extend(previous)
            if url == release_url:
                for name, rate in doc["annual_rates"].items():
                    value = series[name].get(doc["reference_month"])
                    if value is None or Decimal(value) != Decimal(str(rate["percent"])):
                        differences.append((url, name, rate["percent"], value))
                    checked += 1
            saved += store_article(db, doc, raw)
            editions += 1
    return len(releases), editions, saved, checked, differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", required=True, type=date.fromisoformat)
    parser.add_argument("--until", type=date.fromisoformat, default=date.today())
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3")
    args = parser.parse_args()
    if args.since > args.until:
        parser.error("--since must be on or before --until")
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(args.db)) as db:
        releases, editions, saved, checked, differences = collect(db, args.since, args.until)
    print(f"{releases} releases, {editions} editions, {saved} new snapshots. "
          f"{checked - len(differences)}/{checked} headline rates match the ONS series.")
    for url, name, reported, value in differences:
        print(f"{url} {name}: bulletin {reported}, current time series {value}")


if __name__ == "__main__":
    main()
