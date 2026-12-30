"""One night's private draft, from the night's list: pick, research, write.

    picking   one model call chooses up to five developments from the list (picking.py)
    research  the Research Assistant answers each pick's question, one at a time (research.py)
    writing   one model call writes the items from the verified claims and figures (writing.py)
    checking  every finished sentence is checked against what it names, by code and then one model call per item;
              a failing item is repaired once, then keeps only the sentences that pass, or is dropped (checking.py)

Each stage stops the night early when it leaves nothing for the next: no pick that stands, no research that counts,
no item written, no item left after checking. The last briefing then stays. An item checking could not check (out of
money, an answer that cannot be read, a failed call) is dropped and is a problem of the night, as a failed question
is. A night with no item left that lost any that way never ends as if nothing passed its check: it is capped in
checking when every such item was lost to money, as any stage that cannot be paid for is, and otherwise fails in
checking. Every paid step goes through the briefing's own $0.10 cap (money.py):
planned at its most before it starts, writing's and checking's shares set aside first, a question that no longer fits
skipped and named in the picking record, and the night stopped as "capped" when picking or writing does not fit, or
when no research counts and the money left out or stopped a question. If a question also failed for another reason,
such as a provider's outage, the night fails in research instead. After a capped or failed night the next one lists
its stories again (what_is_new.NO_BRIEFING). A call the provider fails, by a lost connection say, is tried again up to
twice, while its stage's share can pay for another try (picking's usually pays for one more), before it counts as
failed, a question's research from its start (money.NightSpend.tried). A night run again (the same date, whatever the
run's version) shares the record, so it cannot spend the cap twice, and it reuses what it already paid for when the
inputs are the same: the picking and writing answers, and each question's saved run.

Topic and region of each item come from the news labels' plain rules (scripts/sources/news_labels.py) applied to what
the item rests on, never from a model: the topics of all its documents and figures, and the region they share, or
"global" when they differ. A roundup is labelled from the words quoted from it, since its title names no story. The labels are not yet checked by Karim, so nothing is published from them; the private
draft may carry them.

The draft and the records of each stage are saved in the briefing store beside the archive
(data/briefings/drafts/<run version>.json), the research runs beside them (runs/<run id>.json). The store is in no
bundle, public folder, news or document list, page, API answer or MCP reply: the draft is private while publishing is
off, and nothing here can turn publishing on. The record is saved as each stage starts and ends, so a night that
fails or is killed leaves what it had, and names the stage it failed in.

The night runs in a short-lived process of its own (`in_own_process`), so the memory the assistant and its index take
is returned to the server before the switch. The nightly run must survive it: a server that runs out of memory stops
this process first, and one that passes NIGHT_SECONDS is stopped (`within_limits`). Either way the night has failed, what it had
started counts at its most, and the index still switches.
"""

from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import closing, suppress
from dataclasses import dataclass
import faulthandler
import json
from multiprocessing import get_context
from pathlib import Path
import sqlite3

from scripts.daily import news
from scripts.daily.spend import CapReached
from scripts.indexing.summaries import current_summaries
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL
from scripts.sources import news_labels
from scripts.sources.permissions import permissions

from . import checking, money, outlets, picking, research, writing
from .nightly import DRAFTS, NIGHTS
from .picking import figure_of

FORMAT = "briefing-draft/1"


@dataclass(frozen=True)
class Models:
    """What the night calls. `pick`, `write`, `check` and `repair` take (instructions, input text) and return the
    model's raw text, writing at most their stage's MAX_OUTPUT_TOKENS; `research(question, **options)` is run_question
    with the night's index and clients. The real ones (models.make_models) meter each call against the night's spend
    (money.py), which make_models is given. `check` and `repair` are the writer's own model (the spec keeps one
    model); without them no item can be checked, so none is kept. `priced_as` is the provider's model the cap prices a
    call by. Tests pass fakes."""
    name: str
    pick: Callable[[str, str], str]
    write: Callable[[str, str], str]
    research: Callable
    check: Callable[[str, str], str] | None = None
    repair: Callable[[str, str], str] | None = None
    priced_as: str = ANSWER_MODEL


class ResearchFailed(Exception):
    """No question's research counts, and some of it failed: an outage, say, which is no word on the stories."""


