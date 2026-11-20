"""Ofgem quarterly cap announcements, press releases, PDFs and rate models."""

from datetime import date, datetime
from io import BytesIO
from pathlib import Path
import re
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree
from zipfile import ZipFile

from . import pdf
from .common import clean_text, document, endpoints, extract_body, parse_html


PERIOD = re.compile(r"1 (January|April|July|October) to (\d+ \w+) (\d{4})")
RATE = re.compile(r"for your (electricity|gas) by Direct Debit.*?(\d+\.\d+) pence per kilowatt"
                  r".*?(\d+\.\d+) pence per day", re.I)


def press_links(run, sitemap):
    xml = ElementTree.fromstring(run.read(sitemap))
    if xml.tag.endswith("sitemapindex"):
        for submap in xml.findall("{*}sitemap/{*}loc"):
            yield from press_links(run, submap.text)
        return
    if not xml.tag.endswith("urlset"):
        raise ValueError(f"Unexpected sitemap format at {sitemap}")
    for item in xml.findall("{*}url"):
        url = item.findtext("{*}loc", "")
        modified = item.findtext("{*}lastmod", "")
        if modified and modified[:10] < run.since.isoformat():
            continue
        if urlsplit(url).path.startswith("/press-release/") and "energy-price-cap" in url:
            yield url


def announcement(page, url, kind, start, end):
    dates = page.xpath("//main//time/@datetime")
    if not dates:
        raise ValueError(f"Missing Ofgem publication date: {url}")
    doc = document("ofgem", url, clean_text(page.xpath("//h1")[0]), date.fromisoformat(dates[0][:10]), kind)
    extract_body(doc, page.xpath('//main//*[contains(concat(" ",@class," ")," c-wysiwyg ")]'))
    doc.update(effective_from=start.isoformat(), effective_through=end.isoformat())
    return doc


def collect(run):
    archive = endpoints("ofgem")["Backfill rate files"]
    page = parse_html(run.read(archive))
    published = {}
    sections = 0
    for section in page.xpath("//section[.//h2]"):
        match = PERIOD.fullmatch(clean_text(section.xpath(".//h2")[0]))
        if not match:
            continue
        sections += 1
        start = datetime.strptime(f"1 {match[1]} {match[3]}", "%d %B %Y").date()
        end = datetime.strptime(f"{match[2]} {match[3]}", "%d %B %Y").date()
        # Announcements precede the effective quarter. Use the date on the article for inclusion.
        if end < run.since or start.year > run.until.year + 1:
            continue
        slug = f"1-{start:%B}-and-{end.day}-{end:%B-%Y}".lower()
        url = urljoin(archive, "/news/changes-energy-price-cap-between-" + slug)
        raw = run.read(url)
        doc = announcement(parse_html(raw), url, "cap_announcement", start, end)
        day = date.fromisoformat(doc["published_on"])
        if not run.includes(day):
            continue
        rates = {}
        for passage in doc["paragraphs"]:
            rate = RATE.search(passage)
            if rate:
                rates[rate[1].lower()] = {"unit_pence_per_kwh": float(rate[2]),
                                         "standing_pence_per_day": float(rate[3]), "source_passage": passage}
        if len(rates) != 2:
            raise ValueError(f"Missing electricity or gas rates: {url}")
        doc["gb_direct_debit_rates"] = rates
        run.save(doc, raw)
        published[day] = (start, end, url)
        for link in section.xpath(".//a[@href]"):
            label = clean_text(link).lower()
            if not label.startswith(("energy price cap levels", "summary of changes", "final levelised cap rates")):
                continue
            asset_url = urljoin(archive, link.get("href"))
            name = Path(unquote(urlsplit(asset_url).path)).name
            data = run.read(asset_url)
            metadata = {"effective_from": str(start), "effective_through": str(end),
                        "archive_label": clean_text(link)}
            if name.lower().endswith(".xlsx"):
                with ZipFile(BytesIO(data)) as book:
                    if "xl/workbook.xml" not in book.namelist() or book.testzip():
                        raise ValueError(f"Invalid Ofgem workbook: {asset_url}")
                kind = "rate_workbook"
            else:
                if not data.startswith(b"%PDF"):
                    raise ValueError(f"Expected Ofgem PDF: {asset_url}")
                _, parsed_file = pdf.parse_download(data, asset_url, run.data_dir)
                metadata["parsed_file"] = str(parsed_file)
                kind = "cap_table" if label.startswith("energy price cap levels") else "change_summary"
            run.asset("ofgem", kind, asset_url, data, Path("research_sources/ofgem") / str(start), name, **metadata)
    if not sections:
        raise ValueError(f"No cap periods found at {archive}")
    if not published:
        return
    matched = set()
    for url in dict.fromkeys(press_links(run, urljoin(archive, "/sitemap.xml"))):
        raw = run.read(url)
        page = parse_html(raw)
        dates = page.xpath("//main//time/@datetime")
        if not dates:
            raise ValueError(f"Missing press release date: {url}")
        day = date.fromisoformat(dates[0][:10])
        if day in published:
            start, end, consumer = published[day]
            doc = announcement(page, url, "cap_press_release", start, end)
            doc["consumer_announcement_url"] = consumer
            run.save(doc, raw)
            matched.add(day)
    for day in sorted(published.keys() - matched):
        print(f"Ofgem has no matching press release in the sitemap for the {day} announcement.")
