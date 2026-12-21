"""Correcting, withdrawing and restoring a published briefing, openly and at the same address.

    <bundle root>/briefings/<day>.json                 the briefing's current version
    <bundle root>/briefings/history/<day>.v<N>.json    each earlier version, as it was

Each is a command Karim runs (`python -m scripts.deploy briefings correct|withdraw|restore`), which writes the store
under the publish lock and republishes at once: no deploy and no nightly run. Every change makes a new version and adds
an entry to the briefing's `history`, which its page shows: a correction with its note saying what changed, a
withdrawal with its reason, a restoration with the version it brought back. Nothing is ever removed: a withdrawn
briefing keeps its items in the store, and the public copy shows the notice in their place (published.public_copy).

Only a mistake of ours is corrected here. A publisher's own revision of a document is news: the next night lists the
revised document and its briefing has a new item about it, while the day already published stays as it was. Nothing
in this module is called by a night.
"""

from pathlib import Path

from . import published

HISTORY = "history"


class CorrectionError(ValueError):
    """A change that cannot be made; nothing was written."""


def current(root, day):
    """The day's briefing as it is now, or CorrectionError if none of that day is published."""
    record = published.whole(Path(root) / published.STORE / f"{day}.json")
    if record is None:
        raise CorrectionError(f"No whole briefing of {day} is published. `briefings status` names files left out.")
    return record


def version(root, day, number):
    """One version of the day's briefing: the current one, or an earlier one from the history."""
    now = current(root, day)
    if number == now["version"]:
        return now
    record = published.whole(version_path(root, day, number), day) if 1 <= number < now["version"] else None
    if record is None or record["version"] != number:
        raise CorrectionError(f"The briefing of {day} has versions 1 to {now['version']}; {number} is not one of them.")
    return record


def earlier_versions(root, day):
    """The day's earlier versions, oldest first, as the history keeps them; one that cannot be read is left out."""
    now = current(root, day)
    found = {number: published.whole(version_path(root, day, number), day) for number in range(1, now["version"])}
    return [record for number, record in found.items() if record and record["version"] == number]


def version_path(root, day, number):
    return Path(root) / published.STORE / HISTORY / f"{day}.v{number}.json"


def correct(root, day, items, *, note, at):
    """A new version whose items are `items`, with the note saying what changed. The document copies stay those of
    the briefing: a corrected item may quote only documents the briefing already holds."""
    now = current(root, day)
    if now.get("withdrawn"):
        raise CorrectionError(f"The briefing of {day} is withdrawn. Restore a version first, then correct it.")
    _need(note, "Say what the correction changes, with --note.")
    if not isinstance(items, list) or not items or not all(published.whole_item(item) for item in items):
        raise CorrectionError("The corrected items are not well formed: give the briefing as `briefings show` prints "
                              "it, with its items changed.")
    if unknown := sorted(_documents_cited(items) - set(now["documents"])):
        raise CorrectionError(f"The corrected items quote documents the briefing does not hold: {', '.join(unknown)}.")
    if items == now["items"]:
        raise CorrectionError("The items are the same as the current version's, so there is nothing to correct.")
    return _new_version(root, now, {"items": items}, {"change": "corrected", "note": note.strip()}, at)


def withdraw(root, day, *, reason, at):
    """A new version that shows only a notice with the reason, at the same address; its items stay in the store."""
    now = current(root, day)
    if now.get("withdrawn"):
        raise CorrectionError(f"The briefing of {day} is already withdrawn.")
    _need(reason, "Give the reason the page will show, with --reason.")
    withdrawn = {"reason": reason.strip(), "at": at}
    return _new_version(root, now, {"withdrawn": withdrawn}, {"change": "withdrawn", "reason": reason.strip()}, at)


def restore(root, day, number, *, at):
    """A new version holding the items of version `number` again, shown as they were."""
    now = current(root, day)
    chosen = version(root, day, number)
    if chosen.get("withdrawn"):
        raise CorrectionError(f"Version {number} of {day} is a withdrawal; choose a version that has its items.")
    if number == now["version"]:
        raise CorrectionError(f"Version {number} is the current version of {day}.")
    content = {"items": chosen["items"], "documents": chosen["documents"], "withdrawn": None}
    return _new_version(root, now, content, {"change": "restored", "from_version": number}, at)


def _new_version(root, now, content, change, at):
    """Keep the current version in the history, then write the next one in its place, in that order: a reader finds
    either the old version alone or both."""
    number = now["version"] + 1
    published.write(version_path(root, now["date"], now["version"]), now)
    record = {**now, **content, "version": number, "history": [*now["history"], {"version": number, "at": at, **change}]}
    record = {key: value for key, value in record.items() if value is not None}
    published.write(Path(root) / published.STORE / f"{now['date']}.json", record)
    return record


def _documents_cited(items):
    return {citation["document"] for item in items for claim in item["claims"].values()
            for citation in claim.get("citations", ()) if isinstance(citation, dict) and citation.get("document")}


def _need(text, message):
    if not isinstance(text, str) or not text.strip():
        raise CorrectionError(message)