class CheckingFailed(Exception):
    """Every item the night still had was dropped, and some could not be checked: a failed call or an answer that
    could not be read."""


class BriefingFailed(Exception):
    """A stage of the night failed; the run's record names the stage."""

    def __init__(self, stage, reason):
        super().__init__(stage, reason)
        self.stage, self.reason = stage, reason

    def __str__(self):
        return f"the {self.stage} stage failed: {self.reason}"


# Labels


def entry_labels(entry, opening, quoted=""):
    """{"topics", "region"} of one list entry by the news labels' rules. A document is labelled as the news list
    labels it; an outlet's by its title, or a roundup's by the words `quoted` from it, and it has no home country; a
    figure or an outlook change, which EIA publishes, by its own name or headline."""
    if entry.get("reporting"):
        text = quoted if entry["reporting"] == outlets.ROUNDUP else entry["title"] or ""
        return {"topics": news_labels.topics_in(text), "region": news_labels.region_in(text, "global") or "global"}
    if entry.get("kind") == "document" and entry["source_id"] in news_labels.HOME:
        return news_labels.labels(entry["source_id"], entry["title"] or "", opening)
    name = entry.get("headline") or entry.get("name") or ""
    return {"topics": news_labels.topics_in(name), "region": news_labels.region_in(name, "us") or "us"}


def item_labels(pick, by_id, openings, claims=()):
    quotes = {}
    for citation in (citation for claim in claims for citation in claim["citations"]):
        quotes[citation["entry"]] = f"{quotes.get(citation['entry'], '')} {citation['quote']}".strip()
    found = [entry_labels(by_id[each], openings.get(each, ""), quotes.get(each, "")) for each in pick["rests_on"]]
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


def researched(pick, by_id, models, spend, *, day, cutoff, store, index, withheld):
    """(one pick's research record, None), or (None, why) when the money no longer fits its question. Research
    already paid for tonight with the same inputs (question, figures, day, cutoff, index, the publishers withheld now,
    model and prompts) is reused, so an answer is never reused once a publisher it could read is switched off."""
    asked = research.inputs(pick, by_id, day=day, cutoff=cutoff)
    step_key = money.key("research", models.name, research.prompt_version(), research.index_version(index),
                         sorted(withheld()), asked)
    if (done := spend.reused(step_key)) and (saved := research.saved_run(store, done["bought"])):
        found = research.research(pick, by_id, lambda question, **options: saved, day=day, cutoff=cutoff, store=store)
        return {**found, "reused": True}, None
    if reason := spend.why_not("research", money.QUESTION_MOST):
        return None, reason

    def paid(question, **options):
        def answered(step):
            saved = models.research(question, **options)
            research.save_run(store, saved)  # on disk before the step ends, so a reuse finds it
            step["bought"] = saved.run_id
            return saved
        return spend.tried("research", step_key, money.QUESTION_MOST, pick["id"], answered)
    return research.research(pick, by_id, paid, day=day, cutoff=cutoff, store=store), None


