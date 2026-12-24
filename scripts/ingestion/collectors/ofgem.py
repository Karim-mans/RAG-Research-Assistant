"""Ofgem quarterly cap announcements, press releases, PDFs and rate models."""

from datetime import date, datetime, timedelta
from functools import partial
from hashlib import sha256
from pathlib import Path
import re
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree

from ..common import clean_text, document, endpoints, extract_body, parse_html
from ..evidence import file_id, prepared_files


PERIOD = re.compile(r"1 (January|April|July|October) to (\d+ \w+) (\d{4})")


def press_links(run, sitemap, since):
    xml = ElementTree.fromstring(run.read(sitemap))
    if xml.tag.endswith("sitemapindex"):
        for submap in xml.findall("{*}sitemap/{*}loc"):
            yield from press_links(run, submap.text, since)
        return
    if not xml.tag.endswith("urlset"):
        raise ValueError(f"Unexpected sitemap format at {sitemap}")
    for item in xml.findall("{*}url"):
        url = item.findtext("{*}loc", "")
        modified = item.findtext("{*}lastmod", "")
        if modified and modified[:10] < since.isoformat():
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


# How long after an announcement it, its press release and its saved files are read again, to catch a correction or a
# replacement at the same URL. Older announcements are still read nightly for new links, but not saved or fetched again.
REPLACEMENT_DAYS = 60
# How long an announcement's press release is looked for in the sitemap, which can list it some days late.
PRESS_RELEASE_DAYS = 7

# The linked files worth searching, by Ofgem's own link text: the cap levels (tables and rates model), the final
# levelised rates (Annex 9) and the summary of changes. The page also links the workbooks behind the calculation,
# such as the methodology annexes and the demand and losses workbook, which alone is 245,000 passages a quarter.
CAP_FILE = re.compile(r"energy price cap levels|levelised cap rates model|summary of changes to energy price cap", re.I)
CAP_FILES = 4  # every quarter since 2025 links at least these; fewer may mean Ofgem reworded a link
# How long before a quarter starts its cap must be on the page. Ofgem announces it about five weeks ahead.
ANNOUNCED_BY = timedelta(days=20)


def collect_announcement(run, url, start, end, since):
    """Save a quarter's announcement if it came out since `since`. Gives its day, or None if it could not be read again."""
    days = []

    def parse(raw):
        doc = announcement(parse_html(raw), url, "cap_announcement", start, end)
        days.append(date.fromisoformat(doc["published_on"]))
        return doc if run.includes(days[0], since) else None

    run.page(url, parse, since=since)
    return days[0] if days else None


def collect_press_release(run, url, published, since):
    """Save a press release if it came out on the day of one of these announcements. Gives that day, or None."""
    days = []

    def parse(raw):
        page = parse_html(raw)
        dates = page.xpath("//main//time/@datetime")
        if not dates:
            raise ValueError(f"Missing press release date: {url}")
        day = date.fromisoformat(dates[0][:10])
        if day not in published:
            return None
        start, end, consumer = published[day]
        doc = announcement(page, url, "cap_press_release", start, end)
        doc["consumer_announcement_url"] = consumer
        days.append(day)
        return doc

    run.page(url, parse, since=since)
    return days[0] if days else None


def collect_file(run, url, name, directory, saved, metadata):
    """Save a cap file unless this copy of it is `saved` already. A model can be replaced at the same URL."""
    data = run.read(url)
    identity = (url, sha256(data).hexdigest())
    if identity in saved:
        return
    kind = "rate_workbook" if name.lower().endswith(".xlsx") else "pdf"
    if kind == "pdf" and not data.startswith(b"%PDF"):
        raise ValueError(f"Expected Ofgem PDF: {url}")
    run.asset("ofgem", kind, url, data, directory, name, **metadata)
    saved.add(identity)


def collect(run):
    since = run.since_again(timedelta(days=REPLACEMENT_DAYS))
    archive = endpoints("ofgem")["Backfill rate files"]
    page = parse_html(run.read(archive))
    saved = set(run.db.execute(
        "SELECT url, sha256 FROM source_assets WHERE source_id='ofgem'"))
    prepared = prepared_files(run.db)
    saved_urls = {url for url, digest in saved if file_id("ofgem", url, digest) in prepared}
    announced, press_releases = ({url: date.fromisoformat(day) for url, day in run.db.execute(
        "SELECT canonical_url, published_on FROM document_metadata WHERE source_id='ofgem' AND document_type=? "
        "ORDER BY snapshot_id", (kind,))} for kind in ("cap_announcement", "cap_press_release"))
    published, quarters = {}, []
    for section in page.xpath("//section[.//h2]"):
        match = PERIOD.fullmatch(clean_text(section.xpath(".//h2")[0]))
        if not match:
            continue
        start = datetime.strptime(f"1 {match[1]} {match[3]}", "%d %B %Y").date()
        quarters.append(start)
        end = datetime.strptime(f"{match[2]} {match[3]}", "%d %B %Y").date()
        # Announcements precede the effective quarter. Use the date on the article for inclusion.
        if end < run.since or start.year > run.until.year + 1:
            continue
        slug = f"1-{start:%B}-and-{end.day}-{end:%B-%Y}".lower()
        url = urljoin(archive, "/news/changes-energy-price-cap-between-" + slug)
        day = collect_announcement(run, url, start, end, since) or announced[url]
        # The rate archive can gain new attachments after the announcement leaves the resume window.
        late = day < run.since
        if late and (not run.reconcile_since or day < run.reconcile_since):
            continue
        if day > run.until:
            continue
        if day >= since:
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
            metadata = {"effective_from": str(start), "effective_through": str(end),
                        "archive_label": label, "published_on": str(day)}
            # A late file was not necessarily public on announcement day. Keep its provenance
            # without making it eligible for a historical cutoff on that unverified date.
            if late or announced.get(url) == day:
                metadata["announced_on"] = metadata.pop("published_on")
            run.renew(asset_url, asset_url in saved_urls, partial(
                collect_file, run, asset_url, name, Path("research_sources/ofgem") / str(start), saved, metadata))
        if cap_files < CAP_FILES:
            run.note(f"Ofgem links {cap_files} of the usual {CAP_FILES} cap files for {start} to {end}; "
                     f"check the link texts at {archive}.")
    if not quarters:
        raise ValueError(f"No cap periods found at {archive}")
    due = run.until + ANNOUNCED_BY
    due = date(due.year, (due.month - 1) // 3 * 3 + 1, 1)
    if max(quarters) < due:
        run.note(f"Ofgem's page lists no price cap for the quarter from {due}; check its headings at {archive}.")
    # A press release already held is read again at its own address. The sitemap is read only to find one.
    held = {day for day in press_releases.values() if day < run.since}
    for url, day in press_releases.items():
        if day in held and day in published:
            collect_press_release(run, url, published, since)
    wanted = {day for day in published.keys() - held
              if day >= run.since or (run.until - day).days <= PRESS_RELEASE_DAYS}
    if not wanted:
        return
    matched = set()
    for url in dict.fromkeys(press_links(run, urljoin(archive, "/sitemap.xml"), min(wanted))):
        matched.add(collect_press_release(run, url, {day: published[day] for day in wanted}, since))
    for day in sorted(wanted - matched):
        run.note(f"Ofgem has no matching press release in the sitemap for the {day} announcement.")
