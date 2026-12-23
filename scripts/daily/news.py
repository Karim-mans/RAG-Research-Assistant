"""The news list: what official publishers put out, by plain rules and no model.

Every document of an official publisher in the public index gets one class, from the publisher's own date, its earlier copies and the moment
the archive first held it:

    revised         the publisher changed its text after a copy of it had been served
    new             published since the previous good night for its source
    collected_late  anything else: it was already out by then, or the archive has no earlier night to compare with

Only a night whose index was served counts, so what a failed night collected is still news on the next good one. A
source that could not be read keeps its older point until it is read again, since nobody had looked for its documents.

Publishers give a day, not a moment. A document dated the day of the previous night counts as new: that night did not
find it, so it most likely came out later that day. One without a publisher's date is left out of the list, because
nobody can say when it came out; it still appears among the new documents on Latest changes.

With SHOW_LABELS (scripts/sources/news_labels.py) the file says `labels`, each item has its topics and region, and the
recent items hold the newest of each topic too, so that a topic's page has something to show on a quiet night. With
SHOW_ECONOMY_TOPICS (scripts/sources/economy_news.py) the file says `economy_topics` and each item has its topics among
inflation and interest rates, kept apart from the energy topics, and the recent items hold the newest of each of those
too, so that an Economy page has its own items to show on a quiet night.
"""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import product
import json
import sqlite3

from scripts.daily.documents import public_link
from scripts.deploy.publish import NEWS
from scripts.forecasts.file_format import dump
from scripts.retrieval.corpus import open_corpus
from scripts.retrieval.keyword import open_catalog
from scripts.sources import economy_news
from scripts.sources.cpi import is_superseded
from scripts.sources import news_labels
from scripts.sources.file_dates import DATED_BY_COLLECTION, publisher_date
from scripts.sources.registry import (official_publishers, public_publishers, publishers_besides_eia, sources,
                                     unsearched_publishers)
from scripts.sources.steo import readable_title

RECENT = 10  # what a quiet night shows, on Home and on each topic's and Economy page
# Sources that give the list nothing: the unsearched ones save figures for the pages, never in the index the list is
# drawn from (EIA's data API, BEA's table, the Treasury's averages), and the others give no dates.
UNLISTED = DATED_BY_COLLECTION | unsearched_publishers()
# In a night's record when its news list could not be built: the next one takes over what it would have listed.
FAILED = "news_failed"

# A replaced file has a document ID of its own, so a file's copies are those from one address.
COPIES = """
    SELECT id, document_json ->> '$.source' AS source, url, retrieved_at,
           document_json ->> '$.title' AS title, document_json ->> '$.published_on' AS published_on,
           CASE document_json ->> '$.metadata.document_type' WHEN 'source_file' THEN url
                ELSE document_json ->> '$.metadata.document_id' END AS document
    FROM snapshots ORDER BY id"""


@dataclass(frozen=True)
class Night:
    started: datetime
    ended: datetime
    sources: dict  # what each source gave, or its error

    def failed(self, source):
        return "error" in self.sources.get(source, {})


def good_nights(records):
    """The nights whose index and news list were served, oldest first."""
    served = [Night(datetime.fromisoformat(record["started_at"]), datetime.fromisoformat(record["ended_at"]),
                    record.get("added") or {})
              for record in records
              if not any((step.get("detail") or {}).get(FAILED) for step in record.get("steps", []))]
    return sorted(served, key=lambda night: night.ended)


def last_good_night(nights, source):
    """The last night up to which nothing of the source can have been missed. After a failure that is the one before it,
    until the source is read again: a night that left the source out does not make up for it."""
    point, failing = None, False
    for night in nights:
        if source in night.sources:
            failing = night.failed(source)
        if not failing:
            point = night
    return point


def held_since(copy):
    return datetime.fromisoformat(copy["retrieved_at"])


def last_change(copies, words):
    """The place of the newest copy whose words differ from the one before it; the first copy if none does."""
    texts = [words(copy) for copy in copies] if len(copies) > 1 else []
    return max((n for n in range(1, len(texts)) if texts[n] != texts[n - 1]), default=0)


def classify(copies, changed, published_on, nights):
    """The class of a document whose last change is copies[changed], as the night that first served it saw it."""
    before = [night for night in nights if night.ended < held_since(copies[changed])]
    # A change to a document nobody had been shown yet revises nothing for the reader.
    if changed and (not before or held_since(copies[0]) <= before[-1].ended):
        return "revised"
    point = last_good_night(before, copies[0]["source"])
    if point and published_on >= point.started.astimezone(timezone.utc).date().isoformat():
        return "new"
    return "collected_late"


def is_tonights(copy, nights, served):
    """Whether no earlier night showed this copy. A file keeps the time of its download, so one that its source's failed
    night could not prepare looks older than it is; the served index (its snapshots) lacks it. Nights that left the
    source out change nothing: what counts is the last night that tried to read it."""
    if not nights:
        return False
    tried = [night for night in nights if copy["source"] in night.sources]
    failing = bool(tried) and tried[-1].failed(copy["source"])
    return held_since(copy) > nights[-1].ended or failing and copy["id"] not in served


def saved(db, copy):
    return json.loads(db.execute("SELECT document_json FROM snapshots WHERE id = ?", (copy["id"],)).fetchone()[0])


def words(doc):
    """What a reader reads. Not the content hash: it also covers links and pictures, whose addresses change with no
    word revised."""
    return [doc.get(part) for part in ("title", "paragraphs", "tables")]


def newest_date(db, copies):
    """The publisher's date of the newest copy that has one: a file replaced at its address can come without."""
    for copy in reversed(copies):
        if day := publisher_date(dict(copy) if copy["published_on"] else saved(db, copy)):
            return day
    return None


