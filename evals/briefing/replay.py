"""A test day's list, in the night's format (scripts/briefing/what_is_new.py), as the nightly run would have had it at
the day's cutoff. Plain rules, no model.

`what_is_new` lists what arrived since the last briefing, from the nights' own records, so it cannot replay a past day.
This lists instead, for the run's sources:

    documents  every document its publisher dated on the day, as the copy available by the end of the day
               (scripts/ingestion/availability.py: document_at)
    figures    each daily or weekly value of the week up to the day whose version was first seen on the day
               (observations_at); one first seen on an earlier day was news then, not now

A day runs from midnight to midnight UTC, so the cutoff is the day's last second and searches stop at the day itself.

A document is named as the nightly list names it: its publisher's name, a readable title, how it opens
(what_is_new.with_openings, from the copy offered), and for an outlet's report what kind it is and which release of the
day it reports on, or a roundup's stories `tells` (what_is_new.with_outlets), so the picking call sees of it what it
would on a real night. A list longer than picking's share of the cap can pay for is shortened as a real night's is
(carried.shortened): official openings first, then stories, with the rule `list_too_long`.

Every offered entry carries its availability level (confirmed or estimated) in `levels`, by its list id. The level is
kept beside the entry and not in it, because a figure entry is read back into a checked figure field by field
(picking.figure_of). Unknown material is never offered: it is left out with the rule `availability_unknown`, as is a
document of a publisher that is not a source of the run, an earlier ONS edition, or a document with no searchable
passages. Unknown counts what the publisher says in its own words, as the searches do (copies.dated_copies): an article
edited on a day it does not give is not offered on its own day. `limitations` names what the replay cannot build, so a
miss it causes is a coverage gap.

A bulletin corrected after the day is offered as the edition readers had on the day: when document_at finds that the
current copy changed later (a correction notice dated after the day) and the replaced edition, which the ONS keeps at
/previous/vN and the archive saves as a document of its own, was available, that edition is offered under the
bulletin's own document id. The replaced edition's own document is then left out as superseded: its text is already
on the list, or it was not the edition of the day. A copy document_at names but the archive cannot find is left out
(`copy_missing`) instead of stopping the replay.

The night's research must read what readers had on the day, whatever the date of the document. `later_copies` are the
searchable copies dated by the day that nobody had then, which every search leaves out (copies.py), and `stand_ins`
pair such a copy, or another copy of an offered document, with the one readers had, which is searched instead.
"""

from contextlib import closing
from datetime import timedelta
import json
import sqlite3

from scripts.briefing.carried import shortened
from scripts.briefing.what_is_new import entry, with_openings, with_outlets
from scripts.indexing.summaries import current_summaries
from scripts.ingestion.collectors.eia_api import FEEDS
from scripts.ingestion.availability import (CONFIRMED, ESTIMATED, UNKNOWN, document_at, document_copies,
                                            observations_at, superseded_editions)
from scripts.rag_assistant.research_agent.utils.figures import ObservedFigure
from scripts.sources.cpi import is_superseded
from scripts.sources.registry import briefing_outlets, briefing_publishers, official_publishers, sources as registered
from scripts.sources.steo import readable_title

from .copies import dated_copies, days_copy, later_copies

FORMAT = "briefing-night/1"
VALUES_OF = timedelta(days=7)  # a value of the week up to the day is still news on the day
# Rules that leave a kind of document out of every list, whoever collects it: a miss they cause is a coverage gap.
KIND_RULES = {"superseded": "an earlier edition of a corrected ONS bulletin"}
LIMITATIONS = {
    "outlook_changes": "the replay builds no outlook changes (the Latest changes cards exist only for the nights "
                       "they were staged), so an outlook change is never on a replayed list",
    "moves": "the replay lists values but not the day's and week's moves the nightly list works out from them",
    "list_rules": "the nightly list's own rules on official publishers and on documents collected late are not "
                  "applied: every document a run source dated on the day is offered, an outlet's report of a release "
                  "of an earlier day included, which a real night leaves out once a briefing has listed the release",
    "later_copies": "a document changed after the day is searched as readers had it when the archive kept that copy; "
                    "when it did not, no search of the day finds the document at all",
    "value_labels": "values come from the nightly run's own feeds (those on hold left out) and are named by their API "
                    "series with the feed's unit; the off switch's labels and permissions are not applied",
}