def make_briefing(listing, *, archive, store, models, day, index=None, spend=None, withheld=frozenset):
    """The night's private draft from its list. Returns what the run's record says of it; a stage that fails is
    saved and raised as BriefingFailed. A question whose research failed is a problem of the night, not its end.
    `index` is the one research answers from and `withheld()` the publishers it may not read now, both named in what
    a reuse compares; `spend` is the night's record (money.py), opened here when not given."""
    spend = spend or money.NightSpend(store, listing["day"])
    record = {"format": FORMAT, "version": listing["version"], "day": day.isoformat(), "cutoff": listing["cutoff"],
              "publishing": listing["publishing"], "model": models.name,
              "prompts": {"picking": picking.PROMPT_VERSION, "writing": writing.PROMPT_VERSION,
                          **checking.PROMPT_VERSIONS},
              "state": "started", "items": [], "spend": spend.summary()}
    by_id = {entry["id"]: entry for part in ("documents", "figures", "outlook_changes") for entry in listing[part]}
    figure_texts = {entry["id"]: figure_of(entry).text() for entry in listing["figures"]}
    figure_sources = {entry["id"]: figure_of(entry).record()["source_id"] for entry in listing["figures"]}
    # Searches stop at the list's cutoff, on the same clock as the values' first-seen times (UTC), which can be a day
    # after the run's local date.
    cutoff = listing["cutoff"][:10]
    current = "picking"
    try:
        stage(record, store, current)
        pick_call = spend.paid_call("picking", models.pick, model=models.priced_as,
                                    max_output_tokens=picking.MAX_OUTPUT_TOKENS, inputs=(models.name,),
                                    usable=picking.answered_picks)
        record["picking"] = picking.pick(listing, summaries(archive), pick_call)
        picks = record["picking"]["accepted"]
        if not picks:
            return finish(record, store, "nothing_picked", spend)
        current = "research"
        stage(record, store, current)
        record["research"] = []
        for each in picks:  # one question at a time, each record saved as it ends
            found, skipped = researched(each, by_id, models, spend, day=day, cutoff=cutoff, store=store, index=index,
                                        withheld=withheld)
            if found:
                record["research"].append(found)
            else:
                record["picking"]["skipped_for_money"].append(
                    {"pick": each["id"], "question": each["question"], "reason": skipped})
            record["spend"] = spend.summary()
            save(store, record)
        found = {entry["pick"]: entry for entry in record["research"]}
        counted = [each for each in picks if each["id"] in found and found[each["id"]]["counts"]]
        if not counted:
            unpaid = [each["reason"] for each in record["picking"]["skipped_for_money"]]
            unpaid += [each["error"] for each in record["research"] if each["outcome"] == "capped"]
            # As in checking: capped when money alone was in the way, failed when anything else was too.
            if failed := research_problems(record["research"]):
                raise ResearchFailed("; ".join(dict.fromkeys(failed + unpaid)))
            if unpaid:
                raise CapReached("; ".join(dict.fromkeys(unpaid)))
            return finish(record, store, "nothing_researched", spend)
        # A story an outlet and an official source both have is one item, told from the official source.
        counted, record["same_story"] = outlets.repeats(counted, found, by_id)
        quoted = {int(citation["entry"].removeprefix("snapshot-")) for each in counted
                  for claim in found[each["id"]]["claims"] for citation in claim["citations"]
                  if (citation["entry"] or "").startswith("snapshot-")}
        current = "writing"
        stage(record, store, current)
        write_call = spend.paid_call("writing", models.write, model=models.priced_as,
                                     max_output_tokens=writing.MAX_OUTPUT_TOKENS, inputs=(models.name,),
                                     usable=writing.answered_items)
        record["writing"] = writing.write(counted, found, figure_texts, write_call, outlets.origins(archive, quoted),
                                          outlets.publishers(archive, quoted), day=day)
        if not record["writing"]["items"]:
            return finish(record, store, "nothing_written", spend)
        current = "checking"
        stage(record, store, current)
        record["checking"] = checking.check(record["writing"]["items"], record["writing"]["received"],
                                            checking_call(spend, models, models.check, checking.CHECK_MAX_OUTPUT_TOKENS,
                                                          checking.answered_verdicts),
                                            checking_call(spend, models, models.repair,
                                                          checking.REPAIR_MAX_OUTPUT_TOKENS, checking.answered_repair),
                                            models.name, sources=figure_sources)
        if not record["checking"]["kept"] and (lost := record["checking"]["unchecked"]):
            # Nothing left, and not for what the items say, which is no quiet night: out of money it is capped like
            # any stage that cannot be paid for, else checking failed.
            if all(each["cause"] == checking.MONEY for each in lost):
                raise CapReached("; ".join(dict.fromkeys(each["detail"] for each in lost)))
            raise CheckingFailed("; ".join(checking_problems(lost)))
        labels = openings(archive, listing)
        picks_by_id = {each["id"]: each for each in counted}
        record["items"] = [draft_item(picks_by_id[item["pick"]], found[item["pick"]], item, figure_texts,
                                      item_labels(picks_by_id[item["pick"]], by_id, labels, found[item["pick"]]["claims"]))
                           for item in record["checking"]["kept"]]
        return finish(record, store, "drafted" if record["items"] else "all_dropped", spend)
    except CapReached as error:  # the stage could not be paid for: the night ends with what it has, and no draft
        record.update(capped_in=current, capped=str(error), items=[])
        return finish(record, store, "capped", spend)
    except Exception as error:
        if refused := money.cap_reached_inside(error):  # a metered client's refusal, wrapped by the provider's client
            record.update(capped_in=current, capped=str(refused), items=[])
            return finish(record, store, "capped", spend)
        record.update(state="failed", failed_in=current, error=f"{type(error).__name__}: {error}",
                      spend=spend.summary())
        save(store, record)
        raise BriefingFailed(current, f"{type(error).__name__}: {error}") from error


