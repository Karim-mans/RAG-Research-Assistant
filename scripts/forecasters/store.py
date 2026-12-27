"""Save collected figures in the archive's forecaster_figures table. A figure is never written over: one its publisher
changed is saved beside the first copy and counts from the day it was collected."""

from collections import Counter
from datetime import date, datetime, timezone
import math

from .registry import BY_SERIES, PRICE_BY_ID

KEY = ("source_id", "series_id", "edition", "target_year")
COLUMNS = ("source_id", "series_id", "edition", "edition_name", "target_year", "copy", "value", "contributors",
           "published_on", "available_from", "url", "sha256", "locator", "retrieved_at")


def check(figures):
    """Raise ValueError unless every figure is a plausible price, given once, by the edition of a day that is not
    ahead and before the year was over. A figure is a dict of the table's columns, without the copy and its days."""
    if repeated := [key for key, count in Counter(map(key_of, figures)).items() if count > 1]:
        raise ValueError(f"{_named(repeated[0])} is given twice.")
    for figure in figures:
        price = PRICE_BY_ID[BY_SERIES[figure["series_id"]].price]
        named, value, published = _named(key_of(figure)), figure["value"], date.fromisoformat(figure["published_on"])
        if not (math.isfinite(value) and price.lowest <= value <= price.highest):
            raise ValueError(f"{named} is {value}, no plausible price in {price.unit}.")
        if published > _today():
            raise ValueError(f"{named} is dated {published}, which is still ahead.")
        if published > date(int(figure["target_year"]), 12, 31):
            raise ValueError(f"{named} was published on {published}, after the year was over.")


def save(db, figures):
    """Save the figures of whole editions, all or none, and return how many are new or corrected. An edition that lacks
    a year it gave before, or gives one it did not, is refused: the saved figures stay. A year added later would count
    from the edition's publication, when nobody could know it."""
    check(figures)
    held = {}  # the newest copy of each figure
    for row in db.execute(f"SELECT {', '.join(COLUMNS)} FROM forecaster_figures ORDER BY copy"):
        row = dict(zip(COLUMNS, row, strict=True))
        held[key_of(row)] = row
    read = {key_of(figure): figure for figure in figures}
    editions = {key[:3] for key in read}
    if lost := sorted(key for key in held.keys() - read.keys() if key[:3] in editions):
        raise ValueError(f"{_named(lost[0])} was saved before and is no longer there. The saved figures stay.")
    known = {key[:3] for key in held}
    if added := sorted(key for key in read.keys() - held.keys() if key[:3] in known):
        raise ValueError(f"{_named(added[0])} was not there when the edition was saved. The saved figures stay.")
    now, today, rows = datetime.now(timezone.utc).isoformat(), _today().isoformat(), []
    for key, figure in read.items():
        copy, available_from = 1, figure["published_on"]
        if before := held.get(key):
            # Two copies cannot count from one day. A change on the day of the copy before it waits for the next run.
            if figure["value"] == before["value"] or today <= before["available_from"]:
                continue
            copy, available_from = before["copy"] + 1, today
        rows.append({"contributors": None, **figure, "copy": copy, "available_from": available_from, "retrieved_at": now})
    with db:
        db.executemany(f"INSERT INTO forecaster_figures ({', '.join(COLUMNS)}) VALUES "
                       f"({', '.join(':' + name for name in COLUMNS)})", rows)
    return len(rows)


def key_of(figure):
    return tuple(figure[name] for name in KEY)


def _named(key):
    source, series, edition, year = key
    return f"{series} for {year} in the {edition} edition of {source}"


def _today():
    return datetime.now(timezone.utc).date()
