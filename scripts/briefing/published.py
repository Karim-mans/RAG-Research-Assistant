"""Published briefings: their own store beside the bundles, and the copy the web server hands out.

    <bundle root>/briefings/<YYYY-MM-DD>.json   each published briefing, one a day, as it was published
    <public>/briefings/<YYYY-MM-DD>.json        its public copy, at /api/briefings/<day>.json (deploy/Caddyfile)
    <public>/briefings/index.json               the list of published briefings, newest first

The store sits beside the bundles on the data disk, like the publishing setting (publishing.py), and in no bundle: a
switch, a rollback or a pruned bundle never removes a published page, and the nightly backup copies it
(deploy/aws/server/backup.sh). Each briefing holds everything its page shows: the checked sentences, the claims and
figures they rest on with their quotes and links, and the document copies (snapshots) those quotes were read from. So
the page opens while the API is stopped, and it depends on no saved answer, draft or index.

Only a night's own draft can become a briefing, and only when publishing was on both when the night was listed and when
it ended (`publish_night`). Private drafts and trials stay in the briefing store beside the archive (night.py), which
nothing here copies from.

The public folder's copy is written again from the store by every publish (`write_public`, from
scripts.deploy.publish). It holds every published briefing whether publishing is on or off: turning it off stops new
briefings and leaves those published as they are (taking one down is a withdrawal). Until one is published it holds an
empty list, and every day's address answers as a day that never had one.
"""

from contextlib import closing
from datetime import date
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3

from scripts.forecasts import SERIES
from scripts.ingestion.collectors.eia_api import FEEDS
from scripts.sources.permissions import permissions
from scripts.sources.registry import REGISTRY, briefing_outlets, sources

from . import outlets, publishing

logger = logging.getLogger(__name__)

HISTORY = "history"  # earlier versions of corrected briefings, beside the current ones
STORE = "briefings"
FORMAT = "briefing/1"
LIST = "index.json"
LIST_FORMAT = "briefings/1"
# A briefing's file and address are its day; nothing else is ever read or served from either folder, but an earlier
# version's public copy, at its day and number.
DAY_NAME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.json")
VERSION_NAME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.v[1-9][0-9]*\.json")
# Kept in the store, not shown: which night made it and what it cost.
PRIVATE = ("night", "spend")
# The draft states in which the night made a briefing to publish.
DRAFTED = "drafted"


# Making a briefing from a night's draft


def item_day(rests_on, by_id):
    """The newest day of what the item names as new: a document's publication, an outlook's release, a value's day."""
    days = []
    for named in rests_on:
        entry = by_id.get(named) or {}
        # A worked-out move names when both its values were known (known_by), else the day of its later value.
        days.append(entry.get("published_on") or entry.get("released_on") or entry.get("day")
                    or entry.get("known_by") or entry.get("later"))
    return max((day for day in days if isinstance(day, str) and _is_day(day)), default=None)


def cited_snapshots(items):
    """The snapshot ids every quote of these draft items was read from."""
    found = set()
    for item in items:
        for claim in item["claims"].values():
            for citation in claim["citations"]:
                entry = citation.get("entry") or ""
                if entry.startswith("snapshot-"):
                    found.add(int(entry.removeprefix("snapshot-")))
    return found


