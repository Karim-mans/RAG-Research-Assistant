"""A publication's files without the series that may not be shown (scripts/sources/permissions.py).

The files in a bundle hold every series, so that switching one on again restores it. This is applied to each publication,
whichever bundle it comes from. A file with nothing to leave out keeps its bytes. `series.json` is added: what the pages
say about each series, its credit or that it is not shown.
"""

from datetime import date
import json

from scripts.forecasts import SERIES
from scripts.forecasts.file_format import dump

NOTICES = "series.json"
INFLATION = "inflation.json"
UNREADABLE = (AttributeError, IndexError, KeyError, RecursionError, TypeError, ValueError)


def permitted(files, allowed):
    """The files (name to bytes) that may be published. One that cannot be read is left out: nobody can tell what it
    holds."""
    index, inflation, result = {}, {}, {}
    for name, raw in files.items():
        try:
            content = json.loads(raw)
            if not isinstance(content, dict):
                raise ValueError("not an object")
            kept = _kept(name, content, allowed)
            if name == "index.json":
                _notices(index := kept, {}, allowed)
            if name == INFLATION:
                _notices({}, inflation := kept, allowed)
        except UNREADABLE as error:
            print(f"{name} cannot be read, so it is not published: {error!r}", flush=True)
            index = {} if name == "index.json" else index
            inflation = {} if name == INFLATION else inflation
            continue
        if kept is not None:
            result[name] = raw if kept == content else dump(kept).encode()
    if result:
        result[NOTICES] = dump(_notices(index, inflation, allowed)).encode()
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
    if name.startswith("report_"):
        return content if _may_quote(allowed) else {}
    if name == "documents.json":
        return content if _may_quote(allowed) else _without_summaries(content)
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
    """The cards of the series shown, and the names of the series whose cards were left out."""
    if "cards" not in content:
        return content
    kept, withheld = [], []
    for card in content["cards"]:
        series_id = card.get("series_id")
        if not allowed.may("show", series_id):
            withheld.append(next((s.label for s in SERIES if s.code == series_id), "another series"))
        elif card.get("investigation") and not allowed.may("model", series_id):
            kept.append({**card, "investigation": None})
        else:
            kept.append(card)
    return {**content, "cards": kept, **({"withheld": list(dict.fromkeys(withheld))} if withheld else {})}


def _inflation(content, allowed):
    """Each country's part with the figures and the forecasts that may be shown, field by field, so that nothing else
    the file may come to hold is published."""
    def block(part, name, fields):
        held = part[name]
        if not held or not allowed.may("show", held["series_id"]):
            return None
        return {field: held[field] for field in ("series_id", "unit", "url", *fields)}

    def only(held, *fields):
        return held and {field: held[field] for field in fields}

    def months(block, *fields):
        return [only(month, *fields) for month in block["values"]]

    parts = []
    for part in content["parts"]:
        if part["country"] == "us":
            if figures := block(part, "figures", ["values"]):
                figures["values"] = months(figures, "period", "value", "released_on", "url", "missing")
            if outlook := block(part, "outlook", ["edition", "released_on", "file_name", "sheet", "values"]):
                outlook["values"] = [{**month, **{each: only(month[each], "value", "cell") for each in ("index", "year_before")}}
                                     for month in months(outlook, "period", "value", "kind", "index", "year_before", "missing")]
            parts.append({"country": "us", "figures": figures, "outlook": outlook})
            continue
        if figures := block(part, "figures", ["values"]):
            figures["values"] = months(figures, "period", "value", "released_on", "url")
        if forecasts := block(part, "forecasts", ["edition", "targets"]):
            forecasts["targets"] = [{"period": target["period"],
                                     **{each: only(target[each], "value", "read_from")
                                        for each in ("average", "lowest", "highest")}}
                                    for target in forecasts["targets"]]
        parts.append({"country": part["country"], "figures": figures, "forecasts": forecasts})
    return {"format": content["format"], "parts": parts}


def _without_summaries(content):
    """The new documents' titles and links alone."""
    return {**content, "publishers": [{**group, "documents": [{**each, "summary": None} for each in group["documents"]]}
                                      for group in content["publishers"]]}


def _may_quote(allowed):
    """Whether EIA's own text may be published. It is withheld whole while any series may not be quoted: a passage found
    for one series, or a news summary, can state another's figures in words no rule would catch. Other publishers'
    series have no say: their figures are not EIA's."""
    eia = {terms.id for terms in allowed.terms.values() if terms.source.startswith("eia_")}
    return all(allowed.may("quote", each) for each in {*eia, *(series.code for series in SERIES)})


def _notices(index, inflation, allowed):
    """Each registered series: whether it is shown and, if so, its credit with the date its values go to."""
    reached = {}  # the Inflation page's series go to a month, not a day, but for EIA's outlook
    for part in inflation.get("parts", ()):
        if figures := part["figures"]:
            reached[figures["series_id"]] = _month([m["period"] for m in figures["values"] if m["value"] is not None][-1])
        if forecasts := part.get("forecasts"):
            reached[forecasts["series_id"]] = _month(forecasts["edition"])
        if outlook := part.get("outlook"):
            reached[outlook["series_id"]] = _day(outlook["released_on"])
    released = {edition["edition"]: edition["released_on"] for edition in index.get("editions", ())}
    updated = {entry["id"]: entry["updated"] for entry in index.get("series", ()) if "updated" in entry}
    notices = []
    for terms in allowed.terms.values():
        shown = allowed.may("show", terms.id)
        if terms.explorer_series:
            shown = shown and allowed.shows_observations(terms.explorer_series)
            day = updated.get(terms.explorer_series, {}).get("observed_through")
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
