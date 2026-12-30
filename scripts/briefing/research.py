"""Research: the Research Assistant answers each pick's question, one at a time, as of the night.

Each question is answered by run_question as any question is, with its own searches and quote check, and with:

- the night's day as the day it takes as today, and the date of the list's cutoff (UTC) as the publication cutoff of
  every search (`published_through`), so nothing dated later is read;
- the pick's checked figures handed in as figures, stated apart from retrieved text and citable as figure-1, ...: the
  figures it names, the figures of an outlook change it names, and the two values of a move it names;
- quotes of whole sentences, since the briefing's readers see them as the proof, a forecast's course and a source's
  conditions kept beside the figures (prompts.COURSE), and one chance to correct a statement that gives a
  figure or date its sources do not (`briefing` of run_question). One that fails again is left out.

Older documents may be used for context, but an answer counts only if at least one claim that survived the quote
check rests on what the pick named as new: a passage of one of its documents (by snapshot) or one of its new figures.

The saved run is kept whole in the briefing store (runs/<run id>.json): its searches, candidates with their ranks,
the passages shown and its tool calls. The record here points to it and adds what the briefing needs: each surviving
claim with its quotes, the list ids they rest on and whether any is new, the figures that are new, the draft claims,
and those the quote check took out.
"""

from hashlib import sha256
import json
from pathlib import Path

from scripts.rag_assistant.research_agent.utils import figures as checked_figures, prompts
from scripts.rag_assistant.research_agent.utils.figures import figure_ref, is_figure_ref
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun
from scripts.retrieval.corpus import SearchFilters

from . import money
from .picking import figure_of

RUNS = "runs"