# A figure kind the replay never builds, and the limitation that says so.
UNBUILT_KINDS = {"move": "moves", "outlook_change": "outlook_changes"}


def feed_named(series):
    """The nightly feed of an EIA series, named as the list names it (its API series) or as the archive does; None
    for a series no feed collects."""
    return next((feed for feed in FEEDS if series in (feed.api_series, feed.series_id)), None)


def value_seen(db, feed, observed_on, day):
    """Whether a version of the feed's value for `observed_on` was seen by the end of `day`."""
    return any(value["date"] == observed_on and value["availability"] != UNKNOWN
               for value in observations_at(db, feed.series_id, day))


def cutoff_of(day):
    return f"{day.isoformat()}T23:59:59+00:00"


def replay_list(db, corpus, day, sources, *, version):
    """The list of `day` for a run that collects `sources` (eia_api for the values), from an open archive and the path
    of the passage corpus."""
    searchable = searchable_snapshots(corpus)
    documents, figures, left, levels = [], [], [], {}
    with closing(dated_copies(db)) as dated:
        for item, level, rule in day_documents(db, dated, day, sources, searchable):
            if rule:
                left.append({**item, "rule": rule})
            else:
                documents.append(item)
                levels[item["id"]] = level
        later = later_copies(dated, corpus, day)
        replaced = stand_ins(dated, documents, later, searchable, day)
    documents = as_the_night_lists(db, documents)
    if "eia_api" in sources:
        for item, level in day_values(db, day):
            if level == UNKNOWN:
                left.append({"id": item["id"], "kind": "observed", "series_id": item["series_id"],
                             "day": item["day"], "rule": "availability_unknown"})
            else:
                figures.append(item)
                levels[item["id"]] = level
    return shortened({"format": FORMAT, "version": version, "publishing": "off", "day": day.isoformat(),
                      "stand_ins": replaced, "later_copies": later,
                      "cutoff": cutoff_of(day), "since": f"{day.isoformat()}T00:00:00+00:00", "newest_edition": None,
                      "state": "listed" if documents or figures else "quiet", "documents": documents,
                      "figures": figures, "outlook_changes": [], "left_out": left, "levels": levels,
                      "sources": sorted(sources), "limitations": LIMITATIONS}, current_summaries(db))


def as_the_night_lists(db, documents):
    """The day's documents with what the nightly list says of an outlet's (what_is_new.with_outlets) and how an
    official one opens (with_openings), newest id first as there. Only releases of the day can be tied to: no earlier
    briefing exists here to have listed one."""
    journalism = briefing_outlets()
    groups = {(item["source_id"], item["document_id"]): [{"id": item["snapshot_id"], "url": item["url"],
                                                          "title": item["title"], "published_on": item["published_on"]}]
              for item in documents}
    listed, _ = with_outlets(db, documents, groups, journalism, briefing_publishers() - journalism, frozenset())
    listed = with_openings(db, listed, official_publishers())
    return sorted(listed, key=lambda item: (item["published_on"], item["id"]), reverse=True)


def copies_of(db, document_id):
    """Every saved copy of a document and the first copy of each edition a corrected bulletin replaced."""
    return [*document_copies(db, document_id), *superseded_editions(db, document_id)]


def stand_ins(dated, documents, later, searchable, day):
    """[replaced, offered] snapshot pairs: every other searchable copy of an offered document, and of the editions a
    corrected bulletin replaced, with the copy offered; and every later copy of an older document with the one readers
    had on the day. The search reads the second wherever it would have found the first (SearchFilters.stand_ins), so a
    search for an edition's month still finds the edition of the day. Only a searchable copy stands in."""
    pairs = {}
    for item in documents:
        if item["snapshot_id"] in searchable:
            pairs |= {copy["id"]: item["snapshot_id"] for copy in copies_of(dated, item["document_id"])
                      if copy["id"] != item["snapshot_id"] and copy["id"] in searchable}
    for snapshot in later:
        if snapshot not in pairs and (had := days_copy(dated, snapshot, day)) in searchable and had not in later:
            pairs[snapshot] = had
    return [list(pair) for pair in pairs.items()]


