"""One night's private draft, from the night's list: pick, research, write.

    picking   one model call chooses up to five developments from the list (picking.py)
    research  the Research Assistant answers each pick's question, one at a time (research.py)
    writing   one model call writes the items from the verified claims and figures (writing.py)
    checking  (later work) every finished sentence is checked against what it names, repaired once or dropped

Each stage stops the night early when it leaves nothing for the next: no pick that stands, no research that counts,
no item written. The last briefing then stays. The briefing's spend cap (later work) is reserved before each paid
call, writing's and checking's share first; until it exists the nightly run calls no model (see nightly.py).

Topic and region of each item come from the news labels' plain rules (scripts/sources/news_labels.py) applied to what
the item rests on, never from a model: the topics of all its documents and figures, and the region they share, or
"global" when they differ. The labels are not yet checked by Karim, so nothing is published from them; the private
draft may carry them.

The draft and the records of each stage are saved in the briefing store beside the archive
(data/briefings/drafts/<run version>.json), the research runs beside them (runs/<run id>.json). The store is in no
bundle, public folder, news or document list, page, API answer or MCP reply: the draft is private while publishing is
off, and nothing here can turn publishing on. The record is saved as each stage starts and ends, so a night that
fails or is killed leaves what it had, and names the stage it failed in.

The night runs in a short-lived process of its own (`in_own_process`), so the memory the assistant and its index take
is returned to the server before the switch.
"""

from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from dataclasses import dataclass
import json
from multiprocessing import get_context
from pathlib import Path
import sqlite3

from scripts.daily import news
from scripts.indexing.summaries import current_summaries
from scripts.sources import news_labels
from scripts.sources.permissions import permissions

from . import picking, writing
from .nightly import NIGHTS
from .picking import figure_of
from .research import research

FORMAT = "briefing-draft/1"
DRAFTS = "drafts"


@dataclass(frozen=True)
class Models:
    """What the night calls. `pick` and `write` take (instructions, input text) and return the model's raw text;
    `research(question, **options)` is run_question with the night's index and clients. Tests pass fakes."""
    name: str
    pick: Callable[[str, str], str]
    write: Callable[[str, str], str]
    research: Callable


class BriefingFailed(Exception):
    """A stage of the night failed; the run's record names the stage."""

    def __init__(self, stage, reason):
        super().__init__(stage, reason)
        self.stage, self.reason = stage, reason

    def __str__(self):
        return f"the {self.stage} stage failed: {self.reason}"


# Labels


def entry_labels(entry, opening):
    """{"topics", "region"} of one list entry by the news labels' rules. A document is labelled as the news list
    labels it; a figure or an outlook change, which EIA publishes, by its own name or headline."""
    if entry.get("kind") == "document" and entry["source_id"] in news_labels.HOME:
        return news_labels.labels(entry["source_id"], entry["title"] or "", opening)
    name = entry.get("headline") or entry.get("name") or ""
    return {"topics": news_labels.topics_in(name), "region": news_labels.region_in(name, "us") or "us"}


def item_labels(pick, by_id, openings):
    found = [entry_labels(by_id[each], openings.get(each, "")) for each in pick["rests_on"]]
    topics = [topic for topic in news_labels.TOPICS if any(topic in each["topics"] for each in found)]
    regions = {each["region"] for each in found}
    return {"topics": topics, "region": regions.pop() if len(regions) == 1 else "global"}


