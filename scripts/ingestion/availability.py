"""How sure the archive is that a document copy or a figure was available on a past day.

Three levels, always worked out by availability() and never assumed:

- confirmed: the archive held this copy or value on that day;
- estimated: it was collected later, but its publisher's date is that day or earlier and nothing shows a later edit;
- unknown: it has no reliable date, or there are signs that it changed after that day. Never offer it as available.

Days are UTC calendar days, the clock the archive's collection times use.
"""

from datetime import datetime, timezone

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
    copies = document_copies(db, document_id)
    return _copy_availability(copies, next(n for n, copy in enumerate(copies) if copy["id"] == snapshot_id), day)


def document_at(db, document_id, day=None):
    """The newest copy of a document available by the end of `day`, with its level, or None if the archive has none or
    the publisher dates it later. When nothing shows that a copy was available by then, the first one is returned as
    unknown. Without a day: the newest copy."""
    copies = document_copies(db, document_id)
    if not copies:
        return None
    if day is None:
        return {"snapshot_id": copies[-1]["id"]}
    levels = [_copy_availability(copies, n, day) for n in range(len(copies))]
    if CONFIRMED in levels:
        newest = max(n for n, level in enumerate(levels) if level == CONFIRMED)
    elif (copies[0]["published_on"] or "") > day.isoformat():
        return None
    else:
        newest = 0  # a later copy counts only from the day it was collected
    return {"snapshot_id": copies[newest]["id"], "availability": levels[newest]}


def document_copies(db, document_id):
    """Every saved copy of a document, oldest first. Each revision of a downloaded file has a document ID of its own,
    so a file's copies are those collected from the same address."""
    rows = db.execute("""
        WITH asked AS (SELECT canonical_url, document_type FROM document_metadata WHERE snapshot_id =
                       (SELECT max(id) FROM snapshots WHERE json_extract(document_json, '$.metadata.document_id') = ?1))
        SELECT s.id, s.retrieved_at, s.content_hash, json_extract(s.document_json, '$.published_on'),
               json_extract(s.document_json, '$.metadata.updated_at'),
               coalesce(json_array_length(s.document_json, '$.correction_notices'), 0)
        FROM snapshots s WHERE json_extract(s.document_json, '$.metadata.document_id') = ?1
            OR s.url = (SELECT canonical_url FROM asked WHERE document_type = 'source_file')
               AND json_extract(s.document_json, '$.metadata.document_type') = 'source_file'
        ORDER BY s.id""", (document_id,)).fetchall()
    return [dict(zip(("id", "retrieved_at", "content_hash", "published_on", "updated_at", "corrections"), row))
            for row in rows]


def _copy_availability(copies, n, day):
    copy = copies[n]
    # An earlier copy with other text, an update the publisher dates after the day, or a correction notice (the ONS
    # adds one to a bulletin that keeps its release date).
    edited = (any(earlier["content_hash"] != copy["content_hash"] for earlier in copies[:n])
              or (copy["updated_at"] or "")[:10] > day.isoformat() or copy["corrections"] > 0)
    return availability(day, first_seen=copy["retrieved_at"], published_on=copy["published_on"], edited=edited)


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
