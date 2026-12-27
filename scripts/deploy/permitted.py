"""A publication's files without the series that may not be shown (scripts/sources/permissions.py).

The files in a bundle hold every series, so that switching one on again restores it. This is applied to each publication,
whichever bundle it comes from. A file with nothing to leave out keeps its bytes. `series.json` is added: what the pages
say about each series, its credit or that it is not shown.
"""

from datetime import date
import json

from scripts.dated_events import events_file
from scripts.dated_events.review import read_reviewed
from scripts.forecasters import file_format as forecasters_format
from scripts.forecasts import SERIES
from scripts.forecasts.cards import one_per_place
from scripts.forecasts.file_format import OBSERVATION_FILES, dump, problems_in_observations, shape_problems
from scripts.sources.permissions import permissions
from scripts.sources.publishers import PUBLISHERS

NOTICES = "series.json"
INFLATION = "inflation.json"
RATES = "rates.json"
FORECASTERS = forecasters_format.FILE
ECONOMY = (INFLATION, RATES)  # the Economy pages' files, one part per country
# The US part's PCE blocks: all items (DPCERG) and excluding food and energy (DPCCRG).
PCE_BLOCKS = ("pce", "pce_core")
# The files that list what publishers put out: the field that names an item's source, and the lists.
LISTS = {"documents.json": ("id", ("publishers",)), "news.json": ("source_id", ("new", "recent"))}
# What a published event must hold exactly as Karim approved it (scripts/dated_events/reviewed.json).
EVENT_FIELDS = ("day", "year_stated", "commodities", "label", "importance", "quote", "title", "publisher", "url",
                "published_on", "availability")
UNREADABLE = (AttributeError, IndexError, KeyError, RecursionError, TypeError, ValueError)


def permitted(files, allowed, *, approved=None):
    """The files (name to bytes) that may be published. One that cannot be read is left out: nobody can tell what it
    holds. `approved` is for tests: the events file is held against the committed reviewed.json."""
    index, economy, forecasters, observed, result = {}, {}, {}, {}, {}
    for name, raw in files.items():
        try:
            content = json.loads(raw)
            if not isinstance(content, dict):
                raise ValueError("not an object")
            if name == events_file.FILE:
                kept = _events(content, allowed, read_reviewed()["approved"] if approved is None else approved)
            else:
                kept = _kept(name, content, allowed)
            if name == "index.json":
                _notices(index := kept, allowed, {}, [])
            elif name in ECONOMY:
                _notices({}, allowed, {}, [kept])
                economy[name] = kept
            elif name == FORECASTERS:
                _notices({}, allowed, {}, [], kept)
                forecasters = kept
            elif feed := OBSERVATION_FILES.get(name):
                if problems := problems_in_observations(content, feed):
                    raise ValueError(problems[0])
                _day(content["observed_through"])  # its credit states it
                observed[feed.api_series] = content["observed_through"]
        except UNREADABLE as error:
            print(f"{name} cannot be read, so it is not published: {error!r}", flush=True)
            index = {} if name == "index.json" else index
            economy.pop(name, None)
            continue
        if kept is not None:
            result[name] = raw if kept == content else dump(kept).encode()
    if result:
        result[NOTICES] = dump(_notices(index, allowed, observed, list(economy.values()), forecasters)).encode()
    return result


def _kept(name, content, allowed):
    """What may be shown of one file, or None for nothing."""
    if name == "index.json":
        return {**content, "series": [_without_hidden_day(entry, entry["id"], allowed) for entry in content["series"]]} \
            if "series" in content else content
    if name == "cards.json":
        return _cards(content, allowed)
    if name == INFLATION:
        return _inflation(content, allowed)
    if name == RATES:
        return _rates(content, allowed)
    if name == FORECASTERS:
        return _forecasters(content, allowed)
    if name.startswith("report_"):
        return content if may_quote(allowed) else {}
    if name in LISTS:
        return _lists(content, *LISTS[name], allowed)
    if name in OBSERVATION_FILES:
        return content if allowed.shows_observations(OBSERVATION_FILES[name].series_id) else None
    code = name.removesuffix(".json")
    if code not in {series.code for series in SERIES}:
        return content
    if not allowed.may("show", code):
        return None
    if content.get("latest_observations") and not allowed.shows_observations(code):
        content = {**content, "latest_observations": []}
    return _without_hidden_day(content, code, allowed)


