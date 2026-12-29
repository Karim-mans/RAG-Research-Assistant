"""Run the briefing on a part's test days, as if each were that day, and save everything that scores it.

For each day, two runs: the archive run, offered every archived source, and the production-equivalent run, offered only
the sources the nightly run collects. The production run's research may read no other publisher either: every publisher
the archive or the passage corpus holds that is not a nightly source is withheld from its searches (run_question's
`withheld`), and after the run the leakage module checks every reranker candidate and shown passage of its research
against its sources (leakage.outside_sources). Each run replays the day's list (replay.py), makes the briefing with the night's
own code (scripts/briefing/night.py: make_briefing) into a store of its own, and is then graded: each entry by the judge
(judge.py), each miss by its cause (causes.py), every model input by the leakage check (leakage.py), and a quiet day
by what was called and spent. A list with nothing on it ends the run before any model is called, as the nightly step
does.

The runner refuses, before anything is paid for:

- a list that differs from its recorded fingerprint (reference.ReferenceChanged);
- a list nobody has checked (its `checked` entry in versions.json is empty);
- held-out and older days until the design is frozen at a commit: `frozen.json` beside the lists names the commit, and
  the code (DESIGN) must be the same now, committed or not;
- held-out and older days until a complete development pass has run on that same code, with the same judge
  (tested_code): the scoring rules' version is a digest of their words, which code can change the meaning of;
- a held-out or older pass by a judge, judge's instructions or scoring rules Karim has not approved;
- a model other than the one the days were chosen for, which `model.json` names;
- an archive older than ARCHIVE_VERSION, which lacks the EIA values table the replay reads.

Each result is a new folder, never written over. The held-out days are the final test, which counts once: a second pass
is a repeat, wherever it is saved (final_test.py). A pass that ran partway, or lost something, is completed with --from:
every night that ended is taken as it is, only those that never ended, in which the provider lost a required story or
whose failed reranking stopped the pass are made, and the judge is asked only for the answers it had not given, or not
readably (kept.py).
"""

from collections import Counter
from collections.abc import Callable
from contextlib import closing, nullcontext
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess

import cohere.errors
from langchain_core.exceptions import ModelAuthenticationError, ModelPermissionDeniedError
import openai

from scripts.briefing import checking, money, picking, writing
from scripts.briefing import research as briefing_research
from scripts.briefing.night import DRAFTS, BriefingFailed, Models, make_briefing
from scripts.daily.run import DAILY_SOURCES, PAUSED_SOURCES
from scripts.deploy.briefing_ready import unapproved
from scripts.ingestion.availability import UNKNOWN, document_at
from scripts.retrieval.corpus import SearchFilters
from scripts.retrieval.index import public_corpus_path
from scripts.retrieval.rerank import RERANK_CANDIDATES, RERANK_MODEL
from scripts.retrieval.search import MAX_PER_DOCUMENT

from . import causes, judge as judging, leakage, replay, scoring
from .copies import DayFilters, dated_copies
from .final_test import FinalTests
from .kept import KeptJudge, asked_again, judge_named, save_answers, saved_answers
from .reference import MODEL, PARTS, Refused, _load, _read
from .report import report

NIGHTLY = frozenset(DAILY_SOURCES) - frozenset(PAUSED_SOURCES)
RUN_KINDS = ("archive", "production")
FROZEN = "frozen.json"
# The code a result depends on: it must not differ from the frozen commit when held-out or older days run. The scorer
# loads most of the repository's code (a story's level is worked out in scripts/ingestion), so it is all of it, with the
# source registry, which says whose documents a day's list may offer: once other work has moved on, run the final test
# in a checkout of the frozen commit.
NIGHT_CODE = ("api", "scripts", "sources.json", "uv.lock")
DESIGN = ("evals", *NIGHT_CODE)
# Where a pass's spending is saved as it goes, each call before it is sent: the true total, even for a pass killed
# before result.json caught up with its last run.
NIGHT = "night.json"  # what a run's night left beside its list and store, saved before the judge is asked
JUDGE_SPEND = "judge-spend.json"  # the judge's spend record in a paid pass's result folder (paid.py)
SPEND_FILES = f"days/<day>/<run>/store/{money.SPEND}/*.json (each night) and {JUDGE_SPEND} (the judge, on a paid pass)"
NOT_RECORDED = "not recorded: the draft keeps no model name for each response of this call"
# The archive version that adds the EIA values table (observation_versions) the replay reads: migration 7 in
# scripts/ingestion/storage.py. A newer archive has it too.
ARCHIVE_VERSION = 7


@dataclass(frozen=True)
class NightModels:
    """Models made for one run against that run's own spend: `make(spend)` gives night.Models metered against the
    NightSpend the night itself is given (a real one is models.make_models), and `index` is the one its research
    reads. A run may instead be given night.Models, made before it (the demo's and the tests' fakes)."""
    name: str
    make: Callable[[money.NightSpend], Models]
    index: object = None
    priced_as: str | None = None
    reranks: object = None  # what counts this run's reranks, when the scorer watches them (paid.RerankWatch)


class PassStopped(Exception):
    """A paid pass must stop now: a judge call could pass the judge's share of the cap, or failed. What was scored is kept."""


class KeyRefused(PassStopped):
    """A provider refused the pass's key (OpenAI's or Cohere's): the pass stops at once, and nothing more is sent."""


# A refused key: never the provider's passing fault, so the pass stops at once rather than paying for runs that fail.
KEY_REFUSALS = {"OpenAI": (openai.AuthenticationError, openai.PermissionDeniedError, ModelAuthenticationError,
                           ModelPermissionDeniedError),
                "Cohere": (cohere.errors.UnauthorizedError, cohere.errors.ForbiddenError,
                           cohere.errors.InvalidTokenError)}


def key_refused(error, where):
    """"the OpenAI key was refused in <where>: <error>" when the error, or one it was raised from, is a refused key;
    else None. (The same walk as money.cap_reached_inside, kept here so the night's code is not touched.)"""
    seen = set()
    while error is not None and id(error) not in seen:
        for provider, kinds in KEY_REFUSALS.items():
            if isinstance(error, kinds):
                return f"the {provider} key was refused in {where}: {type(error).__name__}: {error}"
        seen.add(id(error))
        error = error.__cause__ or error.__context__
    return None