def checking_call(spend, models, call, max_output_tokens, usable):
    """A check or repair call paid only from checking's own share; None when the night has no such model."""
    if call is None:
        return None
    return spend.paid_call("checking", call, model=models.priced_as, max_output_tokens=max_output_tokens,
                           inputs=(models.name,), usable=usable)


def research_problems(researched):
    return [f"research for {each['pick']} failed: {each['error']}" for each in researched if each["outcome"] == "failed"]


def checking_problems(unchecked):
    return [f"checking {each['pick']} was not checked ({each['cause']}): {each['detail']}" for each in unchecked]


def finish(record, store, state, spend):
    record["state"] = state
    record["spend"] = spend.summary()
    record.pop("stage", None)
    save(store, record)
    found = record.get("research") or []
    problems = research_problems(found)
    problems += [f"the money ran out during research for {each['pick']}: {each['error']}"
                 for each in found if each["outcome"] == "capped"]
    problems += checking_problems((record.get("checking") or {}).get("unchecked", []))
    if state == "capped":
        problems.append(f"the briefing's ${money.CAP} cap stopped the night in {record['capped_in']}: {record['capped']}")
    skipped = (record.get("picking") or {}).get("skipped_for_money", [])
    return {"state": state, "picked": len((record.get("picking") or {}).get("accepted", [])),
            "researched": sum(each["counts"] for each in found), "skipped_for_money": len(skipped),
            "items": len(record["items"]), "dropped": len((record.get("checking") or {}).get("dropped", [])),
            "draft": f"{DRAFTS}/{record['version']}.json",
            "spend": record["spend"], "problems": problems}


# Its own process


# The longest a night's draft may take. The site answers no questions while the nightly run goes on, and the run itself is
# stopped after four hours (deploy/aws/server/daily-run.service), which would lose the night's index as well. A night
# is expected to take a few minutes: at most a handful of questions, at about half a minute each.
NIGHT_SECONDS = 30 * 60


def within_limits(seconds):
    """Run first in the child: end it after `seconds`, with where it was written to the log, and have a kernel short of
    memory (Linux) stop it before the run that started it."""
    faulthandler.dump_traceback_later(seconds, exit=True)
    with suppress(OSError):
        Path("/proc/self/oom_score_adj").write_text("1000")


def night_from_store(make_models, *, store, version, archive, index, day, withheld):
    """The child process's work: the night's list as saved, its spend record, the models made here to meter against
    it, and the draft. Reading the list back from the store means what was given to the picking call is exactly what
    the night saved."""
    listing = json.loads((Path(store) / NIGHTS / f"{version}.json").read_text(encoding="utf-8"))
    spend = money.NightSpend(store, listing["day"])  # by date, so every run of the night shares it
    return make_briefing(listing, archive=archive, store=store, models=make_models(index, withheld, spend), day=day,
                         index=index, spend=spend, withheld=withheld)


def in_own_process(listing, *, make_models, store, archive, index, day, withheld):
    """Make the night's draft in a short-lived process, so the memory it takes is returned when it ends. A failure in
    the child, or the child being killed, is raised here. `make_models(index, withheld, spend)` must be importable by name
    (a function at a module's top level), since the child starts afresh."""
    with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"), initializer=within_limits,
                             initargs=(NIGHT_SECONDS,)) as pool:
        try:
            return pool.submit(night_from_store, make_models, store=store, version=listing["version"], archive=archive,
                               index=index, day=day, withheld=withheld).result()
        except BrokenProcessPool as error:
            raise BrokenProcessPool("the briefing's process was stopped before it was done: out of memory, or past its "
                                    f"time of {NIGHT_SECONDS // 60} minutes") from error


def withheld_now(root, registry):
    """The publishers whose text may not be read now, read again at each call (scripts.sources.permissions), so a
    series switched off during the night stops the research too. At the top level, so the child can be given it."""
    return permissions(root, registry).withheld_publishers()
