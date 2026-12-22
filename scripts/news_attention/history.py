"""The weekly news history: per day, the counts of one GDELT daily file; per week, Monday to Sunday in UTC, how much of
the news was about oil and about gas, and how much the price moved.

Everything is kept in one private JSON file beside the bundles on the data disk (news-attention.json), never in the
archive, which is only read, for prices:

    {"format": "news-attention/1",
     "histories": {"stories-v1": {"method": {...},             the tags and story rule every value below was made with
                                  "days": {"2026-12-07": {...}},
                                  "weeks": {"oil": {"2026-12-07": [version, ...]}, "gas": {...}}}}}

A changed method is a new history beside the old one, so values made two ways are never mixed.

A week's attention is its topic stories over all its unique stories, each added up over the seven days before
dividing, x 100. It needs all seven days read to their end, each with at least 40% of the stories usual for its
weekday (the median of the same weekday on the last 8 days saved before it; with none, any number). Otherwise it is
missing, with its reason, and never zero.

Its price movement is |last price of the week / last price of the week before - 1| x 100, from EIA's daily prices in
the archive (Brent for oil, Henry Hub for gas), with the direction in words. Both weeks need at least three prices,
and both need their attention: a movement is never measured across a missing week. A zero or negative last price
leaves the movement missing. A week counts (complete) only with both figures.

Each week keeps a list of versions. A week that counted keeps the figures it was made with: when EIA revises a price
it used, the week is worked out again and added as a new version marked revised. Any other change, such as a price
that arrived late or a day read since, replaces the last version.
"""

from contextlib import closing
from datetime import date, timedelta
import json
import os
from pathlib import Path
import sqlite3
from statistics import median

from .daily_files import METHOD

FORMAT = "news-attention/1"
FILE = "news-attention.json"
TOPICS = {"oil": "BREPUUS", "gas": "NGHHUUS"}  # the price each topic's news is set against
MIN_SHARE_OF_USUAL = 0.4
USUAL_WEEKS = 8
MIN_PRICES = 3


def empty():
    return {"format": FORMAT, "histories": {}}


def load(path):
    """The saved file, or an empty one if there is none yet. A file of another format is an error, never overwritten."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty()
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError(f"{path} is not a {FORMAT} file")
    return data


def save(path, data):
    """In one step, and on the disk before anything reads it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.partial")
    with partial.open("w", encoding="utf-8") as file:
        file.write(json.dumps(data, indent=1, sort_keys=True) + "\n")
        file.flush()
        os.fsync(file.fileno())
    os.replace(partial, path)


def current(data, method=METHOD):
    """The history made with this method, started if there is none. A method saved under the same version name with
    other tags is an error: changing the tags needs a new version name, so that a new history starts."""
    histories = data["histories"]
    stored = histories.setdefault(method["version"], {"method": method, "days": {},
                                                      "weeks": {topic: {} for topic in TOPICS}})
    if stored["method"] != method:
        raise ValueError(f"The method saved as {method['version']} differs from this one; give it a new version name")
    return stored


def record_day(data, day, counts, *, at, backfilled=False, method=METHOD):
    """Save one day's counts, or {"read_to_end": False, "error": ...} for a file that could not be read."""
    current(data, method)["days"][day.isoformat()] = {**counts, "read_at": at, "backfilled": backfilled}


def needs_reading(data, day, method=METHOD):
    """Whether a day still has to be read: never read, or not read to its end."""
    saved = current(data, method)["days"].get(day.isoformat())
    return not (saved and saved.get("read_to_end"))


def read_prices(archive):
    """Daily Brent and Henry Hub prices from the archive, opened read-only. An archive without them gives none."""
    prices = {topic: {} for topic in TOPICS}
    with closing(sqlite3.connect(f"file:{Path(archive).resolve()}?mode=ro", uri=True)) as db:
        try:
            rows = db.execute("SELECT series_id, observed_on, value FROM latest_observations WHERE frequency = 'daily' "
                              "AND series_id IN (?, ?)", tuple(TOPICS.values())).fetchall()
        except sqlite3.OperationalError:  # no such table: an archive from before EIA's data API was collected
            return prices
    topic_of = {series: topic for topic, series in TOPICS.items()}
    for series, observed_on, value in rows:
        prices[topic_of[series]][date.fromisoformat(observed_on)] = value
    return prices


def monday_of(day):
    return day - timedelta(days=day.weekday())


def last_sunday(day):
    """The Sunday on or before a day."""
    return day - timedelta(days=(day.weekday() - 6) % 7)


