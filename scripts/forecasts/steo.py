"""Read the tracked series from every STEO tables workbook in the archive into the forecast values table.

No model is involved: rows are found by series code, months come from the header rows, and whether a month is
history or forecast comes from the workbook's `Dates` sheet and the series' own rule, less the months a series' figures
are still estimates (series.py). The table is rebuilt whole, so a build is repeatable.
"""

from hashlib import sha256
from io import BytesIO
import json
import re
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from scripts.ingestion.collectors.eia_steo import TABLES
from scripts.ingestion.evidence import file_id

from .series import ECONOMY, TRACKED

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
NAMES = "January February March April May June July August September October November December".split()


def registered_workbooks(db):
    """Each tables workbook the archive registers, with its edition, release date and URL, from the file registry
    alone: enough to order editions without reading the snapshots."""
    for url, digest, retrieved_at, meta in db.execute(
            "SELECT url, sha256, retrieved_at, metadata_json FROM source_assets "
            "WHERE source_id = 'eia_steo' AND kind = 'workbook'"):
        name = PurePosixPath(urlsplit(url).path).name
        if not name.endswith(TABLES):
            continue
        meta = json.loads(meta)
        yield {"edition": meta["edition"], "released_on": meta["released_on"], "file_name": name, "url": url,
               "retrieved_at": retrieved_at, "sha256": digest}


def steo_workbooks(db):
    """Each saved tables workbook with its edition, release date and snapshot."""
    snapshots = {row[0]: row[1] for row in db.execute(
        "SELECT document_json ->> '$.metadata.document_id', max(id) FROM snapshots "
        "WHERE document_json ->> '$.source' = 'eia_steo' GROUP BY 1")}
    for workbook in registered_workbooks(db):
        yield {**workbook, "snapshot_id": snapshots.get(file_id("eia_steo", workbook["url"], workbook["sha256"]))}


def publication_key(workbook):
    """Publication chronology: by release date, then reference month. A re-issued edition sorts where its re-issue
    came out, which can be after the next edition."""
    return workbook["released_on"], workbook["edition"]


def one_per_edition(workbooks):
    """Each edition's workbook, oldest edition first. If EIA republished an edition's workbook, the archive holds
    both and the one released, then collected, last is read; the digest breaks a tie so the choice never depends
    on the order rows were saved."""
    latest = {}
    for workbook in workbooks:
        key = (*publication_key(workbook), workbook["retrieved_at"], workbook["sha256"])
        if workbook["edition"] not in latest or key > latest[workbook["edition"]][0]:
            latest[workbook["edition"]] = key, workbook
    return sorted((workbook for _, workbook in latest.values()), key=publication_key)


def reissued_editions(db):
    """The editions whose kept workbook is a re-issue. EIA issues each edition in its own month, so a copy released in
    a later month is one, and so is the last of several workbooks the archive registers for an edition."""
    copies = {}
    for workbook in registered_workbooks(db):
        copies.setdefault(workbook["edition"], set()).add(workbook["sha256"])
    return {w["edition"] for w in one_per_edition(registered_workbooks(db))
            if len(copies[w["edition"]]) > 1 or w["released_on"][:7] > w["edition"]}


def edition_chronology(db):
    """Edition chronology: the archive's editions by reference month, oldest first. This is the order EIA first
    issued them, so a re-issued edition keeps its original's place. Consecutive editions (and so every change
    between editions) and the first-reported outcome follow it."""
    return sorted({workbook["edition"] for workbook in registered_workbooks(db)})


def publication_chronology(db):
    """Publication chronology: the archive's editions by when their kept workbook came out (release date, then
    reference month), oldest first. The last is the newest edition, whose history gives the latest outcome."""
    return [workbook["edition"] for workbook in one_per_edition(registered_workbooks(db))]


def next_month(period):
    year, month = divmod(int(period[:4]) * 12 + int(period[5:]), 12)
    return f"{year}-{month + 1:02d}"


def months_before(period, count):
    year, month = divmod(int(period[:4]) * 12 + int(period[5:]) - 1 - count, 12)
    return f"{year}-{month + 1:02d}"


def is_estimate(kind, edition, period):
    """Whether a value is EIA's estimate of a month already over when the edition came out: it is recorded as a
    forecast, since it is not what happened, but nobody was forecasting (Series.estimated_months)."""
    return kind == "forecast" and period < edition


def month_columns(sheet):
    """Map each column holding a month to its YYYY-MM, from the year row and the month-name row below it. The
    months must run one after another, so a misread header cannot shift values to the wrong month."""
    rows = list(sheet.iter_rows(min_row=1, max_row=10))
    header = next((i for i, row in enumerate(rows) if sum(c.value in MONTHS for c in row) >= 2), None)
    if not header:  # none found, or in row 1 with no year row above it
        raise ValueError(f"No month header under a year row in {sheet.title}")
    # A year is written once, above its first month. Read-only rows end at their last filled cell and give blank
    # cells without coordinates, so columns are counted.
    years = {n: c.value for n, c in enumerate(rows[header - 1], 1) if isinstance(c.value, int)}
    columns, year = {}, None
    for n, cell in enumerate(rows[header], 1):
        year = years.get(n, year)
        if cell.value in MONTHS:
            period = f"{year}-{MONTHS.index(cell.value) + 1:02d}"
            if year is None or (columns and period != next_month(list(columns.values())[-1])):
                raise ValueError(f"The month in {sheet.title}!{cell.coordinate} does not follow the one before it")
            columns[get_column_letter(n)] = period
    return columns


