"""What the pages say about each of their sections: when it last changed, when its sources were last checked, and how
the last run went for it.

Two small files, since a rollback moves one and not the other:

    sections.json, with the section's data in the bundle   when each section last changed, so that a page shows the
                                                           date of the data it was given, rolled back or not
    status.json, in the public folder beside the bundles   each section's last check, last change and state, written
                                                           at the end of every run, whatever its result

A run that is killed writes neither, so the last check gets old; a page calls a section late once that is 36 hours ago
(web/src/SectionDate.tsx). A new section is one more entry in SECTIONS: neither file's format changes.
"""

from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path

from scripts.deploy.permitted import INFLATION, RATES
from scripts.deploy.publish import DATES, NEWS, STATUS
from scripts.forecasts.file_format import dump
from scripts.sources.file_dates import DATED_BY_COLLECTION


def _read(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _explorer(folder):
    """The index, series and report files, but for the build time, which moves each night."""
    if not (index := _read(folder / "index.json")):
        return None
    names = [*(series["file"] for series in index["series"]), *(path.name for path in folder.glob("report_*.json"))]
    return {**index, "built_at": None}, {name: _read(folder / name) for name in names}


def _forecast_changes(folder):
    """The cards' figures. A badge that goes or an explanation added later is not a change of the forecast."""
    if not (data := _read(folder / "cards.json")):
        return None
    return data.get("newest_edition"), [{**card, "new_today": None, "explanation_ref": None} for card in data["cards"]]


def _new_documents(folder):
    """The list is tonight's arrivals, so an empty one changes nothing."""
    return _read(folder / "documents.json").get("publishers") or None


def _news(folder):
    """As with the new documents: only an item of tonight changes it."""
    return _read(folder / NEWS).get("new") or None


def _economy(name):
    """An Economy page's whole file."""
    return lambda folder: _read(folder / name) or None


WITHOUT_DOCUMENTS = frozenset({"eia_api", "hmt_forecasts"})  # sources that save figures, not documents


@dataclass(frozen=True)
class Section:
    # What the section shows, to compare with what was served before; None when it has nothing.
    content: Callable
    # The daily sources behind it, given every source of the run.
    sources: Callable
    # Where files from before there were change dates say when they were made: (file, field). None for a newer section.
    built_field: tuple[str, str] | None = None


SECTIONS = {
    "explorer": Section(_explorer, lambda names: names & {"eia_steo", "eia_api"}, ("index.json", "built_at")),
    "forecast_changes": Section(_forecast_changes, lambda names: names & {"eia_steo"}, ("cards.json", "built_at")),
    # Every source saves documents but EIA's data API, which gives the Explorer its latest observations, and the
    # Treasury's collected forecasts.
    "new_documents": Section(_new_documents, lambda names: names - WITHOUT_DOCUMENTS, ("documents.json", "collected_on")),
    # Publishers with no dates of their own never reach the list, so they say nothing about it.
    "news": Section(_news, lambda names: names - WITHOUT_DOCUMENTS - DATED_BY_COLLECTION, (NEWS, "built_at")),
    "inflation": Section(_economy(INFLATION), lambda names: names & {"ons", "hmt_forecasts", "bls", "eia_steo", "bea", "fed"}),
    "rates": Section(_economy(RATES), lambda names: names & {"boe_database", "hmt_forecasts", "fed"}),
}


def change_dates(folder):
    """When each section in a bundle's folder last changed; None where nothing says."""
    folder, saved = Path(folder), _read(Path(folder) / DATES).get("changed", {})
    return {name: saved.get(name) or (_read(folder / section.built_field[0]).get(section.built_field[1])
                                      if section.built_field and section.content(folder) else None)
            for name, section in SECTIONS.items()}


def write_change_dates(staged, served, now):
    """Date each staged section: now if it differs from the served one, else as before. Returns the changed ones."""
    dates, changed = change_dates(served), set()
    for name, section in SECTIONS.items():
        content = section.content(staged)
        if content is not None and content != section.content(served):
            dates[name] = now
            changed.add(name)
    (staged / DATES).write_text(dump({"format": "section-dates/1", "changed": dates}), encoding="utf-8")
    return changed


def _state(published, changed, collected, failed, before):
    if not published:
        return "failed"
    if failed:
        # Some of its sources were read and some not: updated from those read, or nothing new in them.
        return "partly_updated" if changed else "partly_checked" if collected else "failed"
    if changed:
        return "updated"
    return "nothing_new" if collected else before or "nothing_new"


def write_status(public, served, *, added, checked_at, published, changed=frozenset(), not_rebuilt=frozenset()):
    """Say how the run went for each section. `added` is what each source gave or its error, `checked_at` when they
    were read, `published` whether the run's index is served, and `not_rebuilt` the sections it kept as they were.

    The last check moves only when one of the section's sources could be read: a publisher that refuses us was not
    checked."""
    public = Path(public)
    before, dates = _read(public / STATUS).get("sections", {}), change_dates(served)
    sections = {}
    for name, section in SECTIONS.items():
        sources, last = section.sources(set(added)), before.get(name, {})
        failed = {source for source in sources if "error" in added[source]}
        collected = sources - failed
        sections[name] = {
            "state": _state(published and name not in not_rebuilt, name in changed, collected, failed, last.get("state")),
            "checked_at": checked_at if collected else last.get("checked_at"),
            "changed_at": dates[name]}
    public.mkdir(parents=True, exist_ok=True)
    staged = public / f".{STATUS}"
    staged.write_text(dump({"format": "section-status/1", "sections": sections}), encoding="utf-8")
    os.replace(staged, public / STATUS)  # in one step, so the web server never hands out half of it
