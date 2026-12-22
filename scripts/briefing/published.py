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

from scripts.sources.registry import REGISTRY, sources

from . import publishing

logger = logging.getLogger(__name__)

STORE = "briefings"
FORMAT = "briefing/1"
LIST = "index.json"
LIST_FORMAT = "briefings/1"
# A briefing's file and address are its day; nothing else is ever read or served from either folder.
DAY_NAME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.json")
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
    """Each cited snapshot as the archive keeps it: who published it, its title, link, date and content hash."""
    if not snapshots:
        return {}
    names = {entry["id"]: entry["publisher"] for entry in sources(registry)}
    marks = ",".join("?" * len(snapshots))
    with closing(sqlite3.connect(Path(archive).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(f"SELECT id, url, retrieved_at, content_hash, document_json ->> '$.source', "
                          f"document_json ->> '$.title', document_json ->> '$.published_on' FROM snapshots "
                          f"WHERE id IN ({marks})", sorted(snapshots)).fetchall()
    return {f"snapshot-{id_}": {"snapshot_id": id_, "source_id": source, "publisher": names.get(source, source),
                                "title": title, "url": url, "published_on": published, "retrieved_at": retrieved,
                                "content_hash": content_hash}
            for id_, url, retrieved, content_hash, source, title, published in rows}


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


def _read(path):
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
    draft = _read(Path(store) / "drafts" / f"{version}.json")
    if not draft or draft.get("state") != DRAFTED or not draft.get("items"):
        return {"published": None, "reason": "the night drafted no briefing"}
    if draft.get("publishing") != "on":  # a trial stays a trial, whatever the setting says since
        return {"published": None, "reason": "the night was listed while publishing was off"}
    path = Path(root) / STORE / f"{draft['day']}.json"
    if path.exists():
        return {"published": None, "reason": f"a briefing for {draft['day']} is already published"}
    listing = _read(Path(store) / "nights" / f"{version}.json")
    if listing is None:
        raise ValueError(f"the night's list nights/{version}.json is missing or unreadable, so the items' days are unknown")
    _write(path, briefing_of(draft, listing, archive, published_at=published_at, registry=registry))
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
        record = _read(path)
        yield path, record, _problem(path, record)


def _problem(path, record):
    """Why a stored file cannot be published as it is: every field the list and the pages read must be there."""
    if not DAY_NAME.fullmatch(path.name) or not _is_day(path.stem):
        return "its name is not a day"
    if record is None:
        return "it cannot be read as a JSON object"
    if record.get("format") != FORMAT or record.get("date") != path.stem:
        return f"it is not a {FORMAT} briefing of {path.stem}"
    if not isinstance(record.get("published_at"), str) or not isinstance(record.get("documents"), dict):
        return "it has no publication time or document copies"
    items = record.get("items")
    if not isinstance(items, list):
        return "it has no list of items"
    for number, item in enumerate(items, 1):
        if not _whole_item(item):
            return f"item {number} is not well formed"
    return None


def _whole_item(item):
    """Whether an item holds what the pages show: its id, topics, region, sentences, claims and figures."""
    return (isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("region"), str)
            and isinstance(item.get("topics"), list) and all(isinstance(each, str) for each in item["topics"])
            and isinstance(item.get("sentences"), list)
            and all(isinstance(each, dict) and isinstance(each.get("text"), str) for each in item["sentences"])
            and isinstance(item.get("claims"), dict) and isinstance(item.get("figures"), dict))


def _is_day(text):
    """Whether a text is a calendar day as YYYY-MM-DD."""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def public_copy(record):
    return {key: value for key, value in record.items() if key not in PRIVATE}


def listed(record):
    """A briefing as the list names it: its day, how many items, and their topics."""
    topics = {topic for item in record["items"] for topic in item["topics"]}
    return {"date": record["date"], "published_at": record["published_at"], "items": len(record["items"]),
            "topics": sorted(topics)}


def write_public(root, public):
    """Write the public copy from the store, every published briefing. Each file is replaced in one step, the list
    after the briefings it names and before those it no longer names are deleted, so a page never finds a listed
    briefing missing. The caller holds the publish lock."""
    briefings = stored(root)
    for each in skipped(root):
        logger.warning("Published briefing %s left out of the public copy: %s.", each["file"], each["problem"])
    folder = Path(public) / STORE
    folder.mkdir(parents=True, exist_ok=True)
    wanted = {f"{record['date']}.json": public_copy(record) for record in briefings}
    for name, content in wanted.items():
        if _read(folder / name) != content:
            _write(folder / name, content)
    _write(folder / LIST, {"format": LIST_FORMAT, "briefings": [listed(record) for record in briefings]})
    for path in folder.iterdir():
        if path.name not in wanted and path.name != LIST:
            # A briefing no longer published, or anything else that has no place here.
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
    return sorted(wanted)


def _write(path, content):
    """In one step, and on the disk before anything is served from it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}")
    with partial.open("w", encoding="utf-8") as file:
        file.write(json.dumps(content, ensure_ascii=False, indent=1) + "\n")
        file.flush()
        os.fsync(file.fileno())
    os.replace(partial, path)
