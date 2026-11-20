"""BLS CPI release PDFs, as-published changes and the three separate index series."""

from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from . import pdf
from .common import clean_text, document, endpoints, parse_html
from .storage import ROOT


SERIES = {"All items": "CUUR0000SA0", "Energy": "CUUR0000SA0E",
          "All items less food and energy": "CUUR0000SA0L1E"}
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
        for href in page.xpath("//a/@href"):
            url = urljoin(archive, href)
            match = re.search(r"/archives/cpi_(\d{8})\.htm$", url)
            if not match or url in found:
                continue
            found.add(url)
            day = datetime.strptime(match[1], "%m%d%Y").date()
            if run.includes(day):
                yield day, url, urljoin(FRASER_FILES, f"cpi_{day:%Y%m%d}.pdf")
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
            if not period or title.lower().startswith("notice"):
                continue
            if not run.since.year - 1 <= int(period[2]) <= run.until.year:
                continue
            if datetime.strptime(period[0], "%B %Y").date() > run.until:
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
            pdf = item.xpath('string(//meta[@name="citation_pdf_url"]/@content)')
            if not pdf:
                raise ValueError(f"Missing PDF link: {item_url}")
            pdf = urljoin(item_url, pdf).replace("stlouisfed.org//docs/", "stlouisfed.org/files/docs/")
            yield day, urljoin(archive, f"/news.release/archives/cpi_{day:%m%d%Y}.htm"), pdf


def published_rates(parsed, reference):
    rows = pdf.labeled_rows(parsed, "Table 1. Consumer Price Index for All Urban Consumers", SERIES)
    end = reference.strftime("%b %Y").lower()
    previous_month = (reference.replace(day=1) - timedelta(days=1)).strftime("%b %Y").lower()
    previous_year = reference.replace(year=reference.year - 1).strftime("%b %Y").lower()
    headings = {
        f"seasonally adjusted percent change {previous_month} {end}": "month_change_sa_percent",
        f"unadjusted percent change {previous_year} {end}": "year_change_nsa_percent",
    }
    rates = []
    for name, code in SERIES.items():
        page, cells = rows[name]
        values = {}
        for heading, text in cells:
            key = re.sub(r"[.\s–—−-]+", " ", str(heading)).strip().lower()
            field = headings.get(key)
            if field is None:
                continue
            if field in values:
                raise ValueError(f"Duplicate {field} column for {name} on page {page}")
            value = text.strip().replace("−", "-")
            if value in {"-", "–", "—"}:
                values[field] = None
            elif re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value):
                values[field] = float(value)
            else:
                raise ValueError(f"Invalid {field} for {name} on page {page}: {text!r}")
        if values.keys() != set(headings.values()):
            raise ValueError(f"Missing CPI comparison for {name}, {end}, page {page}")
        rates.append({"measure": name, "unadjusted_index_series_id": code,
                      "source_table": "Table 1", "source_page": page, **values})
    return rates


def release_document(parsed, day, url, pdf_url):
    pages = pdf.text_by_page(parsed)
    first = " ".join(pages.get(1, "").split())
    period = re.search(r"CONSUMER PRICE INDEX\s*[-–—]\s*([A-Z]+\s+\d{4})", first, re.I)
    embargo = re.search(r"(\d{1,2}):(\d{2})\s*a\.m\.\s*\(ET\)\s*\w+,\s*(\w+ \d{1,2}, \d{4})", first, re.I)
    if not period or not embargo or datetime.strptime(embargo[3], "%B %d, %Y").date() != day:
        raise ValueError(f"CPI release identity disagrees with archive: {pdf_url}")
    reference = datetime.strptime(period[1], "%B %Y")
    doc = document("bls", url, "Consumer Price Index — " + period[1].title(), day, "cpi_release")
    stamp = datetime.combine(day, datetime.min.time(), tzinfo=ZoneInfo("America/New_York"))
    stamp = stamp.replace(hour=int(embargo[1]), minute=int(embargo[2]))
    doc["metadata"].update(raw_media_type="application/pdf", retrieved_from=pdf_url, published_at=stamp.isoformat(),
                           published_at_source="release_embargo")
    doc.update(reference_month=reference.strftime("%Y-%m"), page_count=len(parsed.pages),
               page_numbers=list(pages), paragraphs=list(pages.values()),
               cpi_rates=published_rates(parsed, reference),
               links=[{"url": pdf_url, "label": "BLS release PDF archived by FRASER"
                       if "fraser.stlouisfed.org" in pdf_url else "BLS release PDF"}])
    return doc


def save_release(run, doc, raw):
    # A new parser can change the prose layout of the same PDF. Keep the snapshot
    # and any existing passage citations when the published numbers still agree.
    def rates(record):
        return {r["measure"]: (r["month_change_sa_percent"], r["year_change_nsa_percent"])
                for r in record.get("cpi_rates", [])}

    latest = run.db.execute("""SELECT id, document_json FROM snapshots WHERE raw_html = ?
        AND id = (SELECT max(id) FROM snapshots WHERE url = ?)""", (raw, doc["url"])).fetchone()
    if latest:
        previous = json.loads(latest[1])
        if previous.get("reference_month") == doc["reference_month"] and rates(previous) == rates(doc):
            parsed_file = doc["metadata"]["parsed_file"]
            if previous["metadata"].get("parsed_file") != parsed_file:
                with run.db:
                    run.db.execute("""UPDATE snapshots SET document_json =
                        json_set(document_json, '$.metadata.parsed_file', ?) WHERE id = ?""", (parsed_file, latest[0]))
            run.processed += 1
            return
    run.save(doc, raw)


def collect(run):
    urls = endpoints("bls")
    run.db.execute((ROOT / "schema/bls_cpi_rates.sql").read_text())
    for day, url, pdf_url in releases(run, urls):
        try:
            raw = run.read(pdf_url)
        except HTTPError as error:
            if error.code not in (404, 410):
                raise
            pdf_url = url.removesuffix(".htm") + ".pdf"
            raw = run.read(pdf_url)
        parsed, parsed_file = pdf.parse_download(raw, pdf_url, run.data_dir)
        doc = release_document(parsed, day, url, pdf_url)
        path, _, _ = run.asset("bls", "cpi_release_pdf", pdf_url, raw, Path("research_sources/bls"),
                               doc["reference_month"] + ".pdf", reference_month=doc["reference_month"],
                               published_on=str(day), publisher_url=url, parsed_file=str(parsed_file))
        doc["metadata"].update(original_file=str(path), parsed_file=str(parsed_file))
        save_release(run, doc, raw)

    for code in SERIES.values():
        # The unregistered BLS API permits up to ten years per request.
        for start in range(run.since.year - 1, run.until.year + 1, 10):
            end = min(start + 9, run.until.year)
            url = urls["Check figures"].replace("CUUR0000SA0", code) + f"?startyear={start}&endyear={end}"
            raw = run.read(url)
            payload = json.loads(raw)
            items = payload.get("Results", {}).get("series", [])
            if payload.get("status") != "REQUEST_SUCCEEDED" or len(items) != 1 or items[0]["seriesID"] != code or not items[0]["data"]:
                raise ValueError(f"Missing BLS series {code} for {start}–{end}")
            run.asset("bls", "index_series", url, raw, Path("research_sources/bls"), code + ".json", series_id=code)
