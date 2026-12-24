"""The meter on the Oil and Gas pages: whether last week's news attention and price movement were unusual.

For each topic the latest complete week of the private history (history.py) is placed among the earlier complete weeks
of the same topic: at least MIN_EARLIER and at most the latest MAX_EARLIER, never the week itself, and the same weeks for
both marks. Each mark is a percentile, (weeks lower + half of the weeks equal) / weeks x 100, values compared after
rounding to four decimals, rounded half up to a whole number. The whole number is low below 33.3, high above 66.7 and
normal between. A topic with too few earlier weeks waits, saying how many complete weeks it has. Oil and gas are
independent.

The public file, news-attention.json in the public folder beside the publications, holds only what the page shows: no
address, no title, no story count. A topic whose daily prices may not be shown is left out of it entirely. It is in no
publication, so no bundle or rollback moves it, and it is written again whenever a series is switched
(scripts/deploy/publish.py), as the headlines strip is. It is always there, so a page asking for it is never refused:
with no history it holds no topic.

The meter shows only while news attention is switched on (`site.sh news-on`), the same setting that lets the nightly run
read GDELT's files. The setting lives in Parameter Store, which only the nightly container is given, so its value is
also kept in a small file beside the bundles, news-meter-on.json, as headlines-on.json and series-off.json keep theirs:
`site.sh news-on` and `news-off` write it at once (python -m scripts.deploy news-meter), and every nightly run writes it
again from the setting it was given. Every publish, whether nightly, a switch, a rollback or a start of the site, reads
it. No file, or one that cannot be read, means off, so a history loaded onto the server shows nothing until then.
"""

from datetime import date, datetime, timedelta
from fractions import Fraction
import json
from math import floor
from pathlib import Path

from scripts.sources.permissions import permissions
from scripts.sources.registry import REGISTRY

from . import history

FILE = "news-attention.json"  # the public one; the private history has the same name in another folder
DECISION = "news-meter-on.json"  # beside the bundles: whether news attention is switched on
FORMAT = "news-meter/1"
MIN_EARLIER = 12
MAX_EARLIER = 104
RECENT = 12  # the page says how many of the last RECENT weeks are missing
DECIMALS = 4

# The price each topic is set against, as the page names it, and what the news counted mentions.
PRICES = {"oil": {"name": "Brent", "unit": "dollars a barrel"},
          "gas": {"name": "Henry Hub", "unit": "dollars per million British thermal units"}}
MENTIONS = {"oil": "oil prices", "gas": "natural gas"}
ATTENTION = {"low": "less news than usual", "normal": "a usual amount of news", "high": "more news than usual"}
MOVEMENT = {"low": "less than usual", "normal": "about as much as usual", "high": "more than usual"}
METHOD_NOTE = ("News attention is the week's stories mentioning {mentions} as a share of all stories in GDELT's English "
               "daily files, Monday to Sunday in UTC, with syndicated copies counted once. Price movement is the size of "
               "the change in {price}'s last daily price from the week before, whichever its direction. Each mark is the "
               "week's place among the {compared} earlier complete weeks: 0 means lower than all of them, 100 higher "
               "than all. Below 33.3 is low, above 66.7 high.")


def percentile(value, earlier):
    """(earlier values lower + half of those equal) / their number x 100, compared to four decimals, rounded half up."""
    value = round(value, DECIMALS)
    lower = sum(round(each, DECIMALS) < value for each in earlier)
    equal = sum(round(each, DECIMALS) == value for each in earlier)
    return floor(Fraction(2 * lower + equal, 2 * len(earlier)) * 100 + Fraction(1, 2))


def level(place):
    """Of the whole-number percentile the page shows, so that one number never has two levels."""
    return "low" if place < 33.3 else "high" if place > 66.7 else "normal"


def mark(value, earlier):
    place = percentile(value, earlier)
    return {"percentile": place, "level": level(place)}


def due(checked_at):
    """The Monday of the newest week that should be complete by then: the week before last. Last week's prices come out
    during this one, so until the next it may still be waiting for them, which is not the same as missing."""
    return history.monday_of(datetime.fromisoformat(checked_at).date()) - timedelta(weeks=2)


def score(weeks, checked_at=None):
    """One topic's meter from its weeks ({monday: [version, ...]}, the last version being the week as it stands), as of
    the night the files were last looked for."""
    latest = {date.fromisoformat(monday): versions[-1] for monday, versions in weeks.items() if versions}
    complete = sorted(monday for monday, week in latest.items() if week["complete"])
    if len(complete) < MIN_EARLIER + 1:
        return {"state": "waiting", "complete_weeks": len(complete), "needed": MIN_EARLIER + 1}
    shown, earlier = complete[-1], complete[-1 - MAX_EARLIER:-1]
    this = latest[shown]
    newest = max(shown, due(checked_at)) if checked_at else shown
    recent = {newest - timedelta(weeks=n) for n in range(RECENT)}
    movement = this["movement"]
    return {
        "state": "shown",
        "week": {"from": shown.isoformat(), "to": (shown + timedelta(days=6)).isoformat()},
        "attention": mark(this["attention"], [latest[monday]["attention"] for monday in earlier]),
        "movement": mark(movement["percent"], [latest[monday]["movement"]["percent"] for monday in earlier]),
        "price": {key: movement[key] for key in ("percent", "direction", "previous", "last")},
        "compared": len(earlier),
        "missing_of_last_12": len(recent - set(complete)),
    }