def read_dates(book):
    """The edition month and the last historical month, both YYYY-MM, from the workbook's `Dates` sheet."""
    found = {}
    for row in book["Dates"].iter_rows(max_row=20):
        if row and isinstance(row[0].value, str):
            found[row[0].value.strip()] = next((c.value for c in row[1:] if c.value is not None), None)
    edition = next((v for k, v in found.items() if k.startswith("Forecast Month")), None)
    history = next((v for k, v in found.items() if k.startswith("Last Historical Month")), None)
    if not isinstance(edition, str) or not isinstance(history, int):
        raise ValueError("The Dates sheet lacks the forecast month or the last historical month")
    name, year = edition.split()
    return f"{year}-{NAMES.index(name) + 1:02d}", f"{str(history)[:4]}-{str(history)[4:]}"


def stated_unit(text):
    """The first bracketed text that is not a footnote mark such as (a): 'Spot (dollars per barrel)'."""
    return next((u for u in re.findall(r"\(([^()]+)\)", text or "") if not re.fullmatch(r"[a-z]", u)), None)


def series_row(sheet, code):
    """The cells of the row whose column A holds `code` and the unit the sheet states for it, or (None, None)
    when this edition lacks the series. The unit is read from the row label, else the nearest heading above
    that names one, else the sheet title in B1."""
    found, units = [], []
    for row in sheet.iter_rows():
        label = row[1].value if len(row) > 1 and isinstance(row[1].value, str) else None
        if not label:
            continue
        if row[0].value == code:
            found.append((row, stated_unit(label) or next(reversed(units), None)))
        elif (row[0].value is None or row[1].row == 1) and stated_unit(label):
            units.append(stated_unit(label))
    if len(found) > 1:
        raise ValueError(f"{code} appears in {len(found)} rows of {sheet.title}")
    return found[0] if found else (None, None)


def read_workbook(raw, workbook):
    """The tracked series' monthly values in one workbook as forecast_values rows, and the series it lacks."""
    book = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        for sheet in book.worksheets:
            sheet.reset_dimensions()
        edition, history_through = read_dates(book)
        if edition != workbook["edition"]:
            raise ValueError(f"{workbook['file_name']} is the {edition} edition, registered as {workbook['edition']}")
        rows, missing = [], []
        for series in TRACKED:
            sheet = book[series.sheet] if series.sheet in book.sheetnames else None
            row, unit = series_row(sheet, series.code) if sheet else (None, None)
            if row is None:
                missing.append(series.code)
                continue
            if unit != series.unit:
                raise ValueError(f"{series.code} in {workbook['file_name']} has unit {unit!r}, "
                                 f"expected {series.unit!r}")
            columns, values = month_columns(sheet), []
            if history_through not in columns.values():
                raise ValueError(f"Last historical month {history_through} is outside the months of {sheet.title}")
            recorded_through = months_before(history_through, series.estimated_months)
            for cell in row[2:]:
                if cell.value is None or cell.value in ("", series.no_figure):
                    continue
                if cell.column_letter not in columns:
                    raise ValueError(f"{series.code} has a value in {sheet.title}!{cell.coordinate}, under no month")
                if isinstance(cell.value, bool) or not isinstance(cell.value, (int, float)):
                    raise ValueError(f"{sheet.title}!{cell.coordinate} holds {cell.value!r}, not a number")
                period = columns[cell.column_letter]
                value = float(cell.value)
                kind = "history" if series.is_history(period, value, recorded_through) else "forecast"
                values.append((series.code, workbook["edition"], period, value, kind,
                               workbook["snapshot_id"], workbook["file_name"], series.sheet, cell.coordinate))
            if not values:
                missing.append(series.code)
            rows.extend(values)
        return rows, missing
    finally:
        book.close()


def without_lucky_estimates(rows):
    """The rows, with an economy series' month as a forecast in every edition before one that still estimates it. A
    published figure stays published, so an earlier value counted as one was an estimate with few decimals by chance."""
    economy, estimated = {series.code for series in ECONOMY}, {}
    for series, edition, period, _, kind, *_ in rows:
        if series in economy and kind == "forecast":
            estimated[series, period] = max(edition, estimated.get((series, period), ""))
    return [(*row[:4], "forecast", *row[5:]) if row[1] < estimated.get((row[0], row[2]), "") else row for row in rows]


def build_forecast_values(db):
    """Rebuild forecast_values from every STEO tables workbook in the archive. Nothing changes if a workbook
    fails a check, or if a tracked series is in no edition. Returns the editions read in the fixed order (the
    last is the newest), the (edition, series) pairs a workbook lacked and the number of rows written."""
    rows, missing = [], []
    workbooks = one_per_edition(steo_workbooks(db))
    for workbook in workbooks:
        if workbook["snapshot_id"] is None:
            raise ValueError(f"{workbook['file_name']} ({workbook['edition']}) has no snapshot yet: prepare the "
                             "collected files first")
        raw = db.execute("SELECT raw_html FROM snapshots WHERE id = ?", (workbook["snapshot_id"],)).fetchone()[0]
        if sha256(raw).hexdigest() != workbook["sha256"]:
            raise ValueError(f"Checksum mismatch for the snapshot of {workbook['file_name']}")
        found, lacking = read_workbook(raw, workbook)
        rows.extend(found)
        missing.extend((workbook["edition"], code) for code in lacking)
    for series in TRACKED:
        if workbooks and all((w["edition"], series.code) in missing for w in workbooks):
            raise ValueError(f"{series.code} is in no edition's {series.sheet} sheet: check its code")
    with db:
        db.execute("DELETE FROM forecast_values")
        db.executemany("INSERT INTO forecast_values VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", sorted(without_lucky_estimates(rows)))
    return {"editions": [w["edition"] for w in workbooks], "missing": missing, "rows": len(rows)}
