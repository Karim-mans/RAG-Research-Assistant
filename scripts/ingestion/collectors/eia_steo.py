"""EIA Short-Term Energy Outlook editions and vintage-specific energy price forecasts."""

from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit

from ..common import clean_text, endpoints, parse_html
from ..evidence import Unreadable, file_id, prepared_files


def collect(run):
    archive = endpoints("eia_steo")["Discover and backfill"]
    raw = run.read(archive)
    run.asset("eia_steo", "archive", archive, raw, Path("eia_steo/archive"), "outlook.php")
    # A workbook and report can be linked on different days under the original release date. One that was saved but could
    # never be read is asked for again.
    prepared = prepared_files(run.db)
    saved = {(edition, url) for edition, url, digest in run.db.execute(
        "SELECT metadata_json->>'$.edition', url, sha256 FROM source_assets WHERE source_id='eia_steo' "
        "AND kind IN ('report','workbook')") if file_id("eia_steo", url, digest) in prepared}
    found = 0
    for row in parse_html(raw).xpath("//tr[td]"):
        cells = row.xpath("./td")
        if len(cells) < 2:
            continue
        try:
            edition = datetime.strptime(clean_text(cells[0]), "%B %Y").strftime("%Y-%m")
            day = datetime.strptime(clean_text(cells[1]), "%m/%d/%Y").date()
        except ValueError:
            continue
        found += 1
        earlier = day < run.since
        if not run.includes(day) and not (earlier and run.reconcile_since and day >= run.reconcile_since):
            continue
        edition_files = 0
        for cell in cells[2:]:
            for href in cell.xpath(".//a/@href"):
                url = urljoin(archive, href)
                name = Path(urlsplit(url).path).name
                ext = Path(name).suffix.lower()
                kind = {".xlsx": "workbook", ".pdf": "report"}.get(ext, "notice")
                if earlier and (kind == "notice" or (edition, url) in saved):
                    continue
                try:
                    data = run.read(url)
                except HTTPError as error:
                    if kind != "notice" or error.code != 404:
                        raise
                    print(f"STEO notice for {edition} returned 404: {url}")
                    continue
                if kind == "report" and not data.startswith(b"%PDF"):
                    raise ValueError(f"Expected STEO report PDF: {url}")
                try:
                    run.asset("eia_steo", kind, url, data, Path("eia_steo") / edition, name,
                              edition=edition, released_on=str(day))
                except Unreadable as error:
                    if kind != "notice":
                        raise
                    print(f"STEO notice for {edition} left out. {error}")
                    continue
                edition_files += 1
        if not earlier and not edition_files:
            raise ValueError(f"No files linked for STEO edition {edition}")
        run.processed += edition_files
    if not found:
        raise ValueError(f"No STEO editions at {archive}")