def sentence(topic, attention, movement):
    """What the two levels mean together, in one plain sentence."""
    joined = "but" if {attention, movement} == {"low", "high"} else "and"
    return (f"There was {ATTENTION[attention]} mentioning {MENTIONS[topic]}, {joined} {PRICES[topic]['name']} moved "
            f"{MOVEMENT[movement]}; news did not necessarily cause the move.")


def topics(data, allowed):
    """The page's meter for each topic whose daily prices may be shown, from the private history, and why any other
    topic could not be scored. Oil and gas are independent: one that fails is left out and the other stays."""
    weeks = history.current(data)["weeks"]
    shown, problems = {}, []
    for topic, series in history.TOPICS.items():
        if not allowed.shows_observations(series):
            continue
        try:
            shown[topic] = topic_meter(topic, series, weeks.get(topic, {}), data.get("checked_at"), allowed)
        except Exception as error:  # a bug or a damaged week takes this topic's meter down, never the other's
            problems.append(f"{topic}: {type(error).__name__}: {error}"[:300])
    return shown, problems


def topic_meter(topic, series, weeks, checked_at, allowed):
    scored = {"series": series, **score(weeks, checked_at)}
    if scored["state"] == "shown":
        scored["price"] = {**PRICES[topic], **scored["price"]}
        scored["sentence"] = sentence(topic, scored["attention"]["level"], scored["movement"]["level"])
        scored["method"] = METHOD_NOTE.format(mentions=MENTIONS[topic], price=PRICES[topic]["name"],
                                              compared=scored["compared"])
        scored["credit"] = credit(allowed, series, scored["price"]["last"]["on"])
    return scored


def credit(allowed, series, through):
    """The daily prices' own credit, with the day the week's last price is for."""
    terms = next(terms for terms in allowed.terms.values() if terms.explorer_series == series)
    return terms.credit.replace("{date}", f"{date.fromisoformat(through):%-d %B %Y}")


def switched_on(root):
    """Whether the meter may be shown: only a readable decision that says on."""
    try:
        decision = json.loads((Path(root) / DECISION).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(decision, dict) and decision.get("on") is True


def switch(root, *, on, now):
    """Save whether news attention is on, if that changed. The caller holds the publish lock."""
    if (Path(root) / DECISION).exists() and switched_on(root) == on:
        return
    history.save(Path(root) / DECISION, {"on": on, "changed_at": now})


def publish(root, public, *, registry=REGISTRY):
    """Write the public file from the history beside the bundles under `root`. The caller holds the publish lock.

    The file is always written, so a page that asks for it is never refused: with no history, or one that cannot be
    read, it holds no topic and the page shows no meter. A topic that cannot be scored is left out and the other stays,
    so that the meter never stops the publications around it; the reasons are returned. Only a file that cannot be
    written raises. While news attention is off it holds no topic either."""
    if not switched_on(root):
        withdraw(public)
        return None
    try:
        data = history.load(Path(root) / history.FILE)
        shown, problems = topics(data, permissions(root, registry)) if data["histories"] else ({}, [])
    except Exception as error:  # whatever is wrong with the history, the meter is only taken down
        withdraw(public)
        return f"{type(error).__name__}: {error}"[:300]
    _write(public, shown, data.get("checked_at"))
    return "; ".join(problems) or None


def held(root):
    """Whether the meter is on and has a history to show, whether or not its prices may be shown now."""
    try:
        return switched_on(root) and bool(history.load(Path(root) / history.FILE)["histories"])
    except Exception:  # publish() takes the meter down for a history that cannot be read
        return False


def shown(public):
    """Whether the pages show a meter, by the public file. One that still waits for more weeks counts: the page names
    whose figures it is made from."""
    try:
        return bool(json.loads((Path(public) / FILE).read_text(encoding="utf-8"))["topics"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def withdraw(public):
    """Take the meter down: a file with no topic, or none at all if even that cannot be written."""
    try:
        _write(public, {}, None)
    except OSError:
        (Path(public) / FILE).unlink(missing_ok=True)


def _write(public, shown, checked_at):
    # Written as the history is: in one step, so the web server never hands out half of it.
    history.save(Path(public) / FILE, {"format": FORMAT, "checked_at": checked_at, "topics": shown})
