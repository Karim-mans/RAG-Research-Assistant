"""What is new tonight: the list a briefing could be about, with the figures it may state. Plain rules, no model.

The list holds, since the last briefing's cutoff:

    documents        newly published or revised documents of official publishers and of the outlets a briefing may
                     draw on (outlets.py), classed as the news list classes them (scripts/daily/news.py), each with
                     how the listed copy opens (prose.py, outlets.py); a document collected late is left out, and so
                     is an outlet's report of a release an earlier briefing listed
    figures          new daily and weekly values from EIA's data API, as checked figures with their day, unit, version
                     and request, and the moves code works out from them (a day's and a week's)
    outlook_changes  the Latest changes cards of an outlook edition the last briefing did not have, each with the two
                     checked cells of its largest month and its yearly change worked out by code

The last briefing is the newest one whose night served its index: a briefing made on a night that failed later was
never shown, so what it listed is listed again. With no briefing yet, the list starts at the last good night, as the
news list does; with no good night either, nothing can be new.

A switched-off series (scripts/sources/permissions.py) is never on the list: its figures are left out, and so is all of
EIA's text while any of EIA's series may not be quoted or given to a model. Only those publishers' documents,
EIA's data API and the outlook's own tables are read, so outlet headlines (scripts/headlines) and news-attention
figures (scripts/news_attention) cannot reach the list.

Everything left out that arrived since the cutoff is recorded with the rule that left it out, and every entry carries
an id that later steps keep: `snapshot-N` for a document copy, `observed-SERIES-DAY-vN` for a value's version,
`change-SERIES-FROM-vN-TO-vN` for a move, `outlook-SERIES-YEAR-FROM-TO` for an outlook change and `outlook-cell-...` for
its cells.
"""

from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import sqlite3

from scripts.daily import news
from scripts.daily.documents import public_link
from scripts.forecasts.investigation import Change, NotInvestigable, prepare
from scripts.forecasts.series import SERIES
from scripts.ingestion.collectors.eia_api import FEEDS, LOOKBACK
from scripts.rag_assistant.research_agent.utils.figures import ComputedFigure, ObservedFigure
from scripts.sources.cpi import is_superseded
from scripts.sources.registry import (briefing_outlets, briefing_publishers, official_publishers, public_publishers,
                                      sources)
from scripts.sources.steo import readable_title

from . import outlets, prose

FORMAT = "briefing-night/1"
VERSIONS = """SELECT observed_on, value, request, first_seen FROM observation_versions
              WHERE series_id = ? AND frequency = ? ORDER BY observed_on, first_seen"""
YEARLY = {"mean": "average", "sum": "total", "december": "December level"}
# A move starts from the value before (a day's or a week's), and for a daily series also from the value a week before,
# or the one before that if the market was shut. One further back than WEEK_AT_MOST would span a gap in the values.
WEEK, WEEK_AT_MOST = timedelta(days=7), timedelta(days=14)


def since_when(previous, nights):
    """The moment after which something counts as new: the last briefing's cutoff, else the last good night's end."""
    if previous:
        return datetime.fromisoformat(previous["cutoff"])
    return nights[-1].ended if nights else None


# A briefing that ended in one of these states made no briefing (scripts/briefing/night.py; "started" is a night killed
# while drafting). Any other state made one, even when the step reports problems.
NO_BRIEFING = {"failed", "capped", "started"}


def briefing_failed(record):
    """Whether a served night's briefing step failed without making a briefing: an error, and either no briefing state
    (the list or the step itself failed) or a state that made none. A step partial for a failed question, a publish
    problem or a skipped file still briefed its stories."""
    for step in record.get("steps", []):
        if step.get("step") == "briefing" and step.get("error"):
            made = ((step.get("detail") or {}).get("briefing") or {}).get("state")
            return made is None or made in NO_BRIEFING
    return False


def briefed_nights(records):
    """The nights whose index was served and whose briefing step did not fail, oldest first. The briefing keeps its own
    recovery: a night whose news list failed (news.FAILED) still briefed its stories, and one whose briefing failed
    leaves them to the next night, whatever its news list did."""
    briefed = [news.Night(datetime.fromisoformat(record["started_at"]), datetime.fromisoformat(record["ended_at"]),
                          record.get("added") or {})
               for record in records if not briefing_failed(record)]
    return sorted(briefed, key=lambda night: night.ended)


def may_use(perms, series_id):
    """Whether a series may be stated by a briefing: given to the model and quoted, by the off switch's own rule."""
    return perms.may("model", series_id) and perms.may("quote", series_id)


def refused(perms, series_id):
    return "switched_off" if series_id in perms.off else "not_permitted"


