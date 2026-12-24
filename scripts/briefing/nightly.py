"""The nightly briefing step: list what is new, save the list, and stop on a quiet night.

Each night's list is saved in the briefing store (data/briefings/nights/<run version>.json), beside the archive and in
no bundle or public folder, so trial briefings stay private and rolling back the index removes nothing. The list is
saved before anything else is done with it, so whatever a later step does, what it was given is on record.

With nothing on the list the night ends here: no model is called and no search is made. That stop is explicit, since a
search limited to an empty list of documents is, in the current code, not limited at all. Otherwise the list is handed
to `then`, the night that picks, researches and writes a private draft in a process of its own (night.py); what it
returns joins the step's detail.
"""

from contextlib import closing
from datetime import datetime
import json
from pathlib import Path

from scripts.daily import news
from scripts.indexing.summaries import current_summaries
from scripts.retrieval.corpus import open_corpus
from scripts.retrieval.keyword import open_catalog

from . import carried
from .what_is_new import briefing_failed, what_is_new

NIGHTS = "nights"
DRAFTS = "drafts"
# Picking, research and writing make paid calls under the briefing's own $0.10 cap (money.py). The real models
# are made by models.make_models, but calling any needs Karim's go-ahead: until then Steps.briefing_models stays None,
# no model is called and the list is kept for the trials.
HELD = "held: no briefing models are switched on (site.sh briefing-trials-on); the list is kept for the trials"


def saved_lists(store, versions):
    """The lists the nights of these versions saved, oldest first."""
    found = []
    for path in (Path(store) / NIGHTS).glob("*.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if record.get("version") in versions and record.get("cutoff"):
            found.append(record)
    return sorted(found, key=lambda record: datetime.fromisoformat(record["cutoff"]))


def save(store, record):
    path = Path(store) / NIGHTS / f"{record['version']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(record, indent=1), encoding="utf-8")
    partial.replace(path)  # a night killed while writing leaves no half record


def brief(index, archive, store, *, records, served, day, version, cutoff, registry, perms, cards, publishing,
          then=None, held=HELD):
    """List what is new for the night `version`, save it, and hand it to `then` unless the night is quiet. `index` is
    the new public index, `served` the corpus served until now (or None) and `records` the earlier nights that served
    their index. `held` says why, when there is no `then`. Returns what the run's record says of the step."""
    with open_catalog(index.keywords) as (_, catalog):
        shown = news.snapshots(catalog)
    before = set()
    if served:
        with closing(open_corpus(served)) as db:
            before = news.snapshots(db)
    # A night whose briefing failed saved its list but briefed nothing, so the one before it counts (briefing_failed).
    # What such nights listed since is listed again, but not without end (carried.py).
    served_nights = {record["version"]: briefing_failed(record) for record in records if record.get("version")}
    earlier = saved_lists(store, {name for name, failed in served_nights.items() if not failed})
    failed = [night for night in saved_lists(store, {name for name, failed in served_nights.items() if failed})
              if not earlier or datetime.fromisoformat(night["cutoff"]) > datetime.fromisoformat(earlier[-1]["cutoff"])]
    spent = carried.spent(failed, Path(store) / DRAFTS, day)
    listed_before = {entry["snapshot_id"] for briefing in earlier for entry in briefing.get("documents", ())}
    with closing(open_corpus(archive)) as db:
        listing = what_is_new(db, shown=shown, served=before, records=records, previous=earlier[-1] if earlier else None,
                              listed_before=listed_before, day=day, cutoff=cutoff, registry=registry, perms=perms, cards=cards)
        listing = carried.shortened(carried.without_spent(listing, spent), current_summaries(db))
    listing = {"version": version, "publishing": publishing, **listing}
    save(store, listing)
    detail = {"state": listing["state"], "publishing": publishing,
              **{part: len(listing[part]) for part in ("documents", "figures", "outlook_changes", "left_out")}}
    # Named once, on the first night without them; the saved list names them every night.
    before = carried.new_ids(failed[-1]) if failed else set()
    if given_up := [{key: entry.get(key) for key in ("id", "title", "rule")} for entry in listing["left_out"]
                    if entry["id"] in before and entry["rule"] in (carried.GIVEN_UP, carried.ANSWERED)]:
        detail["given_up"] = given_up
    if too_long := sum(entry["rule"] == carried.TOO_LONG for entry in listing["left_out"]):
        detail["list_too_long"] = too_long
    if listing["state"] == "quiet":
        return detail
    if then is not None:
        try:
            made = then(listing)
        except Exception as error:  # the list's own detail stays in the run's record beside the failure
            made = {"state": "failed", "problems": [f"{type(error).__name__}: {error}"]}
        if isinstance(made, dict):
            detail["briefing"] = made
    else:
        detail["next"] = held
    return detail
