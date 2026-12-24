"""How sure the archive is that a document copy or a figure was available on a past day.

Three levels, always worked out by availability() and never assumed:

- confirmed: the archive held this copy or value on that day;
- estimated: it was collected later, but its publisher's date is that day or earlier and nothing shows a later edit;
- unknown: it has no reliable date, or there are signs that it changed after that day. Never offer it as available.

Days are UTC calendar days, the clock the archive's collection times use.
"""

from datetime import datetime, timezone
import json

CONFIRMED, ESTIMATED, UNKNOWN = "confirmed", "estimated", "unknown"


def availability(day, *, first_seen, published_on=None, edited=False):
    """The level on `day` of something the archive first held at `first_seen`. `published_on` is the publisher's own
    date, and `edited` says that this copy shows signs of a change after `day` or at an unknown time."""
    if datetime.fromisoformat(first_seen).astimezone(timezone.utc).date() <= day:
        return CONFIRMED
    if published_on and published_on <= day.isoformat() and not edited:
        return ESTIMATED
    return UNKNOWN


def snapshot_availability(db, snapshot_id, day):
    """The level of one saved document copy on `day`."""
    document_id, = db.execute("SELECT document_id FROM document_metadata WHERE snapshot_id = ?",
                              (snapshot_id,)).fetchone()
    return next(_copy_availability(copy, day) for copy in document_copies(db, document_id) if copy["id"] == snapshot_id)


def changed_text_seen_on(db, snapshot_id):
    """The UTC day the archive first held a saved copy's text, when that text differs from the document's first; None
    when it is the first text, which counts from the publisher's date. A changed copy counts only from the day it was
    first seen, whatever date it carries."""
    document_id, = db.execute("SELECT document_id FROM document_metadata WHERE snapshot_id = ?",
                              (snapshot_id,)).fetchone()
    copies = document_copies(db, document_id)
    content = next(copy["content_hash"] for copy in copies if copy["id"] == snapshot_id)
    first = next(copy for copy in copies if copy["content_hash"] == content)  # an identical later copy adds nothing
    if not first["changed"]:
        return None
    return datetime.fromisoformat(first["retrieved_at"]).astimezone(timezone.utc).date().isoformat()


def document_at(db, document_id, day=None):
    """The newest copy of a document available by the end of `day`, with its level, or None if the archive has none or
    the publisher dates it later. When nothing shows that a copy was available by then, the first one is returned as
    unknown. Without a day: the newest copy."""
    copies = document_copies(db, document_id)
    if not copies:
        return None
    if day is None:
        return {"snapshot_id": copies[-1]["id"]}
    # A later copy counts only from the day it was collected, so without a confirmed one the first stands.
    held = [copy for copy in copies if _copy_availability(copy, day) == CONFIRMED]
    choices = held[-1:] or [copies[0], *superseded_editions(db, document_id)]
    if not held and (copies[0]["published_on"] or "") > day.isoformat():
        return None
    chosen = next((copy for copy in choices if _copy_availability(copy, day) != UNKNOWN), choices[0])
    return {"snapshot_id": chosen["id"], "availability": _copy_availability(chosen, day)}


COPY_FIELDS = """SELECT id, retrieved_at, content_hash, json_extract(document_json, '$.published_on') AS published_on,
    json_extract(document_json, '$.metadata.updated_at') AS updated_at,
    json_extract(document_json, '$.correction_notices') AS notices FROM snapshots """
DOCUMENT_ID = "json_extract(document_json, '$.metadata.document_id')"