# Documents


def document_rule(row, shown, allowed, eligible, withheld):
    """The rule that leaves a document's newest copy out before its text is read, or None."""
    source = row["source"]
    if source not in allowed:
        return "not_public"
    if source not in eligible:
        return "not_eligible"
    if is_superseded(source, row["url"]):
        return "superseded"
    if row["id"] not in shown:
        return "not_in_public_index"
    if not row["title"] or not public_link(row["url"]):
        return "no_title_or_link"
    if source in withheld:
        return "switched_off"
    return None


def documents(db, shown, served, nights, since, day, registry, withheld, listed_before):
    """(listed, left out) among the documents whose newest copy arrived since `since`. `listed_before` are the
    snapshots on the lists of earlier briefings."""
    db.row_factory = sqlite3.Row
    names = {entry["id"]: entry["publisher"] for entry in sources(registry)}
    allowed, eligible, journalism = public_publishers(registry), briefing_publishers(registry), briefing_outlets(registry)

    def arrived(copy):
        return news.held_since(copy) > since or news.is_tonights(copy, nights, served)

    groups = {}
    for row in db.execute(news.COPIES):
        groups.setdefault((row["source"], row["document"]), []).append(row)
    listed, left = [], []
    for (source, _), copies in groups.items():
        latest = copies[-1]
        if not arrived(latest):
            continue
        item = {"id": f"snapshot-{latest['id']}", "kind": "document", "snapshot_id": latest["id"], "source_id": source,
                "publisher": names.get(source, source),
                "title": readable_title(source, latest["title"]) if latest["title"] else None, "url": latest["url"]}
        rule = document_rule(latest, shown, allowed, eligible, withheld)
        if rule is None:
            item["published_on"] = published = news.newest_date(db, copies)
            changed = news.last_change(copies, lambda copy: news.words(news.saved(db, copy)))
            item["collected_at"] = news.held_since(copies[changed]).isoformat()
            if not published:
                rule = "no_publisher_date"
            elif published > day.isoformat():
                rule = "published_after_tonight"
            elif not arrived(copies[changed]):
                rule = "unchanged"  # only a copy with the same words arrived
            else:
                item["class"] = news.classify(copies, changed, published, nights)
                if item["class"] == "collected_late":
                    rule = "collected_late"
        if rule:
            left.append({**item, "rule": rule})
        else:
            listed.append(item)
    listed, repeated = with_outlets(db, listed, groups, journalism, eligible - journalism, listed_before)
    listed = with_openings(db, listed, official_publishers(registry))
    listed.sort(key=lambda item: (item["published_on"], item["id"]), reverse=True)
    return listed, left + repeated


def with_outlets(db, listed, groups, journalism, official, listed_before):
    """(listed, left out) once each outlet's document says what kind it is, how it opens and which listed official
    document it reports on, or a roundup's stories `tells`. What reports a release that an earlier briefing listed is
    left out, since that release was the news: a report whole, a roundup without that story. A release on no list,
    tonight's or an earlier briefing's, stands for nothing: its report may be the only word of it."""
    dates = [date.fromisoformat(item["published_on"]) for item in listed if item["source_id"] in journalism]
    if not dates:
        return listed, []
    tonight = {item["id"]: item for item in listed if item["source_id"] in official}
    first = (min(dates) - outlets.REPORTED_WITHIN).isoformat()
    releases = [{"id": f"snapshot-{copies[-1]['id']}", "url": copies[-1]["url"],
                 "title": readable_title(source, copies[-1]["title"] or ""), "published_on": copies[-1]["published_on"]}
                for (source, _), copies in groups.items()
                if source in official and (copies[-1]["published_on"] or "") >= first
                and (f"snapshot-{copies[-1]['id']}" in tonight or any(copy["id"] in listed_before for copy in copies))]
    kept, repeated = [], []
    for item in listed:
        if item["source_id"] not in journalism:
            kept.append(item)
            continue
        doc = news.saved(db, {"id": item["snapshot_id"]})
        kind = outlets.reporting(item["source_id"], item["url"], doc, item["publisher"])
        item |= {"reporting": kind, "opening": outlets.opening(doc, kind)}
        if kind == outlets.ROUNDUP:
            told = [(story, release) for story in outlets.stories(doc)
                    if (release := outlets.official_match(story["headline"], [story], item["published_on"], releases,
                                                          story=True))]
            before = [story["text"] for story, release in told if release["id"] not in tonight]
            item["tells"] = [{"release": release["id"], "text": story["text"]} for story, release in told
                             if release["id"] in tonight]
            if before:
                item |= {"opening": outlets.opening(doc, kind, before), "told_before": before}
                if not item["opening"]:
                    repeated.append({**item, "rule": "official_release_listed_before"})
                    continue
            kept.append(item)
            continue
        release = outlets.official_match(item["title"], doc.get("links"), item["published_on"], releases)
        if release and release["id"] not in tonight:
            repeated.append({**item, "rule": "official_release_listed_before"})
            continue
        if release:
            item["reports_on"] = release["id"]
        kept.append(item)
    return kept, repeated


