"""Trials: each night's briefing as Karim reads it on the dashboard, and his mark on it.

A trial is a night's draft (night.py) with its list (nightly.py), read from the briefing store beside the archive. The
dashboard's API (api/dashboard.py) is the only reader, behind its password: nothing here is in a bundle, the public
folder, the news or document lists, the index or the MCP server's archive. A night made while publishing was on shows
whether it became the day's briefing; one made while it was off never does, even after publishing is turned on.

Karim marks a trial good or not, with a reason. The mark is kept in the same private store (marks/<night>.json), never
in the public folder; marking again replaces it. Drafts, research runs and marks are all kept: no rule removes them.
"""

from datetime import UTC, datetime
import logging
from pathlib import Path
import re

from . import published

logger = logging.getLogger(__name__)

DRAFTS = "drafts"
NIGHTS = "nights"
MARKS = "marks"
# A night's name, as the daily run gives it (daily-20261214T033000Z, -2 for a second run that second).
NIGHT = re.compile(r"daily-[0-9]{8}T[0-9]{6}Z(-[0-9]+)?")
REASON_LENGTH = 2000


def considered(listing):
    """What the night's list offered and what it left out, as names a reader recognises."""
    return {"documents": [{"id": each["id"], "publisher": each.get("publisher"), "title": each.get("title"),
                           "class": each.get("class")} for each in listing.get("documents", ())],
            "figures": [{"id": each["id"], "new": each.get("new")} for each in listing.get("figures", ())],
            "outlook_changes": [{"id": each["id"], "headline": each.get("headline")}
                                for each in listing.get("outlook_changes", ())],
            "left_out": [{"id": each["id"], "title": each.get("title"), "rule": each.get("rule")}
                         for each in listing.get("left_out", ())]}


def dropped(draft):
    """Everything the night set aside after the list, with why: picks rejected or merged, questions the money left no
    room for or whose research did not count, written sentences rejected, and items the check dropped."""
    picking = draft.get("picking") or {}
    found = [{"stage": "picking", "what": each["id"], "reason": each["reason"]}
             for each in picking.get("rejected", []) + picking.get("merged", [])]
    found += [{"stage": "research", "what": each["pick"], "reason": each["reason"]}
              for each in picking.get("skipped_for_money", [])]
    found += [{"stage": "research", "what": each["pick"], "reason": each.get("reason") or each.get("error") or ""}
              for each in draft.get("research") or () if not each.get("counts")]
    found += [{"stage": "writing", "what": each.get("pick") or f"item {each.get('item')}", "reason": each["reason"]}
              for each in (draft.get("writing") or {}).get("rejected", [])]
    found += [{"stage": "checking", "what": each["pick"], "reason": each["reason"],
               "sentences": [sentence["text"] for sentence in each.get("sentences") or ()]}
              for each in (draft.get("checking") or {}).get("dropped", [])]
    return found


def trial(draft, listing, *, root, archive, mark):
    """One night as the dashboard shows it. `root` holds the published briefings, or is None where none can be."""
    briefing = None
    if draft.get("items"):
        briefing = published.briefing_of(draft, listing, archive, published_at=None)
    shown = root and published._read(Path(root) / published.STORE / f"{draft['day']}.json")
    picking = draft.get("picking") or {}
    return {"night": draft["version"], "day": draft["day"], "state": draft.get("state"),
            "failed_in": draft.get("failed_in") or draft.get("capped_in"), "error": draft.get("error") or draft.get("capped"),
            "publishing": draft.get("publishing"), "published": bool(shown and shown.get("night") == draft["version"]),
            "considered": considered(listing),
            "picked": [{key: each[key] for key in ("id", "development", "question", "rests_on", "merged")}
                       for each in picking.get("accepted", [])],
            "dropped": dropped(draft), "cost": draft.get("spend"), "briefing": briefing, "mark": mark}


def trials(store, *, root, archive):
    """Every night's trial, newest first. A draft that cannot be read, or not as a draft, is shown as unreadable, so
    one odd file neither hides the others nor stops the dashboard."""
    store = Path(store)
    names = sorted((path.stem for path in (store / DRAFTS).glob("*.json") if NIGHT.fullmatch(path.stem)), reverse=True)
    return [one_trial(store, name, root=root, archive=archive) for name in names]


def one_trial(store, name, *, root, archive):
    draft = published._read(store / DRAFTS / f"{name}.json")
    try:
        if not draft or draft.get("version") != name or not draft.get("day"):
            raise ValueError("not a night's draft")
        listing = published._read(store / NIGHTS / f"{name}.json") or {}
        return trial(draft, listing, root=root, archive=archive, mark=published._read(store / MARKS / f"{name}.json"))
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        logger.warning("Briefing trial %s could not be read: %r", name, error)
        return unreadable(name, draft, error)


def unreadable(name, draft, error):
    day = draft.get("day") if isinstance(draft, dict) else None
    return {"night": name, "day": day if isinstance(day, str) else f"{name[6:10]}-{name[10:12]}-{name[12:14]}", "state": "unreadable",
            "failed_in": None, "error": f"The draft could not be read: {error!r}", "publishing": None,
            "published": False, "considered": considered({}), "picked": [], "dropped": [], "cost": None,
            "briefing": None, "mark": None}


class NoSuchTrial(Exception):
    pass


def mark(store, night, *, good, reason, now=None):
    """Save Karim's mark on a night's trial. Raises NoSuchTrial for a night with no draft, and ValueError for a mark
    without a yes or no or without a reason."""
    if not isinstance(night, str) or not NIGHT.fullmatch(night) or not (Path(store) / DRAFTS / f"{night}.json").is_file():
        raise NoSuchTrial(night)
    if not isinstance(good, bool):
        raise ValueError("Say whether the trial is good: true or false.")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > REASON_LENGTH:
        raise ValueError(f"Give a reason, at most {REASON_LENGTH} characters.")
    saved = {"good": good, "reason": reason.strip(),
             "marked_at": now or datetime.now(UTC).isoformat(timespec="seconds")}
    published._write(Path(store) / MARKS / f"{night}.json", saved)
    return saved