def _events(content, allowed, approved):
    """The dated events that may be shown: only those Karim approved, exactly as he approved them, so an event made up
    for a test or changed by hand never reaches a page; only the series shown and the publishers that are public; and
    without EIA's words while they may not be quoted, since a title can state a figure too. Raises ValueError on a file that fails its check."""
    if problems := events_file.problems_in_events(content):
        raise ValueError(problems[0])
    approved = {event["id"]: event for event in approved}
    quoting = may_quote(allowed)
    public = {name for source, name in PUBLISHERS.items() if source in allowed.public}  # an event names no source ID
    kept = []
    for event in content["events"]:
        as_approved = approved.get(event["id"])
        # A reason too must be one Karim approved: reviewed.json has none yet, so none is published.
        if as_approved is None or any(event[name] != as_approved[name] for name in EVENT_FIELDS) or \
                event["reasons"] != as_approved.get("reasons", []):
            continue
        commodities = [code for code in event["commodities"] if allowed.may("show", code)]
        if not commodities or event["publisher"] not in public:
            continue
        reasons = [reason for reason in event["reasons"] if quoting and reason["series"] in commodities]
        kept.append({**event, "commodities": commodities, "reasons": reasons,
                     **({} if quoting else {"quote": None, "title": None})})
    return events_file.events_file(kept, None if quoting else ["EIA"])


def _without_hidden_day(entry, code, allowed):
    """An index entry or series file, with no last observation's day when its observations are not shown."""
    if "updated" not in entry or allowed.shows_observations(code):
        return entry
    return {**entry, "updated": {**entry["updated"], "observed_through": None}}


def _cards(content, allowed):
    """The cards of the series shown, one for each place, and the names of the series whose cards were left out."""
    if "cards" not in content:
        return content
    kept, withheld = [], []
    for card in content["cards"]:
        series_id = card.get("series_id")
        if not allowed.may("show", series_id):
            if card in one_per_place([*kept, card]):  # else a larger move shown has its place, and nothing is missing
                withheld.append(next((s.label for s in SERIES if s.code == series_id), "another series"))
            continue
        if allowed.withheld_publishers():  # an explanation rests on EIA's text, whatever series it is about
            card = {**card, "investigation": None, "explanation_ref": None}
        if "pair" in card and not allowed.may("show", card["pair"]["series_id"]):
            card = {key: value for key, value in card.items() if key != "pair"}
        kept.append(card)
    return {**content, "cards": one_per_place(kept), **({"withheld": list(dict.fromkeys(withheld))} if withheld else {})}


def _inflation(content, allowed):
    """Each country's part with the blocks that may be shown, field by field, so that nothing else the file may come to
    hold is published."""
    parts = {"uk": _uk_part, "us": _us_part}
    return {"format": content["format"], "parts": [parts[part["country"]](part, allowed) for part in content["parts"]]}


def _uk_part(part, allowed):
    if figures := _block(part["figures"], allowed, "values"):
        figures["values"] = [_only(month, "period", "value", "released_on", "url") for month in figures["values"]]
    return {"country": "uk", "figures": figures, "forecasts": _forecasts(part["forecasts"], allowed)}


def _forecasts(held, allowed, *fields):
    """The Treasury's newest edition: each target's average, lowest and highest with the row it was read from, and how
    its past forecasts did."""
    if forecasts := _block(held, allowed, "edition", "targets", *fields):
        forecasts["targets"] = [{"period": target["period"],
                                 **{each: _only(target[each], "value", "read_from") for each in ("average", "lowest", "highest")}}
                                for target in forecasts["targets"]]
        forecasts["accuracy"] = _accuracy(held.get("accuracy"), allowed)
    return forecasts


ACCURACY = ("outcome_series", "outcome", "error_in", "lead_time", "outcomes", "few_below", "few_in", "no_average_below",
            "scored", "why_not_scored", "years_differ")
BAND = ("band", "forecasts", "target_periods", "years", "few", "missing", "missing_why")


def _accuracy(held, allowed):
    """How a series' past forecasts did: counts and averages by lead time, never the outcomes themselves. It goes with
    the series it compares with: while that may not be shown, neither may the comparison. A file from before accuracy
    was worked out has none."""
    if not held or not allowed.may("show", held["outcome_series"]):
        return None
    return {**_only(held, *ACCURACY), "outcomes": {name: str(held["outcomes"][name]) for name in ("latest", "first") if name in held["outcomes"]},
            "bands": [{**_only(band, *BAND), **{each: _only(band[each], "bias", "size") for each in ("latest", "first")}}
                      for band in held["bands"]]}