def with_openings(db, listed, official):
    """The list once each official document says how it opens (prose.py), read from the very copy listed. One with no
    prose, such as a workbook, says nothing."""
    for item in listed:
        if item["source_id"] in official and (opening := prose.opening(news.saved(db, {"id": item["snapshot_id"]}))):
            item["opening"] = opening
    return listed


# Daily and weekly values


def versions(db, feed, cutoff):
    """Each day's versions up to the cutoff, oldest first, as (id, ObservedFigure, the value it replaced)."""
    by_day = {}
    for day, value, request, seen in db.execute(VERSIONS, (feed.series_id, feed.frequency)):
        if datetime.fromisoformat(seen) > cutoff:
            continue
        earlier = by_day.setdefault(day, [])
        figure = ObservedFigure(series_id=feed.api_series, name=feed.api_series, unit=feed.units,
                                frequency=feed.frequency, day=day, value=value, version=len(earlier) + 1,
                                first_seen=seen, request=request)
        earlier.append((f"observed-{feed.api_series}-{day}-v{figure.version}", figure,
                        earlier[-1][1].value if earlier else None))
    return by_day


def move(feed, label, earlier, later):
    """The change from one value to another, worked out by code."""
    (from_id, old, _), (to_id, new, _) = earlier, later
    figure = ComputedFigure(name=f"Change in {label}", unit=feed.units,
                            value=float(Decimal(str(new.value)) - Decimal(str(old.value))),
                            earlier=old.day, later=new.day, earlier_value=old.value, later_value=new.value,
                            input_unit=feed.units, inputs=(from_id, to_id), source_id="eia_api",
                            known_by=max(old.first_seen, new.first_seen)[:10])
    # Both versions are in the id, so a revised value makes a move of its own.
    return f"change-{feed.api_series}-{old.day}-v{old.version}-{new.day}-v{new.version}", figure


def feed_rule(perms, feed):
    """Why a feed's values may not be stated, or None. Its daily or weekly series and the outlook series it is shown
    beside must both be allowed, as for showing it (Permissions.shows_observations)."""
    if feed.on_hold:
        return "on_hold"
    for series_id in (feed.api_series, feed.series_id):
        if not may_use(perms, series_id):
            return refused(perms, series_id)
    return None


def entry(key, figure, *, new, **more):
    return {"id": key, "type": "computed" if isinstance(figure, ComputedFigure) else "observed", "new": new,
            **asdict(figure), **more}


def observed(db, since, cutoff, day, perms):
    """(figures, left out): each value version first seen since `since`, and the moves to the newest of them from the
    value before it and, for a daily series, from the value a week before. A value a move starts from is among the
    figures too, marked as not new."""
    figures, left = [], []
    for feed in FEEDS:
        by_day = versions(db, feed, cutoff)
        arrived = [version for each in by_day.values() for version in each
                   if datetime.fromisoformat(version[1].first_seen) > since]
        # The collector reads again only LOOKBACK before its last day, so a value for an older day arrives only with a
        # first collection or a backfill: collected late, as a document would be.
        oldest = (day - LOOKBACK).isoformat()
        rule = feed_rule(perms, feed)
        left += [{"id": key, "kind": "observed", "series_id": feed.api_series, "day": figure.day,
                  "rule": rule or "collected_late"}
                 for key, figure, _ in arrived if rule or figure.day < oldest]
        new = [] if rule else [version for version in arrived if version[1].day >= oldest]
        if not new:
            continue
        label = perms.terms[feed.api_series].label
        named = {when: [(key, replace(figure, name=label), old) for key, figure, old in each]
                 for when, each in by_day.items()}
        current = {when: each[-1] for when, each in named.items()}
        shown = {key: entry(key, replace(figure, name=label), new=True, replaces=old) for key, figure, old in new}
        newest = current[max(figure.day for _, figure, _ in new)]
        to = date.fromisoformat(newest[1].day)
        before = sorted(each for each in current if (to - WEEK_AT_MOST).isoformat() <= each < newest[1].day)
        starts = before[-1:]
        if feed.frequency == "daily":
            starts += [each for each in before if each <= (to - WEEK).isoformat()][-1:]
        for start in dict.fromkeys(starts):
            key, figure, old = current[start]
            shown.setdefault(key, entry(key, figure, new=False, replaces=old))
            key, figure = move(feed, label, current[start], newest)
            shown[key] = entry(key, figure, new=True)
        figures += shown.values()
    return figures, left


