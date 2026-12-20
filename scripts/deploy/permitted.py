"""A publication's files without the series that may not be shown (scripts/sources/permissions.py).

The files in a bundle hold every series, so that switching one on again restores it. This is applied to each publication,
whichever bundle it comes from. A file with nothing to leave out keeps its bytes. `series.json` is added: what the pages
say about each series, its credit or that it is not shown.
"""

from datetime import date
import json

from scripts.forecasts import SERIES
from scripts.forecasts.cards import one_per_place
from scripts.forecasts.file_format import OBSERVATION_FILES, dump, problems_in_observations

NOTICES = "series.json"
UNREADABLE = (AttributeError, KeyError, RecursionError, TypeError, ValueError)


def permitted(files, allowed):
    """The files (name to bytes) that may be published. One that cannot be read is left out: nobody can tell what it
    holds."""
    index, observed, result = {}, {}, {}
    for name, raw in files.items():
        try:
            content = json.loads(raw)
            if not isinstance(content, dict):
                raise ValueError("not an object")
            kept = _kept(name, content, allowed)
            if name == "index.json":
                _notices(index := kept, allowed, {})
            elif feed := OBSERVATION_FILES.get(name):
                if problems := problems_in_observations(content, feed):
                    raise ValueError(problems[0])
                _day(content["observed_through"])  # its credit states it
                observed[feed.api_series] = content["observed_through"]
        except UNREADABLE as error:
            print(f"{name} cannot be read, so it is not published: {error!r}", flush=True)
            index = {} if name == "index.json" else index
            continue
        if kept is not None:
            result[name] = raw if kept == content else dump(kept).encode()
    if result:
        result[NOTICES] = dump(_notices(index, allowed, observed)).encode()
    return result


def _kept(name, content, allowed):
    """What may be shown of one file, or None for nothing."""
    if name == "index.json":
        return {**content, "series": [_without_hidden_day(entry, entry["id"], allowed) for entry in content["series"]]} \
            if "series" in content else content
    if name == "cards.json":
        return _cards(content, allowed)
    if name.startswith("report_"):
        return content if may_quote(allowed) else {}
    if name == "documents.json":
        return content if may_quote(allowed) else _without_summaries(content)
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


def _without_summaries(content):
    """The new documents' titles and links alone."""
    return {**content, "publishers": [{**group, "documents": [{**each, "summary": None} for each in group["documents"]]}
                                      for group in content["publishers"]]}


def may_quote(allowed):
    """Whether EIA's own text and other outlets' headlines may be published. They are withheld whole while any of EIA's
    series may not be quoted: a passage found for one series, a news summary or a headline can state another's figures
    in words no rule would catch. Other publishers' series have no say: their figures are not EIA's."""
    return allowed.may_all_eia("quote")


def _notices(index, allowed, observed):
    """Each registered series: whether it is shown and, if so, its credit with the date its values go to. `observed` is
    the last day in each file of daily or weekly values; the index knows only days that no edition's month covers."""
    released = {edition["edition"]: edition["released_on"] for edition in index.get("editions", ())}
    updated = {entry["id"]: entry["updated"] for entry in index.get("series", ()) if "updated" in entry}
    notices = []
    for terms in allowed.terms.values():
        shown = allowed.may("show", terms.id)
        if terms.explorer_series:
            shown = shown and allowed.shows_observations(terms.explorer_series)
            day = observed.get(terms.id) or updated.get(terms.explorer_series, {}).get("observed_through")
        else:
            day = released.get(updated.get(terms.id, {}).get("edition"))
        notices.append({"id": terms.id, "label": terms.label, "explorer_series": terms.explorer_series, "shown": shown,
                        "download": shown and terms.download,
                        "credit": terms.credit.replace("{date}", _day(day)) if shown and day else None})
    return {"format": "series-notices/1", "series": notices}


def _day(day):
    return f"{date.fromisoformat(day):%-d %B %Y}"