RULE = ("measures", "stated", "read_in", "outcome", "error_in", "why_not_scored")


def _rates(content, allowed):
    """The Interest rates page's file, field by field as the Inflation page's: a UK and a US part, nothing else."""
    parts = {"uk": _uk_rates, "us": _us_rates}
    for part in content["parts"]:
        if part["country"] not in parts:
            raise ValueError(f"The rates file has a part nobody vouches for: {part['country']!r}")
    return {"format": content["format"], "parts": [parts[part["country"]](part, allowed) for part in content["parts"]]}


def _uk_rates(part, allowed):
    if rate := _block(part["rate"], allowed, "read_on", "values"):
        rate["values"] = [_only(day, "day", "value", "url", "changed") for day in rate["values"]]
    if forecasts := _forecasts(part["forecasts"], allowed, "rule"):
        forecasts["rule"] = _only(forecasts["rule"], *RULE)
    return {"country": "uk", "rate": rate, "forecasts": forecasts}


def _us_rates(part, allowed):
    """The target range each statement set, with the year ends worked out from it, and the Fed's projections."""
    if rate := _block(part["rate"], allowed, "values", "year_ends"):
        rate["values"] = [_only(v, "day", "decision", "low", "high", "middle", "url") for v in rate["values"]]
        rate["year_ends"] = [_only(end, "year", "middle", "day", "url") for end in rate["year_ends"]]
    return {"country": "us", "rate": rate, "projections": _projections(part["projections"], allowed)}


def _projections(held, allowed):
    """The Fed's projections of one series: each meeting's medians and ranges with where they were read, and the rule."""
    if projections := _block(held, allowed, "meetings", "rule"):
        projections["meetings"] = [{**_only(meeting, "edition", "meeting", "url"), "targets": [
            {"period": target["period"], **{each: _only(target[each], "value", "read_from")
                                            for each in ("median", "lowest", "highest")}}
            for target in meeting["targets"]]} for meeting in projections["meetings"]]
        projections["rule"] = _only(projections["rule"], *RULE)
        projections["accuracy"] = _accuracy(held.get("accuracy"), allowed)
    return projections


def _us_part(part, allowed):
    if figures := _block(part["figures"], allowed, "values"):
        figures["values"] = [_only(month, "period", "value", "released_on", "url", "missing") for month in figures["values"]]
    if outlook := _block(part["outlook"], allowed, "edition", "released_on", "file_name", "sheet", "values"):
        outlook["values"] = [{**_only(month, "period", "value", "kind", "missing"),
                              **{each: _only(month[each], "value", "cell") for each in ("index", "year_before")}}
                             for month in outlook["values"]]
        outlook["accuracy"] = _accuracy(part["outlook"].get("accuracy"), allowed)
    # A file built before PCE was collected, or before the Fed's projections were read, has no such block.
    return {"country": "us", "figures": figures, "outlook": outlook,
            **{name: _pce(part.get(name), allowed) for name in PCE_BLOCKS},
            "projections": _projections(part.get("projections"), allowed)}


def _pce(held, allowed):
    """A PCE block (all items or excluding food and energy), each a series of its own that is switched off alone."""
    if pce := _block(held, allowed, "values", "years"):
        pce["values"] = [{**_only(month, "period", "value", "missing"),
                          **{each: _only(month[each], "value", "seen_on") for each in ("index", "first")}}
                         for month in pce["values"]]
        pce["years"] = [{**_only(year, "year", "value", "seen_on", "missing"), "first": _only(year["first"], "value", "seen_on")}
                        for year in pce["years"]]
    return pce


def _forecasters(content, allowed):
    """The Compare forecasters view's file with the forecasters that may be shown. The file states no summary and no
    error, so nothing else holds a withheld one's figures. The real price is EIA's, and goes with its series. The shape
    is checked first, which refuses any field not in the format."""
    if problems := shape_problems(content, forecasters_format.SHAPE):
        raise ValueError(problems[0])
    return {**content, "prices": [
        {**price, "real": price["real"] if price["real"] and allowed.may("show", price["real"]["series_id"]) else None,
         "forecasters": [each for each in price["forecasters"] if allowed.may("show", each["series_id"])]}
        for price in content["prices"]]}


