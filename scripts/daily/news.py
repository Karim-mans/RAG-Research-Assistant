"""The news list: what official publishers put out, by plain rules and no model.

Every document in the public index gets one class, from the publisher's own date, its earlier copies and the moment
the archive first held it:

    revised         the publisher changed its text after a copy of it had been served
    new             published since its source was last read on a night that was served
    collected_late  anything else: it was already out by then, or the archive has no earlier night to compare with

Only a night whose index was served moves either point, so what a failed night collected is still news on the next good
one. A source that could not be read keeps its own older point, since nobody had looked for its documents.

Publishers give a day, not a moment. A document dated the day of the previous night counts as new: that night did not
find it, so it most likely came out later that day. One without a publisher's date is left out of the list, because
nobody can say when it came out; it still appears among the new documents on Latest changes.
"""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import sqlite3

from scripts.daily.documents import public_link
from scripts.forecasts.file_format import dump
from scripts.retrieval.keyword import open_catalog
from scripts.sources.file_dates import publisher_date
from scripts.sources.registry import public_publishers, sources
from scripts.sources.steo import readable_title

NEWS = "news.json"
RECENT = 10  # what a quiet night shows
# In a night's record when its news list could not be built: the next one takes over what it would have listed.
FAILED = "news_failed"

# A replaced file has a document ID of its own, so a file's copies are those from one address. The ONS keeps the
# edition a correction replaced as a document of its own; that one is never news.
COPIES = """
    SELECT id, document_json ->> '$.source' AS source, url, retrieved_at,
           document_json ->> '$.title' AS title, document_json ->> '$.published_on' AS published_on,
           CASE document_json ->> '$.metadata.document_type' WHEN 'source_file' THEN url
                ELSE document_json ->> '$.metadata.document_id' END AS document
    FROM snapshots WHERE coalesce(document_json ->> '$.metadata.edition', '') NOT LIKE 'previous/%' ORDER BY id"""


@dataclass(frozen=True)
class Night:
    started: datetime
    ended: datetime
    sources: dict  # what each source gave, or its error

    def read(self, source):
        return source in self.sources and "error" not in self.sources[source]


def nights(records):
    """The nights whose index and news list were served, oldest first."""
    served = [Night(datetime.fromisoformat(record["started_at"]), datetime.fromisoformat(record["ended_at"]),
                    record.get("added") or {})
              for record in records
              if not any((step.get("detail") or {}).get(FAILED) for step in record.get("steps", []))]
    return sorted(served, key=lambda night: night.ended)


def last_before(nights, moment):
    return next((night for night in reversed(nights) if night.ended < moment), None)


def nights_read(nights, source):
    """The nights that read this source. One the nightly run never read, such as one the Mac adds, has them all."""
    return [night for night in nights if night.read(source)] or [night for night in nights if source not in night.sources]


def classify(copies, published_on, nights, text):
    """(class, when the archive first held what is new about it) of one document. `copies` are its saved ones, oldest
    first, and `text` reads what one says."""
    texts = [text(copy) for copy in copies] if len(copies) > 1 else [None]
    changed = max((n for n in range(1, len(copies)) if texts[n] != texts[n - 1]), default=0)
    arrived = datetime.fromisoformat(copies[changed]["retrieved_at"])
    served = last_before(nights, arrived)
    # A change to a document nobody had been shown yet is no revision for the reader.
    if changed and (not served or datetime.fromisoformat(copies[0]["retrieved_at"]) <= served.ended):
        return "revised", arrived
    read = last_before(nights_read(nights, copies[0]["source"]), arrived)
    since = read and read.started.astimezone(timezone.utc).date().isoformat()
    return "new" if since and published_on >= since else "collected_late", arrived


def news(db, shown, records, day, registry):
    """The list for the night of `day`, from an open archive. `shown` are the snapshots the public index holds and
    `records` those of earlier nights whose index was served."""
    db.row_factory = sqlite3.Row
    names = {entry["id"]: entry["publisher"] for entry in sources(registry)}
    allowed, earlier = public_publishers(registry), nights(records)
    documents = {}
    for row in db.execute(COPIES):
        documents.setdefault((row["source"], row["document"]), []).append(row)

    def saved(copy):
        return json.loads(db.execute("SELECT document_json FROM snapshots WHERE id = ?", (copy["id"],)).fetchone()[0])

    def text(copy):
        # Not the content hash: it also covers links and pictures, whose addresses change with no word revised.
        doc = saved(copy)
        return [doc.get(part) for part in ("title", "paragraphs", "tables")]

    tonight, others = [], []
    for (source, _), copies in documents.items():
        latest = copies[-1]
        if source not in allowed or latest["id"] not in shown or not latest["title"] or not public_link(latest["url"]):
            continue
        published = publisher_date(dict(latest) if latest["published_on"] else saved(latest))
        if not published or published > day.isoformat():
            continue
        kind, arrived = classify(copies, published, earlier, text)
        item = {"source_id": source, "publisher": names[source], "title": readable_title(source, latest["title"]),
                "url": latest["url"], "published_on": published, "class": kind,
                "collected_on": arrived.astimezone(timezone.utc).date().isoformat()}
        is_news = kind != "collected_late" and earlier and arrived > earlier[-1].ended
        (tonight if is_news else others).append(item)
    for items in (tonight, others):
        items.sort(key=lambda item: (item["publisher"], item["title"], item["url"]))
        items.sort(key=lambda item: item["published_on"], reverse=True)
    return {"new": tonight, "recent": others[:RECENT]}


def write_news(index, archive, folder, records, day, registry, *, built_at):
    """Write news.json and return how many items are tonight's."""
    with open_catalog(index.keywords) as (_, catalog):
        shown = {snapshot for snapshot, in catalog.execute("SELECT snapshot_id FROM releases")}
    with closing(sqlite3.connect(f"{archive.resolve().as_uri()}?mode=ro", uri=True)) as db:
        data = news(db, shown, records, day, registry)
    (folder / NEWS).write_text(dump({"format": "news/1", "built_at": built_at, **data}), encoding="utf-8")
    return len(data["new"])
