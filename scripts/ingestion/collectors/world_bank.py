"""The World Bank's forecasts of the Brent and US natural gas price, from its Commodity Markets Outlook.

The outlook comes out in April and October, with a spreadsheet of its price forecasts. Only the two rows and the columns
the sheet marks as forecasts are read. The figures go to the archive's forecaster_figures table, not to snapshots, so they
are neither indexed nor searched, and the spreadsheet is not saved: each figure records its address, digest and cell.

An edition's address cannot be worked out ahead. The World Bank's commodity markets page links the newest edition's PDF,
and its spreadsheet stands beside it; EARLIER holds the addresses of the ones before. Each run reads the page and the
newest spreadsheet, and an earlier one only while the archive lacks it.

python -m scripts.ingestion.collectors.world_bank is a free dry run: it lists the files, sizes and figures and saves
nothing.
"""

from contextlib import closing
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
import re
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from scripts.forecasters import store
from scripts.forecasters.registry import FORECASTERS

from ..common import endpoints, fetch, links, paced, parse_html

SOURCE = "world_bank"
REQUEST_INTERVAL = 2  # seconds between requests
MAX_BYTES = 1_000_000  # the four spreadsheets so far have under 36,000
MAX_UNPACKED = 10_000_000  # a spreadsheet is a zip file, and a small one can unpack to more than the server's memory
MAX_ROWS = 300  # and 95 rows
FILE = re.compile(r"https://thedocs\.worldbank\.org/en/doc/[0-9a-f]{32}-[0-9]{10}/related/"
                  r"CMO-(April|October)-(20[0-9]{2})-Forecasts\.(?:pdf|xlsx)")
MONTHS = {"April": "04", "October": "10"}
# The spreadsheets of the editions since April 2025, all of them read on 2026-12-27.
EARLIER = tuple(f"https://thedocs.worldbank.org/en/doc/{folder}/related/CMO-{name}-Forecasts.xlsx" for folder, name in (
    ("1b388949805c9a0ae3736bdacb32ea94-0050012025", "April-2025"),
    ("55ed8b04df8228fea1607a97b5561f73-0050012025", "October-2025"),
    ("f3138644a1e8e2bb631399ae11d6c408-0050012026", "April-2026"),
    ("2ac43f46629cf90c2ea5b8929a343593-0050012026", "October-2026")))
# Each row by its label, which may end in the number of a footnote, and its unit.
ROWS = {"WB_BRENT": (re.compile(r"Crude oil, Brent( [0-9]+)?"), "$/bbl"),
        "WB_US_GAS": (re.compile(r"Natural gas, (U\.S\.|United States)( [0-9]+)?"), "$/mmbtu")}
if set(ROWS) != {f.series for f in FORECASTERS if f.source == SOURCE}:
    raise ValueError("The World Bank's rows are not the registry's series.")


def edition_of(url):
    """(edition, its name) by a file's address."""
    month, year = FILE.fullmatch(url).groups()
    return f"{year}-{MONTHS[month]}", f"{month} {year}"


def newest_file(page, url):
    """The newest edition's spreadsheet, by the forecasts file the page links."""
    if len(page) > MAX_BYTES:
        raise ValueError(f"The World Bank's commodity markets page is {len(page):,} bytes, over {MAX_BYTES:,}.")
    found = {re.sub(r"\.pdf$", ".xlsx", link["url"]) for link in links(parse_html(page), url) if FILE.fullmatch(link["url"])}
    if not found:
        raise ValueError("The World Bank's commodity markets page links no file of price forecasts.")
    edition = max(edition_of(each) for each in found)
    newest = sorted(each for each in found if edition_of(each) == edition)
    if len(newest) > 1:  # nothing says which of them is right
        raise ValueError(f"The World Bank's page links {len(newest)} files for the {edition[1]} edition: {', '.join(newest)}")
    return newest[0]


def parse(raw, url):
    """The forecasts of one edition's spreadsheet, as dicts of the table's columns."""
    edition, name = edition_of(url)
    if len(raw) > MAX_BYTES:
        raise ValueError(f"The World Bank's {name} spreadsheet is {len(raw):,} bytes, over {MAX_BYTES:,}.")
    try:
        with ZipFile(BytesIO(raw)) as packed:
            if (size := sum(each.file_size for each in packed.infolist())) > MAX_UNPACKED:
                raise ValueError(f"it unpacks to {size:,} bytes, over {MAX_UNPACKED:,}")
        with closing(load_workbook(BytesIO(raw), read_only=True, data_only=True)) as book:
            sheet, = book.worksheets
            title, rows = sheet.title, [list(row) for row in sheet.iter_rows(max_row=MAX_ROWS, values_only=True)]
        return _forecasts(rows, title, edition, {
            "source_id": SOURCE, "edition": edition, "edition_name": name, "url": url, "sha256": sha256(raw).hexdigest()})
    except Exception as error:  # openpyxl raises many kinds on a file it cannot read
        raise ValueError(f"The World Bank's {name} spreadsheet cannot be read: {type(error).__name__}: {error}") from error


