"""EIA Short-Term Energy Outlook editions and vintage-specific energy price forecasts."""

import calendar
from datetime import datetime
from io import BytesIO
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit

from openpyxl import load_workbook

from . import pdf
from .common import clean_text, endpoints, parse_html


SERIES = {"BREPUUS": ("USD/barrel", "Brent Spot Average"),
          "NGHHUUS": ("USD/MMBtu", "Henry Hub Spot (dollars per million Btu)")}
MONTHS = {name: index for index, name in enumerate(calendar.month_abbr) if name}


def monthly_prices(data):
    book = load_workbook(BytesIO(data), data_only=True, read_only=True)
    try:
        sheet = book["2tab"]
        rows = list(sheet.iter_rows(min_row=1, max_row=32))
        year = None
        for column, month in enumerate(rows[3]):
            if month.value not in MONTHS:
                continue
            if rows[2][column].value is not None:
                year = int(rows[2][column].value)
            if year is None:
                raise ValueError("Missing forecast year in 2tab")
            period = f"{year}-{MONTHS[month.value]:02}"
            for row in rows[4:]:
                code = row[0].value
                if code in SERIES:
                    unit, label = SERIES[code]
                    if str(row[1].value).strip() != label:
                        raise ValueError(f"Unexpected series label for {code} in 2tab")
                    cell = row[column]
                    yield code, unit, "monthly", period, float(cell.value), f"{sheet.title}!{cell.coordinate}"
    finally:
        book.close()


def annual_prices(parsed):
    labels = [label for _, label in SERIES.values()]
    rows = pdf.labeled_rows(parsed, "Table 2. Energy Prices", labels)
    for code, (unit, label) in SERIES.items():
        page, cells = rows[label]
        quarterly_years = set()
        annual = {}
        for heading, text in cells:
            header = str(heading).strip()
            if re.search(r"(?:^|\.)Q[1-4]$", header, re.I):
                # Adjacent year labels can share a merged quarterly heading.
                quarterly_years.update(re.findall(r"\b20\d{2}\b", header))
            if not header.lower().startswith("year"):
                continue
            year = re.fullmatch(r"Year\.(20\d{2})", header, re.I)
            if not year or year[1] in annual or not re.fullmatch(r"-?\d+(?:\.\d+)?", text.strip()):
                raise ValueError(f"Ambiguous annual price for {label} on page {page}: {header}, {text}")
            annual[year[1]] = float(text)
        if not annual or (quarterly_years and quarterly_years != annual.keys()):
            raise ValueError(f"Missing annual price columns for {label} on page {page}")
        for year, value in annual.items():
            yield code, unit, "annual", year, value, f"PDF p.{page}, Table 2, {label}, {year}"


def collect(run):
    archive = endpoints("eia_steo")["Discover and backfill"]
    raw = run.read(archive)
    run.asset("eia_steo", "archive", archive, raw, Path("eia_steo/archive"), "outlook.php")
    run.db.executescript("""CREATE TABLE IF NOT EXISTS steo_assets (
        edition TEXT NOT NULL, released_on TEXT NOT NULL, kind TEXT NOT NULL, sha256 TEXT NOT NULL,
        url TEXT NOT NULL, local_path TEXT NOT NULL, retrieved_at TEXT NOT NULL, PRIMARY KEY(edition,kind,sha256));
        CREATE TABLE IF NOT EXISTS steo_prices (
        edition TEXT NOT NULL, kind TEXT NOT NULL, sha256 TEXT NOT NULL, series TEXT NOT NULL, unit TEXT NOT NULL,
        frequency TEXT NOT NULL, reference_period TEXT NOT NULL, value REAL NOT NULL, locator TEXT NOT NULL,
        PRIMARY KEY(edition,kind,sha256,series,frequency,reference_period),
        FOREIGN KEY(edition,kind,sha256) REFERENCES steo_assets(edition,kind,sha256));""")
    found = 0
    for row in parse_html(raw).xpath("//tr[td]"):
        cells = row.xpath("./td")
        if len(cells) < 4:
            continue
        try:
            edition = datetime.strptime(clean_text(cells[0]), "%B %Y").strftime("%Y-%m")
            day = datetime.strptime(clean_text(cells[1]), "%m/%d/%Y").date()
        except ValueError:
            continue
        found += 1
        if not run.includes(day):
            continue
        edition_assets, observations = [], []
        for index, cell in enumerate(cells[2:], 2):
            for href in cell.xpath(".//a/@href"):
                url = urljoin(archive, href)
                name = Path(urlsplit(url).path).name
                kind = "notice" if index >= 4 else ("workbook" if name.lower().endswith(".xlsx") else "report")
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
                values = []
                if data.startswith(b"%PDF"):
                    parsed, parsed_file = pdf.parse_download(data, url, run.data_dir)
                    metadata["parsed_file"] = str(parsed_file)
                    if kind == "report":
                        values = list(annual_prices(parsed))
                elif kind == "workbook":
                    values = list(monthly_prices(data))
                if kind != "notice" and {value[0] for value in values} != SERIES.keys():
                    raise ValueError(f"Missing forecast series in {url}")
                path, digest, stamp = run.asset("eia_steo", kind, url, data, Path("eia_steo") / edition,
                                               name, **metadata)
                edition_assets.append((edition, str(day), kind, digest, url, str(path), stamp))
                observations.extend((edition, kind, digest, *value) for value in values)
        if not {"workbook", "report"}.issubset(asset[2] for asset in edition_assets):
            raise ValueError(f"Incomplete STEO edition: {edition}")
        with run.db:
            before = run.db.total_changes
            run.db.executemany("INSERT OR IGNORE INTO steo_assets VALUES (?,?,?,?,?,?,?)", edition_assets)
            run.added += run.db.total_changes - before
            run.db.executemany("INSERT OR IGNORE INTO steo_prices VALUES (?,?,?,?,?,?,?,?,?)", observations)
        run.processed += len(edition_assets)
    if not found:
        raise ValueError(f"No STEO editions at {archive}")
