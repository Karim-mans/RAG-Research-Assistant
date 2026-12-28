"""Trials: each night's briefing as Karim reads it on the dashboard, and his mark on it.

A trial is a night's draft (night.py) with its list (nightly.py), read from the briefing store beside the archive. The
dashboard's API (api/dashboard.py) is the only reader, behind its password: nothing here is in a bundle, the public
folder, the news or document lists, the index or the MCP server's archive. A night made while publishing was on shows
whether it became the day's briefing; one made while it was off never does, even after publishing is turned on.

Karim marks a trial good or not, with a reason. The mark is kept in the same private store (marks/<night>.json), never
in the public folder; marking again replaces it. Drafts, research runs and marks are all kept: no rule removes them.

The paid models that write the drafts are off until Karim turns the trial nights on (`site.sh briefing-trials-on`,
which saves the day). While publishing is off they then stop by themselves (`over`): after TRIAL_NIGHTS nights with a
draft, or before a night that could take the trial past TRIAL_CAP. That is a cap for the trial as a whole, on top of
the night's own (money.CAP): nights that fail or draft nothing are paid for too, and would otherwise go on without
end. Turning the trials on again starts a new trial from that day. Once publishing is on every night writes.
"""

from datetime import UTC, date, datetime
import logging
from pathlib import Path
import re

from . import money, published

logger = logging.getLogger(__name__)

DRAFTS = "drafts"
NIGHTS = "nights"
MARKS = "marks"
# A night's name, as the daily run gives it (daily-20261214T033000Z, -2 for a second run that second).
NIGHT = re.compile(r"daily-[0-9]{8}T[0-9]{6}Z(-[0-9]+)?")
REASON_LENGTH = 2000
TRIAL_NIGHTS = 10
TRIAL_CAP = 1.00


def since(setting):
    """The day the trials were turned on, from the setting's text. None, which is off, for anything but a day."""
    try:
        return date.fromisoformat((setting or "").strip())
    except ValueError:
        return None


def drafted_days(store):
    """The days whose night drafted a briefing and kept it private, oldest first. Quiet and failed nights are no
    trial, and two runs of one day are one night."""
    drafts = (published.read(path) for path in (Path(store) / DRAFTS).glob("*.json") if NIGHT.fullmatch(path.stem))
    return sorted({draft["day"] for draft in drafts if draft and draft.get("publishing") == "off"
                   and draft.get("state") == "drafted" and draft.get("items") and isinstance(draft.get("day"), str)})


def over(store, began, day):
    """Why the trial that `began` on a day pays for no briefing on `day`, or None when it may. The day itself is not
    counted: a night run again shares its first run's record and cap (money.py)."""
    if began > day:
        return f"the trial nights begin on {began}"

    def in_trial(night):
        return began.isoformat() <= night != day.isoformat()
    if (nights := sum(map(in_trial, drafted_days(store)))) >= TRIAL_NIGHTS:
        return f"the trial is over, since {nights} of its nights drafted a briefing"
    spent = sum(money.NightSpend(store, path.stem).spent() for path in (Path(store) / money.SPEND).glob("*.json")
                if in_trial(path.stem))
    if spent + money.CAP > TRIAL_CAP + money.MARGIN:
        return (f"the trial is over, since it has spent ${spent:.2f} of its ${TRIAL_CAP:.2f} and a night may "
                f"take ${money.CAP:.2f}; {nights} of its nights drafted a briefing")
    return None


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
               "sentences": each.get("sentences") or []}  # their texts (checking.last_sentences)
              for each in (draft.get("checking") or {}).get("dropped", [])]
    return found


def trial(draft, listing, *, root, archive, mark):
    """One night as the dashboard shows it. `root` holds the published briefings, or is None where none can be."""
    briefing = None
    if draft.get("items"):
        briefing = published.briefing_of(draft, listing, archive, published_at=None)
    shown = root and published.read(Path(root) / published.STORE / f"{draft['day']}.json")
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
    draft = published.read(store / DRAFTS / f"{name}.json")
    try:
        if not draft or draft.get("version") != name or not draft.get("day"):
            raise ValueError("not a night's draft")
        listing = published.read(store / NIGHTS / f"{name}.json") or {}
        return trial(draft, listing, root=root, archive=archive, mark=published.read(store / MARKS / f"{name}.json"))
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
    published.write(Path(store) / MARKS / f"{night}.json", saved)
    return saved
