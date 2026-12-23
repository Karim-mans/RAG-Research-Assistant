"""The Federal Reserve's projections of the policy rate and PCE inflation, read from the projection pages the archive
already holds (the `fed` collector saves them) into the yearly_forecasts table.

Each quarterly meeting's page has Table 1: for each variable a median, a central tendency and a range, by year and over
the longer run. Two rows are read: "Federal funds rate", the projected appropriate rate at the end of each year, and "PCE
inflation", fourth quarter on fourth quarter. The row under each ("December projection" and so on) is the meeting before,
which is read from its own page. The median is kept, and the range as its lowest and highest; the central tendency and
the longer run have no place in the table. Tables 2 to 5 are the charts' data and are never read in place of Table 1.

A page whose Table 1 is not as expected is reported and nothing of it is kept: no value is guessed or filled in, and a
meeting read before from an earlier copy keeps those figures. The rows are written again from every held page each time,
so a later copy of a page replaces the earlier, and only when they differ from what is saved.

The nightly run does this after collecting the Fed's pages, once `fed_projections` is no longer paused
(scripts/daily/run.py). By hand, the command first shows what it would keep and saves nothing:

    python -m scripts.economy.fed_projections data/eia.sqlite3          # dry run, read-only
    python -m scripts.economy.fed_projections data/eia.sqlite3 --save   # write the rows
"""

import argparse
from contextlib import closing
from datetime import date
import json
import math
from pathlib import Path
import sqlite3

from scripts.sources.cpi import MONTHS as MONTH_NAMES

SOURCE = "fed"
RATE = "FED_RATE_YEAR_END"
PCE = "FED_PCE_Q4"
ROWS = {"Federal funds rate": (RATE, "{year}"), "PCE inflation": (PCE, "{year}-Q4")}
MAX_FIGURES = 1_000  # the eight meetings held in December 2026 give 168, and a year of four about 90
GROUPS = ("Median", "Central Tendency", "Range")
TITLE = "Table 1. Economic projections of Federal Reserve Board members and Federal Reserve Bank presidents"


