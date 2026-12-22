"""List the dated events waiting for Karim's yes or no, or record his answers: uv run python -m scripts.dated_events.

It reads the archive and its public corpus, opened read-only at any schema that has snapshots, and calls no model.
Without --out it only prints how many events wait; --approve takes one ID the list shows, with
the label and the importance level Karim gave it; --decline takes any number.
"""

import argparse
from contextlib import closing
from datetime import date
from pathlib import Path
import sys

from scripts.ingestion.storage import ROOT
from scripts.retrieval.corpus import open_corpus
from scripts.retrieval.index import public_corpus_path

from .candidates import find_candidates
from .finder import BRENT, GAS
from .review import IMPORTANCE_LEVELS, REVIEWED, approve, decline, read_reviewed, waiting

NAMES = {BRENT: "Brent", GAS: "US gas"}


def in_words(day):
    """"2026-03-02" as "2 March 2026"."""
    day = date.fromisoformat(day)
    return f"{day.day} {day:%B %Y}"


def as_markdown(events):
    """The readable list: every event numbered, under the day it happened."""
    lines = ["# Dated events waiting for a yes or no", "",
             "Availability says how sure the archive is that the sentence was public on the document's date: "
             "**confirmed** (the archive held it then), **estimated** (collected later, no sign of an edit) or "
             "**unknown** (signs of a later edit, or no reliable date)."]
    day = None
    for number, event in enumerate(events, 1):
        if event["day"] != day:
            day = event["day"]
            lines += ["", f"## {in_words(day)}"]
        series = " and ".join(NAMES[code] for code in event["commodities"])
        year = "" if event["year_stated"] else " The sentence gives no year; it is read from the document's date."
        lines += ["", f"**{number}.** {series}", "", f"> {event['quote']}", "",
                  f"[{event['title']}]({event['url']}), published {in_words(event['published_on'])}. "
                  f"Availability: {event['availability']} (collected {in_words(event['collected_on'])}).{year} "
                  f"ID `{event['id']}`"]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--archive", type=Path, default=ROOT / "data/eia.sqlite3", help="archive to read")
    parser.add_argument("--reviewed", type=Path, default=REVIEWED, help="file of answers")
    parser.add_argument("--out", type=Path, help="write the waiting events to this Markdown file")
    parser.add_argument("--approve", metavar="ID", help="an event Karim said yes to, with its --label and --importance")
    parser.add_argument("--decline", nargs="+", default=[], metavar="ID", help="events Karim said no to")
    parser.add_argument("--label", help="the short name Karim gave the approved event")
    parser.add_argument("--importance", choices=IMPORTANCE_LEVELS, help="the level Karim gave the approved event")
    args = parser.parse_args(argv)
    answer = (args.approve, args.label and args.label.strip(), args.importance)
    if any(answer) and not all(answer):
        parser.error("--approve, --label and --importance go together")
    with closing(open_corpus(args.archive)) as db, closing(open_corpus(public_corpus_path(args.archive))) as corpus:
        found = find_candidates(db, corpus)
    events = {event["id"]: event for event in found["candidates"]}
    if unknown := [key for key in {args.approve, *args.decline} - {None} if key not in events]:
        sys.exit(f"No such event: {', '.join(unknown)}")
    if args.approve:
        approve(args.reviewed, events[args.approve], label=args.label, importance=args.importance)
    for key in args.decline:
        decline(args.reviewed, events[key])
    left = waiting(found["candidates"], read_reviewed(args.reviewed))
    if args.out:
        args.out.write_text(as_markdown(left), encoding="utf-8")
    print(f"{len(left)} events wait for an answer; {found['unverified']} sentences failed the quote check")


if __name__ == "__main__":
    main()
