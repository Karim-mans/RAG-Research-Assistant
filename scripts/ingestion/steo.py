"""EIA Short-Term Energy Outlook editions and vintage-specific energy price forecasts."""

from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit

from . import pdf
from .common import clean_text, endpoints, parse_html


def collect(run):
    archive = endpoints("eia_steo")["Discover and backfill"]
    raw = run.read(archive)
    run.asset("eia_steo", "archive", archive, raw, Path("eia_steo/archive"), "outlook.php")
    run.db.executescript("""CREATE TABLE IF NOT EXISTS steo_assets (
        edition TEXT NOT NULL, released_on TEXT NOT NULL, kind TEXT NOT NULL, sha256 TEXT NOT NULL,
        url TEXT NOT NULL, local_path TEXT NOT NULL, retrieved_at TEXT NOT NULL, PRIMARY KEY(edition,kind,sha256));""")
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
        if not run.includes(day):
            continue
        edition_assets = []
        for cell in cells[2:]:
            for href in cell.xpath(".//a/@href"):
                url = urljoin(archive, href)
                name = Path(urlsplit(url).path).name
                ext = Path(name).suffix.lower()
                kind = {".xlsx": "workbook", ".pdf": "report"}.get(ext, "notice")
                try:
                    data = run.read(url)
                except HTTPError as error:
                    if kind != "notice" or error.code != 404:
                        raise
                    print(f"STEO notice for {edition} returned 404: {url}")
                    continue
                if kind == "report" and not data.startswith(b"%PDF"):
                    raise ValueError(f"Expected STEO report PDF: {url}")
                metadata = {"edition": edition, "released_on": str(day)}
                if data.startswith(b"%PDF"):
                    _, parsed_file = pdf.parse_download(data, url, run.data_dir)
                    metadata["parsed_file"] = str(parsed_file)
                path, digest, stamp = run.asset("eia_steo", kind, url, data, Path("eia_steo") / edition,
                                               name, **metadata)
                edition_assets.append((edition, str(day), kind, digest, url, str(path), stamp))
        if not edition_assets:
            raise ValueError(f"No files linked for STEO edition {edition}")
        with run.db:
            before = run.db.total_changes
            run.db.executemany("INSERT OR IGNORE INTO steo_assets VALUES (?,?,?,?,?,?,?)", edition_assets)
            run.added += run.db.total_changes - before
        run.processed += len(edition_assets)
    if not found:
        raise ValueError(f"No STEO editions at {archive}")