def openings(archive, listing):
    """The opening words of each listed document the labels read, by list id."""
    found = {}
    with closing(sqlite3.connect(Path(archive).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for entry in listing["documents"]:
            if entry["source_id"] in news_labels.OPENS_WITH_THE_NEWS:
                found[entry["id"]] = news_labels.opening_words(news.saved(db, {"id": entry["snapshot_id"]}))
    return found


def summaries(archive):
    with closing(sqlite3.connect(Path(archive).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return current_summaries(db)


# The draft


def draft_item(pick, found, written, figure_texts, labels):
    """An item as the draft keeps it: its sentences, and the claims and figures they rest on with their quotes and
    links, so it depends on no saved answer."""
    named = {each for sentence in written["sentences"] for each in sentence["rests_on"]}
    claims = {claim["id"]: {"statement": claim["statement"], "citations": claim["citations"]}
              for claim in found["claims"] if claim["id"] in named}
    figures = {each: figure_texts[each] for each in found["figures"].values() if each in named}
    return {"pick": pick["id"], "development": pick["development"], **labels, "rests_on": pick["rests_on"],
            "sentences": written["sentences"], "claims": claims, "figures": figures}


def save(store, record):
    path = Path(store) / DRAFTS / f"{record['version']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    partial.replace(path)  # a night killed while writing leaves its last whole record


def stage(record, store, name):
    """Note the stage as begun, so a night killed in it names it."""
    record["stage"] = name
    save(store, record)


def make_briefing(listing, *, archive, store, models, day):
    """The night's private draft from its list. Returns what the run's record says of it; a stage that fails is
    saved and raised as BriefingFailed. A question whose research failed is a problem of the night, not its end."""
    record = {"format": FORMAT, "version": listing["version"], "day": day.isoformat(), "cutoff": listing["cutoff"],
              "publishing": listing["publishing"], "model": models.name,
              "prompts": {"picking": picking.PROMPT_VERSION, "writing": writing.PROMPT_VERSION},
              "state": "started", "items": []}
    by_id = {entry["id"]: entry for part in ("documents", "figures", "outlook_changes") for entry in listing[part]}
    figure_texts = {entry["id"]: figure_of(entry).text() for entry in listing["figures"]}
    # Searches stop at the list's cutoff, on the same clock as the values' first-seen times (UTC), which can be a day
    # after the run's local date.
    cutoff = listing["cutoff"][:10]
    current = "picking"
    try:
        stage(record, store, current)
        record["picking"] = picking.pick(listing, summaries(archive), models.pick)
        picks = record["picking"]["accepted"]
        if not picks:
            return finish(record, store, "nothing_picked")
        current = "research"
        stage(record, store, current)
        record["research"] = []
        for each in picks:  # one question at a time, each record saved as it ends
            record["research"].append(research(each, by_id, models.research, day=day, cutoff=cutoff, store=store))
            save(store, record)
        found = {entry["pick"]: entry for entry in record["research"]}
        counted = [each for each in picks if found[each["id"]]["counts"]]
        if not counted:
            return finish(record, store, "nothing_researched")
        current = "writing"
        stage(record, store, current)
        record["writing"] = writing.write(counted, found, figure_texts, models.write)
        # Checking every finished sentence comes here (later work).
        labels = openings(archive, listing)
        picks_by_id = {each["id"]: each for each in counted}
        record["items"] = [draft_item(picks_by_id[item["pick"]], found[item["pick"]], item, figure_texts,
                                      item_labels(picks_by_id[item["pick"]], by_id, labels))
                           for item in record["writing"]["items"]]
        return finish(record, store, "drafted" if record["items"] else "nothing_written")
    except Exception as error:
        record.update(state="failed", failed_in=current, error=f"{type(error).__name__}: {error}")
        save(store, record)
        raise BriefingFailed(current, f"{type(error).__name__}: {error}") from error


def finish(record, store, state):
    record["state"] = state
    record.pop("stage", None)
    save(store, record)
    found = record.get("research") or []
    problems = [f"research for {each['pick']} failed: {each['error']}" for each in found if each["outcome"] == "failed"]
    return {"state": state, "picked": len((record.get("picking") or {}).get("accepted", [])),
            "researched": sum(each["counts"] for each in found), "items": len(record["items"]),
            "draft": f"{DRAFTS}/{record['version']}.json", "problems": problems}


# Its own process


def night_from_store(make_models, *, store, version, archive, index, day, withheld):
    """The child process's work: the night's list as saved, the models made here, and the draft. Reading the list
    back from the store means what was given to the picking call is exactly what the night saved."""
    listing = json.loads((Path(store) / NIGHTS / f"{version}.json").read_text(encoding="utf-8"))
    return make_briefing(listing, archive=archive, store=store, models=make_models(index, withheld), day=day)


def in_own_process(listing, *, make_models, store, archive, index, day, withheld):
    """Make the night's draft in a short-lived process, so the memory it takes is returned when it ends. A failure in
    the child, or the child being killed, is raised here. `make_models(index, withheld)` must be importable by name
    (a function at a module's top level), since the child starts afresh."""
    with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn")) as pool:
        return pool.submit(night_from_store, make_models, store=store, version=listing["version"], archive=archive,
                           index=index, day=day, withheld=withheld).result()


def withheld_now(root, registry):
    """The publishers whose text may not be read now, read again at each call (scripts.sources.permissions), so a
    series switched off during the night stops the research too. At the top level, so the child can be given it."""
    return permissions(root, registry).withheld_publishers()
