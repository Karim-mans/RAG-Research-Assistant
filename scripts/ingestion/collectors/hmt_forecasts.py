"""Average, highest and lowest independent forecast of UK inflation and Bank Rate, as HM Treasury collects them each
month.

"Forecasts for the UK economy" compares forecasts by banks and research groups. Its averages and ranges may be
reproduced; one forecaster's figures may not without that forecaster's permission (sources.json). GOV.UK lists two files:
every forecaster's figures, which is never downloaded, and the averages of every edition since January 2010, read here.
Only its rows for an average, a highest and a lowest figure are kept. Any other row, a named forecaster's included, is
dropped while reading, and the file itself is not saved: each figure records the file's address, digest and row.

The values go to the archive's yearly_forecasts table, not to snapshots, so they are neither indexed nor searched. The
one file holds every edition and the Treasury corrects earlier ones in it, so each run reads it whole, whatever window
was asked for, and writes only when the file is not the one read last.

python -m scripts.ingestion.collectors.hmt_forecasts is a free dry run: it lists the files, sizes and editions and
saves nothing.
"""

import csv
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from urllib.parse import urlsplit

from ..common import endpoints, fetch, paced

SOURCE = "hmt_forecasts"
AVERAGES = "Database of Average Forecasts for the UK Economy"
FILE_HOST = "assets.publishing.service.gov.uk"
MAX_BYTES = 12_000_000  # about three times the file of November 2026
MAX_FIGURES = 5_000  # that file gives 2,225, and an edition about 12
# The share of ranges for a quarter still ahead whose two ends may be one number. In the file of November 2026 that is
# 35 of 736; another 18 are for a quarter already over. Bank Rate has more than inflation: it stood still for years, and
# 12 of its ranges read 0 to 0 in 2018 and 2019.
MAX_SINGLE = 0.2
# That share is of the whole file, where one edition has four ranges or fewer. So the newest edition, the one the pages
# show, is also judged alone: since mid-2020 no edition had more than one range of one number.
MAX_SINGLE_NEWEST = 1
MAX_WITHDRAWN = 3  # forecasts saved before that one run may take away as now of one number; a correction is one or two

# The file's own names, and what the archive calls them. What each figure measures is in scripts/economy/forecast_rules.py.
SERIES = {"CPI (Q4)": "HMT_CPI_Q4", "Official Bank rate (Q4)": "HMT_BANK_RATE_Q4"}
STATISTICS = {"Independent": "average", "Highest": "highest", "Lowest": "lowest"}
COLUMNS = ["date_forecasted", "date_publication", "date_submission", "forecaster", "value", "variable", "table_number"]

REQUEST_INTERVAL = 2  # seconds between requests to GOV.UK


def averages_file(listing):
    """The address of the file of averages, the one attachment that may be read."""
    files = [a for a in listing["details"]["attachments"]
             if a["title"] == AVERAGES and a["content_type"] == "text/csv" and urlsplit(a["url"]).hostname == FILE_HOST]
    if len(files) != 1:
        raise ValueError(f"GOV.UK lists {len(files)} CSV files titled {AVERAGES!r}, not one.")
    if files[0]["file_size"] > MAX_BYTES:
        raise ValueError(f"The file of averages is listed at {files[0]['file_size']:,} bytes, over {MAX_BYTES:,}.")
    return files[0]["url"]


def edition_month(serial):
    """The edition's month from the day number a spreadsheet writes for its first day."""
    day = date(1899, 12, 30) + timedelta(days=int(serial))
    if day.day != 1 or not date(2010, 1, 1) <= day <= date.today():
        raise ValueError(f"{serial} is not the first day of a month in which an edition came out.")
    return f"{day:%Y-%m}"


def parse(raw):
    """{(series, edition, target period, statistic): (value, row)} for the rows kept. Row 1 is the header."""
    if len(raw) > MAX_BYTES:  # whatever size GOV.UK listed
        raise ValueError(f"The file of averages is {len(raw):,} bytes, over {MAX_BYTES:,}.")
    reader = csv.reader(raw.decode("cp1252").splitlines())
    if (header := next(reader, None)) != COLUMNS:
        raise ValueError(f"The file of averages has other columns: {header}")
    found = {}
    for row in reader:
        target, published, _, who, value, variable, _ = row
        if variable not in SERIES or who not in STATISTICS:
            continue
        key = SERIES[variable], edition_month(published), f"{int(target)}-Q4", STATISTICS[who]
        if key in found or not math.isfinite(float(value)):
            raise ValueError(f"Row {reader.line_num} of the file of averages repeats a figure or holds none: {value}")
        found[key] = float(value), reader.line_num
    if not found:
        raise ValueError(f"The file of averages has no rows for {', '.join(SERIES)}.")
    return found