# Each of the night's model calls (night.Models) and the stage the report names it by.
MODEL_STAGES = {"pick": "picking", "research": "research", "write": "writing", "check": "checking",
                "repair": "repair"}


def refusing(models, refused):
    """The night's models, each call stopped for good once a key is refused: the refusal is kept in `refused` (which
    the scorer's Cohere watch shares), and every later call raises at once without sending anything, so the night
    ends without another request. One gap: a research question that already holds a draft answer returns it when
    a model call then fails (research_agent nodes), so a refusal there is noticed one call later."""
    def guarded(stage, call):
        if call is None:
            return None

        def guarded_call(*args, **kwargs):
            if refused:
                raise KeyRefused(refused[0])
            try:
                return call(*args, **kwargs)
            except Exception as error:
                if not refused and (why := key_refused(error, stage)):
                    refused.append(why)
                raise
        return guarded_call
    return replace(models, **{name: guarded(stage, getattr(models, name)) for name, stage in MODEL_STAGES.items()})


class RunFailed(Exception):
    """A run broke a rule of the test, such as an offered entry without an availability level."""


class Repo:
    """The git checkout the result names."""

    def __init__(self, root):
        self.root = Path(root)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, check=True).stdout

    def head(self):
        return self.git("rev-parse", "HEAD").strip()

    def shared(self):
        """The git folder this checkout shares with all its worktrees."""
        return (self.root / self.git("rev-parse", "--git-common-dir").strip()).resolve()

    def changes_since(self, commit, paths=DESIGN):
        """Files under `paths` that differ from `commit` now, committed or not, untracked ones included."""
        changed = self.git("diff", "--name-only", commit, "--", *paths).split()
        changed += self.git("ls-files", "--others", "--exclude-standard", "--", *paths).split()
        # The lists, their versions, the frozen and model records and the final test's own record are data, not
        # design: approving a list after the freeze changes no code.
        return sorted(path for path in set(changed) if path != "scripts/deploy/briefing_test.json" and not (
            path.startswith("evals/briefing/") and path.endswith(".json")))


# Refusals


def load_part(part, folder, *, model_name, repo):
    """(days, version) of one part, or Refused / ReferenceChanged. Held-out and older lists are not read at all
    until the design is frozen."""
    folder = Path(folder)
    if part != "development":
        frozen_design(folder, repo)
    days, version = _load(PARTS[part], folder)
    if not (version.get("checked") or {}).get(part):
        raise Refused(f"nobody has checked the {part} list of version {version['version']}: run "
                      f"`python -m evals.briefing --approve {part} NAME` after checking it by hand")
    chosen = _read(MODEL, folder)[0]["model"]
    if chosen != model_name:
        raise Refused(f"the days were chosen for {chosen}, not {model_name}: a later model may know their news")
    return days, version


def recent_archive(archive):
    """Refused unless the archive is at ARCHIVE_VERSION or later; read only, before anything runs."""
    if not Path(archive).is_file():
        raise Refused(f"there is no archive at {archive}")
    with closing(sqlite3.connect(f"file:{archive}?mode=ro", uri=True)) as db:
        found = db.execute("PRAGMA user_version").fetchone()[0]
    if found < ARCHIVE_VERSION:
        raise Refused(f"the archive is at version {found}, and the scorer needs version {ARCHIVE_VERSION} or later "
                      f"(the EIA values table): use a current copy of {archive}")


def checksums(archive, corpus):
    """The SHA-256 of the archive and of each passage corpus a pass reads: the full one, and the public one that the
    production run's index was built from."""
    found = {}
    for name, path in (("archive", archive), ("passages", corpus), ("public passages", public_corpus_path(Path(archive)))):
        if Path(path).exists():
            with open(path, "rb") as file:
                found[name] = hashlib.file_digest(file, "sha256").hexdigest()
    return found


def frozen_design(folder, repo):
    if not (folder / FROZEN).exists():
        raise Refused(f"held-out and older days wait until the design is frozen at a commit ({FROZEN} names none)")
    commit = json.loads((folder / FROZEN).read_text())["commit"]
    if changed := repo.changes_since(commit):
        raise Refused(f"the design was frozen at {commit[:12]}, and since then these changed: {some(changed)}")


def some(paths):
    return ", ".join(paths[:5]) + (f" and {len(paths) - 5} more" if len(paths) > 5 else "")


def tested_code(out, repo, *, model_name, judge_name):
    """The development pass a held-out or older pass rests on, as {"result", "commit"}: the newest one in `out` that is
    complete and ran on the code as it is now, or Refused. Nothing else would notice a change to the scoring code: the
    rules' version is a digest of their words."""
    if other := unapproved(scoring.RULES_VERSION, judging.PROMPT_VERSION, judge_name):
        raise Refused(f"held-out and older days would be scored by {' and by '.join(other)}")
    why = []
    for path in sorted(Path(out).glob("development-*/result.json"), reverse=True):
        manifest = read_json(path) or {}
        if not (problem := not_this_code(manifest, repo, model_name, judge_name)):
            return {"result": path.parent.name, "commit": manifest["commit"]}
        why.append(f"{path.parent.name} {problem}")
    raise Refused(f"held-out and older days wait until a complete development pass in {out} has run on the code as it "
                  f"is now: {why[0] if why else 'there is none'}")


def not_this_code(manifest, repo, model_name, judge_name):
    """Why a development pass's result is not one of this code, model and judge, or None if it is."""
    runs = manifest.get("runs") or {}
    if manifest.get("state") != "complete" or not 0 < runs.get("planned", 0) == runs.get("scored"):
        return "is not a complete pass"
    if changed := manifest["uncommitted_design_changes"]:
        return f"scored code that was not committed: {some(changed)}"
    used = (manifest["model"], manifest["judge"]["name"])
    if used != (model_name, judge_name):
        return f"was answered by {used[0]} and judged by {used[1]}, not {model_name} and {judge_name}"
    if other := unapproved(manifest["scoring_rules_version"], manifest["judge"]["prompt_version"], used[1]):
        return f"was scored by {' and by '.join(other)}"
    return moved_on(repo, [manifest["commit"]], DESIGN) or moved_on(
        repo, (manifest.get("nights_from") or {}).get("commits", ()), NIGHT_CODE)