def own_question(question):
    """The scope check of a briefing's question: the picking call wrote it from the night's list, whose sources are
    the briefing's own, so no model need judge it (as for the prepared explanations' questions)."""
    return {"verdict": "in_scope", "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}


def assistant(index, collection, *, withheld, client=None, reranker=None):
    """run_question as the night asks it: from the night's public index, never asking a clarifying question back."""
    # Imported here: only the night's own process loads the assistant, not the nightly run that starts it.
    from scripts.rag_assistant.research_agent.runner import run_question

    def ask(question, **options):
        return run_question(question, index=index, collection=collection, client=client, reranker=reranker,
                            withheld=withheld, scope_check=own_question, clarify=False, briefing=True, **options)
    return ask


def handed_in(pick, by_id):
    """The list ids of the figures given to the pick's question, in a fixed order."""
    ids = []
    for named in pick["rests_on"]:
        entry = by_id[named]
        if entry.get("kind") == "outlook_change":
            ids += entry["figures"]
        elif "type" in entry:  # a figure
            ids += [each for each in entry.get("inputs") or () if each in by_id] + [named]
    return list(dict.fromkeys(ids))


def new_material(pick, by_id):
    """(snapshot ids of the pick's documents, ids of the new figures it names or brings with an outlook change or a
    move)."""
    snapshots, figures = set(), set()
    for named in pick["rests_on"]:
        entry = by_id[named]
        if entry.get("kind") == "document":
            snapshots.add(entry["snapshot_id"])
        elif entry.get("kind") == "outlook_change":
            figures |= set(entry["figures"])
        else:  # a figure: itself if new, and a move's new value it comes from
            figures |= {each for each in (named, *(entry.get("inputs") or ())) if by_id.get(each, {}).get("new")}
    return snapshots, figures


def entry_of(ref, sources, refs):
    """The list id a citation rests on: a handed-in figure's own id, else its document copy's (snapshot-N)."""
    if is_figure_ref(ref):
        return refs.get(ref)
    snapshot = (sources.get(ref) or {}).get("snapshot_id")
    return f"snapshot-{snapshot}" if snapshot is not None else None


def claims_of(saved, pick_number, refs):
    """Each surviving claim with its quotes, where each was read and the list id it rests on."""
    if not saved.cited:
        return []
    sources = saved.cited["sources"]
    claims = []
    for number, claim in enumerate(saved.cited["claims"], 1):
        citations = [{"ref": c["ref"], "quote": c["quote"], "entry": entry_of(c["ref"], sources, refs),
                      **{key: (sources.get(c["ref"]) or {}).get(key) for key in ("title", "date", "locator", "url")}}
                     for c in claim["citations"]]
        claims.append({"id": f"claim-{pick_number}-{number}", "statement": claim["statement"], "citations": citations})
    return claims


def drafts(saved):
    """The claims of every answer the model drafted, in order, as its tool calls saved them."""
    return [claim for call in saved.tool_calls or () if call["name"] == "finish_answer"
            for claim in call["args"].get("claims") or ()]


def removed(drafted, claims):
    kept = {claim["statement"].strip() for claim in claims}
    return [claim for claim in drafted if str(claim.get("statement", "")).strip() not in kept]


def save_run(store, saved):
    path = Path(store) / RUNS / f"{saved.run_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(saved.to_row(), ensure_ascii=False, indent=1), encoding="utf-8")
    partial.replace(path)
    return f"{RUNS}/{path.name}"


def saved_run(store, run_id):
    """A run saved in the store, or None if it is not there (a night killed before saving it)."""
    path = Path(store) / RUNS / f"{run_id}.json"
    try:
        return SavedRun.from_row(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def prompt_version():
    """A digest of the prompt texts a briefing question's answer depends on: the agent's instructions and its notes on
    the day, the latest editions and handed-in figures. Editing any of them changes it."""
    texts = [prompts.BRIEFING_INSTRUCTIONS, prompts.CORRECTION, prompts.AS_OF_NOTE, prompts.LATEST_NOTE,
             checked_figures.NOTE, checked_figures.MIXED_NOTE]
    return sha256(json.dumps(texts).encode()).hexdigest()[:16]


def index_version(index):
    """The index a night answers from: its name and keyword generation, which changes with every rebuild."""
    if index is None:
        return None
    keywords = Path(index.keywords)
    return f"{index.name}:{keywords.read_text().strip() if keywords.is_file() else ''}"


def inputs(pick, by_id, *, day, cutoff):
    """What a pick's research is asked with, as the reuse of a paid answer compares it: the question and the
    handed-in figures (each by its id and the text it states, so a new version is a new input)."""
    figure_ids = handed_in(pick, by_id)
    return {"question": pick["question"], "figures": [[each, figure_of(by_id[each]).text()] for each in figure_ids],
            "day": day.isoformat(), "cutoff": cutoff}


def research(pick, by_id, ask, *, day, cutoff, store):
    """One pick's research record. `ask(question, **options)` is run_question with the night's index and clients.
    A run that raises is recorded as failed, or as capped when the money ran out during it, so one question costs the
    night nothing else."""
    number = pick["id"].removeprefix("pick-")
    figure_ids = handed_in(pick, by_id)
    refs = {figure_ref(n): each for n, each in enumerate(figure_ids, 1)}
    record = {"pick": pick["id"], "question": pick["question"], "figures": refs}
    try:
        saved = ask(pick["question"], figures=[figure_of(by_id[each]) for each in figure_ids], as_of=day.isoformat(),
                    filters=SearchFilters(published_through=cutoff))
    except Exception as error:
        # The cap's refusal inside a provider's client reads as a lost connection; record it as what it was.
        refused = money.cap_reached_inside(error)
        said = refused or error
        return {**record, "outcome": "capped" if refused else "failed", "counts": False,
                "run_id": getattr(error, "run_id", None), "error": f"{type(said).__name__}: {said}"}
    claims = claims_of(saved, number, refs)
    snapshots, figures = new_material(pick, by_id)
    new = {f"snapshot-{each}" for each in snapshots} | figures
    record["new_figures"] = [each for each in figure_ids if each in figures]
    for claim in claims:
        claim["on_new"] = any(c["entry"] in new for c in claim["citations"])
    drafted = drafts(saved)
    counts = saved.outcome == "cited_answer" and any(claim["on_new"] for claim in claims)
    record |= {"run_id": saved.run_id, "run": save_run(store, saved), "outcome": saved.outcome, "counts": counts,
               "claims": claims, "draft_claims": drafted, "removed_claims": removed(drafted, claims)}
    if not counts:
        record["reason"] = ("no claim rests on what the pick named as new" if claims
                            else f"no cited answer ({saved.outcome})")
    return record