def build_weeks(data, prices, through, *, now, method=METHOD):
    """Work out every week from the first saved day's to the one ending on or before `through`, for both topics."""
    stored = current(data, method)
    if not stored["days"]:
        return
    first = monday_of(min(date.fromisoformat(day) for day in stored["days"]))
    mondays = []
    monday = first
    while monday + timedelta(days=6) <= through:
        mondays.append(monday)
        monday += timedelta(weeks=1)
    days = stored["days"]
    for topic in TOPICS:
        own = {monday: own_figures(days, monday, topic, prices[topic], first) for monday in mondays}
        for monday in mondays:
            week = with_movement(own[monday], own.get(monday - timedelta(weeks=1)))
            add_version(stored["weeks"][topic].setdefault(monday.isoformat(), []), week, now, prices[topic])


def day_problem(days, day, first):
    """Why a day cannot count, or None. Its usual volume is the median of the same weekday on the last USUAL_WEEKS
    days saved before it, however far back (to `first`, the first saved day's Monday)."""
    saved = days.get(day.isoformat())
    if not saved:
        return f"{day}: no file read"
    if not saved.get("read_to_end"):
        return f"{day}: {saved.get('error', 'not read to its end')}"
    earlier, back = [], day - timedelta(weeks=1)
    while back >= first and len(earlier) < USUAL_WEEKS:
        if days.get(back.isoformat(), {}).get("read_to_end"):
            earlier.append(days[back.isoformat()]["stories"])
        back -= timedelta(weeks=1)
    if earlier and saved["stories"] < MIN_SHARE_OF_USUAL * (usual := median(earlier)):
        return (f"{day} held {saved['stories']:,} stories, under {MIN_SHARE_OF_USUAL:.0%} of the {usual:,.0f} usual "
                f"for a {day:%A}")
    return None


def own_figures(days, monday, topic, prices, first):
    """A week's attention and prices, before its movement, which needs the week before."""
    week = [monday + timedelta(days=n) for n in range(7)]
    problems = [problem for day in week if (problem := day_problem(days, day, first))]
    figures = {"stories": None, "topic_stories": None, "attention": None, "attention_missing": None}
    if problems:
        figures["attention_missing"] = "; ".join(problems)
    else:
        stories = sum(days[day.isoformat()]["stories"] for day in week)
        topic_stories = sum(days[day.isoformat()][topic] for day in week)
        figures.update(stories=stories, topic_stories=topic_stories,
                       attention=round(topic_stories / stories * 100, 4) if stories else None,
                       attention_missing=None if stories else "no stories at all")
    figures["prices"] = sorted((day, value) for day, value in prices.items() if week[0] <= day <= week[-1])
    figures["backfilled"] = any(days.get(day.isoformat(), {}).get("backfilled") for day in week)
    return figures


def price_problem(figures, which):
    if figures is None or figures["attention"] is None:
        return f"{which} has no news figure"
    if len(figures["prices"]) < MIN_PRICES:
        return f"{which} has {len(figures['prices'])} daily prices, fewer than {MIN_PRICES}"
    day, value = figures["prices"][-1]
    if value <= 0:
        return f"{which} ends on a zero or negative price on {day}"
    return None


def with_movement(figures, before):
    """The week as saved: its own figures, the movement from the week before, and whether it counts."""
    week = {key: figures[key] for key in ("stories", "topic_stories", "attention", "attention_missing", "backfilled")}
    week["prices"] = len(figures["prices"])
    problems = [p for p in (price_problem(figures, "this week"), price_problem(before, "the week before")) if p]
    if problems:
        week.update(movement=None, movement_missing="; ".join(problems))
    else:
        (last_on, last), (previous_on, previous) = figures["prices"][-1], before["prices"][-1]
        direction = "rose" if last > previous else "fell" if last < previous else "unchanged"
        week.update(movement={"percent": round(abs(last / previous - 1) * 100, 4), "direction": direction,
                              "last": {"on": last_on.isoformat(), "value": last},
                              "previous": {"on": previous_on.isoformat(), "value": previous}},
                    movement_missing=None)
    week["complete"] = week["attention"] is not None and week["movement"] is not None
    return week


def revised(saved, prices):
    """Whether EIA has since changed a price that a week which counted was made with."""
    if not saved["complete"]:
        return False
    used = (saved["movement"]["last"], saved["movement"]["previous"])
    return any(prices.get(date.fromisoformat(price["on"])) != price["value"] for price in used)


def add_version(versions, week, now, prices):
    """Keep a week that counted as it was made: if a price it used was revised, the week as worked out again is added
    as a new version marked revised. Any other change (a day read since, a price that came in late) replaces the
    last version, which keeps its mark."""
    if versions and {k: v for k, v in versions[-1].items() if k not in ("made_at", "revised")} == week:
        return
    if versions and revised(versions[-1], prices):
        versions.append({**week, "made_at": now, "revised": True})
    else:
        versions[-1:] = [{**week, "made_at": now, "revised": bool(versions) and versions[-1]["revised"]}]