# Outlook changes


def outlook_changes(db, cards_path, previous, perms):
    """(changes, figures, left out, newest edition) from the staged cards of an outlook edition the last briefing did
    not have. Before a briefing has seen any edition, one is new on the night it was first served (the card's own
    flag). Without cards the last briefing's edition is kept, so the next night still knows what was briefed."""
    seen = previous and previous.get("newest_edition")
    if not cards_path or not cards_path.is_file():
        return [], [], [], seen
    payload = json.loads(cards_path.read_text(encoding="utf-8"))
    changes, figures, left = [], [], []
    tracked = {series.code: series for series in SERIES}
    for card in payload["cards"]:
        is_new = card["to_edition"] != seen if seen else card["new_today"]
        if not is_new:
            continue
        series = card["series_id"]
        key = f"outlook-{series}-{card['year']}-{card['from_edition']}-{card['to_edition']}"
        item = {"id": key, "kind": "outlook_change", "series_id": series, "year": card["year"],
                "from_edition": card["from_edition"], "to_edition": card["to_edition"],
                "released_on": card["released_on"]}
        if series not in tracked or not may_use(perms, series):
            # Left out without its headline, which states the series' figures.
            left.append({**item, "rule": refused(perms, series)})
            continue
        item["headline"] = card["headline"]
        found = yearly_figures(card, key, tracked[series])
        found += cell_figures(db, card)
        item["figures"] = [figure["id"] for figure in found]
        changes.append(item)
        figures += found
    return changes, figures, left, payload["newest_edition"]


def yearly_figures(card, key, series):
    """The year's change as the card worked it out from the Explorer files, in the series' unit and in percent."""
    name = f"Change in {series.label}, {card['year']} {YEARLY[card['yearly_rule']]}"
    common = {"earlier": f"STEO {card['from_edition']} edition", "later": f"STEO {card['to_edition']} edition",
              "earlier_value": card["from_value"], "later_value": card["to_value"], "input_unit": series.unit,
              "inputs": (), "source_id": "eia_steo", "known_by": card["released_on"]}
    return [entry(f"{key}-{suffix}", ComputedFigure(name=name, unit=unit, value=value, **common), new=True)
            for suffix, value, unit in (("change", card["total"], series.unit), ("percent", card["percent"], "%"))]


def cell_figures(db, card):
    """The two checked cells of the card's largest month, read as an investigation reads them; none if the archive no
    longer holds that change."""
    if not card.get("investigation"):
        return []
    change = Change(**{k: card["investigation"][k]
                       for k in ("series_id", "target_period", "kind", "from_edition", "to_edition")})
    try:
        cells = prepare(db, change).figures
    except NotInvestigable:
        return []
    return [{"id": f"outlook-cell-{f.series_id}-{f.edition}-{f.target_period}", "type": "outlook_cell", "new": True,
             **asdict(f)} for f in cells]


# The whole list


def what_is_new(db, *, shown, served, records, previous, listed_before, day, cutoff, registry, perms, cards=None):
    """The night's list as saved, from an open archive. `shown` are the snapshots of the new public index, `served`
    those of the index served until now, `records` the earlier nights that served theirs, `previous` the last
    briefing's own record (or None), `listed_before` the snapshots earlier briefings listed and `cards` the staged
    Latest changes cards."""
    nights = briefed_nights(records)
    since = since_when(previous, nights)
    listed, left, figures = [], [], []
    if since is not None:
        listed, left = documents(db, shown, served, nights, since, day, registry, perms.withheld_publishers(),
                                 listed_before)
        figures, left_figures = observed(db, since, cutoff, day, perms)
        left += left_figures
    # With no good night yet nothing can be new, an outlook included; its edition is still noted for the next night.
    changes, outlook, left_outlook, newest = outlook_changes(db, cards, previous, perms)
    if since is None:
        changes, outlook, left_outlook = [], [], []
    return with_state({
            "format": FORMAT, "day": day.isoformat(), "cutoff": cutoff.isoformat(),
            "since": since and since.isoformat(), "newest_edition": newest, "state": None,
            "documents": listed, "figures": figures + outlook, "outlook_changes": changes,
            "left_out": left + left_outlook})


def with_state(listing):
    """The list with its state: quiet when nothing on it is new."""
    new = listing["documents"] or listing["outlook_changes"] or any(figure["new"] for figure in listing["figures"])
    return {**listing, "state": "listed" if new else "quiet"}