def listed_publishers(registry):
    """The publishers whose documents can be in the list: official, in the public index and with dates of their own."""
    return (public_publishers(registry) & official_publishers(registry)) - UNLISTED


def listable(db, day, registry):
    """(source, document, its copies oldest first, the publisher's date) of every document of an open archive that the
    list may hold on `day`. Each copy is a dict with the publisher's name and the title as shown."""
    db.row_factory = sqlite3.Row
    names = {entry["id"]: entry["publisher"] for entry in sources(registry)}
    allowed = listed_publishers(registry)
    documents = {}
    for row in db.execute(COPIES):
        if row["source"] in allowed and not is_superseded(row["source"], row["url"]):
            documents.setdefault((row["source"], row["document"]), []).append(
                {**row, "publisher": names[row["source"]], "shown_title": readable_title(row["source"], row["title"] or "")})
    for (source, document), copies in documents.items():
        latest = copies[-1]
        if not latest["title"] or not public_link(latest["url"]):
            continue
        published = newest_date(db, copies)
        if published and published <= day.isoformat():
            yield source, document, copies, published


def labelled(db, item, copy):
    # A publisher read by title alone needs no look at its document, and an outlook's workbook is a large one.
    text = news_labels.opening_words(saved(db, copy)) if item["source_id"] in news_labels.OPENS_WITH_THE_NEWS else ""
    return {**item, **news_labels.labels(item["source_id"], item["title"], text)}


def topics_of(item):
    """An item's topics, each with its kind: energy topics (news_labels) and Economy topics (economy_news) can share a
    name, so they are counted apart."""
    return [*(("energy", topic) for topic in item.get("topics", ())),
            *(("economy", topic) for topic in item.get("economy_topics", ()))]


def newest_of_each(items, besides_eia):
    """The newest few of all and of each topic shown, from items that come newest first. EIA's are left out of the
    published file while a series is off (scripts/deploy/permitted.py), so the same is picked among the other
    publishers' alone. Stops early, so items given lazily are labelled no further than needed."""
    shown = [*(("energy", topic) for topic in news_labels.TOPICS if news_labels.SHOW_LABELS),
             *(("economy", topic) for topic in economy_news.TOPICS if economy_news.SHOW_ECONOMY_TOPICS)]
    left = {(among, topic): RECENT for among in ("all", "besides EIA") for topic in (None, *shown)}
    for item in items:
        among = ("all", "besides EIA") if item["source_id"] in besides_eia else ("all",)
        places = [place for place in product(among, (None, *topics_of(item))) if left.get(place)]
        for place in places:
            left[place] -= 1
        if places:
            yield item
        if not any(left.values()):
            return


def news_items(db, shown, served, records, day, registry):
    """The list for the night of `day`, from an open archive. `shown` are the snapshots the new public index holds,
    `served` those of the index served until now, and `records` those of the earlier nights that served theirs."""
    nights = good_nights(records)
    tonight, others = [], []
    for source, _, copies, published in listable(db, day, registry):
        latest = copies[-1]
        if latest["id"] not in shown:
            continue
        changed = last_change(copies, lambda copy: words(saved(db, copy)))
        kind = classify(copies, changed, published, nights)
        item = {"source_id": source, "publisher": latest["publisher"], "title": latest["shown_title"],
                "url": latest["url"], "published_on": published, "class": kind,
                "collected_on": held_since(copies[changed]).astimezone(timezone.utc).date().isoformat()}
        if economy_news.SHOW_ECONOMY_TOPICS:
            item["economy_topics"] = economy_topics(db, item, latest)
        is_news = kind != "collected_late" and is_tonights(copies[changed], nights, served)
        (tonight if is_news else others).append((item, latest))
    for items in (tonight, others):
        items.sort(key=lambda pair: (pair[0]["publisher"], pair[0]["title"], pair[0]["url"]))
        items.sort(key=lambda pair: pair[0]["published_on"], reverse=True)

    def as_listed(pairs):
        for item, copy in pairs:
            yield labelled(db, item, copy) if news_labels.SHOW_LABELS else item

    flags = {**({"labels": True} if news_labels.SHOW_LABELS else {}),
             **({"economy_topics": True} if economy_news.SHOW_ECONOMY_TOPICS else {})}
    if not flags:
        return {"new": [item for item, _ in tonight], "recent": [item for item, _ in others[:RECENT]]}
    return {**flags, "new": list(as_listed(tonight)),
            "recent": list(newest_of_each(as_listed(others), publishers_besides_eia(registry)))}


def economy_topics(db, item, copy):
    # A publisher read by title alone needs no look at its document, and an outlook's workbook is a large one.
    opens = item["source_id"] in economy_news.OPENS_WITH_THE_NEWS
    return economy_news.topics(item["title"], economy_news.opening_words(saved(db, copy)) if opens else "")


def snapshots(catalog):
    return {snapshot for snapshot, in catalog.execute("SELECT snapshot_id FROM releases")}


def write_news(index, archive, folder, records, day, registry, *, served, built_at):
    """Write the list and return how many items are tonight's. `served` is the corpus served until now, or None."""
    with open_catalog(index.keywords) as (_, catalog):
        shown = snapshots(catalog)
    before = set()
    if served:
        with closing(open_corpus(served)) as db:
            before = snapshots(db)
    with closing(open_corpus(archive)) as db:
        data = news_items(db, shown, before, records, day, registry)
    (folder / NEWS).write_text(dump({"format": "news/1", "built_at": built_at, **data}), encoding="utf-8")
    return len(data["new"])