def without_single_figures(figures):
    """The figures without each range whose ends are one number, and the forecasts those were for. Such a range may be
    one forecaster's figure, and so may an average that is the same number, which goes too. A range given with no
    average counts as well. The Treasury’s file has 53. Those for a fourth quarter already over when the edition came
    out are expected, since the forecasters then agree on what is known. Many of the others mean that the file has
    changed, and it is refused."""
    kept, single = dict(figures), []
    ranges = sorted({key[:3] for key in figures if key[3] in ("lowest", "highest")})
    for key in ranges:
        average, low, high = (figures.get((*key, each), (None,))[0] for each in ("average", "lowest", "highest"))
        if low is not None and low == high:
            single.append(key)
            for each in ("lowest", "highest", *(["average"] if average == low else [])):
                del kept[(*key, each)]
        elif average is not None and ((low is not None and average < low) or (high is not None and average > high)):
            raise ValueError(f"The average for {key} is outside its range: {average} is not in {low} to {high}.")
    ahead = [key for key in ranges if not ended(key)]
    if len(unexpected := [key for key in single if not ended(key)]) > len(ahead) * MAX_SINGLE:
        raise ValueError(f"{len(unexpected)} of the {len(ahead)} ranges are one number, {unexpected[-1]} among them.")
    if ahead:
        newest = max(editions(ahead))
        there = [key for key in ahead if key[1] == newest]
        if (count := sum(key in single for key in there)) > MAX_SINGLE_NEWEST:
            raise ValueError(f"The file of averages has changed: in the newest edition, {newest}, {count} of the "
                             f"{len(there)} ranges are one number.")
    if len(kept) > MAX_FIGURES:
        raise ValueError(f"The file of averages gives {len(kept):,} figures, over {MAX_FIGURES:,}.")
    return kept, single


def ended(key):
    """Whether a forecast's fourth quarter was over when its edition came out, as in January's for the year before."""
    _, edition, target = key[:3]
    return target[:4] < edition[:4]


def editions(keys):
    return {edition for _, edition, *_ in keys}


def save(db, figures, single, url, digest):
    """Make the table hold the file's figures, each with its place in this file. Returns how many values are new or
    revised. A file that lacks a figure saved before is refused, since it would take it from the archive, unless that
    forecast's range is now one number (`single`), which may not be kept."""
    read = {key: (value, url, digest, f"row {row}") for key, (value, row) in figures.items()}
    saved = {}
    for row in db.execute("SELECT series_id, edition, target_period, statistic, value, url, sha256, locator "
                          "FROM yearly_forecasts WHERE source_id = ?", (SOURCE,)):
        saved[row[:4]] = row[4:]
    if saved == read:
        return 0
    if lost := [key for key in saved.keys() - read.keys() if key[:3] not in single]:
        series, held = sorted({key[0] for key in lost}), sorted(editions(lost))
        _, edition, target, statistic = min(lost, key=lambda key: (key[1], key[0], key[2], key[3]))
        raise ValueError(f"The file of averages lacks {len(lost)} figures saved before, of {', '.join(series)}, in editions "
                         f"{held[0]} to {held[-1]}, the first the {statistic} for {target} in {edition}. The saved ones stay.")
    withdrawn = sorted({key[:3] for key in saved.keys() - read.keys()}, key=lambda key: (key[1], key[0], key[2]))
    if len(withdrawn) > MAX_WITHDRAWN:
        series, edition, target = withdrawn[0]
        raise ValueError(f"The file of averages would take {len(withdrawn)} forecasts saved before away, the first {series} "
                         f"for {target} in {edition}, as their ranges are now one number. The saved ones stay.")
    now = datetime.now(timezone.utc).isoformat()
    with db:
        db.execute("DELETE FROM yearly_forecasts WHERE source_id = ?", (SOURCE,))
        db.executemany("INSERT INTO yearly_forecasts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       [(SOURCE, *key, *rest, now) for key, rest in read.items()])
    return sum(key not in saved or saved[key][0] != value for key, (value, *_) in read.items())


def collect(run):
    url = averages_file(json.loads(run.read(endpoints(SOURCE)["Listing"])))
    raw = run.read(url)
    figures, single = without_single_figures(parse(raw))
    run.processed += len(editions(figures))
    run.files += 1
    run.observations += save(run.db, figures, single, url, sha256(raw).hexdigest())


def dry_run(read):
    """Print what GOV.UK lists and what would be kept. Nothing is saved."""
    listing = json.loads(read(endpoints(SOURCE)["Listing"]))
    url = averages_file(listing)
    for attachment in listing["details"]["attachments"]:
        use = "read" if attachment["url"] == url else "never downloaded"
        print(f"{attachment['file_size']:>12,} bytes  {attachment['title']} ({use})")
    figures, single = without_single_figures(parse(read(url)))
    held = sorted(editions(figures))
    print(f"{len(held)} editions, {held[0]} to {held[-1]}; {len(figures):,} figures would be kept.")
    for series, edition, target in single:
        print(f"Range left out, as its highest and lowest are one number: {series}, edition {edition}, forecast for {target}.")


if __name__ == "__main__":
    dry_run(paced(fetch, REQUEST_INTERVAL))