def unlevelled(listing):
    """The ids of offered entries without a confirmed or estimated level. A run with any of them fails."""
    levels = listing.get("levels") or {}
    return [item["id"] for part in ("documents", "figures", "outlook_changes") for item in listing.get(part, [])
            if levels.get(item["id"]) not in (CONFIRMED, ESTIMATED)]


def searchable_snapshots(corpus):
    with closing(sqlite3.connect(f"file:{corpus}?mode=ro", uri=True)) as db:
        return {snapshot for snapshot, in db.execute("SELECT DISTINCT snapshot_id FROM passages")}


def day_documents(db, dated, day, sources, searchable):
    """(entry, level, rule that leaves it out or None) for each document the archive `db` dates on the day. `dated`
    says which copy was available (copies.dated_copies)."""
    names = {each["id"]: each["publisher"] for each in registered()}
    found = db.execute("SELECT DISTINCT document_id, source_id FROM document_metadata WHERE published_on = ? "
                       "ORDER BY document_id", (day.isoformat(),)).fetchall()
    for document_id, source in found:
        available = document_at(dated, document_id, day)
        if available is None:
            continue
        snapshot = available["snapshot_id"]
        # The copy may be an edition the bulletin replaced later (document_at offers those too).
        copy = next((copy for copy in copies_of(dated, document_id) if copy["id"] == snapshot), None)
        if copy is None:
            yield {"id": f"snapshot-{snapshot}", "kind": "document", "snapshot_id": snapshot, "source_id": source,
                   "document_id": document_id, "publisher": names.get(source, source), "title": None, "url": None,
                   "published_on": day.isoformat(), "collected_at": None, "class": None}, available["availability"], \
                "copy_missing"
            continue
        doc = json.loads(db.execute("SELECT document_json FROM snapshots WHERE id = ?", (snapshot,)).fetchone()[0])
        item = {"id": f"snapshot-{snapshot}", "kind": "document", "snapshot_id": snapshot, "source_id": source,
                "document_id": document_id, "publisher": names.get(source, source),
                "title": readable_title(source, doc["title"]) if doc.get("title") else None, "url": doc.get("url"),
                "published_on": doc.get("published_on") or day.isoformat(), "collected_at": copy["retrieved_at"],
                "class": "revised" if copy["changed"] else "new"}
        level = available["availability"]
        # Superseded by the document's own newest address, not the offered copy's: a replaced edition offered under
        # the bulletin's id keeps its /previous/vN address, which would leave the bulletin itself out.
        own_url, = db.execute("SELECT canonical_url FROM document_metadata WHERE document_id = ? ORDER BY snapshot_id "
                              "DESC LIMIT 1", (document_id,)).fetchone()
        rule = ("not_a_run_source" if source not in sources
                else "superseded" if is_superseded(source, own_url or "")
                else "availability_unknown" if level == UNKNOWN
                else "not_in_passages" if snapshot not in searchable else None)
        yield item, level, rule


def day_values(db, day):
    """(figure entry, level) for each value of the week up to the day that is new on the day: its version first seen
    that day (confirmed), or not known to have been seen by then (unknown, so left out). Only the feeds the nightly
    run collects, named as its list names them (what_is_new.observed)."""
    for feed in FEEDS:
        if feed.on_hold:
            continue
        for value in observations_at(db, feed.series_id, day):
            seen_on = value["first_seen"][:10]
            if value["date"] <= (day - VALUES_OF).isoformat() or (value["availability"] != UNKNOWN and
                                                                   seen_on < day.isoformat()):
                continue
            number, = db.execute("SELECT count(*) FROM observation_versions WHERE series_id = ? AND frequency = ? "
                                 "AND observed_on = ? AND first_seen <= ?",
                                 (feed.series_id, value["frequency"], value["date"], value["first_seen"])).fetchone()
            figure = ObservedFigure(series_id=feed.api_series, name=feed.api_series, unit=feed.units,
                                    frequency=value["frequency"],
                                    day=value["date"], value=value["value"], version=number,
                                    first_seen=value["first_seen"], request=value["request"])
            yield entry(f"observed-{feed.api_series}-{value['date']}-v{number}", figure, new=True, replaces=None), \
                value["availability"]
