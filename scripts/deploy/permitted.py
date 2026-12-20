"""A publication's files without the series that may not be shown (scripts/sources/permissions.py).

The files in a bundle hold every series, so that switching one on again restores it. This is applied to each publication,
whichever bundle it comes from. A file with nothing to leave out keeps its bytes. `series.json` is added: what the pages
say about each series, its credit or that it is not shown.
"""

from datetime import date
import json
import re

from scripts.forecasts import SERIES
from scripts.forecasts.file_format import dump
from scripts.forecasts.selection import SELECTION

NOTICES = "series.json"


def permitted(files, allowed):
    """The files (name to bytes) that may be published. One that cannot be read is left out: nobody can tell what it
    holds."""
    data = {}
    for name, raw in files.items():
        try:
            content = json.loads(raw)
            if not isinstance(content, dict):
                raise ValueError("not an object")
            data[name] = content
        except (ValueError, RecursionError) as error:
            print(f"{name} cannot be read, so it is not published: {error}", flush=True)
    result = {}
    unquoted = _unquoted(data, allowed)
    for name, content in data.items():
        if (kept := _kept(name, content, allowed, unquoted)) is not None:
            result[name] = files[name] if kept == content else dump(kept).encode()
    if result:
        result[NOTICES] = dump(_notices(data.get("index.json", {}), allowed)).encode()
    return result


def _kept(name, content, allowed, unquoted):
    """What may be shown of one file, or None for nothing."""
    if name == "index.json":
        return {**content, "series": [_without_hidden_day(entry, entry["id"], allowed) for entry in content["series"]]} \
            if "series" in content else content
    if name == "cards.json":
        return _cards(content, allowed)
    if name.startswith("report_"):
        return {ref: text for ref, text in content.items() if not unquoted(ref, text)}
    code = name.removesuffix(".json")
    if code not in {series.code for series in SERIES}:
        return content
    if not allowed.may("show", code):
        return None
    if content.get("latest_observations") and not _shows_observations(code, allowed):
        content = {**content, "latest_observations": []}
    return _without_hidden_day(content, code, allowed)


def _shows_observations(code, allowed):
    """Whether the latest observations in an outlook series' file may be shown."""
    carried = [terms.id for terms in allowed.terms.values() if terms.explorer_series == code]
    return allowed.may("show", code) and bool(carried) and all(allowed.may("show", each) for each in carried)


def _without_hidden_day(entry, code, allowed):
    """An index entry or series file, with no last observation's day when its observations are not shown."""
    if "updated" not in entry or _shows_observations(code, allowed):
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


def _unquoted(data, allowed):
    """Tells which report text is about a series that may not be quoted: a passage found for it, or one using its
    words (a passage found for Brent can state Henry Hub too)."""
    codes = [series.code for series in SERIES if not allowed.may("quote", series.code)]
    refs = {passage["ref"] for code in codes for edition in data.get(f"{code}.json", {}).get("editions", ())
            for passage in edition.get("passages", ())}

    def unquoted(ref, text):
        return ref in refs or any(all(re.search(word, str(text), re.IGNORECASE) for word in SELECTION[code].words)
                                  for code in codes)
    return unquoted


def _notices(index, allowed):
    """Each registered series: whether it is shown and, if so, its credit with the date its values go to."""
    released = {edition["edition"]: edition["released_on"] for edition in index.get("editions", ())}
    updated = {entry["id"]: entry["updated"] for entry in index.get("series", ()) if "updated" in entry}
    notices = []
    for terms in allowed.terms.values():
        shown = allowed.may("show", terms.id)
        if terms.explorer_series:
            shown = shown and _shows_observations(terms.explorer_series, allowed)
            day = updated.get(terms.explorer_series, {}).get("observed_through")
        else:
            day = released.get(updated.get(terms.id, {}).get("edition"))
        notices.append({"id": terms.id, "label": terms.label, "explorer_series": terms.explorer_series, "shown": shown,
                        "download": shown and terms.download,
                        "credit": terms.credit.replace("{date}", _day(day)) if shown and day else None})
    return {"format": "series-notices/1", "series": notices}


def _day(day):
    return f"{date.fromisoformat(day):%-d %B %Y}"
