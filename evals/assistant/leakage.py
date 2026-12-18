"""Leakage check for investigations of forecast changes: did any model see something published after the cutoff?

An investigation may use only documents published on or before its cutoff. Everything a case's runs gave a model is
checked against the passage corpus's own publication dates, not the dates the runs saved:

- cutoff: each run must itself have searched within the case's cutoff
- reranker: every candidate passage a search sent to the reranker
- research: every passage the research agent was shown, in the first run and in a retry (also a retry whose answer
  was discarded, since the model still read it). The review's judges read these same passages
- figures: every checked figure handed in, by its edition's release date in the archive
- investigator: every document the investigator's archive lookups returned

An undated passage, or one the corpus does not hold, counts as a leak: a search limited to a cutoff leaves undated
documents out, so a run that was shown one was not kept to it. What was never recorded, such as a retry that raised,
cannot be checked; it is listed apart (unrecorded) so it is neither called a leak nor taken as clean.
"""

from dataclasses import dataclass
import json

from langchain_core.messages import ToolMessage

from scripts.rag_assistant.research_agent.utils.figures import is_figure_ref
from scripts.retrieval import refs

# Statuses of an investigator lookup that returned no document; its reply only repeats the ref it was asked for.
NOTHING_SHOWN = ("after_cutoff", "not_found", "not_served", "unknown")
# Tool results that only repeat the investigated run, whose passages are checked on their own, or the diagnosis. They
# hold refs the models wrote themselves, which are not documents anyone was shown.
NOT_LOOKUPS = ("get_run_trace", "get_search_trace", "get_model_context", "compare_runs", "Diagnosis")


@dataclass(frozen=True)
class Catalog:
    """Publication dates to check against: each snapshot's (None when undated) and each STEO edition's release."""
    published: dict  # snapshot ID -> YYYY-MM-DD or None
    editions: dict  # YYYY-MM edition -> YYYY-MM-DD release date


def leaks(cutoff, runs, lookups, catalog):
    """Everything a case's runs gave a model that is dated after the cutoff (or not dated at all), as a list of
    {"run_id", "path", "item", "published_on"}; empty when nothing recorded passed the cutoff.

    runs maps each run's ID to its saved run; lookups maps each investigated run's ID to the investigator's tool
    results ({"tool", "refs"} each). Either is None when it was not recorded (see unrecorded)."""
    found = []
    for run_id, run in runs.items():
        if run is None:
            continue
        if run.cutoff is None or run.cutoff > cutoff:
            found.append({"run_id": run_id, "path": "cutoff", "item": run.cutoff, "published_on": None})
        candidates = [ref for search in (run.searches or {}).values() for ref in search.get("candidate_refs", [])]
        found += _late(cutoff, run_id, "reranker", candidates, catalog)
        found += _late(cutoff, run_id, "research", [r for r in run.passages() if not is_figure_ref(r)], catalog)
        for figure in run.figures or ():
            released = catalog.editions.get(figure["edition"])
            if released is None or released > cutoff:
                found.append({"run_id": run_id, "path": "figures", "item": figure["edition"],
                              "published_on": released})
    for run_id, results in lookups.items():
        found += _late(cutoff, run_id, "investigator", [ref for r in results or () for ref in r["refs"]], catalog)
    return found


def unrecorded(runs, lookups):
    """What leaks() could not check, by name."""
    return ([f"run {run_id}" for run_id, run in runs.items() if run is None]
            + [f"investigation of {run_id}" for run_id, results in lookups.items() if results is None])


def _late(cutoff, run_id, path, shown, catalog):
    """A leak for each ref, once, whose snapshot is not dated on or before the cutoff."""
    late = []
    for ref in dict.fromkeys(shown):
        parsed = refs.parse(ref)
        published = catalog.published.get(parsed.snapshot_id) if parsed else None
        if published is None or published > cutoff:
            late.append({"run_id": run_id, "path": path, "item": ref, "published_on": published})
    return late


class Recorder:
    """The investigator agent, keeping the passage refs each investigation's archive lookups returned.

    The saved investigation keeps only its diagnosis, so the benchmark runs the graph with this in the investigator's
    place to see what its lookups returned. It streams the agent's states, so an investigation that fails keeps what
    it had already read. The investigated run is the first one the investigation was given."""

    def __init__(self, agent):
        self.agent = agent
        self.seen = {}

    def invoke(self, state, config=None):
        run_id = next(iter(config["configurable"]["investigator_exports"]))
        for latest in self.agent.stream(state, config=config, stream_mode="values"):
            self.seen[run_id] = [{"tool": message.name, "refs": _shown_refs(message.text)}
                                 for message in latest["messages"]
                                 if isinstance(message, ToolMessage) and message.name not in NOT_LOOKUPS]
        return latest  # the last state is what invoke would return

    def lookups(self, investigated):
        """What leaks() reads for these investigated runs: their recorded tool results, None where none was recorded."""
        return {run_id: self.seen.get(run_id) for run_id in investigated}


def _shown_refs(content):
    try:
        result = json.loads(content)
    except ValueError:
        result = None
    if isinstance(result, dict) and result.get("status") in NOTHING_SHOWN:
        return []
    return list(dict.fromkeys(refs.REF_IN_TEXT.findall(content)))
