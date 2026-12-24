"""EIA Short-Term Energy Outlook editions and vintage-specific energy price forecasts."""

from datetime import datetime, timedelta
from functools import partial
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit

from ..common import clean_text, endpoints, parse_html
from ..evidence import Unreadable, file_id, prepared_files


# How long an edition's workbook and report are downloaded again: EIA puts a corrected one at the same address.
READ_AGAIN = timedelta(days=14)
# How the name of the workbook of an edition's tables ends, the one the Forecast Explorer reads (scripts/forecasts/steo.py).
TABLES = "_base.xlsx"


def collect_file(run, kind, url, edition, day, held):
    """Save one of an edition's files, unless it is one of the copies `held`, by their digests. Gives whether it was
    read: a notice may be missing or empty."""
    name = Path(urlsplit(url).path).name
    try:
        data = run.read(url)
    except HTTPError as error:
        if kind != "notice" or error.code != 404:
            raise
        print(f"STEO notice for {edition} returned 404: {url}")
        return False
    if kind == "report" and not data.startswith(b"%PDF"):
        raise ValueError(f"Expected STEO report PDF: {url}")
    if sha256(data).hexdigest() in held:
        run.files += 1
        return True
    try:
        run.asset("eia_steo", kind, url, data, Path("eia_steo") / edition, name, edition=edition, released_on=str(day))
    except Unreadable as error:
        if kind != "notice":
            raise
        print(f"STEO notice for {edition} left out. {error}")
        return False
    return True


def parsed(cell, form):
    try:
        return datetime.strptime(clean_text(cell), form).date()
    except ValueError:
        return None


def collect(run):
    again = run.since_again(READ_AGAIN)
    archive = endpoints("eia_steo")["Discover and backfill"]
    raw = run.read(archive)
    run.asset("eia_steo", "archive", archive, raw, Path("eia_steo/archive"), "outlook.php")
    # A workbook and report can be linked on different days under the original release date. One that was saved but could
    # never be read is asked for again.
    prepared, saved = prepared_files(run.db), {}
    for edition, url, digest in run.db.execute(
            "SELECT metadata_json->>'$.edition', url, sha256 FROM source_assets WHERE source_id='eia_steo' "
            "AND kind IN ('report','workbook')"):
        if file_id("eia_steo", url, digest) in prepared:
            saved.setdefault((edition, url), set()).add(digest)
    found, half_read = [], []
    for row in parse_html(raw).xpath("//tr[td]"):
        cells = row.xpath("./td")
        if len(cells) < 2:
            continue
        month, day = parsed(cells[0], "%B %Y"), parsed(cells[1], "%m/%d/%Y")
        if not (month and day):
            if month or day:
                half_read.append((month or day, " | ".join(clean_text(cell) for cell in cells[:2])))
            continue
        edition = f"{month:%Y-%m}"
        found.append(day)
        earlier = day < run.since
        if not run.includes(day) and not (earlier and run.reconcile_since and day >= run.reconcile_since):
            continue
        linked, tables = 0, False
        for cell in cells[2:]:
            for href in cell.xpath(".//a/@href"):
                url = urljoin(archive, href)
                tables = tables or urlsplit(url).path.endswith(TABLES)
                ext = Path(urlsplit(url).path).suffix.lower()
                kind = {".xlsx": "workbook", ".pdf": "report"}.get(ext, "notice")
                held = saved.get((edition, url), set())
                if earlier and (kind == "notice" or held and day < again):
                    continue
                read = run.renew(url, held, partial(collect_file, run, kind, url, edition, day, held))
                run.processed += bool(read)
                linked += bool(read or held)
        if not earlier and not linked:
            raise ValueError(f"No files linked for STEO edition {edition}")
        if not tables and again <= day < run.until:
            run.note(f"The outlook of {month:%B %Y} links no tables workbook (a name ending in {TABLES}), so the Forecast "
                     f"Explorer cannot show it; check {archive}.")
    if not found:
        raise ValueError(f"No STEO editions at {archive}")
    for day, row in half_read:  # old rows have always had their oddities; one after the newest read is an edition missed
        if day > max(found):
            run.note(f"The outlook's list has a row that cannot be read ({row}), so its edition is not collected; "
                     f"check {archive}.")
