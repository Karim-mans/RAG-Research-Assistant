"""Download CPI release PDFs and the series configured in the source inventory."""

from datetime import datetime
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urljoin

from . import pdf
from .common import clean_text, source_entry, parse_html


FRASER_FILES = "https://fraser.stlouisfed.org/files/docs/publications/bls/newsreleases/cpi/"
MONTH = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December) (\d{4})\b", re.I)


def releases(run, urls):
    archive = urls["Backfill"]
    try:
        page = parse_html(run.read(archive))
    except HTTPError as error:
        if error.code not in (403, 429):
            raise
    else:
        found = set()
        for link in page.xpath("//a[@href]"):
            url = urljoin(archive, link.get("href"))
            match = re.search(r"/archives/cpi_(\d{8})\.htm$", url)
            if not match or url in found:
                continue
            found.add(url)
            day = datetime.strptime(match[1], "%m%d%Y").date()
            if run.includes(day):
                yield day, url, urljoin(FRASER_FILES, f"cpi_{day:%Y%m%d}.pdf"), clean_text(link)
        if found:
            return

    # FRASER lists reference months. Its individual catalogue records give publication dates.
    base = urls["Download archived releases"].partition("?")[0]
    seen = set()
    for decade in range((run.since.year - 1) // 10 * 10, run.until.year + 1, 10):
        directory = f"{base}?browse={decade}s"
        items = parse_html(run.read(directory)).xpath('//a[@data-type="item" and @href]')
        if not items:
            raise ValueError(f"Missing FRASER issue list: {directory}")
        for link in items:
            title = clean_text(link)
            period = MONTH.search(title)
            if period:
                reference = datetime.strptime(period[0], "%B %Y").date()
                if reference.year < run.since.year - 1 or reference > run.until:
                    continue
            item_url = urljoin(directory, link.get("href"))
            if item_url in seen:
                continue
            seen.add(item_url)
            item = parse_html(run.read(item_url))
            records = [json.loads(s) for s in item.xpath('//script[@type="application/ld+json"]/text()')]
            info = next((r for r in records if isinstance(r, dict) and r.get("datePublished")), None)
            if not info:
                raise ValueError(f"Missing FRASER publication date: {item_url}")
            day = datetime.strptime(info["datePublished"], "%B %d, %Y").date()
            if not run.includes(day):
                continue
            pdf_url = item.xpath('string(//meta[@name="citation_pdf_url"]/@content)')
            if not pdf_url:
                raise ValueError(f"Missing PDF link: {item_url}")
            pdf_url = urljoin(item_url, pdf_url).replace("stlouisfed.org//docs/", "stlouisfed.org/files/docs/")
            yield day, urljoin(archive, f"/news.release/archives/cpi_{day:%m%d%Y}.htm"), pdf_url, title


def collect(run):
    source = source_entry("bls")
    urls = {item["role"]: item["url"] for item in source["access"]}
    for day, url, pdf_url, title in releases(run, urls):
        try:
            raw = run.read(pdf_url)
        except HTTPError as error:
            if error.code not in (404, 410):
                raise
            pdf_url = url.removesuffix(".htm") + ".pdf"
            raw = run.read(pdf_url)
        _, parsed_file = pdf.parse_download(raw, pdf_url, run.data_dir)
        run.asset("bls", "cpi_release_pdf", pdf_url, raw, Path("research_sources/bls"),
                  f"{day}.pdf", published_on=str(day), publisher_url=url, parsed_file=str(parsed_file),
                  title=title or f"{source['publisher']} · {day}")
        run.processed += 1

    for code in source["series_ids"]:
        # The unregistered BLS API permits up to ten years per request.
        for start in range(run.since.year - 1, run.until.year + 1, 10):
            end = min(start + 9, run.until.year)
            url = urljoin(urls["Check figures"], code) + f"?startyear={start}&endyear={end}"
            raw = run.read(url)
            payload = json.loads(raw)
            items = payload.get("Results", {}).get("series", [])
            if payload.get("status") != "REQUEST_SUCCEEDED" or len(items) != 1 or items[0]["seriesID"] != code or not items[0]["data"]:
                raise ValueError(f"Missing BLS series {code} for {start}–{end}")
            run.asset("bls", "index_series", url, raw, Path("research_sources/bls"), code + ".json", series_id=code)