def document_copies(archive, snapshots, registry=REGISTRY):
    """Each cited snapshot as the archive keeps it: who published it, its title, link, date and content hash. An
    outlet's also says which kind of report it is and whom it credits, and holds what its licence asks to be shown: the
    authors, the licence and its address."""
    if not snapshots:
        return {}
    registered = {entry["id"]: entry for entry in sources(registry)}
    names = {id_: entry["publisher"] for id_, entry in registered.items()}
    origins, journalism = outlets.origins(archive, snapshots, registry), briefing_outlets(registry)
    marks = ",".join("?" * len(snapshots))
    with closing(sqlite3.connect(Path(archive).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(f"SELECT id, url, retrieved_at, content_hash, document_json ->> '$.source', "
                          f"document_json ->> '$.title', document_json ->> '$.published_on', "
                          f"document_json ->> '$.metadata.byline' FROM snapshots "
                          f"WHERE id IN ({marks})", sorted(snapshots)).fetchall()
    return {f"snapshot-{id_}": {"snapshot_id": id_, "source_id": source, "publisher": names.get(source, source),
                                "title": title, "url": url, "published_on": published, "retrieved_at": retrieved,
                                "content_hash": content_hash,
                                **({"reporting": origins[f"snapshot-{id_}"]["reporting"],
                                    "credits": origins[f"snapshot-{id_}"]["credits"], "byline": byline,
                                    "licence": registered[source]["licence"],
                                    "licence_url": registered[source]["terms_url"]} if source in journalism else {})}
            for id_, url, retrieved, content_hash, source, title, published, byline in rows}


def citation_of(citation):
    """A quote as the page shows it: the words, where they were read, and the document copy or figure they rest on."""
    entry = citation.get("entry")
    document = entry if entry and entry.startswith("snapshot-") else None
    return {"quote": citation["quote"], "title": citation.get("title"), "date": citation.get("date"),
            "url": citation.get("url"), "locator": citation.get("locator"), "document": document,
            "figure": entry if entry and not document else None}


def item_of(number, item, by_id):
    return {"id": f"item-{number}", "day": item_day(item["rests_on"], by_id), "topics": item["topics"],
            "region": item["region"], "sentences": item["sentences"],
            "claims": {key: {"statement": claim["statement"], "citations": [citation_of(c) for c in claim["citations"]]}
                       for key, claim in item["claims"].items()},
            "figures": item["figures"]}


def briefing_of(draft, listing, archive, *, published_at, registry=REGISTRY):
    """The briefing a drafted night publishes, holding its own quotes, links and document copies. The development each
    pick named is the picking model's own words, never checked, so it is not kept."""
    by_id = {entry["id"]: entry for part in ("documents", "figures", "outlook_changes") for entry in listing.get(part, ())}
    return {"format": FORMAT, "date": draft["day"], "cutoff": draft["cutoff"], "published_at": published_at,
            "version": 1, "history": [], "night": draft["version"], "model": draft["model"],
            "prompts": draft["prompts"], "spend": draft["spend"],
            "items": [item_of(n, item, by_id) for n, item in enumerate(draft["items"], 1)],
            "documents": document_copies(archive, cited_snapshots(draft["items"]), registry)}


def read(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def publish_night(root, store, version, archive, *, published_at, registry=REGISTRY):
    """Publish the night's draft as its day's briefing, if it may be. Returns what the run's record says: the day
    published, or why nothing was. A day already published keeps its briefing: changing one is a correction, made
    openly, never by a night run again."""
    if not publishing.is_on(root):
        return {"published": None, "reason": "publishing is off"}
    draft = read(Path(store) / "drafts" / f"{version}.json")
    if not draft or draft.get("state") != DRAFTED or not draft.get("items"):
        return {"published": None, "reason": "the night drafted no briefing"}
    if draft.get("publishing") != "on":  # a trial stays a trial, whatever the setting says since
        return {"published": None, "reason": "the night was listed while publishing was off"}
    path = Path(root) / STORE / f"{draft['day']}.json"
    if path.exists():
        return {"published": None, "reason": f"a briefing for {draft['day']} is already published"}
    listing = read(Path(store) / "nights" / f"{version}.json")
    if listing is None:
        raise ValueError(f"the night's list nights/{version}.json is missing or unreadable, so the items' days are unknown")
    write(path, briefing_of(draft, listing, archive, published_at=published_at, registry=registry))
    return {"published": draft["day"], "items": len(draft["items"])}


# The public copy


def stored(root):
    """The published briefings, newest first. A file that is not a whole briefing of its own day is never shown, and
    never stops a publish (see `skipped`)."""
    found = [record for path, record, problem in _checked(root) if problem is None]
    return sorted(found, key=lambda record: record["date"], reverse=True)


def skipped(root):
    """Files in the store left out of the public copy, each with why, for the run's record and the dashboard."""
    return [{"file": path.name, "problem": problem} for path, record, problem in _checked(root) if problem]


def _checked(root):
    """Each file of the store, its briefing, and what makes it not a whole briefing (None if nothing does)."""
    for path in sorted((Path(root) / STORE).glob("*.json")):
        record = read(path)
        yield path, record, _problem(path, record)


def _problem(path, record, day=None):
    """Why a stored file cannot be published as it is: every field the list and the pages read must be there."""
    day = day or path.stem
    if day == path.stem and not DAY_NAME.fullmatch(path.name) or not _is_day(day):
        return "its name is not a day"
    if record is None:
        return "it cannot be read as a JSON object"
    if record.get("format") != FORMAT or record.get("date") != day:
        return f"it is not a {FORMAT} briefing of {day}"
    if not isinstance(record.get("published_at"), str) or not isinstance(record.get("documents"), dict):
        return "it has no publication time or document copies"
    if not isinstance(record.get("version"), int) or record["version"] < 1 or not isinstance(record.get("history"), list):
        return "it has no version or history"
    items = record.get("items")
    if not isinstance(items, list):
        return "it has no list of items"
    for number, item in enumerate(items, 1):
        if not whole_item(item):
            return f"item {number} is not well formed"
    return None


def whole_item(item):
    """Whether an item holds what the pages show: its id, topics, region, sentences, claims and figures."""
    return (isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("region"), str)
            and isinstance(item.get("topics"), list) and all(isinstance(each, str) for each in item["topics"])
            and isinstance(item.get("sentences"), list)
            and all(isinstance(each, dict) and isinstance(each.get("text"), str) for each in item["sentences"])
            and isinstance(item.get("claims"), dict) and isinstance(item.get("figures"), dict)
            and all(_whole_claim(claim) for claim in item["claims"].values()))


def _whole_claim(claim):
    """A claim with its quotes, each naming the document copy or the figure it rests on (or neither)."""
    return isinstance(claim, dict) and isinstance(claim.get("citations"), list) and all(
        isinstance(each, dict) and isinstance(each.get("quote"), str)
        and all(isinstance(each.get(key), (str, type(None))) for key in ("document", "figure"))
        for each in claim["citations"])


def _is_day(text):
    """Whether a text is a calendar day as YYYY-MM-DD."""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def whole(path, day=None):
    """The briefing in a store file, or None unless it is a whole briefing of its own day (`day`, for an earlier
    version's file, else the file's name)."""
    record = read(path)
    return record if _problem(Path(path), record, day) is None else None


# What a visitor may see of a version: never a withdrawn text, never an item resting on a series that is off


def public_copy(record, allowed, *, withdrawn=None):
    """A version as its public file shows it. `withdrawn` is the current version's withdrawal, which every version's
    copy shows in place of its text. Otherwise an item resting on a series not shown now (or on the text of a publisher
    that is no longer public, or on EIA's while any of its series may not be quoted, as for the news list, scripts/deploy/permitted.py) is replaced by a notice, and
    the document copies only the shown items quote are kept. The store keeps every item, so switching a series on
    again brings them back with the next publish."""
    shown = {key: value for key, value in record.items() if key not in PRIVATE}
    withdrawn = withdrawn or record.get("withdrawn")
    if withdrawn:
        return {**shown, "withdrawn": withdrawn, "items": [], "documents": {}}
    items = [item if _may_show(item, record["documents"], allowed) else _withheld(item) for item in record["items"]]
    quoted = {citation["document"] for item in items for claim in item["claims"].values()
              for citation in claim["citations"] if citation.get("document")}
    return {**shown, "items": items,
            "documents": {key: copy for key, copy in record["documents"].items() if key in quoted}}


WITHHELD = "This item is not shown at present: it rests on data that is not on this site now."


def _withheld(item):
    return {"id": item["id"], "day": item.get("day"), "topics": item["topics"], "region": item["region"],
            "withheld": WITHHELD, "sentences": [], "claims": {}, "figures": {}}


def _may_show(item, documents, allowed):
    """Whether every series the item's figures come from is shown, every publisher it quotes is public, and EIA's text
    may be quoted if it quotes any."""
    if not all(allowed.may("show", series) for series in series_of(item, allowed)):
        return False
    sources = {(documents.get(citation["document"]) or {}).get("source_id")
               for claim in item["claims"].values() for citation in claim["citations"] if citation.get("document")}
    return sources <= allowed.public and (allowed.may_all_eia("quote") or sources <= allowed.not_eia)


def series_of(item, allowed):
    """The series an item's figures come from. A figure's id names its series between hyphens
    (observed-RNGWHHD-2026-04-02-v1, change-…, outlook-BREPUUS-…, outlook-cell-…), so the old briefings need no
    field of their own; an id naming no known series counts as resting on one that is not shown. A daily or weekly
    series also rests on the outlook series it is shown beside, as the night that stated it required
    (what_is_new.feed_rule)."""
    known = set(allowed.terms) | {series.code for series in SERIES}
    ids = set(item["figures"]) | {citation["figure"] for claim in item["claims"].values()
                                  for citation in claim["citations"] if citation.get("figure")}
    found = set()
    for each in ids:
        named = known.intersection(str(each).split("-"))
        found |= named or {f"unknown:{each}"}
    return found | {feed.series_id for feed in FEEDS if feed.api_series in found}


def version_path(root, day, number):
    """Where the store keeps an earlier version of a corrected briefing (scripts/briefing/corrections.py)."""
    return Path(root) / STORE / HISTORY / f"{day}.v{number}.json"


def earlier_versions(root, record):
    """A briefing's earlier versions, oldest first; one that cannot be read is left out."""
    found = {number: whole(version_path(root, record["date"], number), record["date"])
             for number in range(1, record["version"])}
    return [each for number, each in found.items() if each and each["version"] == number]


def listed(record):
    """A briefing as the list names it, from its public copy: its day and version, how many items are shown, their
    topics, and whether it was corrected or withdrawn."""
    items = [item for item in record["items"] if not item.get("withheld")]
    return {"date": record["date"], "published_at": record["published_at"], "items": len(items),
            "topics": sorted({topic for item in items for topic in item["topics"]}), "version": record["version"],
            "corrected": any(change.get("change") == "corrected" for change in record["history"]),
            "withdrawn": bool(record.get("withdrawn"))}



def write_public(root, public, registry=REGISTRY):
    """Write the public copy from the store: every published briefing and its earlier versions, through the series
    switched off now. Each file is replaced in one step, the list after the briefings it names and before those it no
    longer names are deleted, so a page never finds a listed briefing missing. The caller holds the publish lock."""
    allowed = permissions(root, registry)
    for each in skipped(root):
        logger.warning("Published briefing %s left out of the public copy: %s.", each["file"], each["problem"])
    folder = Path(public) / STORE
    folder.mkdir(parents=True, exist_ok=True)
    wanted, shown = {}, []
    for record in stored(root):
        withdrawn = record.get("withdrawn")
        wanted[f"{record['date']}.json"] = current = public_copy(record, allowed)
        shown.append(current)
        for earlier in earlier_versions(root, record):
            wanted[f"{record['date']}.v{earlier['version']}.json"] = public_copy(earlier, allowed, withdrawn=withdrawn)
    for name, content in wanted.items():
        if read(folder / name) != content:
            write(folder / name, content)
    write(folder / LIST, {"format": LIST_FORMAT, "briefings": [listed(record) for record in shown]})
    for path in folder.iterdir():
        if path.name not in wanted and path.name != LIST:
            # A briefing no longer published, or anything else that has no place here.
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
    return sorted(wanted)


def write(path, content):
    """In one step, and on the disk before anything is served from it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}")
    with partial.open("w", encoding="utf-8") as file:
        file.write(json.dumps(content, ensure_ascii=False, indent=1) + "\n")
        file.flush()
        os.fsync(file.fileno())
    os.replace(partial, path)
