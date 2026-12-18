"""Ofgem quarterly cap announcements, press releases, PDFs and rate models."""

from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree
from zipfile import ZipFile

from ..common import clean_text, document, endpoints, extract_body, parse_html


PERIOD = re.compile(r"1 (January|April|July|October) to (\d+ \w+) (\d{4})")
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


# How long after its announcement a saved file is downloaded again to catch a replacement at the same URL. Older
# announcements are still read nightly for new links, but their saved files are not fetched again.
REPLACEMENT_DAYS = 60

# The linked files worth searching, by Ofgem's own link text: the cap levels (tables and rates model), the final
# levelised rates (Annex 9) and the summary of changes. The page also links the workbooks behind the calculation,
# such as the methodology annexes and the demand and losses workbook, which alone is 245,000 passages a quarter.
CAP_FILE = re.compile(r"energy price cap levels|levelised cap rates model|summary of changes to energy price cap", re.I)
CAP_FILES = 4  # every quarter since 2025 links at least these; fewer may mean Ofgem reworded a link


def collect(run):
    archive = endpoints("ofgem")["Backfill rate files"]
    page = parse_html(run.read(archive))
    saved = set(run.db.execute(
        "SELECT url, sha256 FROM source_assets WHERE source_id='ofgem'"))
    saved_urls = {url for url, _ in saved}
    announced = set(run.db.execute(
        "SELECT canonical_url, published_on FROM document_metadata "
        "WHERE source_id='ofgem' AND document_type='cap_announcement'"))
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
        # The rate archive can gain new attachments after the announcement leaves the resume window.
        late = day < run.since
        if late and (not run.reconcile_since or day < run.reconcile_since):
            continue
        if day > run.until:
            continue
        if not late:
            run.save(doc, raw)
            published[day] = (start, end, url)
        cap_files = 0
        for link in section.xpath(".//a[@href]"):
            asset_url = urljoin(archive, link.get("href"))
            name = Path(unquote(urlsplit(asset_url).path)).name
            if Path(name).suffix.lower() not in {".pdf", ".xlsx"}:
                continue
            label = clean_text(link)
            if not CAP_FILE.search(label):
                continue
            cap_files += 1
            if late and asset_url in saved_urls and (run.until - day).days > REPLACEMENT_DAYS:
                continue
            # A model can be replaced at the same URL. Keep each revision once.
            data = run.read(asset_url)
            identity = (asset_url, sha256(data).hexdigest())
            if identity in saved:
                continue
            metadata = {"effective_from": str(start), "effective_through": str(end),
                        "archive_label": label, "published_on": str(day)}
            # A late file was not necessarily public on announcement day. Keep its provenance
            # without making it eligible for a historical cutoff on that unverified date.
            if late or (url, str(day)) in announced:
                metadata["announced_on"] = metadata.pop("published_on")
            if name.lower().endswith(".xlsx"):
                with ZipFile(BytesIO(data)) as book:
                    if "xl/workbook.xml" not in book.namelist() or book.testzip():
                        raise ValueError(f"Invalid Ofgem workbook: {asset_url}")
                kind = "rate_workbook"
            else:
                if not data.startswith(b"%PDF"):
                    raise ValueError(f"Expected Ofgem PDF: {asset_url}")
                kind = "pdf"
            run.asset("ofgem", kind, asset_url, data, Path("research_sources/ofgem") / str(start), name, **metadata)
            saved.add(identity)
        if cap_files < CAP_FILES:
            print(f"Ofgem links {cap_files} of the usual {CAP_FILES} cap files for {start} to {end}; "
                  f"check the link texts at {archive}.")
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