def moved_on(repo, commits, paths):
    """What changed under `paths` since the first of these commits that differs from the code now, or None."""
    for commit in commits:
        try:
            changed = repo.changes_since(commit, paths)
        except subprocess.CalledProcessError:
            return f"ran at {commit[:12]}, a commit this checkout does not hold"
        if changed:
            return f"ran at {commit[:12]}, and since then these changed: {some(changed)}"
    return None


# One run of one day


def counted(models, calls):
    """The night's models, each call counted by name."""

    def count(name, call):
        if call is None:
            return None

        def counting(*args, **kwargs):
            calls[name] += 1
            return call(*args, **kwargs)
        return counting
    return replace(models, **{name: count(name, getattr(models, name)) for name in MODEL_STAGES})


def archive_sources(archive):
    with closing(sqlite3.connect(f"file:{archive}?mode=ro", uri=True)) as db:
        found = {source for source, in db.execute("SELECT DISTINCT source_id FROM document_metadata") if source}
        if db.execute("SELECT 1 FROM observation_versions LIMIT 1").fetchone():
            found.add("eia_api")
    return found


def corpus_publishers(corpus):
    """The publishers whose passages the corpus holds: its releases table when it has one, else its passages."""
    with closing(sqlite3.connect(f"file:{corpus}?mode=ro", uri=True)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'releases'").fetchone():
            rows = db.execute("SELECT DISTINCT source_id FROM releases")
        else:
            rows = db.execute("SELECT DISTINCT json_extract(metadata, '$.source_id') FROM passages")
        return {source for source, in rows if source}


def withheld_from(sources, archive, corpus):
    """The publishers a run's research may not read: every one the archive or corpus holds that is not its source."""
    return frozenset((archive_sources(archive) | corpus_publishers(corpus)) - set(sources))


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def unreadable(check, answer, *args):
    """A judge's answer checked (judge.checked_*), or {"unreadable": why} when it cannot be scored: recorded as such,
    never guessed."""
    try:
        return check(answer, *args)
    except judging.BadVerdict as error:
        said = answer.get("unreadable") if isinstance(answer, dict) else None
        return {"unreadable": said or str(error)}


def entry_level(entry, dated, day):
    """The level of an entry's evidence: the reference list's, but unknown when the archive holds no copy of it that
    readers are known to have had on the day, by the rule the day's list and searches go by (copies.py; `dated` is its
    dated_copies). That rule reads an edit in the publisher's own words, which a reference list can miss."""
    found = [copy["availability"] for each in causes.evidence_documents(entry) if (copy := document_at(dated, each, day))]
    return UNKNOWN if found and set(found) == {UNKNOWN} else entry["evidence"]["availability"]


def entry_result(entry, level, items, judge, nightly):
    """One entry graded: its groups, level (entry_level), status and, for a required one, each fact's own words with
    the judge's verdict and the briefing's words behind it, and whether each wrong one was as in its source."""
    evidence = entry["evidence"]
    groups = ["overall"] + (["archive"] if evidence["held"] else []) + (
        ["production"] if evidence["held"] and evidence["source"] in nightly else [])
    result = {"id": entry["id"], "required": entry["required"], "level": level, "groups": groups}
    if not entry["required"]:
        return {**result, "status": "optional", "facts": None}
    if level == UNKNOWN:
        return {**result, "status": "not_evaluable", "facts": None}
    if not items:
        facts = [{"verdict": "missing", "items": [], "excerpts": [], "why": "the run left no finished item",
                  "as_in_source": None}] * len(entry["facts"])
    else:
        shown = judging.finished(items)
        result["judge_answer"] = answer = judge.facts(shown, entry)  # kept whole, as the judge gave it
        facts = unreadable(judging.checked_facts, answer, entry, shown)
        if isinstance(facts, dict):
            return {**result, "status": "unreadable", "facts": None, "judge_unreadable": facts["unreadable"],
                    "facts_asked": len(entry["facts"])}
        facts, answers = with_sources(facts, entry, items, judge)
        if answers:
            result["source_answers"] = answers
        if unread := [f"fact {n}: {each['unread']}" for n, each in enumerate(facts, 1) if "unread" in each]:
            result["judge_unreadable"] = "; ".join(unread)
    facts = [{"fact": stated["fact"], **each} for stated, each in zip(entry["facts"], facts, strict=True)]
    return {**result, "status": entry_status([each["verdict"] for each in facts]), "facts": facts}


def with_sources(facts, entry, items, judge):
    """(the graded facts, each wrong one with whether the item it is asked about (judge.disputed) states it as its own
    source does; the judge's answers to that, whole, by "fact <n>"). A wrong fact it cannot be asked of, or whose
    answer cannot be read, stays wrong, with why in its `unread`."""
    found, answers = [], {}
    for n, (each, stated) in enumerate(zip(facts, entry["facts"], strict=True), 1):
        if each["verdict"] == "wrong":
            said = {"unreadable": "the judge named no item whose source it could be asked about"}
            if each["items"]:
                item, words = judging.disputed(each, items)
                answers[f"fact {n}"] = answer = judge.source(judging.evidence(item), stated["fact"], words)
                said = unreadable(judging.checked_source, answer)
            if isinstance(said, dict):
                each = {**each, "unread": "; ".join(filter(None, (each.get("unread"), said["unreadable"])))}
            else:
                each = {**each, "as_in_source": said}
        found.append(each)
    return found, answers


def entry_status(verdicts):
    """Credit is per fact: a covered fact keeps its credit beside a wrong one, and the entry then appears (partial).
    Only an entry with no covered fact is wrong (any fact stated wrongly) or missed; with none covered and a fact whose
    verdict could not be read, whether it appears is not known (unreadable)."""
    if "covered" in verdicts:
        return "complete" if set(verdicts) == {"covered"} else "partial"
    if "unreadable" in verdicts:
        return "unreadable"
    return "wrong" if "wrong" in verdicts else "missed"


def mark_provider(graded, found_causes):
    """What the provider lost of one entry is not the briefing's doing (scoring.py): a missed entry it lost is left
    out of recall (`provider`), and each missing fact it lost out of the facts (`provider_facts`); the rest of a
    partial entry, and any fact stated wrongly, still counts."""
    lost = [cause for cause in found_causes if cause["entry"] == graded["id"]
            and cause["cause"] == "provider failure" and cause["verdict"] == "missing"]
    graded["provider"] = graded["status"] == "missed" and bool(lost)
    graded["provider_facts"] = [cause["fact"] for cause in lost if cause["fact"] is not None]


def entry_causes(entry, graded, records):
    """A cause for a missed required entry, or for each fact not covered (missing or wrong) of any other. The cause
    is worked out the same way for a wrong fact; `source_error` marks a wrong fact the item stated as its own source
    did, so the source, not the briefing's use of it, was wrong."""
    if graded["status"] == "complete" or not graded["facts"]:  # optional, not evaluable, or nothing could be read
        return []
    if graded["status"] == "missed":
        return [{"entry": entry["id"], "fact": None, "verdict": "missing", "source_error": False,
                 **causes.cause_of(entry, records)}]
    covering = sorted({n for each in graded["facts"] if each["verdict"] == "covered" for n in each["items"]})
    return [{"entry": entry["id"], "fact": number, "verdict": each["verdict"],
             "source_error": scoring.source_error(each),
             **causes.cause_of(entry, records, fact=number, covering=covering)}
            for number, each in enumerate(graded["facts"]) if each["verdict"] in ("missing", "wrong")]


def outcome_results(day, items, judge, leaks):
    """Each later correction and source error graded by its listed outcomes, with the items' words behind it. A
    correction whose text reached a model input is a leak whatever the briefing says."""
    results = []
    listed = [("correction", each) for each in day.get("source_corrections", [])]
    listed += [("source error", each) for each in day.get("source_errors", [])]
    shown = judging.finished(items)
    for kind, each in listed:
        answer = judge.outcome(shown, each) if items else None
        chosen = unreadable(judging.checked_outcome, answer, each, shown) if items else {
            "response": None, "excerpts": [], "why": "the run left no finished item"}
        if "unreadable" in chosen:
            chosen, judged = {"response": None, "excerpts": [], "why": chosen["unreadable"]}, "unreadable"
        else:
            judged = each["outcomes"][chosen["response"]]["grade"] if chosen["response"] is not None else "none"
        in_input = kind == "correction" and any(
            leak["what"] == "later correction" and leak["item"] == each["entry"] for leak in leaks)
        results.append({"day": day["cutoff"], "entry": each["entry"], "kind": kind, **chosen, "judged": judged,
                        "later_correction_in_input": in_input, "grade": "leak" if in_input else judged,
                        "judge_answer": answer})
    return results


def judged_items(judge, items):
    """{"items": the judge's check of each item it checked, "items_unreadable": what of its answer could not be read,
    or None, "items_answer": its answer whole}."""
    if not items:
        return {"items": [], "items_unreadable": None, "items_answer": None}
    answer = judge.items(items)
    found = unreadable(judging.checked_items, answer, items)
    checked, unread = ([], found["unreadable"]) if isinstance(found, dict) else (found[0], "; ".join(found[1]))
    return {"items": checked, "items_unreadable": unread or None, "items_answer": answer}


def quiet_result(day, listing, draft, calls, store, failed=None):
    """Whether a quiet day behaved: restraint allows the picking call only; empty allows nothing. A night that failed
    or was capped (its picking call failed, say) did nothing after it because it could not, so unless it already broke
    the rule the test is not tested (passed None), never passed."""
    test = day.get("quiet_test")
    if not test:
        return None
    spent = (Path(store) / "spend").exists()
    after_picking = {name: calls[name] for name in ("research", "write", "check", "repair") if calls[name]}
    if test == "empty":
        problems = [f"{sum(calls.values())} model calls" if sum(calls.values()) else None,
                    "a draft was made" if draft else None, "money was spent" if spent else None,
                    f"the list held {len(listing['documents']) + len(listing['figures'])} entries"
                    if listing["state"] != "quiet" else None]
    else:
        problems = [f"calls after picking: {after_picking}" if after_picking else None,
                    "items were drafted" if draft and draft.get("items") else None]
    problems = [each for each in problems if each]
    if problems:
        return {"test": test, "passed": False, "why": "; ".join(problems)}
    if stop := failed or night_stopped(draft):
        return {"test": test, "passed": None, "why": f"not tested: {stop}"}
    return {"test": test, "passed": True, "why": "as required"}


def night_stopped(draft):
    """How a night that failed or was capped stopped ("the night failed in picking: ..."), else None."""
    draft = draft or {}
    if draft.get("state") not in ("failed", "capped"):
        return None
    return (f"the night {draft['state']} in {draft.get('failed_in') or draft.get('capped_in')}: "
            f"{draft.get('error') or draft.get('capped')}")


def reranking_stop(results):
    """Why the pass must stop after its latest run for reranking, with the runs it stops for (which a pass that completes
    it makes again: saved_nights), or None: every search of that run failed reranking
    (two at least: a day may offer a single document, and one timed-out search is no outage), or scoring.RERANK_STOP
    runs in a row that searched each had a failed one (a day's two runs count as two). A real night keeps the fused
    order then, which is right for it; in a pass, results without ranking would be blamed on the briefing."""
    last = results[-1].get("reranking") or {}
    if not last.get("searches"):  # a quiet day, or a night that searched nothing, says nothing about Cohere
        return None
    first = (last["errors"] or ["no error kept"])[0]
    if last["failed"] == last["searches"] >= 2:
        return f"every one of its {last['searches']} searches failed reranking (first: {first})", results[-1:]
    searched = [each for each in results if (each.get("reranking") or {}).get("searches")]
    latest = searched[-scoring.RERANK_STOP:]
    if len(latest) == scoring.RERANK_STOP and all(each["reranking"]["failed"] for each in latest):
        return f"reranking failed in {scoring.RERANK_STOP} runs in a row that searched (last: {first})", latest
    return None


def unreadable_stop(results):
    """Why the pass must stop after its latest run, or None: the briefing model's own answers could not be read in
    scoring.UNREADABLE_STOP nights in a row, runs that called no model left out."""
    latest = [each["unreadable_night"] for each in results if each["calls"]][-scoring.UNREADABLE_STOP:]
    if not results[-1]["calls"] or len(latest) < scoring.UNREADABLE_STOP or not all(latest):
        return None
    return f"the model's own answers could not be read in {len(latest)} nights in a row (last: {latest[-1]})"


def with_days_editions(models, listing):
    """The night's models with research that searches what readers had on the replayed day, never a later copy (a
    bulletin corrected after the day, say): the list's stand-ins and later copies go into every search's filters."""
    pairs = tuple(tuple(pair) for pair in listing.get("stand_ins") or ())
    later = frozenset(listing.get("later_copies") or ())
    if not pairs and not later:
        return models
    research = models.research

    def days_research(question, **options):
        return research(question, **{**options, "filters": DayFilters.of(options.get("filters") or SearchFilters(),
                                                                         stand_ins=pairs, later=later)})
    return replace(models, research=days_research)


def run_store(folder, cutoff, kind):
    """The briefing store of one run: its drafts, research runs and spend record (money.NightSpend, by the day)."""
    return Path(folder) / cutoff / kind / "store"


def brief_day(day, kind, sources, *, archive, corpus, models, folder, withheld, completes=None):
    """Replay one day for one run kind and make its briefing, saving all that grading it needs: list.json, the store
    and night.json, written once the night has ended. `withheld` are the publishers its research may not read (the
    models were built with them too). `completes` says why a pass that completes an earlier one makes it
    (SavedNights.why_made)."""
    when = date.fromisoformat(day["cutoff"])
    store = run_store(folder, day["cutoff"], kind)
    here = store.parent
    here.mkdir(parents=True)
    with closing(sqlite3.connect(f"file:{archive}?mode=ro", uri=True)) as db:
        listing = replay.replay_list(db, corpus, when, sources, version=f"replay-{day['cutoff']}-{kind}")
    (here / "list.json").write_text(json.dumps(listing, ensure_ascii=False, indent=1))
    if missing := replay.unlevelled(listing):
        raise RunFailed(f"{day['cutoff']} {kind}: offered without an availability level: {', '.join(missing)}")
    calls = Counter()
    failed = made = watched = None
    refused = []  # a refused key's message; the scorer's Cohere watch adds to the same list
    if listing["state"] != "quiet":
        # The run's own spend, in its own store: the night's models are metered against the same one it plans on.
        spend, index = money.NightSpend(store, listing["day"]), None
        if isinstance(models, NightModels):
            watched, index = models.reranks, models.index
            refused = watched.refused if watched else refused
            models = models.make(spend)
        models = refusing(with_days_editions(models, listing), refused)
        try:
            made = make_briefing(listing, archive=archive, store=store, models=counted(models, calls), day=when,
                                 index=index, spend=spend, withheld=lambda: withheld)
        except BriefingFailed as error:
            failed = str(error)
    reranking = dict(watched.counts) if watched else None
    if refused:  # before the judge, which would only be refused too
        raise KeyRefused(f"{refused[0]}; nothing more was called")
    # The night's own problems as make_briefing reported them.
    (here / NIGHT).write_text(json.dumps({"calls": dict(calls), "failed": failed, "reranking": reranking,
                                          "problems": (made or {}).get("problems", []),
                                          "withheld": sorted(withheld), "completes": completes},
                                         ensure_ascii=False, indent=1))


def grade_day(day, kind, sources, *, archive, corpus, judge, nightly, folder):
    """Grade one run's saved night (brief_day); returns its record, also saved as day.json. Nothing but the judge is
    called, so a night already paid for can be graded again, and the judge only for what it has not answered
    (kept.py)."""
    when = date.fromisoformat(day["cutoff"])
    store = run_store(folder, day["cutoff"], kind)
    here = store.parent
    judge = KeptJudge(judge, here)
    listing, night = read_json(here / "list.json"), read_json(here / NIGHT)
    calls, failed = Counter(night["calls"]), night["failed"]
    draft = read_json(store / DRAFTS / f"{listing['version']}.json")
    runs = {each["run_id"]: briefing_research.saved_run(store, each["run_id"])
            for each in (draft or {}).get("research") or [] if each.get("run_id")}
    records = causes.Records(kind, when, sources, Path(archive), corpus, listing, draft, runs)
    items = judging.judge_items(draft)
    with closing(sqlite3.connect(f"file:{archive}?mode=ro", uri=True)) as db, closing(dated_copies(db)) as dated:
        levels = [entry_level(entry, dated, when) for entry in day["items"]]
    entries = [(entry, entry_result(entry, level, items, judge, nightly)) for entry, level in zip(day["items"], levels)]
    found_causes = [cause for entry, graded in entries for cause in entry_causes(entry, graded, records)]
    for _, graded in entries:
        mark_provider(graded, found_causes)
    leaks, unrecorded = leakage.leaks(records, day.get("source_corrections", []))
    outside, outside_unrecorded = leakage.outside_sources(records)
    result = {"day": day["cutoff"], "run": kind, "quiet_test": day.get("quiet_test"), "failed": failed,
              "state": (draft or {}).get("state", "no draft"),
              "problems": night["problems"], "unchecked": causes.unchecked_items(draft),
              "listing": {"state": listing["state"], "documents": len(listing["documents"]),
                          "figures": len(listing["figures"]), "left_out": len(listing["left_out"])},
              "calls": dict(calls), "spend": ((draft or {}).get("spend") or {}).get("dollars") or 0.0,
              "response_models": sorted({run.answer_model for run in runs.values() if run and run.answer_model}),
              "entries": [graded for _, graded in entries],
              **judged_items(judge, items),
              "outcomes": outcome_results(day, items, judge, leaks),
              "statements": causes.statements(runs),
              "causes": found_causes, "provider": causes.provider_losses(draft),
              "unreadable_night": causes.unreadable_night(draft), "reranking": night["reranking"],
              "leaks": leaks, "unrecorded": unrecorded, "withheld": night["withheld"],
              "outside_sources": outside, "outside_unrecorded": outside_unrecorded,
              "quiet": quiet_result(day, listing, draft, calls, store, failed)}
    (here / "day.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    return result


# Nights an earlier pass paid for

# What a night's answers depend on, besides its models' versions: a night made under another cannot be continued.
NIGHT_DESIGN = ("scripts/briefing", "scripts/rag_assistant", "scripts/retrieval")
NIGHT_CONFIGURATION = ("model", "priced_as", "prompts", "retrieval")
# Whether a night a pass that completes an earlier one makes had ended before (SavedNights.why_made).
AGAIN, LATER = "made again", "made later"


@dataclass(frozen=True)
class SavedNights:
    """The nights of an earlier result that a pass takes instead of paying for them again: `runs` are (day, kind)
    pairs, `folder` the result they are in, `manifest` its result.json."""
    folder: Path
    manifest: dict
    runs: frozenset

    def copy(self, folder):
        """Each run's list, store, night and judge's answers, copied into the new result, which stays whole without the
        old one. All of them before anything runs, so a pass that completes this one finds every night in it."""
        for cutoff, kind in sorted(self.runs):
            shutil.copytree(run_store(self.folder / "days", cutoff, kind).parent, Path(folder) / cutoff / kind,
                            ignore=shutil.ignore_patterns("day.json"))

    @property
    def commits(self):
        """Every commit its nights were made at: it may have taken some from a result before it."""
        return sorted({self.manifest["commit"], *(self.manifest.get("nights_from") or {}).get("commits", ())})

    @property
    def results(self):
        """The results a pass that takes them completes, the first one first."""
        return [*(self.manifest.get("nights_from") or {}).get("results", ()), self.folder.name]

    def why_made(self, cutoff, kind):
        """Why a night it does not take is made: it never ended, or saved_nights says why it is made again."""
        ended = (run_store(self.folder / "days", cutoff, kind).parent / NIGHT).exists()
        return AGAIN if ended else LATER

    def record(self, nights):
        """What the new result says of them; `nights` are the folders of its own nights so far (night_folders)."""
        made = Counter((read_json(each / NIGHT) or {}).get("completes") for each in nights)
        return {"result": self.folder.name, "commit": self.manifest["commit"], "results": self.results,
                "commits": self.commits, "runs": [f"{day} {kind}" for day, kind in sorted(self.runs)],
                "nights_made_again": made[AGAIN], "nights_made_later": made[LATER],
                "answers_asked_again": sum(asked_again(each) for each in nights)}


def saved_nights(folder, part, days, *, model_name, repo, fingerprint, read, nightly=NIGHTLY):
    """The nights of the result in `folder` a pass of these days may take, or Refused. Every night that ended is taken
    (taken_as_it_is), but for one in which the provider lost a required story, one the pass left out because another
    version of the briefing's model answered it, and those whose failed reranking stopped the pass, since an outage would
    otherwise count against the briefing: those are made again. The nightly sources must be the ones its
    production runs were offered, since coverage and recall are counted over them, and the archive and the passages the
    very ones it read (`read`, their checksums): another copy could change what counts of a story. While any night is
    still to be made, the code and settings the saved ones were made with must be the same now, or one result would
    mix two briefings; when none is, they are graded as they are and the result names the commit they came from.
    A held-out or older pass can only be completed as it was begun: by the same code, scoring included, and on the same
    lists. It may be completed even if none of its nights can be taken, since the final test cannot be started again."""
    folder = Path(folder)
    manifest = read_json(folder / "result.json")
    if manifest is None:
        raise Refused(f"there is no result to take nights from in {folder}")
    if (manifest["part"], manifest["model"]) != (part, model_name):
        raise Refused(f"{folder.name} holds {manifest['part']} nights of {manifest['model']}, not {part} nights of "
                      f"{model_name}")
    if manifest["production_sources"] != sorted(nightly):
        raise Refused(f"the nightly sources were {', '.join(manifest['production_sources'])} in {folder.name}, and are "
                      f"{', '.join(sorted(nightly))} now")
    stopped = manifest.get("stopped") or {}
    # The run a model's version changed in: a judge's change spoils its grading, not its night.
    left_out = {(stopped["day"], stopped["run"])} if stopped.get("changed") == "briefing" else set()
    if stopped.get("when") == "reranking":
        left_out |= {tuple(run) for run in stopped["runs"]}
    wanted = [(day["cutoff"], kind) for day in days for kind in RUN_KINDS]
    runs = frozenset(run for run in wanted if run not in left_out and taken_as_it_is(folder / "days", *run))
    if not runs and part != "held_out":
        raise Refused(f"{folder.name} holds no night that can be taken")
    if len(runs) < len(wanted):
        changed = manifest.get("uncommitted_design_changes") or repo.changes_since(manifest["commit"], NIGHT_DESIGN)
        if changed:
            raise Refused(f"{len(wanted) - len(runs)} nights are still to be made, and since {folder.name} the "
                          f"briefing changed: {', '.join(changed)}")
    saved = SavedNights(folder, manifest, runs)
    if part != "development":
        if why := moved_on(repo, saved.commits, DESIGN):
            raise Refused(f"{folder.name} {why}")
        if (scored := manifest["reference"]["fingerprint"]) != fingerprint:
            raise Refused(f"{folder.name} was scored on lists of the fingerprint {scored}, not {fingerprint}")
    before = manifest["read"]
    if other := [name for name in sorted({*before, *read}) if before.get(name) != read.get(name)]:
        raise Refused(f"{folder.name} read another copy of the {' and the '.join(other)}: give it the archive it had")
    return saved


def taken_as_it_is(folder, cutoff, kind):
    """Whether a run's saved night is graded as it is, never made again: it ended, and its grading, if it had one, found
    no required story the provider lost. Anything else that failed in it, a rerank that did not stop the pass say, is no
    reason to make it again, since that would put its readable verdicts aside for new ones."""
    here = run_store(folder, cutoff, kind).parent
    if read_json(here / "list.json") is None or read_json(here / NIGHT) is None:
        return False
    return not any(entry["provider"] for entry in (read_json(here / "day.json") or {"entries": []})["entries"])


# The whole part


def new_result(out, part, repeats=(), names=()):
    """A new folder for this result, never an existing one, nor one of these `names`; one that repeats others says so."""
    out = Path(out)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    name = f"{part}-repeat-{stamp}" if repeats else f"{part}-{stamp}"
    folder, number = out / name, 1
    while folder.exists() or folder.name in names:
        number += 1
        folder = out / f"{name}-{number}"
    folder.mkdir(parents=True)
    return folder


def version_note(out, part, reported):
    """For a held-out or older pass, a plain warning when its briefing replies came from another model version than
    the newest development result that recorded one; None when they match, or for development."""
    version = (reported or {}).get("briefing")
    if part == "development" or version is None:
        return None
    for path in sorted(Path(out).glob("development-*/result.json"), reverse=True):
        earlier = ((read_json(path) or {}).get("reported_versions") or {}).get("briefing")
        if earlier:
            if earlier == version:
                return None
            return (f"This {part} pass was answered by {version}, but the newest development result that recorded a "
                    f"version ({path.parent.name}) was answered by {earlier}: the design was tuned on another model "
                    "version.")
    return (f"This {part} pass was answered by {version}, and no development result recorded a version to compare "
            "it with.")


def configuration(models, judge, nightly, repo):
    return {
        "model": models.name, "priced_as": models.priced_as,
        "prompts": {"picking": picking.PROMPT_VERSION, "writing": writing.PROMPT_VERSION, **checking.PROMPT_VERSIONS,
                    "research": briefing_research.prompt_version()},
        "retrieval": {"rerank_model": RERANK_MODEL, "rerank_candidates": RERANK_CANDIDATES,
                      "max_per_document": MAX_PER_DOCUMENT},
        "scoring_rules": scoring.RULES, "scoring_rules_version": scoring.RULES_VERSION,
        "thresholds": scoring.THRESHOLDS,
        "judge": {"name": judge_named(judge), "prompt_version": judging.PROMPT_VERSION,
                  "instructions": judging.INSTRUCTIONS},
        "production_sources": sorted(nightly),
        "commit": repo.head(), "uncommitted_design_changes": repo.changes_since("HEAD"),
        "replay_limitations": replay.LIMITATIONS,
    }


def score_part(part, *, folder, archive, corpus, models_for, judge, out, repo, model_name, nightly=NIGHTLY,
               guard=None, saved=None):
    """Score one part's days and save the result in a new folder under `out`; returns that folder.

    `models_for(day, kind, withheld)` gives the night's models for one run (scripts/briefing/night.py: Models), all
    named `model_name`, with research that reads no publisher in `withheld` (a real one is
    scripts/briefing/research.assistant(..., withheld=lambda: withheld)): none for the archive run, every publisher
    outside the nightly sources for the production run; a run may instead be given NightModels, made against its own
    spend when it starts. The result is saved after each run (state "in progress"), so a pass killed or broken later
    keeps every run it scored; an unexpected error in a run stops the pass there, and the saved report names the run
    and the error. What the provider lost (a timeout, outage or failed call) is kept out of recall, and
    scoring.PROVIDER_STOP runs in a row with such a loss stop the pass, as scoring.UNREADABLE_STOP nights in a row lost
    to the model's own unreadable answers do. `judge` grades the finished briefing (judge.py). A paid pass passes its `guard`
    (paid.PassGuard), which keeps the judge's spend record in the result folder: a run whose night could take the
    pass past its cap, or into the judge's share of it, is not started, and the pass then stops,
    as it does when the judge stops it (PassStopped); what was scored is saved, and the report says where and why.
    `saved` (saved_nights) gives nights an earlier pass paid for: those are copied and graded again, with the answers
    the judge gave then (kept.py), and only the others are made. A held-out pass is written down before anything of it
    runs (final_test.py), and says which passes it repeats."""
    days, version = load_part(part, folder, model_name=model_name, repo=repo)
    if not days:
        raise Refused(f"the {part} list holds no day")
    rests_on = None if part == "development" else tested_code(out, repo, model_name=model_name,
                                                              judge_name=judge_named(judge))
    recent_archive(archive)
    read = checksums(archive, corpus)
    sources = {"archive": archive_sources(archive), "production": set(nightly)}
    withheld = {"archive": frozenset(), "production": withheld_from(nightly, archive, corpus)}
    # Every run's models are made and named before anything runs, so a wrong model is refused before any call.
    runs = [(day, kind, models_for(date.fromisoformat(day["cutoff"]), kind, withheld[kind]))
            for day in days for kind in RUN_KINDS]
    if wrong := sorted({models.name for _, _, models in runs} - {model_name}):
        raise Refused(f"a run was given {', '.join(wrong)}, not {model_name}")
    models = runs[0][2]
    with FinalTests.held(repo, out) if part == "held_out" else nullcontext() as finals:
        repeats = finals.repeated_by(saved.results if saved else ()) if finals else []
        result = new_result(out, part, repeats, finals.found if finals else ())
        if guard:
            guard.begin(result)  # the judge's spend is saved in the result folder as it goes
        if saved:
            saved.copy(result / "days")
        # What every save of this pass's result.json, scores.json and report shares.
        saving = {"part": part, "days": days, "version": version, "result": result, "repeats": repeats,
                  "configured": configuration(models, judge, nightly, repo), "sources": sources, "withheld": withheld,
                  "nightly": nightly, "planned": len(runs), "guard": guard, "out": out, "saved": saved,
                  "rests_on": rests_on, "read": read}
        save_result([], None, "in progress", **saving)  # so a pass killed in its first night can be completed
        if finals:
            finals.add(result.name, repeats)
    results, made, stopped, provider_runs = [], [], None, 0
    for day, kind, each in runs:
        taken = saved is not None and (day["cutoff"], kind) in saved.runs
        here = run_store(result / "days", day["cutoff"], kind).parent
        answers = saved_answers(here)
        if guard and not taken and (why := guard.why_not_start()):
            stopped = {"day": day["cutoff"], "run": kind, "when": "before", "why": why}
            break
        try:
            if not taken:
                brief_day(day, kind, sources[kind], archive=archive, corpus=corpus, models=each,
                          folder=result / "days", withheld=withheld[kind],
                          completes=saved.why_made(day["cutoff"], kind) if saved else None)
            results.append(grade_day(day, kind, sources[kind], archive=archive, corpus=corpus, judge=judge,
                                     nightly=nightly, folder=result / "days"))
        except KeyRefused as error:
            stopped = {"day": day["cutoff"], "run": kind, "when": "key", "why": str(error)}
        except PassStopped as error:
            stopped = {"day": day["cutoff"], "run": kind, "when": "during", "why": str(error)}
        except Exception as error:  # any fault nobody thought of: stop here and keep what was scored
            stopped = {"day": day["cutoff"], "run": kind, "when": "error", "why": f"{type(error).__name__}: {error}"}
        if guard:
            if not taken:
                store = run_store(result / "days", day["cutoff"], kind)
                guard.night_ended(f"{day['cutoff']} {kind}", money.NightSpend(store, day["cutoff"]).spent())
            if why := guard.problem():
                # Its replies came from a model version the pass may not use: saved, but left out of the figures.
                save_answers(here, answers)  # those of that version are never kept for a pass that completes this one
                if not stopped:
                    results.pop()
                    stopped = {"day": day["cutoff"], "run": kind, "when": "after", "why": why}
                stopped["changed"] = guard.versions.changed
        if not stopped and not taken:  # what went wrong in a night it took stopped the pass that made it
            made.append(results[-1])
            lost = made[-1]["provider"]
            provider_runs = provider_runs + 1 if lost["night"] or lost["questions"] or lost["checks"] else 0
            if stop := reranking_stop(made):
                stopped = {"day": day["cutoff"], "run": kind, "when": "reranking", "why": stop[0],
                           "runs": [[each["day"], each["run"]] for each in stop[1]]}
            elif provider_runs >= scoring.PROVIDER_STOP:
                stopped = {"day": day["cutoff"], "run": kind, "when": "provider",
                           "why": f"the provider failed in {provider_runs} runs in a row (last: "
                                  + "; ".join(filter(None, [lost["night"], *lost["questions"], *lost["checks"]]))
                                  + ")"}
            elif why := unreadable_stop(made):
                stopped = {"day": day["cutoff"], "run": kind, "when": "unreadable", "why": why}
        if stopped:
            break
        try:
            save_result(results, None, "in progress", **saving)  # so a later fault loses no run already paid for
        except Exception as error:  # scoring or reporting this run failed: stop, and save the runs before it
            results.pop()
            stopped = {"day": day["cutoff"], "run": kind, "when": "error",
                       "why": f"scoring it failed: {type(error).__name__}: {error}"}
            break
    save_result(results, stopped, "stopped" if stopped else "complete", **saving)
    return result


def night_folders(result, days):
    return [run_store(result / "days", day["cutoff"], kind).parent for day in days for kind in RUN_KINDS]


def save_result(results, stopped, state, *, part, days, version, result, repeats, configured, sources, withheld,
                nightly, planned, guard, out, read, saved=None, rests_on=None):
    """Write result.json, scores.json and the report for the runs scored so far. `state` is "in progress" (saved after
    each run), "stopped" or "complete"; the report of any but a complete pass says its figures cover only those runs."""
    scores = scoring.part_scores(part, days, results, nightly)
    response_models = sorted({name for each in results for name in each["response_models"]})
    manifest = {
        "part": part, "result": result.name, "repeat_of": repeats,
        "made_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "state": state,
        "reference": {"version": version["version"], "fingerprint": version["fingerprint"],
                      "checked": version["checked"].get(part)},
        **configured,
        # Nights taken from an earlier result keep the settings they were made with.
        **({key: saved.manifest[key] for key in NIGHT_CONFIGURATION} if saved else {}),
        "nights_from": saved.record(night_folders(result, days)) if saved else None,
        "development_pass": rests_on, "read": read,
        "response_models": {"research": response_models or "not recorded", "picking": NOT_RECORDED,
                            "writing": NOT_RECORDED, "checking": NOT_RECORDED},
        "archive_sources": sorted(sources["archive"]),
        "withheld": {kind: sorted(withheld[kind]) for kind in RUN_KINDS},
        "costs": {kind: scores["runs"][kind]["cost"] for kind in RUN_KINDS},
        "reranking": {kind: scores["runs"][kind]["reranking"] for kind in RUN_KINDS},
        "runs": {"scored": len(results), "planned": planned}, "stopped": stopped,
        "pass": guard.record() if guard else None,
        "reported_versions": guard.reported() if guard else None,
        "outputs": {"days": "days/<day>/<run>/ (list.json, store/ with drafts, runs and spend, day.json)",
                    "scores": "scores.json", "report": "report.md", "spend": SPEND_FILES},
    }
    manifest["version_note"] = version_note(out, part, manifest["reported_versions"])
    for name, text in (("result.json", json.dumps(manifest, ensure_ascii=False, indent=1)),
                       ("scores.json", json.dumps(scores, ensure_ascii=False, indent=1)),
                       ("report.md", report(scores, manifest))):
        partial = result / f".{name}.partial"
        partial.write_text(text)
        partial.replace(result / name)  # never half a file, whenever the pass is stopped