def document_copies(db, document_id):
    """Every saved copy of a document, oldest first, each marked `changed` if an earlier one has other text.

    Each revision of a downloaded file has a document ID of its own, so a file's copies are those collected from the
    same address, including a PDF saved with the release it belongs to."""
    url = db.execute("SELECT canonical_url FROM document_metadata WHERE document_type = 'source_file' AND "
                     f"snapshot_id = (SELECT max(id) FROM snapshots WHERE {DOCUMENT_ID} = ?)", (document_id,)).fetchone()
    if url:
        copies = _copies(db, "WHERE json_extract(document_json, '$.metadata.pdf_url') = ?1 OR url = ?1 AND "
                             "json_extract(document_json, '$.metadata.document_type') = 'source_file' ORDER BY id", url)
    else:
        copies = _copies(db, f"WHERE {DOCUMENT_ID} = ? ORDER BY id", (document_id,))
    for n, copy in enumerate(copies):
        copy["changed"] = any(earlier["content_hash"] != copy["content_hash"] for earlier in copies[:n])
    return copies


def superseded_editions(db, document_id):
    """The first saved copy of each edition a corrected ONS bulletin replaced, newest edition first. The ONS keeps
    them at /previous/v1, v2 and so on, and the archive saves each as a document of its own."""
    prefix = f"{document_id}:previous/v"
    editions = [(int(number), name) for name, in db.execute(
        f"SELECT DISTINCT {DOCUMENT_ID} FROM snapshots WHERE {DOCUMENT_ID} >= ? AND {DOCUMENT_ID} < ?",
        (prefix, prefix + ":")) if (number := name.removeprefix(prefix)).isdecimal()]
    return [document_copies(db, name)[0] for _, name in sorted(editions, reverse=True)]


def _copies(db, where, args):
    rows = db.execute(COPY_FIELDS + where, args)
    names = [column[0] for column in rows.description]
    return [dict(zip(names, row)) for row in rows]


def _copy_availability(copy, day):
    last = last_edit(copy["updated_at"], json.loads(copy["notices"] or "[]"))
    edited = copy["changed"] or last is None or last > day.isoformat()
    return availability(day, first_seen=copy["retrieved_at"], published_on=copy["published_on"], edited=edited)


def last_edit(updated_at, notices):
    """The last day (YYYY-MM-DD) a copy's text is known to have been edited, by its publisher's update time and its
    correction notices: "" when neither shows an edit, None when the day of a notice cannot be read."""
    days = [(updated_at or "")[:10], *map(_notice_day, notices)]
    return None if None in days else max(days)


def available_from(first_seen, published_on, *, changed, edited_on=None):
    """The first day (YYYY-MM-DD) from which a copy's level is confirmed or estimated: the day the archive first held
    it or, for a document's first text (not `changed`), its publisher's date or last known edit when that is earlier."""
    held = datetime.fromisoformat(first_seen).astimezone(timezone.utc).date().isoformat()
    return held if changed or not published_on else min(held, max(published_on, edited_on or ""))


def _notice_day(notice):
    """The day of a correction notice, which the ONS writes as "5 June 2025 07:00", or None if it cannot be read."""
    try:
        return datetime.strptime(" ".join(notice["date_as_displayed"].split()[:3]), "%d %B %Y").date().isoformat()
    except ValueError:
        return None


def observations_at(db, series_id, day=None):
    """A series' daily or weekly values by date. Without a day: the current ones. With one: for each date up to it, the
    newest version seen by the end of that day, else the first version as unknown, since the source does not say when
    it released a value. Each then has its level and the UTC time it was first seen."""
    if day is None:
        return [dict(zip(("date", "frequency", "value", "request"), row)) for row in db.execute(
            "SELECT observed_on, frequency, value, request FROM latest_observations WHERE series_id = ? "
            "ORDER BY observed_on, frequency", (series_id,))]
    known = {}
    for row in db.execute(
            "SELECT observed_on, frequency, value, request, first_seen FROM observation_versions "
            "WHERE series_id = ? AND observed_on <= ? ORDER BY observed_on, frequency, first_seen",
            (series_id, day.isoformat())):
        version = dict(zip(("date", "frequency", "value", "request", "first_seen"), row))
        version["availability"] = availability(day, first_seen=version["first_seen"])
        if row[:2] not in known or version["availability"] == CONFIRMED:
            known[row[:2]] = version
    return list(known.values())
