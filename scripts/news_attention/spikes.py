"""The spike check: the largest weeks of the news history per topic, by attention and by number of topic stories, each
with the known energy events near it, to judge by hand whether a spike is real news or a classification error.

The known events are those Karim approved for the replay (scripts/dated_events/reviewed.json): dated in EIA's own
outlooks and articles, each for Brent (oil) or Henry Hub (gas). An event is near a week if it falls in it or in the
three days before. Only weeks present in the file are covered.
"""

import argparse
from datetime import date, timedelta
import json
from pathlib import Path

from scripts.dated_events.review import REVIEWED

from . import history

LEAD_DAYS = 3  # news can follow an event that came just before the week


def known_events(path=REVIEWED):
    """{topic: [(day, label)]} from the approved dated events."""
    approved = json.loads(Path(path).read_text(encoding="utf-8"))["approved"]
    return {topic: sorted((date.fromisoformat(event["day"]), event["label"]) for event in approved
                          if series in event["commodities"])
            for topic, series in history.TOPICS.items()}


def near(monday, events):
    return [(day, label) for day, label in events
            if monday - timedelta(days=LEAD_DAYS) <= day <= monday + timedelta(days=6)]


def line(monday, week, events):
    found = near(monday, events)
    events_text = ("near: " + "; ".join(f"{label} ({day})" for day, label in found)) if found else "no known event near"
    return (f"  {monday} to {monday + timedelta(days=6)}  {week['attention']:.2f}%  {week['topic_stories']:,} of "
            f"{week['stories']:,} stories  {events_text}")


def report(data, *, top=10, events=None):
    events = known_events() if events is None else events
    stored = history.current(data)
    out = []
    for topic in history.TOPICS:
        latest = {date.fromisoformat(monday): versions[-1] for monday, versions in stored["weeks"][topic].items()}
        measured = {monday: week for monday, week in latest.items() if week["attention"] is not None}
        name = topic.capitalize()
        if not measured:
            out.append(f"{name}: no week with a news figure in the file.")
            continue
        ranked = {key: sorted(measured, key=lambda monday: (-measured[monday][key], monday))[:top]
                  for key in ("attention", "topic_stories")}
        for key, title in (("attention", "attention"), ("topic_stories", "topic stories")):
            out.append(f"{name}: the largest weeks by {title}")
            out += [line(monday, measured[monday], events[topic]) for monday in ranked[key]]
        missing = len(latest) - len(measured)
        out.append(f"Only the {len(measured)} weeks with a news figure in the file are covered "
                   f"({min(measured)} to {max(measured) + timedelta(days=6)}); {missing} missing weeks are not ranked.")
        unmatched = [(day, label) for day, label in events[topic]
                     if min(measured) <= day <= max(measured) + timedelta(days=6)
                     and not any(near(monday, [(day, label)]) for monday in ranked["attention"])]
        if unmatched:
            out.append("Known events in that span not near a top week by attention: "
                       + "; ".join(f"{label} ({day})" for day, label in unmatched) + ".")
        out.append("")
    out.append(f"Method: {stored['method']['version']}. Attention is the week's topic stories as a share of all its "
               "unique stories. It measures news that mentions oil prices or natural gas; the gas measure was about "
               "60% relevant on a small hand sample.")
    return "\n".join(out)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m scripts.news_attention spikes", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--file", type=Path, required=True, help="The history (news-attention.json)")
    parser.add_argument("--top", type=int, default=10, help="Weeks listed per topic and measure")
    args = parser.parse_args(argv)
    print(report(history.load(args.file), top=args.top))
    return 0