def save(db):
    """Make the table hold what every held projection page gives. Returns how many values are new or revised, and a
    line for each page that could not be read."""
    read, problems, unread = {}, [], set()
    for doc, content_hash, retrieved_at in held_pages(db):
        try:
            for key, (value, locator) in read_table(doc).items():
                read[key] = (value, doc["url"], content_hash, locator, retrieved_at)
        except ValueError as error:
            problems.append(f"The projections of the meeting of {day_name(doc['meeting_ended_on'])} ({doc['url']}) "
                            f"were not read: {error}")
            unread.add(doc["meeting_ended_on"][:7])
    if len(read) > MAX_FIGURES:
        raise ValueError(f"The held projection pages give {len(read):,} figures, over {MAX_FIGURES:,}.")
    saved = {row[:4]: row[4:] for row in db.execute(
        "SELECT series_id, edition, target_period, statistic, value, url, sha256, locator, retrieved_at "
        "FROM yearly_forecasts WHERE source_id = ?", (SOURCE,))}
    read.update({key: rest for key, rest in saved.items() if key[1] in unread})
    if saved != read:
        with db:
            db.execute("DELETE FROM yearly_forecasts WHERE source_id = ?", (SOURCE,))
            db.executemany("INSERT INTO yearly_forecasts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           [(SOURCE, *key, *rest) for key, rest in read.items()])
    return sum(key not in saved or saved[key][0] != value for key, (value, *_) in read.items()), problems


def meetings(db, series_id):
    """Every meeting's projections of one series, oldest first, each with its day and page, or None before any was read.
    The meeting's day is that of the held page the values were read from."""
    rows = db.execute("""SELECT edition, url, target_period, statistic, value, locator,
                                (SELECT document_json ->> '$.meeting_ended_on' FROM snapshots s WHERE s.url = y.url
                                 ORDER BY id DESC LIMIT 1)
                         FROM yearly_forecasts y WHERE source_id = ? AND series_id = ?
                         ORDER BY edition, target_period""", (SOURCE, series_id)).fetchall()
    if not rows:
        return None
    held = {}
    for edition, url, period, statistic, value, locator, day in rows:
        meeting = held.setdefault(edition, {"edition": edition, "meeting": day, "url": url, "targets": {}})
        target = meeting["targets"].setdefault(period, {"period": period, "median": None, "lowest": None, "highest": None})
        target[statistic] = {"value": value, "read_from": locator}
    listed = [{**meeting, "targets": list(meeting["targets"].values())} for meeting in held.values()]
    return {"series_id": series_id, "unit": "%", "url": listed[-1]["url"], "meetings": listed}


def held_pages(db):
    """The newest saved copy of each projection page: its document, content hash and when it was read."""
    return [(json.loads(raw), content_hash, retrieved_at) for raw, content_hash, retrieved_at in db.execute(
        "SELECT document_json, content_hash, retrieved_at FROM snapshots WHERE id IN ("
        "SELECT max(id) FROM snapshots WHERE document_json ->> '$.source' = 'fed' "
        "AND document_json ->> '$.metadata.document_type' = 'economic_projections' "
        "GROUP BY document_json ->> '$.metadata.document_id') ORDER BY document_json ->> '$.meeting_ended_on'")]


def read_table(doc):
    """{(series, edition, target, statistic): (value, where it was read)} from a page's Table 1."""
    meeting = date.fromisoformat(doc["meeting_ended_on"])
    edition = f"{meeting:%Y-%m}"
    # Table 1's title ends with the meeting's month, so another meeting's table is never read as this one's.
    title = f"{TITLE}, under their individual assumptions of projected appropriate monetary policy, " \
            f"{MONTH_NAMES[meeting.month - 1]} {meeting.year}"
    if title not in doc["paragraphs"]:
        raise ValueError(f"no Table 1 titled for {MONTH_NAMES[meeting.month - 1]} {meeting.year}")
    table = next((t for t in doc["tables"] if t["ordinal"] == 1), None)
    if table is None:
        raise ValueError("the page has no first table")
    columns = header(table["rows"], meeting.year)
    found = {}
    for name, (series, period) in ROWS.items():
        cells = row(table["rows"], name, 1 + len(GROUPS) * len(columns))
        for n, year in enumerate(columns):
            if year == "Longer run":
                continue
            median = number(cells[1 + n])
            lowest, highest = span(cells[1 + 2 * len(columns) + n])
            if not lowest <= median <= highest:
                raise ValueError(f"{name}, {year}: the median {median} is outside its range {lowest} to {highest}")
            key = (series, edition, period.format(year=year))
            found[(*key, "median")] = median, f"Table 1, {name}, Median, {year}"
            for statistic, value in (("lowest", lowest), ("highest", highest)):
                found[(*key, statistic)] = value, f"Table 1, {name}, Range, {year}"
    return found


def header(rows, first_year):
    """The columns of each group: consecutive years from the meeting's, then the longer run."""
    if len(rows) < 2 or [cell["text"].rstrip(" 0123456789") for cell in rows[0]] != ["Variable", *GROUPS]:
        raise ValueError(f"Table 1 has other headings: {[cell['text'] for cell in rows[0]] if rows else None}")
    names = [cell["text"] for cell in rows[1]]
    columns = names[:len(names) // len(GROUPS)]
    expected = [str(year) for year in range(first_year, first_year + len(columns) - 1)] + ["Longer run"]
    if columns != expected or names != columns * len(GROUPS):
        raise ValueError(f"Table 1 has other columns: {names}")
    return columns


def row(rows, name, width):
    """The one row of that name; the meeting before's row under it has another name."""
    found = [r for r in rows if r and r[0]["text"] == name]
    if len(found) != 1 or len(found[0]) != width:
        raise ValueError(f"Table 1 has {len(found)} rows named {name!r}" if len(found) != 1 else
                         f"the row {name!r} has {len(found[0])} cells, not {width}")
    return found[0]


def number(cell):
    """A figure in per cent; an empty cell or other text is refused, never filled."""
    text = cell["text"].strip()
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{text!r} is not a figure") from None
    if not math.isfinite(value) or not -10 < value < 30:
        raise ValueError(f"{text!r} is not a figure in per cent")
    return value


def span(cell):
    """A range "2.6–3.9", or one figure where every projection was the same."""
    ends = cell["text"].split("\u2013")
    if len(ends) > 2:
        raise ValueError(f"{cell['text']!r} is not a range")
    lowest, highest = (number({"text": end}) for end in (ends[0], ends[-1]))
    if lowest > highest:
        raise ValueError(f"{cell['text']!r} runs from high to low")
    return lowest, highest


def day_name(day):
    return f"{date.fromisoformat(day):%-d %B %Y}"


def dry_run(db):
    """Print what would be kept from each held page, and each page that could not be read. Nothing is saved."""
    for doc, _, _ in held_pages(db):
        try:
            found = read_table(doc)
        except ValueError as error:
            print(f"Not read: {doc['url']}: {error}")
            continue
        medians = {key[2]: value for key, (value, _) in found.items() if key[0] == RATE and key[3] == "median"}
        print(f"{doc['meeting_ended_on']}: {len(found)} values; median rate at year end {medians}")


def main():
    parser = argparse.ArgumentParser(description="Read the held Fed projection pages into yearly_forecasts.")
    parser.add_argument("archive", type=Path)
    parser.add_argument("--save", action="store_true", help="write the rows; without it nothing is saved")
    args = parser.parse_args()
    if not args.save:
        with closing(sqlite3.connect(f"file:{args.archive.resolve()}?mode=ro", uri=True)) as db:
            dry_run(db)
        return
    with closing(sqlite3.connect(args.archive)) as db:
        changed, problems = save(db)
    print(f"{changed} values new or revised.", *problems, sep="\n")


if __name__ == "__main__":
    main()
