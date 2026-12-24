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

from scripts.daily.news import listed_publishers
from scripts.deploy.permitted import INFLATION, RATES
from scripts.deploy.publish import DATES, NEWS, STATUS
from scripts.forecasts.file_format import dump
from scripts.sources.registry import REGISTRY, unsearched_publishers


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


WITHOUT_DOCUMENTS = unsearched_publishers()  # their files are figures for the pages, which the list never shows


@dataclass(frozen=True)
class Section:
    # What the section shows, to compare with what was served before; None when it has nothing.
    content: Callable
    # The daily sources behind it, given every source of the run.
    sources: Callable
    # Where files from before there were change dates say when they were made: (file, field). None for a newer section.
    built_field: tuple[str, str] | None = None
    # The section of the whole page, for one country's part of it.
    page: str | None = None
    # Kept outside the bundles, so no bundle dates it and it is published by its own step, whatever the switch does.
    outside_bundles: bool = False


SECTIONS = {
    "explorer": Section(_explorer, lambda names: names & {"eia_steo", "eia_api"}, ("index.json", "built_at")),
    "forecast_changes": Section(_forecast_changes, lambda names: names & {"eia_steo"}, ("cards.json", "built_at")),
    # Every source saves documents but the unsearched ones: EIA's data API, which gives the Explorer its latest
    # observations, the Treasury's collected forecasts and BEA's table.
    "new_documents": Section(_new_documents, lambda names: names - WITHOUT_DOCUMENTS, ("documents.json", "collected_on")),
    # Publishers with no dates of their own and outlets never reach the list, so they say nothing about it.
    "news": Section(_news, lambda names: names & listed_publishers(REGISTRY), (NEWS, "built_at")),
    "inflation": Section(_economy(INFLATION), lambda names: names & {"ons", "hmt_forecasts", "bls", "eia_steo", "bea", "fed"}),
    "rates": Section(_economy(RATES), lambda names: names & {"boe_database", "hmt_forecasts", "fed"}),
    # Published briefings live beside the bundles, so no bundle has them and no rollback moves them
    # (scripts/briefing/published.py): the run says whether tonight's was published, quiet or failed, and the page
    # shows the briefing's own day. Every source can bring something new to it.
    "briefing": Section(lambda folder: None, set, outside_bundles=True),
}

UK_SOURCES = frozenset({"ons", "boe_database", "hmt_forecasts"})  # an Economy page's others are its US part's


def _country(page, file, country):
    """One country's part of an Economy page. The two rest on different publishers and are built apart, so each has dates
    and a state of its own, which the page shows under that country's heading. The whole page's section stays for a tab
    opened before there were these."""
    def content(folder):
        return next((part for part in _read(folder / file).get("parts", ()) if part["country"] == country), None)

    def sources(names):
        behind = SECTIONS[page].sources(names)
        return behind & UK_SOURCES if country == "uk" else behind - UK_SOURCES

    return Section(content, sources, page=page)


SECTIONS |= {f"{page}_{country}": _country(page, file, country)
             for page, file in (("inflation", INFLATION), ("rates", RATES)) for country in ("uk", "us")}


def change_dates(folder):
    """When each section in a bundle's folder last changed; None where nothing says. A section kept outside the bundles
    has no date there. In files from before the countries had their own, each part has its page's."""
    folder, saved = Path(folder), _read(Path(folder) / DATES).get("changed", {})
    return {name: saved.get(name, saved.get(section.page)) or (_read(folder / section.built_field[0]).get(section.built_field[1])
                                      if section.built_field and section.content(folder) else None)
            for name, section in SECTIONS.items() if not section.outside_bundles}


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


def _kept(name, section, changed, not_rebuilt):
    """Whether a section was kept as it was. The run names only the page when one of its countries could not be built and
    the other could: a part that changed was built, and one that did not may be the one that was kept."""
    return name in not_rebuilt or (section.page in not_rebuilt and name not in changed)


def write_status(public, served, *, added, checked_at, published, changed=frozenset(), not_rebuilt=frozenset(),
                 held=frozenset()):
    """Say how the run went for each section. `added` is what each source gave or its error, `checked_at` when they
    were read, `published` whether the run's index is served, `not_rebuilt` the sections it kept as they were, and
    `held` those it kept back on purpose, which are "held" whatever their sources did: the briefing while publishing is
    off (so not even a trial's failure is told) or while no briefing models are switched on.

    The last check moves only when one of the section's sources could be read (a publisher that refuses us was not
    checked), or for a held section, to the run that held it."""
    public = Path(public)
    before, dates = _read(public / STATUS).get("sections", {}), change_dates(served)
    sections = {}
    for name, section in SECTIONS.items():
        sources, last = section.sources(set(added)), before.get(name, before.get(section.page, {}))
        failed = {source for source in sources if "error" in added[source]}
        collected = sources - failed
        sections[name] = {
            # A section kept outside the bundles was published by its own step, whatever became of the switch.
            "state": "held" if name in held else _state((published or section.outside_bundles)
                                                        and not _kept(name, section, changed, not_rebuilt),
                                                        name in changed, collected, failed, last.get("state")),
            # A held section names the run that held it, so a page can say which night wrote nothing.
            "checked_at": checked_at if collected or name in held else last.get("checked_at"),
            "changed_at": dates.get(name)}
    public.mkdir(parents=True, exist_ok=True)
    staged = public / f".{STATUS}"
    staged.write_text(dump({"format": "section-status/1", "sections": sections}), encoding="utf-8")
    os.replace(staged, public / STATUS)  # in one step, so the web server never hands out half of it