def _block(held, allowed, *fields):
    """One series' block, or None when there is none or it may not be shown."""
    return _only(held, "series_id", "unit", "url", *fields) if held and allowed.may("show", held["series_id"]) else None


def _only(held, *fields):
    return held and {field: held[field] for field in fields}


def _lists(content, source, lists, allowed):
    """The lists without the items of a publisher that is no longer public, as the next night builds them. While EIA may
    not be quoted its items go too, and the file says so: else the page would say that nothing is new. The whole item
    goes, as its title can state a figure."""
    content = {**content, **{name: [item for item in content[name] if item[source] in allowed.public] for name in lists}}
    if may_quote(allowed):
        return content
    kept = {name: [item for item in content[name] if item[source] in allowed.not_eia] for name in lists}
    left_out = any(len(kept[name]) < len(content[name]) for name in lists)
    return {**content, **kept, **({"withheld": ["EIA"]} if left_out else {})}


def may_quote(allowed):
    """Whether EIA's own text, its items in the news and document lists, and other outlets' headlines may be published.
    They are withheld while any of EIA's series may not be quoted: a passage found for one series, the title of an
    article or a headline can state another's figures in words no rule would catch. Other publishers' series have no
    say: their figures are not EIA's."""
    return allowed.may_all_eia("quote")


def figures_held(files):
    """The registered series that these files (name to bytes) hold values of, whether or not they are switched off now."""
    notices = permitted(files, permissions()).get(NOTICES)
    return frozenset(each["id"] for each in json.loads(notices)["series"] if each["credit"]) if notices else frozenset()


def _notices(index, allowed, observed, economy, forecasters=None):
    """Each registered series: whether it is shown and, if so, its credit with the date its values go to. `observed` is
    the last day in each file of daily or weekly values; the index knows only days that no edition's month covers.
    `economy` holds the Economy pages' files, `forecasters` the Compare forecasters view's."""
    explorer = {series.code for series in SERIES}
    reached = {}  # the Inflation page's series go to a month, not a day, but for EIA's outlook
    for part in (part for file in economy for part in file.get("parts", ())):
        if figures := part.get("figures"):
            reached[figures["series_id"]] = _month([m["period"] for m in figures["values"] if m["value"] is not None][-1])
        # Bank Rate is kept as the days it changed, so its credit names the day it was read; the US target range is kept
        # as the statements that set it, so its credit names the newest one's day.
        if rate := part.get("rate"):
            reached[rate["series_id"]] = _day(rate["read_on"] if "read_on" in rate else rate["values"][-1]["day"])
        if projections := part.get("projections"):  # the Fed's: the newest meeting's day
            reached[projections["series_id"]] = _day(projections["meetings"][-1]["meeting"])
        if forecasts := part.get("forecasts"):
            reached[forecasts["series_id"]] = _month(forecasts["edition"])
        if outlook := part.get("outlook"):
            reached[outlook["series_id"]] = _day(outlook["released_on"])
        for pce in filter(None, (part.get(name) for name in PCE_BLOCKS)):
            reached[pce["series_id"]] = _month([m["period"] for m in pce["values"] if m["index"]][-1])
    for each in (each for price in (forecasters or {}).get("prices", ()) for each in price["forecasters"]):
        newest = each["editions"][-1]  # EIA's own credit, used when the index cannot be read, names a day
        reached[each["series_id"]] = _day(newest["published_on"]) if each["series_id"] in explorer else newest["name"]
    released = {edition["edition"]: edition["released_on"] for edition in index.get("editions", ())}
    updated = {entry["id"]: entry["updated"] for entry in index.get("series", ()) if "updated" in entry}
    notices = []
    for terms in allowed.terms.values():
        shown = allowed.on_pages(terms.id)
        if terms.explorer_series:
            day = observed.get(terms.id) or updated.get(terms.explorer_series, {}).get("observed_through")
        else:
            day = released.get(updated.get(terms.id, {}).get("edition"))
        until = _day(day) if day else reached.get(terms.id)
        notices.append({"id": terms.id, "label": terms.label, "explorer_series": terms.explorer_series, "shown": shown,
                        "download": shown and terms.download,
                        "credit": terms.credit.replace("{date}", until) if shown and until else None})
    return {"format": "series-notices/1", "series": notices}


def _day(day):
    return f"{date.fromisoformat(day):%-d %B %Y}"


def _month(month):
    return f"{date.fromisoformat(month + '-01'):%B %Y}"