def _forecasts(rows, sheet, edition, common):
    published = _released(rows[0])
    # April's edition comes out late in the month, and could slip into the next.
    if not 0 <= (published.year * 12 + published.month) - (int(edition[:4]) * 12 + int(edition[5:])) <= 1:
        raise ValueError(f"it says it was released on {published}")
    n, heading = _only([(n, row) for n, row in enumerate(rows) if row[0] == "Commodity"], "heading row")
    columns = _forecast_columns(heading, rows[n - 1], edition)
    figures = []
    for series, (label, unit) in ROWS.items():
        n, row = _only([(n, row) for n, row in enumerate(rows, 1)
                        if isinstance(row[0], str) and label.fullmatch(" ".join(row[0].split()))], f"row for {series}")
        if unit not in row:
            raise ValueError(f"row {n} is not in {unit}")
        for column, year in columns.items():
            value, cell = row[column], f"{sheet}!{get_column_letter(column + 1)}{n}"
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{cell} holds no figure for {year}: {value!r}")
            figures.append({**common, "series_id": series, "target_year": str(year), "value": float(value),
                            "published_on": published.isoformat(), "locator": cell})
    return figures


def _forecast_columns(heading, above, edition):
    """{column: year} of the prices forecast. The years after the unit are the prices, past ones first; after a blank
    column the same years come again, for percent changes and for the forecasts of the edition before. Those groups have
    a title in the row above, and no past year, so one that came first would be refused."""
    column = heading.index("Unit") + 1
    while heading[column] is None:
        column += 1
    years = {}
    while heading[column] is not None:
        years[column] = str(heading[column]).strip()
        column += 1
    if not all(re.fullmatch(r"20[0-9]{2}f?", year) for year in years.values()):
        raise ValueError(f"its first columns are headed {', '.join(years.values())}")
    if titled := [above[column] for column in years if above[column] is not None]:
        raise ValueError(f"its first columns are titled {titled[0]!r}, so they may not be this edition's prices")
    numbers = [int(year[:4]) for year in years.values()]
    ahead = {column: int(year[:4]) for column, year in years.items() if year.endswith("f")}
    if numbers[0] >= int(edition[:4]) or numbers != list(range(numbers[0], numbers[0] + len(numbers))) or \
            list(ahead.values()) != list(range(int(edition[:4]), numbers[-1] + 1)):
        raise ValueError(f"its years are not this edition's: {', '.join(years.values())}")
    return ahead


def _released(row):
    said = _only([cell for cell in row if isinstance(cell, str) and cell.startswith("Released:")], "release day")
    return datetime.strptime(" ".join(said.split()), "Released: %B %d, %Y").date()


def _only(found, what):
    if len(found) != 1:
        raise ValueError(f"it has {len(found)} of its {what}, not one")
    return found[0]


def due(day):
    """The editions that should be out: April's once May is over, October's once November is."""
    return [f"{year}-{month}" for year in range(2025, day.year + 1) for month, last in (("04", (5, 31)), ("10", (11, 30)))
            if day > date(year, *last)]


def files(read, held):
    """The spreadsheets to read, by edition: the newest, and each earlier one not held."""
    page = endpoints(SOURCE)["Listing"]
    newest = newest_file(read(page), page)
    if held and edition_of(newest)[0] < max(held):
        raise ValueError(f"The World Bank's page links the {edition_of(newest)[1]} edition, older than one saved before.")
    wanted = [url for url in EARLIER if edition_of(url)[0] not in held and edition_of(url)[0] != edition_of(newest)[0]]
    return sorted([*wanted, newest], key=lambda url: edition_of(url)[0])


def collect(run):
    held = {edition for edition, in run.db.execute(
        "SELECT DISTINCT edition FROM forecaster_figures WHERE source_id = ?", (SOURCE,))}
    wanted = files(run.read, held)
    figures = [figure for url in wanted for figure in parse(run.read(url), url)]
    run.observations += store.save(run.db, figures)
    run.files += len(wanted)
    run.processed += len(wanted)
    held |= {edition_of(url)[0] for url in wanted}
    if missing := [edition for edition in due(run.until) if edition not in held]:
        run.note(f"The World Bank's Commodity Markets Outlook of {', '.join(missing)} should be out and is not in the "
                 "archive. Its commodity markets page may link it elsewhere.")


def dry_run(read):
    """Print what would be fetched and kept. Nothing is saved."""
    for url in files(read, set()):
        raw = read(url)
        figures = parse(raw, url)
        store.check(figures)
        print(f"{len(raw):>9,} bytes  {url}\n           published {figures[0]['published_on']}; {len(figures)} figures: "
              + ", ".join(f"{f['series_id']} {f['target_year']} = {f['value']:g} ({f['locator']})" for f in figures))


if __name__ == "__main__":
    dry_run(paced(fetch, REQUEST_INTERVAL))
